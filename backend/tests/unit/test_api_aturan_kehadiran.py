"""API aturan kehadiran & potongan (30 Nov 2026) — `routes.rahaza_payroll_aturan` (hermetik, FakeDB)."""
import asyncio
import os
import sys
from datetime import date, timedelta

import pytest
from fastapi import HTTPException

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)
os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "uji")

from _fake_mongo import FakeDB, FakeRequest  # noqa: E402

import routes.rahaza_payroll_aturan as api  # noqa: E402
import routes.rahaza_payroll_settings as settings_mod  # noqa: E402
from data import module_catalog as mc  # noqa: E402

run = asyncio.run
SUPER = {"id": "u-own", "name": "Owner", "role": "owner"}
STAF = {"id": "u-st", "name": "Staf", "role": "staff", "permissions": ["x.view"]}


@pytest.fixture
def db(monkeypatch):
    d = FakeDB()
    monkeypatch.setattr(api, "get_db", lambda: d)
    monkeypatch.setattr(api, "_log", lambda *a, **k: _noop())
    return d


async def _noop():
    return None


def _as(monkeypatch, user):
    async def _auth(request):
        return dict(user)
    monkeypatch.setattr(api, "require_auth", _auth)


def test_preview_tidak_butuh_db(monkeypatch, db):
    _as(monkeypatch, SUPER)
    out = run(api.preview(FakeRequest({"aturan": {"telat": {"cara": "prorata_menit"}}, "gaji_pokok": 2_700_000,
                                       "komponen_harian_rp": 0, "hari_kerja": 27, "menit_telat": 20})))
    assert out["gaji_harian"] == 100_000 and out["potong_telat"] == 4762
    assert out["per_baris"]["alpa"] == 100_000 and out["per_baris"]["setengah_hari"] == 50_000
    assert out["per_baris"]["sakit_dengan_surat"] == 0


def test_preview_aturan_salah_400(monkeypatch, db):
    _as(monkeypatch, SUPER)
    with pytest.raises(HTTPException) as e:
        run(api.preview(FakeRequest({"aturan": {"telat": {"cara": "acak"}}, "gaji_pokok": 1, "hari_kerja": 1})))
    assert e.value.status_code == 400


def test_put_membuat_versi_dan_log(monkeypatch, db):
    _as(monkeypatch, SUPER)
    logs = []

    async def _log(*a, **k):
        logs.append(a)
    monkeypatch.setattr(api, "_log", _log)
    v = run(api.simpan_aturan("umum", FakeRequest({"aturan": {"jam_kerja_per_hari": 8}, "berlaku_mulai": "2026-12"})))
    assert v["berlaku_mulai"] == "2026-12" and v["aturan"]["jam_kerja_per_hari"] == 8
    assert db.rahaza_payroll_rule_sets.docs and logs
    versi = run(api.daftar_versi("umum", FakeRequest()))
    assert [x["id"] for x in versi["versi"]] == [v["id"]]


def test_daftar_kelompok_dan_buat(monkeypatch, db):
    _as(monkeypatch, SUPER)
    db.rahaza_payroll_profiles.docs = [{"id": "p1", "employee_id": "e1", "active": True},
                                       {"id": "p2", "employee_id": "e2", "active": True}]
    k = run(api.buat_kelompok(FakeRequest({"nama": "Produksi"})))
    db.rahaza_payroll_profiles.docs[1]["rule_group_id"] = k["id"]
    db.rahaza_shifts.docs = [{"code": "REG", "name": "Reguler", "start_time": "08:00", "active": True}]
    out = run(api.daftar(FakeRequest()))
    jumlah = {g["id"]: g["jumlah_staf"] for g in out["kelompok"]}
    assert jumlah == {"umum": 1, k["id"]: 1}
    assert out["shift"] == [{"kode": "REG", "nama": "Reguler", "toleransi_menit": 5}]
    assert out["aturan_bawaan"]["jam_kerja_per_hari"] == 7
    assert out["boleh_ubah"] is True and out["boleh_lihat_dampak"] is True
    p = out["periode"]
    assert p["dari"][8:] == "26" and p["sampai"][8:] == "25" and 20 <= p["hari_kerja"] <= 27


def test_staf_tanpa_centang_ditolak(monkeypatch, db):
    _as(monkeypatch, STAF)
    with pytest.raises(HTTPException) as e:
        run(api.simpan_aturan("umum", FakeRequest({"aturan": {}})))
    assert e.value.status_code == 403


def test_impact_tidak_menulis_slip(monkeypatch, db):
    _as(monkeypatch, SUPER)
    hari = [date(2026, 10, 26) + timedelta(days=i) for i in range(31)]
    db.rahaza_employees.docs = [{"id": "e1", "name": "Uji", "employee_code": "U1", "active": True,
                                 "tax_ptkp": "TK/0", "bpjs_programs": {}}]
    db.rahaza_payroll_profiles.docs = [{"id": "p1", "employee_id": "e1", "pay_scheme": "monthly",
                                        "base_rate": 2_700_000, "overtime_rate": 0, "active": True}]
    db.rahaza_attendance_events.docs = [{"id": f"ev{i}", "employee_id": "e1", "date": d.isoformat(),
                                         "status": "alpa" if i == 0 else "hadir", "hours_worked": 8}
                                        for i, d in enumerate(hari) if d.weekday() != 6]
    out = run(api.dampak("umum", FakeRequest({"aturan": {"kejadian": {"alpa": {"potong": "0.5"}}},
                                              "period_from": "2026-10-26", "period_to": "2026-11-25"})))
    (row,) = out["staf"]
    assert row["selisih"] == 50_000 and row["bersih_baru"] - row["bersih_sekarang"] == 50_000
    assert db.rahaza_payslips.docs == [] and db.rahaza_payroll_rule_sets.docs == []


def test_endpoint_lama_late_penalty_hilang():
    paths = {getattr(r, "path", "") for r in settings_mod.router.routes}
    assert not any("late-penalty" in p or "attendance-bonus" in p for p in paths)


def test_modul_hr_payroll_rules_tidak_ikut_otomatis():
    assert "hr_payroll_rules" in mc.MODULE_BY_ID
    assert "hr_payroll_rules" in mc.MODUL_TANPA_IKUT_OTOMATIS
    assert mc.request_key("PUT", "/api/rahaza/payroll-attendance-rules/umum") == "mod.hr_payroll_rules.edit"
    assert mc.request_key("POST", "/api/rahaza/payroll-attendance-rules/preview") == "mod.hr_payroll_rules.view"
    assert mc.request_key("POST", "/api/rahaza/payroll-attendance-rules/umum/impact-preview") == "mod.hr_payroll_rules.view"
    assert mc.request_key("POST", "/api/rahaza/payroll-attendance-rules/groups") == "mod.hr_payroll_rules.edit"
