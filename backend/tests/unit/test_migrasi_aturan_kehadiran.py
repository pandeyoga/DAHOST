"""Migrasi 2026-12-01 aturan kehadiran (30 Nov 2026) — hermetik (FakeDB)."""
import asyncio
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, BACKEND)
sys.path.insert(0, HERE)
os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "uji")

from _fake_mongo import FakeDB  # noqa: E402

run = asyncio.run
_spec = importlib.util.spec_from_file_location(
    "mig_aturan", os.path.join(BACKEND, "scripts", "migrations", "2026_12_01_aturan_kehadiran.py"))
mig = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mig)


def _db():
    db = FakeDB()
    db.roles.docs = [{"id": "r-hr", "name": "hr"}, {"id": "r-fin", "name": "finance"},
                     {"id": "r-sa", "name": "superadmin"}]
    db.role_permissions.docs = [{"id": "p1", "role_id": "r-hr", "permission_key": "mod.hr_payroll.edit"},
                                {"id": "p2", "role_id": "r-hr", "permission_key": "mod.hr_payroll.view"},
                                {"id": "p3", "role_id": "r-fin", "permission_key": "mod.hr_payroll.view"}]
    db.users.docs = [{"id": "u1", "role": "hr", "is_active": True}]
    db.rahaza_payroll_settings.docs = [{"key": "late_penalty", "enabled": False},
                                       {"key": "attendance_bonus", "allowance_ids": [], "max_alpa_days": 0}]
    db.da_payroll_allowances.docs = [{"allowance_id": "a1", "name": "Bonus Kehadiran", "is_active": True},
                                     {"allowance_id": "a2", "name": "Insentif Makan", "is_active": True}]
    return db


def test_rencana_centang_hanya_peran_penggajian():
    assert mig.usulan_centang(["mod.hr_payroll.edit"]) == ["mod.hr_payroll_rules.edit", "mod.hr_payroll_rules.view"]
    assert mig.usulan_centang(["mod.hr_payroll.view"]) == []
    assert mig.usulan_centang(["mod.hr_payroll.edit", "mod.hr_payroll_rules.view"]) == ["mod.hr_payroll_rules.edit"]


def test_rencana_migrasi_idempoten():
    db = _db()
    first = run(mig.run(db, apply=True))
    assert first == {"versi_umum": 1, "komponen_bonus": 1, "peran_berubah": 1, "centang_baru": 2}
    assert [d["group_id"] for d in db.rahaza_payroll_rule_sets.docs] == ["umum"]
    assert db.rahaza_payroll_rule_sets.docs[0]["berlaku_mulai"] is None
    assert db.da_payroll_allowances.docs[0].get("bonus_kehadiran") is True
    assert not db.da_payroll_allowances.docs[1].get("bonus_kehadiran")
    keys = {p["permission_key"] for p in db.role_permissions.docs if p["role_id"] == "r-hr"}
    assert {"mod.hr_payroll_rules.view", "mod.hr_payroll_rules.edit"} <= keys
    assert run(mig.run(db, apply=True)) == {"versi_umum": 0, "komponen_bonus": 0, "peran_berubah": 0,
                                            "centang_baru": 0}


def test_pratinjau_tidak_menulis():
    db = _db()
    out = run(mig.run(db, apply=False))
    assert out["versi_umum"] == 1 and out["centang_baru"] == 2
    assert db.rahaza_payroll_rule_sets.docs == [] and len(db.role_permissions.docs) == 3
