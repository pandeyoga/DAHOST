"""Perbaikan ikut aturan gaji 26–25 (keputusan owner 30 Nov 2026, spek 6.6–6.7) — hermetik (FakeDB).

· dasbor payroll: "slip bulan ini" = bulan gaji (bulan tanggal akhir periode); total setahun per tanggal akhir periode;
· pengingat: "belum ada proses gaji" mulai tanggal cut-off + 1 (26); "draf > 3 hari" diganti pengingat jadwal 26–28;
· rekap absen/lembur ikut staf yang keluar di tengah periode;
· PPh21 setahun untuk staf yang resign tanggal 26–31 (periode gaji 26–25);
· impor ulang file mesin tidak menimpa jam yang sudah diubah HR.
"""
import asyncio
import os
import sys
from datetime import date, datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(os.path.dirname(HERE))
REPO = os.path.dirname(BACKEND)
sys.path.insert(0, BACKEND)
sys.path.insert(0, HERE)
os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "uji")

from _fake_mongo import FakeDB, FakeRequest  # noqa: E402

import core.fingerprint_import as fi  # noqa: E402
import routes.payroll_automation as pa  # noqa: E402
import routes.rahaza_attendance as att  # noqa: E402
import routes.rahaza_hr_reports as hr_reports  # noqa: E402
import routes.rahaza_payroll_shared as shared  # noqa: E402

run = asyncio.run
HR = {"id": "u-hr", "role": "hr", "name": "Brenda HR"}


def _env(monkeypatch, db, hari: date):
    async def ok(request):
        return dict(HR)
    monkeypatch.setattr(pa, "_require_hr", ok)
    monkeypatch.setattr(pa, "get_db", lambda: db)
    monkeypatch.setattr(pa, "today_wib", lambda: hari)
    monkeypatch.setattr(pa, "fmt_wib", lambda fmt="%Y-%m": hari.strftime(fmt))
    monkeypatch.setattr(pa, "wib_year", lambda: hari.year)


def test_slip_bulan_dari_period_to(monkeypatch):
    db = FakeDB()
    db.rahaza_payslips.docs = [
        {"id": "s-nov", "payroll_month": "2026-11", "period_from": "2026-10-26", "period_to": "2026-11-25"},
        {"id": "s-okt", "payroll_month": "2026-10", "period_from": "2026-09-26", "period_to": "2026-10-25"},
        {"id": "s-lama", "period_from": "2026-11-01", "period_to": "2026-11-30"},       # slip lama tanpa payroll_month
    ]
    db.rahaza_payroll_runs.docs = [
        {"id": "r-jan", "status": "finalized", "payment_status": "paid", "total_net": 1_000,
         "period_from": "2025-12-26", "period_to": "2026-01-25"},                        # gaji Januari 2026
    ]
    _env(monkeypatch, db, date(2026, 11, 30))
    out = run(pa.payroll_dashboard(FakeRequest()))
    assert out["payslips_this_month"] == 2                        # s-nov + s-lama (bukan s-okt walau dibuat Nov)
    assert out["total_disbursed_ytd"] == 1_000                    # periode mulai Des 2025 tetap gaji tahun 2026
    # slip Portal Saya menamai bulan dari tanggal akhir periode
    src = open(os.path.join(REPO, "frontend", "src", "components", "erp", "PortalSayaPayslip.jsx"), encoding="utf-8").read()
    assert "slip.period_to || slip.period_from" in src


def test_pengingat_mulai_26(monkeypatch):
    db = FakeDB()
    jenis = lambda hari: {a["type"] for a in (_env(monkeypatch, db, hari) or run(pa.payroll_alerts(FakeRequest())))["data"]}  # noqa: E731
    # belum pernah ada proses gaji ERP (gaji November dicatat lewat jurnal umum, keputusan B1) → tidak diingatkan
    assert "no_run_this_month" not in jenis(date(2026, 11, 26))
    okt = {"id": "r0", "run_number": "PR-0", "status": "finalized", "period_from": "2026-09-26", "period_to": "2026-10-25"}
    db.rahaza_payroll_runs.docs = [okt]
    assert "no_run_this_month" not in jenis(date(2026, 11, 25))
    assert "no_run_this_month" in jenis(date(2026, 11, 26))
    assert "no_run_this_month" in jenis(date(2026, 12, 3))         # gaji Nov belum diproses sampai awal Des
    assert "no_run_this_month" not in jenis(date(2026, 12, 10))    # lewat jadwal bayar (tgl 1–5): tidak diulang
    db.rahaza_payroll_runs.docs = [okt, {"id": "r1", "run_number": "PR-1", "status": "draft", "created_at": "2026-11-01",
                                         "period_from": "2026-10-26", "period_to": "2026-11-25"}]
    assert not jenis(date(2026, 11, 27)) & {"no_run_this_month", "jadwal_ajukan", "stale_draft"}
    assert "jadwal_ajukan" in jenis(date(2026, 11, 28))
    db.rahaza_payroll_runs.docs[1]["status"] = "submitted"
    assert "jadwal_cek" in jenis(date(2026, 11, 30))
    db.rahaza_payroll_runs.docs[1]["status"] = "checked"
    assert "jadwal_final" in jenis(date(2026, 11, 30))


def test_rekap_absen_ikut_staf_resign():
    db = FakeDB()
    db.rahaza_employees.docs = [
        {"id": "a", "active": True},
        {"id": "b", "active": False, "resign_date": "2026-11-10"},     # keluar di tengah periode → ikut
        {"id": "c", "active": False, "resign_date": "2026-09-01"},     # keluar sebelum periode → tidak
        {"id": "d", "active": False},                                  # nonaktif tanpa tanggal → tidak
    ]
    q = hr_reports.kueri_staf_periode("2026-10-26", "2026-11-25")
    ids = sorted(e["id"] for e in run(db.rahaza_employees.find(q, {"_id": 0}).to_list(50)))
    assert ids == ["a", "b"]


def test_pph21_resign_tanggal_28():
    from routes.rahaza_payroll_settings import get_pph21_settings
    cfg = {**run(get_pph21_settings(FakeDB())), "december_true_up": True}
    out = shared.pph21_line(pph_cfg=cfg, figs=[], tax_month="2026-11", taxable=5_000_000, jht_jp_this=0,
                            emp={"tax_ptkp": "TK/0", "npwp": "1234567890123456"}, scheme="monthly",
                            pt=date(2026, 11, 25), end=date(2026, 10, 28))
    assert "setahun" in out["label"]                              # resign 28 Okt = bulan terakhir = gaji November
    out = shared.pph21_line(pph_cfg=cfg, figs=[], tax_month="2026-11", taxable=5_000_000, jht_jp_this=0,
                            emp={"tax_ptkp": "TK/0", "npwp": "1234567890123456"}, scheme="monthly",
                            pt=date(2026, 11, 25), end=date(2026, 11, 28))
    assert "setahun" not in out["label"]                          # masih bekerja sesudah periode ini


def test_impor_ulang_tidak_menimpa_koreksi_hr():
    db = FakeDB()
    emp = {"id": "emp-a", "name": "Ani", "employee_code": "E01"}
    db.rahaza_employees.docs = [emp]
    fp_in = datetime(2026, 11, 5, 1, 10, tzinfo=timezone.utc)          # 08:10 WIB dari mesin
    db.rahaza_attendance_events.docs = [{"id": "ev", "employee_id": "emp-a", "date": "2026-11-05", "status": "hadir",
                                         "clock_in": fp_in, "clock_in_source": "fingerprint",
                                         "clock_out": None, "clock_out_source": None}]
    # HR mengoreksi jam masuk di grid absen (karyawan lupa ketuk, masuk 07:30)
    patch = run(att._build_att_patch(db, db.rahaza_attendance_events.docs[0],
                                     {"employee_id": "emp-a", "date": "2026-11-05", "clock_in": "2026-11-05T00:30:00+00:00"},
                                     dict(HR)))
    assert patch["clock_in_source"] == "hr"
    db.rahaza_attendance_events.docs[0].update(patch)
    # file mesin diunggah ulang dengan ketukan lebih awal 07:00 — jam HR tetap
    punches = [{"code": "E01", "at": datetime(2026, 11, 5, 7, 0), "direction": None},
               {"code": "E01", "at": datetime(2026, 11, 5, 17, 0), "direction": None}]
    run(fi.merge_punches(db, punches, user=dict(HR), apply=True, source_label="uji",
                         lookup={"E01": emp}))
    ev = db.rahaza_attendance_events.docs[0]
    assert fi.ar._aware(ev["clock_in"]) == datetime(2026, 11, 5, 0, 30, tzinfo=timezone.utc)
    assert ev["clock_in_source"] == "hr" and ev["clock_out_source"] == "fingerprint"   # pulang masih dari mesin
    # grid yang menyimpan ulang jam yang sama TIDAK menjadikannya sumber HR
    same = run(att._build_att_patch(db, {**ev, "clock_out": None, "clock_out_source": None,
                                         "clock_in": fp_in, "clock_in_source": "fingerprint"},
                                    {"clock_in": fp_in.isoformat()}, dict(HR)))
    assert "clock_in_source" not in same
