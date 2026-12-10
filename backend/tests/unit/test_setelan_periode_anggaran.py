"""Setelan periode anggaran Marketing (keputusan pemilik 10 Des 2026): baca untuk semua, ubah = centang
Periode Marketing · Ubah, berlaku semua toko, mulai Desember 2026; rencana anggaran hanya di awal periode."""
import asyncio
import os
from datetime import date

import pytest
from fastapi import HTTPException

os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")

from data import module_catalog as mc  # noqa: E402
from routes import marketing_budget as mb  # noqa: E402
from routes import marketing_settings as ms  # noqa: E402
from tests.unit._fake_mongo import FakeDB  # noqa: E402

USER = {"id": "u-spv", "name": "SPV Uji", "role": "spv_marketing"}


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

    monkeypatch.setattr(ms, "get_db", lambda: d)
    monkeypatch.setattr(ms, "require_auth", gate)
    monkeypatch.setattr(ms, "log_activity", noop)
    monkeypatch.setattr(ms, "_hari_ini", lambda: date(2026, 12, 10))
    return d


def _ubah(rows, bulan="2026-12"):
    return ms.UbahPeriode(bulan=bulan, periode=[ms.BarisPeriode(dari=a, sampai=b) for a, b in rows])


def test_get_bawaan_desember(db):
    r = asyncio.run(ms.baca_periode(_Req(), bulan="2026-12"))
    assert r["sumber"] == "bawaan" and r["boleh_diatur"]
    assert [(p["dari"], p["sampai"]) for p in r["periode"]] == [
        ("2026-12-01", "2026-12-07"), ("2026-12-08", "2026-12-14"), ("2026-12-15", "2026-12-21"),
        ("2026-12-22", "2026-12-31")]
    assert r["periode"][3]["hari"] == 10 and r["berjalan"]["dari"] == "2026-12-08"
    assert r["bawaan"][0] == {"dari": "2026-12-01", "sampai": "2026-12-07"}
    lama = asyncio.run(ms.baca_periode(_Req(), bulan="2026-11"))
    assert lama["sumber"] == "lama" and not lama["boleh_diatur"] and lama["berjalan"] is None


def test_put_simpan_riwayat_dan_celah(db):
    r = asyncio.run(ms.ubah_periode(_ubah([("2026-12-01", "2026-12-07"), ("2026-12-08", "2026-12-14"),
                                           ("2026-12-15", "2026-12-27")]), _Req()))
    assert r["sumber"] == "diatur" and len(r["periode"]) == 3
    assert r["celah"] == [{"dari": "2026-12-28", "sampai": "2026-12-31", "label": "28 Des – 31 Des 2026"}]
    assert r["riwayat"][-1]["oleh_nama"] == "SPV Uji"
    doc = db.marketing_settings.docs[0]
    assert doc["id"] == "periode:2026-12" and doc["periode"][2] == {"dari": "2026-12-15", "sampai": "2026-12-27"}


@pytest.mark.parametrize("rows, bulan, kode", [
    ([("2026-11-01", "2026-11-07")], "2026-11", 409),                        # bulan lama: minggu Senin
    ([("2026-12-01", "2026-12-10"), ("2026-12-09", "2026-12-20")], "2026-12", 422),   # tumpang tindih
])
def test_put_ditolak(db, rows, bulan, kode):
    with pytest.raises(HTTPException) as e:
        asyncio.run(ms.ubah_periode(_ubah(rows, bulan), _Req()))
    assert e.value.status_code == kode


def test_put_bulan_ditutup_ditolak(db):
    db.marketing_period_locks.docs.append({"account_id": "A", "period": "2026-12", "locked": True})
    with pytest.raises(HTTPException) as e:
        asyncio.run(ms.ubah_periode(_ubah([("2026-12-01", "2026-12-31")]), _Req()))
    assert e.value.status_code == 409 and "ditutup" in e.value.detail


def test_rencana_anggaran_hanya_di_awal_periode(db):
    asyncio.run(mb._cek_awal_periode(db, "2026-12-08"))                    # awal periode bawaan
    asyncio.run(mb._cek_awal_periode(db, "2026-12"))                       # bulanan selalu boleh
    with pytest.raises(HTTPException) as e:
        asyncio.run(mb._cek_awal_periode(db, "2026-12-07"))                # Senin lama, belum ada data
    assert e.value.status_code == 422 and "8 Des – 14 Des 2026" in e.value.detail
    db.marketing_budgets.docs.append({"account_id": "A", "period": "2026-12-07"})
    asyncio.run(mb._cek_awal_periode(db, "2026-12-07"))                    # kunci lama berisi data tetap bisa
    assert asyncio.run(mb._hari_periode(db, "2026-12-22")) == 10


def test_centang_dan_baca_swalayan():
    assert mc.resolve("PUT", "/api/marketing/settings/periode")[0]["id"] == "mkt_periode"
    assert mc.resolve("PUT", "/api/marketing/settings/periode")[1] == "edit"
    for path in ("/api/marketing/settings/periode", "/api/marketing/settings/periode/sekitar",
                 "/api/marketing/settings/periode/selesai"):
        assert mc.is_self_service("GET", path)
    assert "marketing-periode" in mc.MODULE_BY_ID["mkt_periode"]["menus"]
