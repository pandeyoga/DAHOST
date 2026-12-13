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
    # 14 Des 2026: yang sudah ditautkan ke tagihan & upah sebelum cutoff yang sudah dibukukan tidak dihitung lagi
    out = ringkas_bayar_manual(baris, {"m1", "m2", "m3", "m4"}, {"2-1110-0001": "V1", "2-1110-0009": "V9"},
                               {"m1": 1000000}, {"2-1110-0001": 500000, "2-1110": 200000})
    assert out == {}


def test_bagi_bayar_manual_terlama_dulu_sisanya_upah_sebelum_cutoff():
    import importlib.util
    jalur = os.path.join(os.path.dirname(os.path.dirname(HERE)), "scripts", "migrations",
                         "2026_12_14_tautkan_bayar_cmt_manual.py")
    spec = importlib.util.spec_from_file_location("tautkan_bayar_cmt", jalur)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    bayar = [{"je_id": "J2", "je_number": "JE-2", "tanggal": "2026-11-14", "jumlah": 1_000_000},
             {"je_id": "J1", "je_number": "JE-1", "tanggal": "2026-11-11", "jumlah": 1_500_000}]
    tagihan = [{"id": "T2", "nomor": "PAY-2", "tanggal": "2026-11-13", "sisa": 600_000},
               {"id": "T1", "nomor": "PAY-1", "tanggal": "2026-11-10", "sisa": 1_200_000}]
    alokasi, sisa = mod.bagi_terlama(bayar, tagihan)
    assert [(a["tagihan_id"], a["je_id"], a["jumlah"]) for a in alokasi] == [
        ("T1", "J1", 1_200_000), ("T2", "J1", 300_000), ("T2", "J2", 300_000)]
    assert [(x["je_id"], x["jumlah"]) for x in sisa] == [("J2", 700_000)]          # = upah sebelum cutoff
    # bayar kurang dari tagihan → tagihan tersisa, tidak ada upah sebelum cutoff
    alokasi, sisa = mod.bagi_terlama([{"je_id": "J", "je_number": "JE", "tanggal": "2026-11-14", "jumlah": 500}],
                                     [{"id": "T", "nomor": "P", "tanggal": "2026-11-10", "sisa": 800}])
    assert [a["jumlah"] for a in alokasi] == [500] and sisa == []
