"""Periode anggaran Marketing.

* 11 Nov 2026 (owner): minggu mulai hari Senin — tetap berlaku untuk bulan SEBELUM Desember 2026.
* 10 Des 2026 (pemilik): mulai Desember 2026 periode = tanggal bebas per bulan (Marketing › Periode Marketing),
  bawaan 1–7, 8–14, 15–21, 22–akhir bulan; berlaku untuk semua toko.
"""
import asyncio
from datetime import date

import pytest

from core import periode_anggaran as P
from routes.marketing_budget import period_bounds
from tests.unit._fake_mongo import FakeDB


def run(c):
    return asyncio.run(c)


def _rentang(daftar):
    return [(a.isoformat(), b.isoformat()) for a, b in daftar]


def test_bulan_lama_tetap_minggu_senin():
    assert P.pakai_minggu_senin("2026-11") and not P.pakai_minggu_senin("2026-12")
    assert _rentang(P.minggu_senin("2026-11")) == [
        ("2026-11-02", "2026-11-08"), ("2026-11-09", "2026-11-15"), ("2026-11-16", "2026-11-22"),
        ("2026-11-23", "2026-11-29"), ("2026-11-30", "2026-12-06")]
    assert period_bounds("2026-11-09", 7) == ("2026-11-09", "2026-11-15")


@pytest.mark.parametrize("bulan, akhir", [("2026-12", "2026-12-31"), ("2027-02", "2027-02-28"), ("2027-04", "2027-04-30")])
def test_bawaan_mengikuti_tanggal_bulan(bulan, akhir):
    assert _rentang(P.bawaan(bulan)) == [
        (f"{bulan}-01", f"{bulan}-07"), (f"{bulan}-08", f"{bulan}-14"), (f"{bulan}-15", f"{bulan}-21"),
        (f"{bulan}-22", akhir)]


def test_normalisasi_tanggal_bebas_urut_dan_celah():
    d = P.normalisasi("2026-12", [{"dari": "2026-12-22", "sampai": "2026-12-31"},
                                  {"dari": "2026-12-01", "sampai": "2026-12-10"}])
    assert _rentang(d) == [("2026-12-01", "2026-12-10"), ("2026-12-22", "2026-12-31")]
    assert _rentang(P.celah("2026-12", d)) == [("2026-12-11", "2026-12-21")]


@pytest.mark.parametrize("rows, kata", [
    ([{"dari": "2026-12-01", "sampai": "2026-12-10"}, {"dari": "2026-12-10", "sampai": "2026-12-20"}], "tumpang tindih"),
    ([{"dari": "2026-12-25", "sampai": "2027-01-03"}], "keluar dari bulan"),
    ([{"dari": "2026-12-10", "sampai": "2026-12-01"}], "tidak boleh sebelum"),
    ([{"dari": "2026-12-10", "sampai": ""}], "isi tanggal"),
    ([], "minimal satu"),
])
def test_normalisasi_menolak(rows, kata):
    with pytest.raises(ValueError) as e:
        P.normalisasi("2026-12", rows)
    assert kata in str(e.value)


def test_rentang_berjalan_dan_tetangga_dari_database():
    db = FakeDB()
    run(db.marketing_settings.insert_one({"id": "periode:2026-12", "periode": [
        {"dari": "2026-12-01", "sampai": "2026-12-07"}, {"dari": "2026-12-08", "sampai": "2026-12-14"},
        {"dari": "2026-12-15", "sampai": "2026-12-27"}, {"dari": "2026-12-28", "sampai": "2026-12-31"}]}))
    assert run(P.rentang(db, "2026-12-15")) == ("2026-12-15", "2026-12-27")
    assert run(P.jumlah_hari(db, "2026-12-15")) == 13
    assert run(P.rentang(db, "2026-12-07")) == ("2026-12-07", "2026-12-13")      # kunci lama → 7 hari
    assert run(P.rentang(db, "2026-12")) == ("2026-12-01", "2026-12-31")
    assert run(P.berjalan(db, "2026-12-20"))["dari"] == "2026-12-15"
    t = run(P.tetangga(db, "2026-12-01"))
    assert t["ini"]["dari"] == "2026-12-01"
    assert t["sebelum"]["dari"] == "2026-11-23"                     # 30 Nov–6 Des tumpang tindih → minggu sebelumnya
    assert run(P.tetangga(db, "2026-12-28"))["sesudah"]["dari"] == "2027-01-01"   # Januari bawaan
    assert run(P.memuat(db, "2026-11-01"))["dari"] == "2026-10-26"               # Senin lama melewati akhir bulan
    selesai = run(P.selesai_terakhir(db, date(2026, 12, 20), 3))
    assert [p["dari"] for p in selesai] == ["2026-12-08", "2026-12-01", "2026-11-30"]


def test_kunci_lama_yang_masih_punya_data():
    db = FakeDB()
    run(db.marketing_budgets.insert_one({"account_id": "A", "period": "2026-12-07"}))
    run(db.marketing_spend_entries.insert_one({"account_id": "A", "period": "2026-12-08"}))
    run(db.marketing_budgets.insert_one({"account_id": "A", "period": "2026-12"}))
    assert run(P.kunci_lama(db, "2026-12")) == ["2026-12-07"]
