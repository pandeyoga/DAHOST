"""Insentif & bonus Marketing — hitung draf per bulan Marketing (keputusan pengguna 7 Des 2026): omzet setelah retur,
target toko, penerima PIC/bagi, baris kreator per jendela, koreksi 2 bulan sesudah disetujui."""
import asyncio
import os
from datetime import date

import pytest
from fastapi import HTTPException

os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")

from core.insentif_marketing import batch as B  # noqa: E402
from tests.unit._fake_mongo import FakeDB  # noqa: E402

USER = {"id": "u-hitung", "name": "Penghitung Uji"}
T = [{"capaian_min_pct": 100, "nominal": 1_000_000}, {"capaian_min_pct": 120, "nominal": 1_500_000}]


def run(c):
    return asyncio.run(c)


def _skema(**kw):
    s = {"id": "s1", "nama": "Bonus toko uji", "aktif": True, "berlaku_mulai": "2026-11", "berlaku_sampai": None,
         "toko_ids": [], "penerima": {"cara": "pic", "bagi": []}, "periode_bulan": 1, "pph21": "masuk_gaji",
         "pencairan": {}, "komponen": {
             "bonus_target": {"aktif": True, "dasar": "omzet", "nominal": 0, "tingkat": T},
             "persen_omzet": {"aktif": True, "persen": 1, "capaian_min_pct": 0},
             "per_pcs": {"aktif": False, "rp_per_pcs": 0}}}
    s.update(kw)
    return s


def _daily(aid, tgl, revenue, returned=0.0):
    return {"id": f"sd-{aid}-{tgl}-{revenue}-{returned}", "account_id": aid, "date": tgl, "revenue_type": "total",
            "metrics": {"revenue": revenue, "revenue_product": revenue, "orders": 100, "units": 120, "buyers": 90},
            "fulfillment": {"returned_revenue_product": returned, "returned_value": returned},
            "revenue_basis": "produk_setelah_diskon", "source": "orders_auto", "updated_at": f"{tgl}T00:00:00"}


@pytest.fixture
def db():
    d = FakeDB()
    d.marketing_platform_accounts.docs = [
        {"id": "A1", "account_name": "Toko Uji", "platform": "shopee", "status": "active", "pic_user_id": "u-a"}]
    d.users.docs = [{"id": "u-a", "name": "Staf A", "employee_id": "e-a"},
                    {"id": "u-b", "name": "Staf B", "employee_id": "e-b"},
                    {"id": "u-c", "name": "Staf C"}]
    d.marketing_account_targets.docs = [{"id": "t1", "account_id": "A1", "year": 2026, "month": 11,
                                         "revenue_target": 100_000_000, "orders_target": 0}]
    d.marketing_sales_data.docs = [_daily("A1", "2026-11-10", 120_000_000, returned=10_000_000)]
    d[B.SKEMA].docs = [_skema()]
    return d


def test_baris_toko_omzet_setelah_retur(db):
    b = run(B.hitung_draf(db, "2026-11", USER, hari_ini=date(2026, 12, 7)))
    assert b["status"] == "draf" and b["nomor"] == "INS-2026-11" and (b["dari"], b["sampai"]) == ("2026-11-01", "2026-11-30")
    toko = [r for r in b["baris"] if r["jenis"] == "toko"]
    assert len(toko) == 1
    r = toko[0]
    assert r["nominal"] == 2_100_000 and r["penerima_id"] == "u-a" and r["penerima_nama"] == "Staf A"
    assert r["employee_id"] == "e-a" and r["pph21_mode"] == "masuk_gaji" and r["penerima_jenis"] == "staf"
    assert r["dasar"]["omzet_setelah_retur"] == 110_000_000 and r["dasar"]["capaian_omzet_pct"] == 110.0
    assert b["total"] == 2_100_000 and b["dihitung_oleh"] == "u-hitung"
    assert b["skema_snap"]["s1"]["nama"] == "Bonus toko uji"


def test_hitung_ulang_draf_tetap_satu_batch(db):
    b1 = run(B.hitung_draf(db, "2026-11", USER, hari_ini=date(2026, 12, 7)))
    b2 = run(B.hitung_draf(db, "2026-11", USER, hari_ini=date(2026, 12, 8)))
    assert b1["id"] == b2["id"] and len(db[B.BATCH].docs) == 1


def test_bulan_berjalan_ditolak(db):
    with pytest.raises(HTTPException) as e:
        run(B.hitung_draf(db, "2026-12", USER, hari_ini=date(2026, 12, 7)))
    assert e.value.status_code == 409


def test_sudah_disetujui_ditolak(db):
    run(B.hitung_draf(db, "2026-11", USER, hari_ini=date(2026, 12, 7)))
    db[B.BATCH].docs[0]["status"] = "disetujui"
    with pytest.raises(HTTPException) as e:
        run(B.hitung_draf(db, "2026-11", USER, hari_ini=date(2026, 12, 7)))
    assert e.value.status_code == 409


def test_skema_belum_berlaku_tidak_dihitung(db):
    db[B.SKEMA].docs = [_skema(berlaku_mulai="2026-12")]
    b = run(B.hitung_draf(db, "2026-11", USER, hari_ini=date(2026, 12, 7)))
    assert b["baris"] == [] and b["total"] == 0


def test_bagi_dua_staf(db):
    db[B.SKEMA].docs = [_skema(penerima={"cara": "bagi", "bagi": [{"user_id": "u-a", "persen": 60},
                                                                  {"user_id": "u-b", "persen": 40}]})]
    b = run(B.hitung_draf(db, "2026-11", USER, hari_ini=date(2026, 12, 7)))
    assert sorted((r["penerima_id"], r["nominal"], r["persen_bagi"]) for r in b["baris"]) == [
        ("u-a", 1_260_000, 60), ("u-b", 840_000, 40)]


def test_koreksi_ke_penerima_lama(db):   # Review Focus 2
    run(B.hitung_draf(db, "2026-11", USER, hari_ini=date(2026, 12, 7)))
    db[B.BATCH].docs[0]["status"] = "disetujui"
    db.marketing_platform_accounts.docs[0]["pic_user_id"] = "u-b"           # PIC berganti sesudah disetujui
    db.marketing_sales_data.docs.append(_daily("A1", "2026-11-20", 0.0, returned=10_000_000))   # retur terlambat
    b = run(B.hitung_draf(db, "2026-12", USER, hari_ini=date(2027, 1, 5)))
    kor = [r for r in b["baris"] if r["jenis"] == "koreksi"]
    assert [(r["penerima_id"], r["nominal"], r["koreksi_dari"]) for r in kor] == [("u-a", -100_000, "2026-11")]
    assert b["total"] == -100_000


def test_koreksi_tidak_ganda(db):
    run(B.hitung_draf(db, "2026-11", USER, hari_ini=date(2026, 12, 7)))
    db[B.BATCH].docs[0]["status"] = "disetujui"
    db.marketing_sales_data.docs.append(_daily("A1", "2026-11-20", 0.0, returned=10_000_000))
    run(B.hitung_draf(db, "2026-12", USER, hari_ini=date(2027, 1, 5)))
    next(d for d in db[B.BATCH].docs if d["periode"] == "2026-12")["status"] = "disetujui"
    b = run(B.hitung_draf(db, "2027-01", USER, hari_ini=date(2027, 2, 5)))
    assert [r for r in b["baris"] if r["jenis"] == "koreksi"] == []


def test_tanpa_perubahan_tanpa_koreksi(db):
    run(B.hitung_draf(db, "2026-11", USER, hari_ini=date(2026, 12, 7)))
    db[B.BATCH].docs[0]["status"] = "disetujui"
    b = run(B.hitung_draf(db, "2026-12", USER, hari_ini=date(2027, 1, 5)))
    assert b["baris"] == []


def test_baris_kreator(db):
    db[B.SKEMA].docs = []
    db.marketing_kol_creators.docs = [{"id": "k1", "name": "Kreator Uji", "creator_type": "kontrak", "incentive": {
        "mode": "per_pcs", "rate_per_pcs": 1000, "period_months": 3, "period_start": "2026-09-01"}}]
    db.marketing_creator_incentive_entries.docs = [{"id": "e1", "creator_id": "k1", "date": "2026-10-10", "pcs": 10}]
    b = run(B.hitung_draf(db, "2026-11", USER, hari_ini=date(2026, 12, 7)))
    assert [(r["jenis"], r["penerima_id"], r["nominal"], r["pph21_mode"], r["jendela"]["start"]) for r in b["baris"]] == [
        ("kreator", "k1", 10_000, "luar_erp", "2026-09-01")]
    assert b["baris"][0]["penerima_jenis"] == "kreator"


def test_peringatan_pic_kosong_dan_belum_terhubung(db):   # Review Focus 5
    db.marketing_platform_accounts.docs.append(
        {"id": "A2", "account_name": "Toko Dua", "platform": "tiktok", "status": "active", "pic_user_id": "u-c"})
    db.marketing_platform_accounts.docs.append(
        {"id": "A3", "account_name": "Toko Tiga", "platform": "tiktok", "status": "active"})
    db.marketing_sales_data.docs += [_daily("A2", "2026-11-11", 10_000_000), _daily("A3", "2026-11-12", 10_000_000)]
    b = run(B.hitung_draf(db, "2026-11", USER, hari_ini=date(2026, 12, 7)))
    teks = " ".join(b["peringatan"])
    assert "Staf C" in teks and "Toko Tiga" in teks
    assert {r["toko_id"] for r in b["baris"]} == {"A1", "A2"}


def test_koreksi_tidak_ganda_bila_bulan_sebelumnya_masih_draf(db):
    """Tinjauan akhir: Feb masih draf memuat koreksi Jan; Mar dihitung → koreksi Jan tidak ditambah lagi."""
    run(B.hitung_draf(db, "2026-11", USER, hari_ini=date(2026, 12, 7)))
    db[B.BATCH].docs[0]["status"] = "disetujui"
    db.marketing_sales_data.docs.append(_daily("A1", "2026-11-20", 0.0, returned=10_000_000))
    run(B.hitung_draf(db, "2026-12", USER, hari_ini=date(2027, 1, 5)))       # draf, memuat koreksi Nov
    b = run(B.hitung_draf(db, "2027-01", USER, hari_ini=date(2027, 2, 5)))
    assert [r for r in b["baris"] if r["jenis"] == "koreksi"] == []


def test_versi_hitung_berganti_tiap_hitung(db):
    a = run(B.hitung_draf(db, "2026-11", USER, hari_ini=date(2026, 12, 7)))["versi_hitung"]
    b = run(B.hitung_draf(db, "2026-11", USER, hari_ini=date(2026, 12, 7)))["versi_hitung"]
    assert a and b and a != b
