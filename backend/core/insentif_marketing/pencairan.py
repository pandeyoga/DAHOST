"""Pencairan insentif Marketing — terpisah dari gaji, semua bisa diatur (keputusan pengguna 7 Des 2026).

Setelan umum ``marketing_settings`` id ``pencairan`` (`nilai`), bisa ditimpa per skema (`skema.pencairan`, nilai kosong
= ikut umum):
* ``tanggal_cair`` (1–28, bawaan 5) — baris bulan Marketing M jatuh tempo tanggal itu di bulan sesudah M;
* ``frekuensi`` ``bulanan`` / ``tiap_n_bulan`` (N) — tiap N bulan dimulai Januari (N=3 → Jan/Apr/Jul/Okt);
* ``minimum`` — total penerima di bawahnya dibawa ke pencairan berikutnya;
* ``tahan_sampai_dilepas`` — baris baru berstatus "ditahan" sampai pemegang centang Setujui melepasnya.
Status cair per baris (di batch yang disetujui): ``menunggu`` / ``ditahan`` / ``cair``. Total penerima minus (koreksi
lebih besar dari insentifnya) TIDAK dicairkan dan tidak pernah dipotong dari gaji — dibawa ke bulan berikutnya.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

KOLEKSI_SETELAN = "marketing_settings"
ID_PENCAIRAN = "pencairan"
PENCAIRAN_BAWAAN = {"tanggal_cair": 5, "frekuensi": "bulanan", "n_bulan": 1, "minimum": 0, "tahan_sampai_dilepas": False}
STATUS_TERBUKA = ("menunggu", "ditahan")
LABEL_STATUS = {"siap": "Siap dicairkan", "di_bawah_minimum": "Di bawah minimum — dibawa",
                "minus": "Minus — dibawa ke bulan berikutnya", "ditahan": "Ditahan sampai dilepas",
                "belum_jatuh_tempo": "Belum jatuh tempo"}


def _f(v, d=0.0) -> float:
    try:
        return float(v if v not in (None, "") else d)
    except (TypeError, ValueError):
        return float(d)


def normalisasi_pencairan(raw: Optional[dict]) -> dict:
    """Setelan umum lengkap. ``ValueError`` (kalimat untuk staf) bila tidak sah."""
    r = {**PENCAIRAN_BAWAAN, **{k: v for k, v in (raw or {}).items() if v not in (None, "")}}
    t = int(_f(r["tanggal_cair"]))
    if not 1 <= t <= 28:
        raise ValueError("Tanggal cair harus 1 sampai 28.")
    if r["frekuensi"] not in ("bulanan", "tiap_n_bulan"):
        raise ValueError("Frekuensi pencairan tidak dikenal.")
    n = int(_f(r["n_bulan"], 1))
    if not 1 <= n <= 12:
        raise ValueError("Pencairan tiap N bulan: N harus 1 sampai 12.")
    if _f(r["minimum"]) < 0:
        raise ValueError("Minimum pencairan tidak boleh minus.")
    return {"tanggal_cair": t, "frekuensi": r["frekuensi"], "n_bulan": n,
            "minimum": int(round(_f(r["minimum"]))), "tahan_sampai_dilepas": bool(r["tahan_sampai_dilepas"])}


async def setelan_pencairan(db) -> dict:
    doc = await db[KOLEKSI_SETELAN].find_one({"id": ID_PENCAIRAN}, {"_id": 0, "nilai": 1})
    try:
        return normalisasi_pencairan((doc or {}).get("nilai"))
    except ValueError:
        return dict(PENCAIRAN_BAWAAN)


def setelan_baris(umum: dict, skema_snap: Optional[dict]) -> dict:
    """Setelan efektif satu baris: setelan skema (yang terisi) menimpa setelan umum."""
    out = dict(umum)
    for k, v in ((skema_snap or {}).get("pencairan") or {}).items():
        if v is not None and k in out:
            out[k] = v
    return out


def jatuh_tempo(periode: str, setelan: dict) -> date:
    """Tanggal cair baris bulan Marketing ``periode``."""
    y, m = int(periode[:4]), int(periode[5:7])
    y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    n = int(setelan.get("n_bulan") or 1) if setelan.get("frekuensi") == "tiap_n_bulan" else 1
    while (m - 1) % n:
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return date(y, m, int(setelan.get("tanggal_cair") or 5))


def ringkas_penerima(batches: list, umum: dict, hari_ini: date) -> list:
    """Per penerima dari batch yang disetujui: baris jatuh tempo, bruto, minimum, status. Baris ``cair`` diabaikan."""
    peta: dict = {}
    for b in batches or []:
        if b.get("status") != "disetujui":
            continue
        for r in b.get("baris") or []:
            st = r.get("status_cair")
            if st not in STATUS_TERBUKA:
                continue
            s = setelan_baris(umum, (b.get("skema_snap") or {}).get(r.get("skema_id")))
            tempo = jatuh_tempo(b["periode"], s)
            p = peta.setdefault(r.get("penerima_id"), {
                "penerima_id": r.get("penerima_id"), "nama": r.get("penerima_nama") or r.get("penerima_id"),
                "jenis": r.get("penerima_jenis") or "staf", "employee_id": r.get("employee_id"),
                "baris": [], "bruto": 0, "minimum": int(umum.get("minimum") or 0), "ditahan": 0,
                "belum": 0, "jatuh_tempo": None})
            if st == "ditahan":
                p["ditahan"] += 1
                continue
            if tempo > hari_ini:
                p["belum"] += 1
                if not p["jatuh_tempo"] or tempo.isoformat() < p["jatuh_tempo"]:
                    p["jatuh_tempo"] = tempo.isoformat()
                continue
            p["baris"].append({**r, "batch_id": b["id"], "periode": b["periode"]})
            p["bruto"] += int(r.get("nominal") or 0)
            p["minimum"] = max(p["minimum"], int(s.get("minimum") or 0))
    out = []
    for p in peta.values():
        if p["baris"]:
            p["status"] = ("minus" if p["bruto"] <= 0 else
                           "di_bawah_minimum" if p["bruto"] < p["minimum"] else "siap")
        elif p["ditahan"]:
            p["status"] = "ditahan"
        else:
            p["status"] = "belum_jatuh_tempo"
        out.append(p)
    return sorted(out, key=lambda p: (p["status"] != "siap", -p["bruto"], (p["nama"] or "").lower()))


# ══════════════════════════════ cairkan (Keuangan) ══════════════════════════════
PAYOUT = "marketing_incentive_payouts"
SUMBER_CAIR = "marketing_incentive_payment"
MODE_BUTUH_KARYAWAN = ("masuk_gaji", "potong_saat_cair")


def _now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc)


def _rp(v) -> str:
    return "Rp" + f"{int(round(v or 0)):,}".replace(",", ".")


def ref_cair(payout_id: str) -> str:
    return f"insentifcair:{payout_id}"


async def _batch_disetujui(db) -> list:
    from core.insentif_marketing.kunci import BATCH
    return await db[BATCH].find({"status": "disetujui"}, {"_id": 0}).to_list(500)


async def _ubah_baris(db, batch_id: str, baris_id: str, dari: tuple, ke: Optional[str], *,
                     payout_id: Optional[str] = None, milik_payout: Optional[str] = None) -> bool:
    """Ubah status cair SATU baris secara atomik (``$elemMatch`` + operator posisi) — tidak menulis ulang seluruh
    larik baris, jadi pencairan/lepas tahan yang berjalan bersamaan tidak saling menimpa. ``ke=None`` = hapus status.
    True bila baris itu memang berubah (masih berstatus ``dari`` dan, bila diminta, milik ``milik_payout``)."""
    from core.insentif_marketing.kunci import BATCH
    cond = {"id": baris_id, "status_cair": {"$in": list(dari)}}
    if milik_payout:
        cond["payout_id"] = milik_payout
    upd: dict = {}
    if ke is None:
        upd["$unset"] = {"baris.$.status_cair": "", "baris.$.payout_id": ""}
    elif payout_id:
        upd["$set"] = {"baris.$.status_cair": ke, "baris.$.payout_id": payout_id}
    else:
        upd["$set"] = {"baris.$.status_cair": ke}
        upd["$unset"] = {"baris.$.payout_id": ""}
    r = await db[BATCH].update_one({"id": batch_id, "baris": {"$elemMatch": cond}}, upd)
    return bool(getattr(r, "matched_count", 0))


async def cairkan(db, penerima_id: str, *, tanggal, cash_account_id: Optional[str], user: dict,
                  harap_bruto: Optional[int] = None, harap_baris_ids: Optional[list] = None) -> dict:
    """Cairkan semua baris jatuh tempo satu penerima → dokumen pencairan + jurnal Dr hutang / Cr bank (± PPh 21)."""
    from fastapi import HTTPException
    from core.entities import DA
    from core.insentif_marketing import jurnal as J
    from core.insentif_marketing import pajak as Pj
    from core.tanggal_transaksi import periksa_tanggal_transaksi
    from routes import rahaza_payroll_shared as shared
    from routes import rahaza_posting as rp

    d = await periksa_tanggal_transaksi(db, tanggal, entity=DA, sumber=SUMBER_CAIR, label="Tanggal cair")
    rows = ringkas_penerima(await _batch_disetujui(db), await setelan_pencairan(db), d)
    p = next((r for r in rows if r["penerima_id"] == penerima_id), None)
    if not p or p["status"] != "siap":
        alasan = LABEL_STATUS.get((p or {}).get("status"), "tidak ada insentif yang menunggu")
        raise HTTPException(409, f"Insentif penerima ini belum bisa dicairkan: {alasan.lower()}.")
    if (harap_bruto is not None and int(harap_bruto) != int(p["bruto"])) or \
            (harap_baris_ids is not None and set(harap_baris_ids) != {r["id"] for r in p["baris"]}):
        raise HTTPException(409, f"Insentif {p['nama']} berubah sejak layar dibuka (kini {_rp(p['bruto'])} dari "
                                 f"{len(p['baris'])} baris pada tanggal cair itu) — muat ulang lalu periksa lagi.")
    staf = p["jenis"] != "kreator"
    employee_id = None
    if staf:
        u = await db.users.find_one({"id": penerima_id}, {"_id": 0, "employee_id": 1}) or {}
        employee_id = u.get("employee_id")
    kena = [r for r in p["baris"] if staf and r.get("pph21_mode") in MODE_BUTUH_KARYAWAN]
    if kena and not employee_id:
        raise HTTPException(409, f"{p['nama']} belum terhubung ke data karyawan — hubungkan di Portal SDM supaya "
                                 "PPh 21 insentifnya bisa dihitung.")
    taxable = max(0, sum(int(r.get("nominal") or 0) for r in kena))
    potong = max(0, sum(int(r.get("nominal") or 0) for r in kena if r.get("pph21_mode") == "potong_saat_cair"))
    pph = (await Pj.perkiraan_pph21(db, employee_id, potong))["pph21"] if potong else 0
    bulan_pajak, run_draf = (await Pj.bulan_pajak(db, d)) if taxable else (None, None)
    akun = await shared.resolve_payment_account(db, cash_account_id=cash_account_id,
                                                purpose="Pencairan insentif Marketing")
    bruto = int(p["bruto"])
    neto = bruto - pph
    import uuid
    payout_id = str(uuid.uuid4())

    async def _lepas_klaim():
        for r in p["baris"]:
            await _ubah_baris(db, r["batch_id"], r["id"], ("cair",), "menunggu", milik_payout=payout_id)

    for r in p["baris"]:
        if not await _ubah_baris(db, r["batch_id"], r["id"], ("menunggu",), "cair", payout_id=payout_id):
            await _lepas_klaim()
            raise HTTPException(409, "Sebagian baris baru saja dicairkan atau diubah — muat ulang lalu coba lagi.")
    m = await J.mapping(db)
    hutang = m["credit_payable_staf" if staf else "credit_payable_kreator"]
    desc = f"Pencairan insentif Marketing — {p['nama']}"
    lines = [{"account_code": hutang, "debit": bruto, "credit": 0, "description": desc},
             {"account_code": akun["gl_code"], "debit": 0, "credit": neto, "description": desc}]
    if pph:
        lines.append({"account_code": m["credit_tax_pph21"], "debit": 0, "credit": pph,
                      "description": f"PPh 21 insentif Marketing — {p['nama']}"})
    hasil = await rp._create_posted_je(db, d, desc, SUMBER_CAIR, ref_cair(payout_id), lines, user, entity=DA)
    if not hasil.get("ok"):
        await _lepas_klaim()
        raise HTTPException(409, f"Jurnal pencairan gagal dibuat: {rp.posting_error_message(hasil)}")
    jumlah = await db[PAYOUT].count_documents({"nomor": {"$regex": f"^CAIR-INS-{d.strftime('%Y%m')}-"}})
    doc = {
        "id": payout_id, "nomor": f"CAIR-INS-{d.strftime('%Y%m')}-{jumlah + 1:03d}", "status": "cair",
        "penerima_id": penerima_id, "penerima_nama": p["nama"], "penerima_jenis": p["jenis"],
        "employee_id": employee_id,
        "baris": [{"batch_id": r["batch_id"], "baris_id": r["id"], "periode": r["periode"], "nominal": int(r["nominal"]),
                   "pph21_mode": r.get("pph21_mode")} for r in p["baris"]],
        "bruto": bruto, "pph21": pph, "neto": neto, "tanggal": d.isoformat(), "bulan_pajak": bulan_pajak,
        "pajak": {"taxable": taxable, "pph21": pph},
        "akun": {"gl_code": akun.get("gl_code"), "nama": akun.get("name"), "cash_account_id": akun.get("cash_account_id")},
        "je_id": hasil.get("je_id"), "je_number": hasil.get("je_number"),
        "dibuat_oleh": user.get("id"), "dibuat_oleh_nama": user.get("name") or user.get("email") or "",
        "created_at": _now(),
    }
    await db[PAYOUT].insert_one(dict(doc))
    if run_draf:
        await db.rahaza_payroll_runs.update_one({"id": run_draf}, {"$push": {"warnings": {
            "type": "insentif_baru", "employee_id": employee_id, "employee_name": p["nama"],
            "message": f"Insentif Marketing {_rp(taxable)} cair {d.isoformat()} sesudah gaji ini dihitung — hitung ulang "
                       "gaji supaya PPh 21-nya ikut."}}})
    return doc


async def batal_cair(db, payout_id: str, user: dict, alasan: str) -> dict:
    """Batalkan pencairan: jurnal void/pembalik, baris kembali menunggu. Ditolak bila gaji bulan pajaknya sudah diajukan."""
    from fastapi import HTTPException
    from core.entities import DA
    from core.insentif_marketing import pajak as Pj
    from routes import rahaza_posting as rp

    if len((alasan or "").strip()) < 10:
        raise HTTPException(422, "Alasan pembatalan wajib, minimal 10 huruf.")
    doc = await db[PAYOUT].find_one({"id": payout_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Pencairan tidak ditemukan.")
    if doc.get("status") != "cair":
        raise HTTPException(409, "Pencairan ini sudah dibatalkan.")
    if float((doc.get("pajak") or {}).get("taxable") or 0) > 0 and doc.get("bulan_pajak") \
            and await Pj.run_bulan_sudah_lewat_draf(db, doc["bulan_pajak"]):
        raise HTTPException(409, f"Gaji bulan {doc['bulan_pajak']} sudah diajukan — PPh 21 insentif ini sudah ikut "
                                 "dihitung. Kembalikan gaji itu ke draf dulu.")
    hasil = await rp._void_je_by_source(db, SUMBER_CAIR, ref_cair(payout_id), user, alasan, entity=DA)
    if not hasil.get("ok"):
        raise HTTPException(409, f"Jurnal pencairan gagal dibatalkan: {hasil.get('error')}")
    for r in doc.get("baris") or []:
        await _ubah_baris(db, r["batch_id"], r["baris_id"], ("cair",), "menunggu", milik_payout=payout_id)
    await db[PAYOUT].update_one({"id": payout_id}, {"$set": {
        "status": "batal", "alasan_batal": alasan.strip(), "dibatalkan_oleh": user.get("id"),
        "dibatalkan_oleh_nama": user.get("name") or user.get("email") or "", "dibatalkan_pada": _now()}})
    return await db[PAYOUT].find_one({"id": payout_id}, {"_id": 0})


async def lepas_tahan(db, batch_id: str, baris_ids: list, user: dict) -> int:
    """Baris ``ditahan`` → ``menunggu`` (semua baris ditahan di batch bila ``baris_ids`` kosong)."""
    from core.insentif_marketing.kunci import BATCH
    doc = await db[BATCH].find_one({"id": batch_id}, {"_id": 0, "baris": 1, "status": 1})
    if not doc:
        from fastapi import HTTPException
        raise HTTPException(404, "Batch insentif tidak ditemukan.")
    ids = list(baris_ids or [r.get("id") for r in doc.get("baris") or []])
    n = 0
    for rid in ids:
        n += await _ubah_baris(db, batch_id, rid, ("ditahan",), "menunggu")
    return n


async def lengkapi_perkiraan(db, rows: list) -> list:
    """Tambah ``pph21_perkiraan`` & ``neto_perkiraan`` per penerima (baris jatuh tempo bermode dipotong saat cair) supaya
    Keuangan melihat jumlah transfer SEBELUM mencairkan."""
    from core.insentif_marketing import pajak as Pj
    for p in rows:
        pph = 0
        potong = sum(int(r.get("nominal") or 0) for r in p.get("baris") or []
                     if p.get("jenis") != "kreator" and r.get("pph21_mode") == "potong_saat_cair")
        if potong > 0:
            u = await db.users.find_one({"id": p["penerima_id"]}, {"_id": 0, "employee_id": 1}) or {}
            if u.get("employee_id"):
                pph = (await Pj.perkiraan_pph21(db, u["employee_id"], potong))["pph21"]
        p["pph21_perkiraan"] = int(pph)
        p["neto_perkiraan"] = int(p.get("bruto") or 0) - int(pph)
    return rows
