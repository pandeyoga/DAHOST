"""30 Nov 2026 (owner): "Finance only pays" — peran HR yang memegang Ubah Penggajian tidak lagi memegang centang
Keuangan › Pembayaran & Pencairan Uang (bayar gaji, kasbon, klaim, pinjaman, tagihan). Migrasi 2026_12_03."""
import asyncio
import importlib.util
import os
import sys

os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")   # log_audit → auth; uji ini harus lulus sendirian
BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BACKEND)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from _fake_mongo import FakeDB  # noqa: E402

BAYAR, UBAH = "mod.fin_pencairan.approve", "mod.hr_payroll.edit"
_spec = importlib.util.spec_from_file_location(
    "mig_bayar_keuangan", os.path.join(BACKEND, "scripts", "migrations", "2026_12_03_bayar_hanya_keuangan.py"))


def _mig():
    m = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(m)
    return m


def run(coro):
    return asyncio.run(coro)


def _db():
    # Data server 30 Nov: HR Generalist & hr_manager memegang Ubah Penggajian DAN Pencairan; Finance hanya Pencairan.
    db = FakeDB()
    db.roles.docs = [{"id": "r-hrg", "name": "HR Generalist"}, {"id": "r-hrm", "name": "hr_manager"},
                     {"id": "r-fin", "name": "Finance"}, {"id": "r-own", "name": "owner"}]
    db.role_permissions.docs = [
        {"id": "p1", "role_id": "r-hrg", "permission_key": BAYAR},
        {"id": "p2", "role_id": "r-hrg", "permission_key": UBAH},
        {"id": "p3", "role_id": "r-hrm", "permission_key": BAYAR},
        {"id": "p4", "role_id": "r-hrm", "permission_key": UBAH},
        {"id": "p5", "role_id": "r-fin", "permission_key": BAYAR},
        {"id": "p6", "role_id": "r-own", "permission_key": BAYAR},
        {"id": "p7", "role_id": "r-own", "permission_key": UBAH},
    ]
    db.users.docs = [
        {"id": "u-hr", "role": "HR Generalist", "is_active": True, "extra_permissions": [BAYAR, "mod.hr_attendance.view"]},
        {"id": "u-fin", "role": "Finance", "is_active": True, "extra_permissions": [BAYAR]},
    ]
    return db


def _kunci(db, rid):
    return {p["permission_key"] for p in db.role_permissions.docs if p["role_id"] == rid}


def test_peran_hr_penggajian_tidak_lagi_membayar():
    db = _db()
    out = run(_mig().run(db, apply=True))
    assert sorted(out["peran_dicabut"]) == ["HR Generalist", "hr_manager"]
    assert BAYAR not in _kunci(db, "r-hrg") and UBAH in _kunci(db, "r-hrg")   # tetap mengajukan gaji
    assert BAYAR not in _kunci(db, "r-hrm")
    assert BAYAR in _kunci(db, "r-fin")                                       # Keuangan tetap membayar
    assert BAYAR in _kunci(db, "r-own")                                       # peran super tidak disentuh
    hr = next(u for u in db.users.docs if u["id"] == "u-hr")
    fin = next(u for u in db.users.docs if u["id"] == "u-fin")
    assert hr["extra_permissions"] == ["mod.hr_attendance.view"]              # izin tambahan per orang ikut dicabut
    assert fin["extra_permissions"] == [BAYAR]
    assert out["akun_dicabut"] == 1
    assert any(a.get("entity_id") == "r-hrg" for a in db.rahaza_audit_logs.docs)    # jejak audit per peran


def test_idempoten_dan_pratinjau_tidak_menulis():
    mig = _mig()
    db = _db()
    before = len(db.role_permissions.docs)
    pratinjau = run(mig.run(db, apply=False))
    assert len(pratinjau["peran_dicabut"]) == 2 and len(db.role_permissions.docs) == before
    run(mig.run(db, apply=True))
    again = run(mig.run(db, apply=True))
    assert again["peran_dicabut"] == [] and again["akun_dicabut"] == 0
