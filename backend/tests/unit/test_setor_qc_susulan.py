"""Uji skrip setor lolos QC susulan (owner 14 Des 2026: PO-INT-202611-0001 "anggap sudah dikirimkan lolos qc sehingga
bisa dibayar") — rencana per item: setor = dikirim ke penjahit − sudah diterima/ditolak; progres jahit menyusul."""
import importlib.util
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[2]))
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "uji")

_p = HERE.parents[2] / "scripts" / "migrations" / "2026_12_14_setor_qc_susulan.py"
_spec = importlib.util.spec_from_file_location("setor_qc_susulan", _p)
sk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sk)


def test_rencana_setor_sisa_di_penjahit_dan_progres():
    job_items = [
        {"id": "j1", "po_item_id": "p1", "sku": "DA-3502-SKB-XL", "shipment_qty": 1, "produced_qty": 0},
        {"id": "j2", "po_item_id": "p2", "sku": "DA-3502-PPT-XL", "shipment_qty": 4, "produced_qty": 4},
        {"id": "j3", "po_item_id": "p3", "sku": "DA-3503-PPT-XXL", "shipment_qty": 4, "produced_qty": 3},
        {"id": "j4", "po_item_id": "p4", "sku": "SUDAH", "shipment_qty": 5, "produced_qty": 5},
    ]
    ledger = {"p3": {"accepted": 1, "reject": 1}, "p4": {"accepted": 5}}
    r = {b["job_item_id"]: b for b in sk.rencana_baris(job_items, ledger)}
    assert set(r) == {"j1", "j2", "j3"}                                   # p4 sudah diterima semua
    assert (r["j1"]["setor"], r["j1"]["tambah_progres"]) == (1, 1)
    assert (r["j2"]["setor"], r["j2"]["tambah_progres"]) == (4, 0)       # progres sudah ada
    assert (r["j3"]["setor"], r["j3"]["tambah_progres"]) == (2, 1)       # 4 − (1 diterima + 1 ditolak); produksi 3 → 4
    assert sk.KUNCI == "susul-setor-qc:"


def test_skrip_memakai_jalur_layar_resmi_berurutan():
    src = _p.read_text(encoding="utf-8")
    i_prog, i_terima = src.index("pe.create_progress("), src.index("pk.create_receipt(")
    i_baris, i_qc = src.index("pk.add_line("), src.index("pk.complete_qc(")
    assert i_prog < i_terima < i_baris < i_qc                            # progres dulu, lalu terima & QC
    assert "--apply" in src and "PRATINJAU" in src
