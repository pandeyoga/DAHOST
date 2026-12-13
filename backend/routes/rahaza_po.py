"""
PT Rahaza — Sprint 2.1: Purchase Order (PO) Module

Endpoints (prefix /api/rahaza):
  - GET  /purchase-orders?status=&vendor=&date_from=&date_to=
  - GET  /purchase-orders/{po_id}
  - POST /purchase-orders            → create draft PO
  - PUT  /purchase-orders/{po_id}    → update draft PO
  - POST /purchase-orders/{po_id}/submit     → submit for approval
  - POST /purchase-orders/{po_id}/approve    → approve PO (single-step default)
  - POST /purchase-orders/{po_id}/reject     → reject PO
  - POST /purchase-orders/{po_id}/cancel     → cancel PO (before received)
  - DELETE /purchase-orders/{po_id}          → delete draft PO

Status flow:
  draft → pending_approval → approved → (partially_received | fully_received)
  draft → rejected (bisa re-submit)
  any → cancelled

Sprint 2.1 Goal:
  - Receiving (GR) wajib referensi ke PO valid untuk 3-way matching
  - Approval workflow configurable (default: single-step manager approval)
"""
from fastapi import APIRouter, Request, HTTPException, Query
from database import get_db
from auth import require_auth, serialize_doc, log_activity
from utils.counters import gen_prefixed_number
from core.doc_number_policy import issue_number
from core import uom as _uom          # SSOT konversi satuan (INV-UOM-1/2)
from core import bom_uom as _bom_uom  # cakupan lebar: kemasan + global + kain
import uuid
import logging
import math
from datetime import datetime, timezone
from typing import Optional
import re
from utils.waktu import today_wib

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/rahaza", tags=["rahaza-po"])


def _uid(): return str(uuid.uuid4())
def _now(): return datetime.now(timezone.utc)


# 13 Des 2026 (Fase 2a): + "closed" = Ditutup — sisa tidak dikirim pemasok, yang sudah diterima tetap tercatat.
PO_STATUSES = ["draft", "pending_approval", "approved", "partially_received", "fully_received", "closed", "rejected",
               "cancelled"]


_PO_MANAGE_KEYS = ('purchasing.manage', 'proc.po.manage', 'warehouse.manage')
_PO_MANAGE_LEGACY = ('manager_pengadaan', 'admin_pengadaan', 'purchasing', 'admin_gudang', 'manager', 'dept_head',
                     'owner', 'admin', 'superadmin')


def _can_manage_po(user: dict) -> bool:
    """Versi boolean gerbang `_require_admin` (dipakai untuk penanda tombol)."""
    from routes.shared import PORTAL_ACCESS, can_act, lolos_centang
    roles = _PO_MANAGE_LEGACY + tuple(PORTAL_ACCESS.get('procurement', ()))
    return can_act(user, *_PO_MANAGE_KEYS, legacy_roles=roles) or lolos_centang(user)


def _baris_harga_nol(po: dict) -> list:
    """Baris PO ber-qty yang harganya masih 0 (13 Des 2026, Fase 1: PO seperti ini tidak boleh diajukan/disetujui)."""
    return [str(it.get("description") or it.get("material_code") or "baris tanpa nama")
            for it in (po.get("items") or [])
            if float(it.get("qty_ordered") or 0) > 0 and float(it.get("unit_cost") or 0) <= 0]


def _tolak_harga_nol(po: dict, aksi: str) -> None:
    nol = _baris_harga_nol(po)
    if nol:
        raise HTTPException(400, f"PO tidak bisa {aksi}: harga masih Rp0 untuk " + ", ".join(nol[:5])
                                 + (f" (+{len(nol) - 5} baris lagi)" if len(nol) > 5 else "")
                                 + ". Isi harganya dulu lewat tombol Ubah harga di detail PO.")


async def _require_admin(request: Request):
    """Boleh MENGELOLA PO (buat / ubah / ajukan / batalkan / buat GR).

    BUG 2026-08-07: daftar peran di sini ditulis sendiri —
    ("superadmin", "admin", "owner", "manager") — dan dari empat itu HANYA
    `superadmin` yang benar-benar ada di aplikasi ini. Akibatnya `admin_pengadaan`,
    `manager_pengadaan`, `purchasing`, dan `admin_gudang` TIDAK BISA membuat atau
    mengajukan PO sama sekali, padahal pintu "Purchase Order" tampil di menu
    Portal Pengadaan mereka. Sekarang memakai gerbang SSOT `routes.shared`.
    """
    from routes.shared import PORTAL_ACCESS, require_perm
    return await require_perm(
        request, 'purchasing.manage', 'proc.po.manage', 'warehouse.manage',
        legacy_roles=('manager_pengadaan', 'admin_pengadaan', 'purchasing',
                      'admin_gudang', 'manager', 'dept_head',
                      'owner', 'admin', 'superadmin')
        + tuple(PORTAL_ACCESS.get('procurement', ())),
        message='Akses ditolak: butuh izin mengelola Purchase Order.')


# ═══════════════════════════════════════════════════════════════════════════
# PERSETUJUAN PO — memakai mesin YANG SAMA dengan Permintaan Pengadaan
# (core/pr_approval.py). Menutup lubang yang DIBUKTIKAN 2026-08-07:
#
#   · `_require_approver` lama memakai daftar peran karangan sendiri
#     ("superadmin","owner","manager","production_manager","warehouse_manager");
#     hanya `superadmin` yang benar-benar ada ⇒ `direktur@` (approver TERTINGGI),
#     `finance@`, dan `gudang@` semuanya 403. Persetujuan PO MATI di praktik.
#   · TIDAK ADA larangan menyetujui PO sendiri: `admin@garment.com` terbukti
#     bisa submit LALU approve PO yang SAMA — komitmen uang ke supplier
#     sendirian, tanpa mata kedua.
#   · Satu tahap saja, tidak mengikuti nilai, tanpa notifikasi, tanpa jejak
#     audit per tahap, dan PO tidak pernah muncul di kotak persetujuan.
#   · Penolakan boleh tanpa alasan (frontend malah mengisi otomatis
#     "Tidak ada alasan"), jadi pemohon tidak pernah tahu apa yang salah.
# ═══════════════════════════════════════════════════════════════════════════

async def _po_ctx(db, po_id: str, user: dict):
    """PO + rantai + hak persetujuan user atasnya (SSOT)."""
    from core.pr_approval import (
        PO_STAGE_LABELS, PO_STAGE_ROLE_LABELS, PO_STAGE_ROLES, STAGE_DEPT,
        chain_config, eval_approval, po_chain, with_department,
    )
    po = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0})
    if not po:
        raise HTTPException(404, "PO tidak ditemukan.")
    cfg = await chain_config(db)
    chain = po_chain(po, cfg)
    stage = po.get("current_approver_stage") if po.get("status") == "pending_approval" else None
    if po.get("status") == "pending_approval" and not stage:
        stage = STAGE_DEPT
    u = await with_department(db, user)
    ev = eval_approval(po, u, chain, stage=stage, roles_map=PO_STAGE_ROLES,
                       labels=PO_STAGE_LABELS, role_labels=PO_STAGE_ROLE_LABELS)
    return po, chain, ev, cfg


async def _po_flags(db, user, pos: list):
    """Tempelkan flag izin SERVER ke daftar/detail PO.

    Frontend DILARANG menebak dari status/peran — sampai 2026-08-07 tabel PO
    merender tombol Setujui/Tolak untuk SIAPA PUN yang login (hanya digating
    `po.status === 'pending_approval'`), lalu backend membalas 403. Itu membuat
    tombol yang tampak bisa dipakai tapi selalu gagal.
    """
    from core.pr_approval import (
        PO_STAGE_LABELS, PO_STAGE_ROLE_LABELS, PO_STAGE_ROLES, STAGE_DEPT,
        chain_config, eval_approval, po_chain, with_department,
    )
    cfg = await chain_config(db)
    u = await with_department(db, user)
    role = (u.get("role") or "").lower()
    for po in pos:
        chain = po_chain(po, cfg)
        stage = po.get("current_approver_stage") if po.get("status") == "pending_approval" else None
        if po.get("status") == "pending_approval" and not stage:
            stage = STAGE_DEPT
        po.update(eval_approval(po, u, chain, stage=stage, roles_map=PO_STAGE_ROLES,
                                labels=PO_STAGE_LABELS,
                                role_labels=PO_STAGE_ROLE_LABELS))
        po["can_submit"] = po.get("status") in ("draft", "rejected")
        po["is_creator"] = bool(u.get("id")) and po.get("created_by") == u.get("id")
        po["kind"] = "po"
        po["kind_label"] = "Purchase Order"
        po["api_base"] = "/api/rahaza/purchase-orders"
        po["stage_labels_source"] = "server"
        if role in ("superadmin", "admin", "owner"):
            po["can_submit"] = po.get("status") in ("draft", "rejected")
        # 2026-11-06 (Tahap 2): harga baris PO yang sudah keluar dari draf hanya diubah Keuangan
        # 13 Des 2026 (Fase 1): PO draf/ditolak belum punya layar ubah — harga barisnya diisi lewat tombol yang
        # sama oleh pengelola PO (Pengadaan) atau Keuangan, supaya PO dari PR berharga Rp0 tidak macet.
        po["can_edit_price"] = ((po.get("status") in ("draft", "rejected") and (_can_manage_po(u) or _is_finance(u)))
                                or (po.get("status") in PRICE_LOCKED_STATUSES and _is_finance(u)))
    return pos


# 2026-11-06 (Tahap 2, keputusan owner): selama draf/ditolak Pengadaan bebas mengetik harga hasil
# negosiasi (PUT). Begitu PO diajukan, harga baris hanya diubah Keuangan — dengan alasan & jejak.
PRICE_LOCKED_STATUSES = ("pending_approval", "approved", "partially_received", "fully_received")


def _is_finance(user: dict) -> bool:
    from core.purchase_returns import is_finance  # SSOT peran Keuangan (core.roles.FINANCE_ROLES)
    return is_finance(user)


PO_DOCNUM_KEY = "rahaza_purchase_orders.po_number"


async def _gen_po_number(db, requested: str = "", *, sistem: bool = False) -> str:
    """Nomor PO: SATU PINTU kebijakan penomoran (SESI #19).

    `sistem=True` dipakai jalur yang LAHIR TANPA MANUSIA (PO massal per vendor dari
    satu permintaan): tidak ada layar tempat nomor bisa diketik, jadi jalur itu tetap
    otomatis meskipun owner menyetel MANUAL — dan itu dicatat di `catatan` registry,
    bukan disembunyikan.
    """
    if sistem:
        today = today_wib().strftime("%Y%m%d")
        return await gen_prefixed_number(db, "rahaza_purchase_orders", "po_number",
                                         f"PO-{today}-", 3, config_key=PO_DOCNUM_KEY)
    return await issue_number(db, PO_DOCNUM_KEY, requested=requested)


async def _enrich_po(db, po):
    """Enrich PO dengan data master LENGKAP: material, supplier, dan satuan.

    2026-08-06 (Portal Pengadaan) — versi lama HANYA membaca `rahaza_materials`
    sehingga:
      · item free-form hasil PR→PO (tanpa `material_id`) tampil tanpa nama/satuan
        (kolom kosong di UI — keluhan "tidak lengkap mengambil collection"),
      · `unit` selalu ditimpa satuan DASAR material sehingga satuan beli
        (karton/bungkus) yang dipilih pembeli hilang dari tampilan,
      · nama/kode supplier tidak pernah diresolusi dari master.
    Versi ini menambal ketiganya sekaligus dan tetap kompatibel ke belakang.
    """
    if not po:
        return po

    items = po.get("items") or []

    # ── Master material (SSOT) ──────────────────────────────────────────────
    m_ids = list({it["material_id"] for it in items if it.get("material_id")})
    mats = await db.rahaza_materials.find(
        {"id": {"$in": m_ids}}, {"_id": 0}).to_list(len(m_ids) + 5) if m_ids else []
    m_map = {m["id"]: m for m in mats}

    # ── Master supplier (SSOT) ─────────────────────────────────────────────
    sup = None
    if po.get("supplier_id"):
        sup = await db.rahaza_suppliers.find_one(
            {"id": po["supplier_id"]},
            {"_id": 0, "id": 1, "code": 1, "name": 1, "phone": 1, "email": 1,
             "address": 1, "npwp": 1, "payment_terms": 1, "payment_term_days": 1,
             "currency": 1, "lead_time_days": 1, "is_active": 1, "bank_accounts": 1},
        )
    if not sup and (po.get("vendor_name") or "").strip():
        # PO lama (pra-master): resolusi lewat nama ternormalisasi supaya UI tetap
        # bisa menampilkan kode supplier tanpa harus migrasi dulu.
        try:
            from routes.procurement_suppliers import name_key as _nk
            sup = await db.rahaza_suppliers.find_one(
                {"name_key": _nk(po["vendor_name"])},
                {"_id": 0, "id": 1, "code": 1, "name": 1, "phone": 1, "email": 1,
                 "address": 1, "npwp": 1, "payment_terms": 1, "payment_term_days": 1,
                 "currency": 1, "lead_time_days": 1, "is_active": 1, "bank_accounts": 1},
            )
        except Exception:
            sup = None
    po["supplier"] = sup or None
    po["supplier_code"] = (sup or {}).get("code") or po.get("supplier_code")
    po["supplier_name"] = (sup or {}).get("name") or po.get("vendor_name") or ""
    po["supplier_linked"] = bool(sup)
    po["payment_terms"] = po.get("payment_terms") or (sup or {}).get("payment_terms")
    po["currency"] = po.get("currency") or (sup or {}).get("currency") or "IDR"

    for it in items:
        m = m_map.get(it.get("material_id")) or {}
        base = _uom.base_uom_of(m) if m else (it.get("base_uom") or "")
        it["material_code"] = m.get("code") or it.get("material_code") or ""
        it["material_name"] = (m.get("name") or it.get("material_name")
                               or it.get("description") or "")
        it["material_type"] = m.get("type") or it.get("material_type") or ""
        it["material_linked"] = bool(m)
        it["base_uom"] = base or it.get("base_uom") or ""
        # `unit` (lama) = satuan DASAR; satuan beli ada di `uom`
        it["unit"] = base or it.get("unit") or ""
        it["uom"] = it.get("uom") or base or it.get("unit") or ""
        it["uom_factor"] = float(it.get("uom_factor") or 1)
        qty_base = float(it.get("qty_ordered") or 0)
        f = it["uom_factor"] or 1
        if it.get("qty_input") in (None, ""):
            it["qty_input"] = round(qty_base / f, 6) if f else qty_base
        if it.get("unit_cost_input") in (None, ""):
            it["unit_cost_input"] = round(float(it.get("unit_cost") or 0) * f, 4)
        it["qty_received_input"] = round(float(it.get("qty_received") or 0) / f, 6) if f else 0.0
        it["qty_remaining"] = max(0.0, round(qty_base - float(it.get("qty_received") or 0), 4))
        it["subtotal"] = round(qty_base * float(it.get("unit_cost") or 0), 2)
        if m:
            it["stock_unit_cost"] = float(m.get("unit_cost") or 0)
        # Label satuan siap tampil: "10 ktn (1.440 pcs)"
        if it["uom"] and base and it["uom"] != base and f != 1:
            it["qty_label"] = (f"{it['qty_input']:g} {it['uom']} "
                               f"({qty_base:g} {base})")
        else:
            it["qty_label"] = f"{qty_base:g} {base or it['uom']}"

    return po


async def _norm_po_items(db, raw_items):
    """Normalisasi + validasi item PO **dengan konversi satuan SSOT**.

    Kontrak baru (mendukung satuan beli berjenjang):
      Input  : {material_id?, description?, uom, qty_input|qty_ordered,
                unit_cost_input|unit_cost, notes}
      Disimpan:
        qty_input, unit_cost_input, uom, uom_factor   → apa yang pembeli lihat/cetak
        qty_ordered  = qty_input × uom_factor          → SATUAN DASAR (INV-UOM-2)
        unit_cost    = unit_cost_input ÷ uom_factor    → per SATUAN DASAR (INV-UOM-1)

    Item tanpa `material_id` (free-form dari PR: jasa, sewa, aset) TETAP diterima
    — sebelumnya dibuang diam-diam oleh `if not mid: continue` sehingga PO hasil
    PR bisa kehilangan barisnya.
    """
    raw_items = raw_items or []
    ids = [it.get("material_id") for it in raw_items if it.get("material_id")]
    mats = await db.rahaza_materials.find(
        {"id": {"$in": list(set(ids))}}, {"_id": 0}).to_list(len(ids) + 5) if ids else []
    m_map = {m["id"]: m for m in mats}
    # 2026-11-07 (Tahap 6, PG1): barang jadi tidak dibeli — semua jalur PO (manual, dari PR, impor CSV) ditolak
    from core.procurement_guards import finished_goods_error
    fg_err = finished_goods_error(mats, "PO pembelian")
    if fg_err:
        raise HTTPException(400, fg_err)

    cleaned = []
    for it in raw_items:
        mid = it.get("material_id") or None
        mat = m_map.get(mid) if mid else None
        if mid and not mat:
            raise HTTPException(400, f"Material ID tidak ditemukan: {mid}")

        desc = (it.get("description") or it.get("name") or "").strip()
        if not mid and not desc:
            continue  # baris kosong

        base = _uom.base_uom_of(mat) if mat else (
            _bom_uom.norm_unit(it.get("uom") or it.get("unit")) or "pcs")
        uom_in = _bom_uom.norm_unit(it.get("uom") or it.get("unit") or base) or base

        # Faktor konversi ke satuan dasar
        if mat:
            try:
                factor, source = _bom_uom.factor_to_base(mat, uom_in)
            except _uom.UomError as e:
                raise HTTPException(
                    400, f"{mat.get('code') or mid}: {e}")
        else:
            # free-form: satuan bebas, tidak ada master → faktor 1 (satuan = dasar)
            factor, source = 1.0, "freeform"

        # qty: utamakan qty_input (satuan beli); fallback qty_ordered (satuan dasar)
        if it.get("qty_input") not in (None, ""):
            qty_input = float(it.get("qty_input") or 0)
            qty_base = qty_input * factor
        else:
            qty_base = float(it.get("qty_ordered") or 0)
            qty_input = qty_base / factor if factor else qty_base
        if qty_base <= 0:
            continue

        # harga: utamakan unit_cost_input (per satuan beli)
        if it.get("unit_cost_input") not in (None, ""):
            cost_input = float(it.get("unit_cost_input") or 0)
            cost_base = cost_input / factor if factor else cost_input
        else:
            cost_base = float(it.get("unit_cost") or 0)
            cost_input = cost_base * factor
        if cost_base < 0:
            raise HTTPException(400, "Harga tidak boleh negatif.")

        # 13 Des 2026 (Fase 2b): baris ASET (tanpa master barang) tercatat ke Manajemen Aset saat diterima
        jenis_baris = {}
        if it.get("item_type") == "asset" and not mid:
            jenis_baris = {"item_type": "asset", "asset_category": it.get("asset_category") or "lain-lain"}
        elif it.get("item_type") == "service" and not mid:
            # 13 Des 2026 (Fase 4): baris JASA — tidak lewat Gudang; selesai dicatat Pengadaan → biaya + tagihan
            jenis_baris = {"item_type": "service", "akun_biaya": it.get("akun_biaya") or ""}
        cleaned.append({
            "id": it.get("id") or _uid(),
            "material_id": mid,
            **jenis_baris,
            "description": desc or (mat or {}).get("name") or "",
            "specification": (it.get("specification") or "").strip(),
            # tampilan / cetak (satuan beli)
            "uom": uom_in,
            "uom_factor": round(float(factor), 8),
            "uom_source": source,
            "qty_input": round(qty_input, 6),
            "unit_cost_input": round(cost_input, 4),
            # perhitungan (satuan dasar) — INV-UOM-1 & INV-UOM-2
            "base_uom": base,
            "qty_ordered": round(qty_base, 4),
            "qty_received": round(float(it.get("qty_received") or 0), 4),
            "unit_cost": round(cost_base, 6),
            "subtotal": round(qty_base * cost_base, 2),
            "notes": it.get("notes") or "",
        })
    return cleaned


# ── Termin bayar & PPN di PO (27 Nov 2026, owner: "saat pembelian tidak ada penentuan termin") ──────────────
# Dulu termin diam-diam diambil dari master pemasok (bawaan NET 30) dan PPN baru muncul saat faktur dibuat (PO
# Rp18 jt → tagihan Rp19,98 jt). Kini keduanya ditentukan DI PO: bawaan dari master pemasok, boleh diubah per PO,
# lalu dipakai tagihan otomatis saat barang diterima (core.hutang_otomatis).
PPN_STANDAR = 11.0


def _termin_po(body: dict, cur: dict, sup: dict | None) -> dict:
    """{payment_terms, payment_term_days}: isian PO → PO tersimpan → master pemasok → NET 30."""
    from routes.procurement_suppliers import PAYMENT_TERM_DAYS
    isian = str(body.get("payment_terms") or "").strip().lower()
    if isian and isian not in PAYMENT_TERM_DAYS:
        raise HTTPException(400, f"Termin pembayaran '{body.get('payment_terms')}' tidak dikenal.")
    for kode in (isian, cur.get("payment_terms"), (sup or {}).get("payment_terms"), "net30"):
        kode = str(kode or "").strip().lower()
        if kode in PAYMENT_TERM_DAYS:
            out = {"payment_terms": kode, "payment_term_days": PAYMENT_TERM_DAYS[kode]}
            if kode == "dp":
                # 13 Des 2026 (Fase 2a): DP x% di muka, sisa tempo N hari setelah barang diterima
                try:
                    pct = float(body.get("dp_pct") if body.get("dp_pct") not in (None, "") else (cur.get("dp_pct") or 50))
                    hari = int(body.get("payment_term_days") if body.get("payment_term_days") not in (None, "")
                               else (cur.get("payment_term_days") or PAYMENT_TERM_DAYS[kode]))
                except (TypeError, ValueError):
                    raise HTTPException(400, "Persen DP dan hari tempo harus angka.")
                if not 0 < pct < 100:
                    raise HTTPException(400, "Persen DP harus di antara 1 dan 99.")
                if not 0 <= hari <= 180:
                    raise HTTPException(400, "Hari tempo sisa pembayaran harus 0–180.")
                out.update({"dp_pct": round(pct, 2), "payment_term_days": hari})
            return out
    return {"payment_terms": "net30", "payment_term_days": 30}


def _ppn_po(body: dict, cur: dict, supplier_pkp) -> float:
    """PPN % PO: isian PO → PO tersimpan → pemasok PKP (11%) / non-PKP (0%)."""
    if body.get("tax_pct") not in (None, ""):
        try:
            v = float(body["tax_pct"])
        except (TypeError, ValueError):
            raise HTTPException(400, "PPN harus berupa angka persen.")
        if not 0 <= v <= 100:
            raise HTTPException(400, "PPN harus antara 0 dan 100 persen.")
        return round(v, 2)
    if cur.get("tax_pct") is not None:
        return float(cur["tax_pct"])
    return PPN_STANDAR if supplier_pkp else 0.0


async def _lokasi_kirim(db, body: dict, cur: dict | None = None) -> dict:
    """13 Des 2026 (Fase 2a, owner: "kenapa mengisi lagi alamat?"): yang dipilih di PO adalah GUDANG/LOKASI tujuan
    kiriman (dari daftar lokasi stok), bukan alamat pemasok yang diketik ulang. Dipakai juga sebagai lokasi bawaan
    penerimaan barang."""
    lid = str((body or {}).get("lokasi_kirim_id") or "").strip()
    if not lid:
        cur = cur or {}
        return {k: cur.get(k) for k in ("lokasi_kirim_id", "lokasi_kirim_name") if cur.get(k)}
    from core import location_resolver
    lok = next((x for x in await location_resolver.list_storage_locations(db) if str(x.get("id")) == lid), None)
    if not lok:
        raise HTTPException(400, "Lokasi kirim tidak dikenal — pilih dari daftar gudang/lokasi.")
    nama = " - ".join(x for x in (lok.get("code"), lok.get("name")) if x) or lid
    return {"lokasi_kirim_id": lid, "lokasi_kirim_name": nama}


def _nilai_po(items: list, tax_pct: float) -> dict:
    """Nilai PO: `total_value` = sebelum PPN (DPP, tetap dipakai rantai persetujuan & laporan lama)."""
    sub = round(sum(float(i["qty_ordered"]) * float(i["unit_cost"]) for i in items), 2)
    ppn = round(sub * float(tax_pct or 0) / 100, 2)
    return {"total_value": sub, "tax_pct": float(tax_pct or 0), "tax_amount": ppn, "grand_total": round(sub + ppn, 2)}


async def _resolve_supplier(db, body: dict, *, current: dict | None = None) -> dict:
    """Resolusi supplier PO dari master (SSOT).

    Menerima `supplier_id` (disarankan) ATAU `vendor_name` (kompatibilitas lama).
    Bila hanya nama dikirim dan namanya cocok dengan master (name_key) → ditautkan
    otomatis. Bila tidak cocok, PO tetap bisa dibuat (tidak memblokir alur lama)
    tetapi ditandai `supplier_linked=False` agar bisa dibersihkan lewat migrasi.
    """
    from routes.procurement_suppliers import name_key as _nk
    cur = current or {}
    sid = (body.get("supplier_id") if "supplier_id" in body else cur.get("supplier_id")) or ""
    sid = str(sid).strip()
    sup = None
    if sid:
        sup = await db.rahaza_suppliers.find_one({"id": sid}, {"_id": 0})
        if not sup:
            raise HTTPException(400, f"Supplier {sid} tidak ditemukan di master.")
        if sup.get("is_active") is False:
            raise HTTPException(400, f"Supplier {sup.get('name')} sudah tidak aktif.")
    else:
        nm = (body.get("vendor_name") if "vendor_name" in body else cur.get("vendor_name")) or ""
        nm = str(nm).strip()
        if nm:
            sup = await db.rahaza_suppliers.find_one({"name_key": _nk(nm)}, {"_id": 0})

    if sup:
        primary_bank = next((b for b in (sup.get("bank_accounts") or [])
                             if b.get("is_primary")), None) or \
            (sup.get("bank_accounts") or [None])[0]
        primary_contact = next((c for c in (sup.get("contacts") or [])
                                if c.get("is_primary")), None) or \
            (sup.get("contacts") or [None])[0]
        return {
            "supplier_id": sup["id"],
            "supplier_code": sup.get("code"),
            "vendor_name": sup.get("name") or "",
            "vendor_contact": (body.get("vendor_contact")
                               or (primary_contact or {}).get("phone")
                               or sup.get("phone") or ""),
            "vendor_address": (body.get("vendor_address") or sup.get("address") or ""),
            "vendor_npwp": sup.get("npwp") or "",
            **_termin_po(body, cur, sup),
            "supplier_pkp": (sup.get("tax_type") or "ppn") == "ppn",
            "currency": sup.get("currency") or "IDR",
            "supplier_bank": primary_bank or None,
        }

    nm = (body.get("vendor_name") if "vendor_name" in body else cur.get("vendor_name")) or ""
    return {
        "supplier_id": None,
        "supplier_code": None,
        "vendor_name": str(nm).strip(),
        "vendor_contact": body.get("vendor_contact") or cur.get("vendor_contact") or "",
        "vendor_address": body.get("vendor_address") or cur.get("vendor_address") or "",
        **_termin_po(body, cur, None),
        "currency": body.get("currency") or cur.get("currency") or "IDR",
    }


# ── PO CRUD ────────────────────────────────────────────────────────────────────

@router.get("/purchase-orders")
async def list_pos(
    request: Request,
    status: Optional[str] = None,
    vendor: Optional[str] = None,
    supplier_id: Optional[str] = None,
    search: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=500),
    paginate: bool = Query(False, description="true → bentuk {items, pagination}"),
):
    user = await require_auth(request)
    db = get_db()
    q = {}
    if status:
        if status not in PO_STATUSES:
            raise HTTPException(400, f"Status harus salah satu: {PO_STATUSES}")
        q["status"] = status
    if supplier_id:
        q["supplier_id"] = supplier_id
    if vendor:
        q["vendor_name"] = {"$regex": re.escape(vendor), "$options": "i"}
    if search:
        rx = {"$regex": re.escape(search), "$options": "i"}
        q["$or"] = [{"po_number": rx}, {"vendor_name": rx}, {"supplier_code": rx},
                    {"from_pr_number": rx}]
    if date_from:
        q["po_date"] = q.get("po_date", {})
        q["po_date"]["$gte"] = date_from
    if date_to:
        q["po_date"] = q.get("po_date", {})
        q["po_date"]["$lte"] = date_to

    total = await db.rahaza_purchase_orders.count_documents(q)
    cur = db.rahaza_purchase_orders.find(q, {"_id": 0}).sort("created_at", -1)
    if paginate:
        cur = cur.skip((page - 1) * limit).limit(limit)
        rows = await cur.to_list(limit)
    else:
        rows = await cur.to_list(500)

    for po in rows:
        await _enrich_po(db, po)
        po["item_count"] = len(po.get("items") or [])
        po.update(_nilai_po([{"qty_ordered": i.get("qty_ordered") or 0, "unit_cost": i.get("unit_cost") or 0}
                             for i in (po.get("items") or [])], po.get("tax_pct") or 0))
        po["total_received"] = round(sum(float(i.get("qty_received") or 0) for i in (po.get("items") or [])), 4)
        po["received_pct"] = round(
            (po["total_received"] / sum(float(i.get("qty_ordered") or 0)
                                        for i in (po.get("items") or [])) * 100), 2
        ) if sum(float(i.get("qty_ordered") or 0) for i in (po.get("items") or [])) else 0.0

    # 13 Des 2026 (Fase 2a): dua jalur — Penerimaan & Pembayaran — dihitung dengan dua kueri untuk semua baris.
    from core import pengadaan_alur as alur
    _jalur = await alur.jalur_banyak(db, rows)
    _selisih: dict = {}
    if rows:
        from core.kasus_penerimaan import KOLEKSI as _KASUS
        async for k in db[_KASUS].find(
                {"po_id": {"$in": [r.get("id") for r in rows]}, "status": "menunggu"}, {"_id": 0, "po_id": 1}):
            _selisih[k["po_id"]] = _selisih.get(k["po_id"], 0) + 1
    for po in rows:
        po["jalur"] = _jalur.get(po.get("id"))
        po["selisih_menunggu"] = _selisih.get(po.get("id"), 0)
    # Flag izin dari SERVER (SSOT). Tabel PO dulu merender Setujui/Tolak untuk
    # SIAPA PUN yang login lalu backend membalas 403 — tombol yang tampak bisa
    # dipakai tapi selalu gagal.
    await _po_flags(db, user, rows)
    if paginate:
        return serialize_doc({
            "items": rows,
            "pagination": {"page": page, "page_size": limit, "total": total,
                           "total_pages": max(1, math.ceil(total / limit))},
        })
    return serialize_doc(rows)


@router.get("/purchase-orders/{po_id}")
async def get_po(po_id: str, request: Request):
    await require_auth(request)
    db = get_db()
    po = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0})
    if not po:
        raise HTTPException(404, "PO tidak ditemukan.")
    await _enrich_po(db, po)
    from core import pengadaan_alur as alur
    po["jalur"] = (await alur.jalur_banyak(db, [po])).get(po_id)
    # Flag izin dari SERVER (SSOT) supaya UI tidak menebak dari status/peran.
    from auth import require_auth as _ra
    await _po_flags(db, await _ra(request), [po])
    return serialize_doc(po)


@router.post("/purchase-orders")
async def create_po(request: Request):
    """Buat PO draft.

    Body:
      supplier_id            (str, disarankan — pilih dari Master Supplier)
      vendor_name            (str, kompatibilitas lama; dipakai bila supplier_id kosong)
      po_date, expected_delivery_date, notes
      items: [{material_id?, description?, uom, qty_input, unit_cost_input, notes}]
    """
    user = await _require_admin(request)
    db = get_db()
    body = await request.json()

    sup_fields = await _resolve_supplier(db, body)
    if not sup_fields.get("supplier_id") and not sup_fields.get("vendor_name"):
        raise HTTPException(400, "supplier_id (Master Supplier) atau vendor_name wajib diisi.")

    items = await _norm_po_items(db, body.get("items"))
    if not items:
        raise HTTPException(400, "Minimal 1 item (material master atau item bebas).")

    nilai = _nilai_po(items, _ppn_po(body, {}, sup_fields.get("supplier_pkp")))
    # 13 Des 2026 (Fase 1): klik ganda "Buat PO" pernah melahirkan 3 PO kembar dalam 24 detik. PO draf yang SAMA
    # persis (pembuat, pemasok, baris) dalam 2 menit terakhir ditolak dan nomornya disebutkan.
    sidik = sorted((str(i.get("material_id") or i.get("description") or ""), round(float(i.get("qty_ordered") or 0), 4),
                    round(float(i.get("unit_cost") or 0), 6)) for i in items)
    from datetime import timedelta as _td
    async for _p in db.rahaza_purchase_orders.find(
            {"created_by": user["id"], "status": "draft", "created_at": {"$gte": _now() - _td(minutes=2)},
             "supplier_id": sup_fields.get("supplier_id"), "vendor_name": sup_fields.get("vendor_name")},
            {"_id": 0, "po_number": 1, "items": 1}):
        if sorted((str(i.get("material_id") or i.get("description") or ""), round(float(i.get("qty_ordered") or 0), 4),
                   round(float(i.get("unit_cost") or 0), 6)) for i in (_p.get("items") or [])) == sidik:
            raise HTTPException(409, f"PO yang sama persis baru saja dibuat ({_p.get('po_number')}). Buka PO itu dari "
                                     "daftar; tidak perlu membuat lagi.")
    # 12 Nov 2026 (K-M2): pengaman Merchandiser — bahan yang (menurut BOM) hanya dipakai model lambat/mati wajib
    # beralasan (HTTP 428 + `alasan_merchandiser`). PO dari PR (`/requests/{id}/create-po`) sudah diperiksa di PR.
    from core import merchandiser as mc
    m_temuan, m_alasan = await mc.jaga(db, langkah="po_bahan", alasan=body.get("alasan_merchandiser"), user=user,
                                       hari_ini=today_wib(), material_ids=[i.get("material_id") for i in items])

    doc = {
        "id": _uid(),
        "po_number": await _gen_po_number(db, (body.get("po_number") or "").strip()),
        **sup_fields,
        "po_date": body.get("po_date") or today_wib().isoformat(),
        "expected_delivery_date": body.get("expected_delivery_date") or None,
        **(await _lokasi_kirim(db, body)),
        "items": items,
        **nilai,
        "status": "draft",
        "notes": body.get("notes") or "",
        "approval_flow_key": body.get("approval_flow_key") or "single_step",  # configurable
        "approvals": [],  # list of {user_id, user_name, approved_at, step}
        "created_by": user["id"],
        "created_by_name": user.get("name", ""),
        "created_at": _now(),
        "updated_at": _now(),
    }
    if m_temuan:
        doc["merchandiser_events"] = [mc.jejak("po_bahan", m_temuan, m_alasan, user)]
    await db.rahaza_purchase_orders.insert_one(doc)
    await log_activity(user["id"], user.get("name", ""), "create", "rahaza.po", doc["po_number"])
    await _enrich_po(db, doc)
    return serialize_doc(doc)


@router.put("/purchase-orders/{po_id}")
async def update_po(po_id: str, request: Request):
    """Update draft PO."""
    user = await _require_admin(request)
    db = get_db()
    po = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0})
    if not po:
        raise HTTPException(404, "PO tidak ditemukan.")
    if po.get("status") not in ("draft", "rejected"):
        raise HTTPException(400, f"Hanya PO Draft/Rejected yang bisa diedit. Status saat ini: {po.get('status')}")
    
    body = await request.json()
    upd = {"updated_at": _now()}

    if "supplier_id" in body or "vendor_name" in body:
        upd.update(await _resolve_supplier(db, body, current=po))
    if "vendor_contact" in body:
        upd["vendor_contact"] = body["vendor_contact"]
    if "vendor_address" in body:
        upd["vendor_address"] = body["vendor_address"]
    if "po_date" in body:
        upd["po_date"] = body["po_date"]
    if "expected_delivery_date" in body:
        upd["expected_delivery_date"] = body["expected_delivery_date"]
    if "lokasi_kirim_id" in body:
        upd.update(await _lokasi_kirim(db, body, po))
    if "notes" in body:
        upd["notes"] = body["notes"]
    if "payment_terms" in body and "supplier_id" not in body and "vendor_name" not in body:
        upd.update(_termin_po(body, po, None))
    m_temuan, m_alasan = [], ""
    if "items" in body or "tax_pct" in body or "supplier_id" in body:
        pkp = upd.get("supplier_pkp", po.get("supplier_pkp"))
        tax = _ppn_po(body, {} if "supplier_id" in body and "tax_pct" not in body else po, pkp)
        upd.update(_nilai_po(po.get("items") or [], tax))
    if "items" in body:
        items = await _norm_po_items(db, body["items"])
        if not items:
            raise HTTPException(400, "Minimal 1 item (material master atau item bebas).")
        upd["items"] = items
        upd.update(_nilai_po(items, upd.get("tax_pct", po.get("tax_pct") or 0)))
        # 12 Nov 2026 (K-M2): hanya bahan yang BARU ditambahkan ke draf yang diperiksa pengaman Merchandiser.
        from core import merchandiser as mc
        m_temuan, m_alasan = await mc.jaga(db, langkah="po_bahan", alasan=body.get("alasan_merchandiser"),
                                           user=user, hari_ini=today_wib(),
                                           material_ids=mc.bahan_baru(po.get("items"), items))

    await db.rahaza_purchase_orders.update_one({"id": po_id}, {"$set": upd})
    if m_temuan:
        await mc.catat(db, "rahaza_purchase_orders", po_id, "po_bahan", m_temuan, m_alasan, user)
    await log_activity(user["id"], user.get("name", ""), "update", "rahaza.po", po["po_number"])
    out = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0})
    await _enrich_po(db, out)
    return serialize_doc(out)


async def _require_po_finance(request: Request) -> dict:
    """Gerbang Keuangan untuk harga PO (peran SSOT `core.roles.FINANCE_ROLES` + izin fin.ap.manage)."""
    user = await require_auth(request)
    if not _is_finance(user):
        raise HTTPException(403, "Harga baris PO yang sudah diajukan hanya bisa diubah Keuangan.")
    return user


@router.post("/purchase-orders/{po_id}/items/{item_id}/price")
async def change_po_line_price(po_id: str, item_id: str, request: Request):
    """2026-11-06 (Tahap 2): Keuangan mengubah harga SATU baris PO yang sudah keluar dari draf.

    Body: {unit_cost_input (per satuan beli PO) | unit_cost (per satuan dasar), reason (wajib)}.
    Harga baru berlaku untuk qty yang BELUM diterima (GR draf/inspeksi ikut diperbarui; GR yang dikonfirmasi
    selalu memakai harga PO saat itu). Qty yang sudah diterima tetap bernilai harga lama — selisihnya dengan
    faktur pemasok masuk HPP saat faktur dijurnal (`core.purchase_costing`). Setiap perubahan tercatat di
    `price_changes` PO (siapa, kapan, harga lama → baru, alasan) dan log aktivitas."""
    user = await require_auth(request)
    db = get_db()
    body = await request.json()
    reason = str(body.get("reason") or "").strip()
    po = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0})
    if not po:
        raise HTTPException(404, "PO tidak ditemukan.")
    draf = po.get("status") in ("draft", "rejected")
    if draf:
        # 13 Des 2026 (Fase 1): PO draf/ditolak — pengelola PO (Pengadaan) atau Keuangan mengisi harga hasil
        # negosiasi; alasan tidak wajib karena PO belum diajukan.
        if not (_can_manage_po(user) or _is_finance(user)):
            raise HTTPException(403, "Akses ditolak: butuh izin mengelola Purchase Order.")
        reason = reason or "Harga diisi saat PO masih draf"
    else:
        if not _is_finance(user):
            raise HTTPException(403, "Harga baris PO yang sudah diajukan hanya bisa diubah Keuangan.")
        if not reason:
            raise HTTPException(400, "Alasan perubahan harga wajib diisi (mis. hasil negosiasi ulang, salah ketik).")
    if not draf and po.get("status") not in PRICE_LOCKED_STATUSES:
        raise HTTPException(400, f"PO berstatus {po.get('status')} — harganya tidak bisa diubah lagi.")
    items = list(po.get("items") or [])
    idx = next((i for i, it in enumerate(items) if it.get("id") == item_id), None)
    if idx is None:
        raise HTTPException(404, "Baris PO tidak ditemukan.")
    it = dict(items[idx])
    factor = float(it.get("uom_factor") or 1) or 1.0
    try:
        if body.get("unit_cost_input") not in (None, ""):
            new_input = float(body["unit_cost_input"])
            new_base = new_input / factor
        else:
            new_base = float(body.get("unit_cost"))
            new_input = new_base * factor
    except (TypeError, ValueError):
        raise HTTPException(400, "Harga baru harus berupa angka.")
    if new_base < 0:
        raise HTTPException(400, "Harga tidak boleh negatif.")
    old_base = float(it.get("unit_cost") or 0)
    if abs(new_base - old_base) < 1e-9:
        raise HTTPException(400, "Harga baru sama dengan harga sekarang.")
    if new_base > old_base and po.get("status") in STATUS_HARGA_NAIK_PERLU_SETUJU:
        # 13 Des 2026 (Fase 4, K4): kenaikan harga PO yang sudah disetujui = usulan; berlaku setelah kelebihannya
        # disetujui ulang (rantai menurut nilai kenaikan, selaras D2). Penurunan harga langsung berlaku.
        return await _usulkan_kenaikan_harga(db, po, it, new_base, new_input, reason, user)
    return await _terapkan_harga_baris(db, po, item_id, new_base, new_input, reason, user)


STATUS_HARGA_NAIK_PERLU_SETUJU = ("approved", "partially_received", "fully_received")


async def _terapkan_harga_baris(db, po: dict, item_id: str, new_base: float, new_input: float, reason: str,
                                user: dict, ekstra: dict | None = None):
    """Tulis harga baru satu baris PO + jejak `price_changes` + GR draf ikut (dipakai ubah harga langsung dan
    usulan kenaikan yang sudah disetujui penuh)."""
    po_id = po["id"]
    items = list(po.get("items") or [])
    idx = next((i for i, x in enumerate(items) if x.get("id") == item_id), None)
    if idx is None:
        raise HTTPException(404, "Baris PO tidak ditemukan.")
    it = dict(items[idx])
    factor = float(it.get("uom_factor") or 1) or 1.0
    old_base = float(it.get("unit_cost") or 0)
    it.update({"unit_cost": round(new_base, 6), "unit_cost_input": round(new_input, 4),
               "subtotal": round(float(it.get("qty_ordered") or 0) * new_base, 2)})
    items[idx] = it
    change = {"id": _uid(), "po_item_id": item_id,
              "material_id": it.get("material_id"), "description": it.get("description") or "",
              "old_unit_cost": round(old_base, 6), "new_unit_cost": round(new_base, 6),
              "old_unit_cost_input": round(old_base * factor, 4), "new_unit_cost_input": round(new_input, 4),
              "uom": it.get("uom") or it.get("base_uom") or "", "reason": reason,
              "qty_received_at_change": round(float(it.get("qty_received") or 0), 4),
              "by_id": user.get("id"), "by_name": user.get("name", ""), "by_role": user.get("role", ""),
              "at": _now(), **(ekstra or {})}
    nilai = _nilai_po([{"qty_ordered": i.get("qty_ordered") or 0, "unit_cost": i.get("unit_cost") or 0} for i in items],
                      po.get("tax_pct") or 0)
    res = await db.rahaza_purchase_orders.update_one(
        {"id": po_id, "status": po.get("status")},
        {"$set": {"items": items, **nilai, "updated_at": _now()},
         "$push": {"price_changes": change}})
    if not res.matched_count:
        raise HTTPException(409, "PO sedang diubah pengguna lain — muat ulang lalu ulangi.")
    # GR yang belum dikonfirmasi menampilkan harga PO terbaru (saat konfirmasi harga PO dibaca ulang)
    async for gr in db.warehouse_receiving.find({"po_id": po_id, "status": {"$in": ["draft", "inspecting"]}},
                                                {"_id": 0, "id": 1, "items": 1}):
        g_items = gr.get("items") or []
        touched = False
        for li in g_items:
            if li.get("po_item_id") == item_id:
                li["unit_cost"] = round(new_base, 6)
                li["unit_price"] = round(new_base, 6)
                touched = True
        if touched:
            from core.purchase_returns import gr_line_price
            pending = [li.get("sku") or li.get("material_name") or li.get("product_name") or "?" for li in g_items
                       if (li.get("material_id") or li.get("item_type") == "asset") and gr_line_price(li) <= 0]
            await db.warehouse_receiving.update_one({"id": gr["id"], "status": {"$in": ["draft", "inspecting"]}},
                                                    {"$set": {"items": g_items, "updated_at": _now(),
                                                              "awaiting_finance_price": bool(pending),
                                                              "price_pending_lines": pending[:20]}})
    await log_activity(user["id"], user.get("name", ""), "change_price", "rahaza.po",
                       f"{po.get('po_number')} · {it.get('description') or it.get('material_id')} "
                       f"{old_base:g} → {new_base:g} · {reason}")
    out = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0})
    await _enrich_po(db, out)
    await _po_flags(db, user, [out])
    return serialize_doc(out)


async def _usulkan_kenaikan_harga(db, po: dict, it: dict, new_base: float, new_input: float, reason: str, user: dict):
    """Kenaikan harga baris PO yang sudah disetujui → usulan menunggu persetujuan (belum mengubah PO)."""
    from core.pr_approval import (PO_STAGE_LABELS, PO_STAGE_ROLES, chain_config, compute_chain,
                                  notify_stage_approvers)
    if any(u.get("status") == "menunggu" and u.get("po_item_id") == it.get("id") for u in po.get("usulan_harga") or []):
        raise HTTPException(409, "Kenaikan harga baris ini masih menunggu persetujuan — putuskan dulu yang itu.")
    factor = float(it.get("uom_factor") or 1) or 1.0
    old_base = float(it.get("unit_cost") or 0)
    tax = float(po.get("tax_pct") or 0)
    kenaikan = round((new_base - old_base) * float(it.get("qty_ordered") or 0) * (1 + tax / 100), 2)
    rantai = compute_chain(kenaikan, await chain_config(db))
    us = {"id": _uid(), "po_item_id": it.get("id"), "description": it.get("description") or "",
          "old_unit_cost": round(old_base, 6), "new_unit_cost": round(new_base, 6),
          "old_unit_cost_input": round(old_base * factor, 4), "new_unit_cost_input": round(new_input, 4),
          "uom": it.get("uom") or it.get("base_uom") or "", "reason": reason, "kenaikan": kenaikan,
          "rantai": rantai, "tahap": rantai[0] if rantai else None, "langkah": [], "status": "menunggu",
          "by_id": user.get("id"), "by_name": user.get("name", ""), "by_role": user.get("role", ""), "at": _now()}
    res = await db.rahaza_purchase_orders.update_one(
        {"id": po["id"], "status": po.get("status")},
        {"$push": {"usulan_harga": us}, "$set": {"updated_at": _now()}})
    if not res.matched_count:
        raise HTTPException(409, "PO sedang diubah pengguna lain — muat ulang lalu ulangi.")
    try:
        await notify_stage_approvers(
            db, {**po, "requested_by": user.get("id"), "kenaikan": kenaikan}, us["tahap"], rantai,
            module_id="proc-purchase-orders", number=po.get("po_number", ""),
            title=f"Kenaikan harga PO {po.get('po_number', '')}", kind_label="Kenaikan harga PO",
            roles_map=PO_STAGE_ROLES, labels=PO_STAGE_LABELS, value_field="kenaikan")
    except Exception as e:  # noqa: BLE001 — notifikasi tidak boleh menggagalkan usulan
        log.warning(f"notifikasi kenaikan harga PO {po.get('po_number')} gagal: {e}")
    await log_activity(user["id"], user.get("name", ""), "usul_kenaikan_harga", "rahaza.po",
                       f"{po.get('po_number')} · {us['description']} {old_base:g} → {new_base:g} · {reason}")
    out = await db.rahaza_purchase_orders.find_one({"id": po["id"]}, {"_id": 0})
    await _enrich_po(db, out)
    await _po_flags(db, user, [out])
    out["usulan_harga_baru"] = us
    return serialize_doc(out)


async def _nilai_usulan(db, po: dict, us: dict, user: dict) -> dict:
    """Hak user atas tahap aktif usulan kenaikan harga — gerbang yang SAMA dengan persetujuan PO."""
    from core.pr_approval import (PO_STAGE_LABELS, PO_STAGE_ROLE_LABELS, PO_STAGE_ROLES, eval_approval,
                                  with_department)
    doc = {**po, "requested_by": us.get("by_id"), "approval_steps": us.get("langkah") or []}
    return eval_approval(doc, await with_department(db, user), us.get("rantai") or [], stage=us.get("tahap"),
                         roles_map=PO_STAGE_ROLES, labels=PO_STAGE_LABELS, role_labels=PO_STAGE_ROLE_LABELS)


@router.get("/purchase-orders/{po_id}/usulan-harga")
async def list_usulan_harga(po_id: str, request: Request):
    """Usulan kenaikan harga PO ini + hak user memutuskan tahap aktifnya."""
    from core.pr_approval import PO_STAGE_LABELS
    user = await require_auth(request)
    db = get_db()
    po = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0})
    if not po:
        raise HTTPException(404, "PO tidak ditemukan.")
    out = []
    for us in po.get("usulan_harga") or []:
        us = dict(us)
        us["tahap_label"] = PO_STAGE_LABELS.get(us.get("tahap"), us.get("tahap") or "")
        if us.get("status") == "menunggu":
            ev = await _nilai_usulan(db, po, us, user)
            us["bisa_putuskan"], us["alasan_tidak_bisa"] = bool(ev["can_approve"]), ev.get("blocked_reason") or ""
        out.append(us)
    return serialize_doc({"items": out})


@router.post("/purchase-orders/{po_id}/usulan-harga/{uid}/{aksi}")
async def putuskan_usulan_harga(po_id: str, uid: str, aksi: str, request: Request):
    """Setujui / tolak SATU tahap usulan kenaikan harga. Tahap terakhir disetujui → harga baru berlaku."""
    from core.pr_approval import PO_STAGE_LABELS, next_stage_after
    if aksi not in ("setujui", "tolak"):
        raise HTTPException(404, "Aksi tidak dikenal.")
    user = await require_auth(request)
    db = get_db()
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    catatan = str((body or {}).get("comment") or (body or {}).get("catatan") or "").strip()
    po = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0})
    if not po:
        raise HTTPException(404, "PO tidak ditemukan.")
    daftar = [dict(u) for u in po.get("usulan_harga") or []]
    us = next((u for u in daftar if u.get("id") == uid), None)
    if not us:
        raise HTTPException(404, "Usulan kenaikan harga tidak ditemukan.")
    if us.get("status") != "menunggu":
        raise HTTPException(400, "Usulan ini sudah diputuskan.")
    if aksi == "tolak" and len(catatan) < 3:
        raise HTTPException(400, "Alasan penolakan wajib diisi.")
    ev = await _nilai_usulan(db, po, us, user)
    if not ev["can_approve"]:
        raise HTTPException(403, ev.get("blocked_reason") or "Anda tidak berhak memutuskan tahap ini.")
    tahap = us.get("tahap")
    us.setdefault("langkah", []).append({
        "stage": tahap, "action": "approved" if aksi == "setujui" else "rejected",
        "action_label": f"{'Disetujui' if aksi == 'setujui' else 'Ditolak'} — {PO_STAGE_LABELS.get(tahap, tahap)}",
        "actor_id": user.get("id"), "actor_name": user.get("name", ""), "comment": catatan,
        "override": bool(ev.get("is_override")), "timestamp": _now().isoformat()})
    nxt = next_stage_after(us.get("rantai") or [], tahap) if aksi == "setujui" else None
    if aksi == "tolak":
        us["status"] = "ditolak"
    elif nxt:
        us["tahap"] = nxt
    else:
        us.update({"status": "disetujui", "tahap": None})
    res = await db.rahaza_purchase_orders.update_one({"id": po_id, "updated_at": po.get("updated_at")},
                                                     {"$set": {"usulan_harga": daftar, "updated_at": _now()}})
    if not res.matched_count:
        raise HTTPException(409, "PO baru saja diubah pengguna lain — muat ulang lalu ulangi.")
    await log_activity(user["id"], user.get("name", ""), f"kenaikan_harga:{aksi}", "rahaza.po",
                       f"{po.get('po_number')} · {us.get('description')}")
    if us["status"] == "disetujui":
        fresh = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0})
        if fresh.get("status") not in PRICE_LOCKED_STATUSES:
            raise HTTPException(400, f"PO berstatus {fresh.get('status')} — harga tidak bisa diubah lagi.")
        return await _terapkan_harga_baris(
            db, fresh, us["po_item_id"], us["new_unit_cost"], us["new_unit_cost_input"], us.get("reason") or "",
            user, ekstra={"by_id": us.get("by_id"), "by_name": us.get("by_name"), "by_role": us.get("by_role") or "",
                          "usulan_id": uid, "disetujui_oleh": user.get("name", "")})
    out = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0})
    await _enrich_po(db, out)
    await _po_flags(db, user, [out])
    return serialize_doc(out)


async def _lepas_pr_dari_po(db, po: dict, user: dict, sebab: str) -> None:
    """PO dari PR dibatalkan/dihapus/ditutup → qty yang belum diterima kembali "belum dipesan" di PR-nya dan status
    PR disinkronkan (Fase 1: PR tidak macet; Fase 2a: PR boleh punya beberapa PO)."""
    from core import pengadaan_alur as alur
    await alur.kembalikan_sisa_ke_pr(db, po, sebab, user)


@router.delete("/purchase-orders/{po_id}")
async def delete_po(po_id: str, request: Request):
    """Delete draft PO."""
    user = await _require_admin(request)
    db = get_db()
    po = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0})
    if not po:
        raise HTTPException(404, "PO tidak ditemukan.")
    if po.get("status") not in ("draft", "rejected"):
        raise HTTPException(400, "Hanya PO Draft/Rejected yang bisa dihapus.")
    # 13 Des 2026 (Fase 1): uang muka yang masih ada tidak boleh ikut hilang bersama PO-nya.
    from core.uang_muka_pemasok import sisa_po
    _sisa_um = await sisa_po(db, po_id)
    if _sisa_um > 0.009:
        raise HTTPException(409, f"PO ini masih punya uang muka Rp {_sisa_um:,.0f} di pemasok. Kembalikan atau batalkan "
                                 "uang mukanya dulu di detail PO.")
    res = await db.rahaza_purchase_orders.delete_one({"id": po_id, "status": po.get("status")})
    if not res.deleted_count:
        raise HTTPException(409, "PO ini baru saja diproses pengguna lain — muat ulang lalu periksa statusnya.")
    await _lepas_pr_dari_po(db, po, user, "dihapus")
    await log_activity(user["id"], user.get("name", ""), "delete", "rahaza.po", po["po_number"])
    return {"status": "deleted"}


# ── PO Approval Workflow ───────────────────────────────────────────────────────

@router.post("/purchase-orders/{po_id}/submit")
async def submit_po(po_id: str, request: Request):
    """Ajukan PO untuk persetujuan (draft → pending_approval).

    Rantai tahapnya DIBEKUKAN di sini berdasarkan nilai PO + ambang yang diatur
    owner, jadi mengubah ambang tidak menggeser PO yang sudah berjalan.
    """
    from core.pr_approval import (
        PO_STAGE_LABELS, PO_STAGE_ROLE_LABELS, PO_STAGE_ROLES, STAGE_DEPT,
        chain_config, notify_stage_approvers, po_chain,
    )
    user = await _require_admin(request)
    db = get_db()
    po = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0})
    if not po:
        raise HTTPException(404, "PO tidak ditemukan.")
    if po.get("status") not in ("draft", "rejected"):
        raise HTTPException(400, f"Hanya PO Draft/Rejected yang bisa diajukan. Status: {po.get('status')}")
    _tolak_harga_nol(po, "diajukan")

    cfg = await chain_config(db)
    # Rantai dihitung dari dokumen TANPA `approval_chain` lama supaya pengajuan
    # ulang setelah ditolak memakai nilai terbaru.
    chain = po_chain({k: v for k, v in po.items() if k != "approval_chain"}, cfg)
    step = {
        "id": _uid(), "step": "submit", "stage": None,
        "actor_id": user["id"],
        "actor_name": user.get("name", "") or user.get("email", ""),
        "actor_role": (user.get("role") or "").lower(),
        "action": "submitted", "action_label": "Diajukan", "comment": "",
        "timestamp": _now().isoformat(),
    }
    res = await db.rahaza_purchase_orders.update_one(
        {"id": po_id, "status": po.get("status")},   # 2026-11-06 (pola P9)
        {"$set": {
            "status": "pending_approval",
            "submitted_at": _now(),
            "submitted_by": user["id"],
            # WAJIB untuk pemisahan wewenang: mesin persetujuan memakai
            # `requested_by` untuk menolak "pembuat menyetujui sendiri".
            "requested_by": po.get("created_by") or user["id"],
            "approval_chain": chain,
            "approval_thresholds": dict(cfg),
            "current_approver_stage": STAGE_DEPT,
            "approval_steps": [step],
            "rejected_reason": None,
            "updated_at": _now(),
        }}
    )
    if not res.matched_count:
        raise HTTPException(409, "PO ini baru saja diproses pengguna lain — muat ulang lalu periksa statusnya.")
    after = {**po, "status": "pending_approval", "approval_chain": chain}
    await notify_stage_approvers(
        db, after, STAGE_DEPT, chain, module_id="proc-purchase-orders",
        number=po.get("po_number", ""),
        title=f"PO ke {po.get('vendor_name') or 'supplier'}",
        kind_label="Purchase Order", roles_map=PO_STAGE_ROLES,
        labels=PO_STAGE_LABELS, value_field="total_value")
    await log_activity(user["id"], user.get("name", ""), "submit", "rahaza.po", po["po_number"])
    out = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0})
    await _enrich_po(db, out)
    await _po_flags(db, user, [out])
    out["stage_label"] = PO_STAGE_LABELS.get(STAGE_DEPT, "")
    out["next_approver_label"] = PO_STAGE_ROLE_LABELS.get(STAGE_DEPT, "")
    out["total_stages"] = len(chain)
    return serialize_doc(out)


@router.post("/purchase-orders/{po_id}/approve")
async def approve_po(po_id: str, request: Request):
    """Setujui SATU TAHAP persetujuan PO.

    Gerbangnya `core.pr_approval.eval_approval` (SSOT): peran tahap, larangan
    menyetujui PO sendiri, larangan satu orang menyetujui dua tahap, dan
    override admin yang TERCATAT.
    """
    from core.pr_approval import (
        PO_STAGE_LABELS, PO_STAGE_ROLES, next_stage_after, notify_requester,
        notify_stage_approvers,
    )
    user = await require_auth(request)
    db = get_db()
    po, chain, ev, _cfg = await _po_ctx(db, po_id, user)
    if po.get("status") != "pending_approval":
        raise HTTPException(400, f"Hanya PO Menunggu Persetujuan yang bisa disetujui. Status: {po.get('status')}")
    _tolak_harga_nol(po, "disetujui")
    if not ev["can_approve"]:
        raise HTTPException(403, ev["blocked_reason"]
                            or "Akses ditolak: Anda tidak berhak menyetujui PO ini.")
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    comment = (body.get("comment") or body.get("notes") or "").strip()

    stage = ev["stage"]
    nxt = next_stage_after(chain, stage)
    label = f"Disetujui — {PO_STAGE_LABELS.get(stage, stage)}"
    if ev["is_override"]:
        label += " (override admin)"
    step = {
        "id": _uid(), "step": stage, "stage": stage,
        "actor_id": user["id"],
        "actor_name": user.get("name", "") or user.get("email", ""),
        "actor_role": (user.get("role") or "").lower(),
        "action": "approved", "action_label": label, "comment": comment,
        "override": bool(ev["is_override"]),
        "override_reasons": list(ev["override_reasons"]),
        "timestamp": _now().isoformat(),
    }
    upd = {"current_approver_stage": nxt, "approval_chain": chain, "updated_at": _now()}
    if not nxt:
        upd.update({"status": "approved", "approved_at": _now(),
                    "approved_by": user["id"]})
    # 2026-11-06 (pola P9): status & tahap aktif di filter — klik ganda tidak mencatat tahap yang sama
    # dua kali, dan setuju/tolak bersamaan tidak saling menimpa.
    res = await db.rahaza_purchase_orders.update_one(
        {"id": po_id, "status": "pending_approval", "current_approver_stage": po.get("current_approver_stage")},
        {"$set": upd, "$push": {"approval_steps": step,
                                               "approvals": {
                                                   "user_id": user["id"],
                                                   "user_name": user.get("name", ""),
                                                   "approved_at": _now(),
                                                   "step": stage}}})
    if not res.matched_count:
        raise HTTPException(409, "PO ini baru saja diproses pengguna lain — muat ulang lalu periksa statusnya.")
    after = {**po, **upd}
    if nxt:
        await notify_stage_approvers(
            db, after, nxt, chain, module_id="proc-purchase-orders",
            number=po.get("po_number", ""),
            title=f"PO ke {po.get('vendor_name') or 'supplier'}",
            kind_label="Purchase Order", roles_map=PO_STAGE_ROLES,
            labels=PO_STAGE_LABELS, value_field="total_value")
    else:
        try:   # 13 Des 2026 (Fase 3a): PO disetujui → nomor penerimaannya lahir (gagal = dibuat saat kedatangan pertama)
            await pastikan_nomor_penerimaan(db, po_id)
        except Exception as e:  # noqa: BLE001 — persetujuan tidak boleh gagal karena penomoran
            log.warning(f"nomor penerimaan PO {po_id} belum dibuat: {e}")
        await notify_requester(
            db, after, severity="success", module_id="proc-purchase-orders",
            number=po.get("po_number", ""),
            title="Purchase Order Anda disetujui penuh",
            body=(f"{po.get('po_number', '')} — {po.get('vendor_name', '')}\n"
                  "Semua tahap persetujuan selesai. Langkah berikutnya: "
                  "kirim ke supplier & catat penerimaan barang."))
    await log_activity(user["id"], user.get("name", ""),
                       f"approve:{stage}", "rahaza.po", po["po_number"])
    out = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0})
    await _enrich_po(db, out)
    await _po_flags(db, user, [out])
    out["stage_approved"] = stage
    out["next_stage"] = nxt
    out["next_stage_label"] = PO_STAGE_LABELS.get(nxt, "") if nxt else ""
    out["override"] = bool(ev["is_override"])
    return serialize_doc(out)


@router.get("/purchase-orders/{po_id}/timeline")
async def po_timeline(po_id: str, request: Request):
    """Jejak audit persetujuan PO: siapa, tahap apa, kapan, komentar, override."""
    user = await require_auth(request)
    db = get_db()
    po, _chain, ev, _cfg = await _po_ctx(db, po_id, user)
    return serialize_doc({
        "steps": po.get("approval_steps", []),
        "current_status": po.get("status"),
        "chain": ev["chain"], "approval_chain": ev["approval_chain"],
        "total_stages": ev["total_stages"], "stage": ev["stage"],
        "stage_label": ev["stage_label"],
        "next_approver_label": ev["next_approver_label"],
    })


@router.post("/purchase-orders/{po_id}/reject")
async def reject_po(po_id: str, request: Request):
    """Tolak PO (pending_approval → rejected). ALASAN WAJIB."""
    from core.pr_approval import PO_STAGE_LABELS, notify_requester
    user = await require_auth(request)
    db = get_db()
    po, _chain, ev, _cfg = await _po_ctx(db, po_id, user)
    if po.get("status") != "pending_approval":
        raise HTTPException(400, f"Hanya PO Menunggu Persetujuan yang bisa ditolak. Status: {po.get('status')}")
    if not ev["can_reject"]:
        raise HTTPException(403, ev["blocked_reason"]
                            or "Akses ditolak: Anda tidak berhak menolak PO ini.")
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    reason = (body.get("reason") or body.get("comment") or "").strip()
    if not reason:
        raise HTTPException(400, "Alasan penolakan wajib diisi agar pembuat PO tahu "
                                 "apa yang harus diperbaiki.")
    label = f"Ditolak — {PO_STAGE_LABELS.get(ev['stage'], ev['stage'] or '')}"
    if ev["is_override"]:
        label += " (override admin)"
    step = {
        "id": _uid(), "step": ev["stage"], "stage": ev["stage"],
        "actor_id": user["id"],
        "actor_name": user.get("name", "") or user.get("email", ""),
        "actor_role": (user.get("role") or "").lower(),
        "action": "rejected", "action_label": label, "comment": reason,
        "override": bool(ev["is_override"]),
        "override_reasons": list(ev["override_reasons"]),
        "timestamp": _now().isoformat(),
    }
    res = await db.rahaza_purchase_orders.update_one(
        {"id": po_id, "status": "pending_approval",   # 2026-11-06 (pola P9)
         "current_approver_stage": po.get("current_approver_stage")},
        {"$set": {"status": "rejected", "rejected_at": _now(),
                  "rejected_by": user["id"], "rejected_reason": reason,
                  "current_approver_stage": None, "updated_at": _now()},
         "$push": {"approval_steps": step}})
    if not res.matched_count:
        raise HTTPException(409, "PO ini baru saja diproses pengguna lain — muat ulang lalu periksa statusnya.")
    await notify_requester(
        db, {**po, "status": "rejected"}, severity="warning",
        module_id="proc-purchase-orders", number=po.get("po_number", ""),
        title="Purchase Order Anda ditolak",
        body=(f"{po.get('po_number', '')} — {po.get('vendor_name', '')}\n"
              f"Tahap: {PO_STAGE_LABELS.get(ev['stage'], '-')}\nAlasan: {reason}"))
    await log_activity(user["id"], user.get("name", ""), f"reject:{reason}", "rahaza.po", po["po_number"])
    out = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0})
    await _enrich_po(db, out)
    await _po_flags(db, user, [out])
    return serialize_doc(out)


@router.post("/purchase-orders/{po_id}/cancel")
async def cancel_po(po_id: str, request: Request):
    """Cancel PO (any status except fully_received → cancelled)."""
    user = await _require_admin(request)
    db = get_db()
    body = await request.json()
    reason = body.get("reason") or "Tidak ada alasan"
    
    po = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0})
    if not po:
        raise HTTPException(404, "PO tidak ditemukan.")
    if po.get("status") == "fully_received":
        raise HTTPException(400, "PO yang sudah fully received tidak bisa di-cancel.")
    if po.get("status") == "cancelled":
        raise HTTPException(400, "PO sudah dibatalkan.")
    # 27 Nov 2026: uang muka yang masih tersisa harus dikembalikan/dibatalkan dulu (core.uang_muka_pemasok)
    from core.uang_muka_pemasok import sisa_po
    _sisa_um = await sisa_po(db, po_id)
    if _sisa_um > 0.009:
        raise HTTPException(409, f"PO ini masih punya uang muka Rp {_sisa_um:,.0f} di pemasok. Kembalikan atau batalkan "
                                 "uang mukanya dulu di detail PO.")
    
    # 2026-11-06 (pola P9): status di filter — tidak menimpa PO yang baru saja diterima penuh / diubah.
    res = await db.rahaza_purchase_orders.update_one(
        {"id": po_id, "status": po.get("status")},
        {
            "$set": {
                "status": "cancelled",
                "cancelled_at": _now(),
                "cancelled_by": user["id"],
                "cancelled_reason": reason,
                "updated_at": _now(),
            }
        }
    )
    if not res.matched_count:
        raise HTTPException(409, "PO ini baru saja diproses pengguna lain — muat ulang lalu periksa statusnya.")
    await _lepas_pr_dari_po(db, po, user, "dibatalkan")
    await log_activity(user["id"], user.get("name", ""), f"cancel:{reason}", "rahaza.po", po["po_number"])
    out = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0})
    await _enrich_po(db, out)
    return serialize_doc(out)


@router.post("/purchase-orders/{po_id}/close")
async def close_po(po_id: str, request: Request):
    """13 Des 2026 (Fase 2a, owner: "ada Tutup PO"): pemasok tidak mengirim sisa barang → PO DITUTUP.
    Yang sudah diterima tetap tercatat (laporan belanja, tagihan, HPP); sisa qty dibatalkan, tidak ditagih, dan
    kembali "belum dipesan" di PR asalnya. Penerimaan draf yang belum dikonfirmasi ikut dihapus.
    Body: {reason (wajib)}."""
    user = await _require_admin(request)
    db = get_db()
    body = await request.json()
    reason = str(body.get("reason") or "").strip()
    if len(reason) < 5:
        raise HTTPException(400, "Alasan menutup PO wajib diisi (mis. pemasok tidak sanggup mengirim sisa).")
    po = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0})
    if not po:
        raise HTTPException(404, "PO tidak ditemukan.")
    if po.get("status") != "partially_received":
        raise HTTPException(400, "Tutup PO hanya untuk PO yang sudah diterima sebagian. PO yang belum menerima "
                                 "barang apa pun dibatalkan saja (Batalkan PO).")
    from core.uang_muka_pemasok import sisa_po
    _sisa_um = await sisa_po(db, po_id)
    if _sisa_um > 0.009:
        raise HTTPException(409, f"PO ini masih punya uang muka Rp {_sisa_um:,.0f} yang belum terpakai tagihan. "
                                 "Kembalikan sisa uang mukanya dulu di detail PO, baru tutup PO.")
    res = await db.rahaza_purchase_orders.update_one(
        {"id": po_id, "status": "partially_received"},
        {"$set": {"status": "closed", "closed_at": _now(), "closed_by": user["id"],
                  "closed_by_name": user.get("name", ""), "closed_reason": reason, "updated_at": _now()}})
    if not res.matched_count:
        raise HTTPException(409, "PO ini baru saja diproses pengguna lain — muat ulang lalu periksa statusnya.")
    # penerimaan draf yang belum mencatat barang apa pun tidak berarti lagi
    hapus = await db.warehouse_receiving.delete_many({"po_id": po_id, "status": "draft"})
    await _lepas_pr_dari_po(db, po, user, "ditutup")
    await log_activity(user["id"], user.get("name", ""), f"close:{reason}", "rahaza.po", po["po_number"])
    out = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0})
    await _enrich_po(db, out)
    out["penerimaan_draf_dihapus"] = hapus.deleted_count
    return serialize_doc(out)


async def pastikan_nomor_penerimaan(db, po_id: str) -> str:
    """13 Des 2026 (Fase 3a, owner: "ketika PO sudah konfirm langsung buat 1 GR"): SATU nomor penerimaan per PO,
    lahir saat PO disetujui (atau saat kedatangan pertama untuk PO lama). Kedatangan = <nomor>-1, -2, …"""
    po = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0, "nomor_penerimaan": 1})
    if po and po.get("nomor_penerimaan"):
        return po["nomor_penerimaan"]
    from utils.counters import gen_prefixed_number
    nomor = await gen_prefixed_number(db, "warehouse_receiving", "receipt_number", "GR-", 5)
    await db.rahaza_purchase_orders.update_one(
        {"id": po_id, "nomor_penerimaan": {"$in": [None, ""]}}, {"$set": {"nomor_penerimaan": nomor}})
    po = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0, "nomor_penerimaan": 1}) or {}
    return po.get("nomor_penerimaan") or nomor


# ── 13 Des 2026 (Fase 4): jasa dari PO — selesai dicatat Pengadaan (tidak lewat Gudang) ───────────────────────
@router.post("/purchase-orders/{po_id}/jasa-selesai")
async def catat_jasa_selesai(po_id: str, request: Request):
    """Catat jasa yang sudah selesai dikerjakan pemasok. Body: {tanggal_transaksi?, notes?, lines:[{po_item_id, qty}]}
    (qty satuan PO). Menjadi kedatangan ke-n di nomor penerimaan PO → jurnal Dr biaya / Cr Hutang belum ditagih →
    qty PO & status PR → tagihan otomatis (PPN & termin dari PO)."""
    from core import jasa_po
    from core.tanggal_transaksi import periksa_tanggal_transaksi
    from routes.rahaza_posting import post_jasa_diterima
    user = await require_auth(request)
    if not _can_manage_po(user):
        raise HTTPException(403, "Akses ditolak: jasa selesai dicatat Pengadaan (pengelola PO).")
    db = get_db()
    body = await request.json()
    res = await compute_po_remaining(db, po_id)
    po = res["po"]
    if not po:
        raise HTTPException(404, "PO tidak ditemukan.")
    if po.get("status") not in ("approved", "partially_received"):
        raise HTTPException(400, f"PO {po.get('po_number')} tidak sedang menunggu (status {po.get('status')}).")
    baris, galat = jasa_po.baris_jasa_selesai(res["items_remaining"], body.get("lines") or [])
    if galat:
        raise HTTPException(400, "Jasa belum bisa dicatat: " + " ".join(galat[:6]))
    if not baris:
        raise HTTPException(400, "Isi jumlah jasa yang sudah selesai minimal untuk satu baris.")
    tgl = (await periksa_tanggal_transaksi(db, body.get("tanggal_transaksi"), sumber="inventory_receive")).isoformat()
    kunci = await db.rahaza_purchase_orders.update_one(
        {"id": po_id, "kedatangan_lock": {"$in": [None, ""]}},
        {"$set": {"kedatangan_lock": user.get("id") or "x", "kedatangan_lock_at": _now()}})
    if not kunci.matched_count:
        raise HTTPException(409, "PO ini sedang dicatat pengguna lain. Tunggu sebentar lalu muat ulang.")
    try:
        induk = await pastikan_nomor_penerimaan(db, po_id)
        ke = await db.warehouse_receiving.count_documents({"po_id": po_id, "kedatangan_ke": {"$gte": 1}}) + 1
        for b in baris:
            b["id"] = _uid()
        gr = {"id": _uid(), "receipt_number": f"{induk}-{ke}", "nomor_penerimaan": induk, "kedatangan_ke": ke,
              "source_type": "supplier", "source_ref": po.get("po_number", ""), "jenis": "jasa",
              "supplier_name": po.get("vendor_name", ""), "supplier_id": po.get("supplier_id"),
              "supplier_code": po.get("supplier_code"), "status": "received", "items": baris, "po_id": po_id,
              "po_number": po.get("po_number", ""), "created_from": "jasa", "tanggal_transaksi": tgl,
              "notes": str(body.get("notes") or "").strip(), "received_at": _now(),
              "received_by": user.get("name", ""), "received_by_id": user.get("id"),
              "has_unbilled_lines": True, "created_at": _now(), "updated_at": _now()}
        await db.warehouse_receiving.insert_one(dict(gr))
        try:
            gl = await post_jasa_diterima(db, gr, user)
        except Exception as e:  # noqa: BLE001 — tercatat di penerimaan (daftar Belum masuk jurnal)
            gl = {"ok": False, "error": str(e)}
        await db.warehouse_receiving.update_one({"id": gr["id"]}, {"$set": {
            "gl_je_number": gl.get("je_number"), "gl_error": None if gl.get("ok") else gl.get("error")}})
        await update_po_received_qty(db, po_id, [{"material_id": None, "po_item_id": b["po_item_id"],
                                                  "qty": b["received_qty"]} for b in baris])
    finally:
        await db.rahaza_purchase_orders.update_one(
            {"id": po_id}, {"$set": {"kedatangan_lock": None, "kedatangan_lock_at": None}})
    from core.hutang_otomatis import tagih_penerimaan
    await tagih_penerimaan(db, gr["id"], user)
    await log_activity(user["id"], user.get("name", ""), "jasa_selesai", "rahaza.po",
                       f"{gr['receipt_number']} PO {po.get('po_number', '')} Rp {jasa_po.nilai_jasa(baris):,.0f}")
    return serialize_doc(await db.warehouse_receiving.find_one({"id": gr["id"]}, {"_id": 0}))


# ── 13 Des 2026 (Fase 3b): kasus selisih penerimaan — diputuskan Pengadaan ─────────────────────────────────
@router.get("/purchase-orders/{po_id}/selisih")
async def list_selisih(po_id: str, request: Request):
    """Kasus selisih penerimaan PO ini (barang kurang / bermasalah) beserta keputusan & retur yang terbit."""
    from core import kasus_penerimaan as kp
    user = await require_auth(request)
    db = get_db()
    rows = await db[kp.KOLEKSI].find({"po_id": po_id}, {"_id": 0}).sort("created_at", 1).to_list(500)
    boleh = _can_manage_po(user)
    for r in rows:
        r["status_label"] = kp.STATUS_LABEL.get(r.get("status"), r.get("status"))
        r["pilihan_label"] = {k: kp.PILIHAN[k] for k in r.get("pilihan_boleh") or []}
        r["bisa_putuskan"] = boleh and r.get("status") == "menunggu"
    return serialize_doc({"items": rows})


@router.post("/purchase-orders/{po_id}/selisih/{kid}/putuskan")
async def putuskan_selisih(po_id: str, kid: str, request: Request):
    """Pengadaan memutuskan satu kasus selisih. Body: {pilihan, catatan}.
    tutup_sisa / kembalikan_tutup → qty pesanan baris PO dikurangi; tukar / kembalikan_tutup / potongan_harga →
    Retur Pembelian draf (tukar barang / potong tagihan / diterima dengan diskon — harga diskon diketik Keuangan)."""
    from core import kasus_penerimaan as kp
    from core import pengadaan_alur as alur
    user = await require_auth(request)
    if not _can_manage_po(user):
        raise HTTPException(403, "Akses ditolak: keputusan selisih penerimaan oleh Pengadaan (pengelola PO).")
    db = get_db()
    body = await request.json()
    pilihan = str(body.get("pilihan") or "")
    catatan = str(body.get("catatan") or "").strip()
    kasus = await db[kp.KOLEKSI].find_one({"id": kid, "po_id": po_id}, {"_id": 0})
    if not kasus:
        raise HTTPException(404, "Kasus selisih tidak ditemukan.")
    galat = kp.periksa_keputusan(kasus, pilihan)
    if galat:
        raise HTTPException(400, galat)
    klaim = await db[kp.KOLEKSI].update_one({"id": kid, "status": "menunggu"}, {"$set": {"status": "diproses"}})
    if not klaim.matched_count:
        raise HTTPException(409, "Kasus ini baru saja diputuskan pengguna lain — muat ulang.")
    try:
        upd = {"keputusan": {"pilihan": pilihan, "label": kp.PILIHAN[pilihan], "catatan": catatan,
                             "oleh": user.get("id"), "oleh_nama": user.get("name", ""), "at": _now()},
               "updated_at": _now()}
        if pilihan in ("tutup_sisa", "kembalikan_tutup"):
            po = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0})
            if not po:
                raise HTTPException(404, "PO tidak ditemukan.")
            items, e = kp.kurangi_baris_po(po.get("items") or [], kasus.get("po_item_id"), kasus.get("qty_dasar"))
            if e:
                raise HTTPException(400, e)
            status = kp.status_po_setelah(items, po.get("status"))
            res = await db.rahaza_purchase_orders.update_one(
                {"id": po_id, "status": po.get("status")},
                {"$set": {"items": items, **_nilai_po(items, po.get("tax_pct") or 0), "status": status,
                          "updated_at": _now()}})
            if not res.matched_count:
                raise HTTPException(409, "PO sedang diubah pengguna lain — muat ulang lalu ulangi.")
            await alur.sinkron_pr_dari_po(db, [po_id])
        if pilihan in ("tukar", "kembalikan_tutup", "potongan_harga"):
            from routes.rahaza_purchase_returns import buat_retur_pembelian
            settlement = {"tukar": "exchange", "kembalikan_tutup": "debit_note",
                          "potongan_harga": "accept_discount"}[pilihan]
            rtp = await buat_retur_pembelian(db, user, {
                "settlement": settlement, "reason": f"{kasus.get('jenis_label')} — kasus {kasus.get('nomor')}",
                "notes": catatan,
                "lines": [{"quarantine_item_id": kasus.get("quarantine_item_id"), "qty": kasus.get("qty_dasar"),
                           "gr_item_id": kasus.get("gr_item_id")}]})
            upd.update({"rtp_id": rtp.get("id"), "rtp_number": rtp.get("rtp_number"),
                        "status": "menunggu_keuangan" if pilihan == "potongan_harga" else "di_retur"})
        else:
            upd["status"] = "selesai"
        await db[kp.KOLEKSI].update_one({"id": kid}, {"$set": upd})
    except BaseException:
        await db[kp.KOLEKSI].update_one({"id": kid, "status": "diproses"}, {"$set": {"status": "menunggu"}})
        raise
    await log_activity(user["id"], user.get("name", ""), f"selisih:{pilihan}", "rahaza.po", kasus.get("nomor") or kid)
    out = await db[kp.KOLEKSI].find_one({"id": kid}, {"_id": 0})
    out["status_label"] = kp.STATUS_LABEL.get(out.get("status"), out.get("status"))
    return serialize_doc(out)


# ── Update PO received qty (called from warehouse GR) ────────────────────────

async def update_po_received_qty(db, po_id: str, items_received: list):
    """
    Called by warehouse.py saat GR received.
    items_received: [{"material_id": "...", "qty": ...}, ...]
    
    Update qty_received per item dan status PO.

    2026-11-06 (pola P9): dulu baris PO dibaca lalu ditimpa utuh. Dua GR berbeda untuk PO yang sama
    dikonfirmasi bersamaan → qty GR pertama hilang tertimpa GR kedua, dan PO yang baru dibatalkan bisa
    "hidup lagi". Sekarang penulisan bersyarat (status & baris PO belum berubah sejak dibaca) dan
    diulang dengan data segar bila bentrok.
    """
    for _attempt in range(5):
        if await _update_po_received_qty_once(db, po_id, items_received):
            # 13 Des 2026 (Fase 2a): status PR asal mengikuti penerimaan PO
            from core import pengadaan_alur as alur
            await alur.sinkron_pr_dari_po(db, [po_id])
            return
    log.error(f"PO {po_id}: qty diterima gagal ditulis — bentrok terus dengan perubahan lain")
    raise RuntimeError(f"PO {po_id}: qty diterima gagal ditulis karena bentrok dengan perubahan lain.")


async def _update_po_received_qty_once(db, po_id: str, items_received: list) -> bool:
    po = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0})
    if not po:
        log.warning(f"PO {po_id} tidak ditemukan untuk update received qty")
        return True
    
    # Build maps: by po_item_id (preferred) and material_id (fallback).
    # PR-derived POs have free-form items without material_id, so po_item_id
    # is the reliable linkage between GR lines and PO lines.
    # 2026-11-06 (Tahap 1): dulu qty per material ditambahkan ke SETIAP baris PO bermaterial sama
    # (material sama di dua baris PO ⇒ kedua baris bertambah, sisa satu baris tak pernah bisa
    # diterima). Sekarang: baris GR bertautan `po_item_id` hanya mengisi baris PO itu; baris GR lama
    # tanpa tautan dibagi ke baris PO material itu berurutan sesuai sisanya (sisa lebih ke baris terakhir).
    po_items = list(po.get("items") or [])
    line_ids = {it.get("id") for it in po_items if it.get("id")}
    add_by_idx: dict = {}
    unlinked_by_mid: dict = {}
    for r in items_received:
        qty = float(r.get("qty") or 0)
        if qty <= 0:
            continue
        pid = r.get("po_item_id")
        mid = r.get("material_id")
        if pid and pid in line_ids:
            idx = next(i for i, it in enumerate(po_items) if it.get("id") == pid)
            add_by_idx[idx] = add_by_idx.get(idx, 0.0) + qty
        elif mid:
            unlinked_by_mid[mid] = unlinked_by_mid.get(mid, 0.0) + qty
    for mid, qty in unlinked_by_mid.items():
        idxs = [i for i, it in enumerate(po_items) if it.get("material_id") == mid]
        for n, i in enumerate(idxs):
            if qty <= 1e-9:
                break
            it = po_items[i]
            room = max(0.0, float(it.get("qty_ordered") or 0) - float(it.get("qty_received") or 0)
                       - add_by_idx.get(i, 0.0))
            take = qty if n == len(idxs) - 1 else min(qty, room)
            if take > 0:
                add_by_idx[i] = add_by_idx.get(i, 0.0) + take
                qty -= take

    # Update PO items
    updated_items = []
    total_ordered = 0
    total_received = 0
    for i, it in enumerate(po_items):
        qty_ordered = float(it.get("qty_ordered") or 0)
        current_received = float(it.get("qty_received") or 0)
        new_received = current_received + add_by_idx.get(i, 0.0)

        updated_items.append({
            **it,
            "qty_received": round(new_received, 4),
        })
        total_ordered += qty_ordered
        total_received += new_received
    
    # Determine new status
    new_status = po.get("status")
    if po.get("status") in ("approved", "partially_received"):
        if total_received >= total_ordered:
            new_status = "fully_received"
        elif total_received > 0:
            new_status = "partially_received"
    
    res = await db.rahaza_purchase_orders.update_one(
        {"id": po_id, "status": po.get("status"), "items": po.get("items")},
        {
            "$set": {
                "items": updated_items,
                "status": new_status,
                "updated_at": _now(),
            }
        }
    )
    if not res.matched_count:
        return False
    log.info(f"PO {po.get('po_number')} updated: received {total_received}/{total_ordered}, status: {new_status}")
    return True


# ── PO → GR helpers (P1.C: Create GR from PO + audit trail) ──────────────────

async def compute_po_remaining(db, po_id: str) -> dict:
    """Compute remaining qty per material_id for a PO. Returns:
        {
            "po": {...},
            "items_remaining": [
                {
                    "po_item_id": str, "material_id": str, "material_name": str,
                    "unit": str, "qty_ordered": float, "qty_received": float,
                    "qty_remaining": float
                },
                ...
            ],
            "total_remaining": float
        }
    """
    po = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0})
    if not po:
        return {"po": None, "items_remaining": [], "total_remaining": 0.0}
    await _enrich_po(db, po)

    items_out = []
    total = 0.0
    for it in (po.get("items") or []):
        qty_ordered = float(it.get("qty_ordered") or 0)
        qty_received = float(it.get("qty_received") or 0)
        qty_remaining = max(0.0, round(qty_ordered - qty_received, 4))
        factor = float(it.get("uom_factor") or 1) or 1
        items_out.append({
            "po_item_id": it.get("id"),
            "material_id": it.get("material_id"),
            "material_code": it.get("material_code"),
            "material_name": it.get("material_name") or it.get("description"),
            "material_type": it.get("material_type"),
            "description": it.get("description") or "",
            "unit": it.get("base_uom") or it.get("unit"),
            "base_uom": it.get("base_uom") or it.get("unit"),
            # satuan beli + faktor supaya penerimaan bisa menampilkan/menerima
            # dalam kemasan yang sama seperti saat dipesan
            "uom": it.get("uom") or it.get("base_uom") or it.get("unit"),
            "uom_factor": factor,
            "qty_ordered": round(qty_ordered, 4),
            "qty_received": round(qty_received, 4),
            "qty_remaining": qty_remaining,
            "qty_ordered_input": round(qty_ordered / factor, 6),
            "qty_remaining_input": round(qty_remaining / factor, 6),
            "unit_cost": float(it.get("unit_cost") or 0),
            "unit_cost_input": float(it.get("unit_cost_input")
                                     or float(it.get("unit_cost") or 0) * factor),
            "notes": it.get("notes") or "",
            "item_type": it.get("item_type") or "material",
            "asset_category": it.get("asset_category"),
            "akun_biaya": it.get("akun_biaya") or "",
        })
        total += qty_remaining
    return {"po": po, "items_remaining": items_out, "total_remaining": round(total, 4)}


@router.get("/purchase-orders/{po_id}/remaining")
async def get_po_remaining(po_id: str, request: Request):
    """P1.C: GET remaining qty per item untuk PO (untuk pre-fill GR di frontend)."""
    await require_auth(request)
    db = get_db()
    res = await compute_po_remaining(db, po_id)
    if not res["po"]:
        raise HTTPException(404, "PO tidak ditemukan.")
    return serialize_doc({
        "po_id": res["po"]["id"],
        "po_number": res["po"]["po_number"],
        "vendor_name": res["po"]["vendor_name"],
        "status": res["po"]["status"],
        "items_remaining": res["items_remaining"],
        "total_remaining": res["total_remaining"],
    })


@router.post("/purchase-orders/{po_id}/create-gr")
async def create_gr_from_po(po_id: str, request: Request):
    """P1.C: Create Goods Receipt (GR) draft dari PO.

    Workflow:
      - Validasi PO status ∈ {approved, partially_received}
      - Hitung remaining qty per item
      - Skip item yang fully received
      - Buat GR draft di warehouse_receiving dengan:
        * po_id, po_number, supplier_name = vendor_name
        * items[*].expected_qty = qty_remaining
        * items[*].material_id, material_name terisi
        * enforce_po_qty = True (default; mencegah over-receive)
      - Mengembalikan GR doc.

    Body (optional):
      - location_id, location_name: lokasi penerimaan default
      - notes: catatan tambahan
      - items_override: [{po_item_id, qty}] - jika hanya ingin partial GR
    """
    user = await _require_admin(request)
    db = get_db()
    body = await request.json() if (await request.body()) else {}

    res = await compute_po_remaining(db, po_id)
    po = res["po"]
    if not po:
        raise HTTPException(404, "PO tidak ditemukan.")
    if po.get("status") not in ("approved", "partially_received"):
        raise HTTPException(
            400,
            f"Hanya PO Approved/Partially Received yang bisa dibuatkan GR. Status saat ini: {po.get('status')}",
        )
    if res["total_remaining"] <= 0:
        raise HTTPException(400, "Tidak ada qty tersisa untuk diterima.")
    # 13 Des 2026 (Fase 1, owner: "bisa diklik terus lalu membuat GR baru terus-menerus"): satu PO hanya punya
    # SATU penerimaan draf terbuka — klik berikutnya membuka draf yang sudah ada, tidak membuat GR baru.
    ada = await db.warehouse_receiving.find_one(
        {"po_id": po_id, "status": {"$in": ["draft", "processing"]}}, {"_id": 0}, sort=[("created_at", -1)])
    if ada:
        return {**serialize_doc(ada), "existing": True}

    # Build override map (material_id -> qty) if provided
    override_map: dict = {}
    if isinstance(body.get("items_override"), list):
        for ov in body["items_override"]:
            po_item_id = ov.get("po_item_id")
            try:
                q = float(ov.get("qty") or 0)
            except Exception:
                q = 0.0
            if po_item_id and q > 0:
                override_map[po_item_id] = q

    # Build GR items from PO remaining (skip 0)
    gr_items = []
    for ir in res["items_remaining"]:
        if ir["qty_remaining"] <= 0:
            continue
        expected = ir["qty_remaining"]
        if override_map and ir["po_item_id"] in override_map:
            expected = min(override_map[ir["po_item_id"]], ir["qty_remaining"])
        if expected <= 0:
            continue
        gr_items.append({
            "id": _uid(),
            "po_item_id": ir["po_item_id"],
            "product_name": ir["material_name"] or ir["material_code"] or ir.get("description") or "Unknown",
            "sku": ir["material_code"] or "",
            "material_id": ir["material_id"],
            "material_name": ir["material_name"] or ir["material_code"] or ir.get("description") or "Unknown",
            "expected_qty": float(expected),
            "received_qty": 0.0,
            "rejected_qty": 0.0,
            # `unit` = satuan DASAR (angka di atas selalu satuan dasar, INV-UOM-2)
            "unit": ir["base_uom"] or ir["unit"] or "pcs",
            "base_uom": ir["base_uom"] or ir["unit"] or "pcs",
            # satuan beli PO + faktornya → gudang bisa menerima per kemasan
            "po_uom": ir.get("uom") or ir["base_uom"] or "pcs",
            "uom_factor": float(ir.get("uom_factor") or 1),
            "expected_qty_input": round(float(expected) / (float(ir.get("uom_factor") or 1) or 1), 6),
            "unit_cost": float(ir["unit_cost"] or 0),
            "unit_cost_input": float(ir.get("unit_cost_input") or ir["unit_cost"] or 0),
            # 13 Des 2026 (Fase 2b): baris aset → dikapitalisasi ke Manajemen Aset saat penerimaan dikonfirmasi
            **({"item_type": "asset", "asset_category": ir.get("asset_category") or "lain-lain",
                "unit_price": float(ir.get("unit_cost") or 0)} if ir.get("item_type") == "asset" else {}),
            "inspection_status": "pending",
            "inspection_notes": "",
        })
    if not gr_items:
        raise HTTPException(400, "Tidak ada item yang bisa dibuatkan GR (semua sudah fully received).")

    # Nomor GR — race-safe & formatnya bisa diatur owner
    # (kunci `warehouse_receiving.receipt_number`)
    receipt_number = await gen_prefixed_number(db, "warehouse_receiving", "receipt_number",
                                               "GR-", 5)

    # 13 Des 2026 (Fase 2a): bawaan = lokasi kirim yang dipilih di PO
    location_id = body.get("location_id") or po.get("lokasi_kirim_id") or ""
    location_name = body.get("location_name") or po.get("lokasi_kirim_name") or ""
    receipt = {
        "id": _uid(),
        "receipt_number": receipt_number,
        "source_type": "supplier",
        "source_ref": po.get("po_number") or "",
        "supplier_name": po.get("vendor_name") or "",
        "supplier_id": po.get("supplier_id") or None,
        "supplier_code": po.get("supplier_code") or None,
        "location_id": location_id,
        "location_name": location_name,
        "status": "draft",
        "items": gr_items,
        "notes": body.get("notes") or f"Auto-created from PO {po.get('po_number')}",
        "received_by": user["name"],
        "received_by_id": user["id"],
        # PO linkage
        "po_id": po["id"],
        "po_number": po.get("po_number"),
        # P1.C: enforce_po_qty default true → anti over-receive
        "enforce_po_qty": True,
        # Audit
        "created_from": "po",
        "created_at": _now(),
        "updated_at": _now(),
    }
    # 2026-11-06 (Tahap 2): baris PO tanpa harga → GR "menunggu harga dari Keuangan" (harga PO diubah Keuangan)
    from core.procurement_guards import price_status_fields
    receipt.update(price_status_fields([g["sku"] or g["material_name"] for g in gr_items
                                        if g.get("material_id") and float(g.get("unit_cost") or 0) <= 0]))
    await db.warehouse_receiving.insert_one(receipt)
    await log_activity(
        user["id"], user.get("name", ""),
        "create_from_po", "warehouse_receiving",
        f"Created GR {receipt_number} from PO {po.get('po_number')} ({len(gr_items)} items, {round(sum(i['expected_qty'] for i in gr_items),2)} total qty)",
    )
    return serialize_doc(receipt)


@router.get("/purchase-orders/{po_id}/grs")
async def list_grs_for_po(po_id: str, request: Request):
    """P1.C: List semua GR yang terkait ke PO (untuk audit trail di PO detail)."""
    await require_auth(request)
    db = get_db()
    po = await db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0, "po_number": 1, "id": 1})
    if not po:
        raise HTTPException(404, "PO tidak ditemukan.")

    grs = await db.warehouse_receiving.find(
        {"po_id": po_id},
        {"_id": 0},
    ).sort("created_at", -1).to_list(500)
    from core.kedatangan import ringkas_baris_penerimaan

    # Compute summary per GR
    summary = []
    for gr in grs:
        items = gr.get("items") or []
        total_expected = sum(float(i.get("expected_qty") or 0) for i in items)
        total_received = sum(float(i.get("received_qty") or 0) for i in items)
        total_rejected = sum(float(i.get("rejected_qty") or 0) for i in items)
        summary.append({
            "id": gr["id"],
            "receipt_number": gr.get("receipt_number"),
            "status": gr.get("status"),
            "created_at": gr.get("created_at"),
            "received_by": gr.get("received_by"),
            "location_name": gr.get("location_name"),
            "items_count": len(items),
            "total_expected": round(total_expected, 4),
            "total_received": round(total_received, 4),
            "total_rejected": round(total_rejected, 4),
            "total_net": round(total_received - total_rejected, 4),
            "enforce_po_qty": gr.get("enforce_po_qty", False),
            # 13 Des 2026 (Fase 3a): panel Penerimaan di PO — Pengadaan melihat tiap kedatangan tanpa akses Gudang
            "kedatangan_ke": gr.get("kedatangan_ke"),
            "nomor_penerimaan": gr.get("nomor_penerimaan"),
            "received_at": gr.get("received_at"),
            "tanggal_transaksi": gr.get("tanggal_transaksi"),
            "surat_jalan_no": gr.get("surat_jalan_no") or "",
            "baris": ringkas_baris_penerimaan(gr),
        })
    return serialize_doc(summary)


# ─── BULK CSV IMPORT ────────────────────────────────────────────────────────────

@router.post("/purchase-orders/bulk-import")
async def bulk_import_po_csv(request: Request):
    """
    Import multiple PO items from CSV.
    Body: {supplier_id?, vendor_name, rows: [{material_code, qty_ordered, unit_cost, uom?}], ...}
    Baris CSV boleh memakai satuan beli (`uom`) — dikonversi ke satuan dasar
    memakai SSOT `core/uom.py` + `core/bom_uom.py` (INV-UOM-1/2).
    Returns: list of created POs grouped by vendor.
    """
    user = await require_auth(request)
    db = get_db()
    body = await request.json()
    rows = body.get("rows", [])
    if not rows:
        raise HTTPException(400, "CSV kosong atau tidak ada baris valid.")

    # Batch prefetch all referenced materials by code (single $in query)
    mat_codes_csv = list({(row.get("material_code") or "").strip().upper()
                           for row in rows if (row.get("material_code") or "").strip()})
    mat_by_code: dict = {}
    if mat_codes_csv:
        async for m in db.rahaza_materials.find(
            {"code": {"$in": mat_codes_csv}, "active": True}, {"_id": 0}
        ):
            mat_by_code[m["code"]] = m

    # Group rows by vendor_name (allow per-row vendor override, default to body-level)
    default_vendor = (body.get("vendor_name") or "").strip()
    groups: dict = {}
    errors = []
    for i, row in enumerate(rows):
        vendor = (row.get("vendor_name") or default_vendor).strip()
        if not vendor:
            errors.append(f"Row {i+1}: vendor_name wajib.")
            continue
        mat_code = (row.get("material_code") or "").strip().upper()
        if not mat_code:
            errors.append(f"Row {i+1}: material_code wajib.")
            continue
        try:
            qty = float(row.get("qty_ordered") or row.get("qty_input") or 0)
            price = float(row.get("unit_cost") or row.get("unit_cost_input") or 0)
        except (ValueError, TypeError):
            errors.append(f"Row {i+1}: qty_ordered/unit_cost harus angka.")
            continue
        if qty <= 0:
            errors.append(f"Row {i+1}: qty_ordered harus > 0.")
            continue
        mat = mat_by_code.get(mat_code)
        if not mat:
            errors.append(f"Row {i+1}: material '{mat_code}' tidak ditemukan.")
            continue
        groups.setdefault(vendor, []).append({
            "material_id": mat["id"],
            "uom": row.get("uom") or row.get("unit") or _uom.base_uom_of(mat),
            "qty_input": qty,
            "unit_cost_input": price,
            "notes": row.get("notes") or "",
        })

    if errors and not groups:
        raise HTTPException(422, {"errors": errors})

    created = []
    for vendor, raw_items in groups.items():
        try:
            items = await _norm_po_items(db, raw_items)
        except HTTPException as e:
            errors.append(f"{vendor}: {e.detail}")
            continue
        if not items:
            continue
        sup_fields = await _resolve_supplier(
            db, {"supplier_id": body.get("supplier_id"), "vendor_name": vendor,
                 "vendor_contact": body.get("vendor_contact"),
                 "vendor_address": body.get("vendor_address")})
        doc = {
            "id": _uid(),
            "po_number": await _gen_po_number(db, sistem=True),
            **sup_fields,
            "po_date": body.get("po_date") or today_wib().isoformat(),
            "expected_delivery_date": body.get("expected_delivery_date") or None,
            "items": items,
            "status": "draft",
            "approvals": [],
            "approval_flow_key": "single_step",
            "notes": f"[Bulk Import] {body.get('notes') or ''}".strip(),
            **_nilai_po(items, _ppn_po(body, {}, sup_fields.get("supplier_pkp"))),
            "created_by": user["id"],
            "created_by_name": user.get("name", ""),
            "created_at": _now(),
            "updated_at": _now(),
        }
        await db.rahaza_purchase_orders.insert_one(doc)
        created.append(serialize_doc(doc))

    return {"ok": True, "created": len(created), "purchase_orders": created, "row_errors": errors}

