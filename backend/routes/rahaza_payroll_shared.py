# ruff: noqa: F401
"""
rahaza_payroll_shared.py — Shared Helpers & Constants

Created: Session #11.19 Phase 3.2 Batch #4
Expanded: Session #11.20 — added _require_hr, _to_date, _date_range_filter,
          _generate_run_number, _compute_payslip_for_employee,
          _get_applicable_allowances (proper async versions)

FASE 15 (2026-07-26) — MESIN HITUNG SLIP DISATUKAN.
  Dulu ada DUA fungsi bernama sama `_compute_payslip_for_employee`:
    · di sini                             → punya Kasbon, TAPI komentarnya sendiri
                                             berbunyi "BPJS, PPh, dll. (placeholder —
                                             disconnect from rahaza_tax for now)".
    · di `rahaza_payroll_profiles.py:192`  → punya PPh21 + BPJS + LWOP, TAPI
                                             tidak pernah dipanggil siapa pun.
  `rahaza_payroll_runs.py` mengimpor versi DI SINI ⇒ pada payroll run SUNGGUHAN,
  **BPJS & PPh21 tidak pernah dipotong** (dibuktikan lewat API 2026-07-26: slip
  `deductions` kosong), dan tombol "Bayar BPJS"/"Bayar PPh21" SELALU gagal 400
  karena menjumlahkan potongan yang memang tidak ada.
  Sekarang: SATU fungsi di sini yang memuat SEMUA komponen. Versi di
  `rahaza_payroll_profiles.py` dihapus dan modul itu mengimpor dari sini.
  Sentinel: `scripts/verify_fase15.py` bagian S6.
"""
import logging
import math
import uuid
from datetime import date, datetime, timedelta, timezone

from auth import require_auth
from fastapi import HTTPException, Request
from utils.waktu import today_wib, WIB

log = logging.getLogger(__name__)

# 2026-11-02 (P5): keputusan owner No.54(a) — tanggal bisnis = WIB, tidak bergantung TZ container.
# `WIB` di-impor dari SSOT utils.waktu (tetap tersedia sebagai `rahaza_payroll_shared.WIB`).

# ═══════════════════════════════════════════════════════════════════════════════
# CONSTANTS
# ═══════════════════════════════════════════════════════════════════════════════
VALID_SCHEMES = ["pcs", "hourly", "weekly", "monthly"]
VALID_PERIOD_TYPES = ["weekly", "monthly"]
# 30 Nov 2026 (owner): Draf → Diajukan (HR) → Dicek (Accounting) → Final (pemilik) → (Dibatalkan, K34).
VALID_RUN_STATUS = ["draft", "submitted", "checked", "finalized", "cancelled"]
RUN_BELUM_FINAL = ("draft", "submitted", "checked")
LABEL_STATUS_RUN = {"draft": "Draf", "submitted": "Diajukan", "checked": "Dicek Accounting", "finalized": "Final",
                    "cancelled": "Dibatalkan"}

# Jenis perhitungan tunjangan yang BENAR-BENAR didukung mesin hitung.
# FASE 15: dulu `calc_type` apa pun diterima HTTP 200 lalu diam-diam dihitung
# sebagai `fixed`. Akibat nyata: "Insentif Makan" Rp 10.000/hari × 26 hari hadir
# tercatat Rp 10.000 (bukan Rp 260.000) TANPA peringatan apa pun — kelas bug yang
# sama dengan BUG-B/B2 FASE 12 (harga fallback diam-diam).
VALID_ALLOWANCE_CALC_TYPES = [
    "fixed",              # nominal tetap per periode
    "percentage_gross",   # persen dari penghasilan bruto
    "per_day_attendance",  # nominal × HARI HADIR  (mis. insentif makan Rp 10.000/hari)
    "per_hour_worked",    # nominal × JAM KERJA BERSIH
]


# ═══════════════════════════════════════════════════════════════════════════════
# BASIC HELPERS
# ═══════════════════════════════════════════════════════════════════════════════

def _uid():
    """Generate UUID"""
    return str(uuid.uuid4())


def _now():
    """Get current UTC timestamp"""
    return datetime.now(timezone.utc)


def _to_date(s: str) -> date:
    """Parse YYYY-MM-DD string into date object"""
    return datetime.strptime(s, "%Y-%m-%d").date()


def _date_range_filter(from_iso: str, to_iso: str) -> dict:
    """MongoDB $gte/$lte filter for ISO date range"""
    return {"$gte": from_iso, "$lte": to_iso}


# ═══════════════════════════════════════════════════════════════════════════════
# UANG: SSOT PERHITUNGAN PAYSLIP + SINKRONISASI HEADER RUN  (FASE 20)
# ═══════════════════════════════════════════════════════════════════════════════
# Kenapa dua fungsi ini ada:
#   1. Ada DUA jalur yang mengubah angka payslip (`PUT /payslips/{pid}` untuk
#      mengganti daftar potongan, dan `POST .../payslips/{sid}/adjust` untuk
#      penyesuaian manual). Kalau masing-masing menghitung sendiri, keduanya
#      pasti menyimpang cepat atau lambat ⇒ satu rumus, satu tempat.
#   2. `post_payroll_run()` menyusun JURNAL GL dari HEADER run
#      (`total_gross`/`total_deductions`/`total_net`), BUKAN dari payslip.
#      Jadi setiap perubahan payslip WAJIB menyinkronkan header — kalau tidak,
#      jurnal yang diposting saat finalize NYATA-NYATA salah dan tidak balance.
#      (Bug lama: `PUT /payslips/{pid}` mengubah slip tanpa menyentuh header.)

def _payslip_totals(slip: dict, deductions=None, manual_deduction=None):
    """Kembalikan (deductions_total, net_pay) untuk sebuah payslip.

    `manual_deduction` sengaja DIPISAH dari array `deductions` supaya:
      - `deductions` tetap murni hasil hitungan sistem (kasbon/BPJS/PPh21) dan
        tidak pernah tertimpa oleh penyesuaian manual, dan sebaliknya;
      - FE (`s.manual_deduction`) bisa menampilkan nilai penyesuaian apa adanya.
    Keduanya tetap masuk `deductions_total` supaya identitas
    `net = gross - deductions_total` selalu benar untuk jurnal GL.
    """
    ded = slip.get("deductions") if deductions is None else deductions
    man = slip.get("manual_deduction") if manual_deduction is None else manual_deduction
    base = sum(round(float(d.get("amount") or 0)) for d in (ded or []))
    try:
        man_val = max(0.0, float(man or 0))
    except (TypeError, ValueError):
        man_val = 0.0
    total = base + round(man_val)
    gross = float(slip.get("gross_pay") or 0)
    return total, max(0, gross - total)


async def _recompute_run_totals(db, run_id: str) -> dict:
    """Sinkronkan header run dari payslip-nya (SSOT: payslip → header).

    Dipakai rumus yang SAMA dengan saat run dibuat (`sum` tanpa pembulatan ulang)
    agar tidak menimbulkan drift terhadap baseline yang sudah ada.
    """
    slips = await db.rahaza_payslips.find(
        {"run_id": run_id},
        {"_id": 0, "gross_pay": 1, "deductions_total": 1, "net_pay": 1},
    ).to_list(1000)
    totals = {
        "total_employees": len(slips),
        "total_gross": sum(float(s.get("gross_pay") or 0) for s in slips),
        "total_deductions": sum(float(s.get("deductions_total") or 0) for s in slips),
        "total_net": sum(float(s.get("net_pay") or 0) for s in slips),
        "updated_at": _now(),
    }
    await db.rahaza_payroll_runs.update_one({"id": run_id}, {"$set": totals})
    return totals


# ═══════════════════════════════════════════════════════════════════════════════
# RBAC
# ═══════════════════════════════════════════════════════════════════════════════

# Peran yang boleh membuka & mengelola penggajian (aturan gaji, tunjangan, run, slip semua karyawan).
# Keputusan owner 6 Nov 2026: tetap seperti semula — HR Manager & Staf HR TIDAK ditambahkan
# (gaji semua karyawan bersifat rahasia). Tahap 1 hanya memakai gerbang ini di endpoint yang dulu terbuka.
PAYROLL_HR_ROLES = ("superadmin", "admin", "owner", "hr", "manager")


async def _require_hr(request: Request):
    """Authorization: hanya peran PAYROLL_HR_ROLES (atau izin hr.manage / payroll.manage) yang boleh mengelola payroll."""
    from core.authz import izin_atau_peran_lama
    user = await require_auth(request)
    # Q8 (pengecualian sengaja): TIDAK dibuka centang aksi endpoint (centang Lihat Penggajian milik Keuangan tidak
    # membuka gaji per orang). 14 Nov 2026 (owner: centang = penentu): izin penggajian hr.manage/payroll.manage
    # (tersirat dari centang Penggajian › Tambah/Ubah/Hapus) memutuskan; PAYROLL_HR_ROLES hanya selama owner belum
    # mengatur centang peran itu.
    if izin_atau_peran_lama(user, PAYROLL_HR_ROLES, ("hr.manage", "payroll.manage")):
        return user
    raise HTTPException(403, "Akses ditolak: rincian & pengelolaan gaji per orang butuh centang \"Tambah\", \"Ubah\", "
                             "atau \"Hapus\" pada modul \"Penggajian & Struktur Gaji\" (Portal SDM / HRIS). Minta owner "
                             "mencentangnya di Administrasi Sistem › Kontrol Akses › Peran & Hak Akses.")


# ── Q8 (keputusan owner 9 Nov 2026, "ikuti rekomendasi"): siapa melihat GAJI PER ORANG ─────────────────────
# Slip, rincian komponen, Excel/CSV/PDF per karyawan → HANYA peran penggajian (aturan yang SAMA dengan `_require_hr`:
# PAYROLL_HR_ROLES atau izin hr.manage/payroll.manage; keputusan 6 Nov — HR Manager & Staf HR tidak termasuk).
# Keuangan → total run + NILAI TRANSFER per karyawan (nama, rekening, gaji bersih) tanpa rincian komponen.
# Dulu gerbang slip juga meloloskan semua pemegang Portal SDM/Keuangan/Manajemen (staf HR, akuntansi, manajer
# produksi membaca 19 slip + Excel per orang).
PAYROLL_DETAIL_PERMS = ("*", "hr.manage", "payroll.manage")
PAYROLL_TRANSFER_PERMS = ("finance.manage", "fin.payment.manage", "fin.cash.manage")


def can_view_payroll_detail(user: dict | None) -> bool:
    """Boleh melihat rincian gaji per orang (slip, komponen, Excel per karyawan)?"""
    # Q8 tetap: rincian per orang = izin penggajian (hr.manage/payroll.manage, tersirat dari centang Tambah/Ubah/Hapus
    # Penggajian). 14 Nov 2026: kode peran PAYROLL_HR_ROLES hanya selama owner belum mengatur centang peran itu.
    from core.authz import izin_atau_peran_lama
    return izin_atau_peran_lama(user or {}, PAYROLL_HR_ROLES, PAYROLL_DETAIL_PERMS[1:])


def can_view_payroll_transfer(user: dict | None) -> bool:
    """Boleh melihat total run + nilai transfer per karyawan (Keuangan)? Peran penggajian juga boleh."""
    if can_view_payroll_detail(user):
        return True
    u = user or {}
    from core.authz import izin_atau_peran_lama
    from core.roles import FINANCE_ROLES
    if izin_atau_peran_lama(u, FINANCE_ROLES, PAYROLL_TRANSFER_PERMS):
        return True
    from routes.shared import check_portal_access
    return bool(check_portal_access(u, "finance"))


def transfer_row(slip: dict, emp: dict | None = None) -> dict:
    """Baris transfer gaji untuk Keuangan: identitas + rekening + gaji bersih (tanpa komponen)."""
    e = emp or {}
    return {"id": slip.get("id"), "employee_id": slip.get("employee_id"),
            "employee_code": slip.get("employee_code") or e.get("employee_code") or "",
            "employee_name": slip.get("employee_name") or e.get("name") or "",
            "department": slip.get("department") or e.get("department") or "",
            "bank_name": e.get("bank_name") or "",
            "bank_account_number": e.get("bank_account_number") or e.get("bank_account") or "",
            "net_pay": float(slip.get("net_pay") or 0),
            # Tinjauan 30 Nov (spek 6.4/Q8): Accounting mencocokkan kasbon per staf
            "kasbon": round(sum(float(d.get("amount") or 0) for d in (slip.get("deductions") or [])
                                if (d.get("type") or "").lower() == "kasbon"))}


# ═══════════════════════════════════════════════════════════════════════════════
# RUN NUMBER GENERATION
# ═══════════════════════════════════════════════════════════════════════════════

async def _generate_run_number(db) -> str:
    """Generate unique run number: PR-YYYYMMDD-NNN (RC-5 fix: atomic counter)."""
    from utils.counters import gen_prefixed_number
    today = today_wib().strftime("%Y%m%d")
    return await gen_prefixed_number(db, "rahaza_payroll_runs", "run_number", f"PR-{today}-", 3)


# ═══════════════════════════════════════════════════════════════════════════════
# ALLOWANCE HELPER (PROPER ASYNC VERSION)
# ═══════════════════════════════════════════════════════════════════════════════

def komponen_berlaku(profile: dict | None, on: date | None) -> dict:
    """{allowance_id: nominal} dari `profile.komponen` (nominal per staf, 30 Nov 2026) yang berlaku pada `on`:
    entri terbaru dengan `berlaku_mulai` ≤ `on`. Tanpa `on` → entri terbaru apa pun."""
    out: dict = {}
    rows = sorted([k for k in ((profile or {}).get("komponen") or []) if isinstance(k, dict) and k.get("allowance_id")],
                  key=lambda k: str(k.get("berlaku_mulai") or ""))
    batas = on.isoformat() if on else None
    for k in rows:
        if batas is None or str(k.get("berlaku_mulai") or "") <= batas:
            out[k["allowance_id"]] = float(k.get("amount") or 0)
    return out


async def _get_applicable_allowances(db, employee: dict, profile: dict | None = None,
                                     on: date | None = None) -> list:
    """
    Ambil semua tunjangan yang berlaku untuk karyawan ini.
    applicable_to: 'all' | 'department' | 'employee' (template lama, tidak diubah)
    + 30 Nov 2026: komponen di Profil Gaji (`profile.komponen`) — nominal PER STAF yang menimpa nominal template,
      berlaku mulai `berlaku_mulai` (≤ `on`, biasanya akhir periode gaji); komponen yang dipasang di profil ikut
      berlaku walau cakupan templatenya tidak memuat staf ini.
    """
    emp_id = employee.get("id") or employee.get("employee_id")
    dept = employee.get("department") or ""
    per_staf = komponen_berlaku(profile, on)

    all_templates = await db.da_payroll_allowances.find(
        {"is_active": True}, {"_id": 0}
    ).to_list(500)

    applicable = []
    for t in all_templates:
        scope = t.get("applicable_to", "all")
        aid = t.get("allowance_id")
        if aid in per_staf:
            applicable.append({**t, "amount": per_staf[aid], "nominal_per_staf": True})
        elif scope == "all":
            applicable.append(t)
        elif scope == "department" and dept and t.get("department") == dept:
            applicable.append(t)
        elif scope == "employee":
            if emp_id in (t.get("employee_ids") or []):
                applicable.append(t)

    return applicable


def lwop_days_in_period(leaves: list, period_from: date, period_to: date, holiday_set: set,
                        off_weekdays=None) -> float:
    """Hari cuti tanpa gaji yang jatuh DI DALAM periode (Tahap 1, 2026-11-06).

    2026-11-06 (Tahap 2): hari kerja = SATU aturan `core.workdays` (bawaan 6 hari/minggu, bukan lagi
    Senin–Jumat). Mesin hitung slip TIDAK lagi memakai fungsi ini — potongan cuti tanpa gaji kini satu
    aturan dengan alpa (`rahaza_payroll_rules.classify_days`); fungsi dipertahankan untuk laporan/uji.
    Cuti setengah hari bernilai 0,5 per hari kerja; cuti lintas periode hanya dihitung bagian periode ini.
    """
    from core.workdays import DEFAULT_WORK_DAYS_PER_WEEK, off_weekdays_for, working_days_between
    off = off_weekdays if off_weekdays is not None else off_weekdays_for(DEFAULT_WORK_DAYS_PER_WEEK)
    total = 0.0
    for lv in leaves or []:
        try:
            start = max(period_from, _to_date(str(lv.get("from_date"))[:10]))
            end = min(period_to, _to_date(str(lv.get("to_date") or lv.get("from_date"))[:10]))
        except (TypeError, ValueError):
            log.warning("[payroll] cuti tanpa gaji %s: tanggal tidak valid — dilewati", lv.get("id"))
            continue
        weight = 0.5 if lv.get("is_half_day") else 1.0
        if start <= end:
            total += weight * len(working_days_between(start, end, off, holiday_set))
    return total


# ═══════════════════════════════════════════════════════════════════════════════
# KASBON: SATU CICILAN PER BULAN HANYA UNTUK SATU RUN (Tahap 1, 2026-11-06)
# ═══════════════════════════════════════════════════════════════════════════════

async def kasbon_claimed_by_other_runs(db, employee_id: str, period_ym: str, kasbon_ids: list) -> dict:
    """{kasbon_id: nomor run} untuk kasbon yang potongan bulan `period_ym`-nya SUDAH ada di slip run
    lain yang belum dibatalkan (draft maupun final).

    Dulu dua run draft di bulan yang sama (mis. dua run mingguan) sama-sama memotong kasbon yang sama:
    karyawan menerima gaji kurang dua kali, sementara modul kasbon hanya mencatat satu potongan
    (dedupe periode saat finalisasi) ⇒ selisih tertinggal di Hutang Gaji. Bulan = BULAN GAJI
    (`rahaza_payroll_rules.payroll_month` = bulan `period_to`, M2 9 Nov 2026), sama dengan kunci dedupe kasbon."""
    if not kasbon_ids:
        return {}
    slips = await db.rahaza_payslips.find({
        "employee_id": employee_id,
        "$or": [{"period_to": {"$gte": f"{period_ym}-01", "$lte": f"{period_ym}-31"}},
                # slip lama tanpa period_to: bulan awal periode (perilaku sebelum M2)
                {"period_to": {"$exists": False}, "period_from": {"$gte": f"{period_ym}-01", "$lte": f"{period_ym}-31"}}],
        "deductions": {"$elemMatch": {"type": "kasbon", "kasbon_id": {"$in": list(kasbon_ids)}}},
    }, {"_id": 0, "run_id": 1, "deductions": 1}).to_list(100)
    run_ids = list({s.get("run_id") for s in slips if s.get("run_id")})
    if not run_ids:
        return {}
    live = {r["id"]: r for r in await db.rahaza_payroll_runs.find(
        {"id": {"$in": run_ids}, "status": {"$ne": "cancelled"}},
        {"_id": 0, "id": 1, "run_number": 1}).to_list(len(run_ids))}
    out: dict = {}
    for s in slips:
        run = live.get(s.get("run_id"))
        if not run:
            continue
        for d in s.get("deductions") or []:
            if (d.get("type") or "").lower() == "kasbon" and d.get("kasbon_id") in kasbon_ids:
                out.setdefault(d["kasbon_id"], run.get("run_number") or run["id"])
    return out


def tanggal_cair_kasbon(ks: dict) -> str:
    """Tanggal cair kasbon/pinjaman (YYYY-MM-DD WIB): isian Keuangan `disbursement_date`, cadangan `disbursed_at`."""
    from utils.waktu import wib_date_of
    return str(ks.get("disbursement_date") or "")[:10] or wib_date_of(ks.get("disbursed_at"))


async def kasbon_deducted_elsewhere(db, run: dict, payslips: list) -> list:
    """Potongan kasbon di slip `run` yang untuk bulan yang sama SUDAH tercatat dari run lain (atau
    potong gaji manual Keuangan). Dipakai finalisasi sebagai pengaman run draft lama yang dibuat
    sebelum aturan satu-cicilan-satu-run: run itu harus dihapus lalu dibuat ulang."""
    from routes.rahaza_payroll_rules import payroll_month
    period_ym = payroll_month(run.get("period_from"), run.get("period_to"))
    ids = list({d.get("kasbon_id") for s in payslips for d in (s.get("deductions") or [])
                if (d.get("type") or "").lower() == "kasbon" and d.get("kasbon_id")})
    if not ids:
        return []
    docs = await db.dewi_kasbon_requests.find(
        {"id": {"$in": ids}}, {"_id": 0, "id": 1, "request_number": 1, "repayments": 1}).to_list(len(ids))
    out = []
    for k in docs:
        for r in k.get("repayments") or []:
            if (r.get("period") == period_ym and r.get("method") == "payroll_deduction"
                    and r.get("run_id") != run.get("id")):
                out.append({"kasbon_id": k["id"], "request_number": k.get("request_number") or k["id"],
                            "run_number": r.get("run_number") or "potong gaji manual"})
                break
    return out


# ═══════════════════════════════════════════════════════════════════════════════
# PAYSLIP COMPUTATION — SATU-SATUNYA SSOT (FASE 15)
# ═══════════════════════════════════════════════════════════════════════════════
# 2026-11-06 (Tahap 2) — mesin hitung disusun ulang mengikuti keputusan owner 6 Nov 2026
# (aturan murni di `rahaza_payroll_rules`, pajak di `rahaza_payroll_tax`):
#   · hari kerja = core.workdays (6 hari/minggu bawaan, libur Kalender Produksi)
#   · gaji bulanan/mingguan PRORATA masa kerja (join_date … tanggal keluar) & per versi tarif (kenaikan gaji
#     berlaku mulai tanggal tertentu), pembagi = hari kerja aktif periode
#   · potongan tidak masuk SATU aturan: alpa + izin/sakit/cuti tidak dibayar / tanpa pengajuan disetujui
#     (menggantikan LWOP terpisah); hari tanpa catatan absen TIDAK dipotong, hanya diperingatkan
#   · lembur hanya pengajuan disetujui / ditandai HR, pengali per hari dari Pengaturan Payroll
#   · bonus kehadiran hangus menurut Pengaturan Payroll
#   · BPJS & PPh21 (TER + perhitungan setahun Desember) untuk SEMUA skema, kumulatif per bulan pajak
#   · koreksi absensi pada periode yang sudah final → baris penyesuaian di run berikutnya

SYSTEM_WAGE_DEDUCTIONS = ("late", "early_leave", "absence", "absence_correction", "lwop")   # mengurangi upah (bukan titipan)
CORRECTION_LOOKBACK_DAYS = 93


def _round(v) -> int:
    return int(round(float(v or 0)))


# ═══ Aturan kehadiran & potongan per hari (30 Nov 2026, keputusan owner) ═══════════════════════════════
def _bagi_bulat(nilai: list) -> list:
    """Bulatkan tiap nilai sehingga jumlahnya = `_round(jumlah)` (metode sisa terbesar). Rincian harian di slip
    harus berjumlah sama persis dengan baris potongannya."""
    if not nilai:
        return []
    target = _round(sum(nilai))
    dasar = [math.floor(v) for v in nilai]
    sisa = target - sum(dasar)
    for i in sorted(range(len(nilai)), key=lambda i: nilai[i] - dasar[i], reverse=True)[:max(0, sisa)]:
        dasar[i] += 1
    return [int(x) for x in dasar]


def dasar_harian_komponen(allowances: list) -> float:
    """Komponen bulanan tetap bertanda "ikut dihitung dalam gaji per hari" (ditambahkan ke gaji pokok)."""
    return sum(float(a.get("amount") or 0) for a in allowances or []
               if a.get("ikut_gaji_harian") and (a.get("calc_type") or "fixed") == "fixed")


def rencana_kehadiran(classified: dict, profile: dict, aturan: dict, n_period: int, harian_tetap: float, *,
                      scheme: str, until: date | None = None) -> dict:
    """Akibat aturan kehadiran per hari kerja yang punya kejadian (alpa, izin, sakit, cuti, setengah hari, tanpa
    catatan). {tanggal: {baris, setengah, efek, potong_rp, gaji_harian}}. Gaji per hari = (tarif hari itu + komponen
    bertanda) ÷ hari kerja periode; hanya skema bulanan yang dipotong. Hari tanpa catatan sesudah `until` (sisa
    periode yang belum berjalan) dilewati."""
    from core import aturan_kehadiran as ak
    from routes import rahaza_payroll_rules as rules
    plan: dict = {}
    for iso, r in sorted(classified.items()):
        baris = ak.baris_kejadian(r)
        if baris is None:
            continue
        d = _to_date(iso)
        if baris == "tanpa_catatan" and until is not None and d > until:
            continue
        gh = ak.gaji_harian(rules.rate_on(profile, d) + harian_tetap, n_period) if scheme == "monthly" else 0.0
        setengah = bool(r.get("half")) and baris != "setengah_hari"
        e = ak.efek_kejadian(baris, aturan, gh, setengah=setengah)
        plan[iso] = {"baris": baris, "setengah": setengah, "efek": e, "gaji_harian": gh,
                     "tepat": e["bobot"] * gh if scheme == "monthly" else 0.0}
    for p, rp in zip(plan.values(), _bagi_bulat([p["tepat"] for p in plan.values()])):
        p["potong_rp"] = rp
    return plan


def potong_telat_harian(rows: list, profile: dict, aturan: dict, n_period: int, harian_tetap: float, *,
                        scheme: str, field: str = "late_minutes") -> dict:
    """{tanggal: potongan Rp} terlambat (atau pulang cepat, `field`) per hari menurut aturan kehadiran."""
    from core import aturan_kehadiran as ak
    from routes import rahaza_payroll_rules as rules
    out: dict = {}
    for r in rows:
        menit = int(r.get(field) or 0)
        if menit <= 0:
            continue
        iso = str(r.get("date") or "")[:10]
        d = _to_date(iso)
        gh = ak.gaji_harian(rules.rate_on(profile, d) + harian_tetap, n_period) if scheme == "monthly" else 0.0
        amt = ak.potong_telat(menit, aturan, gh)
        if amt:
            out[iso] = out.get(iso, 0) + amt
    return out


def potong_waktu_harian(events: list, period_wd: list, profile: dict, aturan: dict, n_period: int,
                        harian_tetap: float, *, scheme: str) -> tuple[list, dict, dict]:
    """(baris terlambat yang dihitung, {tanggal: potongan telat}, {tanggal: potongan pulang cepat}) — SATU rumus untuk
    slip dan koreksi sesudah final (tinjauan 30 Nov: koreksi jam masuk dulu tidak mengembalikan potongan telat)."""
    from routes import rahaza_payroll_rules as rules
    from utils.attendance_policy import attendance_counts
    att_rows = [r for r in events if attendance_counts(r)]
    wd_iso = {d.isoformat() for d in period_wd}
    off_days = {str(r.get("date") or "")[:10] for r in att_rows} - wd_iso
    late_rows = [r for r in att_rows if rules.timing_counts(r, off_days=off_days)]
    telat = potong_telat_harian(late_rows, profile, aturan, n_period, harian_tetap, scheme=scheme)
    pulang = (potong_telat_harian(late_rows, profile, aturan, n_period, harian_tetap, scheme=scheme,
                                  field="early_leave_minutes") if aturan.get("pulang_cepat") == "seperti_telat" else {})
    return late_rows, telat, pulang


def potong_per_tanggal(rencana: dict, telat: dict, pulang: dict) -> dict:
    """{tanggal: total potongan Rp hari itu} (tidak masuk + terlambat + pulang cepat) — isi `rp` jejak koreksi."""
    out: dict = {}
    for src in ({iso: p["potong_rp"] for iso, p in rencana.items()}, telat, pulang):
        for iso, rp in src.items():
            if rp:
                out[iso] = out.get(iso, 0) + int(rp)
    return out


def _jam_wib(v) -> str | None:
    """Jam masuk/pulang untuk linimasa: 'HH:MM' WIB dari datetime/ISO (UTC) atau teks jam apa adanya."""
    if not v:
        return None
    if isinstance(v, str) and len(v) <= 5 and ":" in v:
        return v
    try:
        dt = v if isinstance(v, datetime) else datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return str(v)[:5]
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(WIB).strftime("%H:%M")


def rincian_harian(pf: date, pt: date, *, events: list, classified: dict, period_wd: list, rencana: dict,
                   telat: dict, pulang: dict, late_rows: list, ot_days: list, alasan_cuti: dict | None = None) -> list:
    """Linimasa slip: satu baris per tanggal kalender periode (hanya untuk HR — keputusan owner 30 Nov 2026).

    status: hadir · telat · alpa · izin · sakit · cuti · tanpa_catatan · libur · tidak_bekerja.
    `potong` = [{jenis: telat|pulang_cepat|tidak_masuk, rp}] — jumlahnya sama dengan baris potongan slip."""
    by_date: dict = {}
    for e in events or []:
        by_date.setdefault(str(e.get("date") or "")[:10], e)
    counted = {str(r.get("date") or "")[:10]: r for r in late_rows}
    ot_by = {o["date"]: o for o in ot_days or []}
    wd = {d.isoformat() for d in period_wd}
    out = []
    d = pf
    while d <= pt:
        iso = d.isoformat()
        ev = by_date.get(iso) or {}
        r = classified.get(iso)
        p = rencana.get(iso)
        if r is None:
            status = "tidak_bekerja" if iso in wd else "libur"
        elif r["kind"] in ("cuti_dibayar", "tidak_dibayar"):
            status = r.get("status") or "cuti"
        else:
            status = r["kind"]
        menit_telat = int((counted.get(iso) or {}).get("late_minutes") or 0)
        menit_pulang = int((counted.get(iso) or {}).get("early_leave_minutes") or 0)
        if status == "hadir" and menit_telat > 0:
            status = "telat"
        potong = []
        if telat.get(iso):
            potong.append({"jenis": "telat", "rp": int(telat[iso])})
        if pulang.get(iso):
            potong.append({"jenis": "pulang_cepat", "rp": int(pulang[iso])})
        if p and p["potong_rp"]:
            potong.append({"jenis": "tidak_masuk", "rp": int(p["potong_rp"])})
        ot = ot_by.get(iso) or {}
        cuti = bool(r and r.get("leave_request_id"))
        out.append({
            "tanggal": iso, "status": status, "baris": (p or {}).get("baris"), "setengah": bool(r and r.get("half")),
            "jam_masuk": _jam_wib(ev.get("clock_in")), "jam_pulang": _jam_wib(ev.get("clock_out")),
            "shift": ev.get("shift_code"), "menit_telat": menit_telat, "menit_pulang_cepat": menit_pulang,
            "jam_lembur": float(ot.get("paid_hours") or 0), "potong": potong,
            "uang_harian": bool(p and p["efek"]["uang_harian"]),
            "bonus_hangus": bool(p and p["efek"]["bonus_hangus"]),
            "pengajuan_id": (r or {}).get("leave_request_id"),
            "keputusan_hr": (("dibayar" if r["kind"] == "cuti_dibayar" else "tidak dibayar") if cuti else None),
            "alasan_keputusan": (alasan_cuti or {}).get((r or {}).get("leave_request_id")) if cuti else None,
        })
        d += timedelta(days=1)
    return out


async def aturan_slip(db, slip: dict) -> dict:
    """Aturan kehadiran yang dipakai slip (versi tercatat). Slip tanpa versi = pengaturan lama (konversi setara)."""
    from core import aturan_kehadiran as ak
    from core import aturan_kehadiran_simpan as simpan_aturan
    ref = slip.get("aturan") or {}
    v = await simpan_aturan.ambil_versi(db, ref.get("versi_id")) if ref.get("versi_id") not in (None, "pratinjau") else None
    if v:
        return ak.normalisasi(v.get("aturan"))
    late = await db.rahaza_payroll_settings.find_one({"key": "late_penalty"}, {"_id": 0})
    bonus = await db.rahaza_payroll_settings.find_one({"key": "attendance_bonus"}, {"_id": 0})
    return ak.dari_pengaturan_lama(late, bonus)


async def _tax_history(db, emp_id: str, year: str, run_id: str | None) -> list:
    """Slip karyawan di tahun pajak `year` dari run LAIN yang tidak dibatalkan (draft maupun final)."""
    slips = await db.rahaza_payslips.find(
        {"employee_id": emp_id, "period_to": {"$gte": f"{year}-01-01", "$lte": f"{year}-12-31"}},
        {"_id": 0, "run_id": 1, "period_to": 1, "gross_pay": 1, "deductions": 1, "bpjs_employer": 1,
         "tax": 1, "pay_scheme": 1}).to_list(400)
    slips = [s for s in slips if s.get("run_id") and s.get("run_id") != run_id]
    if not slips:
        return []
    ids = list({s["run_id"] for s in slips})
    live = {r["id"] for r in await db.rahaza_payroll_runs.find(
        {"id": {"$in": ids}, "status": {"$ne": "cancelled"}}, {"_id": 0, "id": 1}).to_list(len(ids))}
    return [s for s in slips if s["run_id"] in live]


async def angka_pajak_tahun(db, emp_id: str, year: str, run_id: str | None) -> list:
    """Angka pajak tahun itu dari slip run LAIN + insentif Marketing yang sudah cair (7 Des 2026: insentif dibayar
    terpisah dari gaji, PPh 21-nya ikut perhitungan gaji bulan pajaknya — `core.insentif_marketing.pajak`)."""
    figs = [_slip_tax_figures(s) for s in await _tax_history(db, emp_id, year, run_id)]
    try:
        from core.insentif_marketing.pajak import figs_insentif
        figs += await figs_insentif(db, emp_id, year)
    except Exception:  # noqa: BLE001 — insentif tidak boleh menggagalkan hitung gaji
        log.exception("angka pajak insentif Marketing gagal dibaca")
    return figs


def insentif_bulan_pajak(figs: list, tax_month: str) -> int:
    """Insentif Marketing yang cair (dan masuk dasar PPh 21) pada bulan pajak ini."""
    return int(round(sum(float(f.get("taxable") or 0) for f in figs or []
                         if f.get("sumber") == "insentif_marketing" and f.get("tax_month") == tax_month)))


def label_pph21_insentif(label: str, figs: list, tax_month: str) -> str:
    """Baris PPh 21 slip menyebut insentif yang dibayar terpisah (spek §5: menambah dasar PPh, bukan gaji bersih)."""
    n = insentif_bulan_pajak(figs, tax_month)
    if not n:
        return label
    rp = f"{n:,}".replace(",", ".")
    return f"{label} · termasuk insentif Marketing dibayar terpisah Rp{rp}"


def _slip_tax_figures(s: dict) -> dict:
    """Angka pajak satu slip lama/baru (slip sebelum Tahap 2 tidak punya `tax`)."""
    tax = s.get("tax") or {}
    by = {}
    for d in s.get("deductions") or []:
        t = (d.get("type") or "").lower()
        by[t] = by.get(t, 0.0) + float(d.get("amount") or 0)
    er = s.get("bpjs_employer") or {}
    taxable = tax.get("taxable_gross")
    if taxable is None:
        taxable = max(0.0, float(s.get("gross_pay") or 0) - sum(by.get(t, 0.0) for t in SYSTEM_WAGE_DEDUCTIONS))
    return {"tax_month": tax.get("tax_month") or str(s.get("period_to") or "")[:7],
            "taxable": float(taxable), "bpjs_base": float(tax.get("bpjs_base") or 0),
            "pph21": by.get("pph21", 0.0), "kes": by.get("bpjs_kesehatan", 0.0), "jht": by.get("bpjs_jht", 0.0),
            "jp": by.get("bpjs_jp", 0.0),
            "er": {k: float(er.get(k) or 0) for k in ("kes", "jht", "jp", "jkk", "jkm")}}


def _satu_bulan_sebelum(d: date) -> date:
    """Tanggal yang sama sebulan sebelumnya (dijepit ke akhir bulan: 31 Mar → 28/29 Feb)."""
    import calendar
    y, m = (d.year - 1, 12) if d.month == 1 else (d.year, d.month - 1)
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def pph21_line(*, pph_cfg: dict, figs: list, tax_month: str, taxable: float, jht_jp_this: float, emp: dict,
               scheme: str, pt: date, end: date | None) -> dict:
    """PPh21 satu slip — SATU rumus untuk mesin hitung slip dan penyesuaian slip (2026-11-09, H3).

    TER bulanan (PP 58/2023) atas bruto bulan pajak kumulatif (slip run lain di bulan yang sama dikurangkan),
    perhitungan setahun Pasal 17 di Desember / bulan terakhir bekerja (PMK 168/2023). `figs` = angka pajak slip
    run LAIN tahun itu (`_slip_tax_figures`). Return {amount, label, detail, warnings}."""
    from routes.rahaza_payroll_tax import has_tax_id, pph21_annual, pph21_ter_month, _pct
    month_prior = [f for f in figs if f["tax_month"] == tax_month]
    pm_taxable = sum(f["taxable"] for f in month_prior)
    pm_pph = sum(f["pph21"] for f in month_prior)
    ptkp = (emp.get("tax_ptkp") or "TK/0").upper()
    no_id = not has_tax_id(emp)
    ter = pph21_ter_month(pm_taxable + taxable, ptkp, pph_cfg, no_tax_id=no_id)
    pph = max(0, ter["tax"] - _round(pm_pph))
    detail = {**ter, "prior_withheld_month": _round(pm_pph), "ptkp_code": ptkp, "has_tax_id": not no_id}
    label = f"PPh21 TER {ter['category']} ({_pct(ter['rate'])})"
    warnings = []
    # 30 Nov 2026 (cut-off 26–25): bulan terakhir bekerja = periode gaji yang MEMUAT tanggal keluar, yaitu
    # (akhir periode − 1 bulan, akhir periode]. Dulu bulan kalender yang sama → resign 26–31 tidak pernah dihitung setahun.
    last_month = pt.month == 12 or bool(end and _satu_bulan_sebelum(pt) < end <= pt)
    if scheme == "monthly" and pph_cfg.get("december_true_up") and last_month:
        months = {f["tax_month"] for f in figs} | {tax_month}
        ann = pph21_annual(sum(f["taxable"] for f in figs) + taxable,
                           sum(f["jht"] + f["jp"] for f in figs) + jht_jp_this,
                           ptkp, len(months), pph_cfg, no_tax_id=no_id)
        withheld = _round(sum(f["pph21"] for f in figs))
        due = ann["tax_year"] - withheld
        detail = {**detail, **ann, "method": "annual", "prior_withheld_year": withheld}
        label = "PPh21 perhitungan setahun" + (" (Desember)" if pt.month == 12 else " (bulan terakhir bekerja)")
        pph = max(0, due)
        if due < 0:
            detail["overpaid"] = -due
            warnings.append({"type": "pph21_overpaid",
                             "message": f"PPh21 setahun lebih potong Rp {-due:,.0f} — kembalikan ke karyawan lewat "
                                        "penyesuaian pendapatan.".replace(",", ".")})
    return {"amount": pph, "label": f"{label} — {ptkp}", "detail": detail, "warnings": warnings}


def slip_taxable(slip: dict, pph_cfg: dict, gross: float | None = None) -> float:
    """Bruto kena PPh21 sebuah slip = upah (bruto TERMASUK penyesuaian pendapatan − potongan terlambat/tidak masuk
    yang berlaku) + premi JKK/JKM/Kes perusahaan (bila setelan memasukkannya)."""
    g = float(slip.get("gross_pay") or 0) if gross is None else float(gross)
    wage_cut = sum(float(d.get("amount") or 0) for d in slip.get("deductions") or []
                   if (d.get("type") or "") in SYSTEM_WAGE_DEDUCTIONS)
    er = slip.get("bpjs_employer") or {}
    premiums = (float(er.get("jkk") or 0) + float(er.get("jkm") or 0) + float(er.get("kes") or 0)) \
        if pph_cfg.get("employer_premiums_taxable") else 0
    return max(0.0, g - wage_cut) + premiums


async def recompute_slip_pph21(db, slip: dict, emp: dict | None, *, run_id: str | None) -> dict:
    """Hitung ULANG baris PPh21 slip sesudah penyesuaian manual (tombol Adj / hitung ulang run) — 2026-11-09 (H3).

    Dulu `adjust_payslip` hanya menambah bruto: THR/bonus/rapel tidak pernah dipajaki (bulan itu maupun
    perhitungan setahun; uji: THR Rp6 juta → kurang potong Rp285.000/orang/tahun, 1721-A1 salah). Sekarang
    penyesuaian pendapatan ± dan pengurangan potongan terlambat/tidak masuk ikut bruto kena pajak; BPJS TIDAK
    berubah (dasar iurannya upah tetap). Return slip baru (deductions, tax, warnings) — total dihitung pemanggil."""
    from routes import rahaza_payroll_rules as rules
    from routes.rahaza_payroll_settings import get_pph21_settings
    emp = emp or {}
    pph_cfg = await get_pph21_settings(db)
    tax = dict(slip.get("tax") or {})
    lines = [dict(d) for d in slip.get("deductions") or []]
    if not pph_cfg.get("enabled"):
        tax.update(taxable_gross=round(max(0.0, float(slip.get("gross_pay") or 0))), pph21={"method": "off"})
        return {**slip, "tax": tax}
    period_to = str(slip.get("period_to") or "")[:10]
    if len(period_to) != 10:   # slip tanpa periode (data rusak) — tidak bisa menentukan bulan pajak
        return slip
    pt = _to_date(period_to)
    taxable = slip_taxable({**slip, "deductions": lines}, pph_cfg)
    figs = await angka_pajak_tahun(db, slip.get("employee_id"), period_to[:4], run_id)
    jht_jp = sum(float(d.get("amount") or 0) for d in lines if (d.get("type") or "") in ("bpjs_jht", "bpjs_jp"))
    _, end = rules.employment_window(emp)
    res = pph21_line(pph_cfg=pph_cfg, figs=figs, tax_month=tax.get("tax_month") or period_to[:7], taxable=taxable,
                     jht_jp_this=jht_jp, emp=emp, scheme=slip.get("pay_scheme") or "monthly", pt=pt, end=end)
    res["label"] = label_pph21_insentif(res["label"], figs, tax.get("tax_month") or period_to[:7])
    pos = next((i for i, d in enumerate(lines) if (d.get("type") or "") == "pph21"), None)
    lines = [d for d in lines if (d.get("type") or "") != "pph21"]
    if res["amount"] > 0:
        if pos is None:   # sesudah BPJS, sebelum kasbon (urutan mesin hitung)
            pos = next((i for i, d in enumerate(lines) if (d.get("type") or "") == "kasbon"), len(lines))
        lines.insert(min(pos, len(lines)), {"label": res["label"], "amount": res["amount"], "type": "pph21"})
    tax.update(taxable_gross=round(taxable), pph21=res["detail"],
               includes_manual_addition=round(float(slip.get("manual_addition") or 0)))
    warnings = [w for w in slip.get("warnings") or [] if w.get("type") != "pph21_overpaid"] + res["warnings"]
    return {**slip, "deductions": lines, "tax": tax, "warnings": warnings}


def _bpjs_zero() -> dict:
    return {"kes_emp": 0, "kes_comp": 0, "jht_emp": 0, "jht_comp": 0, "jp_emp": 0, "jp_comp": 0,
            "jkk_comp": 0, "jkm_comp": 0}


async def _employee_period_context(db, emp_id: str, pf: date, pt: date, emp: dict, cal: dict) -> dict:
    """Absensi, cuti, lembur, dan hari kerja satu karyawan untuk satu periode (dipakai slip & koreksi)."""
    from core.workdays import holiday_set, working_days_between
    from routes import rahaza_payroll_rules as rules
    from utils.attendance_policy import attendance_counts
    pfi, pti = pf.isoformat(), pt.isoformat()
    holidays = await holiday_set(db, pf, pt)
    period_wd = working_days_between(pf, pt, cal["off_weekdays"], holidays)
    join, end = rules.employment_window(emp)
    employed_wd = [d for d in period_wd if rules.employed_on(d, join, end)]
    events = await db.rahaza_attendance_events.find(
        {"employee_id": emp_id, "date": _date_range_filter(pfi, pti)}, {"_id": 0}).to_list(1000)
    leaves = await db.rahaza_leave_requests.find(
        {"employee_id": emp_id, "status": "approved", "from_date": {"$lte": pti}, "to_date": {"$gte": pfi}},
        {"_id": 0}).to_list(200)
    lt_ids = list({lv.get("leave_type_id") for lv in leaves if lv.get("leave_type_id")})
    leave_types = {lt["id"]: lt for lt in await db.rahaza_leave_types.find(
        {"id": {"$in": lt_ids}}, {"_id": 0}).to_list(200)} if lt_ids else {}
    try:
        ot_requests = await db.rahaza_overtime_requests.find(
            {"employee_id": emp_id, "status": "approved", "date": _date_range_filter(pfi, pti)},
            {"_id": 0}).to_list(500)
    except Exception as e:  # noqa: BLE001
        ot_requests = []
        log.warning(f"Overtime request aggregation failed for {emp_id}: {e}")
    classified = rules.classify_days(employed_wd, events, leaves, leave_types, counts=attendance_counts)
    return {"holidays": holidays, "period_wd": period_wd, "employed_wd": employed_wd, "join": join, "end": end,
            "events": events, "leaves": leaves, "leave_types": leave_types, "ot_requests": ot_requests,
            "classified": classified}


async def _overtime_clock_hours(db, emp: dict, events: list, dates, off_days: set) -> dict:
    """{tanggal: jam lembur NYATA dari jam absen} — 2026-11-09 (Q9). Hari kerja: jam pulang − jam pulang shift
    (shift tidak diketahui → 8 jam sejak masuk, `core.attendance_rules.shift_end_utc`); hari istirahat/libur:
    jam kerja bersih. Hanya untuk tanggal yang punya pengajuan disetujui / tanda HR (bukan setiap pulang telat)."""
    from core.attendance_rules import _aware, resolve_day_shift, shift_end_utc
    from utils.attendance_policy import attendance_counts
    by = {str(e.get("date") or "")[:10]: e for e in events or [] if attendance_counts(e)}
    out: dict = {}
    for iso in sorted(set(dates or ())):
        r = by.get(iso)
        if not r:
            continue
        cin, cout = _aware(r.get("clock_in")), _aware(r.get("clock_out"))
        if iso in off_days:
            h = r.get("net_hours_worked") if r.get("net_hours_worked") is not None else r.get("hours_worked")
            h = float(h or 0) or ((cout - cin).total_seconds() / 3600 if cin and cout else 0.0)
        else:
            if not cout:
                continue
            shift = await resolve_day_shift(db, emp, iso, r.get("shift_id"))
            end = shift_end_utc(iso, shift, cin)
            if not end:
                continue
            h = max(0.0, (cout - end).total_seconds() / 3600)
        if h > 0:
            out[iso] = round(h, 4)
    return out


async def _overtime_for_context(db, emp: dict, ctx: dict, cal: dict, ot_cfg: dict, *, rule: str) -> list:
    """Lembur per hari satu periode — SATU jalur untuk slip baru dan koreksi slip final (Q9)."""
    from routes import rahaza_payroll_rules as rules
    from utils.attendance_policy import attendance_counts
    clock = {}
    if rule != "legacy":
        wd = {d.isoformat() for d in ctx["period_wd"]}
        want = {str(r.get("date") or "")[:10] for r in ctx["ot_requests"] if r.get("status") == "approved"}
        want |= {str(e.get("date") or "")[:10] for e in ctx["events"] if e.get("overtime_paid") is True}
        off = {iso for iso in want if iso not in wd}
        clock = await _overtime_clock_hours(db, emp, ctx["events"], want, off)
    return rules.overtime_days(ctx["events"], ctx["ot_requests"], ctx["classified"],
                               off_weekdays=cal["off_weekdays"], holidays=ctx["holidays"], cfg=ot_cfg,
                               work_days_per_week=cal["work_days_per_week"], counts=attendance_counts,
                               clock_hours=clock, rule=rule)


async def _attendance_corrections(db, profile: dict, emp: dict, pf: date, run_id: str | None, cal: dict,
                                  ot_cfg: dict) -> tuple[list, list, list]:
    """Koreksi absensi pada periode yang SUDAH final (absensi terkunci) → (baris pendapatan, baris potongan,
    jejak koreksi). Selisih dihitung dari jejak per tanggal (`attendance_snapshot`) slip final vs absensi
    sekarang, dengan tarif harian / upah sejam slip asal. Slip lama tanpa jejak dilewati (konservatif)."""
    from routes import rahaza_payroll_rules as rules
    from utils.attendance_policy import attendance_counts
    emp_id = profile["employee_id"]
    since = (pf - timedelta(days=CORRECTION_LOOKBACK_DAYS)).isoformat()
    prior = await db.rahaza_payslips.find(
        {"employee_id": emp_id, "period_to": {"$lt": pf.isoformat(), "$gte": since},
         "attendance_snapshot": {"$exists": True}}, {"_id": 0}).to_list(20)
    prior = [s for s in prior if s.get("run_id") and s.get("run_id") != run_id]
    if not prior:
        return [], [], []
    finals = {r["id"]: r for r in await db.rahaza_payroll_runs.find(
        {"id": {"$in": list({s["run_id"] for s in prior})}, "status": "finalized"},
        {"_id": 0, "id": 1, "run_number": 1}).to_list(20)}
    earn, ded, trail = [], [], []
    for s in sorted(prior, key=lambda x: str(x.get("period_from"))):
        run = finals.get(s.get("run_id"))
        if not run:
            continue
        # Sudah diklaim slip run lain yang belum dibatalkan (mis. run draft lain) → jangan dobel.
        claims = await db.rahaza_payslips.find(
            {"employee_id": emp_id, "run_id": {"$ne": run_id},
             "corrections": {"$elemMatch": {"source_slip_id": s.get("id")}}}, {"_id": 0, "run_id": 1}).to_list(20)
        if claims and await db.rahaza_payroll_runs.count_documents(
                {"id": {"$in": [c.get("run_id") for c in claims]}, "status": {"$in": list(RUN_BELUM_FINAL)}}):
            continue
        spf, spt = _to_date(str(s["period_from"])[:10]), _to_date(str(s["period_to"])[:10])
        ctx = await _employee_period_context(db, emp_id, spf, spt, emp, cal)
        # Penyatuan absen ↔ payroll (6 Nov 2026): koreksi absen yang disetujui HR untuk tanggal TERKUNCI
        # tidak mengubah absensi (paket absen menyimpannya di `rahaza_attendance_corrections` dengan
        # payroll_adjustment.status='pending'). Terapkan isian koreksinya di atas absensi saat menghitung
        # selisih, lalu tandai 'applied' ketika run ini final (lihat `apply_correction_trail`).
        corr_ids = await _overlay_pending_corrections(db, emp_id, spf, spt, ctx, rules, attendance_counts, emp=emp)
        # Q9 (9 Nov 2026): slip final yang dihitung SEBELUM aturan lembur jam nyata dibandingkan dengan aturan
        # lamanya — perubahan aturan bukan koreksi absen dan tidak boleh memunculkan selisih palsu.
        ot_days = await _overtime_for_context(db, emp, ctx, cal, ot_cfg,
                                              rule=s.get("overtime_rule") or "legacy")
        if s.get("pay_scheme") != "monthly":
            ctx["classified"] = {k: {**v, "weight": 0.0} for k, v in ctx["classified"].items()}
        n_period = int((s.get("work_days") or {}).get("period") or len(ctx["period_wd"]) or 0)
        # 30 Nov 2026: slip yang dihitung dengan aturan kehadiran → selisih Rp per hari menurut VERSI ATURAN SLIP ASAL
        # (bukan versi terbaru). Slip lama tanpa `aturan` tetap memakai bobot × tarif.
        pakai_rp = bool(s.get("aturan"))
        potong_baru = None
        if pakai_rp and s.get("pay_scheme") == "monthly":
            aturan_s = await aturan_slip(db, s)
            tetap_s = float(s.get("dasar_harian_komponen") or 0)
            rencana_s = rencana_kehadiran(ctx["classified"], profile, aturan_s, n_period, tetap_s,
                                          scheme="monthly", until=spt)
            _, telat_s, pulang_s = potong_waktu_harian(ctx["events"], ctx["period_wd"], profile, aturan_s, n_period,
                                                       tetap_s, scheme="monthly")
            potong_baru = potong_per_tanggal(rencana_s, telat_s, pulang_s)
        new_snap = rules.snapshot_of(ctx["classified"], ot_days, potong=potong_baru)
        old_snap = (s["attendance_snapshot_current"] if s.get("attendance_snapshot_current") is not None
                    else s.get("attendance_snapshot")) or {}
        if s.get("pay_scheme") != "monthly":
            old_snap = {k: {**v, "ded": 0.0, "rp": 0} for k, v in old_snap.items()}
        delta = rules.snapshot_delta(old_snap, new_snap)
        if not delta:
            continue
        hourly = float(s.get("overtime_base_hourly") or 0)
        amount = 0.0
        for iso, dlt in delta.items():
            if pakai_rp:
                amount -= float(dlt.get("rp") or 0)
            elif dlt["ded"] and n_period:
                amount -= dlt["ded"] * rules.rate_on(profile, _to_date(iso)) / n_period
            if dlt["ot"] and hourly:
                amount += dlt["ot"] * hourly
        amount = _round(amount)
        if not amount:
            continue
        days = ", ".join(sorted(_to_date(i).strftime("%d/%m") for i in delta))
        label = f"Koreksi absen {run.get('run_number') or ''} ({days})".replace("  ", " ")
        if amount > 0:
            earn.append({"type": "attendance_correction", "label": label, "qty": 1, "unit": "koreksi",
                         "rate": amount, "amount": amount, "source_run_number": run.get("run_number")})
        else:
            ded.append({"type": "absence_correction", "label": label, "amount": -amount,
                        "source_run_number": run.get("run_number")})
        trail.append({"source_slip_id": s.get("id"), "source_run_id": run["id"],
                      "source_run_number": run.get("run_number"), "delta": delta, "amount": amount,
                      "new_snapshot": new_snap, "prev_snapshot": old_snap,
                      "attendance_correction_ids": corr_ids})
    return earn, ded, trail


async def _overlay_pending_corrections(db, emp_id: str, spf: date, spt: date, ctx: dict, rules, counts,
                                       emp: dict | None = None) -> list:
    """Isian koreksi absen untuk tanggal terkunci ditimpakan ke absensi periode slip asal.

    SEMUA koreksi disetujui (pending maupun sudah dibayar) ikut ditimpakan — itulah absensi yang benar;
    jejak `attendance_snapshot_current` slip asal yang mencegah pembayaran dobel. Yang dikembalikan hanya
    id koreksi yang belum dibayar (ditandai 'applied' saat run final)."""
    pend = await db.rahaza_attendance_corrections.find(
        {"employee_id": emp_id, "status": "approved", "apply_mode": "penyesuaian_payroll",
         "date": {"$gte": spf.isoformat(), "$lte": spt.isoformat()}},
        {"_id": 0}).to_list(200)
    pend.sort(key=lambda c: str(c.get("decided_at") or c.get("created_at") or ""))
    if not pend:
        return []
    from routes.rahaza_attendance_corrections import requested_to_patch
    by_day = {str(e.get("date"))[:10]: e for e in ctx["events"]}
    for c in pend:
        day = str(c.get("date"))[:10]
        patch = requested_to_patch(day, c.get("requested") or {})
        ev = dict(by_day.get(day) or {"employee_id": emp_id, "date": day})
        ev.update(patch)
        # aturan paket absen: jam masuk pada hari alpa/kosong menjadikan statusnya hadir
        if "status" not in patch and patch.get("clock_in") and (ev.get("status") or "") in ("", "alpa", "alfa"):
            ev["status"] = "hadir"
        # Tinjauan 30 Nov: jam/status dikoreksi → menit terlambat & pulang cepat dihitung ulang (shift hari itu),
        # supaya koreksi jam masuk mengembalikan potongan telat yang sudah dibayar di run final.
        if {"clock_in", "clock_out", "status"} & set(patch):
            from core import attendance_rules as ar
            ev.update(await ar.timing_fields(db, emp or {"id": emp_id}, ev))
        by_day[day] = ev
    ctx["events"] = list(by_day.values())
    ctx["classified"] = rules.classify_days(ctx["employed_wd"], ctx["events"], ctx["leaves"], ctx["leave_types"],
                                            counts=counts)
    return [c["id"] for c in pend if c.get("id") and ((c.get("payroll_adjustment") or {}).get("status") or "pending") == "pending"]


async def _compute_payslip_for_employee(db, profile: dict, period_from: str,
                                        period_to: str, emp: dict, *, run_id: str | None = None,
                                        aturan_override: dict | None = None) -> dict:
    """Hitung slip payroll untuk 1 pegawai. SATU-SATUNYA mesin hitung.

    Komponen (mengikuti sheet "Data THP" milik user):
      PENDAPATAN  gaji pokok (prorata) / borongan pcs / jam · lembur · tunjangan · koreksi absen
      POTONGAN    keterlambatan · tidak masuk (alpa/cuti tak dibayar) · BPJS · PPh21 · kasbon/pinjaman
    `run_id` = run yang sedang dibuat/dihitung ulang (dikecualikan dari riwayat pajak & koreksi).
    30 Nov 2026: potongan terlambat, tidak masuk, uang harian, dan bonus kehadiran mengikuti ATURAN KEHADIRAN
    kelompok staf (`core.aturan_kehadiran*`), dan slip memuat rincian per hari (`harian`) untuk linimasa.
    `aturan_override` = aturan draf untuk pratinjau dampak (tidak menulis apa pun).
    """
    from core import aturan_kehadiran as ak
    from core import aturan_kehadiran_simpan as simpan_aturan
    from core.workdays import get_work_calendar
    from routes import rahaza_payroll_rules as rules
    from routes.rahaza_payroll_settings import (get_attendance_bonus_settings, get_bpjs_settings,
                                                get_overtime_settings, get_pph21_settings)
    from routes.rahaza_payroll_tax import compute_bpjs, resolve_bpjs_programs, _pct
    from utils.attendance_policy import attendance_counts

    scheme = profile["pay_scheme"]
    emp_id = profile["employee_id"]
    pf, pt = _to_date(period_from[:10]), _to_date(period_to[:10])
    base_rate = rules.rate_on(profile, pt)            # tarif berlaku di akhir periode (label & cadangan)
    ot_rate = rules.rate_on(profile, pt, "overtime_rate")
    warnings: list = []

    earnings: list = []
    source_refs: dict = {"wip_event_count": 0, "attendance_event_count": 0, "process_breakdown": {}}

    # ─── KALENDER & ABSENSI ───────────────────────────────────────────────────
    cal = await get_work_calendar(db)
    ctx = await _employee_period_context(db, emp_id, pf, pt, emp, cal)
    period_wd, employed_wd, classified = ctx["period_wd"], ctx["employed_wd"], ctx["classified"]
    n_period, n_emp = len(period_wd), len(employed_wd)
    fixed_scheme = scheme in ("monthly", "weekly")
    emp_factor = (n_emp / n_period) if (fixed_scheme and n_period) else 1.0
    source_refs["attendance_event_count"] = len(ctx["events"])
    # Tahap 1 (keputusan owner): selfie DITOLAK HR bukan kehadiran — tidak dihitung hadir, jam kerja,
    # lembur, maupun terlambat. Selfie yang masih menunggu review tetap dihitung (SSOT attendance_policy).
    att_rows = [r for r in ctx["events"] if attendance_counts(r)]
    if len(att_rows) != len(ctx["events"]):
        source_refs["attendance_rejected_count"] = len(ctx["events"]) - len(att_rows)
    source_refs["overtime_request_count"] = len(ctx["ot_requests"])
    day_sum = rules.summarize_days(classified, until=today_wib())

    # ─── ATURAN KEHADIRAN kelompok staf (30 Nov 2026) ────────────────────────
    kelompok = await simpan_aturan.kelompok_profil(db, profile)
    if aturan_override is not None:
        aturan, versi_id = ak.normalisasi(aturan_override), "pratinjau"
    else:
        _r = await simpan_aturan.aturan_berlaku(db, kelompok, rules.payroll_month(period_from, period_to))
        aturan, versi_id = _r["aturan"], _r["versi_id"]
    applicable_allowances = await _get_applicable_allowances(db, emp, profile, pt)   # nominal per staf (30 Nov)
    harian_tetap = dasar_harian_komponen(applicable_allowances)
    rencana = rencana_kehadiran(classified, profile, aturan, n_period, harian_tetap, scheme=scheme,
                                until=today_wib())

    total_hours = sum(float(r.get("hours_worked") or 0) for r in att_rows)
    # FASE 15: jam BERSIH (sudah dikurangi istirahat & izin keluar).
    total_net_hours = sum(
        float(r.get("net_hours_worked") if r.get("net_hours_worked") is not None
              else (r.get("hours_worked") or 0))
        for r in att_rows
    )
    days_hadir = sum(1 for r in att_rows if rules.norm_status(r.get("status")) == "hadir")
    # 2026-11-09 (H5): terlambat hanya dari hari hadir / setengah hari cuti di HARI KERJA (catatan cuti/izin sehari
    # penuh, tugas luar, dan lembur hari Minggu/libur tanpa jadwal terbit diabaikan — termasuk menit lama tersimpan).
    _wd_iso = {d.isoformat() for d in period_wd}
    _off_days = {str(r.get("date") or "")[:10] for r in att_rows} - _wd_iso
    late_rows = [r for r in att_rows if rules.timing_counts(r, off_days=_off_days)]   # = potong_waktu_harian
    total_late_minutes = sum(int(r.get("late_minutes") or 0) for r in late_rows)
    days_late = sum(1 for r in late_rows if int(r.get("late_minutes") or 0) > 0)
    # Q3: pulang cepat DICATAT (informasi slip & rekap) — tidak memotong gaji/bonus.
    total_early_minutes = sum(int(r.get("early_leave_minutes") or 0) for r in late_rows)
    days_early = sum(1 for r in late_rows if int(r.get("early_leave_minutes") or 0) > 0)
    total_break_minutes = sum(int(r.get("break_minutes") or 0) for r in att_rows)
    total_permit_minutes = sum(int(r.get("permit_minutes") or 0) for r in att_rows)
    source_refs.update({
        "late_minutes": total_late_minutes, "days_late": days_late,
        "early_leave_minutes": total_early_minutes, "days_early_leave": days_early,
        "break_minutes": total_break_minutes, "permit_minutes": total_permit_minutes,
    })
    if fixed_scheme and n_period == 0:
        warnings.append({"type": "no_work_days", "message": "Periode ini tidak punya hari kerja di kalender kerja — "
                                                           "gaji tetap dibayar penuh tanpa prorata."})
    if fixed_scheme and n_period and n_emp == 0:
        warnings.append({"type": "not_employed", "message": "Tanggal masuk/keluar karyawan berada di luar periode ini — "
                                                           "tidak ada hari kerja yang dibayar."})
    anggap_alpa = aturan.get("tanpa_catatan") == "anggap_alpa"
    tanpa_catatan = [iso for iso, p in rencana.items() if p["baris"] == "tanpa_catatan"]
    if fixed_scheme and day_sum["tanpa_catatan"]:
        warnings.append({"type": "attendance_missing",
                         "message": (f"{day_sum['tanpa_catatan']} hari kerja tanpa catatan absen — dianggap alpa "
                                     "menurut aturan kehadiran kelompok ini. Periksa absensinya sebelum diajukan."
                                     if anggap_alpa else
                                     f"{day_sum['tanpa_catatan']} hari kerja tanpa catatan absen — HR wajib memilih "
                                     "statusnya (alpa, hadir, izin, atau sakit) sebelum gaji diajukan; sampai itu "
                                     "tidak dipotong dan bonus kehadiran tidak hangus.")})
    # Q1 (9 Nov 2026): hari kerja tanpa catatan dianggap hadir untuk bonus kehadiran (termasuk sisa periode yang
    # belum berjalan saat run dibuat) — sama dengan aturan gaji pokok. 30 Nov: kecuali aturan "anggap alpa".
    presumed_days = sum(1 for r in classified.values() if r.get("kind") == "tanpa_catatan")
    if anggap_alpa:
        presumed_days -= len(tanpa_catatan)
    # Potongan terlambat (dan pulang cepat bila aturannya "seperti terlambat") per hari.
    telat_harian = potong_telat_harian(late_rows, profile, aturan, n_period, harian_tetap, scheme=scheme)
    pulang_harian = (potong_telat_harian(late_rows, profile, aturan, n_period, harian_tetap, scheme=scheme,
                                         field="early_leave_minutes")
                     if aturan.get("pulang_cepat") == "seperti_telat" else {})
    hari_uang_harian = sum(1 for p in rencana.values() if p["efek"]["uang_harian"])

    # ─── PENDAPATAN per skema ─────────────────────────────────────────────────
    def _segments(days):
        segs: list = []
        for d in days:
            r = rules.rate_on(profile, d)
            if segs and segs[-1]["rate"] == r:
                segs[-1]["days"].append(d)
            else:
                segs.append({"rate": r, "days": [d]})
        return segs

    if scheme == "pcs":
        # Dua penulis event WIP dengan nama field berbeda (temuan FASE 15) — keduanya diterima.
        wip_rows = await db.rahaza_wip_events.find({
            "$or": [{"operator_id": emp_id}, {"employee_id": emp_id}],
            "event_type": {"$in": ["output", "complete"]},
            "event_date": _date_range_filter(period_from, period_to),
        }, {"_id": 0}).to_list(2000)
        source_refs["wip_event_count"] = len(wip_rows)

        rate_overrides = {r["process_id"]: r["rate"]
                          for r in (profile.get("pcs_process_rates") or [])
                          if r.get("process_id")}
        proc_map: dict = {}
        for ev in wip_rows:
            pid = ev.get("process_id") or "unknown"
            qty = int(ev.get("qty_done") or ev.get("qty") or 0)
            slot = proc_map.setdefault(pid, {
                "qty": 0, "process_code": ev.get("process_code") or "",
                "rate_from_event": None,
            })
            slot["qty"] += qty
            if ev.get("process_code"):
                slot["process_code"] = ev["process_code"]
            if ev.get("rate_per_pcs"):
                slot["rate_from_event"] = float(ev["rate_per_pcs"])

        for pid, info in proc_map.items():
            rate = float(rate_overrides.get(
                pid, info["rate_from_event"] if info["rate_from_event"] is not None else base_rate))
            amount = round(info["qty"] * rate)
            code = info.get("process_code") or pid
            earnings.append({
                "type": "pcs", "label": f"Borongan pcs · {code}",
                "process_code": code, "qty": info["qty"], "unit": "pcs",
                "rate": rate, "amount": amount,
            })
            source_refs["process_breakdown"][code] = {
                "qty": info["qty"], "rate": rate, "amount": amount}

    elif scheme == "hourly":
        # Tarif per tanggal: kenaikan tarif di tengah periode berlaku mulai tanggal efektifnya.
        amount = 0.0
        for r in att_rows:
            h = float(r.get("net_hours_worked") if r.get("net_hours_worked") is not None else (r.get("hours_worked") or 0))
            dd = rules._d(r.get("date")) or pt
            amount += h * rules.rate_on(profile, dd)
        earnings.append({
            "type": "hourly", "label": "Borongan jam",
            "qty": round(total_net_hours, 2), "unit": "jam",
            "rate": base_rate, "amount": round(amount),
        })

    elif scheme == "weekly":
        try:
            weeks = max(1, round(((pt - pf).days + 1) / 7))
        except Exception:  # noqa: BLE001
            weeks = 1
        if n_period:
            amount = weeks * sum(rules.rate_on(profile, d) for d in employed_wd) / n_period
        else:
            amount = weeks * base_rate
        label = "Gaji mingguan" + (f" — {n_emp}/{n_period} hari kerja" if n_period and n_emp != n_period else "")
        earnings.append({"type": "weekly", "label": label, "qty": weeks, "unit": "minggu",
                         "rate": base_rate, "amount": round(amount),
                         "work_days": n_emp, "work_days_period": n_period})

    elif scheme == "monthly":
        segs = _segments(employed_wd) if n_period else []
        if not n_period:
            earnings.append({"type": "monthly", "label": "Gaji pokok (bulanan)", "qty": 1,
                             "unit": "bulan", "rate": base_rate, "amount": round(base_rate)})
        elif len(segs) == 1 and n_emp == n_period:
            earnings.append({"type": "monthly", "label": "Gaji pokok (bulanan)", "qty": 1,
                             "unit": "bulan", "rate": segs[0]["rate"], "amount": round(segs[0]["rate"])})
        else:
            # Prorata: tarif × hari kerja dibayar ÷ hari kerja periode, satu baris per versi tarif.
            for sg in segs:
                n = len(sg["days"])
                lbl = f"Gaji pokok (bulanan) — {n}/{n_period} hari kerja"
                if len(segs) > 1:
                    lbl += f" mulai {sg['days'][0].strftime('%d/%m')}"
                earnings.append({"type": "monthly", "label": lbl, "qty": round(n / n_period, 4), "unit": "bulan",
                                 "rate": sg["rate"], "amount": round(sg["rate"] * n / n_period),
                                 "work_days": n, "work_days_period": n_period, "prorated": True})

    # ─── KOREKSI ABSEN periode final sebelumnya ───────────────────────────────
    ot_cfg = await get_overtime_settings(db)
    corr_earn, corr_ded, corr_trail = await _attendance_corrections(db, profile, emp, pf, run_id, cal, ot_cfg)
    base_earnings_total = sum(e["amount"] for e in earnings)
    earnings.extend(corr_earn)
    earnings_total = sum(e["amount"] for e in earnings)

    # ─── LEMBUR per hari (Tahap 2) ────────────────────────────────────────────
    ot_days = await _overtime_for_context(db, emp, ctx, cal, ot_cfg, rule=rules.OVERTIME_RULE)
    paid_factor = round(sum(o["factor"] for o in ot_days), 4)
    no_att = [o["date"] for o in ot_days if o["basis"] == "pengajuan tanpa absen"]
    if no_att:
        warnings.append({"type": "overtime_no_attendance",
                         "message": f"Lembur disetujui tanpa catatan absen ({', '.join(_to_date(d).strftime('%d/%m') for d in no_att)})"
                                    " — tidak dibayar. Lengkapi absen pulang / jam lembur di absensi bila lemburnya ada."})
    for msg in rules.overtime_limit_warnings(ot_days):
        warnings.append({"type": "overtime_limit", "message": f"Lembur melebihi batas PP 35/2021 — {msg}."})
    paid_hours = round(sum(o["paid_hours"] for o in ot_days), 2)
    unpaid_hours = round(sum(o["hours"] - o["paid_hours"] for o in ot_days if o["basis"] == "tanpa pengajuan"), 2)
    fixed_allow_full = sum(float(al.get("amount") or 0) for al in applicable_allowances
                           if al.get("is_fixed_wage") and (al.get("calc_type") or "fixed") == "fixed")
    upah_tetap_contract = base_rate + fixed_allow_full
    overtime_amount = 0
    overtime_basis = "none"
    overtime_base_hourly = 0.0
    overtime_warning = None
    if paid_factor > 0:
        first_mult = float(ot_cfg.get("first_hour_multiplier") or 1.5)
        if ot_rate > 0:
            # Tarif Profil Gaji = Rp per jam lembur pertama hari kerja → upah sejam = tarif ÷ pengali jam ke-1.
            overtime_base_hourly, overtime_basis = ot_rate / first_mult, "profile"
        elif scheme == "hourly" and base_rate > 0:
            overtime_base_hourly, overtime_basis = base_rate, "upah_sejam"
        elif ot_cfg.get("basis") == "upah_tetap_div_173" and scheme == "monthly" and upah_tetap_contract > 0:
            overtime_base_hourly = upah_tetap_contract / float(ot_cfg.get("divisor") or 173)
            overtime_basis = "upah_tetap_div_173"
        else:
            overtime_warning = (f"Ada {paid_hours:g} jam lembur disetujui tetapi tarif lembur Profil Gaji = 0 dan aturan "
                                "cadangan tidak berlaku (bukan skema bulanan / basis 'manual') — lembur TIDAK dibayar. "
                                "Isi tarif lembur di Profil Gaji atau Pengaturan gaji.")
        overtime_amount = round(overtime_base_hourly * paid_factor)
        source_refs["overtime_factor"] = paid_factor
    if overtime_warning:
        warnings.append({"type": "overtime_rate_zero", "message": overtime_warning})
    if unpaid_hours > 0:
        source_refs["overtime_unapproved_hours"] = unpaid_hours
        warnings.append({"type": "overtime_unapproved",
                         "message": f"{unpaid_hours:g} jam lembur tanpa pengajuan disetujui — tidak dibayar sampai HR "
                                    "menandainya dibayar di absensi."})

    # ─── TUNJANGAN ────────────────────────────────────────────────────────────
    # Bonus kehadiran (30 Nov 2026): komponen bertanda `bonus_kehadiran`; bila belum ada yang ditandai, cara lama
    # (daftar di pengaturan bonus lama / nama memuat "kehadiran"). Alasan hangus dari aturan kehadiran.
    bonus_cfg = await get_attendance_bonus_settings(db)
    # Tinjauan 30 Nov: begitu SATU komponen aktif ditandai, cara lama (tebak dari nama "kehadiran") tidak dipakai
    # untuk staf mana pun — dulu staf yang komponennya tidak ditandai tetap kena tebakan nama.
    ada_bendera_bonus = any(a.get("bonus_kehadiran") for a in applicable_allowances) or bool(
        await db.da_payroll_allowances.find_one({"bonus_kehadiran": True, "is_active": {"$ne": False}},
                                                {"_id": 0, "allowance_id": 1}))

    def _komponen_bonus(al: dict) -> bool:
        return bool(al.get("bonus_kehadiran")) if ada_bendera_bonus else rules.is_attendance_bonus(al, bonus_cfg)

    hitung_bonus = {"baris": {}, "hari_telat": days_late, "menit_telat": total_late_minutes,
                    "hari_hadir": days_hadir + presumed_days}
    for p in rencana.values():
        nama = "alpa" if (p["baris"] == "tanpa_catatan" and anggap_alpa) else p["baris"]
        if nama == "tanpa_catatan":
            continue
        hitung_bonus["baris"][nama] = hitung_bonus["baris"].get(nama, 0) + (0.5 if p["setengah"] else 1)
    allowance_items: list = []
    allowance_total = 0.0
    fixed_wage_allowance = 0.0   # dasar iuran BPJS skema non-bulanan (upah tetap periode ini)
    base_for_pct = earnings_total + overtime_amount

    for al in applicable_allowances:
        amt_cfg = float(al.get("amount") or 0)
        calc_type = al.get("calc_type") or "fixed"
        warning = None

        if calc_type == "percentage_gross":
            amount = base_for_pct * (amt_cfg / 100.0)
        elif calc_type == "per_day_attendance":
            # 30 Nov 2026: + hari kejadian yang menurut aturan kehadiran tetap dibayar uang hariannya
            amount = amt_cfg * (days_hadir + hari_uang_harian)
        elif calc_type == "per_hour_worked":
            amount = amt_cfg * total_net_hours
        elif calc_type == "fixed":
            amount = amt_cfg * emp_factor   # prorata masa kerja (skema bulanan/mingguan)
        else:
            amount = amt_cfg
            warning = (f"calc_type '{calc_type}' tidak dikenal — dihitung sebagai "
                       f"'fixed'. Perbaiki template tunjangan.")
            log.warning(f"[payroll] allowance {al.get('name')} calc_type tidak dikenal: {calc_type}")

        item = {
            "allowance_id": al.get("allowance_id"),
            "name": al.get("name", "Tunjangan"),
            "label": al.get("name", "Tunjangan"),
            "calc_type": calc_type,
            "rate": amt_cfg,
            "qty": (days_hadir + hari_uang_harian if calc_type == "per_day_attendance"
                    else round(total_net_hours, 2) if calc_type == "per_hour_worked"
                    else round(emp_factor, 4) if calc_type == "fixed" and emp_factor != 1 else 1),
            "amount": round(amount),
            "is_fixed_wage": bool(al.get("is_fixed_wage")),
        }
        if warning:
            item["warning"] = warning
        if _komponen_bonus(al):
            item["bonus_kehadiran"] = True
            reasons = ak.alasan_bonus_hangus(aturan, hitung_bonus)
            if reasons:
                item.update(amount=0, forfeited=True, forfeit_reasons=reasons,
                            label=f"{item['label']} — hangus: {', '.join(reasons)}")
        allowance_items.append(item)
        allowance_total += item["amount"]
        if item["is_fixed_wage"]:
            fixed_wage_allowance += item["amount"]

    gross = earnings_total + overtime_amount + allowance_total

    # ─── POTONGAN ─────────────────────────────────────────────────────────────
    deductions: list = []
    deductions_total = 0.0

    # (1) KETERLAMBATAN — per hari menurut aturan kehadiran kelompok (30 Nov 2026; dulu `late_penalty`).
    late_amount = sum(telat_harian.values())
    if late_amount > 0:
        deductions.append({
            "type": "late", "label": f"Potongan terlambat ({total_late_minutes} menit)",
            "minutes": total_late_minutes, "days": days_late, "dates": sorted(telat_harian),
            "amount": late_amount,
        })
        deductions_total += late_amount
    early_amount = sum(pulang_harian.values())
    if early_amount > 0:
        deductions.append({
            "type": "early_leave", "label": f"Potongan pulang cepat ({total_early_minutes} menit)",
            "minutes": total_early_minutes, "days": days_early, "dates": sorted(pulang_harian),
            "amount": early_amount,
        })
        deductions_total += early_amount

    # (2) TIDAK MASUK — per hari menurut tabel kejadian aturan kehadiran (30 Nov 2026): alpa, izin/sakit/cuti
    #     (keputusan HR memilih baris "dengan/tanpa bukti"), setengah hari, tanpa catatan (bila "anggap alpa").
    #     Gaji per hari = (tarif + komponen bertanda) ÷ hari kerja periode. Skema bulanan saja.
    hari_potong = [(iso, p) for iso, p in rencana.items() if p["potong_rp"] > 0]
    if scheme == "monthly" and n_period and hari_potong:
        amount = sum(p["potong_rp"] for _, p in hari_potong)
        alpa_hari = sum(p["efek"]["bobot"] for _, p in hari_potong
                        if p["baris"] == "alpa" or p["baris"] == "tanpa_catatan")
        lain_hari = sum(p["efek"]["bobot"] for _, p in hari_potong) - alpa_hari
        total_hari = alpa_hari + lain_hari
        parts = []
        if alpa_hari:
            parts.append(f"alpa {alpa_hari:g}")
        if lain_hari:
            parts.append(f"izin/sakit/cuti tidak dibayar {round(lain_hari, 2):g}")
        deductions.append({
            "type": "absence",
            "label": f"Potongan tidak masuk ({round(total_hari, 2):g} hari: {', '.join(parts)})",
            "days": round(total_hari, 4), "alpa_days": round(alpa_hari, 4),
            "unpaid_leave_days": round(lain_hari, 4), "divisor": n_period,
            "daily_rate": round(ak.gaji_harian(base_rate + harian_tetap, n_period)),
            "dates": [iso for iso, _ in hari_potong], "amount": amount,
        })
        deductions_total += amount
        source_refs["absence_days"] = round(total_hari, 4)
        source_refs["absence_amount"] = amount
    for c in corr_ded:
        deductions.append(c)
        deductions_total += c["amount"]

    # (3) BPJS + PPh21 — SEMUA skema (Tahap 2), dihitung kumulatif per BULAN PAJAK (bulan period_to):
    #     iuran/pajak bulan itu dikurangi yang sudah dipotong slip run lain di bulan yang sama
    #     (run mingguan tidak memotong iuran bulanan 4×). Dihitung SEBELUM kasbon.
    #     Dasar iuran BPJS skema bulanan = UPAH TETAP kontrak (gaji pokok + tunjangan tetap, tidak dipotong
    #     absen/prorata); skema lain = upah periode (borongan/jam/mingguan + tunjangan tetap) kumulatif.
    bpjs_employer = {"kes": 0, "jht": 0, "jp": 0, "jkk": 0, "jkm": 0, "kes_total": 0, "tk_total": 0, "total": 0}
    bpjs_programs = {"kes": False, "jht": False, "jp": False, "jkk_jkm": False}
    tax_info: dict = {"tax_month": period_to[:7]}
    try:
        bpjs_programs = resolve_bpjs_programs(emp)
        apply_bpjs = any(bpjs_programs.values())
        from routes.rahaza_payroll_tax import apply_jp_ceiling_schedule
        bpjs_cfg = apply_jp_ceiling_schedule(await get_bpjs_settings(db), pt)   # M4: plafon JP per tanggal
        pph_cfg = await get_pph21_settings(db)
        figs = await angka_pajak_tahun(db, emp_id, period_to[:4], run_id)
        month_prior = [f for f in figs if f["tax_month"] == tax_info["tax_month"]]
        pm = {k: sum(f[k] for f in month_prior) for k in ("taxable", "bpjs_base", "pph21", "kes", "jht", "jp")}
        pm_er = {k: sum(f["er"][k] for f in month_prior) for k in ("kes", "jht", "jp", "jkk", "jkm")}

        if scheme == "monthly":
            last_day = employed_wd[-1] if employed_wd else pt
            this_base = rules.rate_on(profile, last_day) + fixed_allow_full
            month_base = this_base
        else:
            this_base = base_earnings_total + fixed_wage_allowance
            month_base = pm["bpjs_base"] + this_base
        tax_info.update(bpjs_base=round(this_base), bpjs_month_base=round(month_base))
        mb = compute_bpjs(month_base, programs=bpjs_programs, cfg=bpjs_cfg) if apply_bpjs else _bpjs_zero()
        cur = {"kes_emp": max(0, mb["kes_emp"] - _round(pm["kes"])),
               "jht_emp": max(0, mb["jht_emp"] - _round(pm["jht"])),
               "jp_emp": max(0, mb["jp_emp"] - _round(pm["jp"])),
               "kes_comp": max(0, mb["kes_comp"] - _round(pm_er["kes"])),
               "jht_comp": max(0, mb["jht_comp"] - _round(pm_er["jht"])),
               "jp_comp": max(0, mb["jp_comp"] - _round(pm_er["jp"])),
               "jkk_comp": max(0, mb["jkk_comp"] - _round(pm_er["jkk"])),
               "jkm_comp": max(0, mb["jkm_comp"] - _round(pm_er["jkm"]))}
        rates = bpjs_cfg.get("rates") or {}
        for key, typ, lbl, rk in (("kes_emp", "bpjs_kesehatan", "BPJS Kesehatan", "kes_emp"),
                                  ("jht_emp", "bpjs_jht", "BPJS Ketenagakerjaan JHT", "jht_emp"),
                                  ("jp_emp", "bpjs_jp", "BPJS Ketenagakerjaan JP", "jp_emp")):
            if cur[key] > 0:
                deductions.append({"label": f"{lbl} ({_pct(rates.get(rk, 0))})", "amount": cur[key], "type": typ})
                deductions_total += cur[key]
        source_refs["bpjs_base_upah_tetap"] = round(this_base)
        if apply_bpjs:
            kes_t = cur["kes_comp"]
            tk_t = cur["jht_comp"] + cur["jp_comp"] + cur["jkk_comp"] + cur["jkm_comp"]
            bpjs_employer = {"kes": cur["kes_comp"], "jht": cur["jht_comp"], "jp": cur["jp_comp"],
                             "jkk": cur["jkk_comp"], "jkm": cur["jkm_comp"], "kes_total": kes_t, "tk_total": tk_t,
                             "total": kes_t + tk_t, "jkk_risk_tier": bpjs_cfg.get("jkk_risk_tier")}

        # PPh21 — bruto = upah (bruto − potongan terlambat/tidak masuk) + premi JKK/JKM/Kes perusahaan.
        if pph_cfg.get("enabled"):
            wage_cut = sum(float(d["amount"]) for d in deductions if d.get("type") in SYSTEM_WAGE_DEDUCTIONS)
            premiums = (cur["jkk_comp"] + cur["jkm_comp"] + cur["kes_comp"]) if pph_cfg.get("employer_premiums_taxable") else 0
            taxable = max(0.0, gross - wage_cut) + premiums
            # 2026-11-09 (H3): rumus PPh21 satu tempat (`pph21_line`) — dipakai juga penyesuaian slip (Adj).
            res = pph21_line(pph_cfg=pph_cfg, figs=figs, tax_month=tax_info["tax_month"], taxable=taxable,
                             jht_jp_this=cur["jht_emp"] + cur["jp_emp"], emp=emp, scheme=scheme, pt=pt,
                             end=ctx["end"])
            res["label"] = label_pph21_insentif(res["label"], figs, tax_info["tax_month"])
            warnings.extend(res["warnings"])
            pph = res["amount"]
            if pph > 0:
                deductions.append({"label": res["label"], "amount": pph, "type": "pph21"})
                deductions_total += pph
            tax_info.update(taxable_gross=round(taxable), pph21=res["detail"])
        else:
            tax_info.update(taxable_gross=round(max(0.0, gross)), pph21={"method": "off"})
    except Exception as e:  # noqa: BLE001
        log.warning(f"PPh21/BPJS calculation failed for {emp_id}: {e}")
        warnings.append({"type": "tax_error", "message": f"BPJS/PPh21 gagal dihitung: {e}"})

    # (4) KASBON / PINJAMAN — dibatasi sisa gaji yang tersedia (THP tidak boleh negatif).
    #     Iter 120: dulu memotong SELURUH saldo kasbon walau gaji periode lebih kecil ⇒ net_pay minus.
    try:
        period_ym = rules.payroll_month(period_from, period_to)   # M2: bulan gaji = bulan akhir periode
        active_ks = await db.dewi_kasbon_requests.find({
            "employee_id": emp_id,
            "status": "disbursed",
            "deduction_start_period": {"$lte": period_ym},
        }, {"_id": 0, "documents": 0}).sort("disbursed_at", 1).to_list(20)
        available = max(round(gross - deductions_total), 0)
        # Tahap 1: cicilan bulan ini yang sudah diklaim slip run lain (draft/final) tidak dipotong lagi.
        claimed = await kasbon_claimed_by_other_runs(
            db, emp_id, period_ym, [ks.get("id") for ks in active_ks if ks.get("id")])
        if claimed:
            source_refs["kasbon_skipped_other_run"] = [
                {"kasbon_id": k, "run_number": rn} for k, rn in claimed.items()]
        for ks in active_ks:
            if available <= 0:
                break
            outstanding = float(ks.get("outstanding_balance", 0))
            if outstanding <= 0:
                continue
            if ks.get("id") in claimed:
                continue
            # 30 Nov 2026 (owner, cut-off 26–25): kasbon yang cair SESUDAH akhir periode masuk proses gaji berikutnya.
            cair = tanggal_cair_kasbon(ks)
            if cair and cair > str(period_to)[:10]:
                source_refs.setdefault("kasbon_cair_sesudah_periode", []).append(
                    {"kasbon_id": ks.get("id"), "tanggal_cair": cair})
                continue
            # FIN-16: potongan payroll yang SUDAH dicatat Keuangan untuk periode ini tidak dipotong lagi
            if any(r.get("period") == period_ym and r.get("method") == "payroll_deduction"
                   for r in (ks.get("repayments") or [])):
                continue
            deduct_amt = (outstanding if ks.get("type") == "kasbon"
                          else min(float(ks.get("installment_amount", 0)), outstanding))
            deduct_amt = round(min(deduct_amt, available))
            if deduct_amt > 0:
                row = {
                    "type": "kasbon", "kasbon_id": ks.get("id"),
                    "label": f"Potongan {ks.get('type_label', 'Kasbon')} {ks.get('request_number', '')}".strip(),
                    "amount": deduct_amt,
                }
                if deduct_amt < round(outstanding):
                    row["capped"] = True
                    row["outstanding_after"] = round(outstanding - deduct_amt)
                    sisa = f"{round(outstanding - deduct_amt):,}".replace(",", ".")
                    row["label"] += f" (sebagian, sisa {sisa})"
                deductions.append(row)
                deductions_total += deduct_amt
                available -= deduct_amt
    except Exception as e:  # noqa: BLE001
        log.warning(f"Kasbon deduction failed for {emp_id}: {e}")

    net_pay = gross - deductions_total
    if net_pay < 0:
        warnings.append({"type": "negative_net",
                         "message": f"Gaji bersih minus Rp {-net_pay:,.0f} — potongan melebihi bruto. Run tidak bisa "
                                    "difinalisasi sebelum diperbaiki.".replace(",", ".")})

    return {
        "id": _uid(),
        "employee_id": emp_id,
        "employee_code": emp.get("employee_code") or "",
        "employee_name": emp.get("name") or emp.get("full_name") or "",
        "department": emp.get("department") or "",
        "job_title": emp.get("job_title") or "",
        "pay_scheme": scheme,
        "period_from": period_from,
        "period_to": period_to,
        "earnings": earnings,
        "earnings_total": earnings_total,
        "overtime_hours": paid_hours,
        "overtime_rate": round(overtime_base_hourly * float(ot_cfg.get("first_hour_multiplier") or 1.5), 2)
        if overtime_basis == "profile" else round(overtime_base_hourly, 2),
        "overtime_amount": overtime_amount,
        # 2026-11-02 (K24) + 2026-11-06 (Tahap 2): asal tarif lembur + rincian per hari
        "overtime_basis": overtime_basis,
        "overtime_base_hourly": round(overtime_base_hourly, 2),
        "overtime_entries": ot_days,
        "overtime_warning": overtime_warning,
        # 2026-11-02 (K22/K23): kepesertaan BPJS yang dipakai + iuran perusahaan (informasi & jurnal)
        "bpjs_programs": bpjs_programs,
        "bpjs_employer": bpjs_employer,
        "allowances": allowance_items,
        "allowance_total": round(allowance_total),
        "total_hours_worked": round(total_hours, 2),
        "net_hours_worked": round(total_net_hours, 2),
        "days_hadir": days_hadir,
        "days_late": days_late,
        "late_minutes": total_late_minutes,
        "early_leave_minutes": total_early_minutes,     # Q3: informasi, tidak memotong
        "days_early_leave": days_early,
        "overtime_rule": rules.OVERTIME_RULE,
        "payroll_month": rules.payroll_month(period_from, period_to),
        "break_minutes": total_break_minutes,
        "permit_minutes": total_permit_minutes,
        # 2026-11-06 (Tahap 2): dasar hitung yang terlihat di slip + jejak untuk koreksi sesudah kunci
        "work_days": {"period": n_period, "employed": n_emp, "per_week": cal["work_days_per_week"],
                      "join_date": ctx["join"].isoformat() if ctx["join"] else None,
                      "end_date": ctx["end"].isoformat() if ctx["end"] else None},
        "attendance_summary": day_sum,
        "attendance_snapshot": rules.snapshot_of(classified if scheme == "monthly"
                                                 else {k: {**v, "weight": 0.0} for k, v in classified.items()},
                                                 ot_days,
                                                 potong=potong_per_tanggal(rencana, telat_harian, pulang_harian)),
        # 30 Nov 2026 — aturan kehadiran & linimasa
        "aturan": {"group_id": kelompok, "versi_id": versi_id},
        "gaji_harian": round(ak.gaji_harian(base_rate + harian_tetap, n_period)) if scheme == "monthly" else 0,
        "upah_menit": round(ak.upah_menit(ak.gaji_harian(base_rate + harian_tetap, n_period),
                                          aturan.get("jam_kerja_per_hari") or 7), 2) if scheme == "monthly" else 0,
        "dasar_harian_komponen": round(harian_tetap),
        "tanpa_catatan": tanpa_catatan,
        "harian": rincian_harian(pf, pt, events=ctx["events"], classified=classified, period_wd=period_wd,
                                 rencana=rencana, telat=telat_harian, pulang=pulang_harian, late_rows=late_rows,
                                 alasan_cuti={lv.get("id"): lv.get("pay_decision_reason") for lv in ctx["leaves"]},
                                 ot_days=ot_days),
        "corrections": corr_trail,
        "tax": tax_info,
        "warnings": warnings,
        "gross_pay": gross,
        "deductions": deductions,
        "deductions_total": deductions_total,
        "net_pay": net_pay,
        "source_refs": source_refs,
        "notes": "",
    }


# ═══════════════════════════════════════════════════════════════════════════════
# RUN: PERINGATAN, HITUNG ULANG, PEMISAHAN TUGAS, KUNCI (Tahap 2, 2026-11-06)
# ═══════════════════════════════════════════════════════════════════════════════

LABEL_PERINGATAN = {
    "pph21_overpaid": "PPh 21 lebih potong", "no_work_days": "Periode tanpa hari kerja di kalender kerja",
    "not_employed": "Tanggal masuk/keluar di luar periode", "attendance_missing": "Absensi belum lengkap",
    "overtime_no_attendance": "Lembur tanpa catatan absen", "overtime_limit": "Lembur melebihi batas PP 35/2021",
    "overtime_rate_zero": "Lembur tanpa tarif", "recalc_skipped": "Slip tidak ikut dihitung ulang",
    # 7 Des 2026: insentif Marketing cair sesudah run dihitung (core.insentif_marketing.pencairan)
    "insentif_baru": "Insentif Marketing cair sesudah gaji dihitung — hitung ulang",
}


def peringatan_total(warnings: list) -> list:
    """30 Nov 2026 (pengguna): Finance/Accounting hanya melihat TOTAL gaji — peringatan run dikelompokkan per jenis
    dengan jumlah staf, tanpa nama staf atau angka per orang dari teks aslinya."""
    out: dict = {}
    for w in warnings or []:
        jenis = w.get("type") if w.get("type") in LABEL_PERINGATAN else "lain"
        g = out.setdefault(jenis, {"type": jenis, "jumlah": 0,
                                   "message": LABEL_PERINGATAN.get(jenis, "Peringatan lain")})
        g["jumlah"] += 1
    return list(out.values())


def run_warnings(payslips: list) -> list:
    """Peringatan run dari slip (ditampilkan di layar Proses Gaji)."""
    return [{"type": w.get("type"), "employee_id": s.get("employee_id"), "employee_name": s.get("employee_name") or "",
             "message": w.get("message")}
            for s in payslips for w in (s.get("warnings") or [])]


def negative_net_slips(payslips: list) -> list:
    return [{"employee_id": s.get("employee_id"), "employee_name": s.get("employee_name") or s.get("employee_code") or "",
             "net_pay": float(s.get("net_pay") or 0)}
            for s in payslips if float(s.get("net_pay") or 0) < 0]


def _adj_key(d: dict) -> tuple:
    return ((d.get("type") or "").lower(), d.get("kasbon_id") or "", "" if d.get("kasbon_id") else (d.get("label") or ""))


def carry_manual_adjustments(old: dict, new: dict) -> dict:
    """Hitung ulang run draft: penyesuaian manual HR (pendapatan ±, potongan tambahan, pengurangan baris
    potongan sistem) DIPERTAHANKAN di atas hasil hitung baru."""
    addition = round(float(old.get("manual_addition") or 0))
    deduction = round(float(old.get("manual_deduction") or 0))
    reduced = {_adj_key(d): float(d.get("amount") or 0) for d in (old.get("deductions") or []) if d.get("adjusted")}
    lines = []
    for d in new.get("deductions") or []:
        d = dict(d)
        k = _adj_key(d)
        if k in reduced and not str(d.get("type") or "").lower().startswith(("bpjs", "pph21")):
            orig = float(d.get("amount") or 0)
            d["original_amount"] = orig
            d["amount"] = round(min(reduced[k], orig))
            d["adjusted"] = abs(d["amount"] - orig) > 0.01
        lines.append(d)
    gross_base = float(new.get("gross_pay") or 0)
    out = {**new, "deductions": lines, "id": old.get("id") or new.get("id")}
    for k in ("run_id", "run_number", "created_at", "adjustments_log", "adjustment_notes"):
        if k in old:
            out[k] = old[k]
    if addition or deduction or any(d.get("adjusted") for d in lines):
        out.update(manual_addition=addition, manual_deduction=deduction, gross_before_adjustment=gross_base,
                   gross_pay=round(gross_base + addition))
    ded_total, _net = _payslip_totals(out, deductions=lines, manual_deduction=deduction)
    out["deductions_total"] = ded_total
    out["net_pay"] = float(out["gross_pay"]) - ded_total
    return out


SOD_OVERRIDE_ROLES = ("superadmin", "admin", "owner")


def check_segregation(run: dict, user: dict, action: str, reason: str | None,
                      oleh: tuple = ("created_by",)) -> dict | None:
    """K25 (Tahap 2): finalisasi & pembayaran gaji oleh orang LAIN dari pembuat run. Admin/owner boleh
    mengecualikan dengan alasan (dicatat). Return catatan pengecualian atau None; melempar 403 bila ditolak.
    30 Nov 2026: `oleh` = kolom pelaku yang tidak boleh sama (Cek gaji: pembuat DAN pengaju)."""
    uid = user.get("id")
    if not uid or not any(run.get(f) == uid for f in oleh):
        return None
    asal = "membuat" if run.get("created_by") == uid else "mengajukan"
    role = (user.get("role") or "").lower()
    what = {"finalize": "memfinalisasi", "check": "memeriksa"}.get(action, "membayar")
    if role in SOD_OVERRIDE_ROLES and (reason or "").strip():
        return {"action": action, "by": user.get("id"), "by_name": user.get("name", ""), "role": role,
                "reason": reason.strip(), "at": _now()}
    if role in SOD_OVERRIDE_ROLES:
        raise HTTPException(403, (f"Pemisahan tugas: Anda {asal} proses gaji ini, jadi tidak boleh {what}nya sendiri. "
                                  "Sebagai admin/owner Anda boleh mengecualikan dengan mengisi alasan."))
    pasif = "buat" if asal == "membuat" else "ajukan"
    raise HTTPException(403, (f"Pemisahan tugas: proses gaji ini Anda {pasif} sendiri — {what} harus dilakukan "
                              "pengguna lain (atau admin/owner dengan alasan)."))


async def apply_correction_trail(db, payslips: list, *, revert: bool = False) -> int:
    """Run final: tandai koreksi absen yang dibawa slipnya sebagai sudah dibayar (jejak slip asal diperbarui).
    `revert=True` (run dibatalkan): kembalikan jejak supaya koreksi dibawa lagi oleh run berikutnya."""
    n = 0
    for s in payslips or []:
        for c in s.get("corrections") or []:
            snap = c.get("prev_snapshot") if revert else c.get("new_snapshot")
            if c.get("source_slip_id") and snap is not None:
                await db.rahaza_payslips.update_one({"id": c["source_slip_id"]},
                                                    {"$set": {"attendance_snapshot_current": snap}})
                n += 1
            # koreksi absen (paket absen) yang ikut dibayar run ini → applied; run dibatalkan → pending lagi
            for cid in c.get("attendance_correction_ids") or []:
                adj = ({"status": "pending", "run_id": None, "applied_at": None} if revert else
                       {"status": "applied", "run_id": s.get("run_id"), "applied_at": datetime.now(timezone.utc)})
                await db.rahaza_attendance_corrections.update_one({"id": cid}, {"$set": {"payroll_adjustment": adj}})
    return n


# Kunci absensi — paket absen memanggil `is_attendance_locked(db, employee_id, date)` dari modul ini.
from routes.rahaza_payroll_rules import attendance_lock, is_attendance_locked  # noqa: E402,F401


# ═══════════════════════════════════════════════════════════════════════════════
# HELPER BERSAMA SDM ↔ KEUANGAN (2026-11-02, paket P5)
# Dipakai payroll, kasbon, uang muka dinas, penyelesaian dinas, dan klaim biaya
# supaya aturan "tanggal WIB", "rekening = kas/bank nyata", "run tidak ganda", dan
# "notifikasi ke pemohon" punya SATU definisi, bukan salinan per modul.
# ═══════════════════════════════════════════════════════════════════════════════

def _today_wib() -> date:
    """Tanggal hari ini menurut WIB (No.54(a)) — delegasi ke SSOT utils.waktu.today_wib."""
    return today_wib()


def parse_ymd(value, *, field: str = "tanggal", default: date | None = None) -> date:
    """'YYYY-MM-DD' → date. Kosong → `default` (bawaan: hari ini WIB). Format salah → HTTP 400.

    2026-11-02: dulu tanggal transaksi yang diisi pengguna (tanggal cair/bayar) diabaikan dan
    jurnal selalu bertanggal hari ini — kasbon cair 15 Okt tercatat 1 Nov (laporan Okt meleset)."""
    if value in (None, ""):
        return default or today_wib()
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        raise HTTPException(400, f"Format {field} harus YYYY-MM-DD (diterima: {value!r}).")


def employee_is_active(emp: dict | None) -> bool:
    """Karyawan dianggap aktif kecuali `active` eksplisit False (data master SDM)."""
    return emp is not None and emp.get("active") is not False


def periods_overlap(a_from: str, a_to: str, b_from: str, b_to: str) -> bool:
    """Dua periode ISO (YYYY-MM-DD) beririsan (batas inklusif)."""
    return str(a_from)[:10] <= str(b_to)[:10] and str(b_from)[:10] <= str(a_to)[:10]


async def find_duplicate_run_conflicts(db, period_from: str, period_to: str, profiles: list,
                                       exclude_run_id: str | None = None) -> list:
    """Slip yang SUDAH ada di run lain (status ≠ cancelled) untuk karyawan + skema yang sama dan
    periode beririsan.

    2026-11-02 (P5 butir 1): dulu run kedua Okt dibuat & difinalisasi → 6-2100 = 2× 58.170.500.
    Dicek per karyawan+skema (bukan sekadar tanggal header) supaya run parsial (mis. hanya Satria)
    juga tidak bisa digaji dua kali, dan periode tumpang-tindih (30 Sep–31 Okt vs 1–31 Okt) ikut tertangkap."""
    q = {"status": {"$ne": "cancelled"}, "period_from": {"$lte": period_to}, "period_to": {"$gte": period_from}}
    if exclude_run_id:
        q["id"] = {"$ne": exclude_run_id}
    runs = await db.rahaza_payroll_runs.find(
        q, {"_id": 0, "id": 1, "run_number": 1, "period_from": 1, "period_to": 1, "status": 1}).to_list(500)
    runs = [r for r in runs if periods_overlap(period_from, period_to, r.get("period_from"), r.get("period_to"))]
    if not runs or not profiles:
        return []
    scheme_of = {p["employee_id"]: p.get("pay_scheme") for p in profiles}
    run_map = {r["id"]: r for r in runs}
    slips = await db.rahaza_payslips.find(
        {"run_id": {"$in": list(run_map)}, "employee_id": {"$in": list(scheme_of)}},
        {"_id": 0, "run_id": 1, "employee_id": 1, "employee_name": 1, "pay_scheme": 1}).to_list(5000)
    out = []
    for s in slips:
        want = scheme_of.get(s.get("employee_id"))
        # slip lama tanpa pay_scheme dianggap skema yang sama (lebih aman menolak daripada gaji ganda)
        if s.get("pay_scheme") in (None, "", want):
            r = run_map[s["run_id"]]
            out.append({"employee_id": s.get("employee_id"), "employee_name": s.get("employee_name") or "",
                        "pay_scheme": want, "run_id": r["id"], "run_number": r.get("run_number"),
                        "run_status": r.get("status"), "period_from": r.get("period_from"),
                        "period_to": r.get("period_to")})
    return out


async def list_payment_cash_accounts(db) -> list:
    """Rekening kas/bank AKTIF yang nyata (master Kas & Bank) dan akun GL-nya postable.

    2026-11-02 (P5 butir 7): pengganti daftar hard-code di layar (berisi 1-1200 = akun header
    dan 1-1203 = tidak ada di bagan akun)."""
    from core.fin_statements import cash_account_codes
    codes = await cash_account_codes(db)
    postable = {a["code"]: a async for a in db.rahaza_coa_accounts.find(
        {"code": {"$in": sorted(codes)}, "active": True, "is_group": {"$ne": True}}, {"_id": 0, "code": 1, "name": 1})}
    rows = await db.rahaza_cash_accounts.find({"active": True}, {"_id": 0}).sort("code", 1).to_list(500)
    return [{"id": r.get("id"), "code": r.get("code"), "name": r.get("name") or postable[r["gl_account_code"]].get("name"),
             "gl_account_code": r.get("gl_account_code"), "type": r.get("type") or "",
             "bank_name": r.get("bank_name") or "", "account_number": r.get("account_number") or "",
             "entity": r.get("entity") or "DA"}   # Tahap 8: pemilik rekening (layar menyaring per CV)
            for r in rows if r.get("gl_account_code") in postable]


async def resolve_payment_account(db, *, cash_account_id: str | None = None, gl_code: str | None = None,
                                  default_code: str | None = None, purpose: str = "Pembayaran") -> dict:
    """SATU pintu memilih rekening uang keluar/masuk. Return {gl_code, name, cash_account_id}.

    Urutan: rekening yang dipilih (`cash_account_id`) → kode akun yang dikirim → bawaan profil.
    Ditolak (HTTP 400) bila bukan akun kas/bank postable — 2026-11-02 (P5 butir 4/7): dulu
    pembayaran gaji ke 6-2900 (akun beban) diterima, dan rekening pilihan pengguna diabaikan."""
    from core.fin_statements import cash_account_codes
    acc_id = (cash_account_id or "").strip()
    code = (gl_code or "").strip()
    ca = None
    if acc_id:
        ca = await db.rahaza_cash_accounts.find_one({"id": acc_id}, {"_id": 0})
        if not ca or ca.get("active") is False:
            raise HTTPException(400, f"{purpose}: rekening yang dipilih tidak ditemukan atau tidak aktif.")
        code = (ca.get("gl_account_code") or "").strip()
        if not code:
            raise HTTPException(400, f"{purpose}: rekening '{ca.get('name')}' belum tertaut ke akun GL "
                                     "(sinkronkan di Keuangan → Kas & Bank).")
    if not code:
        code = (default_code or "").strip()
    if not code:
        raise HTTPException(400, f"{purpose}: rekening kas/bank wajib dipilih.")
    coa = await db.rahaza_coa_accounts.find_one({"code": code, "active": True}, {"_id": 0, "name": 1, "is_group": 1})
    if not coa:
        raise HTTPException(400, f"{purpose}: akun GL '{code}' tidak ditemukan atau tidak aktif.")
    if coa.get("is_group"):
        raise HTTPException(400, f"{purpose}: akun '{code} {coa.get('name', '')}' adalah akun header — "
                                 "pilih rekening kas/bank yang spesifik.")
    if code not in await cash_account_codes(db):
        raise HTTPException(400, f"{purpose}: akun '{code} {coa.get('name', '')}' bukan akun kas/bank. "
                                 "Uang hanya boleh keluar/masuk lewat rekening kas atau bank.")
    if not ca:
        ca = await db.rahaza_cash_accounts.find_one({"gl_account_code": code, "active": {"$ne": False}},
                                                    {"_id": 0, "id": 1, "name": 1})
    return {"gl_code": code, "name": (ca or {}).get("name") or coa.get("name") or code,
            "cash_account_id": (ca or {}).get("id")}


def is_own_request(doc: dict | None, user: dict | None, own_employee_ids=()) -> bool:
    """True bila `user` adalah pengaju/pemilik dokumen (kasbon, dinas, penyelesaian dinas, klaim).

    Dicocokkan: employee_id / created_by = id akun login, submitted_by = email login, atau
    employee_id ∈ id karyawan milik akun login (`own_employee_ids`)."""
    if not doc or not user:
        return False
    uid = user.get("id")
    if uid and uid in {doc.get("employee_id"), doc.get("created_by")}:
        return True
    email = str(user.get("email") or "").strip().lower()
    if email and email == str(doc.get("submitted_by") or "").strip().lower():
        return True
    return bool(own_employee_ids) and doc.get("employee_id") in set(own_employee_ids)


def ensure_not_self_approval(doc: dict, user: dict, *, own_employee_ids=(), what: str = "pengajuan") -> None:
    """K25 (keputusan owner 2026-11-02): pemisahan tugas uang keluar — pengaju ≠ penyetuju.
    Penyetuju TIDAK boleh menyetujui miliknya sendiri (berlaku untuk semua peran)."""
    if is_own_request(doc, user, own_employee_ids):
        raise HTTPException(403, (f"Pemisahan tugas: Anda tidak boleh menyetujui {what} milik/ajuan Anda sendiri. "
                                  "Minta penyetuju lain."))


async def split_own_requests(db, collection: str, ids, user: dict):
    """K25: pisahkan dokumen milik/ajuan penyetuju sendiri dari persetujuan MASSAL (core.bulk_approve
    tidak memeriksa pemisahan tugas). Return (ids_boleh, [{id, reason}])."""
    ok, own = [], []
    for doc_id in ids or []:
        doc = await db[collection].find_one({"id": doc_id}, {"_id": 0, "employee_id": 1, "created_by": 1,
                                                             "submitted_by": 1})
        if doc and is_own_request(doc, user):
            own.append({"id": doc_id, "reason": "Pemisahan tugas: tidak boleh menyetujui ajuan sendiri"})
        else:
            ok.append(doc_id)
    return ok, own


def merge_own_failures(res: dict, own: list, total: int) -> dict:
    """Gabungkan dokumen yang ditolak split_own_requests ke hasil bulk_approve."""
    if own:
        res.setdefault("results", {}).setdefault("failed", []).extend(own)
        res["failed_count"] = len(res["results"]["failed"])
    res["total"] = total
    return res


async def notify_requester(db, *, user_id: str | None, subtype: str, title: str, body: str,
                           link_module: str, source_type: str, source_id: str, source_ref: str | None = None,
                           severity: str = "info") -> bool:
    """Notifikasi personal ke user pemohon (kasbon/klaim/dinas disetujui/ditolak). Tidak pernah raise.

    2026-11-02 (P5 butir 12): dulu hanya approver yang diberi tahu saat pengajuan masuk; pemohon
    tidak pernah tahu hasilnya. `link_module` wajib id menu Portal Saya yang benar-benar ada."""
    if not user_id:
        return False
    try:
        from utils.notif_unified import notif_insert
        await notif_insert(db, type="rahaza", subtype=subtype, severity=severity, user_id=str(user_id),
                           title=title, body=body, source_type=source_type, source_id=source_id,
                           source_ref=source_ref, status="sent", meta={"link_module": link_module})
        return True
    except Exception:  # noqa: BLE001 — notifikasi tidak boleh menggagalkan transaksi
        log.exception("[notif] gagal mengirim notifikasi %s ke user %s", subtype, user_id)
        return False
