"""Setelan bulan Marketing (keputusan pengguna 7 Des 2026): baca untuk semua, ubah = centang Target & Anggaran · Ubah,
hanya untuk bulan sesudah bulan Marketing berjalan."""
import asyncio
import os
from datetime import date

import pytest
from fastapi import HTTPException

os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")

from core import bulan_marketing as bm  # noqa: E402
from data import module_catalog as mc  # noqa: E402
from routes import marketing_settings as ms  # noqa: E402
from tests.unit._fake_mongo import FakeDB  # noqa: E402

PATH = "/api/marketing/settings/bulan"
USER = {"id": "u-mkt", "name": "Staf Uji", "role": "spv_marketing"}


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
    monkeypatch.setattr(ms, "_hari_ini", lambda: date(2026, 12, 7))
    return d


def test_get_bawaan_kalender(db):
    r = asyncio.run(ms.baca_bulan(_Req()))
    assert r["versi"] == [{"berlaku_mulai": "2000-01", "hari_mulai": 1}]
    assert r["sekarang"] == {"periode": "2026-12", "dari": "2026-12-01", "sampai": "2026-12-31",
                             "label": "1 Des – 31 Des 2026"}
    assert r["riwayat"] == []


@pytest.mark.parametrize("bulan", ["2026-12", "2026-11"])
def test_put_bulan_berjalan_atau_lewat_ditolak(db, bulan):
    with pytest.raises(HTTPException) as e:
        asyncio.run(ms.ubah_bulan(ms.UbahBulan(hari_mulai=26, berlaku_mulai=bulan), _Req()))
    assert e.value.status_code == 409
    assert bm.hari_mulai(2027, 1) == 1


def test_put_nilai_salah_422(db):
    with pytest.raises(HTTPException) as e:
        asyncio.run(ms.ubah_bulan(ms.UbahBulan(hari_mulai=29, berlaku_mulai="2027-01"), _Req()))
    assert e.value.status_code == 422


def test_put_bulan_depan_tersimpan(db):
    r = asyncio.run(ms.ubah_bulan(ms.UbahBulan(hari_mulai=26, berlaku_mulai="2027-01"), _Req()))
    assert r["versi"] == [{"berlaku_mulai": "2000-01", "hari_mulai": 1}, {"berlaku_mulai": "2027-01", "hari_mulai": 26}]
    doc = asyncio.run(db[bm.KOLEKSI].find_one({"id": bm.ID_SETELAN}))
    assert doc["versi"][-1] == {"berlaku_mulai": "2027-01", "hari_mulai": 26}
    assert doc["riwayat"][-1]["oleh_nama"] == "Staf Uji" and doc["riwayat"][-1]["hari_mulai"] == 26
    assert bm.rentang(2026, 12) == ("2026-12-01", "2026-12-31")
    assert bm.rentang(2027, 1) == ("2027-01-01", "2027-01-25")
    assert bm.rentang(2027, 2) == ("2027-01-26", "2027-02-25")


def test_put_ganti_versi_bulan_sama(db):
    asyncio.run(ms.ubah_bulan(ms.UbahBulan(hari_mulai=26, berlaku_mulai="2027-01"), _Req()))
    r = asyncio.run(ms.ubah_bulan(ms.UbahBulan(hari_mulai=1, berlaku_mulai="2027-01"), _Req()))
    assert r["versi"] == [{"berlaku_mulai": "2000-01", "hari_mulai": 1}, {"berlaku_mulai": "2027-01", "hari_mulai": 1}]


def test_izin_baca_semua_ubah_centang_target():
    assert mc.is_self_service("GET", PATH)
    mod, act = mc.resolve("PUT", PATH)
    assert (mod["id"], act) == ("mkt_targets", "edit")


def test_layar_sama_di_portal_manajemen():
    """Target & Anggaran juga dibuka dari Portal Manajemen (Siklus Marketing): centang Ubah di sana ikut berlaku."""
    assert "mgmt_marketing_cycle" in [m["id"] for m in mc.modul_setara("PUT", PATH, otomatis=False)]
