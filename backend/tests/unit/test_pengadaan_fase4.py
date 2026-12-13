"""Uji unit HERMETIK — Pengadaan Fase 4 (owner 13 Des 2026): keuangan & pajak pembelian + jasa.

* Kenaikan harga PO yang sudah disetujui = usulan yang disetujui ulang (penurunan langsung berlaku).
* Jasa dari PO: baris jasa, dicatat selesai Pengadaan (bukan Gudang).
* Tindak lanjut pembelian, PPN masukan, rekonsiliasi Hutang belum ditagih.
* Nota Debit atas barang yang sudah ditagih ikut PPN faktur asal.
Jalankan:  cd backend && python -m pytest tests/unit/test_pengadaan_fase4.py -q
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

FIN = {"id": "u-fin", "name": "Keuangan Uji", "email": "fin@x", "role": "finance"}
KEPALA = {"id": "u-kp", "name": "Kepala Uji", "email": "kp@x", "role": "admin_pengadaan"}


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


class _Agg:
    def __init__(self, rows):
        self.rows = rows

    def __aiter__(self):
        self._it = iter(self.rows)
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration


# ── kenaikan harga PO = usulan ────────────────────────────────────────────────────────────────────────────────────
def _po_db(status="approved"):
    db = FakeDB()
    db.rahaza_purchase_orders.docs.append({
        "id": "PO1", "po_number": "PO-1", "status": status, "vendor_name": "PT Uji", "tax_pct": 0,
        "department": "Gudang", "updated_at": "t0", "items": [
            {"id": "p1", "description": "Kain", "uom": "roll", "uom_factor": 25,
             "qty_ordered": 100, "qty_received": 0, "unit_cost": 1000, "unit_cost_input": 25000}]})
    return db


def _po_env(monkeypatch, db, user, boleh=True):
    import core.pr_approval as pa
    import routes.rahaza_po as rpo

    async def auth(_r):
        return user

    async def flags(db_, u, pos):
        return pos

    async def cfg(_db):
        return {"pr_1_stage_max": 1_000_000, "pr_2_stage_max": 25_000_000}

    async def nilai(db_, po, us, u):
        return {"can_approve": boleh, "blocked_reason": "" if boleh else "bukan penyetuju", "is_override": False}
    monkeypatch.setattr(rpo, "require_auth", auth)
    monkeypatch.setattr(rpo, "get_db", lambda: db)
    monkeypatch.setattr(rpo, "log_activity", _nop)
    monkeypatch.setattr(rpo, "_po_flags", flags)
    monkeypatch.setattr(rpo, "_nilai_usulan", nilai)
    monkeypatch.setattr(pa, "chain_config", cfg)
    monkeypatch.setattr(pa, "notify_stage_approvers", _nop)
    return rpo


def test_kenaikan_harga_po_disetujui_jadi_usulan_lalu_berlaku_setelah_disetujui(monkeypatch):
    db = _po_db()
    rpo = _po_env(monkeypatch, db, FIN)
    out = run(rpo.change_po_line_price("PO1", "p1", Req({"unit_cost_input": 27500, "reason": "harga naik"})))
    us = out["usulan_harga_baru"]
    po = db.rahaza_purchase_orders.docs[0]
    assert po["items"][0]["unit_cost"] == 1000                       # belum berlaku
    assert us["kenaikan"] == 10000 and us["rantai"] == ["dept"] and us["status"] == "menunggu"
    with pytest.raises(HTTPException) as e:                          # satu usulan menunggu per baris
        run(rpo.change_po_line_price("PO1", "p1", Req({"unit_cost_input": 30000, "reason": "naik lagi"})))
    assert e.value.status_code == 409
    rpo = _po_env(monkeypatch, db, KEPALA)
    out = run(rpo.putuskan_usulan_harga("PO1", us["id"], "setujui", Req({})))
    assert out["items"][0]["unit_cost"] == 1100 and out["total_value"] == 110000
    ch = db.rahaza_purchase_orders.docs[0]["price_changes"][-1]
    assert ch["by_name"] == "Keuangan Uji" and ch["disetujui_oleh"] == "Kepala Uji" and ch["usulan_id"] == us["id"]
    assert db.rahaza_purchase_orders.docs[0]["usulan_harga"][0]["status"] == "disetujui"


def test_usulan_kenaikan_ditolak_wajib_alasan_dan_harga_tetap(monkeypatch):
    db = _po_db("partially_received")
    rpo = _po_env(monkeypatch, db, FIN)
    us = run(rpo.change_po_line_price("PO1", "p1", Req({"unit_cost": 1200, "reason": "nego ulang"})))["usulan_harga_baru"]
    rpo = _po_env(monkeypatch, db, KEPALA)
    with pytest.raises(HTTPException) as e:
        run(rpo.putuskan_usulan_harga("PO1", us["id"], "tolak", Req({})))
    assert e.value.status_code == 400
    run(rpo.putuskan_usulan_harga("PO1", us["id"], "tolak", Req({"comment": "harga pasar lebih murah"})))
    po = db.rahaza_purchase_orders.docs[0]
    assert po["usulan_harga"][0]["status"] == "ditolak" and po["items"][0]["unit_cost"] == 1000
    rpo = _po_env(monkeypatch, db, KEPALA, boleh=False)
    us2 = run(_po_env(monkeypatch, db, FIN).change_po_line_price(
        "PO1", "p1", Req({"unit_cost": 1300, "reason": "naik"})))["usulan_harga_baru"]
    rpo = _po_env(monkeypatch, db, KEPALA, boleh=False)
    with pytest.raises(HTTPException) as e:
        run(rpo.putuskan_usulan_harga("PO1", us2["id"], "setujui", Req({})))
    assert e.value.status_code == 403


# ── jasa ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_baris_jasa_selesai():
    from core.jasa_po import baris_jasa_selesai, nilai_jasa
    sisa = [{"po_item_id": "j1", "item_type": "service", "description": "Servis mesin", "uom_factor": 1,
             "qty_remaining": 2, "qty_remaining_input": 2, "unit_cost": 150000, "unit_cost_input": 150000,
             "akun_biaya": "5-3300", "uom": "kali"},
            {"po_item_id": "b1", "item_type": "material", "description": "Kain", "qty_remaining": 5, "unit_cost": 1}]
    baris, galat = baris_jasa_selesai(sisa, [{"po_item_id": "j1", "qty": 1}])
    assert galat == [] and baris[0]["received_qty"] == 1 and baris[0]["akun_biaya"] == "5-3300"
    assert baris[0]["material_id"] is None and nilai_jasa(baris) == 150000
    _b, galat = baris_jasa_selesai(sisa, [{"po_item_id": "j1", "qty": 3}, {"po_item_id": "b1", "qty": 1}])
    assert len(galat) == 2 and "melebihi" in galat[0] and "Gudang" in galat[1]


def test_jasa_selesai_membuat_penerimaan_jurnal_dan_tagihan(monkeypatch):
    import core.hutang_otomatis as ho
    import core.tanggal_transaksi as tt
    import routes.rahaza_po as rpo
    import routes.rahaza_posting as rp
    from datetime import date
    db = FakeDB()
    db.rahaza_purchase_orders.docs.append({
        "id": "PO2", "po_number": "PO-2", "status": "approved", "vendor_name": "Bengkel", "nomor_penerimaan": "GR-00009",
        "items": [{"id": "j1", "description": "Servis mesin", "item_type": "service", "akun_biaya": "5-3300",
                   "uom": "kali", "uom_factor": 1, "qty_ordered": 2, "qty_received": 0, "unit_cost": 150000}]})
    dipanggil = {}

    async def auth(_r):
        return KEPALA

    async def tgl(db_, nilai=None, **k):
        return date(2026, 12, 13)

    async def jurnal(db_, gr, user):
        dipanggil["jurnal"] = [(li["akun_biaya"], li["received_qty"] * li["unit_cost"]) for li in gr["items"]]
        return {"ok": True, "je_number": "JE-1"}

    async def tagih(db_, gr_id, user):
        dipanggil["tagih"] = gr_id

    async def enrich(db_, po):
        return po
    monkeypatch.setattr(rpo, "require_auth", auth)
    monkeypatch.setattr(rpo, "get_db", lambda: db)
    monkeypatch.setattr(rpo, "log_activity", _nop)
    monkeypatch.setattr(rpo, "_can_manage_po", lambda u: True)
    monkeypatch.setattr(rpo, "_enrich_po", enrich)
    monkeypatch.setattr(tt, "periksa_tanggal_transaksi", tgl)
    monkeypatch.setattr(rp, "post_jasa_diterima", jurnal)
    monkeypatch.setattr(ho, "tagih_penerimaan", tagih)
    out = run(rpo.catat_jasa_selesai("PO2", Req({"lines": [{"po_item_id": "j1", "qty": 1}]})))
    assert out["receipt_number"] == "GR-00009-1" and out["created_from"] == "jasa" and out["status"] == "received"
    assert dipanggil["jurnal"] == [("5-3300", 150000)] and dipanggil["tagih"] == out["id"]
    po = db.rahaza_purchase_orders.docs[0]
    assert po["items"][0]["qty_received"] == 1 and po["status"] == "partially_received"
    assert not po.get("kedatangan_lock")


# ── tindak lanjut, PPN masukan, rekonsiliasi ──────────────────────────────────────────────────────────────────────
def test_baris_tindak_lanjut_tagihan():
    from core.tindak_lanjut_beli import baris_tagihan
    inv = {"id": "A1", "invoice_number": "AP-1", "status": "sent", "auto_from_gr": True, "total": 1000,
           "paid_amount": 0, "due_date": "2026-12-01", "vendor_name": "PT Uji"}
    jenis = [r["jenis"] for r in baris_tagihan(inv, "2026-12-13")]
    assert jenis == ["cocokkan_nota", "jatuh_tempo"]
    assert baris_tagihan({**inv, "nota_dicocokkan": True, "paid_amount": 1000}, "2026-12-13") == []
    assert baris_tagihan({**inv, "status": "cancelled"}, "2026-12-13") == []


def test_laporan_ppn_masukan():
    from core.tindak_lanjut_beli import laporan_ppn_masukan
    db = FakeDB()
    db.rahaza_ap_invoices.docs += [
        {"id": "a", "invoice_number": "AP-1", "issue_date": "2026-12-02", "status": "sent", "subtotal": 1000000,
         "tax_pct": 11, "tax_amount": 110000, "input_tax_treatment": "kapitalisasi", "supplier_faktur_number": "010.1"},
        {"id": "b", "invoice_number": "AP-2", "issue_date": "2026-12-05", "status": "paid", "subtotal": 500000,
         "tax_pct": 11, "tax_amount": 55000, "input_tax_treatment": "kredit"},
        {"id": "c", "invoice_number": "AP-3", "issue_date": "2026-12-06", "status": "sent", "subtotal": 9, "tax_amount": 0},
        {"id": "d", "invoice_number": "AP-4", "issue_date": "2026-11-30", "status": "sent", "subtotal": 9, "tax_amount": 9},
        {"id": "e", "invoice_number": "AP-5", "issue_date": "2026-12-07", "status": "cancelled", "tax_amount": 9}]
    out = run(laporan_ppn_masukan(db, "2026-12"))
    t = out["totals"]
    assert [r["nomor"] for r in out["items"]] == ["AP-1", "AP-2"]
    assert (t["dpp"], t["ppn"], t["dikreditkan"], t["masuk_harga_beli"], t["tanpa_faktur"]) == \
        (1500000, 165000, 55000, 110000, 1)


def test_rekonsiliasi_hutang_belum_ditagih(monkeypatch):
    import routes.rahaza_posting as rp
    from core.tindak_lanjut_beli import rekonsiliasi_grni
    db = FakeDB()

    async def mapping(db_, ev):
        return {"credit_ap_clearing": "2-1150"}
    monkeypatch.setattr(rp, "get_mapping", mapping)
    db.rahaza_journal_lines.aggregate = lambda pipeline: _Agg([
        {"_id": "je1", "debit": 0, "credit": 300000}, {"_id": "je2", "debit": 0, "credit": 50000}])
    db.rahaza_journal_entries.docs += [{"id": "je1", "source_module": "inventory_receive", "source_ref": "mvrcv:m1"},
                                       {"id": "je2", "source_module": "inventory_receive", "source_ref": "mvrcv:m2"}]
    db.rahaza_material_movements.docs += [{"id": "m1", "reference_type": "goods_receipt"},
                                          {"id": "m2", "reference_type": "receiving"}]
    db.warehouse_receiving.docs.append({
        "id": "G1", "receipt_number": "GR-1-1", "po_id": "P", "po_number": "PO-1", "status": "received",
        "tanggal_transaksi": "2026-12-10", "items": [{"id": "L1", "received_qty": 3, "rejected_qty": 0,
                                                       "unit_cost": 100000}]})
    out = run(rekonsiliasi_grni(db, "2026-12-13"))
    assert out["saldo_buku"] == 350000 and out["nilai_belum_ditagih"] == 300000 and out["selisih"] == 50000
    asal = {s["sumber"]: s["saldo"] for s in out["per_sumber"]}
    assert asal == {"inventory_receive": 300000, "tanpa_penerimaan": 50000}


# ── PPN di Nota Debit ─────────────────────────────────────────────────────────────────────────────────────────────
def test_baris_ppn_nota_debit():
    from routes.rahaza_purchase_returns import _baris_ppn_dn, _ppn
    assert _ppn(100000, 11) == 11000 and _ppn(100000, 0) == 0
    kap = _baris_ppn_dn(100000, 11, False, "ND-1")
    assert [(x["role"], x["debit"], x["credit"]) for x in kap] == [("ap", 11000, 0), ("price_variance", 0, 11000)]
    kre = _baris_ppn_dn(100000, 11, True, "ND-1")
    assert kre[1]["role"] == "tax_input"
    assert _baris_ppn_dn(100000, 0, True, "ND-1") == []
