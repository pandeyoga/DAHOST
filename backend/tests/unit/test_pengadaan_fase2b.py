"""Uji unit HERMETIK — Pengadaan Fase 2b (owner 13 Des 2026).

* Barang baru dari Pengadaan wajib lengkap (spek, satuan stok, satuan beli + isi; kain: warna, lebar, gramasi);
  kode otomatis; barang serupa ditolak.
* Satuan beli pemasok (roll/pack) ditambahkan ke master dan jadi bawaan PR/PO.
* Jenis PR baru: Bahan / Bahan pembantu wajib barang master; Aset = baris aset berkategori → PO → penerimaan.
Jalankan:  cd backend && python -m pytest tests/unit/test_pengadaan_fase2b.py -q
"""
import asyncio
import os
import sys
from types import SimpleNamespace

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)
os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "uji")

from fastapi import HTTPException  # noqa: E402

from _fake_mongo import FakeDB  # noqa: E402

PROC = {"id": "u-pr", "name": "Pengadaan Uji", "email": "pr@x", "role": "admin_pengadaan"}
UNITS = ["cm", "m", "pcs", "roll", "pack", "kg", "yard"]


def run(coro):
    return asyncio.run(coro)


class Req:
    def __init__(self, body=None):
        self._body = body or {}
        self.state = SimpleNamespace()
        self.headers = {}

    async def json(self):
        return self._body


async def _nop(*a, **k):
    return None


# ── fungsi murni ──
def test_barang_baru_wajib_lengkap():
    from core.barang_baru import periksa_barang_baru
    _, g = periksa_barang_baru({"type": "accessory", "name": "Ka"}, UNITS)
    teks = " ".join(g)
    assert "Nama barang" in teks and "Spesifikasi" in teks and "kategori" in teks and "jenis/kelompok" in teks
    bersih, g = periksa_barang_baru({"type": "accessory", "category": "ACC", "sub_category": "Karet", "name": "Karet sepul",
                                     "spesifikasi": "lebar 2 cm", "unit": "cm", "satuan_beli": "roll",
                                     "isi_satuan_beli": 2240}, UNITS)
    assert g == [] and bersih["sub_category"] == "karet" and bersih["isi_satuan_beli"] == 2240
    _, g = periksa_barang_baru({"type": "fabric", "category": "F", "sub_category": "rayon", "name": "Rayon twill",
                                "spesifikasi": "twill", "unit": "yard", "satuan_beli": "roll"}, UNITS)
    teks = " ".join(g)
    assert "Warna kain" in teks and "Lebar" in teks and "Gramasi" in teks and "Isi 1 roll" in teks


def test_kode_otomatis_dan_satuan_beli():
    from core.barang_baru import awalan_kode, kode_berikut, tambah_satuan_beli
    assert awalan_kode("accessory", "karet") == "A-KAR-"
    assert kode_berikut("A-KAR-", ["A-KAR-0001", "A-KAR-0007", "A-KANC-0009"]) == "A-KAR-0008"
    rows, err = tambah_satuan_beli([{"code": "cm", "factor": 1, "is_base": True}], "cm", "roll", 2240)
    assert err == "" and [r["code"] for r in rows] == ["cm", "roll"] and rows[1]["is_purchase_default"] is True
    _, err = tambah_satuan_beli(rows, "cm", "roll", 3000)
    assert "sudah ada" in err
    _, err = tambah_satuan_beli(rows, "cm", "cm", 1)
    assert "satuan stok" in err


# ── endpoint barang baru ──
def _env(monkeypatch, db):
    import routes.dewi_procurement as dp
    import auth

    async def me(_r):
        return PROC
    monkeypatch.setattr(dp, "require_auth", me)
    monkeypatch.setattr(dp, "get_db", lambda: db)
    monkeypatch.setattr(auth, "log_activity", _nop)
    return dp


def test_buat_barang_baru_dari_pengadaan(monkeypatch):
    db = FakeDB()
    db.rahaza_material_categories.docs.append({"id": "cat-acc", "code": "ACCESSORY", "name": "Aksesoris"})
    db.rahaza_materials.docs.append({"id": "m0", "code": "A-KAR-0001", "name": "Karet lama", "type": "accessory",
                                     "active": True})
    dp = _env(monkeypatch, db)
    body = {"type": "accessory", "category": "cat-acc", "sub_category": "karet", "name": "Karet sepul 2 cm",
            "spesifikasi": "lebar 2 cm, putih", "unit": "cm", "satuan_beli": "roll", "isi_satuan_beli": 2240}
    out = run(dp.buat_barang_baru(Req(body)))
    assert out["code"] == "A-KAR-0002" and out["category_name"] == "Aksesoris" and out["dibuat_dari"] == "pengadaan"
    beli = [u for u in out["uoms"] if u.get("is_purchase_default")]
    assert beli and beli[0]["code"] == "roll" and float(beli[0]["factor"]) == 2240
    with pytest.raises(HTTPException) as e:                                   # nama sama → pilih yang ada
        run(dp.buat_barang_baru(Req(body)))
    assert e.value.status_code == 409 and "A-KAR-0002" in e.value.detail
    with pytest.raises(HTTPException) as e:                                   # belum lengkap
        run(dp.buat_barang_baru(Req({**body, "name": "Karet lain", "spesifikasi": ""})))
    assert e.value.status_code == 400 and "Spesifikasi" in e.value.detail


def test_tambah_satuan_beli_ke_barang(monkeypatch):
    db = FakeDB()
    db.rahaza_materials.docs.append({"id": "m1", "code": "A-KAR-0001", "name": "Karet sepul", "type": "accessory",
                                     "unit": "cm", "active": True, "uoms": [{"code": "cm", "factor": 1, "is_base": True}]})
    dp = _env(monkeypatch, db)
    out = run(dp.tambah_satuan_beli(Req({"material_id": "m1", "code": "roll", "factor": 2240})))
    assert out["purchase_unit"] == "roll" and out["base_unit"] == "cm"
    mat = db.rahaza_materials.docs[0]
    assert mat["purchase_uom"] == "roll" and any(u["code"] == "roll" and u.get("is_purchase_default") for u in mat["uoms"])
    with pytest.raises(HTTPException) as e:
        run(dp.tambah_satuan_beli(Req({"material_id": "m1", "code": "roll", "factor": 1000})))
    assert e.value.status_code == 409


# ── jenis PR ──
def test_pr_bahan_wajib_barang_master_dan_baris_aset(monkeypatch):
    import routes.dewi_procurement as dp
    db = FakeDB()
    with pytest.raises(HTTPException) as e:
        run(dp._norm_pr_items(db, [{"name": "Gunting kain", "qty": 1}], wajib_master=True))
    assert e.value.status_code == 400 and "Barang baru" in e.value.detail
    with pytest.raises(HTTPException) as e:
        run(dp._norm_pr_items(db, [{"name": "Mesin jahit", "qty": 1, "item_type": "asset"}]))
    assert "kategori aset" in e.value.detail
    [it] = run(dp._norm_pr_items(db, [{"name": "Mesin jahit", "qty": 2, "item_type": "asset",
                                       "asset_category": "mesin", "estimated_price": 3_500_000}]))
    assert (it["item_type"], it["asset_category"], it["material_id"]) == ("asset", "mesin", None)
    assert [t["value"] for t in dp.PROCUREMENT_REQUEST_TYPES if not t.get("lama")] == ["bahan", "bahan_pembantu", "asset", "service"]   # Fase 4: Jasa aktif lagi


def test_baris_aset_ikut_ke_po():
    from routes.rahaza_po import _norm_po_items
    db = FakeDB()
    [it] = run(_norm_po_items(db, [{"description": "Mesin jahit", "item_type": "asset", "asset_category": "mesin",
                                    "uom": "unit", "qty_input": 2, "unit_cost_input": 3_500_000}]))
    assert it["item_type"] == "asset" and it["asset_category"] == "mesin" and it["material_id"] is None
