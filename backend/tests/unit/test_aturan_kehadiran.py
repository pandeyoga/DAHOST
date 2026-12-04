"""Aturan kehadiran & potongan (30 Nov 2026) — fungsi hitung murni `core.aturan_kehadiran`.

Angka contoh: gaji pokok Rp2.700.000, 27 hari kerja periode (26 Okt–25 Nov) → Rp100.000/hari; 7 jam kerja/hari.
"""
import copy
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from core import aturan_kehadiran as ak  # noqa: E402


def _aturan(**telat):
    a = copy.deepcopy(ak.DEFAULT_ATURAN)
    a["telat"].update(telat)
    return a


def test_gaji_harian_dibagi_hari_kerja_periode():
    assert ak.gaji_harian(2_700_000, 27) == 100_000
    assert ak.gaji_harian(2_700_000, 0) == 0


def test_upah_menit_dari_jam_kerja():
    assert ak.upah_menit(100_000, 7) == pytest.approx(100_000 / 420)
    assert ak.upah_menit(100_000, 0) == 0


def test_potong_telat_prorata_menit():
    assert ak.potong_telat(20, _aturan(cara="prorata_menit"), 100_000) == 4762


def test_potong_telat_blok_jam():
    assert ak.potong_telat(20, _aturan(cara="prorata_blok", blok_menit=60), 100_000) == 14286


def test_potong_telat_bertingkat():
    a = _aturan(cara="bertingkat", tingkat=[
        {"dari": 6, "sampai": 15, "tindakan": "rp", "rp": 10_000},
        {"dari": 16, "sampai": 60, "tindakan": "prorata", "rp": 0},
        {"dari": 61, "sampai": None, "tindakan": "setengah_hari", "rp": 0},
    ])
    assert ak.potong_telat(10, a, 100_000) == 10_000
    assert ak.potong_telat(30, a, 100_000) == 7143
    assert ak.potong_telat(90, a, 100_000) == 50_000
    assert ak.potong_telat(3, a, 100_000) == 0          # di luar semua tingkat


def test_potong_telat_rp_per_menit_dan_flat():
    assert ak.potong_telat(20, _aturan(cara="rp_per_menit", rp_per_menit=1_000), 100_000) == 20_000
    assert ak.potong_telat(20, _aturan(cara="flat", flat=15_000), 100_000) == 15_000


def test_potong_telat_dibatasi_satu_hari():
    assert ak.potong_telat(20, _aturan(cara="flat", flat=500_000), 100_000) == 100_000


def test_potong_telat_tanpa_gaji_harian_tidak_dibatasi():
    # skema non-bulanan: gaji harian 0 → potongan Rp tetap tidak dibatasi
    assert ak.potong_telat(20, _aturan(cara="rp_per_menit", rp_per_menit=1_000), 0) == 20_000


def test_cara_tidak_tidak_memotong():
    assert ak.potong_telat(45, _aturan(cara="tidak"), 100_000) == 0
    assert ak.potong_telat(0, _aturan(cara="flat", flat=10_000), 100_000) == 0


def test_baris_kejadian_ikut_keputusan_hr():
    assert ak.baris_kejadian({"kind": "alpa", "status": "alpa"}) == "alpa"
    assert ak.baris_kejadian({"kind": "tanpa_catatan"}) == "tanpa_catatan"
    assert ak.baris_kejadian({"kind": "hadir", "status": "hadir"}) is None
    assert ak.baris_kejadian({"kind": "libur", "status": "libur"}) is None
    assert ak.baris_kejadian({"kind": "cuti_dibayar", "status": "izin"}) == "izin_dengan_bukti"
    assert ak.baris_kejadian({"kind": "tidak_dibayar", "status": "izin"}) == "izin_tanpa_bukti"
    assert ak.baris_kejadian({"kind": "cuti_dibayar", "status": "sakit"}) == "sakit_dengan_surat"
    assert ak.baris_kejadian({"kind": "tidak_dibayar", "status": "sakit"}) == "sakit_tanpa_surat"
    assert ak.baris_kejadian({"kind": "cuti_dibayar", "status": "cuti"}) == "cuti_dibayar"
    assert ak.baris_kejadian({"kind": "tidak_dibayar", "status": "cuti"}) == "cuti_tanpa_gaji"
    assert ak.baris_kejadian({"kind": "tidak_dibayar", "status": "sakit", "half": True}) == "setengah_hari"
    assert ak.baris_kejadian({"kind": "tidak_dibayar", "status": "izin", "weight": 0.5}) == "setengah_hari"
    assert ak.baris_kejadian({"kind": "cuti_dibayar", "status": "izin", "half": True}) == "izin_dengan_bukti"


def test_efek_default():
    a = ak.DEFAULT_ATURAN
    assert ak.efek_kejadian("alpa", a, 100_000) == {"potong_rp": 100_000, "bobot": 1.0, "uang_harian": False,
                                                     "bonus_hangus": True}
    assert ak.efek_kejadian("sakit_dengan_surat", a, 100_000) == {"potong_rp": 0, "bobot": 0.0,
                                                                   "uang_harian": False, "bonus_hangus": False}
    assert ak.efek_kejadian("setengah_hari", a, 100_000) == {"potong_rp": 50_000, "bobot": 0.5,
                                                              "uang_harian": True, "bonus_hangus": True}


def test_efek_alpa_setengah_hari_dan_rp_tetap():
    a = copy.deepcopy(ak.DEFAULT_ATURAN)
    assert ak.efek_kejadian("alpa", a, 100_000, setengah=True)["potong_rp"] == 50_000
    a["kejadian"]["izin_tanpa_bukti"].update(potong="rp", rp=25_000)
    e = ak.efek_kejadian("izin_tanpa_bukti", a, 100_000)
    assert e["potong_rp"] == 25_000 and e["bobot"] == pytest.approx(0.25)


def test_efek_tanpa_catatan_tidak_memotong_kecuali_anggap_alpa():
    a = copy.deepcopy(ak.DEFAULT_ATURAN)
    assert ak.efek_kejadian("tanpa_catatan", a, 100_000)["potong_rp"] == 0
    a["tanpa_catatan"] = "anggap_alpa"
    assert ak.efek_kejadian("tanpa_catatan", a, 100_000)["potong_rp"] == 100_000


def test_dari_pengaturan_lama_tanpa_kehilangan_arti():
    a = ak.dari_pengaturan_lama({"enabled": True, "mode": "per_minute", "amount_per_minute": 1000},
                                {"max_alpa_days": 5, "forfeit_if_late": False})
    assert a["telat"]["cara"] == "rp_per_menit" and a["telat"]["rp_per_menit"] == 1000
    assert a["kejadian"]["alpa"]["bonus_toleransi"] == 5
    assert a["terlambat_bonus"]["bonus"] == "tetap"


def test_dari_pengaturan_lama_mode_lain():
    assert ak.dari_pengaturan_lama({"enabled": False, "mode": "per_minute", "amount_per_minute": 1000},
                                   None)["telat"]["cara"] == "tidak"
    a = ak.dari_pengaturan_lama({"enabled": True, "mode": "per_occurrence", "amount_per_occurrence": 7000}, None)
    assert a["telat"]["cara"] == "flat" and a["telat"]["flat"] == 7000
    a = ak.dari_pengaturan_lama({"enabled": True, "mode": "tiered", "tiers": [
        {"from_minutes": 1, "to_minutes": 15, "amount": 5000}, {"from_minutes": 16, "to_minutes": None, "amount": 9000}]},
        None)
    assert a["telat"]["cara"] == "bertingkat"
    assert a["telat"]["tingkat"] == [{"dari": 1, "sampai": 15, "tindakan": "rp", "rp": 5000},
                                     {"dari": 16, "sampai": None, "tindakan": "rp", "rp": 9000}]
    b = ak.dari_pengaturan_lama(None, {"enabled": False, "forfeit_if_alpa": False, "max_izin_no_note_days": 2,
                                       "late_minutes_limit": 60, "min_days_present": 20})
    assert b["bonus_aktif"] is False
    assert b["kejadian"]["alpa"]["bonus"] == "tetap"
    assert b["kejadian"]["izin_tanpa_bukti"]["bonus_toleransi"] == 2
    assert b["kejadian"]["sakit_tanpa_surat"]["bonus_toleransi"] == 2
    assert b["terlambat_bonus"]["batas_menit"] == 60
    assert b["min_hari_hadir_bonus"] == 20
    assert ak.dari_pengaturan_lama(None, None) == ak.normalisasi({})


def test_normalisasi_menolak_nilai_salah():
    with pytest.raises(ValueError):
        ak.normalisasi({"kejadian": {"alpa": {"potong": "2"}}})
    with pytest.raises(ValueError):
        ak.normalisasi({"telat": {"cara": "acak"}})
    with pytest.raises(ValueError):
        ak.normalisasi({"jam_kerja_per_hari": 0})
    with pytest.raises(ValueError):
        ak.normalisasi({"telat": {"cara": "bertingkat", "tingkat": [{"dari": 10, "sampai": 5, "tindakan": "rp"}]}})


def test_normalisasi_melengkapi_dari_bawaan():
    a = ak.normalisasi({"kejadian": {"alpa": {"potong": "0.5"}}, "jam_kerja_per_hari": 8})
    assert a["kejadian"]["alpa"]["potong"] == "0.5"
    assert a["kejadian"]["alpa"]["bonus"] == "hangus"          # dari bawaan
    assert a["kejadian"]["sakit_dengan_surat"]["potong"] == "0"
    assert a["jam_kerja_per_hari"] == 8
    assert "asing" not in ak.normalisasi({"asing": 1})


def test_alasan_bonus_hangus():
    a = ak.DEFAULT_ATURAN
    assert ak.alasan_bonus_hangus(a, {"baris": {}, "hari_telat": 0, "menit_telat": 0, "hari_hadir": 20}) == []
    r = ak.alasan_bonus_hangus(a, {"baris": {"alpa": 2, "sakit_dengan_surat": 1}, "hari_telat": 3,
                                   "menit_telat": 45, "hari_hadir": 20})
    assert r == ["2 hari alpa", "terlambat 3 hari"]
    assert ak.alasan_bonus_hangus(a, {"baris": {}, "hari_telat": 0, "menit_telat": 0, "hari_hadir": 0}) == [
        "tidak ada hari hadir"]
    mati = {**copy.deepcopy(a), "bonus_aktif": False}
    assert ak.alasan_bonus_hangus(mati, {"baris": {"alpa": 3}, "hari_telat": 0, "menit_telat": 0,
                                         "hari_hadir": 0}) == []


def test_alasan_bonus_toleransi_batas_menit_dan_minimal_hadir():
    a = copy.deepcopy(ak.DEFAULT_ATURAN)
    a["kejadian"]["alpa"]["bonus_toleransi"] = 1
    a["terlambat_bonus"].update(bonus="tetap", batas_menit=30)
    a["min_hari_hadir_bonus"] = 22
    r = ak.alasan_bonus_hangus(a, {"baris": {"alpa": 1}, "hari_telat": 5, "menit_telat": 40, "hari_hadir": 21})
    assert r == ["terlambat 40 menit (batas 30)", "hadir 21 hari (minimal 22)"]
