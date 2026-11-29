"""Uji HERMETIK alur gaji (keputusan owner 30 Nov 2026) — tanpa server/Mongo (FakeDB).

Draf → Diajukan (HR, centang Penggajian › Ubah) → Dicek (Accounting, centang "Pemeriksaan Gaji oleh Accounting")
→ Final (pemilik, centang "Persetujuan Final Gaji"; jurnal beban gaji) → Dibayar (Keuangan › Pembayaran & Pencairan).
Kembalikan dengan alasan hanya sebelum final (Diajukan → Draf, Dicek → Diajukan); sesudah final = pembatalan K34.
"""
import asyncio
import importlib.util
import os
import sys
import types

import pytest
from fastapi import HTTPException

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, BACKEND)
sys.path.insert(0, HERE)
os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "uji")

try:  # pragma: no cover - CI tanpa openpyxl
    import openpyxl  # noqa: F401
except ImportError:  # pragma: no cover
    _op, _st, _ut = (types.ModuleType(n) for n in ("openpyxl", "openpyxl.styles", "openpyxl.utils"))
    for _n in ("Font", "PatternFill", "Alignment", "Border", "Side"):
        setattr(_st, _n, object)
    _st.numbers = types.SimpleNamespace()
    _ut.get_column_letter = lambda i: "A"
    _op.styles, _op.utils, _op.Workbook = _st, _ut, object
    sys.modules.update({"openpyxl": _op, "openpyxl.styles": _st, "openpyxl.utils": _ut})

from _fake_mongo import FakeDB, FakeRequest  # noqa: E402

import routes.rahaza_payroll_runs as runs  # noqa: E402
import routes.rahaza_payroll_shared as shared  # noqa: E402
from data import module_catalog as mc  # noqa: E402

run = asyncio.run
CEK, FINAL, BAYAR = "mod.hr_payroll_check.approve", "mod.hr_payroll_final.approve", "mod.fin_pencairan.approve"


def _u(uid, role, *perms):
    p = list(perms)
    return {"id": uid, "role": role, "name": uid, "_permissions": p, "_role_perms": p}


HR = _u("u-hr", "hr", "mod.hr_payroll.view", "mod.hr_payroll.edit", "payroll.manage", "hr.manage")
HR_LAMA = _u("u-hr2", "hr", "mod.hr_payroll.view", "mod.hr_payroll.edit", "mod.hr_payroll.approve",
             "payroll.manage", "hr.manage", "hr.approve")
ACC = _u("u-acc", "accounting", "mod.hr_payroll.view", CEK, BAYAR, "finance.approve")
DIREKTUR = _u("u-dir", "direktur", "mod.hr_payroll.view", FINAL)
OWNER = {"id": "u-own", "role": "owner", "name": "Pemilik"}
P = ("2026-10-26", "2026-11-25")


def _err(coro):
    with pytest.raises(HTTPException) as ei:
        run(coro)
    return ei.value


@pytest.fixture
def env(monkeypatch):
    db = FakeDB()
    actor = {"user": dict(HR)}

    async def gate(request):
        return dict(actor["user"])

    async def noop(*a, **k):
        return None

    async def ok_post(dbx, runx, user):
        return {"ok": True, "je_id": "je-1", "je_number": "JE-0001"}

    monkeypatch.setattr(runs, "get_db", lambda: db)
    monkeypatch.setattr(runs, "log_activity", noop)
    monkeypatch.setattr(runs, "require_auth", gate)
    monkeypatch.setattr(shared, "require_auth", gate)
    monkeypatch.setattr(runs, "post_payroll_run", ok_post)
    return types.SimpleNamespace(db=db, actor=actor)


def _run_doc(db, status="draft", created_by="u-hr", tanpa=()):
    db.rahaza_payroll_runs.docs.append({"id": "r1", "run_number": "PR-1", "status": status, "created_by": created_by,
                                        "period_from": P[0], "period_to": P[1]})
    db.rahaza_payslips.docs.append({"id": "s1", "run_id": "r1", "employee_id": "emp-a", "employee_name": "Ani",
                                    "period_from": P[0], "period_to": P[1], "gross_pay": 3_000_000,
                                    "deductions_total": 0, "net_pay": 3_000_000, "deductions": [],
                                    "tanpa_catatan": list(tanpa)})


def _as(env, user):
    env.actor["user"] = dict(user)


def _status(env):
    return env.db.rahaza_payroll_runs.docs[0]["status"]


# ── kunci centang per langkah ──────────────────────────────────────────────────────────────────────────
def test_kunci_centang_tiap_langkah():
    base = "/api/rahaza/payroll-runs/r1"
    assert mc.request_key("POST", f"{base}/submit") == "mod.hr_payroll.edit"
    assert mc.request_key("POST", f"{base}/check") == CEK            # "check" bukan lagi kata baca (Lihat)
    assert mc.request_key("POST", f"{base}/return") == CEK
    assert FINAL in mc.request_keys_setara("POST", f"{base}/return")
    assert mc.request_key("POST", f"{base}/finalize") == FINAL
    for p in ("pay", "pay-bpjs", "pay-pph21"):
        assert mc.request_key("POST", f"{base}/{p}") == BAYAR
    # langkah persetujuan tidak ikut terbuka dari centang modul lain
    assert mc.sebab_terpisah("POST", f"{base}/check") and mc.sebab_terpisah("POST", f"{base}/finalize")


def test_centang_tampil_di_kontrol_akses():
    keys = {p["key"] for g in mc.grouped_modules("finance") for p in g["perms"]}
    keys |= {p["key"] for g in mc.grouped_modules("hr") for p in g["perms"]}
    assert CEK in keys and FINAL in keys


# ── alur lengkap ───────────────────────────────────────────────────────────────────────────────────────
def test_alur_lengkap_diajukan_dicek_final(env):
    _run_doc(env.db)
    out = run(runs.submit_run("r1", FakeRequest()))
    assert out["status"] == "submitted" and out["submitted_by"] == "u-hr"
    _as(env, ACC)
    out = run(runs.check_run("r1", FakeRequest({"catatan": "cocok dengan rekap absen"})))
    assert out["status"] == "checked" and out["checked_by"] == "u-acc"
    _as(env, OWNER)
    out = run(runs.finalize_run("r1", FakeRequest()))
    assert out["status"] == "finalized"
    langkah = [h["langkah"] for h in env.db.rahaza_payroll_runs.docs[0]["alur"]]
    assert langkah == ["diajukan", "dicek", "final"]


def test_finalize_dari_draft_ditolak(env):
    _run_doc(env.db)
    _as(env, OWNER)
    e = _err(runs.finalize_run("r1", FakeRequest()))
    assert e.status_code == 400 and "dicek Accounting" in e.detail
    assert _status(env) == "draft"


def test_check_hanya_dari_diajukan(env):
    _run_doc(env.db)
    _as(env, ACC)
    e = _err(runs.check_run("r1", FakeRequest()))
    assert e.status_code == 400 and "diajukan" in e.detail.lower()


def test_hitung_ulang_hanya_draf(env):
    _run_doc(env.db, status="submitted")
    e = _err(runs.recalculate_run("r1", FakeRequest()))
    assert e.status_code == 400 and "Kembalikan" in e.detail


def test_submit_ditolak_bila_tanpa_catatan(env):
    _run_doc(env.db, tanpa=["2026-11-03", "2026-11-04"])
    e = _err(runs.submit_run("r1", FakeRequest()))
    assert e.status_code == 400 and "1 staf" in e.detail and "Ani (2 hari)" in e.detail
    assert _status(env) == "draft"


def test_submit_boleh_bila_aturan_anggap_alpa(env):
    from core import aturan_kehadiran_simpan as simpan
    v = run(simpan.simpan_versi(env.db, "umum", {"tanpa_catatan": "anggap_alpa"}, None, {"id": "u-hr"}))
    _run_doc(env.db, tanpa=["2026-11-03"])
    env.db.rahaza_payslips.docs[0]["aturan"] = {"group_id": "umum", "versi_id": v["id"]}
    assert run(runs.submit_run("r1", FakeRequest()))["status"] == "submitted"


# ── kembalikan dengan alasan ───────────────────────────────────────────────────────────────────────────
def test_return_dengan_alasan(env):
    _run_doc(env.db, status="submitted")
    _as(env, ACC)
    e = _err(runs.return_run("r1", FakeRequest({})))
    assert e.status_code == 400 and "alasan" in e.detail
    out = run(runs.return_run("r1", FakeRequest({"alasan": "lembur tgl 3 belum disetujui"})))
    assert out["status"] == "draft"
    last = env.db.rahaza_payroll_runs.docs[0]["alur"][-1]
    assert last["langkah"] == "dikembalikan" and last["alasan"] == "lembur tgl 3 belum disetujui"
    assert last["dari"] == "submitted" and last["ke"] == "draft"


def test_return_dari_dicek_ke_diajukan(env):
    _run_doc(env.db, status="checked")
    _as(env, OWNER)
    out = run(runs.return_run("r1", FakeRequest({"alasan": "potongan BPJS belum sesuai"})))
    assert out["status"] == "submitted"


def test_return_sesudah_final_ditolak(env):
    _run_doc(env.db, status="finalized")
    _as(env, OWNER)
    e = _err(runs.return_run("r1", FakeRequest({"alasan": "salah"})))
    assert e.status_code == 400 and "Batalkan" in e.detail


# ── siapa boleh apa ────────────────────────────────────────────────────────────────────────────────────
def test_centang_setujui_lama_tidak_bisa_final(env):
    _run_doc(env.db, status="checked", created_by="u-lain")
    _as(env, HR_LAMA)
    e = _err(runs.finalize_run("r1", FakeRequest()))
    assert e.status_code == 403
    _as(env, DIREKTUR)
    assert run(runs.finalize_run("r1", FakeRequest()))["status"] == "finalized"


def test_hr_tidak_bisa_cek(env):
    _run_doc(env.db, status="submitted")
    e = _err(runs.check_run("r1", FakeRequest()))
    assert e.status_code == 403


def test_pemisahan_tugas_tetap(env):
    # pembuat proses gaji tidak memfinalkan sendiri; pemilik boleh dengan alasan (dicatat)
    _run_doc(env.db, status="checked", created_by="u-dir")
    _as(env, DIREKTUR)
    e = _err(runs.finalize_run("r1", FakeRequest()))
    assert e.status_code == 403 and "Pemisahan tugas" in e.detail
    env.db.rahaza_payroll_runs.docs[0]["created_by"] = "u-own"
    _as(env, OWNER)
    assert "alasan" in _err(runs.finalize_run("r1", FakeRequest())).detail
    out = run(runs.finalize_run("r1", FakeRequest({"override_reason": "HR cuti"})))
    assert out["status"] == "finalized"


def test_pengaju_tidak_mengecek_sendiri(env):
    both = _u("u-x", "accounting", "mod.hr_payroll.edit", "payroll.manage", CEK)
    _run_doc(env.db, created_by="u-hr")
    _as(env, both)
    run(runs.submit_run("r1", FakeRequest()))
    e = _err(runs.check_run("r1", FakeRequest()))
    assert e.status_code == 403 and "Pemisahan tugas" in e.detail


def test_pay_butuh_centang_pencairan(env):
    env.db.rahaza_payroll_runs.docs.append({"id": "rf", "run_number": "PR-F", "status": "finalized",
                                            "created_by": "u-hr", "total_net": 1000, "period_to": P[1]})
    _as(env, HR_LAMA)
    e = _err(runs.pay_payroll_run("rf", FakeRequest({"bank_account_code": "1-1201"})))
    assert e.status_code == 403 and "Pembayaran" in e.detail
    _as(env, ACC)
    try:
        run(runs.pay_payroll_run("rf", FakeRequest({"bank_account_code": "1-1201"})))
    except HTTPException as ex:  # boleh gagal karena data uji minim, asal BUKAN karena centang
        assert ex.status_code != 403, ex.detail


# ── Perlu Tindakan (lonceng) ───────────────────────────────────────────────────────────────────────────
def test_badge_payroll_check():
    from routes.approval_badge import approval_groups
    db = FakeDB()
    db.rahaza_payroll_runs.docs = [
        {"id": "a", "status": "submitted", "submitted_by": "u-hr"},
        {"id": "b", "status": "checked", "submitted_by": "u-hr", "checked_by": "u-acc"},
        {"id": "c", "status": "draft"},
    ]
    groups = lambda u: {g["key"]: g["count"] for g in run(approval_groups(db, u))}  # noqa: E731
    acc = groups(ACC)
    assert acc.get("payroll_check") == 1 and "payroll_final" not in acc
    assert groups(DIREKTUR).get("payroll_final") == 1
    own = groups(OWNER)
    assert own.get("payroll_check") == 1 and own.get("payroll_final") == 1
    hr = groups(HR)
    assert "payroll_check" not in hr and "payroll_final" not in hr


def test_sumber_perlu_tindakan_tercatat():
    from utils.notif_unified import SOURCE_RULES
    assert SOURCE_RULES["payroll_check"]["open"] == ["submitted"]
    assert SOURCE_RULES["payroll_final"]["open"] == ["checked"]


# ── migrasi centang ────────────────────────────────────────────────────────────────────────────────────
_spec = importlib.util.spec_from_file_location(
    "mig_alur_gaji", os.path.join(BACKEND, "scripts", "migrations", "2026_12_02_alur_gaji.py"))


def _mig():
    m = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(m)
    return m


def _db_peran():
    # Data server 30 Nov: dua peran HR ikut memegang Setujui Pembayaran & Pencairan (kasbon) — mereka TIDAK boleh
    # mendapat Cek gaji (pemeriksa = Accounting). Peran Keuangan belum punya Lihat Penggajian.
    db = FakeDB()
    db.roles.docs = [{"id": "r-hr", "name": "hr"}, {"id": "r-hrg", "name": "HR Generalist"},
                     {"id": "r-acc", "name": "Accounting"}, {"id": "r-fin", "name": "Finance"},
                     {"id": "r-sa", "name": "superadmin"}]
    db.role_permissions.docs = [
        {"id": "p1", "role_id": "r-hr", "permission_key": "mod.hr_payroll.approve"},
        {"id": "p2", "role_id": "r-hrg", "permission_key": BAYAR},
        {"id": "p3", "role_id": "r-hrg", "permission_key": "mod.hr_payroll.edit"},
        {"id": "p4", "role_id": "r-acc", "permission_key": BAYAR},
        {"id": "p5", "role_id": "r-fin", "permission_key": BAYAR},
        {"id": "p6", "role_id": "r-fin", "permission_key": "mod.hr_payroll.view"},
    ]
    db.users.docs = [{"id": "u1", "role": "Accounting", "is_active": True}]
    return db


def _kunci(db, rid):
    return {p["permission_key"] for p in db.role_permissions.docs if p["role_id"] == rid}


def test_migrasi_alur_gaji_idempoten():
    mig = _mig()
    assert mig.usulan_centang([BAYAR]) == ["mod.hr_payroll.view", CEK]
    assert mig.usulan_centang([BAYAR, "mod.hr_payroll.view"]) == [CEK]
    assert mig.usulan_centang([BAYAR, "mod.hr_payroll.edit"]) == []          # peran HR penggajian: bukan pemeriksa
    assert mig.usulan_centang(["mod.hr_payroll.view"]) == []
    db = _db_peran()
    first = run(mig.run(db, apply=True))
    assert first["peran_berubah"] == 2 and first["centang_baru"] == 3
    assert sorted(first["setujui_lama"]) == ["hr"]             # hanya dilaporkan: tidak lagi bisa final/bayar
    assert first["hr_bisa_bayar"] == ["HR Generalist"]         # dilaporkan ke pemilik: HR masih bisa membayar gaji
    assert {CEK, "mod.hr_payroll.view"} <= _kunci(db, "r-acc") and CEK in _kunci(db, "r-fin")
    assert CEK not in _kunci(db, "r-hrg")
    assert "mod.hr_payroll.approve" in _kunci(db, "r-hr")      # tetap dipakai persetujuan kenaikan gaji
    again = run(mig.run(db, apply=True))
    assert again["peran_berubah"] == 0 and again["centang_baru"] == 0


def test_migrasi_pratinjau_tidak_menulis():
    mig = _mig()
    db = _db_peran()
    before = len(db.role_permissions.docs)
    out = run(mig.run(db, apply=False))
    assert out["centang_baru"] == 3 and len(db.role_permissions.docs) == before


# ── tanda "sudah dicek" per staf (HR, sebelum Accounting mengecek) ─────────────────────────────────────
def test_tandai_slip_dicek(env, monkeypatch):
    import routes.rahaza_payroll_payslips as slips_mod
    monkeypatch.setattr(slips_mod, "get_db", lambda: env.db)
    _run_doc(env.db)
    out = run(slips_mod.mark_payslip_checked("r1", "s1", FakeRequest({"dicek": True})))
    slip = env.db.rahaza_payslips.docs[0]
    assert out["dicek"] is True and slip["dicek"] is True and slip["dicek_oleh"] == "u-hr" and slip["dicek_pada"]
    run(slips_mod.mark_payslip_checked("r1", "s1", FakeRequest({"dicek": False})))
    assert slip["dicek"] is False and slip["dicek_oleh"] is None
    env.db.rahaza_payroll_runs.docs[0]["status"] = "checked"
    e = _err(slips_mod.mark_payslip_checked("r1", "s1", FakeRequest({"dicek": True})))
    assert e.status_code == 400
    assert _err(slips_mod.mark_payslip_checked("r1", "lain", FakeRequest({"dicek": True}))).status_code == 404
    assert mc.request_key("POST", "/api/rahaza/payroll-runs/r1/payslips/s1/checked") == "mod.hr_payroll.edit"
