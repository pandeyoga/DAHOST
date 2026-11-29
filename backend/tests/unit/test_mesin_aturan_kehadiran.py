"""Mesin gaji memakai aturan kehadiran per kelompok + rincian harian (30 Nov 2026) — HERMETIK (FakeDB).

Periode 26 Okt–25 Nov 2026 = 27 hari kerja (Senin–Sabtu); gaji pokok Rp2.700.000 → Rp100.000 per hari.
"""
import asyncio
import os
import sys
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)
os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "uji")

from _fake_mongo import FakeDB  # noqa: E402

import routes.rahaza_payroll_shared as shared  # noqa: E402
from core import aturan_kehadiran_simpan as simpan  # noqa: E402
from core.leave_engine import suggest_pay_decision  # noqa: E402

run = asyncio.run
PF, PT = "2026-10-26", "2026-11-25"
HARI = [date(2026, 10, 26) + timedelta(days=i) for i in range(31)]
WD = [d for d in HARI if d.weekday() != 6]
USER = {"id": "u-hr", "name": "HR Uji"}
assert len(WD) == 27


def _prof(eid="e1", **kw):
    p = {"id": f"p-{eid}", "employee_id": eid, "pay_scheme": "monthly", "base_rate": 2_700_000, "overtime_rate": 0,
         "active": True}
    p.update(kw)
    return p


def _emp(eid="e1", **kw):
    return {"id": eid, "name": "Uji", "employee_code": eid.upper(), "tax_ptkp": "TK/0", "bpjs_programs": {}, **kw}


def _ev(d, status="hadir", eid="e1", **kw):
    iso = d if isinstance(d, str) else d.isoformat()
    r = {"id": f"ev-{eid}-{iso}", "employee_id": eid, "date": iso, "status": status, "hours_worked": 8,
         "net_hours_worked": 8, "late_minutes": 0, "overtime_hours": 0}
    r.update(kw)
    return r


def _izin(db, d, kind, decision, half=False, eid="e1", attach=None):
    iso = d.isoformat()
    lid = f"lv-{eid}-{iso}"
    db.rahaza_leave_requests.docs.append({"id": lid, "employee_id": eid, "status": "approved", "leave_kind": kind,
                                          "from_date": iso, "to_date": iso, "pay_decision": decision,
                                          "attachment_url": attach, "is_half_day": half})
    return _ev(d, kind, eid=eid, leave_request_id=lid, paid_leave=(decision == "paid"), half_day=half,
               hours_worked=4 if half else 0, net_hours_worked=4 if half else 0)


def _makan(db, **kw):
    db.da_payroll_allowances.docs.append({"allowance_id": "al-makan", "name": "Insentif Makan",
                                          "calc_type": "per_day_attendance", "amount": 10_000, "applicable_to": "all",
                                          "is_active": True, **kw})


def _slip(db, prof=None, emp=None, period=(PF, PT), **kw):
    return run(shared._compute_payslip_for_employee(db, prof or _prof(), period[0], period[1], emp or _emp(), **kw))


def _ded(s, typ):
    return [d for d in s["deductions"] if d.get("type") == typ]


def _versi(db, aturan, group="umum", mulai=None):
    return run(simpan.simpan_versi(db, group, aturan, mulai, USER))


def test_aturan_bawaan_alpa_dua_hari():
    db = FakeDB()
    db.rahaza_attendance_events.docs = [_ev(d) for d in WD[2:]] + [_ev(WD[0], "alpa"), _ev(WD[1], "alpa")]
    s = _slip(db)
    (ab,) = _ded(s, "absence")
    assert ab["amount"] == 200_000 and ab["dates"] == [WD[0].isoformat(), WD[1].isoformat()]
    assert s["gaji_harian"] == 100_000 and s["aturan"] == {"group_id": "umum", "versi_id": None}


def test_izin_tanpa_bukti_dan_setengah_hari():
    db = FakeDB()
    _makan(db)
    db.rahaza_attendance_events.docs = [_ev(d) for d in WD[2:]] + [_izin(db, WD[0], "izin", "unpaid"),
                                                                    _izin(db, WD[1], "izin", "unpaid", half=True)]
    s = _slip(db)
    assert _ded(s, "absence")[0]["amount"] == 150_000
    makan = next(a for a in s["allowances"] if a["name"] == "Insentif Makan")
    assert makan["amount"] == 260_000          # 25 hadir + ½ hari (uang harian dibayar)


def test_telat_prorata_menit_per_hari():
    db = FakeDB()
    _versi(db, {"telat": {"cara": "prorata_menit"}})
    db.rahaza_attendance_events.docs = [_ev(d, late_minutes=20 if i < 2 else 0) for i, d in enumerate(WD)]
    (late,) = _ded(_slip(db), "late")
    assert late["amount"] == 2 * 4762 and late["dates"] == [WD[0].isoformat(), WD[1].isoformat()]


def test_gaji_harian_ikut_komponen_bertanda():
    db = FakeDB()
    db.da_payroll_allowances.docs = [{"allowance_id": "al-tr", "name": "Tunjangan Transport", "calc_type": "fixed",
                                      "amount": 300_000, "applicable_to": "all", "is_active": True,
                                      "ikut_gaji_harian": True}]
    db.rahaza_attendance_events.docs = [_ev(d) for d in WD[1:]] + [_ev(WD[0], "alpa")]
    s = _slip(db)
    assert _ded(s, "absence")[0]["amount"] == round(3_000_000 / 27)
    assert s["gaji_harian"] == round(3_000_000 / 27)


def test_kelompok_beda_aturan():
    db = FakeDB()
    k = run(simpan.buat_kelompok(db, "Produksi", USER, bulan_gaji="2026-11"))
    _versi(db, {"telat": {"cara": "flat", "flat": 10_000}}, group=k["id"])
    db.rahaza_payroll_profiles.docs = [_prof("e1", rule_group_id=k["id"]), _prof("e2")]
    db.rahaza_attendance_events.docs = [_ev(d, eid=e, late_minutes=15 if i == 0 else 0)
                                        for e in ("e1", "e2") for i, d in enumerate(WD)]
    s1 = _slip(db, prof=db.rahaza_payroll_profiles.docs[0], emp=_emp("e1"))
    s2 = _slip(db, prof=db.rahaza_payroll_profiles.docs[1], emp=_emp("e2"))
    assert _ded(s1, "late")[0]["amount"] == 10_000 and s1["aturan"]["group_id"] == k["id"]
    assert _ded(s2, "late") == [] and s2["aturan"]["group_id"] == "umum"


def test_harian_sama_dengan_total_potongan():
    db = FakeDB()
    _versi(db, {"telat": {"cara": "prorata_menit"}})
    db.rahaza_attendance_events.docs = (
        [_ev(d, late_minutes=(7 if i % 4 == 0 else 0)) for i, d in enumerate(WD[4:])]
        + [_ev(WD[0], "alpa"), _ev(WD[1], "alpa"), _ev(WD[2], "alpa", half_day=True), _izin(db, WD[3], "sakit", "unpaid")])
    s = _slip(db, prof=_prof(base_rate=2_000_000))
    for jenis, typ in (("tidak_masuk", "absence"), ("telat", "late")):
        total = sum(p["rp"] for h in s["harian"] for p in h["potong"] if p["jenis"] == jenis)
        assert total == _ded(s, typ)[0]["amount"], jenis
    assert len(s["harian"]) == 31


def test_masuk_tengah_periode_potongan_hanya_hari_bekerja():
    db = FakeDB()
    db.rahaza_attendance_events.docs = ([_ev(d) for d in WD if d >= date(2026, 11, 10) and d != date(2026, 11, 12)]
                                        + [_ev("2026-11-02", "alpa"), _ev("2026-11-12", "alpa")])
    s = _slip(db, emp=_emp(join_date="2026-11-10"))
    (ab,) = _ded(s, "absence")
    assert ab["dates"] == ["2026-11-12"] and ab["amount"] == 100_000     # pembagi tetap 27 hari kerja periode


def test_tanpa_catatan_wajib_pilih_dan_anggap_alpa():
    db = FakeDB()
    db.rahaza_attendance_events.docs = [_ev(d) for d in WD[2:]]
    s = _slip(db)
    assert _ded(s, "absence") == [] and s["tanpa_catatan"] == [WD[0].isoformat(), WD[1].isoformat()]
    _versi(db, {"tanpa_catatan": "anggap_alpa"})
    s = _slip(db)
    assert _ded(s, "absence")[0]["amount"] == 200_000


def test_telat_hari_libur_dan_setengah_hari_cuti():
    db = FakeDB()
    _versi(db, {"telat": {"cara": "flat", "flat": 10_000}})
    minggu = date(2026, 11, 1)
    db.rahaza_attendance_events.docs = ([_ev(d) for d in WD[1:]] + [_ev(minggu, late_minutes=30)]
                                        + [{**_izin(db, WD[0], "izin", "paid", half=True), "late_minutes": 20}])
    assert _ded(_slip(db), "late")[0]["amount"] == 10_000


def test_bonus_kehadiran_dari_bendera_komponen():
    db = FakeDB()
    db.da_payroll_allowances.docs = [
        {"allowance_id": "al-rajin", "name": "Uang Rajin", "calc_type": "fixed", "amount": 150_000,
         "applicable_to": "all", "is_active": True, "bonus_kehadiran": True},
        {"allowance_id": "al-bk", "name": "Bonus Kehadiran", "calc_type": "fixed", "amount": 100_000,
         "applicable_to": "all", "is_active": True}]
    db.rahaza_attendance_events.docs = [_ev(d) for d in WD[1:]] + [_ev(WD[0], "alpa")]
    al = {a["name"]: a for a in _slip(db)["allowances"]}
    assert al["Uang Rajin"]["amount"] == 0 and al["Uang Rajin"]["forfeit_reasons"] == ["1 hari alpa"]
    assert al["Bonus Kehadiran"]["amount"] == 100_000       # ada komponen bertanda → nama tidak dipakai lagi


def test_aturan_override_tidak_menulis_db():
    db = FakeDB()
    db.rahaza_attendance_events.docs = [_ev(d) for d in WD[1:]] + [_ev(WD[0], "alpa")]
    s = _slip(db, aturan_override={"kejadian": {"alpa": {"potong": "0.5"}}})
    assert _ded(s, "absence")[0]["amount"] == 50_000 and s["aturan"]["versi_id"] == "pratinjau"
    assert db.rahaza_payroll_rule_sets.docs == []


def test_usulan_sakit_tanpa_surat_tidak_dibayar():
    lt = {"name": "Izin Sakit", "request_type": "sakit", "unpaid": False}
    assert suggest_pay_decision({"leave_kind": "sakit"}, lt)["decision"] == "unpaid"
    assert suggest_pay_decision({"leave_kind": "sakit", "attachment_url": "x.jpg"}, lt)["decision"] == "paid"


def test_koreksi_memakai_versi_periode_asal():
    db = FakeDB()
    v1 = _versi(db, {})                                  # alpa = potong 1 hari
    db.rahaza_attendance_events.docs = [_ev(d) for d in WD]
    prior = _slip(db)
    assert prior["aturan"]["versi_id"] == v1["id"]
    db.rahaza_payroll_runs.docs = [{"id": "run-okt", "run_number": "PR-OKT", "status": "finalized"}]
    db.rahaza_payslips.docs = [{**prior, "id": "slip-okt", "run_id": "run-okt"}]
    # sesudah final: hari pertama ternyata alpa (koreksi absen disetujui untuk tanggal terkunci)
    db.rahaza_attendance_corrections.docs = [{"id": "kor-1", "employee_id": "e1", "status": "approved",
                                              "apply_mode": "penyesuaian_payroll", "date": WD[0].isoformat(),
                                              "requested": {"status": "alpa"},
                                              "payroll_adjustment": {"status": "pending"}}]
    _versi(db, {"kejadian": {"alpa": {"potong": "0.5"}}})        # aturan baru untuk SEMUA bulan
    nxt = [date(2026, 11, 26) + timedelta(days=i) for i in range(30)]
    db.rahaza_attendance_events.docs += [_ev(d) for d in nxt if d.weekday() != 6]
    s = _slip(db, period=("2026-11-26", "2026-12-25"))
    (kor,) = _ded(s, "absence_correction")
    assert kor["amount"] == 100_000                      # versi periode asal (1 hari), bukan ½ hari
