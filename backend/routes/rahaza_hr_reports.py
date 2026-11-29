"""
PT Rahaza — Sprint 3.1: HR Reports Module

Endpoints (prefix /api/rahaza/hr/reports):
  - GET /attendance-summary?from=&to=&department_id=&location_id=&shift_id=&employee_id=
  - GET /overtime-summary?from=&to=&department_id=&location_id=&shift_id=&employee_id=
  - GET /payroll-summary?period_code=&department_id=&location_id=&shift_id=
  - GET /turnover?from=&to=&department_id=
  - GET /attendance-summary.xlsx (export Excel)
  - GET /attendance-summary.pdf (export PDF)
  - GET /overtime-summary.xlsx
  - GET /payroll-summary.xlsx
  - GET /turnover.xlsx

Sprint 3.1 Goal:
  - Kombinasi table + charts untuk visual insights
  - Export Excel + PDF untuk reporting
  - Filter by department/location/shift untuk granular analysis
"""
# ruff: noqa: F401
from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import StreamingResponse
from database import get_db
from auth import require_auth, serialize_doc
import logging
from datetime import datetime, timezone, date, timedelta
from typing import Optional
import io
from utils.waktu import today_wib


def kueri_staf_periode(dari: str, sampai: str) -> dict:
    """30 Nov 2026 (owner, spek 6.7): staf aktif + staf yang KELUAR di tengah periode (dulu hanya `active`, sehingga
    rekap absen/lembur gaji terakhir staf yang resign hilang). Tanggal keluar = kolom yang sama dengan mesin gaji."""
    from routes.rahaza_payroll_rules import END_DATE_FIELDS
    return {"$or": [{"active": True}] + [{f: {"$gte": str(dari)[:10]}} for f in END_DATE_FIELDS]}


async def periode_gaji_berjalan(db) -> tuple[str, str]:
    """Rentang periode gaji yang memuat hari ini (cut-off dari Pengaturan gaji; bawaan 26–25)."""
    from core.workdays import bulan_gaji_dari, hari_cutoff, periode_gaji
    c = await hari_cutoff(db)
    return periode_gaji(bulan_gaji_dari(today_wib(), c), c)

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/rahaza/hr/reports", tags=["rahaza-hr-reports"])


def _now(): return datetime.now(timezone.utc)


async def _require_hr_admin(request: Request):
    """Require HR, manager, or admin access."""
    user = await require_auth(request)
    from routes.shared import lolos_centang
    if lolos_centang(user):  # 14 Nov 2026 (tahap 2): centang owner dihormati
        return user
    role = (user.get("role") or "").lower()
    if role in ("superadmin", "admin", "owner", "manager", "hr", "staff_hr", "manager_produksi"):
        return user
    perms = user.get("_permissions") or []
    if "*" in perms or "hr.manage" in perms or "hr.view_reports" in perms:
        return user
    from core.authz import pesan_centang
    raise HTTPException(403, pesan_centang(user))


_PRESENT = ("hadir", "present")
_ABSENT = ("alpa", "alfa", "alpha", "absent", "absen")   # Tahap 2: kontrak payroll 'alpa'; data lama 'alfa' tetap


def _status_key(status) -> Optional[str]:
    """Status absensi → kolom rekap (hadir/izin/sakit/cuti/alfa); lainnya (libur) → None."""
    s = (status or "").lower()
    if s in _PRESENT:
        return "hadir"
    if s in _ABSENT:
        return "alfa"
    return s if s in ("izin", "sakit", "cuti") else None


async def _attendance_counts(db, emp_ids: list, from_date: str, to_date: str) -> tuple[dict, dict]:
    """Hitungan absensi per karyawan & per tanggal, dihitung di MongoDB (`$group`).

    Tahap 1 (2026-11-06): dulu rekap mengambil record mentah dengan `to_list(500)` — 25 karyawan × 31 hari
    = 775 record, jadi rekap bulanan terpotong diam-diam. Hasil `$group` paling banyak
    (karyawan × status) dan (hari × status) baris.

    Return: ({employee_id: {"recorded", "late", <status>: n}}, {tanggal: {<kolom rekap>: n}})."""
    match = {"$match": {"employee_id": {"$in": emp_ids}, "date": {"$gte": from_date, "$lte": to_date}}}
    by_emp: dict = {}
    async for g in db.rahaza_attendance_events.aggregate([match, {"$group": {
            "_id": {"employee_id": "$employee_id", "status": "$status"},
            "n": {"$sum": 1}, "late": {"$sum": {"$cond": ["$is_late", 1, 0]}},
            # 2026-11-09 (Q3): menit terlambat & PULANG CEPAT (dicatat, tidak memotong) ikut rekap
            "late_min": {"$sum": {"$ifNull": ["$late_minutes", 0]}},
            "early": {"$sum": {"$cond": [{"$gt": [{"$ifNull": ["$early_leave_minutes", 0]}, 0]}, 1, 0]}},
            "early_min": {"$sum": {"$ifNull": ["$early_leave_minutes", 0]}}}}]):
        key, n = g.get("_id") or {}, int(g.get("n") or 0)
        row = by_emp.setdefault(key.get("employee_id"), {"recorded": 0, "late": 0, "late_min": 0, "early": 0,
                                                         "early_min": 0})
        row["recorded"] += n
        col = _status_key(key.get("status"))
        if col:
            row[col] = row.get(col, 0) + n
            if col == "hadir":
                row["late"] += int(g.get("late") or 0)
                row["late_min"] += int(g.get("late_min") or 0)
                row["early"] += int(g.get("early") or 0)
                row["early_min"] += int(g.get("early_min") or 0)
    by_date: dict = {}
    async for g in db.rahaza_attendance_events.aggregate([match, {"$group": {
            "_id": {"date": "$date", "status": "$status"}, "n": {"$sum": 1}}}]):
        key = g.get("_id") or {}
        col = _status_key(key.get("status"))
        if col:
            day = by_date.setdefault(key.get("date"), {})
            day[col] = day.get(col, 0) + int(g.get("n") or 0)
    return by_emp, by_date


async def _present_on_working_days(db, emp_ids: list, work_days: list) -> dict:
    """Hari HADIR per karyawan yang jatuh di HARI KERJA (Tahap 2, 2026-11-06).

    Hadir = status hadir (selfie ditolak berstatus alpa, jadi tidak ikut) + 0,5 untuk cuti/izin/sakit setengah
    hari (kontrak payroll `half_day`). Dipakai persentase kehadiran = hadir ÷ hari kerja; dulu dibagi hari
    KALENDER sehingga karyawan yang hadir penuh tampak 80-an persen."""
    if not emp_ids or not work_days:
        return {}
    out: dict = {}
    async for g in db.rahaza_attendance_events.aggregate([
            {"$match": {"employee_id": {"$in": emp_ids}, "date": {"$in": list(work_days)}}},
            {"$group": {"_id": {"employee_id": "$employee_id", "status": "$status"},
                        "n": {"$sum": 1}, "half": {"$sum": {"$cond": ["$half_day", 1, 0]}}}}]):
        key = g.get("_id") or {}
        col = _status_key(key.get("status"))
        eid = key.get("employee_id")
        if col == "hadir":
            out[eid] = out.get(eid, 0) + int(g.get("n") or 0)
        elif col in ("izin", "sakit", "cuti"):
            out[eid] = out.get(eid, 0) + 0.5 * int(g.get("half") or 0)
    return out


async def _shift_names(db) -> dict:
    """{shift_id: nama shift} dari master `rahaza_shifts` (karyawan hanya menyimpan shift_id/kode)."""
    return {s["id"]: s.get("name") or s.get("code") or ""
            async for s in db.rahaza_shifts.find({}, {"_id": 0, "id": 1, "name": 1, "code": 1})}


async def _work_days(db, d_from: date, d_to: date) -> list:
    from core.workdays import working_days
    return [d.isoformat() for d in await working_days(db, d_from, d_to)]


# ── Attendance Summary Report ──────────────────────────────────────────────────

@router.get("/attendance-summary")
async def get_attendance_summary(
    request: Request,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    department_id: Optional[str] = None,
    location_id: Optional[str] = None,
    shift_id: Optional[str] = None,
    employee_id: Optional[str] = None,
):
    """
    Attendance summary report: per employee/period/dept/location/shift.
    Returns:
      - List of employees with attendance stats
      - Aggregate totals
      - Chart data (daily trends)
    """
    await _require_hr_admin(request)
    db = get_db()
    
    # Bawaan: periode gaji berjalan bila tanggal tidak dikirim
    if not from_date or not to_date:
        # 30 Nov 2026: bawaan = periode gaji berjalan (26–25), dulu bulan kalender.
        from_date, to_date = await periode_gaji_berjalan(db)
    
    # Build employee filter — staf aktif + yang keluar di tengah periode (30 Nov 2026)
    emp_query = kueri_staf_periode(from_date, to_date)
    if department_id:
        emp_query["department"] = department_id  # 2026-11-06 (pola P3): master karyawan menyimpan NAMA departemen di `department`
    if location_id:
        emp_query["location_id"] = location_id
    if shift_id:
        emp_query["shift_id"] = shift_id
    if employee_id:
        emp_query["id"] = employee_id
    
    employees = await db.rahaza_employees.find(emp_query, {"_id": 0}).to_list(500)
    emp_ids = [e["id"] for e in employees]
    
    if not emp_ids:
        return {
            "summary": [],
            "aggregates": {},
            "chart_data": [],
            "period": {"from": from_date, "to": to_date},
        }
    
    shift_names = await _shift_names(db)  # 2026-11-06 (pola P3): nama shift dari master
    # Calculate working days in period
    d_from = date.fromisoformat(from_date)
    d_to = date.fromisoformat(to_date)
    total_days = (d_to - d_from).days + 1
    work_days = await _work_days(db, d_from, d_to)   # Tahap 2: pembagi % kehadiran = hari kerja
    working_days_n = len(work_days)

    # Tahap 1: hitungan per karyawan & per hari dari `$group` (dulu record mentah terpotong 500).
    counts_by_emp, counts_by_date = await _attendance_counts(db, emp_ids, from_date, to_date)
    present_by_emp = await _present_on_working_days(db, emp_ids, work_days)

    # Build summary per employee
    summary = []
    for emp in employees:
        eid = emp["id"]
        c = counts_by_emp.get(eid) or {}
        # FIX lama tetap: kolom "alfa" (bukan "alpha"), semua varian status alfa ikut dihitung.
        stats = {k: int(c.get(k, 0)) for k in ("hadir", "izin", "sakit", "cuti", "alfa")}
        stats["terlambat"] = int(c.get("late", 0))
        stats["terlambat_menit"] = int(c.get("late_min", 0))
        stats["pulang_cepat"] = int(c.get("early", 0))          # Q3: hari pulang cepat
        stats["pulang_cepat_menit"] = int(c.get("early_min", 0))

        recorded_days = int(c.get("recorded", 0))
        missing_days = total_days - recorded_days
        present = float(present_by_emp.get(eid, 0))
        
        summary.append({
            "employee_id": eid,
            "employee_code": emp.get("employee_code"),
            "employee_name": emp.get("name"),
            "department_name": emp.get("department"),  # 2026-11-06 (pola P3)
            "location_name": emp.get("location_name"),
            "shift_name": shift_names.get(emp.get("shift_id")) or emp.get("shift_code"),
            "total_days": total_days,
            "working_days": working_days_n,
            "present_days": present,
            "recorded_days": recorded_days,
            "missing_days": missing_days,
            **stats,
            "alpha": stats["alfa"],   # nama kolom lama ekspor Excel
            "attendance_rate": round(min(present / working_days_n * 100, 100.0), 1) if working_days_n > 0 else 0,
        })
    
    # Aggregates
    total_employees = len(summary)
    total_hadir = sum(s["hadir"] for s in summary)
    total_izin = sum(s["izin"] for s in summary)
    total_sakit = sum(s["sakit"] for s in summary)
    total_cuti = sum(s["cuti"] for s in summary)
    total_alfa = sum(s["alfa"] for s in summary)
    total_terlambat = sum(s["terlambat"] for s in summary)
    total_pulang_cepat = sum(s["pulang_cepat"] for s in summary)
    avg_attendance_rate = round(sum(s["attendance_rate"] for s in summary) / total_employees, 1) if total_employees > 0 else 0

    # Chart data: daily attendance trend
    daily_counts = {}
    current = d_from
    while current <= d_to:
        daily_counts[current.isoformat()] = {"hadir": 0, "izin": 0, "sakit": 0, "cuti": 0, "alfa": 0}
        current += timedelta(days=1)

    for d_key, cols in counts_by_date.items():
        if d_key in daily_counts:
            for col, n in cols.items():
                daily_counts[d_key][col] += n

    chart_data = [
        {"date": d_key, **counts}
        for d_key, counts in sorted(daily_counts.items())
    ]

    return serialize_doc({
        "summary": summary,
        "aggregates": {
            "total_employees": total_employees,
            "total_records": total_employees * total_days,
            "total_hadir": total_hadir,
            "total_izin": total_izin,
            "total_sakit": total_sakit,
            "total_cuti": total_cuti,
            "total_alfa": total_alfa,
            "alfa_count": total_alfa,
            "total_terlambat": total_terlambat,
            "total_pulang_cepat": total_pulang_cepat,
            "avg_attendance_rate": avg_attendance_rate,
            "present_pct": avg_attendance_rate,
            "working_days": working_days_n,
        },
        "chart_data": chart_data,
        "period": {"from": from_date, "to": to_date},
    })


# ── Overtime Summary Report ────────────────────────────────────────────────────

@router.get("/overtime-summary")
async def get_overtime_summary(
    request: Request,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    department_id: Optional[str] = None,
    location_id: Optional[str] = None,
    shift_id: Optional[str] = None,
    employee_id: Optional[str] = None,
):
    """
    Overtime summary: hours per employee in period.
    Returns:
      - Per employee overtime hours
      - Aggregates (total hours, avg per employee)
      - Chart data (daily/weekly trend)
    """
    await _require_hr_admin(request)
    db = get_db()
    
    if not from_date or not to_date:
        # 30 Nov 2026: bawaan = periode gaji berjalan (26–25), dulu bulan kalender.
        from_date, to_date = await periode_gaji_berjalan(db)
    
    # Build employee filter — staf aktif + yang keluar di tengah periode (30 Nov 2026)
    emp_query = kueri_staf_periode(from_date, to_date)
    if department_id:
        emp_query["department"] = department_id  # 2026-11-06 (pola P3): master karyawan menyimpan NAMA departemen di `department`
    if location_id:
        emp_query["location_id"] = location_id
    if shift_id:
        emp_query["shift_id"] = shift_id
    if employee_id:
        emp_query["id"] = employee_id
    
    employees = await db.rahaza_employees.find(emp_query, {"_id": 0}).to_list(500)
    emp_ids = [e["id"] for e in employees]
    
    if not emp_ids:
        return {
            "summary": [],
            "aggregates": {
                "total_employees_with_ot": 0, "total_ot_hours": 0,
                "avg_ot_per_emp": 0, "total_ot_days": 0,
            },
            "chart_data": [],
            "period": {"from": from_date, "to": to_date},
        }
    
    # Fetch attendance with overtime hours
    att_query = {
        "employee_id": {"$in": emp_ids},
        "date": {"$gte": from_date, "$lte": to_date},
        "overtime_hours": {"$exists": True, "$gt": 0},
    }
    # 2026-11-06 (pola P7): semua record lembur periode (dulu to_list(500) — 25 karyawan × 26 hari = 650/bulan,
    # jadi total jam lembur bulanan/triwulan terpotong diam-diam).
    overtime_events = [r async for r in db.rahaza_attendance_events.find(
        att_query, {"_id": 0, "employee_id": 1, "date": 1, "overtime_hours": 1, "status": 1, "approval_status": 1})]
    # Tahap 1: selfie yang ditolak HR tidak membawa jam lembur (sama dengan mesin hitung payroll).
    from utils.attendance_policy import attendance_counts
    overtime_events = [ot for ot in overtime_events if attendance_counts(ot)]

    # Group by employee
    {e["id"]: e for e in employees}
    ot_by_emp = {}
    for ot in overtime_events:
        eid = ot["employee_id"]
        if eid not in ot_by_emp:
            ot_by_emp[eid] = []
        ot_by_emp[eid].append(ot)
    
    # Build summary
    summary = []
    for emp in employees:
        eid = emp["id"]
        ot_records = ot_by_emp.get(eid, [])
        total_ot_hours = sum(float(r.get("overtime_hours") or 0) for r in ot_records)
        ot_days = len(ot_records)
        
        if total_ot_hours > 0 or ot_days > 0:
            summary.append({
                "employee_id": eid,
                "employee_code": emp.get("employee_code"),
                "employee_name": emp.get("name"),
                "department_name": emp.get("department"),  # 2026-11-06 (pola P3)
                "location_name": emp.get("location_name"),
                "total_ot_hours": round(total_ot_hours, 2),
                "ot_days": ot_days,
                "avg_ot_per_day": round(total_ot_hours / ot_days, 2) if ot_days > 0 else 0,
            })
    
    # Aggregates
    total_employees_with_ot = len(summary)
    total_ot_hours = sum(s["total_ot_hours"] for s in summary)
    avg_ot_per_emp = round(total_ot_hours / total_employees_with_ot, 2) if total_employees_with_ot > 0 else 0
    
    # Chart data: daily OT hours
    d_from = date.fromisoformat(from_date)
    d_to = date.fromisoformat(to_date)
    daily_ot = {}
    current = d_from
    while current <= d_to:
        daily_ot[current.isoformat()] = 0
        current += timedelta(days=1)
    
    for ot in overtime_events:
        d = ot.get("date")
        if d in daily_ot:
            daily_ot[d] += float(ot.get("overtime_hours") or 0)
    
    chart_data = [
        {"date": d, "ot_hours": round(hours, 2)}
        for d, hours in sorted(daily_ot.items())
    ]
    
    return serialize_doc({
        "summary": summary,
        "aggregates": {
            "total_employees_with_ot": total_employees_with_ot,
            "total_ot_hours": total_ot_hours,
            "avg_ot_per_emp": avg_ot_per_emp,
        },
        "chart_data": chart_data,
        "period": {"from": from_date, "to": to_date},
    })


# ── Payroll Summary Report ─────────────────────────────────────────────────────

@router.get("/payroll-summary")
async def get_payroll_summary(
    request: Request,
    period_code: Optional[str] = None,
    department_id: Optional[str] = None,
    location_id: Optional[str] = None,
    shift_id: Optional[str] = None,
):
    """
    Payroll summary: per payroll run / period.
    Returns:
      - Per employee payslip summary
      - Aggregates (total gross, deductions, net)
      - Chart data (breakdown by component)

    2026-11-09 (Q8, keputusan owner): baris gaji PER KARYAWAN hanya untuk peran penggajian
    (`can_view_payroll_detail`); peran laporan lain (staf HR, manajer produksi, izin hr.view_reports) hanya
    menerima total run (`detail_hidden=True`). Dulu daftar bruto/potongan/bersih per orang terbaca semuanya.
    """
    user = await _require_hr_admin(request)
    from routes.rahaza_payroll_shared import can_view_payroll_detail
    show_detail = can_view_payroll_detail(user)
    db = get_db()
    
    # If no period_code, use latest payroll run
    if not period_code:
        latest_run = await db.rahaza_payroll_runs.find_one(
            {"status": {"$in": ["completed", "approved", "finalized"]}},  # FIX: include finalized
            {"_id": 0},
            sort=[("created_at", -1)]
        )
        if not latest_run:
            return {
                "summary": [],
                "aggregates": {
                    "total_employees": 0, "total_gross": 0, "total_deductions": 0,
                    "total_net": 0, "avg_net": 0,
                },
                "chart_data": [],
                "period": None,
            }
        run_id = latest_run["id"]
    else:
        # 30 Nov 2026: pemilih layar mengirim id run; `period_code` lama tetap; 'YYYY-MM' = bulan gaji (bulan tanggal
        # akhir periode) — run final terbaru bulan itu.
        run = await db.rahaza_payroll_runs.find_one(
            {"$or": [{"id": period_code}, {"period_code": period_code}]}, {"_id": 0})
        if not run and len(period_code) == 7 and period_code[4] == "-":
            from routes.rahaza_payroll_rules import payroll_month
            cand = [r for r in await db.rahaza_payroll_runs.find(
                {"status": {"$ne": "cancelled"}, "period_to": {"$gte": f"{period_code}-01", "$lte": f"{period_code}-31"}},
                {"_id": 0}).to_list(50) if payroll_month(r.get("period_from"), r.get("period_to")) == period_code]
            cand.sort(key=lambda r: (r.get("status") == "finalized", str(r.get("created_at") or "")), reverse=True)
            run = cand[0] if cand else None
        if not run:
            raise HTTPException(404, "Payroll run tidak ditemukan.")
        run_id = run["id"]
    
    # Fetch payslips for this run
    payslip_query = {"run_id": run_id}
    payslips = await db.rahaza_payslips.find(payslip_query, {"_id": 0}).to_list(500)
    
    # Fetch employees for filters
    if department_id or location_id or shift_id:
        emp_ids_filtered = []
        emp_query = {"active": True}
        if department_id:
            emp_query["department"] = department_id  # 2026-11-06 (pola P3): master karyawan menyimpan NAMA departemen di `department`
        if location_id:
            emp_query["location_id"] = location_id
        if shift_id:
            emp_query["shift_id"] = shift_id
        employees = await db.rahaza_employees.find(emp_query, {"_id": 0, "id": 1}).to_list(500)
        emp_ids_filtered = {e["id"] for e in employees}
        payslips = [p for p in payslips if p.get("employee_id") in emp_ids_filtered]
    
    # Enrich with employee names
    emp_ids = list({p["employee_id"] for p in payslips if p.get("employee_id")})
    employees = await db.rahaza_employees.find({"id": {"$in": emp_ids}}, {"_id": 0}).to_list(500) if emp_ids else []
    emp_map = {e["id"]: e for e in employees}
    
    summary = []
    for p in payslips:
        emp = emp_map.get(p.get("employee_id")) or {}
        # FIX: Support multiple field name conventions (gross_pay from payroll, gross from admin seed)
        gross = p.get("gross_pay") or p.get("gross_salary") or p.get("gross") or 0
        ded   = p.get("deductions_total") or p.get("total_deductions") or 0
        if not ded and isinstance(p.get("deductions"), list):
            ded = sum(d.get("amount", 0) for d in p["deductions"])
        elif not ded and isinstance(p.get("deductions"), dict):
            ded = sum(p["deductions"].values())
        net = p.get("net_pay") or p.get("net_salary") or p.get("net") or max(0, gross - ded)
        summary.append({
            "employee_id": p.get("employee_id"),
            "employee_code": emp.get("employee_code"),
            "employee_name": emp.get("name"),
            "department_name": emp.get("department"),  # 2026-11-06 (pola P3)
            "gross_salary": gross,
            "total_deductions": ded,
            "net_salary": net,
            "attendance_days": p.get("attendance_days", 0),
            "overtime_hours": p.get("overtime_hours", 0),
        })
    
    # Aggregates
    total_employees = len(summary)
    total_gross = sum(s["gross_salary"] for s in summary)
    total_deductions = sum(s["total_deductions"] for s in summary)
    total_net = sum(s["net_salary"] for s in summary)
    avg_net = round(total_net / total_employees, 2) if total_employees > 0 else 0
    
    # Chart data: breakdown by salary component (simplified)
    chart_data = {
        "gross_salary": total_gross,
        "deductions": total_deductions,
        "net_salary": total_net,
    }
    
    return serialize_doc({
        "summary": summary if show_detail else [],
        "detail_hidden": not show_detail,
        "aggregates": {
            "total_employees": total_employees,
            "total_gross": total_gross,
            "total_deductions": total_deductions,
            "total_net": total_net,
            "avg_net": avg_net,
        },
        "chart_data": chart_data,
        "period": {"period_code": period_code or "latest", "run_id": run_id},
    })


# ── Turnover Report ────────────────────────────────────────────────────────────

@router.get("/turnover")
async def get_turnover_report(
    request: Request,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    department_id: Optional[str] = None,
):
    """
    Employee turnover: hires & resignations in period.
    Returns:
      - New hires list
      - Resignations list
      - Turnover rate calculation
      - Chart data (monthly trend)
    """
    await _require_hr_admin(request)
    db = get_db()
    
    if not from_date or not to_date:
        today = today_wib()
        from_date = today.replace(month=1, day=1).isoformat()
        to_date = today.isoformat()
    
    # Build employee filter
    emp_query = {}
    if department_id:
        emp_query["department"] = department_id  # 2026-11-06 (pola P3): master karyawan menyimpan NAMA departemen di `department`
    
    # New hires (join_date in period)
    hire_query = {
        **emp_query,
        "join_date": {"$gte": from_date, "$lte": to_date},
    }
    new_hires = await db.rahaza_employees.find(hire_query, {"_id": 0}).to_list(500)
    
    # Resignations — 2026-11-06 (pola P3): tanggal keluar ditulis DUA jalur: form karyawan (`resign_date`)
    # dan pintu Resignasi (`resignation_date`). Dulu hanya `resign_date` → resignasi resmi tak terhitung.
    rng = {"$gte": from_date, "$lte": to_date}
    resign_query = {
        **emp_query,
        "$or": [{"resign_date": rng}, {"resign_date": {"$in": [None, ""]}, "resignation_date": rng}],
        "active": False,
    }
    resignations = await db.rahaza_employees.find(resign_query, {"_id": 0}).to_list(500)
    for emp in resignations:
        emp["resign_date"] = emp.get("resign_date") or emp.get("resignation_date")
        emp["department_name"] = emp.get("department")
    for emp in new_hires:
        emp["department_name"] = emp.get("department")
    
    # Active employees at period start (for turnover rate calculation)
    # Simplified: count all active employees (approx)
    active_employees = await db.rahaza_employees.count_documents({**emp_query, "active": True})
    
    # Turnover rate = (resignations / avg_employees) * 100
    avg_employees = active_employees if active_employees > 0 else 1
    turnover_rate = round((len(resignations) / avg_employees) * 100, 2)
    
    # Chart data: monthly hires & resignations
    # (Simplified: just count by month)
    d_from = date.fromisoformat(from_date)
    d_to = date.fromisoformat(to_date)
    
    monthly_data = {}
    current = d_from.replace(day=1)
    while current <= d_to:
        month_key = current.strftime("%Y-%m")
        monthly_data[month_key] = {"hires": 0, "resignations": 0}
        current = (current.replace(day=28) + timedelta(days=4)).replace(day=1)
    
    for emp in new_hires:
        if emp.get("join_date"):
            month_key = emp["join_date"][:7]  # YYYY-MM
            if month_key in monthly_data:
                monthly_data[month_key]["hires"] += 1
    
    for emp in resignations:
        if emp.get("resign_date"):
            month_key = emp["resign_date"][:7]
            if month_key in monthly_data:
                monthly_data[month_key]["resignations"] += 1
    
    chart_data = [
        {"month": m, **counts}
        for m, counts in sorted(monthly_data.items())
    ]
    
    return serialize_doc({
        "new_hires": new_hires,
        "resignations": resignations,
        "aggregates": {
            "new_hires_count": len(new_hires),
            "resignations_count": len(resignations),
            "active_employees": active_employees,
            "turnover_rate": turnover_rate,
        },
        "chart_data": chart_data,
        "period": {"from": from_date, "to": to_date},
    })


# ── Export Endpoints (Excel) ───────────────────────────────────────────────────

@router.get("/attendance-summary.xlsx")
async def export_attendance_excel(
    request: Request,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    department_id: Optional[str] = None,
    location_id: Optional[str] = None,
    shift_id: Optional[str] = None,
    employee_id: Optional[str] = None,
):
    """Export attendance summary to Excel."""
    # Re-use attendance summary logic
    data = await get_attendance_summary(request, from_date, to_date, department_id, location_id, shift_id, employee_id)
    
    # Generate Excel using openpyxl
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, Alignment
        
        wb = Workbook()
        ws = wb.active
        ws.title = "Attendance Summary"
        
        # Header
        ws.append(["PT Rahaza — Attendance Summary Report"])
        ws.append([f"Period: {data['period']['from']} to {data['period']['to']}"])
        ws.append([])
        
        # Column headers
        headers = ["Employee Code", "Employee Name", "Department", "Total Days", "Hari Kerja", "Hadir", "Izin", "Sakit",
                   "Cuti", "Alpha", "Terlambat", "Attendance Rate (%)"]
        ws.append(headers)
        
        # Data rows
        for row in data["summary"]:
            ws.append([
                row.get("employee_code"),
                row.get("employee_name"),
                row.get("department_name"),
                row.get("total_days"),
                row.get("working_days"),
                row.get("hadir"),
                row.get("izin"),
                row.get("sakit"),
                row.get("cuti"),
                row.get("alfa"),
                row.get("terlambat"),
                row.get("attendance_rate"),
            ])
        
        # Aggregates
        ws.append([])
        agg = data["aggregates"]
        ws.append(["Total Employees:", agg.get("total_employees", 0)])
        ws.append(["Avg Attendance Rate:", agg.get("avg_attendance_rate", 0)])
        
        # Save to BytesIO
        output = io.BytesIO()
        wb.save(output)
        output.seek(0)
        
        return StreamingResponse(
            output,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=attendance_summary_{data['period']['from']}_{data['period']['to']}.xlsx"}
        )
    except ImportError:
        raise HTTPException(500, "openpyxl not installed. Cannot generate Excel.")


@router.get("/overtime-summary.xlsx")
async def export_overtime_excel(
    request: Request,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    department_id: Optional[str] = None,
    location_id: Optional[str] = None,
    shift_id: Optional[str] = None,
    employee_id: Optional[str] = None,
):
    """Export overtime summary to Excel."""
    data = await get_overtime_summary(request, from_date, to_date, department_id, location_id, shift_id, employee_id)
    
    try:
        from openpyxl import Workbook
        
        wb = Workbook()
        ws = wb.active
        ws.title = "Overtime Summary"
        
        ws.append(["PT Rahaza — Overtime Summary Report"])
        ws.append([f"Period: {data['period']['from']} to {data['period']['to']}"])
        ws.append([])
        
        headers = ["Employee Code", "Employee Name", "Department", "Total OT Hours", "OT Days", "Avg OT/Day"]
        ws.append(headers)
        
        for row in data["summary"]:
            ws.append([
                row.get("employee_code"),
                row.get("employee_name"),
                row.get("department_name"),
                row.get("total_ot_hours"),
                row.get("ot_days"),
                row.get("avg_ot_per_day"),
            ])
        
        ws.append([])
        agg = data["aggregates"]
        ws.append(["Total Employees with OT:", agg.get("total_employees_with_ot", 0)])
        ws.append(["Total OT Hours:", agg.get("total_ot_hours", 0)])
        
        output = io.BytesIO()
        wb.save(output)
        output.seek(0)
        
        return StreamingResponse(
            output,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=overtime_summary_{data['period']['from']}_{data['period']['to']}.xlsx"}
        )
    except ImportError:
        raise HTTPException(500, "openpyxl not installed.")


@router.get("/payroll-summary.xlsx")
async def export_payroll_excel(
    request: Request,
    period_code: Optional[str] = None,
    department_id: Optional[str] = None,
    location_id: Optional[str] = None,
    shift_id: Optional[str] = None,
):
    """Export payroll summary to Excel."""
    data = await get_payroll_summary(request, period_code, department_id, location_id, shift_id)
    
    try:
        from openpyxl import Workbook
        
        wb = Workbook()
        ws = wb.active
        ws.title = "Payroll Summary"
        
        ws.append(["PT Rahaza — Payroll Summary Report"])
        period_info = data.get('period') or {}
        ws.append([f"Period: {period_info.get('period_code', 'N/A') if period_info else 'N/A'}"])
        ws.append([])
        
        headers = ["Employee Code", "Employee Name", "Department", "Gross Salary", "Deductions", "Net Salary", "Attendance Days", "OT Hours"]
        ws.append(headers)
        
        for row in data["summary"]:
            ws.append([
                row.get("employee_code"),
                row.get("employee_name"),
                row.get("department_name"),
                row.get("gross_salary"),
                row.get("total_deductions"),
                row.get("net_salary"),
                row.get("attendance_days"),
                row.get("overtime_hours"),
            ])
        
        ws.append([])
        agg = data["aggregates"]
        ws.append(["Total Employees:", agg.get("total_employees", 0)])
        ws.append(["Total Gross:", agg.get("total_gross", 0)])
        ws.append(["Total Net:", agg.get("total_net", 0)])
        
        output = io.BytesIO()
        wb.save(output)
        output.seek(0)
        
        return StreamingResponse(
            output,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=payroll_summary_{period_info.get('period_code', 'latest') if period_info else 'latest'}.xlsx"}
        )
    except ImportError:
        raise HTTPException(500, "openpyxl not installed.")


@router.get("/turnover.xlsx")
async def export_turnover_excel(
    request: Request,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    department_id: Optional[str] = None,
):
    """Export turnover report to Excel."""
    data = await get_turnover_report(request, from_date, to_date, department_id)
    
    try:
        from openpyxl import Workbook
        
        wb = Workbook()
        
        # Sheet 1: New Hires
        ws1 = wb.active
        ws1.title = "New Hires"
        ws1.append(["Employee Code", "Name", "Department", "Join Date"])
        for emp in data["new_hires"]:
            ws1.append([emp.get("employee_code"), emp.get("name"), emp.get("department_name"), emp.get("join_date")])
        
        # Sheet 2: Resignations
        ws2 = wb.create_sheet("Resignations")
        ws2.append(["Employee Code", "Name", "Department", "Resign Date"])
        for emp in data["resignations"]:
            ws2.append([emp.get("employee_code"), emp.get("name"), emp.get("department_name"), emp.get("resign_date")])
        
        # Sheet 3: Summary
        ws3 = wb.create_sheet("Summary")
        agg = data["aggregates"]
        ws3.append(["Metric", "Value"])
        ws3.append(["New Hires", agg["new_hires_count"]])
        ws3.append(["Resignations", agg["resignations_count"]])
        ws3.append(["Active Employees", agg["active_employees"]])
        ws3.append(["Turnover Rate (%)", agg["turnover_rate"]])
        
        output = io.BytesIO()
        wb.save(output)
        output.seek(0)
        
        return StreamingResponse(
            output,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=turnover_report_{data['period']['from']}_{data['period']['to']}.xlsx"}
        )
    except ImportError:
        raise HTTPException(500, "openpyxl not installed.")



# ── Sprint 3.3: Attendance Validation for Payroll ──────────────────────────────

@router.get("/attendance-validation")
async def validate_attendance_for_payroll(
    request: Request,
    period_from: str,
    period_to: str,
    employee_ids: Optional[str] = None,
):
    """
    Validate attendance completeness for payroll period.
    Returns warnings for employees with missing/incomplete attendance.
    
    Query params:
      - period_from: YYYY-MM-DD
      - period_to: YYYY-MM-DD
      - employee_ids: comma-separated employee IDs (optional)
    
    Returns:
      - warnings: list of employees with attendance issues
      - summary: total employees, total warnings
      - attendance_stats: per employee attendance count
    """
    await _require_hr_admin(request)
    db = get_db()
    
    # Parse period
    try:
        d_from = date.fromisoformat(period_from)
        d_to = date.fromisoformat(period_to)
        total_days = (d_to - d_from).days + 1
    except ValueError:
        raise HTTPException(400, "Invalid date format. Use YYYY-MM-DD.")
    
    # Get employees
    emp_query = {"active": True}
    if employee_ids:
        emp_ids_list = [eid.strip() for eid in employee_ids.split(',')]
        emp_query["id"] = {"$in": emp_ids_list}
    
    employees = await db.rahaza_employees.find(emp_query, {"_id": 0}).to_list(500)
    
    if not employees:
        return {
            "warnings": [],
            "summary": {"total_employees": 0, "total_warnings": 0, "warning_rate": 0},
            "attendance_stats": [],
        }
    
    emp_ids = [e["id"] for e in employees]
    
    # Tahap 1: hitungan dari `$group` (dulu record mentah `to_list(500)` → peringatan "hari kosong" palsu).
    counts_by_emp, _ = await _attendance_counts(db, emp_ids, period_from, period_to)
    work_days = await _work_days(db, d_from, d_to)   # Tahap 2: % kehadiran dibagi hari kerja
    working_days_n = len(work_days)
    present_by_emp = await _present_on_working_days(db, emp_ids, work_days)

    # Build warnings and stats
    warnings = []
    attendance_stats = []

    for emp in employees:
        eid = emp["id"]
        c = counts_by_emp.get(eid) or {}
        recorded_days = int(c.get("recorded", 0))
        missing_days = total_days - recorded_days

        # Calculate attendance breakdown
        hadir_count = int(c.get("hadir", 0))
        present = float(present_by_emp.get(eid, 0))
        rate = round(min(present / working_days_n * 100, 100.0), 1) if working_days_n > 0 else 0
        
        # Build stat
        stat = {
            "employee_id": eid,
            "employee_code": emp.get("employee_code"),
            "employee_name": emp.get("name"),
            "total_days": total_days,
            "recorded_days": recorded_days,
            "missing_days": missing_days,
            "hadir_count": hadir_count,
            "working_days": working_days_n,
            "present_days": present,
            "attendance_rate": rate,
        }
        attendance_stats.append(stat)
        
        # Generate warnings
        if missing_days > 0:
            warnings.append({
                **stat,
                "severity": "high" if missing_days >= (total_days * 0.3) else "medium",
                "warning_message": f"{missing_days} hari belum ada record attendance ({round((missing_days/total_days)*100, 1)}% dari periode)",
            })
        elif working_days_n and present < (working_days_n * 0.5):
            # Warning jika kehadiran <50% hari kerja meskipun ada record
            warnings.append({
                **stat,
                "severity": "medium",
                "warning_message": (f"Tingkat kehadiran rendah: {stat['attendance_rate']}% "
                                    f"(hadir {present:g}/{working_days_n} hari kerja)"),
            })
    
    # Sort warnings by severity
    warnings.sort(key=lambda w: (0 if w["severity"] == "high" else 1, w["employee_name"]))
    
    return serialize_doc({
        "warnings": warnings,
        "summary": {
            "total_employees": len(employees),
            "total_warnings": len(warnings),
            "warning_rate": round((len(warnings) / len(employees) * 100), 1) if employees else 0,
            "period": {"from": period_from, "to": period_to, "total_days": total_days},
        },
        "attendance_stats": attendance_stats,
    })
