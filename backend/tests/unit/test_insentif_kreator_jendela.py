"""Insentif kreator di modul Insentif & bonus Marketing: kreator dibayar per jendela periodenya (keputusan pemilik
23 Agu 2026), masuk batch bulan Marketing tempat jendelanya berakhir; entri pcs jendela yang sudah disetujui terkunci."""
import asyncio
import os
from datetime import date

import pytest
from fastapi import HTTPException

os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")

from core.insentif_marketing import kunci  # noqa: E402
from routes import marketing_kol_incentive as ki  # noqa: E402
from tests.unit._fake_mongo import FakeDB  # noqa: E402

USER = {"id": "u-mkt", "name": "Staf Uji"}
KREATOR = {"id": "k1", "name": "Kreator Uji", "creator_type": "kontrak",
           "incentive": {"mode": "per_pcs", "rate_per_pcs": 1000, "period_months": 3, "period_start": "2026-09-01"}}


class _Req:
    def __init__(self):
        self.state = type("S", (), {"user": USER})()


@pytest.fixture
def db(monkeypatch):
    d = FakeDB()

    async def gate(request, *a, **k):
        return USER

    async def noop(*a, **k):
        return None

    monkeypatch.setattr(ki, "get_db", lambda: d)
    monkeypatch.setattr(ki, "require_auth", gate)
    monkeypatch.setattr(ki, "log_activity", noop)
    asyncio.run(d[ki.CREATORS].insert_one(dict(KREATOR)))
    return d


def test_jendela_berakhir_dalam_bulan():
    cfg = ki._norm_cfg(KREATOR["incentive"])
    assert ki.jendela_berakhir_dalam(cfg, date(2026, 11, 1), date(2026, 11, 30)) == [
        {"start": "2026-09-01", "end": "2026-12-01", "period_months": 3, "period_index": 0}]
    assert ki.jendela_berakhir_dalam(cfg, date(2026, 12, 1), date(2026, 12, 31)) == []
    assert ki.jendela_berakhir_dalam(cfg, date(2027, 2, 1), date(2027, 2, 28))[0]["start"] == "2026-12-01"


def test_jendela_mulai_tengah_bulan():
    cfg = ki._norm_cfg({"mode": "per_pcs", "period_months": 1, "period_start": "2026-09-15"})
    w = ki.jendela_berakhir_dalam(cfg, date(2026, 11, 1), date(2026, 11, 30))
    assert [(x["start"], x["end"]) for x in w] == [("2026-10-15", "2026-11-15")]


def test_jendela_sebelum_mulai_tidak_ada():
    cfg = ki._norm_cfg(KREATOR["incentive"])
    assert ki.jendela_berakhir_dalam(cfg, date(2026, 8, 1), date(2026, 8, 31)) == []


def test_summary_jendela_lewat(db):
    asyncio.run(db[ki.ENTRIES].insert_one({"id": "e1", "creator_id": "k1", "date": "2026-10-10", "pcs": 10}))
    asyncio.run(db[ki.ENTRIES].insert_one({"id": "e2", "creator_id": "k1", "date": "2026-12-02", "pcs": 5}))
    s = asyncio.run(ki._summary(db, dict(KREATOR), jendela={"start": "2026-09-01", "end": "2026-12-01",
                                                           "period_months": 3, "period_index": 0}))
    assert s["pcs_sold"] == 10 and s["per_pcs_amount"] == 10_000
    assert s["period"]["start"] == "2026-09-01"


def _setujui_jendela(db, status="disetujui"):
    asyncio.run(db[kunci.BATCH].insert_one({"id": "b1", "periode": "2026-11", "status": status, "baris": [
        {"id": "r1", "jenis": "kreator", "kreator_id": "k1", "jendela": {"start": "2026-09-01", "end": "2026-12-01"}}]}))


def test_jendela_terkunci(db):
    _setujui_jendela(db)
    assert asyncio.run(kunci.jendela_terkunci(db, "k1", "2026-10-15")) is True
    assert asyncio.run(kunci.jendela_terkunci(db, "k1", "2026-12-01")) is False
    assert asyncio.run(kunci.jendela_terkunci(db, "k2", "2026-10-15")) is False


def test_draf_tidak_mengunci(db):
    _setujui_jendela(db, status="draf")
    assert asyncio.run(kunci.jendela_terkunci(db, "k1", "2026-10-15")) is False


def test_tambah_entri_jendela_disetujui_ditolak(db):
    _setujui_jendela(db)
    with pytest.raises(HTTPException) as e:
        asyncio.run(ki.add_entry("k1", ki.EntryIn(date="2026-10-15", pcs=3), _Req()))
    assert e.value.status_code == 409
    r = asyncio.run(ki.add_entry("k1", ki.EntryIn(date="2026-12-02", pcs=3), _Req()))
    assert r["ok"] is True


def test_hapus_entri_jendela_disetujui_ditolak(db):
    asyncio.run(db[ki.ENTRIES].insert_one({"id": "e1", "creator_id": "k1", "date": "2026-10-10", "pcs": 10}))
    _setujui_jendela(db)
    with pytest.raises(HTTPException) as e:
        asyncio.run(ki.del_entry("k1", "e1", _Req()))
    assert e.value.status_code == 409
    assert asyncio.run(db[ki.ENTRIES].count_documents({"id": "e1"})) == 1


# ── tinjauan akhir (7 Des): tombol "Tutup periode" / ubah tanggal mulai tidak boleh menghilangkan pcs yang belum dibayar ──
def test_tutup_periode_ditolak_bila_pcs_belum_disetujui(db):
    asyncio.run(db[ki.ENTRIES].insert_one({"id": "e1", "creator_id": "k1", "date": "2026-10-10", "pcs": 10}))
    with pytest.raises(HTTPException) as e:
        asyncio.run(ki.close_period("k1", _Req()))
    assert e.value.status_code == 409 and "10 pcs" in e.value.detail


def test_tutup_periode_boleh_bila_pcs_sudah_disetujui(db, monkeypatch):
    asyncio.run(db[ki.ENTRIES].insert_one({"id": "e1", "creator_id": "k1", "date": "2026-10-10", "pcs": 10}))
    _setujui_jendela(db)
    monkeypatch.setattr(ki, "today_wib", lambda: date(2026, 12, 7))
    r = asyncio.run(ki.close_period("k1", _Req()))
    assert r["ok"] is True


def test_ubah_tanggal_mulai_tumpang_tindih_ditolak(db):
    _setujui_jendela(db)
    body = ki.IncentiveCfgIn(mode="per_pcs", rate_per_pcs=1000, period_months=3, period_start="2026-10-01")
    with pytest.raises(HTTPException) as e:
        asyncio.run(ki.set_incentive("k1", body, _Req()))
    assert e.value.status_code == 409
    ok = ki.IncentiveCfgIn(mode="per_pcs", rate_per_pcs=1000, period_months=3, period_start="2026-12-01")
    assert asyncio.run(ki.set_incentive("k1", ok, _Req()))["ok"] is True
