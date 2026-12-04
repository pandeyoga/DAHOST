"""Aturan kehadiran berversi per kelompok (30 Nov 2026) — `core.aturan_kehadiran_simpan` (hermetik, FakeDB)."""
import asyncio
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

from _fake_mongo import FakeDB  # noqa: E402
from core import aturan_kehadiran as ak  # noqa: E402
from core import aturan_kehadiran_simpan as simpan  # noqa: E402

run = asyncio.run
USER = {"id": "u-hr", "name": "HR Uji"}


def test_tanpa_data_memakai_pengaturan_lama_lalu_default():
    db = FakeDB()
    r = run(simpan.aturan_berlaku(db, "umum", "2026-12"))
    assert r["aturan"] == ak.DEFAULT_ATURAN and r["versi_id"] is None
    db.rahaza_payroll_settings.docs = [{"key": "late_penalty", "enabled": True, "mode": "per_minute",
                                        "amount_per_minute": 500}]
    r = run(simpan.aturan_berlaku(db, "umum", "2026-12"))
    assert r["aturan"]["telat"] == {**ak.DEFAULT_ATURAN["telat"], "cara": "rp_per_menit", "rp_per_menit": 500}


def test_versi_terbaru_yang_berlaku():
    db = FakeDB()
    v1 = run(simpan.simpan_versi(db, "umum", {"jam_kerja_per_hari": 7}, None, USER))
    v2 = run(simpan.simpan_versi(db, "umum", {"jam_kerja_per_hari": 8}, "2026-12", USER))
    assert run(simpan.aturan_berlaku(db, "umum", "2026-11"))["versi_id"] == v1["id"]
    r = run(simpan.aturan_berlaku(db, "umum", "2027-01"))
    assert r["versi_id"] == v2["id"] and r["aturan"]["jam_kerja_per_hari"] == 8


def test_simpan_ulang_bulan_sama_membuat_versi_baru_dan_menandai_lama():
    db = FakeDB()
    a = run(simpan.simpan_versi(db, "umum", {"jam_kerja_per_hari": 7}, "2026-12", USER))
    b = run(simpan.simpan_versi(db, "umum", {"jam_kerja_per_hari": 6}, "2026-12", USER))
    assert a["id"] != b["id"]
    assert run(simpan.aturan_berlaku(db, "umum", "2026-12"))["versi_id"] == b["id"]
    lama = run(simpan.ambil_versi(db, a["id"]))
    assert lama["diganti_oleh"] == b["id"] and lama["aturan"]["jam_kerja_per_hari"] == 7


def test_simpan_versi_menolak_aturan_salah_dan_bulan_salah():
    db = FakeDB()
    with pytest.raises(ValueError):
        run(simpan.simpan_versi(db, "umum", {"telat": {"cara": "acak"}}, None, USER))
    with pytest.raises(ValueError):
        run(simpan.simpan_versi(db, "umum", {}, "Desember", USER))
    with pytest.raises(ValueError):
        run(simpan.simpan_versi(db, "tidak-ada", {}, None, USER))


def test_kelompok_tanpa_versi_jatuh_ke_umum():
    db = FakeDB()
    v = run(simpan.simpan_versi(db, "umum", {"jam_kerja_per_hari": 7}, None, USER))
    db.rahaza_payroll_rule_groups.docs = [{"id": "kel-x", "nama": "Produksi"}]
    r = run(simpan.aturan_berlaku(db, "kel-x", "2026-12"))
    assert r["versi_id"] == v["id"] and r["group_id"] == "kel-x"


def test_staf_tanpa_kelompok_atau_kelompok_hilang_umum():
    db = FakeDB()
    db.rahaza_payroll_profiles.docs = [
        {"id": "p1", "employee_id": "e1", "active": True},
        {"id": "p2", "employee_id": "e2", "active": True, "rule_group_id": "kel-hilang"},
        {"id": "p3", "employee_id": "e3", "active": True, "rule_group_id": "kel-a"}]
    db.rahaza_payroll_rule_groups.docs = [{"id": "kel-a", "nama": "Kantor"}]
    assert run(simpan.kelompok_staf(db, "e1")) == "umum"
    assert run(simpan.kelompok_staf(db, "e2")) == "umum"
    assert run(simpan.kelompok_staf(db, "e3")) == "kel-a"
    assert run(simpan.kelompok_staf(db, "tanpa-profil")) == "umum"


def test_buat_kelompok_menyalin_umum():
    db = FakeDB()
    run(simpan.simpan_versi(db, "umum", {"jam_kerja_per_hari": 8}, None, USER))
    k = run(simpan.buat_kelompok(db, "Produksi", USER, bulan_gaji="2026-12"))
    r = run(simpan.aturan_berlaku(db, k["id"], "2026-12"))
    assert r["aturan"]["jam_kerja_per_hari"] == 8 and r["versi_id"] is not None
    with pytest.raises(ValueError):
        run(simpan.buat_kelompok(db, "produksi", USER))      # nama kembar (tanpa beda huruf)
    with pytest.raises(ValueError):
        run(simpan.buat_kelompok(db, "  ", USER))


def test_daftar_kelompok_selalu_ada_umum():
    db = FakeDB()
    assert [k["id"] for k in run(simpan.daftar_kelompok(db))] == ["umum"]
    db.rahaza_payroll_rule_groups.docs = [{"id": "kel-a", "nama": "Kantor"}]
    assert [k["id"] for k in run(simpan.daftar_kelompok(db))] == ["umum", "kel-a"]
