"""Daftar periksa tutup buku — PENGUMPUL FAKTA dari basis data (keputusan owner B9a, 30 Nov 2026).

Setiap pengumpul membaca koleksi milik modulnya dengan aturan yang SAMA dengan layar/daftar asalnya (tidak ada rumus
baru), lalu `core.tutup_buku.susun_daftar` menilainya. Satu sumber gagal dibaca → pemeriksaan itu ``galat`` (tidak
dianggap beres) dan pemeriksaan lain tetap jalan. Dihitung saat dibaca; tidak ada yang disimpan kecuali tanda serah
bukti divisi (`finance_tutup_buku_serah`, ditulis `routes.rahaza_periods.tandai_divisi`).

Sumber per pemeriksaan:
  jurnal      jenis & saringan daftar "Belum masuk jurnal" (core.jurnal_tertunda.SUMBER) — dokumen bertanggal (WIB)
              bulan ini milik CV ini; tagihan/pembayaran CMT tanpa field entity → CV dari PO-nya (entity_of_po_id,
              aturan yang sama dengan dewi_maklon_finance.cmt_bill_entity)
  draf        rahaza_journal_entries status draft bulan ini; pencairan disetujui belum dibayar sampai akhir bulan:
              dewi_kasbon_requests hr_approved · rahaza_expense_claims approved · employee_travel_settlements approved
  bank        rahaza_cash_accounts (bank aktif CV ini) ↔ bank_recon_sessions {period, status approved}
  marketplace marketing_platform_accounts aktif ↔ marketing_settlements.settlement_date bulan ini; pencairan hanya wajib
              untuk toko yang punya pesanan impor (marketing_orders dihitung omzet, tanggal WIB) bulan ini (CV DA)
  opname      wh_opname3_sessions mesin k9 (bukan stok awal), tanggal transaksi (cadangan: tanggal hitung)
              tgl 25 … tgl 5 bulan berikutnya (CV DA)
  tagihan     rahaza_ap_invoices.issue_date & dewi_cmt_payments (tanggal tagihan) bulan ini tanpa gl_je_id
  kasbon      dewi_kasbon_requests aktif bersisa yang bulan potong terakhirnya ≤ bulan ini;
              rahaza_petty_cash_txns uang muka terbuka dengan batas nota ≤ akhir bulan
  gaji        rahaza_payroll_runs yang bulan gajinya (bulan period_to) = bulan ini, selain batal (CV DA); bulan sebelum
              run ERP pertama = tidak ada data
  penyusutan  rahaza_depr_schedules bulan ini belum diposting (aset aktif CV ini); rahaza_accruals draf bulan ini,
              akrual bulan lalu yang belum dibalik, templat berulang tanpa akrual bulan ini
  antar_cv    core.intercompany.balance_report per akhir bulan (sama untuk kedua CV → dihitung sekali)

Beranda Keuangan (`pengingat`) memakai simpanan sementara fakta otomatis per (CV, bulan) selama CACHE_DETIK; status
periode dan tanda divisi selalu dibaca segar. Layar Tutup buku dan tombol Tutup selalu menghitung ulang (dan
menyegarkan simpanan itu).
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from core import tutup_buku as tb
from core.entities import ALL, DA, SMU, entity_match, entity_of_doc, entity_of_po_id, matches_entity
from core.platform_balance import SETTLEMENTS
from utils.waktu import wib_date_of

log = logging.getLogger(__name__)

BATAS = 2000                                     # daftar kerja satu bulan, bukan laporan
_MATI = ["cancelled", "canceled", "void", "voided", "batal"]


def _f(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


async def _ada(db, koleksi: str, q: Optional[dict] = None) -> bool:
    return await db[koleksi].find_one(q or {}, {"_id": 0, "id": 1}) is not None


def _tanggal(d: dict, fields: tuple) -> str:
    for f in fields:
        v = wib_date_of(d.get(f))
        if v:
            return v
    return ""


async def _cv_po(db, po_ids) -> dict:
    """{po_id: CV} — PO maklon (production_pos.business_type / hanya di dewi_maklon_pos) → CV Sukma, lain → DA."""
    return {pid: await entity_of_po_id(db, pid) for pid in sorted({p for p in po_ids if p})}


def _cv_tagihan_cmt(bill: Optional[dict], cv_po: dict) -> str:
    """= routes.dewi_maklon_finance.cmt_bill_entity (field entity → CV PO → DA), tanpa satu kueri per tagihan."""
    b = bill or {}
    if b.get("entity") in (DA, SMU):
        return b["entity"]
    return cv_po.get(b.get("po_id")) or DA


# ── 1. dokumen belum masuk jurnal ─────────────────────────────────────────────────────────────────────────────────
# Field tanggal yang dibaca `Sumber.tanggal` daftar Belum masuk jurnal. Nilainya diubah ke tanggal WIB dulu
# (wib_date_of) — dulu `created_at` UTC terpotong 10 huruf → kejadian 00:00–06:59 WIB jatuh ke hari/bulan sebelumnya.
_TANGGAL_TERTUNDA = ("timestamp", "created_at", "issue_date", "invoice_date", "date", "payment_date",
                     "disbursement_date", "sale_date", "return_date", "dn_date", "period_to")
_PROYEKSI_TERTUNDA = {"_id": 0, "id": 1, "entity": 1, "po_id": 1, "payment_id": 1, **{f: 1 for f in _TANGGAL_TERTUNDA}}


async def _jurnal(db, period: str, ent: str) -> dict:
    from core import jurnal_tertunda as jt
    nama_koleksi = set(await db.list_collection_names())
    baris = []
    for s in jt.SUMBER:      # jenis + saringan yang SAMA dengan daftar Belum masuk jurnal; hanya field yang perlu
        if s.koleksi not in nama_koleksi:
            continue
        for d in await db[s.koleksi].find(s.filter, _PROYEKSI_TERTUNDA).to_list(jt.BATAS):
            wib = {k: (wib_date_of(v) if k in _TANGGAL_TERTUNDA else v) for k, v in d.items()}
            if str(s.tanggal(wib) or "")[:7] == period:
                baris.append((s, d))
    # Tagihan & pembayaran CMT tidak menyimpan CV: CV dari tagihan → PO-nya.
    bill_ids = {d.get("payment_id") for s, d in baris if s.kode == "bayar-cmt"}
    bills = {b.get("id"): b for b in await db.dewi_cmt_payments.find(
        {"id": {"$in": sorted(x for x in bill_ids if x)}}, {"_id": 0, "id": 1, "entity": 1, "po_id": 1}
    ).to_list(len(bill_ids) + 1)} if bill_ids else {}
    cv_po = await _cv_po(db, [d.get("po_id") for s, d in baris if s.kode == "tagihan-cmt"] +
                         [b.get("po_id") for b in bills.values()])
    per: dict = {}
    for s, d in baris:
        if s.kode == "tagihan-cmt":
            cv = _cv_tagihan_cmt(d, cv_po)
        elif s.kode == "bayar-cmt":
            cv = d.get("entity") or _cv_tagihan_cmt(bills.get(d.get("payment_id")), cv_po)
        else:
            cv = d.get("entity")            # sama dengan kolom CV daftar Belum masuk jurnal (kosong = DA)
        if matches_entity(cv, ent):
            per[s.label] = per.get(s.label, 0) + 1
    return {"jumlah": sum(per.values()), "per_jenis": per}


# ── 2. draf jurnal & pencairan tertahan ───────────────────────────────────────────────────────────────────────────
_PENCAIRAN = (   # kode (core.tutup_buku.PENCAIRAN), koleksi, saringan, field tanggal (urutan cadangan)
    ("kasbon", "dewi_kasbon_requests", {"status": "hr_approved"}, ("hr_reviewed_at", "created_at")),
    ("klaim", "rahaza_expense_claims", {"status": "approved"}, ("approved_at", "created_at")),
    ("dinas", "employee_travel_settlements", {"status": "approved"}, ("approved_at", "created_at")),
)


async def _draf(db, period: str, ent: str) -> dict:
    _, akhir = tb.rentang(period)
    nj = await db.rahaza_journal_entries.count_documents(
        {"status": "draft", "date": {"$regex": f"^{period}"}, **entity_match(ent)})
    cair = {}
    for kode, koleksi, q, fields in _PENCAIRAN:
        proj = {"_id": 0, "id": 1, "entity": 1, **{f: 1 for f in fields}}
        docs = await db[koleksi].find(q, proj).to_list(BATAS)
        n = sum(1 for d in docs if matches_entity(d.get("entity"), ent) and (_tanggal(d, fields) or "") <= akhir)
        if n:
            cair[kode] = n
    return {"jurnal": nj, "pencairan": cair}


# ── 3. rekonsiliasi bank (aturan yang sama dipakai Beranda Keuangan) ──────────────────────────────────────────────
async def rekening_bank(db, period: str, ent: str) -> list[dict]:
    """Rekening bank aktif CV ini + apakah sudah punya sesi rekonsiliasi DISETUJUI untuk `period`."""
    banks = await db.rahaza_cash_accounts.find({"type": "bank", "active": {"$ne": False}, **entity_match(ent)},
                                               {"_id": 0, "id": 1, "name": 1, "code": 1}).to_list(500)
    if not banks:
        return []
    done = {s.get("cash_account_id") for s in await db.bank_recon_sessions.find(
        {"period": period, "status": "approved"}, {"_id": 0, "cash_account_id": 1}).to_list(BATAS)}
    return [{"id": b.get("id"), "nama": b.get("name") or b.get("code") or b.get("id"), "selesai": b.get("id") in done}
            for b in banks]


async def _bank(db, period: str, ent: str) -> dict:
    return {"dipakai": await _ada(db, "bank_recon_sessions"), "rekening": await rekening_bank(db, period, ent)}


# ── 4. pencairan marketplace per toko ────────────────────────────────────────────────────────────────────────────
async def _marketplace(db, period: str, ent: str) -> dict:
    if ent != DA:            # Tahap 8: semua toko marketplace milik CV Dewi Aditya (sama dengan Beranda)
        return {"berlaku": False}
    _, akhir = tb.rentang(period)
    toko = [t for t in await db.marketing_platform_accounts.find(
                {"status": {"$nin": ["inactive", "suspended"]}},
                {"_id": 0, "id": 1, "account_name": 1, "platform": 1, "created_at": 1}).to_list(500)
            if (wib_date_of(t.get("created_at")) or "") <= akhir]
    per: dict = {}
    for r in await db[SETTLEMENTS].find({"settlement_date": {"$regex": f"^{period}"}},
                                        {"_id": 0, "account_id": 1, "math_verified": 1}).to_list(5000):
        c = per.setdefault(r.get("account_id"), [0, 0])
        c[0] += 1
        c[1] += 1 if r.get("math_verified") is False else 0
    # Review 30 Nov: pencairan hanya wajib untuk toko yang punya pesanan IMPOR (bukan input manual) yang dihitung omzet
    # bulan ini — tanggal pesanan = jam dinding WIB (aturan & saringan core.ukuran_penjualan). Satu find_one per toko.
    from core import ukuran_penjualan as U
    awal, _ = tb.rentang(period)
    saring = [U.filter_tanggal("order_date", awal, akhir), U.filter_dihitung_omzet(),
              {"_source_type": {"$ne": U.SUMBER_MANUAL}}]
    out = []
    for t in toko:
        tid = t.get("id")
        jual = await db.marketing_orders.find_one({"account_id": tid, "$and": saring}, {"_id": 0, "id": 1})
        out.append({"id": tid, "nama": t.get("account_name") or tid, "jumlah": per.get(tid, [0, 0])[0],
                    "selisih": per.get(tid, [0, 0])[1], "pesanan": jual is not None})
    return {"berlaku": True, "dipakai": await _ada(db, SETTLEMENTS), "toko": out}


# ── 5. opname stok akhir bulan ───────────────────────────────────────────────────────────────────────────────────
async def _opname(db, period: str, ent: str) -> dict:
    if ent != DA:            # stok, gudang, dan pembelian = CV Dewi Aditya (core.entities)
        return {"berlaku": False}
    from core.opname_engine import ENGINE, MODE_OPENING, SESS
    dari, sampai = tb.jendela_opname(period)
    base = {"engine": ENGINE, "mode": {"$ne": MODE_OPENING}}
    rentang_ = {"$gte": dari, "$lte": sampai}
    proj = {"_id": 0, "id": 1, "session_no": 1, "status": 1, "count_date": 1, "tanggal_transaksi": 1,
            "scope_label": 1, "snapshot_at": 1, "created_at": 1}

    def tanggal(s: dict) -> str:
        # review 30 Nov: tanggal transaksi (jurnal opname ikut tanggal ini, mis. dihitung 1 Des "per 30 Nov") lebih
        # dulu; cadangan tanggal hitung, lalu jam snapshot (sesi yang masih dihitung).
        return wib_date_of(s.get("tanggal_transaksi")) or s.get("count_date") or \
            wib_date_of(s.get("snapshot_at") or s.get("created_at"))

    sesi = {}
    for q in ({**base, "tanggal_transaksi": rentang_},
              {**base, "tanggal_transaksi": {"$in": [None, ""]}, "count_date": rentang_},
              {**base, "status": "counting"}):                       # sesi yang masih dihitung belum punya tanggal
        for s in await db[SESS].find(q, proj).to_list(500):
            if dari <= (tanggal(s) or "") <= sampai:
                sesi.setdefault(s.get("id") or s.get("session_no"), s)
    ok, tunda = [], []
    for s in sesi.values():
        if s.get("status") in ("rejected", "cancelled"):
            continue
        item = {"nomor": s.get("session_no") or s.get("id"), "cakupan": s.get("scope_label") or "",
                "tanggal": tanggal(s)}
        (ok if s.get("status") == "approved" else tunda).append(item)
    ok.sort(key=lambda x: str(x["tanggal"]))
    tunda.sort(key=lambda x: str(x["tanggal"]))
    return {"berlaku": True, "dipakai": await _ada(db, SESS), "disetujui": ok, "tertunda": tunda,
            "dari": dari, "sampai": sampai}


# ── 6. tagihan pemasok & CMT ─────────────────────────────────────────────────────────────────────────────────────
async def _tagihan(db, period: str, ent: str) -> dict:
    from core.payables import ap_row, cmt_row
    awal, akhir = tb.rentang(period)
    tanpa_jurnal = {"gl_je_id": {"$in": [None, ""]}}
    ap = [r for r in await db.rahaza_ap_invoices.find(
              {"issue_date": {"$regex": f"^{period}"}, "status": {"$nin": _MATI}, **tanpa_jurnal}, {"_id": 0}
          ).to_list(BATAS) if matches_entity(entity_of_doc(r), ent)]
    # Tanggal tagihan CMT = issue_date → period_end → created_at (WIB). Dibaca hanya sekitar bulan ini (review 30 Nov:
    # dulu semua tagihan belum berjurnal dimuat); sisi tepinya disaring lagi di bawah.
    kosong = {"$in": [None, ""]}
    t0 = datetime.fromisoformat(awal).replace(tzinfo=timezone.utc) - timedelta(days=1)
    t1 = datetime.fromisoformat(akhir).replace(tzinfo=timezone.utc) + timedelta(days=1)
    bulan = {"$regex": f"^{period}"}
    sekitar = [{"issue_date": bulan}, {"issue_date": kosong, "period_end": bulan},
               {"issue_date": kosong, "period_end": kosong, "created_at": {"$gte": t0, "$lt": t1}},
               {"issue_date": kosong, "period_end": kosong,
                "created_at": {"$gte": (t0.date()).isoformat(), "$lte": akhir + "￿"}}]
    bills = [b for b in await db.dewi_cmt_payments.find(
                 {"status": {"$nin": _MATI}, **tanpa_jurnal, "$or": sekitar}, {"_id": 0}).to_list(BATAS)
             if awal <= _tanggal(b, ("issue_date", "period_end", "created_at")) <= akhir]
    cv_po = await _cv_po(db, [b.get("po_id") for b in bills])   # = cmt_bill_entity (maklon → CV Sukma)
    bills = [b for b in bills if matches_entity(_cv_tagihan_cmt(b, cv_po), ent)]
    return {"dipakai": await _ada(db, "rahaza_ap_invoices") or await _ada(db, "dewi_cmt_payments"),
            "pemasok": len(ap), "cmt": len(bills),
            "nilai": round(sum(ap_row(r)["total"] for r in ap) + sum(cmt_row(b)["total"] for b in bills), 2)}


# ── 7. kasbon & uang muka lewat jatuh tempo ──────────────────────────────────────────────────────────────────────
async def _kasbon(db, period: str, ent: str) -> dict:
    _, akhir = tb.rentang(period)
    em = entity_match(ent)
    lewat = []
    for k in await db.dewi_kasbon_requests.find(
            {"status": {"$in": ["disbursed", "active"]}, "outstanding_balance": {"$gt": 0.01}, **em},
            {"_id": 0, "request_number": 1, "employee_name": 1, "type": 1, "deduction_start_period": 1,
             "disbursement_date": 1, "installment_count": 1}).to_list(BATAS):
        mulai = str(k.get("deduction_start_period") or "")[:7] or wib_date_of(k.get("disbursement_date"))[:7]
        try:
            n = 1 if k.get("type") == "kasbon" else max(int(k.get("installment_count") or 1), 1)
            jatuh = tb.geser_bulan(mulai, n - 1)    # kasbon lunas 1× potong gaji; pinjaman = cicilan terakhir
        except (TypeError, ValueError):
            continue
        if jatuh <= period:
            lewat.append(f"{k.get('request_number') or ''} {k.get('employee_name') or ''}".strip())
    um = await db.rahaza_petty_cash_txns.count_documents(
        {"txn_type": "advance", "open_amount": {"$gt": 0.009}, "due_date": {"$lte": akhir, "$nin": [None, ""]}, **em})
    dipakai = await _ada(db, "dewi_kasbon_requests", em) or await _ada(db, "rahaza_petty_cash_txns",
                                                                       {"txn_type": "advance", **em})
    return {"dipakai": dipakai, "kasbon": lewat, "uang_muka": um}


# ── 8. penggajian ────────────────────────────────────────────────────────────────────────────────────────────────
async def _gaji(db, period: str, ent: str) -> dict:
    if ent != DA:            # gaji & uang karyawan = CV Dewi Aditya (core.entities)
        return {"berlaku": False}
    try:
        from routes.rahaza_payroll_shared import LABEL_STATUS_RUN
    except Exception:  # noqa: BLE001 — label saja; pemeriksaan tetap jalan
        LABEL_STATUS_RUN = {}
    bulan = {"$regex": f"^{period}"}   # bulan gaji = bulan tanggal AKHIR periode (rahaza_payroll_rules.payroll_month)
    runs = await db.rahaza_payroll_runs.find(
        {"status": {"$ne": "cancelled"}, "$or": [{"period_to": bulan},
                                                 {"period_to": {"$in": [None, ""]}, "period_from": bulan}]},
        {"_id": 0, "id": 1, "run_number": 1, "status": 1}).to_list(200)
    # Review 30 Nov: gaji sebelum run ERP pertama (mis. gaji November 2026) dicatat lewat jurnal manual → bulan-bulan
    # itu "tidak ada data". Run pertama = bulan gaji (period_to) paling awal selain run yang dibatalkan.
    pertama = await db.rahaza_payroll_runs.find(
        {"status": {"$ne": "cancelled"}, "period_to": {"$nin": [None, ""]}}, {"_id": 0, "period_to": 1}
    ).sort("period_to", 1).limit(1).to_list(1)
    return {"berlaku": True, "dipakai": await _ada(db, "rahaza_payroll_runs"),
            "mulai": str((pertama[0] if pertama else {}).get("period_to") or "")[:7] or None,
            "run": [{"nomor": r.get("run_number") or r.get("id"), "status": r.get("status"),
                     "label": LABEL_STATUS_RUN.get(r.get("status"), r.get("status"))} for r in runs]}


# ── 9. penyusutan & akrual ───────────────────────────────────────────────────────────────────────────────────────
async def _penyusutan(db, period: str, ent: str) -> dict:
    em = entity_match(ent)
    aset = await db.rahaza_fixed_assets.find({**em, "status": {"$nin": ["disposed", "deleted"]}},
                                             {"_id": 0, "id": 1}).to_list(5000)
    ids = [a["id"] for a in aset if a.get("id")]
    dep = await db.rahaza_depr_schedules.count_documents(
        {"asset_id": {"$in": ids}, "period": period, "posted": {"$ne": True}, "depr_amount": {"$gt": 0}}) if ids else 0
    draf = await db.rahaza_accruals.count_documents({**em, "period": period, "status": "draft"})
    balik = await db.rahaza_accruals.count_documents({**em, "period": tb.geser_bulan(period, -1), "status": "posted"})
    tpl = await db.rahaza_accruals.find(   # templat berulang ASLI (FIN-14), sama dengan /accruals/create-recurring
        {**em, "is_recurring": True, "status": {"$ne": "draft"}, "recurring_template_id": {"$in": [None, ""]},
         "period": {"$lt": period}}, {"_id": 0, "id": 1}).to_list(500)
    anak = set()
    if tpl:
        anak = {a.get("recurring_template_id") for a in await db.rahaza_accruals.find(
            {"period": period, "recurring_template_id": {"$in": [t["id"] for t in tpl]}},
            {"_id": 0, "recurring_template_id": 1}).to_list(500)}
    return {"aset_dipakai": bool(ids) or await _ada(db, "rahaza_fixed_assets", em),
            "akrual_dipakai": await _ada(db, "rahaza_accruals", em),
            "penyusutan_belum": dep, "akrual_draf": draf, "akrual_belum_balik": balik,
            "berulang_belum": sum(1 for t in tpl if t["id"] not in anak)}


# ── 10. saldo antar CV ───────────────────────────────────────────────────────────────────────────────────────────
async def _antar_cv(db, period: str, ent: str) -> dict:
    from core.intercompany import balance_report
    rep = await balance_report(db, tb.rentang(period)[1], with_lines=False)
    pairs = rep.get("pairs") or []
    dipakai = any((p.get(s) or {}).get("line_count") for p in pairs for s in ("left", "right"))
    return {"dipakai": bool(dipakai), "seimbang": bool(rep.get("balanced")),
            "selisih": [{"label": p.get("label"), "selisih": p.get("difference")} for p in pairs if not p.get("balanced")]}


# ── 11. insentif Marketing (7 Des 2026) ──────────────────────────────────────────────────────────────────────────
async def _insentif(db, period: str, ent: str) -> dict:
    """Batch insentif bulan Marketing yang namanya sama dengan bulan buku (bulan Marketing dinamai bulan akhirnya)."""
    if ent != DA:            # toko marketplace & gaji = CV Dewi Aditya
        return {"berlaku": False}
    from core.insentif_marketing.kunci import BATCH, SKEMA
    dipakai = await _ada(db, SKEMA, {"aktif": True}) or await _ada(db, BATCH)
    b = await db[BATCH].find_one({"periode": period}, {"_id": 0, "status": 1})
    return {"berlaku": True, "dipakai": bool(dipakai), "status": (b or {}).get("status")}


_PENGUMPUL = {"jurnal": _jurnal, "draf": _draf, "bank": _bank, "marketplace": _marketplace, "opname": _opname,
              "tagihan": _tagihan, "kasbon": _kasbon, "gaji": _gaji, "penyusutan": _penyusutan, "antar_cv": _antar_cv,
              "insentif": _insentif}


async def _aman(kode: str, fn, db, period: str, ent: str) -> dict:
    try:
        return await fn(db, period, ent)
    except Exception:  # noqa: BLE001 — satu sumber bermasalah tidak menjatuhkan daftar
        log.exception("daftar periksa tutup buku: pemeriksaan %s %s %s gagal", kode, ent, period)
        return {"galat": True}


async def kumpulkan_fakta(db, period: str, ent: str, *, antar_cv: Optional[dict] = None) -> dict:
    """Fakta 11 pemeriksaan; pengumpul berjalan bersamaan. `antar_cv` = hasil saldo antar CV yang sudah dihitung
    (laporannya sama untuk kedua CV — Beranda Gabungan menghitungnya sekali)."""
    tb.rentang(period)   # ValueError bila kode periode rusak
    kode = [k for k in _PENGUMPUL if not (k == "antar_cv" and antar_cv is not None)]
    hasil = await asyncio.gather(*(_aman(k, _PENGUMPUL[k], db, period, ent) for k in kode))
    out = dict(zip(kode, hasil))
    if antar_cv is not None:
        out["antar_cv"] = antar_cv
    return {k: out[k] for k in _PENGUMPUL}


# ── simpanan sementara fakta untuk Beranda (per proses) ─────────────────────────────────────────────────────────
CACHE_DETIK = 300
_CACHE: dict = {}


def bersihkan_cache() -> None:
    _CACHE.clear()


def _simpan(db, ent: str, period: str, fakta: dict) -> None:
    sekarang = time.monotonic()
    for k in [k for k, (sampai, _) in _CACHE.items() if sampai <= sekarang]:
        _CACHE.pop(k, None)
    _CACHE[(id(db), ent, period)] = (sekarang + CACHE_DETIK, fakta)


def _ambil(db, ent: str, period: str) -> Optional[dict]:
    hit = _CACHE.get((id(db), ent, period))
    return hit[1] if hit and hit[0] > time.monotonic() else None


async def _serah_dan_susun(db, fakta: dict, period: str, ent: str, today: date, periode: Optional[dict]) -> dict:
    serah = await db.finance_tutup_buku_serah.find({"entity": ent, "period_code": period}, {"_id": 0}).to_list(50)
    return tb.susun_daftar(fakta, period_code=period, entity=ent, today=today, serah=serah, periode=periode)


async def daftar_periksa(db, period: str, ent: str, today: date) -> dict:
    """Daftar periksa lengkap satu (CV, bulan), selalu dihitung ulang (layar Tutup buku & tombol Tutup); hasil fakta
    otomatisnya sekaligus menyegarkan simpanan Beranda."""
    fakta = await kumpulkan_fakta(db, period, ent)
    _simpan(db, ent, period, fakta)
    per = await db.rahaza_periods.find_one({"period_code": period, **entity_match(ent)}, {"_id": 0})
    return await _serah_dan_susun(db, fakta, period, ent, today, per)


async def pengingat(db, today: date, entity: str) -> list[dict]:
    """Baris "Perlu ditindaklanjuti" Beranda Keuangan: sejak tanggal 1 sampai periode bulan lalu ditutup (per CV).

    Jalur murah (review 30 Nov): status periode & tanda divisi dibaca segar; fakta otomatis dari simpanan sementara
    (CACHE_DETIK) bila ada; saldo antar CV dihitung SEKALI untuk kedua CV."""
    lalu = (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    cvs = (DA, SMU) if entity in (ALL, None, "") else (entity,)
    out = []
    antar = None
    for ent in cvs:
        if not await db.rahaza_periods.find_one({"period_code": lalu, "status": "open", **entity_match(ent)},
                                                {"_id": 0, "id": 1}):
            continue
        fakta = _ambil(db, ent, lalu)
        if fakta is None:
            if antar is None:
                antar = await _aman("antar_cv", _antar_cv, db, lalu, ent)
            fakta = await kumpulkan_fakta(db, lalu, ent, antar_cv=antar)
            _simpan(db, ent, lalu, fakta)
        dp = await _serah_dan_susun(db, fakta, lalu, ent, today, {"status": "open"})
        r, t = dp["ringkas"], dp["target"]
        n = r["periksa_belum"] + r["divisi_total"] - r["divisi_beres"]
        cv = f" ({dp['entity_label']})" if len(cvs) > 1 else ""
        if n:
            label = (f"butir daftar periksa tutup buku {lalu}{cv} belum beres · bukti divisi paling lambat "
                     f"{tb.tgl_id(t['serah_divisi'])}, tutup paling lambat {tb.tgl_id(t['tutup'])}")
        else:
            n, label = 1, f"periode {lalu}{cv} siap ditutup — semua pemeriksaan beres (target {tb.tgl_id(t['tutup'])})"
        out.append({"key": "tutup_buku" + (f"_{ent}" if len(cvs) > 1 else ""), "count": n, "label": label,
                    "module": "fin-acctg-adjust-hub", "tab": "periods", "amount": None,
                    "level": "danger" if today.isoformat() > t["tutup"] else "warning"})
    return out
