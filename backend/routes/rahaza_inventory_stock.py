"""rahaza_inventory — Stock, Operations (receive/transfer/adjust), Movement Ledger."""
# ruff: noqa: E741
from fastapi import Request, HTTPException
from database import get_db
from auth import require_auth, serialize_doc, log_activity
from typing import Optional
from routes.rahaza_inventory_shared import (
    router, log, _require_admin, _log_movement,
    get_pagination_params, paginated_response, MASTER_FETCH_LIMIT,
)
from routes.rahaza_posting import (
    post_inventory_receive,
    post_inventory_adjust,
)
from core import stock_service
from core import location_resolver


# ──────────────────────────────────────────────────────────────────────────────
# STOCK
# ──────────────────────────────────────────────────────────────────────────────

@router.get("/material-stock")
async def list_stock(request: Request, material_id: Optional[str] = None,
                    location_id: Optional[str] = None, type: Optional[str] = None,
                    include_zero: Optional[str] = None, negative: Optional[str] = None):
    """Baris stok + identitas barang dari MASTER.

    W1 (sesi #29, permintaan pemilik) — dua perbaikan yang membuat layar ini
    berhenti "tampak tidak sinkron" dengan Master Item Produk Jadi:

    1. **Kategori · Warna · Opsi ikut dikirim.** Ketiganya SUDAH tersimpan di
       dokumen master barang (`category_name`, `color_name`/`color`,
       `option_name`/`option_code`) hasil SSOT varian sesi #28 — jadi layar tidak
       perlu (dan TIDAK BOLEH) menebaknya dengan memotong-motong string SKU.
    2. **`include_zero=1`** menambahkan barang master yang BELUM punya baris stok
       sebagai baris qty 0 (`no_stock_row: true`). Inilah akar keluhan "tabel FG
       tidak sinkron": layar ini menampilkan BARIS STOK, dan hanya ±12 dari 321
       barang jadi yang punya baris stok — sisanya tidak pernah kelihatan sama
       sekali walau masternya ada.
    """
    await require_auth(request)
    db = get_db()
    _inc_zero = str(include_zero or "").strip().lower() in ("1", "true", "yes", "y")

    def _num(v):
        """Safe float coercion; None if not a finite number (never raises)."""
        try:
            if v is None or v == "":
                return None
            f = float(v)
            if f != f or f in (float("inf"), float("-inf")):  # NaN / inf guard
                return None
            return f
        except (TypeError, ValueError):
            return None

    stock_q = {}
    if material_id:
        stock_q["material_id"] = material_id
    if location_id:
        stock_q["location_id"] = location_id
    # 2026-09-23 — laporan Stok Minus (mode sementara sebelum opname)
    if str(negative or "").strip().lower() in ("1", "true", "yes", "y"):
        stock_q["qty"] = {"$lt": 0}
    stocks = await db.rahaza_material_stock.find(stock_q, {"_id": 0}).to_list(MASTER_FETCH_LIMIT)
    # Guard against docs missing material_id/location_id (would raise KeyError → 500).
    m_ids = list({s.get("material_id") for s in stocks if s.get("material_id")})
    l_ids = list({s.get("location_id") for s in stocks if s.get("location_id")})
    mats = await db.rahaza_materials.find({"id": {"$in": m_ids}}, {"_id": 0}).to_list(MASTER_FETCH_LIMIT) if m_ids else []
    m_map = {m["id"]: m for m in mats}
    # FASE C — dual-read tampilan lokasi: resolusi nama lintas skema (rahaza_locations
    # LAMA + wh_zones/wh_positions BARU). Fix P3 "Lokasi -" untuk id kanonik wh_*.
    l_map = await location_resolver.build_display_map(db, l_ids) if l_ids else {}
    rows = []
    for s in stocks:
        m = m_map.get(s.get("material_id")) or {}
        l = l_map.get(s.get("location_id")) or {}
        if type and m.get("type") != type:
            continue
        current_qty = _num(s.get("qty")) or 0.0
        is_low_stock = False
        low_stock_reason = None
        min_stock_qty = _num(m.get("min_stock_qty"))
        if min_stock_qty is not None and current_qty < min_stock_qty:
            is_low_stock = True
            low_stock_reason = f"Below min qty: {current_qty} < {min_stock_qty}"
        min_stock_pct = _num(m.get("min_stock_percentage"))
        if min_stock_pct is not None and not is_low_stock:
            baseline_max = 1000
            threshold_qty = baseline_max * (min_stock_pct / 100)
            if current_qty < threshold_qty:
                is_low_stock = True
                low_stock_reason = f"Below {min_stock_pct}% threshold: {current_qty} < {threshold_qty:.0f}"
        legacy_min = _num(m.get("min_stock"))
        if not is_low_stock and legacy_min is not None:
            if current_qty < legacy_min:
                is_low_stock = True
                low_stock_reason = f"Below legacy min_stock: {current_qty} < {legacy_min}"
        rows.append({
            **s,
            # jenis stok mengikuti MASTER: barang bertipe fg selalu 'fg_internal' walau baris
            # stoknya (mis. dari karantina/QC) tersimpan dengan kategori bawaan raw_material
            "inventory_category": ("fg_internal" if m.get("type") == "fg"
                                   else (s.get("inventory_category") or "raw_material")),
            "material_code": m.get("code"), "material_name": m.get("name"),
            "material_type": m.get("type"), "unit": m.get("unit"),
            # W1 — identitas barang dari MASTER (bukan hasil memotong SKU)
            "category_name": m.get("category_name") or m.get("category") or "",
            "category_code": m.get("category_code") or "",
            "color_name": m.get("color_name") or m.get("color") or "",
            "option_name": m.get("option_name") or "",
            "option_code": m.get("option_code") or "",
            "size_code": m.get("size_code") or "",
            "variant_id": m.get("variant_id"),
            "sku": m.get("sku") or m.get("code"),
            "min_stock": m.get("min_stock", 0),
            "min_stock_qty": m.get("min_stock_qty"),
            "min_stock_percentage": m.get("min_stock_percentage"),
            "location_code": l.get("code"), "location_name": l.get("name"),
            "below_min": is_low_stock,
            "low_stock_reason": low_stock_reason,
            "no_stock_row": False,
        })

    # ── W1 — barang master yang BELUM punya baris stok (saklar "tampilkan stok 0")
    if _inc_zero and not material_id and not location_id:
        have = {s.get("material_id") for s in stocks if s.get("material_id")}
        mq: dict = {}
        if type:
            mq["type"] = type
        masters = await db.rahaza_materials.find(mq, {"_id": 0}).to_list(MASTER_FETCH_LIMIT)
        for m in masters:
            if m.get("id") in have or m.get("active") is False:
                continue
            _min_qty = _num(m.get("min_stock_qty"))
            rows.append({
                "id": None,
                "material_id": m.get("id"),
                "location_id": None,
                "qty": 0.0, "total_qty": 0.0, "quantity": 0.0,
                "reserved_quantity": 0.0, "available_quantity": 0.0,
                "material_code": m.get("code"), "material_name": m.get("name"),
                "material_type": m.get("type"), "unit": m.get("unit"),
                "category_name": m.get("category_name") or m.get("category") or "",
                "category_code": m.get("category_code") or "",
                "color_name": m.get("color_name") or m.get("color") or "",
                "option_name": m.get("option_name") or "",
                "option_code": m.get("option_code") or "",
                "size_code": m.get("size_code") or "",
                "variant_id": m.get("variant_id"),
                "sku": m.get("sku") or m.get("code"),
                "min_stock": m.get("min_stock", 0),
                "min_stock_qty": m.get("min_stock_qty"),
                "min_stock_percentage": m.get("min_stock_percentage"),
                "location_code": None, "location_name": None,
                "below_min": bool(_min_qty and _min_qty > 0),
                "low_stock_reason": ("Belum ada baris stok di lokasi mana pun"
                                     if _min_qty and _min_qty > 0 else None),
                "no_stock_row": True,
            })
    rows.sort(key=lambda r: (r.get("material_type") or "", r.get("material_code") or "", r.get("location_code") or ""))
    return serialize_doc(rows)


@router.get("/storage-locations")
async def list_storage_locations(request: Request):
    """FASE C — Daftar lokasi storage TERPADU untuk dropdown/filter modul Stok.
    Utamakan zona kanonik `wh_*` (source='wh_zone'); sertakan lokasi legacy
    `rahaza_locations` yang belum terpetakan. Setiap entri: {id, code, name, source, role?}."""
    await require_auth(request)
    db = get_db()
    return serialize_doc(await location_resolver.list_storage_locations(db))


@router.get("/material-stock/summary")
async def stock_summary(request: Request):
    await require_auth(request)
    db = get_db()
    pipe = [
        {"$lookup": {"from": "rahaza_materials", "localField": "material_id", "foreignField": "id", "as": "mat"}},
        {"$unwind": "$mat"},
        {"$group": {"_id": "$mat.type", "total_qty": {"$sum": "$qty"}, "count": {"$sum": 1}}},
    ]
    rows = await db.rahaza_material_stock.aggregate(pipe).to_list(MASTER_FETCH_LIMIT)
    by_type = {r["_id"]: {"total_qty": r["total_qty"], "row_count": r["count"]} for r in rows}
    # 3 kategori bisnis (Bahan/Aksesoris/Produk Jadi) — agregasi lintas tipe legacy.
    _CAT_OF = {
        "yarn": "bahan", "fabric": "bahan", "kain": "bahan", "benang": "bahan", "interlining": "bahan",
        "accessory": "aksesoris", "packaging": "aksesoris", "fg": "fg",
    }
    by_category = {
        "bahan": {"total_qty": 0.0, "row_count": 0},
        "aksesoris": {"total_qty": 0.0, "row_count": 0},
        "fg": {"total_qty": 0.0, "row_count": 0},
    }
    for _t, _v in by_type.items():
        _cat = _CAT_OF.get((_t or "").lower(), "bahan")
        by_category[_cat]["total_qty"] += float(_v["total_qty"] or 0)
        by_category[_cat]["row_count"] += int(_v["row_count"] or 0)
    stocks = await db.rahaza_material_stock.find({}, {"_id": 0}).to_list(MASTER_FETCH_LIMIT)
    mats_raw = await db.rahaza_materials.find({}, {"_id": 0}).to_list(MASTER_FETCH_LIMIT)
    mat_by_id = {m["id"]: m for m in mats_raw}
    total_by_mat: dict = {}
    for s in stocks:
        total_by_mat[s["material_id"]] = total_by_mat.get(s["material_id"], 0) + float(s.get("qty") or 0)
    low_materials = []
    for mid, total in total_by_mat.items():
        m = mat_by_id.get(mid)
        if not m:
            continue
        if m.get("min_stock") and total < float(m["min_stock"]):
            low_materials.append({"material_id": mid, "material_code": m["code"], "name": m["name"],
                                   "type": m["type"], "unit": m["unit"], "qty": total, "min_stock": m["min_stock"]})
    return {"by_type": by_type, "by_category": by_category, "low_stock_count": len(low_materials), "low_materials": low_materials}


# ──────────────────────────────────────────────────────────────────────────────
# MOVEMENT LEDGER
# ──────────────────────────────────────────────────────────────────────────────

@router.get("/material-movements")
async def list_movements(request: Request, material_id: Optional[str] = None, limit: int = 100):
    await require_auth(request)
    db = get_db()
    q = {}
    if material_id:
        q["material_id"] = material_id
    use_pagination = "page" in request.query_params
    if use_pagination:
        page, pg_limit, pg_skip = get_pagination_params(request, default_limit=50)
        total = await db.rahaza_material_movements.count_documents(q)
        rows = await db.rahaza_material_movements.find(q, {"_id": 0}).sort("created_at", -1).skip(pg_skip).limit(pg_limit).to_list(length=10000)
    else:
        rows = await db.rahaza_material_movements.find(q, {"_id": 0}).sort("created_at", -1).limit(int(limit)).to_list(500)
    m_ids = list({r["material_id"] for r in rows if r.get("material_id")})
    loc_ids = list({x for r in rows for x in (r.get("from_location_id"), r.get("to_location_id")) if x})
    mats = await db.rahaza_materials.find({"id": {"$in": m_ids}}, {"_id": 0}).to_list(MASTER_FETCH_LIMIT) if m_ids else []
    locs = await db.rahaza_locations.find({"id": {"$in": loc_ids}}, {"_id": 0}).to_list(MASTER_FETCH_LIMIT) if loc_ids else []
    l_map = {l["id"]: l for l in locs}
    missing_ids = [lid for lid in loc_ids if lid not in l_map]
    if missing_ids:
        # FASE F+: fallback nama lokasi ke SSOT `wh_zones` (bukan `warehouse_locations` yg di-drop).
        wh_locs = await db.wh_zones.find({"id": {"$in": missing_ids}}, {"_id": 0}).to_list(MASTER_FETCH_LIMIT)
        for wl in wh_locs:
            l_map[wl["id"]] = {"id": wl["id"], "name": wl.get("name") or wl.get("code")}
    m_map = {m["id"]: m for m in mats}
    for r in rows:
        m = m_map.get(r.get("material_id")) or {}
        r["material_code"] = m.get("code")
        r["material_name"] = m.get("name")
        r["unit"] = m.get("unit")
        r["from_location_name"] = (l_map.get(r.get("from_location_id")) or {}).get("name")
        r["to_location_name"]   = (l_map.get(r.get("to_location_id")) or {}).get("name")
    if use_pagination:
        return paginated_response(serialize_doc(rows), total, page, pg_limit)
    return serialize_doc(rows)


# ──────────────────────────────────────────────────────────────────────────────
# OPERATIONS (receive / transfer / adjust)
# ──────────────────────────────────────────────────────────────────────────────

@router.post("/material-receive")
async def material_receive(request: Request):
    user = await _require_admin(request)
    db = get_db()
    body = await request.json()
    material_id = body.get("material_id")
    location_id = body.get("location_id")
    qty = float(body.get("qty") or 0)
    if not (material_id and location_id) or qty <= 0:
        raise HTTPException(400, "material_id, location_id, qty(>0) wajib diisi.")
    mat = await db.rahaza_materials.find_one({"id": material_id}, {"_id": 0})
    if not mat:
        raise HTTPException(404, "Material tidak ditemukan.")
    # FASE C — dual-read tulisan: terima id lokasi LAMA (rahaza_locations) MAUPUN
    # BARU (wh_zones/wh_positions) selama transisi.
    if not await location_resolver.location_exists(db, location_id):
        raise HTTPException(404, "Location tidak ditemukan.")
    _mtype = (mat.get("type") or "").lower()
    try:
        cost_in = float(body.get("unit_cost") or 0)
    except (TypeError, ValueError):
        raise HTTPException(400, "unit_cost harus berupa angka.")
    if cost_in < 0:
        raise HTTPException(400, "unit_cost tidak boleh negatif.")
    # 2026-11-06 (Tahap 2, keputusan owner): penerimaan manual TANPA PO hanya boleh berharga bila diisi
    # Keuangan — harga ini menjadi nilai persediaan & HPP rata-rata (sama dengan GR tanpa PO). Peran lain
    # tetap boleh menerima barang; nilainya memakai HPP master yang ada.
    if cost_in > 0:
        from core.purchase_returns import is_finance
        if not is_finance(user):
            raise HTTPException(403, "Harga penerimaan manual hanya boleh diisi Keuangan. Kosongkan harga "
                                     "(barang dinilai HPP yang ada), atau minta Keuangan mencatat penerimaan ini.")
    # Stok SEBELUM barang masuk — dasar rata-rata bergerak (dibaca sebelum `add`, sama dgn GR).
    qty_before_receipt = float(await stock_service.get_onhand(material_id, db=db) or 0)
    await stock_service.add(
        material_id, location_id, qty,
        meta={"material_type": _mtype or None, "material_code": mat.get("code"),
              "material_name": mat.get("name"), "unit": mat.get("unit"),
              "ownership": "cv_da",
              "inventory_category": "fg_internal" if _mtype == "fg" else "raw_material"},
        ref={"source": "material_receive", "ref_type": body.get("ref_type") or "receiving", "ref_id": body.get("ref_id")},
        actor={"id": str(user.get("id") or ""), "email": user.get("email", "")},
        db=db,
    )
    # 2026-11-02 (audit g.md No.26 kebocoran #2) — penerimaan bernilai lewat jalur ini
    # memperbarui HPP master dengan RATA-RATA BERGERAK, sama seperti Penerimaan Barang (GR,
    # warehouse.py). Dulu HPP tetap (uji: 55.000, seharusnya 55.735,29) padahal jurnalnya
    # memakai harga masuk. FG dikecualikan: nilainya lewat lapisan HPP batch, bukan unit_cost.
    cost_result = None
    if cost_in > 0 and _mtype != "fg":
        try:
            from core import accessory_valuation
            cost_result = await accessory_valuation.apply_receipt_cost(
                db, material_id, qty, cost_in, qty_before=qty_before_receipt,
                actor={"id": user.get("id"), "name": user.get("name", "")},
                notes=f"Penerimaan Material (Stok & Pergerakan){' · ' + str(body.get('ref_id')) if body.get('ref_id') else ''}")
        except Exception as e:  # noqa: BLE001 — HPP tidak boleh menggagalkan penerimaan
            log.error(f"material-receive HPP gagal (material_id={material_id}): {e}")
    mv = await _log_movement(db, user,
        type="receive", material_id=material_id, qty=qty,
        unit_cost=cost_in,
        from_location_id=None, to_location_id=location_id,
        ref_type=body.get("ref_type") or "receiving", ref_id=body.get("ref_id") or None,
        notes=body.get("notes") or "",
    )
    if cost_result is not None:
        # 2026-11-06 (Tahap 2, butir 7): stok lama bernilai 0 ikut dinilai harga ini → jurnal koreksi
        from core import purchase_costing
        cost_result["wac_gap"] = await purchase_costing.post_receipt_wac_gap(
            db, material_id=material_id, cost_result=cost_result, qty_in=qty, cost_in=cost_in,
            source_ref=f"mrcv:{mv.get('id')}",
            memo=f"Nilai ulang stok lama {mat.get('code') or material_id} oleh penerimaan manual", user=user)
    await log_activity(user["id"], user.get("name", ""), f"receive:{qty}", "rahaza.material", material_id)
    posting_result = None
    # 13 Des 2026 (Pengadaan Fase 4): barang masuk TANPA penerimaan PO tidak boleh mengkredit "Hutang belum ditagih"
    # (GRNI) — tidak akan pernah ada tagihan dari penerimaan yang membersihkannya. Dijurnal sebagai penyesuaian stok;
    # pembelian wajib lewat PO → Gudang › Penerimaan.
    mv = {**mv, "lawan_jurnal": "penyesuaian"}
    if mv.get("id"):
        await db.rahaza_material_movements.update_one({"id": mv["id"]}, {"$set": {"lawan_jurnal": "penyesuaian"}})
    try:
        posting_result = await post_inventory_receive(db, mv, user)
    except Exception as e:
        log.exception("Inventory receive auto-post failed")
        posting_result = {"ok": False, "error": str(e)}
    mv_refresh = await db.rahaza_material_movements.find_one({"id": mv["id"]}, {"_id": 0})
    mv_refresh["_posting_result"] = posting_result
    if cost_result is not None:
        mv_refresh["_cost_result"] = cost_result
    return serialize_doc(mv_refresh)


@router.post("/material-transfer")
async def material_transfer(request: Request):
    user = await _require_admin(request)
    db = get_db()
    body = await request.json()
    material_id = body.get("material_id")
    from_loc = body.get("from_location_id")
    to_loc = body.get("to_location_id")
    qty = float(body.get("qty") or 0)
    if not (material_id and from_loc and to_loc) or qty <= 0:
        raise HTTPException(400, "material_id, from_location_id, to_location_id, qty(>0) wajib.")
    if from_loc == to_loc:
        raise HTTPException(400, "Lokasi asal dan tujuan tidak boleh sama.")
    # 2026-11-02 (No.18): lokasi tujuan harus ada — jangan membuat baris stok di lokasi fiktif.
    if not await location_resolver.location_exists(db, to_loc):
        raise HTTPException(400, "Lokasi tujuan tidak ditemukan di Struktur Gudang.")
    # 2026-11-06 (Tahap 2, paket gudang): stok karantina/terblokir dan stok yang ter-reserve
    # tidak boleh ikut ditransfer (dulu hanya qty fisik yang dicek).
    from core import stock_transfer
    try:
        _blk = await stock_transfer.blocked_ids(db)
        await stock_transfer.assert_destination(db, to_loc, blocked=_blk)
        await stock_transfer.assert_movable(db, material_id, from_loc, qty, blocked=_blk)
    except stock_transfer.TransferError as e:
        raise HTTPException(400, str(e))
    # 28 Nov 2026: KAIN dipindah per ROLL UTUH (stok = isi gulungan) — roll ikut pindah lokasi.
    from core import fabric_roll_engine as _fre
    mat = await db.rahaza_materials.find_one({"id": material_id}, {"_id": 0})
    rolls = await _fre.check_move(db, mat, body.get("roll_ids") or [], qty, from_location_id=from_loc) \
        if _fre.per_roll(mat) else []
    try:
        await stock_service.move(
            material_id, from_loc, to_loc, qty,
            ref={"source": "material_transfer"},
            actor={"id": str(user.get("id") or ""), "email": user.get("email", "")},
            db=db,
        )
    except stock_service.InsufficientStock as e:
        raise HTTPException(400, f"Stok tidak cukup di lokasi asal (tersedia: {e.available}).")
    mv = await _log_movement(db, user,
        type="transfer", material_id=material_id, qty=qty,
        from_location_id=from_loc, to_location_id=to_loc,
        ref_type="transfer", ref_id=None, notes=body.get("notes") or "",
    )
    if rolls:
        to = await db.rahaza_locations.find_one({"id": to_loc}, {"_id": 0, "name": 1, "code": 1}) or {}
        done = await _fre.move_rolls(db, rolls, to_location_id=to_loc, to_location_name=to.get("name") or to.get("code") or "",
                                     ref={"type": "material_transfer", "id": mv["id"], "number": ""}, user=user)
        await db.rahaza_material_movements.update_one({"id": mv["id"]}, {"$set": {
            "roll_nos": [d["roll_no"] for d in done]}})
        mv["roll_nos"] = [d["roll_no"] for d in done]
    return serialize_doc(mv)


@router.get("/material-stock/{material_id}/rolls")
async def material_stock_rolls(material_id: str, request: Request, location_id: str = ""):
    """28 Nov 2026: roll terbuka satu kain (untuk Penyesuaian & Pindah lokasi yang wajib menunjuk roll).
    `per_roll=false` = barang ini tidak dilacak per roll (form tidak perlu pemilih roll)."""
    await require_auth(request)
    db = get_db()
    from core import fabric_roll_engine as _fre
    mat = await db.rahaza_materials.find_one({"id": material_id}, {"_id": 0})
    if not mat:
        raise HTTPException(404, "Barang tidak ditemukan di master.")
    if not _fre.per_roll(mat):
        return {"material_id": material_id, "per_roll": False, "rolls": []}
    q = {"material_id": material_id, "status": {"$in": _fre.OPEN_STATUSES}}
    rows = await db[_fre.ROLLS].find(q, {"_id": 0}).sort("roll_no", 1).to_list(1000)
    if location_id:
        rows = [r for r in rows if (r.get("location_id") or "") in ("", location_id)]
    keep = ("id", "roll_no", "uom", "color_lot", "location_id", "location_name", "position_barcode", "status")
    return {"material_id": material_id, "per_roll": True, "unit": _fre.roll_uom(mat.get("unit")),
            "rolls": [{**{k: r.get(k) for k in keep}, "remaining": round(_fre.remaining_of(r), 3),
                       "total": round(_fre.total_of(r), 3)} for r in rows if _fre.remaining_of(r) > 0]}


@router.get("/material-adjust/hpp")
async def material_adjust_hpp(request: Request, material_id: str):
    """18 Nov 2026 (owner: "kok tidak bisa barang jadi"): HPP rata-rata yang dipakai Tambah qty bila nilai per
    satuan dikosongkan — barang jadi dari WAC (`fg_cost_layers.wac_state`, TANPA menulis apa pun), bahan &
    aksesoris dari master. Dulu layar hanya membaca `unit_cost` master; barang jadi yang WAC-nya belum
    diinisialisasi terbaca Rp0 sehingga selalu "wajib diisi" padahal server punya HPP-nya."""
    await require_auth(request)
    db = get_db()
    mat = await db.rahaza_materials.find_one({"id": material_id}, {"_id": 0})
    if not mat:
        raise HTTPException(404, "Barang tidak ditemukan di master.")
    from routes.rahaza_posting import inventory_kind
    kind = inventory_kind(mat)
    if kind == "fg":
        from core import fg_cost_layers as fcl
        st = await fcl.wac_state(db, material_id, init=False)
        return {"material_id": material_id, "kind": kind, "unit_cost": float(st.get("unit_cost") or 0),
                "source": st.get("source")}
    return {"material_id": material_id, "kind": kind, "unit_cost": float(mat.get("unit_cost") or 0),
            "source": "master"}


@router.post("/material-adjust")
async def material_adjust(request: Request):
    user = await _require_admin(request)
    db = get_db()
    body = await request.json()
    return serialize_doc(await apply_material_adjust(
        db, user, material_id=body.get("material_id"), location_id=body.get("location_id"),
        delta=float(body.get("qty") or 0), reason=body.get("reason") or "",
        source=body.get("source"), unit_cost=body.get("unit_cost"), rolls=body.get("rolls"),
        roll_reductions=body.get("roll_reductions")))


# 18 Nov 2026 (owner: "tambahan fitur input qty di portal gudang jadi bisa menambahkan qty tanpa dari produksi"):
# TAMBAH QTY = penyesuaian tambah dengan SUMBER + NILAI per pcs (keputusan owner: nilai diisi staf, kosong = HPP
# rata-rata; langsung masuk stok). Sumber menentukan lawan jurnal persediaan:
#   stok_lama  → ekuitas saldo awal (sama dengan layar Saldo Awal & opname stok awal) — barang lama belum tercatat
#   ditemukan  → 5-1950 Selisih persediaan (sama dengan penyesuaian tambah biasa) — ketemu saat hitung ulang
TAMBAH_SUMBER = {"stok_lama": "Stok lama belum tercatat", "ditemukan": "Ditemukan saat hitung ulang"}


async def _tambah_unit_cost(db, mat: dict, kind: str, unit_cost, actor: dict) -> float:
    """Nilai per pcs untuk tambah qty: isian staf (> 0), selain itu HPP rata-rata saat ini; 0 ⇒ ditolak."""
    try:
        uc = float(unit_cost) if unit_cost not in (None, "") else 0.0
    except (TypeError, ValueError):
        raise HTTPException(400, "Nilai per pcs harus berupa angka.")
    if uc < 0:
        raise HTTPException(400, "Nilai per pcs tidak boleh negatif.")
    if uc > 0:
        return uc
    if kind == "fg":
        from core import fg_cost_layers as fcl
        uc = float((await fcl.wac_state(db, mat["id"], actor=actor))["unit_cost"] or 0)
    else:
        uc = float(mat.get("unit_cost") or 0)
    if uc <= 0:
        raise HTTPException(400, f"{mat.get('code') or mat.get('name') or 'Barang ini'} belum punya HPP rata-rata — "
                                 "isi nilai per pcs.")
    return uc


async def apply_material_adjust(db, user: dict, *, material_id, location_id, delta: float, reason: str,
                                extra: dict | None = None, source: str | None = None, unit_cost=None,
                                rolls=None, roll_reductions=None) -> dict:
    """SATU mesin penyesuaian stok manual: stok + kartu stok (`stock_service`) + mutasi + jurnal.

    2026-11-06 (pola P8): dipakai juga oleh `POST /api/wms/stock/unified/adjust` (Viewer Stok). Dulu jalur itu
    menulis `rahaza_material_stock` langsung — tanpa kartu stok, tanpa jurnal persediaan, tanpa cek
    lokasi — sehingga stok dan buku besar berselisih (aturan: stok = GL).
    """
    if not (material_id and location_id) or delta == 0:
        raise HTTPException(400, "material_id, location_id, qty (≠0) wajib.")
    # 2026-11-02 (audit g.md No.18) — dulu lokasi diketik sebagai UUID dan tidak dicek:
    # salah ketik membuat baris stok di "lokasi" yang tidak ada (stok hilang dari layar
    # per lokasi tetapi tetap terhitung di total).
    if not await location_resolver.location_exists(db, location_id):
        raise HTTPException(400, "Lokasi tidak ditemukan di Struktur Gudang — pilih lokasi dari daftar.")
    # ── TAMBAH QTY bersumber (18 Nov 2026) ──
    src = str(source or "").strip().lower() or None
    tambah = {}
    if src:
        if src not in TAMBAH_SUMBER:
            raise HTTPException(400, f"Sumber tambah qty tidak dikenal: {src}.")
        if delta <= 0:
            raise HTTPException(400, "Tambah qty: isi qty lebih dari 0.")
        mat = await db.rahaza_materials.find_one({"id": material_id}, {"_id": 0})
        if not mat:
            raise HTTPException(404, "Barang tidak ditemukan di master.")
        from routes.rahaza_posting import inventory_kind
        kind = inventory_kind(mat)
        if kind == "fg" and float(delta) != int(delta):
            raise HTTPException(400, "Qty barang jadi harus bilangan bulat (pcs).")
        uc = await _tambah_unit_cost(db, mat, kind, unit_cost, {"id": user.get("id"), "name": user.get("name", "")})
        # Kain/benang dilacak per GULUNGAN (Cutting wajib memilih roll, H-6): tambah qty menerbitkan roll juga.
        # `rolls` = isi tiap roll (satuan barang); kosong = satu roll berisi seluruh qty.
        from core import fabric_roll_engine as fre
        roll_lines = []
        if fre.is_roll_material(mat):
            try:
                isi = [float(x) for x in (rolls or [delta])]
            except (TypeError, ValueError):
                raise HTTPException(400, "Isi tiap roll harus berupa angka.")
            if not isi or any(x <= 0 for x in isi):
                raise HTTPException(400, "Isi tiap roll harus lebih dari 0.")
            if abs(sum(isi) - float(delta)) > 0.01:
                raise HTTPException(400, f"Jumlah isi roll ({sum(isi):g}) harus sama dengan qty tambah ({float(delta):g}).")
            roll_lines = [{"qty": round(x, 4)} for x in isi]
        tambah = {"kind": kind, "mat": mat, "unit_cost": uc,
                  "explicit": unit_cost not in (None, "") and float(unit_cost or 0) > 0,
                  "qty_before": float(await stock_service.get_onhand(material_id, db=db) or 0),
                  "roll_lines": roll_lines}
        if not str(reason or "").strip():
            reason = TAMBAH_SUMBER[src]
    cur = await db.rahaza_material_stock.find_one({"material_id": material_id, "location_id": location_id}) or {"qty": 0}
    if float(cur.get("qty") or 0) + delta < 0:
        raise HTTPException(400, "Penyesuaian akan membuat stok negatif.")
    # ── 28 Nov 2026 (owner: "Ya, perbaiki"): KAIN dilacak per roll — stok = isi gulungan ──
    # Kurang (rusak/hilang/koreksi) WAJIB menunjuk roll + jumlah per roll; tambah tanpa sumber menerbitkan roll
    # (isi per roll; kosong = satu roll). Divalidasi SEBELUM stok berubah.
    from core import fabric_roll_engine as _fre
    roll_plan, roll_baru, kain = None, [], None
    if not tambah:
        kain = await db.rahaza_materials.find_one({"id": material_id}, {"_id": 0})
        if _fre.per_roll(kain):
            if delta < 0:
                roll_plan = await _fre.check_reductions(db, kain, roll_reductions or [], abs(delta),
                                                        location_id=location_id)
            else:
                roll_baru = _fre.roll_lines_for_add(kain, rolls, delta)
    _actor = {"id": str(user.get("id") or ""), "email": user.get("email", "")}
    _ref = {"source": "material_adjust", "reason": reason, **({"adjust_source": src} if src else {})}
    if delta > 0:
        # 2026-11-09 (audit gudang G8): baris baru hasil penyesuaian tambah mendapat identitas (baris itu
        # sendiri bila ada, selain itu dari master) — dulu tanpa kategori ⇒ FG tak terlihat di Penjualan.
        await stock_service.add(material_id, location_id, delta, ref=_ref, actor=_actor, db=db,
                                meta=await stock_service.identity_meta(material_id, location_id, db=db))
    else:
        await stock_service.issue(material_id, location_id, abs(delta), ref=_ref, actor=_actor, db=db)
    if tambah:
        extra = {**(extra or {}), "adjust_source": src, "adjust_source_label": TAMBAH_SUMBER[src],
                 "adjust_unit_cost": tambah["unit_cost"], "unit_cost": tambah["unit_cost"],
                 "material_name": tambah["mat"].get("name"), "material_code": tambah["mat"].get("code")}
    mv = await _log_movement(db, user,
        type="adjust", material_id=material_id, qty=delta,
        from_location_id=None, to_location_id=location_id,
        ref_type="adjustment", ref_id=None, notes=reason, **(extra or {}),
    )
    if tambah:
        # Nilai per pcs ikut HPP rata-rata: barang jadi lewat lapisan biaya FG (SSOT core.fg_cost_layers), bahan &
        # aksesoris lewat rata-rata bergerak yang sama dengan penerimaan manual (core.accessory_valuation).
        _who = {"id": user.get("id"), "name": user.get("name", "")}
        if tambah["kind"] == "fg":
            from core import fg_cost_layers as fcl
            await fcl.push_layer(db, material_id=material_id, qty=int(delta), unit_cost=tambah["unit_cost"], actor=_who,
                                 ref={"type": f"tambah_{src}", "receipt_id": mv["id"], "receipt_code": TAMBAH_SUMBER[src]})
        elif tambah["explicit"]:
            from core import accessory_valuation, purchase_costing
            cost_result = await accessory_valuation.apply_receipt_cost(
                db, material_id, delta, tambah["unit_cost"], qty_before=tambah["qty_before"], actor=_who,
                notes=f"Tambah qty ({TAMBAH_SUMBER[src]})")
            await purchase_costing.post_receipt_wac_gap(
                db, material_id=material_id, cost_result=cost_result, qty_in=delta, cost_in=tambah["unit_cost"],
                source_ref=f"mvadj-wac:{mv['id']}",
                memo=f"Nilai ulang stok lama {tambah['mat'].get('code') or material_id} oleh tambah qty", user=user)
        if tambah["roll_lines"]:
            from core import fabric_roll_engine as fre
            loc = await db.rahaza_locations.find_one({"id": location_id}, {"_id": 0, "name": 1, "code": 1}) or {}
            dibuat = await fre.create_rolls_from_receipt(
                db, {"id": mv["id"], "receipt_number": "", "location_id": location_id,
                     "location_name": loc.get("name") or loc.get("code") or "", "created_at": mv.get("created_at")},
                {"id": mv["id"], "unit_price": tambah["unit_cost"], "inspection_status": "passed", "rejected_qty": 0},
                tambah["mat"], tambah["roll_lines"], user, reference_type="stock_adjust",
                note=f"Tambah qty ({TAMBAH_SUMBER[src]})")
            await db.rahaza_material_movements.update_one({"id": mv["id"]}, {"$set": {
                "roll_nos": [r.get("roll_no") for r in dibuat]}})
    if roll_plan:
        done = await _fre.apply_reductions(db, roll_plan, ref={"type": "stock_adjust", "id": mv["id"], "number": ""},
                                           user=user, notes=reason)
        await db.rahaza_material_movements.update_one({"id": mv["id"]}, {"$set": {
            "roll_nos": [d["roll_no"] for d in done], "roll_reductions": done}})
    elif roll_baru:
        loc = await db.rahaza_locations.find_one({"id": location_id}, {"_id": 0, "name": 1, "code": 1}) or {}
        dibuat = await _fre.create_rolls_from_receipt(
            db, {"id": mv["id"], "receipt_number": "", "location_id": location_id,
                 "location_name": loc.get("name") or loc.get("code") or "", "created_at": mv.get("created_at")},
            {"id": mv["id"], "unit_price": float(kain.get("unit_cost") or 0), "inspection_status": "passed",
             "rejected_qty": 0},
            kain, roll_baru, user, reference_type="stock_adjust", note=f"Penyesuaian: {reason}")
        await db.rahaza_material_movements.update_one({"id": mv["id"]}, {"$set": {
            "roll_nos": [r.get("roll_no") for r in dibuat]}})
    posting_result = None
    try:
        posting_result = await post_inventory_adjust(db, mv, user)
    except Exception as e:
        log.exception("Inventory adjust auto-post failed")
        posting_result = {"ok": False, "error": str(e)}
    mv_refresh = await db.rahaza_material_movements.find_one({"id": mv["id"]}, {"_id": 0}) or dict(mv)
    mv_refresh["_posting_result"] = posting_result
    return mv_refresh


# ──────────────────────────────────────────────────────────────────────────────
# PENGINGAT STOK MINUS (No.29a owner, 2026-11-02) — tidak memblokir apa pun.
# Job harian 07:15 WIB didaftarkan saat modul ini dimuat (sebelum penjadwal start).
# ──────────────────────────────────────────────────────────────────────────────
from core import negative_stock_reminder as _neg_reminder  # noqa: E402

_neg_reminder.register_scheduler_job()


@router.get("/material-stock/negative-reminder/preview")
async def negative_reminder_preview(request: Request):
    """Isi pengingat stok minus hari ini (tanpa mengirim)."""
    await require_auth(request)
    db = get_db()
    rows = await _neg_reminder.negative_rows(db)
    digest = _neg_reminder.build_digest(rows)
    return serialize_doc({**digest, "roles": await _neg_reminder.warehouse_roles(db)})


@router.post("/material-stock/negative-reminder/send")
async def negative_reminder_send(request: Request, force: bool = False):
    """Kirim pengingat stok minus sekarang (idempoten per hari; `force` untuk kirim ulang)."""
    await _require_admin(request)
    db = get_db()
    return serialize_doc(await _neg_reminder.send_daily_reminder(db, force=force))
