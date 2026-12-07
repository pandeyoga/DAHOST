"""Bulan Marketing berversi (keputusan pengguna 7 Des 2026: mulai tanggal 1, tanggal bisa diatur di pengaturan)."""
import asyncio

import pytest

from core import bulan_marketing as bm
from tests.unit._fake_mongo import FakeDB


def test_bawaan_kalender():
    assert bm.rentang(2026, 11) == ("2026-11-01", "2026-11-30")
    assert bm.rentang(2026, 2) == ("2026-02-01", "2026-02-28")
    assert bm.periode_dari("2026-11-27") == "2026-11"
    assert bm.periode_dari("2026-12-01") == "2026-12"
    assert bm.label(2026, 12) == "1 Des – 31 Des 2026"
    assert bm.jumlah_hari(2026, 12) == 31


def test_aturan_lama_26(bulan_26_25):
    assert bm.rentang(2026, 11) == ("2026-10-26", "2026-11-25")
    assert bm.periode_dari("2026-11-26") == "2026-12"


def test_transisi_26_ke_1():
    bm.atur_versi([{"berlaku_mulai": "2000-01", "hari_mulai": 26}, {"berlaku_mulai": "2026-12", "hari_mulai": 1}])
    assert bm.rentang(2026, 11) == ("2026-10-26", "2026-11-25")
    assert bm.rentang(2026, 12) == ("2026-11-26", "2026-12-31")
    assert bm.jumlah_hari(2026, 12) == 36
    assert bm.periode_dari("2026-11-27") == "2026-12"
    assert bm.rentang(2027, 1) == ("2027-01-01", "2027-01-31")


def test_transisi_1_ke_26():
    bm.atur_versi([{"berlaku_mulai": "2000-01", "hari_mulai": 1}, {"berlaku_mulai": "2027-03", "hari_mulai": 26}])
    assert bm.rentang(2027, 3) == ("2027-03-01", "2027-03-25")
    assert bm.rentang(2027, 4) == ("2027-03-26", "2027-04-25")
    assert bm.periode_dari("2027-03-26") == "2027-04"


def test_dinamai_bulan_akhir():
    bm.atur_versi([{"berlaku_mulai": "2000-01", "hari_mulai": 5}])
    assert bm.rentang(2026, 12) == ("2026-11-05", "2026-12-04")
    assert bm.label(2026, 12) == "5 Nov – 4 Des 2026"


@pytest.mark.parametrize("salah", [
    [],
    [{"berlaku_mulai": "2026-13", "hari_mulai": 1}],
    [{"berlaku_mulai": "2026-12", "hari_mulai": 29}],
    [{"berlaku_mulai": "2026-12", "hari_mulai": 0}],
    [{"berlaku_mulai": "2026-12", "hari_mulai": 1}, {"berlaku_mulai": "2026-12", "hari_mulai": 5}],
])
def test_versi_salah_ditolak(salah):
    with pytest.raises(ValueError):
        bm.normalisasi_versi(salah)


def test_versi_diurutkan():
    v = bm.normalisasi_versi([{"berlaku_mulai": "2027-03", "hari_mulai": 26}, {"berlaku_mulai": "2000-01", "hari_mulai": 1}])
    assert [x["berlaku_mulai"] for x in v] == ["2000-01", "2027-03"]


def test_muat_dari_db():
    db = FakeDB()
    asyncio.run(db[bm.KOLEKSI].insert_one({"id": bm.ID_SETELAN,
                                           "versi": [{"berlaku_mulai": "2000-01", "hari_mulai": 26}]}))
    asyncio.run(bm.muat(db))
    assert bm.hari_mulai(2026, 11) == 26
    assert bm.rentang(2026, 11) == ("2026-10-26", "2026-11-25")


def test_muat_tanpa_dokumen_kalender():
    bm.atur_versi([{"berlaku_mulai": "2000-01", "hari_mulai": 26}])
    asyncio.run(bm.muat(FakeDB()))
    assert bm.versi_aktif() == list(bm.VERSI_BAWAAN)


def test_muat_dokumen_rusak_kalender():
    db = FakeDB()
    asyncio.run(db[bm.KOLEKSI].insert_one({"id": bm.ID_SETELAN, "versi": [{"berlaku_mulai": "x", "hari_mulai": 99}]}))
    asyncio.run(bm.muat(db))
    assert bm.versi_aktif() == list(bm.VERSI_BAWAAN)


def test_segarkan_hanya_bila_basi():
    db = FakeDB()
    asyncio.run(db[bm.KOLEKSI].insert_one({"id": bm.ID_SETELAN,
                                           "versi": [{"berlaku_mulai": "2000-01", "hari_mulai": 26}]}))
    asyncio.run(bm.segarkan(db))              # baru saja diatur (fixture) → belum basi
    assert bm.hari_mulai(2026, 11) == 1
    asyncio.run(bm.segarkan(db, umur_maks=0))
    assert bm.hari_mulai(2026, 11) == 26
