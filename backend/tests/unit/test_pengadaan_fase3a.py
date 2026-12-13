"""Uji unit HERMETIK — Pengadaan Fase 3a (owner 13 Des 2026: "1 GR per PO, partial tetap di GR yang sama").

* Satu nomor penerimaan per PO; setiap kiriman = kedatangan ke-n (GR-xxxxx-1, -2) yang langsung dikonfirmasi lewat
  logika konfirmasi yang sama (`proses_penerimaan`).
* Isian surat jalan / datang / bermasalah dipetakan ke qty diterima, ditolak, dan alasan (kurang = catatan saja;
  rusak/salah barang = karantina).
Jalankan:  cd backend && python -m pytest tests/unit/test_pengadaan_fase3a.py -q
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

GUDANG = {"id": "u-g", "name": "Staf Gudang", "role": "admin_gudang"}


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


SISA = [{"po_item_id": "p1", "material_id": "m1", "material_code": "A-KAR-0001", "material_name": "Karet",
         "uom": "roll", "uom_factor": 2240, "base_uom": "cm", "qty_remaining": 10 * 2240, "unit_cost": 10.0,
         "unit_cost_input": 22400.0}]


def test_isian_kedatangan_dipetakan_ke_baris_penerimaan():
    from core.kedatangan import baris_kedatangan
    [it], g = baris_kedatangan(SISA, [{"po_item_id": "p1", "qty_sj": 5, "qty_datang": 4, "qty_bermasalah": 1,
                                       "jenis_masalah": "rusak", "catatan": "basah"}])
    assert g == []
    assert (it["received_qty"], it["rejected_qty"], it["accepted_qty"]) == (5 * 2240, 2 * 2240, 3 * 2240)
    assert [(r["code"], r["qty"]) for r in it["reject_reasons"]] == [("QUANTITY_SHORT", 2240), ("FABRIC_DEFECT", 2240)]
    assert it["unit"] == "cm" and it["po_uom"] == "roll" and it["reject_reasons"][1]["notes"] == "basah"


def test_isian_kedatangan_ditolak_bila_tidak_masuk_akal():
    from core.kedatangan import baris_kedatangan
    _, g = baris_kedatangan(SISA, [{"po_item_id": "p1", "qty_sj": 3, "qty_datang": 5}])
    assert "melebihi surat jalan" in g[0]
    _, g = baris_kedatangan(SISA, [{"po_item_id": "p1", "qty_sj": 3, "qty_datang": 3, "qty_bermasalah": 1}])
    assert "jenis masalah" in g[0]
    _, g = baris_kedatangan(SISA, [{"po_item_id": "p1", "qty_sj": 12, "qty_datang": 12}])
    assert "melebihi sisa PO" in g[0]
    baris, g = baris_kedatangan(SISA, [{"po_item_id": "p1", "qty_sj": 0, "qty_datang": 0}])
    assert baris == [] and g == []


def _po(status="approved", diterima=0):
    return {"id": "PO1", "po_number": "PO-1", "status": status, "vendor_name": "Pemasok Uji", "supplier_id": "s1",
            "lokasi_kirim_id": "L1", "lokasi_kirim_name": "GD-1 - Gudang", "po_date": "2026-12-13",
            "items": [{"id": "p1", "material_id": "m1", "description": "Karet", "uom": "roll", "uom_factor": 2240,
                       "base_uom": "cm", "qty_ordered": 10 * 2240, "qty_received": diterima, "unit_cost": 10.0}]}


def _env(monkeypatch, db, konfirmasi=None):
    import routes.rahaza_po as rpo
    import routes.warehouse as wh

    async def auth(_r):
        return GUDANG

    async def nomor(_db, po_id):
        await _db.rahaza_purchase_orders.update_one({"id": po_id}, {"$set": {"nomor_penerimaan": "GR-00050"}})
        return "GR-00050"

    async def proses(gid, body, user):
        await db.warehouse_receiving.update_one({"id": gid}, {"$set": {"status": "received", "received_at": "x"}})
        return await db.warehouse_receiving.find_one({"id": gid}, {"_id": 0})
    monkeypatch.setattr(wh, "require_auth", auth)
    monkeypatch.setattr(wh, "get_db", lambda: db)
    monkeypatch.setattr(wh, "log_activity", _nop)
    monkeypatch.setattr(wh, "proses_penerimaan", konfirmasi or proses)
    monkeypatch.setattr(rpo, "pastikan_nomor_penerimaan", nomor)
    return wh


def test_kedatangan_satu_nomor_per_po(monkeypatch):
    db = FakeDB()
    db.rahaza_purchase_orders.docs.append(_po())
    db.rahaza_materials.docs.append({"id": "m1", "code": "A-KAR-0001", "name": "Karet", "unit": "cm", "type": "accessory"})
    wh = _env(monkeypatch, db)
    daftar = run(wh.menunggu_barang(Req()))
    [row] = daftar["items"]
    assert row["po_number"] == "PO-1" and row["baris"][0]["sisa"] == 10 and row["baris"][0]["satuan"] == "roll"
    out = run(wh.catat_kedatangan("PO1", Req({"lines": [{"po_item_id": "p1", "qty_sj": 4, "qty_datang": 4}]})))
    assert out["receipt_number"] == "GR-00050-1" and out["kedatangan_ke"] == 1 and out["location_id"] == "L1"
    out2 = run(wh.catat_kedatangan("PO1", Req({"lines": [{"po_item_id": "p1", "qty_sj": 2}]})))
    assert out2["receipt_number"] == "GR-00050-2"
    assert db.rahaza_purchase_orders.docs[0].get("kedatangan_lock") is None
    with pytest.raises(HTTPException) as e:
        run(wh.catat_kedatangan("PO1", Req({"lines": []})))
    assert e.value.status_code == 400


def test_kedatangan_gagal_dikonfirmasi_tidak_meninggalkan_draf(monkeypatch):
    db = FakeDB()
    db.rahaza_purchase_orders.docs.append(_po())

    async def gagal(gid, body, user):
        raise HTTPException(400, "Rincian gulungan belum cocok")
    wh = _env(monkeypatch, db, konfirmasi=gagal)
    with pytest.raises(HTTPException):
        run(wh.catat_kedatangan("PO1", Req({"lines": [{"po_item_id": "p1", "qty_sj": 4}]})))
    assert db.warehouse_receiving.docs == [] and db.rahaza_purchase_orders.docs[0].get("kedatangan_lock") is None


def test_ringkasan_penerimaan_untuk_pengadaan():
    from core.kedatangan import ringkas_baris_penerimaan
    gr = {"items": [{"material_name": "Karet", "po_uom": "roll", "uom_factor": 2240, "received_qty": 5 * 2240,
                     "rejected_qty": 2 * 2240, "accepted_qty": 3 * 2240,
                     "reject_reasons": [{"code": "QUANTITY_SHORT", "qty": 2240, "notes": "Kurang dari surat jalan"},
                                        {"code": "FABRIC_DEFECT", "qty": 2240, "notes": "basah"}]}]}
    [b] = ringkas_baris_penerimaan(gr)
    assert (b["surat_jalan"], b["diterima"], b["bermasalah"]) == (5, 3, 2)
    assert [a["catatan"] for a in b["alasan"]] == ["Kurang dari surat jalan", "basah"]
