"""Periode gaji 26–25 (owner 30 Nov 2026: cut-off absen tgl 26 s/d 25; gaji Nov = absen 26 Okt–25 Nov)."""
import asyncio
import os
import sys
from datetime import date

import pytest
from fastapi import HTTPException

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)
os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")

from _fake_mongo import FakeDB, FakeRequest  # noqa: E402

import routes.rahaza_payroll_settings as ps  # noqa: E402
from core import workdays as wd  # noqa: E402

run = asyncio.run


def test_periode_gaji_dan_bulan_gaji():
    assert wd.periode_gaji("2026-11", 25) == ("2026-10-26", "2026-11-25")
    assert wd.periode_gaji("2026-01", 25) == ("2025-12-26", "2026-01-25")
    assert wd.periode_gaji("2027-03", 28) == ("2027-02-28", "2027-03-28")   # Februari 28 hari: mulai dijepit
    assert wd.bulan_gaji_dari(date(2026, 11, 25)) == "2026-11"
    assert wd.bulan_gaji_dari(date(2026, 11, 26)) == "2026-12"
    assert wd.bulan_gaji_dari(date(2026, 12, 26)) == "2027-01"


def test_hari_cutoff_dari_pengaturan():
    db = FakeDB()
    assert run(wd.hari_cutoff(db)) == 25
    db.rahaza_payroll_settings.docs = [{"key": "work_calendar", "work_days_per_week": 6, "hari_cutoff": 20}]
    assert run(wd.hari_cutoff(db)) == 20


def _hr(monkeypatch, db):
    async def _req(request):
        return {"id": "u-hr", "name": "HR", "role": "hr"}
    monkeypatch.setattr(ps, "_require_hr", _req)
    monkeypatch.setattr(ps, "get_db", lambda: db)

    async def _log(*a, **k):
        return None
    monkeypatch.setattr(ps, "log_activity", _log)


def test_simpan_cutoff_dan_validasi(monkeypatch):
    db = FakeDB()
    _hr(monkeypatch, db)
    out = run(ps.set_work_calendar(FakeRequest({"work_days_per_week": 6, "hari_cutoff": 20})))
    assert out["settings"]["hari_cutoff"] == 20
    out = run(ps.set_work_calendar(FakeRequest({"work_days_per_week": 5})))       # tanpa isian → tetap 20
    assert out["settings"]["hari_cutoff"] == 20 and out["settings"]["work_days_per_week"] == 5
    with pytest.raises(HTTPException):
        run(ps.set_work_calendar(FakeRequest({"hari_cutoff": 31})))


def test_bawaan_cutoff_25_di_pengaturan(monkeypatch):
    db = FakeDB()
    _hr(monkeypatch, db)
    assert run(ps.get_work_calendar_settings(db))["hari_cutoff"] == 25
