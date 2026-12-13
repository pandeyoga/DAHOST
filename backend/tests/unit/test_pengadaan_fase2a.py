"""Uji unit HERMETIK — Pengadaan Fase 2a (owner 13 Des 2026).

* PO dari PR: harga aktual wajib; ≤ nilai PR + 5% langsung disetujui; lebih → diajukan untuk kelebihannya.
* Satu PR bisa dipecah ke beberapa PO; status PR mengikuti PO (Dipesan → Diterima → Selesai).
* Dua jalur PO (penerimaan & pembayaran); Tutup PO mengembalikan sisa ke PR.
* Cara bayar DP (persen + hari tempo sisa).
Jalankan:  cd backend && python -m pytest tests/unit/test_pengadaan_fase2a.py -q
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
CFG = {"pr_1_stage_max": 1_000_000, "pr_2_stage_max": 25_000_000}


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
def test_persetujuan_otomatis_sampai_pr_plus_lima_persen():
    from core.pengadaan_alur import keputusan_persetujuan
    assert keputusan_persetujuan(1_000_000, 1_050_000, 11, CFG)["otomatis"] is True
    k = keputusan_persetujuan(1_000_000, 1_600_000, 11, CFG)
    assert k["otomatis"] is False and k["kelebihan"] == 600_000 and k["rantai"] == ["dept"]
    # kelebihan Rp1 jt + PPN 11% = Rp1,11 jt → lewat batas 1 tahap → dept + keuangan
    assert keputusan_persetujuan(1_000_000, 2_000_000, 11, CFG)["rantai"] == ["dept", "finance"]
    # PR tanpa perkiraan harga → seluruh nilai PO dinilai
    assert keputusan_persetujuan(0, 500_000, 0, CFG) == {"otomatis": False, "kelebihan": 500_000, "rantai": ["dept"]}


def test_jalur_pembayaran_dan_penerimaan():
    from core.pengadaan_alur import jalur_pembayaran, jalur_penerimaan, ringkas_jalur
    po = {"status": "partially_received", "items": [{"qty_received": 5}]}
    assert jalur_penerimaan(po) == "sebagian"
    assert jalur_penerimaan({"status": "closed"}) == "ditutup"
    assert jalur_penerimaan({"status": "approved", "items": [{"qty_received": 0}]}) == "menunggu"
    assert jalur_pembayaran(po, [], False) == "belum_ditagih"
    assert jalur_pembayaran(po, [{"status": "sent", "total": 100, "paid_amount": 0, "balance": 100}], False) == "belum_dibayar"
    assert jalur_pembayaran(po, [{"status": "partial_paid", "total": 100, "paid_amount": 40, "balance": 60}],
                            False) == "sebagian"
    lunas = [{"status": "paid", "total": 100, "paid_amount": 100, "balance": 0}]
    assert jalur_pembayaran(po, lunas, False) == "lunas"
    assert jalur_pembayaran(po, lunas, True) == "belum_ditagih"       # ada penerimaan baru yang belum ditagih
    r = ringkas_jalur({"status": "fully_received", "items": []}, lunas, False)
    assert r["selesai"] is True and r["pembayaran_label"] == "Lunas"


def test_status_pr_mengikuti_po():
    from core.pengadaan_alur import status_pr_dari_po
    pr = {"items": [{"id": "a", "qty": 10, "qty_dipesan": 10}]}
    po_baru = {"id": "P1", "status": "approved", "items": [{"pr_item_id": "a", "qty_received": 0}]}
    assert status_pr_dari_po(pr, [], {}) == "approved"
    assert status_pr_dari_po(pr, [po_baru], {}) == "in_procurement"
    po_seb = {**po_baru, "status": "partially_received", "items": [{"pr_item_id": "a", "qty_received": 4}]}
    assert status_pr_dari_po(pr, [po_seb], {}) == "partially_received"
    po_full = {**po_baru, "status": "fully_received"}
    assert status_pr_dari_po(pr, [po_full], {"P1": {"pembayaran": "belum_dibayar"}}) == "received"
    assert status_pr_dari_po(pr, [po_full], {"P1": {"pembayaran": "lunas"}}) == "completed"
    # baru sebagian PR yang dipesan → belum "Diterima" walau PO-nya lengkap
    pr_sisa = {"items": [{"id": "a", "qty": 10, "qty_dipesan": 6}]}
    assert status_pr_dari_po(pr_sisa, [po_full], {"P1": {"pembayaran": "lunas"}}) == "partially_received"


def test_cara_bayar_dp():
    from routes.rahaza_po import _termin_po
    assert _termin_po({"payment_terms": "dp", "dp_pct": 30, "payment_term_days": 14}, {}, None) == \
        {"payment_terms": "dp", "payment_term_days": 14, "dp_pct": 30.0}
    with pytest.raises(HTTPException):
        _termin_po({"payment_terms": "dp", "dp_pct": 100}, {}, None)


# ── PR → PO ──
def _pr_env(monkeypatch, db):
    import core.pr_approval as pa
    import routes.dewi_procurement as dp
    import routes.rahaza_po as rpo

    async def sup(_db, body, **k):
        return {"supplier_id": body.get("supplier_id"), "vendor_name": "Pemasok Uji", "supplier_pkp": True,
                "payment_terms": "net30", "payment_term_days": 30}

    async def items(_db, raw):
        return [{"id": f"i{n}", "material_id": r.get("material_id"), "description": r["description"],
                 "uom": r["uom"], "uom_factor": 1, "qty_input": r["qty_input"], "qty_ordered": r["qty_input"],
                 "qty_received": 0, "unit_cost_input": r["unit_cost_input"], "unit_cost": r["unit_cost_input"]}
                for n, r in enumerate(raw)]
    nomor = iter(f"PO-{n}" for n in range(1, 10))

    async def gen(*a, **k):
        return next(nomor)

    async def lok(_db, body, cur=None):
        return {"lokasi_kirim_id": body.get("lokasi_kirim_id"), "lokasi_kirim_name": "Gudang Uji"}

    async def cfg(_db):
        return dict(CFG)
    monkeypatch.setattr(rpo, "_resolve_supplier", sup)
    monkeypatch.setattr(rpo, "_norm_po_items", items)
    monkeypatch.setattr(rpo, "_gen_po_number", gen)
    monkeypatch.setattr(rpo, "_enrich_po", _nop)
    monkeypatch.setattr(rpo, "_lokasi_kirim", lok)
    monkeypatch.setattr(pa, "chain_config", cfg)
    monkeypatch.setattr(pa, "notify_stage_approvers", _nop)

    async def nomor_gr(_db, po_id):
        return "GR-UJI"
    monkeypatch.setattr(rpo, "pastikan_nomor_penerimaan", nomor_gr)
    return dp


def _pr(db):
    db.dewi_procurement_requests.docs.append({
        "id": "PR1", "request_number": "PR-1", "status": "approved", "approval_steps": [],
        "items": [{"id": "a", "name": "Karet", "qty": 10, "uom": "roll", "estimated_price": 100_000},
                  {"id": "b", "name": "Renda", "qty": 5, "uom": "roll", "estimated_price": 200_000}]})


def test_po_dari_pr_harga_aktual_dan_disetujui_otomatis(monkeypatch):
    db = FakeDB()
    _pr(db)
    dp = _pr_env(monkeypatch, db)
    body = {"supplier_id": "s1", "lokasi_kirim_id": "L1", "tax_pct": 11,
            "items": [{"item_id": "a", "qty": 10, "unit_cost": 104_000}]}           # 1,04 jt ≤ 1 jt + 5%
    out = run(dp._create_po_from_pr_locked(db, "PR1", Req(body), PROC))
    assert out["status"] == "approved" and out["auto_approved_from_pr"] is True
    assert out["items"][0]["pr_item_id"] == "a" and out["lokasi_kirim_name"] == "Gudang Uji"
    pr = db.dewi_procurement_requests.docs[0]
    assert pr["status"] == "in_procurement" and pr["items"][0]["qty_dipesan"] == 10
    assert pr["items"][1].get("qty_dipesan", 0) == 0                                 # Renda belum dipesan
    # PO kedua untuk sisa (Renda) ke pemasok lain, melebihi perkiraan → diajukan
    body2 = {"supplier_id": "s2", "lokasi_kirim_id": "L1", "items": [{"item_id": "b", "qty": 5, "unit_cost": 300_000}]}
    out2 = run(dp._create_po_from_pr_locked(db, "PR1", Req(body2), PROC))
    assert out2["status"] == "pending_approval" and out2["pr_excess_value"] == 500_000
    assert out2["approval_chain"] == ["dept"] and out2["current_approver_stage"] == "dept"
    assert len(db.dewi_procurement_requests.docs[0]["linked_pos"]) == 2
    # semua sudah dipesan → tidak bisa membuat PO lagi
    with pytest.raises(HTTPException) as e:
        run(dp._create_po_from_pr_locked(db, "PR1", Req(body2), PROC))
    assert e.value.status_code == 400 and "sudah dipesan" in e.value.detail


def test_po_dari_pr_tanpa_harga_atau_melebihi_sisa_ditolak(monkeypatch):
    db = FakeDB()
    _pr(db)
    dp = _pr_env(monkeypatch, db)
    with pytest.raises(HTTPException) as e:
        run(dp._create_po_from_pr_locked(db, "PR1", Req({"supplier_id": "s1", "items": [
            {"item_id": "a", "qty": 10, "unit_cost": 0}]}), PROC))
    assert e.value.status_code == 400 and "harga aktual" in e.value.detail
    with pytest.raises(HTTPException) as e:
        run(dp._create_po_from_pr_locked(db, "PR1", Req({"supplier_id": "s1", "items": [
            {"item_id": "a", "qty": 12, "unit_cost": 100_000}]}), PROC))
    assert e.value.status_code == 400 and "melebihi sisa" in e.value.detail
    assert not db.rahaza_purchase_orders.docs


# ── Tutup PO ──
def test_tutup_po_sisa_kembali_ke_pr_dan_draf_penerimaan_dihapus(monkeypatch):
    import routes.rahaza_po as rpo
    db = FakeDB()
    db.dewi_procurement_requests.docs.append({"id": "PR1", "status": "partially_received", "approval_steps": [],
                                              "linked_po_id": "PO1",
                                              "items": [{"id": "a", "qty": 10, "qty_dipesan": 10}]})
    db.rahaza_purchase_orders.docs.append({
        "id": "PO1", "po_number": "PO-1", "status": "partially_received", "from_pr_id": "PR1",
        "items": [{"id": "p1", "pr_item_id": "a", "pr_qty": 10, "qty_ordered": 10, "qty_received": 4}]})
    db.warehouse_receiving.docs.append({"id": "G9", "po_id": "PO1", "status": "draft"})

    async def auth(_r):
        return PROC
    monkeypatch.setattr(rpo, "_require_admin", auth)
    monkeypatch.setattr(rpo, "get_db", lambda: db)
    monkeypatch.setattr(rpo, "log_activity", _nop)
    monkeypatch.setattr(rpo, "_enrich_po", _nop)
    with pytest.raises(HTTPException) as e:
        run(rpo.close_po("PO1", Req({"reason": ""})))
    assert e.value.status_code == 400
    out = run(rpo.close_po("PO1", Req({"reason": "pemasok tidak sanggup kirim sisa"})))
    assert out["status"] == "closed" and out["penerimaan_draf_dihapus"] == 1
    pr = db.dewi_procurement_requests.docs[0]
    assert pr["items"][0]["qty_dipesan"] == 4                    # 6 yang belum diterima bisa dipesan lagi
    assert pr["status"] == "partially_received"
