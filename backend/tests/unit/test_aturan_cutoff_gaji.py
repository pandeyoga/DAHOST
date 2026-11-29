"""Aturan cut-off gaji 26–25 (keputusan owner 30 Nov 2026, spek 6.5) — hermetik (FakeDB).

· kasbon yang dicairkan SESUDAH akhir periode tidak dipotong di proses gaji itu; masuk proses berikutnya;
· jurnal potongan kasbon tidak bertanggal sebelum kasbon dicairkan;
· cuti/izin/sakit untuk tanggal yang gajinya sudah final boleh disetujui → baris koreksi di proses gaji berikutnya;
· kenaikan gaji tanpa tanggal berlaku = mulai awal periode gaji berikutnya (tanggal 26).
"""
import asyncio
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, BACKEND)
sys.path.insert(0, HERE)
os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "uji")

from _fake_mongo import FakeDB  # noqa: E402

import core.leave_engine as le  # noqa: E402
import routes.rahaza_payroll_profiles as profiles  # noqa: E402
import routes.rahaza_payroll_runs as runs  # noqa: E402
import routes.rahaza_payroll_shared as shared  # noqa: E402

run = asyncio.run
NOV = ("2026-10-26", "2026-11-25")
DES = ("2026-11-26", "2026-12-25")
OKT = ("2026-10-01", "2026-10-31")
HR = {"id": "u-hr", "role": "hr", "name": "Brenda HR"}


def _prof(**kw):
    return {"id": "p-a", "employee_id": "emp-a", "pay_scheme": "monthly", "base_rate": 2_700_000,
            "overtime_rate": 0, "active": True, **kw}


def _emp():
    return {"id": "emp-a", "name": "Ani", "employee_code": "E01"}


def _slip(db, period, **kw):
    return run(shared._compute_payslip_for_employee(db, _prof(), period[0], period[1], _emp(), **kw))


def _kasbon(id_, tanggal_cair, ym):
    return {"id": id_, "employee_id": "emp-a", "type": "kasbon", "status": "disbursed", "request_number": id_.upper(),
            "deduction_start_period": ym, "disbursement_date": tanggal_cair, "disbursed_at": f"{tanggal_cair}T03:00:00+00:00",
            "outstanding_balance": 500_000.0, "amount": 500_000.0, "repayments": []}


def _kasbon_rows(slip):
    return [d["kasbon_id"] for d in slip["deductions"] if d.get("type") == "kasbon"]


def test_kasbon_cair_sesudah_cutoff_masuk_proses_berikut():
    db = FakeDB()
    db.dewi_kasbon_requests.docs = [_kasbon("k-awal", "2026-11-20", "2026-11"), _kasbon("k-telat", "2026-11-28", "2026-11")]
    nov = _slip(db, NOV)
    assert _kasbon_rows(nov) == ["k-awal"]                        # cair 28 Nov > 25 Nov → bukan gaji November
    des = _slip(db, DES)
    assert "k-telat" in _kasbon_rows(des)


def test_jurnal_potongan_kasbon_tidak_sebelum_cair(monkeypatch):
    db = FakeDB()
    db.dewi_kasbon_requests.docs = [_kasbon("k-awal", "2026-11-20", "2026-11"), _kasbon("k-telat", "2026-11-28", "2026-11")]
    seen = {}

    async def fake_apply(dbx, period, deds, user, *, run_id=None, run_number="", je_date=None):
        seen["je_date"], seen["ids"] = je_date, [d["kasbon_id"] for d in deds]
        return {"ok": True, "results": []}
    import routes.dewi_kasbon as kas
    monkeypatch.setattr(kas, "apply_payroll_deductions_core", fake_apply)
    run_doc = {"id": "r1", "run_number": "PR-1", "period_from": NOV[0], "period_to": NOV[1]}
    slip = lambda ids: {"employee_id": "emp-a", "deductions": [  # noqa: E731
        {"type": "kasbon", "kasbon_id": i, "amount": 500_000} for i in ids]}
    run(runs._apply_run_kasbon(db, run_doc, [slip(["k-awal"])], HR))
    assert seen["je_date"] == "2026-11-25"
    # run draf lama yang sempat memotong kasbon yang cair sesudah akhir periode: jurnal = tanggal cairnya
    run(runs._apply_run_kasbon(db, run_doc, [slip(["k-awal", "k-telat"])], HR))
    assert seen["je_date"] == "2026-11-28"


def test_sakit_tanggal_final_jadi_koreksi():
    db = FakeDB()
    db.rahaza_attendance_events.docs = [{"id": "ev-5", "employee_id": "emp-a", "date": "2026-10-05", "status": "alpa",
                                         "hours_worked": 0}]
    okt = _slip(db, OKT)
    db.rahaza_payroll_runs.docs = [{"id": "r-okt", "run_number": "PR-OKT", "status": "finalized"}]
    db.rahaza_payslips.docs = [{**okt, "run_id": "r-okt"}]
    db.rahaza_leave_types.docs = [{"id": "lt-sakit", "name": "Sakit", "active": True, "request_type": "sakit"}]
    db.rahaza_leave_requests.docs = [{
        "id": "lv1", "employee_id": "emp-a", "leave_type_id": "lt-sakit", "from_date": "2026-10-05",
        "to_date": "2026-10-05", "status": "pending_approval", "approval_level_required": 1,
        "current_approval_level": 1, "reason": "demam", "attachment_url": "/surat.pdf"}]
    out = run(le.approve_leave_request(db, "lv1", dict(HR), pay_decision="paid"))     # dulu 409 (tanggal terkunci)
    assert out["final"] and out["leave"]["status"] == "approved"
    assert db.rahaza_attendance_events.docs[0]["status"] == "alpa"                   # absensi final tidak diubah
    kor = db.rahaza_attendance_corrections.docs
    assert len(kor) == 1 and kor[0]["apply_mode"] == "penyesuaian_payroll" and kor[0]["status"] == "approved"
    assert kor[0]["requested"]["status"] == "sakit" and kor[0]["leave_request_id"] == "lv1"
    assert out["leave"]["koreksi_gaji_final"] == [kor[0]["id"]]
    nov = _slip(db, ("2026-11-01", "2026-11-30"), run_id="r-nov")
    row = [e for e in nov["earnings"] if e["type"] == "attendance_correction"]
    assert row and row[0]["amount"] == 100_000                                       # potongan alpa 5 Okt dikembalikan
    # cuti itu dibatalkan sebelum koreksinya dibayar → koreksi ikut batal
    run(le.cancel_approved_leave(db, db.rahaza_leave_requests.docs[0], dict(HR), "salah input", is_hr=True))
    assert db.rahaza_attendance_corrections.docs[0]["status"] == "cancelled"


def test_kenaikan_tanpa_tanggal_mulai_26():
    from core.workdays import awal_periode_berikut
    from utils.waktu import today_wib
    db = FakeDB()
    db.rahaza_payroll_profiles.docs = [_prof()]
    adj = {"id": "adj1", "employee_id": "emp-a", "proposed_base": 3_000_000, "effective_date": None}
    out = run(profiles.apply_salary_adjustment_to_profile(db, adj, dict(HR)))
    harapan = awal_periode_berikut(today_wib()).isoformat()
    assert out["effective_from"] == harapan and harapan.endswith("-26")
    versi = db.rahaza_payroll_profiles.docs[0]["rate_versions"]
    assert any(v["effective_from"] == harapan and v["base_rate"] == 3_000_000 for v in versi)
