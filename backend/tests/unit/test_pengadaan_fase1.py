"""Uji unit HERMETIK — Pengadaan Fase 1 (owner 13 Des 2026: "masih banyak cacat di alur PR PO").

* PPN masukan mengikuti tanggal "PKP sejak"; pilihan pemasok membawa status PKP (PPN PO tidak lagi selalu 11%).
* PO berharga Rp0 tidak bisa diajukan/disetujui; harga PO draf diisi Pengadaan lewat tombol Ubah harga.
* PO dari PR dibatalkan sebelum ada barang diterima → PR kembali "Disetujui".
* Satu PO = satu penerimaan draf terbuka; klik ganda "Buat PO" tidak melahirkan PO kembar.
* Tagihan lewat jatuh tempo tetap bisa dibayar; selisih < Rp1 = pembulatan.
Jalankan:  cd backend && python -m pytest tests/unit/test_pengadaan_fase1.py -q
"""
import asyncio
import os
import sys
from datetime import datetime, timezone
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

    async def body(self):
        return b"{}" if self._body is not None else b""


async def _nop(*a, **k):
    return None


def _env(monkeypatch, db, user=PROC):
    import routes.rahaza_po as rpo

    async def auth(_r):
        return user
    monkeypatch.setattr(rpo, "require_auth", auth)
    monkeypatch.setattr(rpo, "_require_admin", auth)
    monkeypatch.setattr(rpo, "get_db", lambda: db)
    monkeypatch.setattr(rpo, "log_activity", _nop)
    monkeypatch.setattr(rpo, "_enrich_po", _nop)
    return rpo


# ── PPN ──
def test_ppn_masukan_menghormati_tanggal_pkp_sejak():
    from core.tax_status import TREAT_CAPITALIZE, TREAT_CREDIT, input_tax_treatment
    pkp = {"pkp": True, "pkp_since": "2027-01-01"}
    assert input_tax_treatment(pkp, "2026-12-20") == TREAT_CAPITALIZE      # sebelum dikukuhkan PKP
    assert input_tax_treatment(pkp, "2027-01-01") == TREAT_CREDIT
    assert input_tax_treatment(pkp) == TREAT_CREDIT                          # tanpa tanggal: status sekarang
    assert input_tax_treatment({"pkp": False}, "2027-05-01") == TREAT_CAPITALIZE
    assert input_tax_treatment({"pkp": True, "pkp_since": ""}, "2020-01-01") == TREAT_CREDIT


def test_pilihan_pemasok_membawa_status_pkp(monkeypatch):
    import routes.procurement_suppliers as ps
    db = FakeDB()
    db.rahaza_suppliers.docs += [{"id": "s1", "name": "PKP", "tax_type": "ppn", "is_active": True},
                                 {"id": "s2", "name": "Non", "tax_type": "non_ppn", "is_active": True}]
    monkeypatch.setattr(ps, "get_db", lambda: db)
    monkeypatch.setattr(ps, "_require_procurement_read", _nop)
    out = run(ps.supplier_options(Req(), search=None))
    assert {r["id"]: r.get("tax_type") for r in out["items"]} == {"s1": "ppn", "s2": "non_ppn"}


# ── PO harga Rp0 ──
def _po(status="draft", harga=0, **kw):
    return {"id": "PO1", "po_number": "PO-1", "status": status, "vendor_name": "Uji", "created_by": "u-lain",
            "items": [{"id": "p1", "description": "Karet", "qty_ordered": 10, "qty_received": 0, "unit_cost": harga,
                       "uom_factor": 1}], **kw}


def test_po_berharga_nol_tidak_bisa_diajukan(monkeypatch):
    db = FakeDB()
    db.rahaza_purchase_orders.docs.append(_po())
    rpo = _env(monkeypatch, db)
    with pytest.raises(HTTPException) as e:
        run(rpo.submit_po("PO1", Req()))
    assert e.value.status_code == 400 and "Rp0" in e.value.detail and "Karet" in e.value.detail
    assert db.rahaza_purchase_orders.docs[0]["status"] == "draft"
    # harga diisi Pengadaan di draf (tanpa alasan) → baris tidak lagi nol
    out = run(rpo.change_po_line_price("PO1", "p1", Req({"unit_cost": 1500})))
    assert out["items"][0]["unit_cost"] == 1500 and rpo._baris_harga_nol(out) == []


def test_po_menunggu_persetujuan_berharga_nol_tidak_bisa_disetujui(monkeypatch):
    db = FakeDB()
    db.rahaza_purchase_orders.docs.append(_po(status="pending_approval"))
    rpo = _env(monkeypatch, db)

    async def ctx(_db, po_id, _user):
        po = await _db.rahaza_purchase_orders.find_one({"id": po_id}, {"_id": 0})
        return po, ["dept"], {"can_approve": True, "blocked_reason": None}, {}
    monkeypatch.setattr(rpo, "_po_ctx", ctx)
    with pytest.raises(HTTPException) as e:
        run(rpo.approve_po("PO1", Req({})))
    assert e.value.status_code == 400 and "Rp0" in e.value.detail


# ── PR lepas dari PO yang dibatalkan ──
def test_po_dari_pr_dibatalkan_sebelum_diterima_pr_kembali_disetujui(monkeypatch):
    db = FakeDB()
    db.rahaza_purchase_orders.docs.append(_po(status="approved", harga=1000, from_pr_id="PR1"))
    db.dewi_procurement_requests.docs.append({"id": "PR1", "status": "in_procurement", "linked_po_id": "PO1",
                                              "linked_po_number": "PO-1", "approval_steps": []})
    rpo = _env(monkeypatch, db)
    run(rpo.cancel_po("PO1", Req({"reason": "pemasok tidak sanggup"})))
    pr = db.dewi_procurement_requests.docs[0]
    assert pr["status"] == "approved" and pr["linked_po_id"] is None
    assert pr["approval_steps"][-1]["action"] == "po_released"


def test_po_sudah_menerima_barang_dibatalkan_hanya_sisanya_kembali_ke_pr(monkeypatch):
    """Fase 2a: PO yang dibatalkan sesudah 4 dari 10 diterima → 6 sisanya bisa dipesan lagi; PR "Diterima sebagian"."""
    db = FakeDB()
    po = _po(status="partially_received", harga=1000, from_pr_id="PR1")
    po["items"][0].update({"qty_received": 4, "pr_item_id": "a", "pr_qty": 10})
    db.rahaza_purchase_orders.docs.append(po)
    db.dewi_procurement_requests.docs.append({"id": "PR1", "status": "in_procurement", "linked_po_id": "PO1",
                                              "approval_steps": [], "items": [{"id": "a", "qty": 10, "qty_dipesan": 10}]})
    rpo = _env(monkeypatch, db)
    run(rpo.cancel_po("PO1", Req({"reason": "sisa tidak dikirim"})))
    pr = db.dewi_procurement_requests.docs[0]
    assert pr["items"][0]["qty_dipesan"] == 4 and pr["status"] == "partially_received"


# ── Satu penerimaan draf per PO ──
def test_terima_barang_kedua_membuka_draf_yang_sudah_ada(monkeypatch):
    db = FakeDB()
    db.rahaza_purchase_orders.docs.append(_po(status="approved", harga=1000))
    db.warehouse_receiving.docs.append({"id": "G1", "receipt_number": "GR-1", "po_id": "PO1", "status": "draft",
                                        "items": [], "created_at": datetime.now(timezone.utc)})
    rpo = _env(monkeypatch, db)
    out = run(rpo.create_gr_from_po("PO1", Req({})))
    assert out["existing"] is True and out["receipt_number"] == "GR-1"
    assert len(db.warehouse_receiving.docs) == 1


def test_penerimaan_manual_kedua_untuk_po_yang_sama_ditolak(monkeypatch):
    import routes.warehouse as wh
    db = FakeDB()
    db.warehouse_receiving.docs.append({"id": "G1", "receipt_number": "GR-1", "po_id": "PO1", "status": "draft"})

    async def auth(_r):
        return {"id": "g", "name": "Gudang"}
    monkeypatch.setattr(wh, "require_auth", auth)
    monkeypatch.setattr(wh, "get_db", lambda: db)
    with pytest.raises(HTTPException) as e:
        run(wh.create_receiving(Req({"source_type": "supplier", "po_id": "PO1", "po_number": "PO-1",
                                     "items": [{"material_id": "A", "received_qty": 1}]})))
    assert e.value.status_code == 409 and "GR-1" in e.value.detail


# ── PO kembar dari klik ganda ──
def test_klik_ganda_buat_po_ditolak(monkeypatch):
    db = FakeDB()
    rpo = _env(monkeypatch, db)

    async def sup(*a, **k):
        return {"supplier_id": "s1", "vendor_name": "Uji", "supplier_pkp": False}

    async def items(_db, raw):
        return [{"id": "i1", "material_id": "A", "qty_ordered": 5, "unit_cost": 100}]
    nomor = iter(["PO-A", "PO-B"])

    async def gen(*a, **k):
        return next(nomor)
    monkeypatch.setattr(rpo, "_resolve_supplier", sup)
    monkeypatch.setattr(rpo, "_norm_po_items", items)
    monkeypatch.setattr(rpo, "_gen_po_number", gen)
    run(rpo.create_po(Req({"supplier_id": "s1", "items": [{}]})))
    with pytest.raises(HTTPException) as e:
        run(rpo.create_po(Req({"supplier_id": "s1", "items": [{}]})))
    assert e.value.status_code == 409 and "PO-A" in e.value.detail
    assert len(db.rahaza_purchase_orders.docs) == 1


# ── Tagihan ──
def test_pembayaran_toleransi_pembulatan_di_bawah_satu_rupiah():
    from routes.rahaza_finance import AP_ROUNDING_TOLERANCE, ap_payment_guard_and_update
    assert 0.5 <= AP_ROUNDING_TOLERANCE < 1
    guard, pipeline = ap_payment_guard_and_update(366_667)
    assert guard["$lte"][1]["$add"][1] == AP_ROUNDING_TOLERANCE


def test_tagihan_lewat_jatuh_tempo_tetap_terbuka_untuk_dibayar_dan_diingatkan():
    from utils import notif_unified as nu
    assert "overdue" in nu.SOURCE_RULES["ap_invoice"]["open"]
    src = open(os.path.join(os.path.dirname(os.path.dirname(HERE)), "..", "frontend", "src", "components", "erp",
                            "procurement", "SupplierInvoiceModule.jsx"), encoding="utf-8").read()
    assert "const PAYABLE = ['sent', 'partial_paid', 'overdue'];" in src
