"""Uji unit HERMETIK — Pengadaan Fase 3b: kasus selisih penerimaan (owner 13 Des 2026).

* Barang kurang / bermasalah saat kedatangan → kasus untuk Pengadaan.
* Kurang: tunggu susulan / tutup sisa (qty pesanan baris PO dikurangi). Bermasalah: tukar / kembalikan & tutup /
  potongan harga → Retur Pembelian draf (potongan harga diselesaikan Keuangan lewat Nota Debit).
Jalankan:  cd backend && python -m pytest tests/unit/test_pengadaan_fase3b.py -q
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


GR = {"id": "G1", "receipt_number": "GR-00050-1", "po_id": "PO1", "po_number": "PO-1",
      "items": [{"id": "L1", "po_item_id": "p1", "material_id": "m1", "material_name": "Karet", "po_uom": "roll",
                 "uom_factor": 2240, "unit_cost": 10.0, "unit_cost_input": 22400.0, "quarantine_item_id": "Q1",
                 "reject_reasons": [{"code": "QUANTITY_SHORT", "qty": 2240, "notes": "kurang dari SJ"},
                                    {"code": "FABRIC_DEFECT", "qty": 4480, "notes": "basah"}]}]}


def test_kasus_dari_kedatangan():
    from core.kasus_penerimaan import kasus_dari_kedatangan
    kurang, rusak = kasus_dari_kedatangan(GR)
    assert (kurang["jenis"], kurang["qty"], kurang["fisik"], kurang["quarantine_item_id"]) == \
        ("QUANTITY_SHORT", 1, False, None)
    assert (rusak["jenis"], rusak["qty"], rusak["fisik"], rusak["quarantine_item_id"]) == ("FABRIC_DEFECT", 2, True, "Q1")
    assert kurang["pilihan_boleh"] == ["tunggu_susulan", "tutup_sisa"]
    assert rusak["pilihan_boleh"] == ["tukar", "kembalikan_tutup", "potongan_harga"]
    assert rusak["nomor"] == "GR-00050-1/2" and rusak["harga"] == 22400.0


def test_aturan_keputusan_dan_tutup_sisa():
    from core.kasus_penerimaan import kurangi_baris_po, periksa_keputusan, status_po_setelah
    assert periksa_keputusan({"status": "menunggu", "fisik": False}, "tukar")
    assert periksa_keputusan({"status": "menunggu", "fisik": False}, "tutup_sisa") == ""
    assert periksa_keputusan({"status": "selesai", "fisik": False}, "tutup_sisa")
    assert periksa_keputusan({"status": "menunggu", "fisik": True}, "potongan_harga")       # tanpa karantina
    items, e = kurangi_baris_po([{"id": "p1", "qty_ordered": 10, "qty_received": 8, "unit_cost": 5, "uom_factor": 1}],
                                "p1", 2)
    assert e == "" and items[0]["qty_ordered"] == 8 and items[0]["subtotal"] == 40
    assert status_po_setelah(items, "partially_received") == "fully_received"
    items, _ = kurangi_baris_po([{"id": "p1", "qty_ordered": 10, "qty_received": 9}], "p1", 5)
    assert items[0]["qty_ordered"] == 9                                                     # tidak di bawah yang diterima


def _env(monkeypatch, db):
    import routes.rahaza_po as rpo

    async def auth(_r):
        return PROC
    monkeypatch.setattr(rpo, "require_auth", auth)
    monkeypatch.setattr(rpo, "get_db", lambda: db)
    monkeypatch.setattr(rpo, "log_activity", _nop)
    return rpo


def _db():
    from core.kasus_penerimaan import kasus_dari_kedatangan
    db = FakeDB()
    db.rahaza_purchase_orders.docs.append({
        "id": "PO1", "po_number": "PO-1", "status": "partially_received", "tax_pct": 0,
        "items": [{"id": "p1", "qty_ordered": 10 * 2240, "qty_received": 7 * 2240, "unit_cost": 10.0, "uom_factor": 2240}]})
    for n, k in enumerate(kasus_dari_kedatangan(GR)):
        db.rahaza_kasus_penerimaan.docs.append({**k, "id": f"K{n + 1}"})
    return db


def test_putuskan_tutup_sisa_mengurangi_po(monkeypatch):
    db = _db()
    rpo = _env(monkeypatch, db)
    out = run(rpo.putuskan_selisih("PO1", "K1", Req({"pilihan": "tutup_sisa", "catatan": "pemasok habis"})))
    assert out["status"] == "selesai" and out["keputusan"]["label"].startswith("Tutup sisa")
    po = db.rahaza_purchase_orders.docs[0]
    assert po["items"][0]["qty_ordered"] == 9 * 2240 and po["status"] == "partially_received"
    with pytest.raises(HTTPException) as e:                                  # sudah diputuskan
        run(rpo.putuskan_selisih("PO1", "K1", Req({"pilihan": "tunggu_susulan"})))
    assert e.value.status_code == 400


def test_putuskan_potongan_harga_membuat_retur_untuk_keuangan(monkeypatch):
    import routes.rahaza_purchase_returns as rr
    db = _db()
    rpo = _env(monkeypatch, db)
    dibuat = {}

    async def retur(_db, user, body):
        dibuat.update(body)
        return {"id": "R1", "rtp_number": "RTP-202612-0001"}
    monkeypatch.setattr(rr, "buat_retur_pembelian", retur)
    out = run(rpo.putuskan_selisih("PO1", "K2", Req({"pilihan": "potongan_harga"})))
    assert out["status"] == "menunggu_keuangan" and out["rtp_number"] == "RTP-202612-0001"
    assert dibuat["settlement"] == "accept_discount" and dibuat["lines"][0]["quarantine_item_id"] == "Q1"
    assert dibuat["lines"][0]["qty"] == 4480


def test_putuskan_gagal_kasus_kembali_menunggu(monkeypatch):
    import routes.rahaza_purchase_returns as rr
    db = _db()
    rpo = _env(monkeypatch, db)

    async def gagal(*a, **k):
        raise HTTPException(400, "Item karantina tidak ditemukan / sudah ditutup.")
    monkeypatch.setattr(rr, "buat_retur_pembelian", gagal)
    with pytest.raises(HTTPException):
        run(rpo.putuskan_selisih("PO1", "K2", Req({"pilihan": "tukar"})))
    assert db.rahaza_kasus_penerimaan.docs[1]["status"] == "menunggu"
