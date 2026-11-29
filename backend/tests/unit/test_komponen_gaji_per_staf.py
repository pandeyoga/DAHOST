"""Komponen gaji per staf (30 Nov 2026) — nominal tunjangan per orang di Profil Gaji + bendera komponen.

Owner: komponen gaji (gaji pokok + tunjangan transport, makan, dll.) bisa DITAMBAH, nominal per staf; data yang sudah
ada dibiarkan. Perubahan nominal tanpa tanggal berlaku mulai awal periode gaji berikutnya (tanggal 26).
"""
import asyncio
import os
import sys
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)
os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "uji")

from _fake_mongo import FakeDB, FakeRequest  # noqa: E402

import routes.rahaza_payroll_allowances as allowances_mod  # noqa: E402
import routes.rahaza_payroll_profiles as profiles_mod  # noqa: E402
import routes.rahaza_payroll_shared as shared  # noqa: E402
from core.workdays import awal_periode_berikut  # noqa: E402

run = asyncio.run
EMP = {"id": "e1", "name": "Uji", "department": "Produksi"}


def _tpl(aid, amount, scope="employee", ids=("e1",), **kw):
    return {"allowance_id": aid, "name": kw.pop("name", "Tunjangan Transport"), "amount": amount,
            "calc_type": "fixed", "applicable_to": scope, "employee_ids": list(ids), "is_active": True, **kw}


def test_awal_periode_berikut_tanggal_26():
    assert awal_periode_berikut(date(2026, 11, 20)) == date(2026, 11, 26)
    assert awal_periode_berikut(date(2026, 11, 25)) == date(2026, 11, 26)
    assert awal_periode_berikut(date(2026, 11, 26)) == date(2026, 12, 26)
    assert awal_periode_berikut(date(2026, 11, 30)) == date(2026, 12, 26)
    assert awal_periode_berikut(date(2026, 12, 30)) == date(2027, 1, 26)


def test_nominal_per_staf_menimpa_template():
    db = FakeDB()
    db.da_payroll_allowances.docs = [_tpl("t1", 100_000)]
    prof = {"employee_id": "e1", "komponen": [
        {"allowance_id": "t1", "amount": 250_000, "berlaku_mulai": "2026-11-26"},
        {"allowance_id": "t1", "amount": 300_000, "berlaku_mulai": "2027-01-26"}]}
    out = run(shared._get_applicable_allowances(db, EMP, prof, date(2026, 12, 25)))
    assert [(a["allowance_id"], a["amount"]) for a in out] == [("t1", 250_000)]
    out = run(shared._get_applicable_allowances(db, EMP, prof, date(2027, 2, 25)))
    assert out[0]["amount"] == 300_000


def test_komponen_dari_profil_menambah_template_yang_belum_berlaku_untuk_staf():
    db = FakeDB()
    db.da_payroll_allowances.docs = [_tpl("t-makan", 10_000, ids=("e9",), name="Insentif Makan",
                                          calc_type="per_day_attendance")]
    prof = {"employee_id": "e1", "komponen": [{"allowance_id": "t-makan", "amount": 15_000,
                                                "berlaku_mulai": "2026-11-26"}]}
    out = run(shared._get_applicable_allowances(db, EMP, prof, date(2026, 12, 25)))
    assert [(a["allowance_id"], a["amount"], a["calc_type"]) for a in out] == [
        ("t-makan", 15_000, "per_day_attendance")]


def test_komponen_masa_depan_belum_berlaku():
    db = FakeDB()
    db.da_payroll_allowances.docs = [_tpl("t1", 100_000, ids=("e9",))]
    prof = {"employee_id": "e1", "komponen": [{"allowance_id": "t1", "amount": 250_000,
                                                "berlaku_mulai": "2026-12-26"}]}
    assert run(shared._get_applicable_allowances(db, EMP, prof, date(2026, 12, 25))) == []


def test_template_lama_tetap_berlaku():
    db = FakeDB()
    db.da_payroll_allowances.docs = [_tpl("t1", 112_300), _tpl("t2", 540_000, ids=("e2",)),
                                     _tpl("t3", 100_000, scope="all", ids=()),
                                     _tpl("t4", 50_000, scope="department", ids=(), department="Produksi"),
                                     _tpl("t5", 70_000, ids=("e1",), is_active=False)]
    out = run(shared._get_applicable_allowances(db, EMP))
    assert sorted((a["allowance_id"], a["amount"]) for a in out) == [("t1", 112_300), ("t3", 100_000),
                                                                      ("t4", 50_000)]


def test_simpan_komponen_tanpa_tanggal_mulai_tanggal_26():
    lama = [{"allowance_id": "t1", "amount": 100_000, "berlaku_mulai": "2026-10-26"}]
    out = profiles_mod._normalisasi_komponen(
        [{"allowance_id": "t1", "amount": "250000"}], lama, hari_ini=date(2026, 11, 30))
    assert out == [{"allowance_id": "t1", "amount": 100_000.0, "berlaku_mulai": "2026-10-26"},
                   {"allowance_id": "t1", "amount": 250_000.0, "berlaku_mulai": "2026-12-26"}]
    # tanggal sama → diganti, bukan dobel
    out2 = profiles_mod._normalisasi_komponen(
        [{"allowance_id": "t1", "amount": 275_000, "berlaku_mulai": "2026-12-26"}], out, hari_ini=date(2026, 11, 30))
    assert [(k["amount"], k["berlaku_mulai"]) for k in out2] == [(100_000.0, "2026-10-26"), (275_000.0, "2026-12-26")]


def test_normalisasi_komponen_menolak_nominal_minus():
    import pytest
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        profiles_mod._normalisasi_komponen([{"allowance_id": "t1", "amount": -5}], [], hari_ini=date(2026, 11, 30))
    with pytest.raises(HTTPException):
        profiles_mod._normalisasi_komponen([{"amount": 5}], [], hari_ini=date(2026, 11, 30))


def test_bendera_komponen_tersimpan(monkeypatch):
    db = FakeDB()
    monkeypatch.setattr(allowances_mod, "get_db", lambda: db)

    async def _hr(request):
        return {"id": "u-hr", "name": "HR"}
    monkeypatch.setattr(allowances_mod, "_require_hr", _hr)
    out = run(allowances_mod.create_allowance(FakeRequest({"name": "Tunjangan Jabatan", "amount": 100_000,
                                                           "ikut_gaji_harian": True, "bonus_kehadiran": False})))
    a = out["allowance"]
    assert a["ikut_gaji_harian"] is True and a["bonus_kehadiran"] is False
    run(allowances_mod.update_allowance(a["allowance_id"], FakeRequest({"bonus_kehadiran": 1})))
    assert db.da_payroll_allowances.docs[0]["bonus_kehadiran"] is True
