"""Uji unit HERMETIK — Keuangan › Hutang (13 Des 2026, owner "PAY dan PO membingungkan").

Pembayaran CMT lewat JURNAL MANUAL (bukan tombol Bayar) dihitung per penjahit supaya layar Hutang memperingatkan
sebelum tagihan yang sama dibayar dua kali.
Jalankan:  cd backend && python -m pytest tests/unit/test_hutang_cmt_bayar_manual.py -q
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))


def test_ringkas_bayar_manual_per_penjahit():
    from core.posisi_cmt import ringkas_bayar_manual
    baris = [
        {"je_id": "m1", "account_code": "2-1110-0001", "debit": 1000000, "credit": 0},
        {"je_id": "m2", "account_code": "2-1110-0001", "debit": 500000, "credit": 0},
        {"je_id": "m3", "account_code": "2-1110", "debit": 200000, "credit": 0},          # akun induk: tanpa penjahit
        {"je_id": "t1", "account_code": "2-1110-0001", "debit": 0, "credit": 2000000},    # tagihan (bukan manual)
        {"je_id": "m4", "account_code": "2-1110-0009", "debit": 0, "credit": 300000},     # kredit bersih: tidak dilaporkan
    ]
    out = ringkas_bayar_manual(baris, {"m1", "m2", "m3", "m4"}, {"2-1110-0001": "V1", "2-1110-0009": "V9"})
    assert out == {"V1": {"akun": "2-1110-0001", "jumlah": 1500000.0, "baris": 2},
                   "": {"akun": "2-1110", "jumlah": 200000.0, "baris": 1}}
