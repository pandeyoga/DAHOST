"""Perbaikan dari tinjauan menyeluruh paket gaji (30 Nov 2026) — tiap uji mereproduksi satu temuan.

I1 koreksi jam masuk sesudah final mengembalikan potongan terlambat · I2 setengah hari DIBAYAR tetap dapat uang harian
I3 penanda bonus kehadiran diputuskan atas SEMUA komponen · I4 Ajukan memakai hari tanpa catatan dari rincian harian
I5 Accounting melihat ringkasan per komponen, kasbon per staf, peringatan · I6 keputusan HR berbeda dari usulan wajib alasan
I7 panel dampak di halaman · I8 nominal komponen yang sudah dipakai gaji final tidak bisa diubah/dihapus
+ setujui final dan kembalikan tidak bisa bersamaan · daftar "Belum masuk jurnal" hanya run final · label status dasbor.
"""
import asyncio
import os
import sys
import types
from datetime import date, timedelta

import pytest
from fastapi import HTTPException

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(os.path.dirname(HERE))
REPO = os.path.dirname(BACKEND)
sys.path.insert(0, BACKEND)
sys.path.insert(0, HERE)
os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "uji")

from _fake_mongo import FakeDB, FakeRequest  # noqa: E402

import core.leave_engine as le  # noqa: E402
import routes.rahaza_payroll_profiles as profiles  # noqa: E402
import routes.rahaza_payroll_runs as runs  # noqa: E402
import routes.rahaza_payroll_shared as shared  # noqa: E402
from core import aturan_kehadiran_simpan as simpan  # noqa: E402

run = asyncio.run
PF, PT = "2026-10-26", "2026-11-25"
HARI = [date(2026, 10, 26) + timedelta(days=i) for i in range(31)]
WD = [d for d in HARI if d.weekday() != 6]                      # 27 hari kerja
HR = {"id": "u-hr", "role": "hr", "name": "Brenda HR"}
OWNER = {"id": "u-own", "role": "owner", "name": "Pemilik"}


def _prof(**kw):
    return {"id": "p-e1", "employee_id": "e1", "pay_scheme": "monthly", "base_rate": 2_700_000, "overtime_rate": 0,
            "active": True, **kw}


def _emp(**kw):
    return {"id": "e1", "name": "Uji", "employee_code": "E1", "tax_ptkp": "TK/0", "bpjs_programs": {}, **kw}


def _ev(d, status="hadir", **kw):
    iso = d if isinstance(d, str) else d.isoformat()
    return {"id": f"ev-{iso}", "employee_id": "e1", "date": iso, "status": status, "hours_worked": 8,
            "net_hours_worked": 8, "late_minutes": 0, "overtime_hours": 0, **kw}


def _slip(db, period=(PF, PT), emp=None, **kw):
    return run(shared._compute_payslip_for_employee(db, _prof(), period[0], period[1], emp or _emp(), **kw))


def _err(coro):
    with pytest.raises(HTTPException) as ei:
        run(coro)
    return ei.value


# ── I1 ────────────────────────────────────────────────────────────────────────────────────────────────
def test_koreksi_jam_masuk_sesudah_final_mengembalikan_potongan_telat():
    db = FakeDB()
    run(simpan.simpan_versi(db, "umum", {"telat": {"cara": "prorata_menit"}}, None, HR))
    db.rahaza_shifts.docs = [{"id": "sh1", "code": "P", "start_time": "08:00", "end_time": "16:00", "grace_minutes": 0}]
    emp = _emp(shift_id="sh1")
    masuk_telat = "2026-10-26T02:00:00+00:00"                       # 09:00 WIB → 60 menit terlambat
    db.rahaza_attendance_events.docs = [_ev(d) for d in WD[1:]] + [
        _ev(WD[0], clock_in=masuk_telat, late_minutes=60, shift_id="sh1")]
    nov = _slip(db, emp=emp)
    telat = sum(d["amount"] for d in nov["deductions"] if d["type"] == "late")
    assert telat > 0 and nov["attendance_snapshot"][WD[0].isoformat()]["rp"] == telat
    db.rahaza_payroll_runs.docs = [{"id": "r-nov", "run_number": "PR-NOV", "status": "finalized"}]
    db.rahaza_payslips.docs = [{**nov, "run_id": "r-nov"}]
    # HR menyetujui koreksi jam masuk 08:00 untuk tanggal yang sudah final (absensi final tidak diubah)
    db.rahaza_attendance_corrections.docs = [{
        "id": "k1", "employee_id": "e1", "date": WD[0].isoformat(), "status": "approved",
        "apply_mode": "penyesuaian_payroll", "requested": {"clock_in": "08:00"},
        "payroll_adjustment": {"status": "pending", "run_id": None, "applied_at": None}}]
    des = _slip(db, period=("2026-11-26", "2026-12-25"), emp=emp, run_id="r-des")
    row = [e for e in des["earnings"] if e["type"] == "attendance_correction"]
    assert row and row[0]["amount"] == telat


# ── I2 ────────────────────────────────────────────────────────────────────────────────────────────────
def _makan(db):
    db.da_payroll_allowances.docs.append({"allowance_id": "al-makan", "name": "Insentif Makan",
                                          "calc_type": "per_day_attendance", "amount": 10_000,
                                          "applicable_to": "all", "is_active": True})


def _izin_setengah(db, paid: bool):
    iso = WD[0].isoformat()
    db.rahaza_leave_requests.docs.append({"id": "lv1", "employee_id": "e1", "status": "approved", "leave_kind": "izin",
                                          "from_date": iso, "to_date": iso, "is_half_day": True,
                                          "pay_decision": "paid" if paid else "unpaid",
                                          "attachment_url": "/bukti.pdf" if paid else None})
    return _ev(WD[0], "izin", leave_request_id="lv1", paid_leave=paid, half_day=True, hours_worked=4,
               net_hours_worked=4)


def _makan_rp(slip):
    return sum(a["amount"] for a in slip["allowances"] if a.get("allowance_id") == "al-makan")


def test_setengah_hari_dibayar_tetap_dapat_uang_harian():
    db1, db2 = FakeDB(), FakeDB()
    for db, paid in ((db1, True), (db2, False)):
        _makan(db)
        db.rahaza_attendance_events.docs = [_ev(d) for d in WD[1:]] + [_izin_setengah(db, paid)]
    assert _makan_rp(_slip(db1)) == 270_000 == _makan_rp(_slip(db2))    # 26 hadir + ½ hari izin (baris setengah hari)


# ── I3 ────────────────────────────────────────────────────────────────────────────────────────────────
def test_komponen_tanpa_penanda_tidak_hangus_walau_bernama_kehadiran():
    db = FakeDB()
    db.da_payroll_allowances.docs = [
        {"allowance_id": "al-bk", "name": "Bonus Kehadiran Produksi", "calc_type": "fixed", "amount": 200_000,
         "applicable_to": "department", "department": "Produksi", "is_active": True, "bonus_kehadiran": True},
        {"allowance_id": "al-tk", "name": "Tunjangan Kehadiran Kantor", "calc_type": "fixed", "amount": 150_000,
         "applicable_to": "department", "department": "Kantor", "is_active": True, "bonus_kehadiran": False}]
    db.rahaza_attendance_events.docs = [_ev(d) for d in WD[1:]] + [_ev(WD[0], "alpa")]
    s = _slip(db, emp=_emp(department="Kantor"))
    tk = [a for a in s["allowances"] if a.get("allowance_id") == "al-tk"]
    assert tk and not tk[0].get("forfeited") and tk[0]["amount"] == 150_000


# ── alur: run uji ─────────────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def env(monkeypatch):
    db = FakeDB()
    actor = {"user": dict(HR)}

    async def gate(request):
        return dict(actor["user"])

    async def noop(*a, **k):
        return None
    monkeypatch.setattr(runs, "get_db", lambda: db)
    monkeypatch.setattr(runs, "log_activity", noop)
    monkeypatch.setattr(runs, "require_auth", gate)
    monkeypatch.setattr(shared, "require_auth", gate)
    return types.SimpleNamespace(db=db, actor=actor)


def _run(db, status="draft", **slip):
    db.rahaza_payroll_runs.docs.append({"id": "r1", "run_number": "PR-1", "status": status, "created_by": "u-lain",
                                        "period_from": PF, "period_to": PT,
                                        "warnings": [{"employee_name": "Ani", "message": "Lembur tanpa tarif"}]})
    db.rahaza_payslips.docs.append({"id": "s1", "run_id": "r1", "employee_id": "e1", "employee_name": "Ani",
                                    "employee_code": "E1", "period_from": PF, "period_to": PT, "gross_pay": 3_000_000,
                                    "earnings_total": 2_700_000, "allowance_total": 300_000, "overtime_amount": 0,
                                    "deductions_total": 250_000, "net_pay": 2_750_000, "tanpa_catatan": [],
                                    "deductions": [{"type": "kasbon", "kasbon_id": "k1", "amount": 200_000},
                                                   {"type": "late", "amount": 50_000}], **slip})


# ── I4 ────────────────────────────────────────────────────────────────────────────────────────────────
def test_ajukan_ditolak_bila_rincian_harian_masih_tanpa_catatan(env):
    # slip dihitung 20 Nov (sebelum akhir periode): daftar `tanpa_catatan` kosong, padahal 21–25 Nov kosong
    _run(env.db, harian=[{"tanggal": "2026-11-21", "status": "tanpa_catatan"},
                         {"tanggal": "2026-11-23", "status": "tanpa_catatan"},
                         {"tanggal": "2026-11-20", "status": "hadir"}])
    e = _err(runs.submit_run("r1", FakeRequest()))
    assert e.status_code == 400 and "Ani (2 hari)" in e.detail


# ── I5 ────────────────────────────────────────────────────────────────────────────────────────────────
def test_accounting_melihat_ringkasan_komponen_kasbon_dan_peringatan(env, monkeypatch):
    _run(env.db, status="submitted")

    async def mode(request):
        return {"id": "u-acc", "role": "accounting"}, "transfer"
    monkeypatch.setattr(runs, "_payroll_view_mode", mode)
    out = run(runs.get_run("r1", FakeRequest()))
    assert out["detail_hidden"] and out["payslips"] == []
    rk = out["ringkasan"]
    assert rk["pendapatan"] == {"upah": 2_700_000, "tunjangan": 300_000, "lembur": 0, "penyesuaian": 0}
    assert rk["potongan"]["kasbon"] == 200_000 and rk["potongan"]["by_type"]["late"] == 50_000
    # 30 Nov 2026 (pengguna): Finance/Accounting hanya TOTAL — tanpa baris per orang, peringatan tanpa nama
    assert out["transfers"] == [] and rk["jumlah_staf"] == 1 and rk["bersih"] == 2_750_000
    assert out["run"]["warnings"] == [{"type": "lain", "jumlah": 1, "message": "Peringatan lain"}]
    assert "Ani" not in str(out)


# ── I6 ────────────────────────────────────────────────────────────────────────────────────────────────
def test_keputusan_beda_dari_usulan_wajib_alasan_dan_tampil_di_linimasa():
    db = FakeDB()
    db.rahaza_leave_types.docs = [{"id": "lt-izin", "name": "Izin", "active": True, "request_type": "izin"}]
    iso = WD[2].isoformat()
    db.rahaza_leave_requests.docs = [{"id": "lv1", "employee_id": "e1", "leave_type_id": "lt-izin", "from_date": iso,
                                      "to_date": iso, "status": "pending_approval", "approval_level_required": 1,
                                      "current_approval_level": 1, "reason": "urus KTP"}]       # usulan: tidak dibayar
    e = _err(le.approve_leave_request(db, "lv1", dict(HR), pay_decision="paid"))
    assert e.status_code == 400 and "alasan" in e.detail.lower()
    out = run(le.approve_leave_request(db, "lv1", dict(HR), pay_decision="paid", notes="Disuruh atasan ke kantor desa"))
    assert out["leave"]["pay_decision_reason"] == "Disuruh atasan ke kantor desa"
    db.rahaza_attendance_events.docs += [_ev(d) for d in WD if d.isoformat() != iso]
    h = {r["tanggal"]: r for r in _slip(db)["harian"]}[iso]
    assert h["keputusan_hr"] == "dibayar" and h["alasan_keputusan"] == "Disuruh atasan ke kantor desa"
    # sama dengan usulan → tanpa alasan tetap boleh
    db.rahaza_leave_requests.docs.append({**db.rahaza_leave_requests.docs[0], "id": "lv2", "from_date": WD[3].isoformat(),
                                          "to_date": WD[3].isoformat(), "status": "pending_approval"})
    assert run(le.approve_leave_request(db, "lv2", dict(HR), pay_decision="unpaid"))["final"]


# ── I7 ────────────────────────────────────────────────────────────────────────────────────────────────
def test_panel_dampak_di_halaman_bukan_popup():
    src = open(os.path.join(REPO, "frontend", "src", "components", "erp", "payroll", "DampakAturanPanel.jsx"),
               encoding="utf-8").read()
    assert "<DetailPanel" in src and "onClose={onClose}" not in src


# ── I8 ────────────────────────────────────────────────────────────────────────────────────────────────
def test_nominal_komponen_yang_dipakai_gaji_final_tidak_bisa_diubah():
    db = FakeDB()
    db.da_payroll_allowances.docs = [{"allowance_id": "a1", "name": "Transport", "calc_type": "fixed", "amount": 0}]
    lama = [{"allowance_id": "a1", "amount": 300_000, "berlaku_mulai": "2026-10-26"}]
    profil = _prof(komponen=lama)
    db.rahaza_payroll_runs.docs = [{"id": "r-nov", "run_number": "PR-NOV", "status": "finalized"}]
    db.rahaza_payslips.docs = [{"id": "s", "run_id": "r-nov", "employee_id": "e1", "period_to": "2026-11-25"}]
    ubah = {"komponen": [{"allowance_id": "a1", "amount": 400_000, "berlaku_mulai": "2026-12-26"}],
            "komponen_ganti_semua": True}
    e = _err(profiles._isian_komponen(db, ubah, profil))
    assert e.status_code == 400 and "gaji final" in e.detail
    tambah = {"komponen": lama + [{"allowance_id": "a1", "amount": 400_000, "berlaku_mulai": "2026-12-26"}],
              "komponen_ganti_semua": True}
    out = run(profiles._isian_komponen(db, tambah, profil))
    assert [k["amount"] for k in out["komponen"]] == [300_000, 400_000]
    # belum dipakai gaji final → boleh dihapus (salah ketik)
    db.rahaza_payroll_runs.docs[0]["status"] = "draft"
    assert run(profiles._isian_komponen(db, ubah, profil))["komponen"][0]["amount"] == 400_000


# ── setujui final vs kembalikan bersamaan ─────────────────────────────────────────────────────────────
def test_kembalikan_ditolak_selama_final_diproses(env, monkeypatch):
    _run(env.db, status="checked", deductions=[], deductions_total=0, net_pay=3_000_000)
    hasil = {}

    async def post_lambat(dbx, runx, user):
        env.actor["user"] = {"id": "u-acc", "role": "owner", "name": "Pemilik 2"}
        try:
            await runs.return_run("r1", FakeRequest({"alasan": "salah"}))
        except HTTPException as ex:
            hasil["kembali"] = ex.status_code
        env.actor["user"] = dict(OWNER)
        return {"ok": True, "je_id": "je", "je_number": "JE-1"}
    monkeypatch.setattr(runs, "post_payroll_run", post_lambat)
    env.actor["user"] = dict(OWNER)
    out = run(runs.finalize_run("r1", FakeRequest()))
    assert hasil["kembali"] == 409 and out["status"] == "finalized"
    assert not env.db.rahaza_payroll_runs.docs[0].get("alur_lock")


# ── daftar "Belum masuk jurnal" & dasbor ──────────────────────────────────────────────────────────────
def test_belum_masuk_jurnal_hanya_run_final():
    from core import jurnal_tertunda as jt
    db = FakeDB()
    db.rahaza_payroll_runs.docs = [{"id": "a", "status": "checked", "post_error": "akun tidak aktif"},
                                   {"id": "b", "status": "finalized", "post_error": "akun tidak aktif"}]
    out = run(jt.daftar(db))
    assert [r.get("id") for r in out["data"] if r.get("jenis") == "penggajian"] == ["b"]


def test_dasbor_payroll_memberi_label_status_baru():
    src = open(os.path.join(REPO, "frontend", "src", "components", "erp", "PayrollDashboardModule.jsx"),
               encoding="utf-8").read()
    assert "submitted: 'Diajukan'" in src and "checked: 'Dicek Accounting'" in src
