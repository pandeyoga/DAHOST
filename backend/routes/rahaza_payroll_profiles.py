# ruff: noqa: F401
"""
rahaza_payroll_profiles.py — Payroll Profile Management
Extracted from rahaza_payroll.py (1539 LOC monolith)

Refactored: Session #11.19 Phase 3.2 Batch #4
Endpoints: GET /payroll-profiles, GET /payroll-profiles/{id}, POST /payroll-profiles, PUT /payroll-profiles/{id}, DELETE /payroll-profiles/{id}
"""
from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import StreamingResponse
from database import get_db
from auth import require_auth, serialize_doc, log_activity
from routes.rahaza_payroll_shared import (
    _uid, _now, VALID_SCHEMES, VALID_PERIOD_TYPES, VALID_RUN_STATUS,
    _get_applicable_allowances, _require_hr,
)
from routes.rahaza_posting import post_payroll_run
from utils.saga import SagaExecutor
import uuid
import io
import csv
import logging
from datetime import datetime, timezone, date, timedelta
from typing import Optional
from utils.waktu import today_wib

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/rahaza", tags=["rahaza-payroll-profiles"])


# ═══ VERSI TARIF PROFIL GAJI (Tahap 2, 2026-11-06) ════════════════════════════
# Kenaikan gaji yang disetujui (layar Penyesuaian maupun Kotak Masuk HR) membuat VERSI tarif baru dengan
# tanggal berlaku (`rate_versions`). Mesin hitung memakai versi yang berlaku per hari kerja (prorata bila
# kenaikan mulai di tengah periode). `base_rate`/`overtime_rate` di atas = tarif yang berlaku HARI INI
# (dibaca modul lain: kasbon, HPP, livehost) dan disinkronkan otomatis saat profil dibuka.

def _versions_with_initial(profile: dict) -> list:
    from routes.rahaza_payroll_rules import profile_versions
    vers = [dict(v) for v in profile_versions(profile)]
    if not profile.get("rate_versions"):
        vers[0].update(version=1, source="awal")
    return vers


def _current_rates(profile: dict, versions: list) -> dict:
    from routes.rahaza_payroll_rules import version_on
    cur = version_on({**profile, "rate_versions": versions}, today_wib())
    return {"base_rate": float(cur.get("base_rate") or 0), "overtime_rate": float(cur.get("overtime_rate") or 0)}


def _put_version(versions: list, new: dict) -> list:
    """Sisipkan versi; versi lain dengan tanggal berlaku SAMA diganti. Nomor versi berurutan."""
    eff = new.get("effective_from")
    out = [v for v in versions if v.get("effective_from") != eff]
    out.append(new)
    out.sort(key=lambda v: str(v.get("effective_from") or ""))
    for i, v in enumerate(out, 1):
        v["version"] = i
    return out


async def sync_profile_current_rate(db, profile: dict) -> dict:
    """Profil dengan versi tarif: samakan `base_rate`/`overtime_rate` dengan versi yang berlaku hari ini."""
    if not profile.get("rate_versions"):
        return profile
    cur = _current_rates(profile, profile["rate_versions"])
    if (abs(cur["base_rate"] - float(profile.get("base_rate") or 0)) > 0.001
            or abs(cur["overtime_rate"] - float(profile.get("overtime_rate") or 0)) > 0.001):
        await db.rahaza_payroll_profiles.update_one({"id": profile["id"]}, {"$set": {**cur, "updated_at": _now()}})
        profile = {**profile, **cur}
    return profile


async def apply_salary_adjustment_to_profile(db, adj: dict, user: dict) -> dict:
    """Kenaikan gaji DISETUJUI → versi tarif baru di Profil Gaji aktif, berlaku mulai `effective_date`
    (kosong = awal periode gaji berikutnya, mis. tanggal 26 — keputusan owner 30 Nov 2026; dulu hari ini).
    Idempoten per `adjustment_id`. Return {profile_id, effective_from, warning}."""
    from routes.rahaza_payroll_shared import parse_ymd
    profile = await db.rahaza_payroll_profiles.find_one(
        {"employee_id": adj.get("employee_id"), "active": True}, {"_id": 0})
    if not profile:
        raise HTTPException(404, "Profil gaji aktif belum ada untuk karyawan ini — buat Profil Gaji dulu.")
    versions = _versions_with_initial(profile)
    if any(v.get("adjustment_id") == adj.get("id") for v in versions):
        return {"profile_id": profile["id"], "effective_from": adj.get("effective_date"), "already_applied": True}
    proposed = float(adj.get("proposed_base") or adj.get("new_value") or 0)
    if proposed <= 0:
        raise HTTPException(400, "Usulan gaji baru kosong — tidak bisa diterapkan ke Profil Gaji.")
    if str(adj.get("effective_date") or "").strip():
        eff = parse_ymd(adj.get("effective_date"), field="tanggal berlaku")
    else:
        from core.workdays import awal_periode_berikut, hari_cutoff
        eff = awal_periode_berikut(today_wib(), await hari_cutoff(db))
    from routes.rahaza_payroll_rules import version_on
    prev = version_on({**profile, "rate_versions": versions}, eff)
    new = {"effective_from": eff.isoformat(), "base_rate": proposed,
           "overtime_rate": float(prev.get("overtime_rate") or 0), "source": "penyesuaian_gaji",
           "adjustment_id": adj.get("id"), "created_at": _now(), "created_by": user.get("id"),
           "created_by_name": user.get("name", "")}
    # 24 Nov 2026 (Batalkan persetujuan): versi lain bertanggal berlaku SAMA diganti oleh _put_version — simpan
    # salinannya di dokumen penyesuaian supaya pembatalan persetujuan bisa memulihkannya persis.
    tergantikan = next((dict(v) for v in versions if v.get("effective_from") == new["effective_from"]), None)
    versions = _put_version(versions, new)
    if tergantikan and adj.get("id"):
        await db.rahaza_salary_adjustments.update_one({"id": adj["id"]}, {"$set": {"versi_tergantikan": tergantikan}})
    await db.rahaza_payroll_profiles.update_one({"id": profile["id"]}, {"$set": {
        "rate_versions": versions, **_current_rates(profile, versions),
        "updated_at": _now(), "updated_by": user.get("id"), "updated_by_name": user.get("name", "")}})
    warning = None
    final = await db.rahaza_payslips.find_one(
        {"employee_id": adj.get("employee_id"), "period_to": {"$gte": eff.isoformat()}}, {"_id": 0, "run_id": 1})
    if final and await db.rahaza_payroll_runs.count_documents({"id": final.get("run_id"), "status": "finalized"}):
        warning = ("Kenaikan berlaku surut: run gaji final yang sudah mencakup tanggal berlaku tidak berubah — "
                   "bayar selisihnya lewat penyesuaian pendapatan di run berikutnya.")
    return {"profile_id": profile["id"], "effective_from": eff.isoformat(), "warning": warning}


def _manual_rate_edit(existing: dict, doc: dict, effective_from) -> dict:
    """Ubah tarif lewat form Profil Gaji. Profil tanpa versi: perilaku lama (tarif diganti). Profil bervesi:
    dengan `effective_from` → versi baru mulai tanggal itu; tanpa → versi yang berlaku hari ini dikoreksi."""
    if not existing.get("rate_versions") and not effective_from:
        return doc
    versions = _versions_with_initial(existing)
    if effective_from:
        from routes.rahaza_payroll_shared import parse_ymd
        eff = parse_ymd(effective_from, field="tanggal berlaku").isoformat()
        versions = _put_version(versions, {"effective_from": eff, "base_rate": doc["base_rate"],
                                           "overtime_rate": doc["overtime_rate"], "source": "profil_gaji",
                                           "created_at": _now()})
    else:
        from routes.rahaza_payroll_rules import version_on
        cur = version_on({**existing, "rate_versions": versions}, today_wib())
        for v in versions:
            if v is cur or (v.get("effective_from") == cur.get("effective_from")):
                v.update(base_rate=doc["base_rate"], overtime_rate=doc["overtime_rate"])
    return {**doc, "rate_versions": versions, **_current_rates(existing, versions)}


@router.get("/payroll-profiles")
async def list_profiles(request: Request, employee_id: Optional[str] = None, active_only: bool = True):
    # Tahap 1 (2026-11-06): daftar Profil Gaji memuat gaji semua karyawan → hanya HR & manajemen.
    # Dulu cukup login. Karyawan melihat gajinya sendiri lewat slip di Portal Saya.
    await _require_hr(request)
    db = get_db()
    q = {}
    if active_only:
        q["active"] = True
    if employee_id:
        q["employee_id"] = employee_id
    rows = await db.rahaza_payroll_profiles.find(q, {"_id": 0}).to_list(500)
    rows = [await sync_profile_current_rate(db, r) for r in rows]   # Tahap 2: versi tarif berlaku hari ini
    # Enrich with employee info
    emp_ids = list({r.get("employee_id") for r in rows if r.get("employee_id")})
    emps = await db.rahaza_employees.find({"id": {"$in": emp_ids}}, {"_id": 0}).to_list(500) if emp_ids else []
    e_map = {e["id"]: e for e in emps}
    for r in rows:
        e = e_map.get(r.get("employee_id")) or {}
        r["employee_code"] = e.get("employee_code")
        r["employee_name"] = e.get("name")
    rows.sort(key=lambda r: r.get("employee_code") or "")
    return serialize_doc(rows)


@router.get("/payroll-profiles/{employee_id}")
async def get_profile(employee_id: str, request: Request):
    await _require_hr(request)  # Tahap 1: sama dengan daftar profil
    db = get_db()
    row = await db.rahaza_payroll_profiles.find_one({"employee_id": employee_id, "active": True}, {"_id": 0})
    if not row:
        raise HTTPException(404, "Profile payroll belum dibuat untuk pegawai ini.")
    row = await sync_profile_current_rate(db, row)
    emp = await db.rahaza_employees.find_one({"id": employee_id}, {"_id": 0}) or {}
    row["employee_code"] = emp.get("employee_code")
    row["employee_name"] = emp.get("name")
    return serialize_doc(row)


def _keep_unused_period(doc: dict, body: dict, existing: Optional[dict]) -> dict:
    """2026-11-07 (HR2): tipe periode & hari/tanggal mulai TIDAK dipakai perhitungan gaji (periode ikut proses
    payroll) — isiannya disembunyikan di layar Profil Gaji. Bila tidak dikirim, nilai tersimpan dibiarkan apa
    adanya (tidak diganti bawaan "bulanan, tanggal 1")."""
    if existing and "period_type" not in body and "cutoff_config" not in body:
        doc.pop("period_type", None)
        doc.pop("cutoff_config", None)
    return doc


def _normalisasi_komponen(raw: list, lama: list, *, hari_ini: date, hari_cutoff: int = 25) -> list:
    """Komponen gaji per staf (30 Nov 2026): riwayat `[{allowance_id, amount, berlaku_mulai}]`.

    Entri `raw` ditambahkan ke riwayat `lama`; entri dengan (komponen, tanggal berlaku) yang sama diganti.
    Tanpa `berlaku_mulai` → awal periode gaji berikutnya (tanggal 26; keputusan owner: perubahan nominal tanpa
    tanggal mulai berlaku periode berikutnya)."""
    from core.workdays import awal_periode_berikut
    out = {(k.get("allowance_id"), str(k.get("berlaku_mulai") or "")): dict(k)
           for k in (lama or []) if isinstance(k, dict) and k.get("allowance_id")}
    for i, k in enumerate(raw or [], start=1):
        aid = (k or {}).get("allowance_id")
        if not aid:
            raise HTTPException(400, f"Komponen ke-{i}: pilih komponen gajinya.")
        try:
            amount = float(k.get("amount") or 0)
        except (TypeError, ValueError):
            raise HTTPException(400, f"Komponen ke-{i}: nominal harus berupa angka.")
        if amount < 0:
            raise HTTPException(400, f"Komponen ke-{i}: nominal tidak boleh minus.")
        mulai = str(k.get("berlaku_mulai") or "").strip()[:10]
        if mulai:
            try:
                date.fromisoformat(mulai)
            except ValueError:
                raise HTTPException(400, f"Komponen ke-{i}: tanggal berlaku tidak valid.")
        else:
            mulai = awal_periode_berikut(hari_ini, hari_cutoff).isoformat()
        out[(aid, mulai)] = {"allowance_id": aid, "amount": amount, "berlaku_mulai": mulai}
    return sorted(out.values(), key=lambda k: (str(k["allowance_id"]), str(k["berlaku_mulai"])))


async def _jaga_komponen_final(db, existing: dict, raw: list) -> None:
    """Tinjauan 30 Nov: nominal yang berlaku sejak tanggal yang SUDAH dibayar di gaji final tidak boleh diubah atau
    dihapus (riwayat gaji final tetap bisa dijelaskan); perubahan = nominal baru dengan tanggal berlaku."""
    lama = [k for k in (existing.get("komponen") or []) if isinstance(k, dict) and k.get("allowance_id")]
    if not lama:
        return
    slips = await db.rahaza_payslips.find({"employee_id": existing.get("employee_id")},
                                          {"_id": 0, "run_id": 1, "period_to": 1}).to_list(400)
    ids = list({s.get("run_id") for s in slips if s.get("run_id")})
    final = {r["id"] for r in await db.rahaza_payroll_runs.find(
        {"id": {"$in": ids}, "status": "finalized"}, {"_id": 0, "id": 1}).to_list(len(ids) or 1)} if ids else set()
    batas = max((str(s.get("period_to") or "")[:10] for s in slips if s.get("run_id") in final), default="")
    if not batas:
        return
    baru = {(k.get("allowance_id"), str(k.get("berlaku_mulai") or "")[:10], float(k.get("amount") or 0))
            for k in raw or [] if isinstance(k, dict)}
    nama = {a["allowance_id"]: a.get("name") async for a in db.da_payroll_allowances.find(
        {"allowance_id": {"$in": [k["allowance_id"] for k in lama]}}, {"_id": 0, "allowance_id": 1, "name": 1})}
    for k in lama:
        mulai = str(k.get("berlaku_mulai") or "")[:10]
        if mulai and mulai > batas:
            continue
        if (k["allowance_id"], mulai, float(k.get("amount") or 0)) not in baru:
            raise HTTPException(400, (
                f"Nominal {nama.get(k['allowance_id']) or 'komponen'} yang berlaku sejak {mulai or 'awal'} sudah dipakai di "
                "gaji final, jadi tidak bisa diubah atau dihapus. Tambahkan nominal baru dengan tanggal berlaku."))


async def _isian_komponen(db, body: dict, existing: Optional[dict]) -> dict:
    """Isian baru profil (komponen per staf, kelompok aturan) — HANYA bila dikirim; layar lama tidak menghapusnya."""
    from utils.waktu import today_wib
    out: dict = {}
    if "komponen" in body:
        raw = body.get("komponen") or []
        ids = {k.get("allowance_id") for k in raw if isinstance(k, dict) and k.get("allowance_id")}
        if ids:
            ada = {a["allowance_id"] async for a in db.da_payroll_allowances.find(
                {"allowance_id": {"$in": list(ids)}}, {"_id": 0, "allowance_id": 1})}
            hilang = ids - ada
            if hilang:
                raise HTTPException(400, "Komponen gaji yang dipilih tidak ditemukan. Muat ulang halaman.")
        if body.get("komponen_ganti_semua") and existing:
            await _jaga_komponen_final(db, existing, raw)
        lama = [] if body.get("komponen_ganti_semua") else (existing or {}).get("komponen") or []
        from core.workdays import hari_cutoff
        out["komponen"] = _normalisasi_komponen(raw, lama, hari_ini=today_wib(), hari_cutoff=await hari_cutoff(db))
    if "rule_group_id" in body:
        gid = (body.get("rule_group_id") or "").strip() or None
        if gid and gid != "umum" and not await db.rahaza_payroll_rule_groups.find_one({"id": gid}, {"_id": 0, "id": 1}):
            raise HTTPException(400, "Kelompok aturan tidak ditemukan.")
        out["rule_group_id"] = None if gid == "umum" else gid
    return out


def _normalize_profile(body: dict) -> dict:
    pay_scheme = (body.get("pay_scheme") or "monthly").lower()
    period_type = (body.get("period_type") or "monthly").lower()
    if pay_scheme not in VALID_SCHEMES:
        raise HTTPException(400, f"pay_scheme harus salah satu: {VALID_SCHEMES}")
    if period_type not in VALID_PERIOD_TYPES:
        raise HTTPException(400, f"period_type harus salah satu: {VALID_PERIOD_TYPES}")
    cutoff = body.get("cutoff_config") or {}
    # Defaults
    if period_type == "weekly" and "week_start_day" not in cutoff:
        cutoff["week_start_day"] = 1  # Monday
    if period_type == "monthly" and "start_day" not in cutoff:
        cutoff["start_day"] = 1  # 1st of month
    # Validate ranges
    wsd = cutoff.get("week_start_day")
    if wsd is not None and (not isinstance(wsd, int) or not (0 <= wsd <= 6)):
        raise HTTPException(400, "week_start_day harus 0..6 (0=Senin..6=Minggu)")
    sd = cutoff.get("start_day")
    if sd is not None and (not isinstance(sd, int) or not (1 <= sd <= 28)):
        raise HTTPException(400, "start_day harus 1..28")
    pcs_rates = body.get("pcs_process_rates") or []
    norm_pcs_rates = []
    for r in pcs_rates:
        if not r.get("process_id"):
            continue
        norm_pcs_rates.append({
            "process_id": r["process_id"],
            "process_code": (r.get("process_code") or "").upper(),
            "rate": float(r.get("rate") or 0),
        })
    return {
        "employee_id": body.get("employee_id"),
        "pay_scheme": pay_scheme,
        "period_type": period_type,
        "cutoff_config": cutoff,
        "base_rate": float(body.get("base_rate") or 0),
        "overtime_rate": float(body.get("overtime_rate") or 0),
        "pcs_process_rates": norm_pcs_rates,
        "notes": body.get("notes") or "",
    }


@router.post("/payroll-profiles")
async def upsert_profile(request: Request):
    user = await _require_hr(request)
    db = get_db()
    body = await request.json()
    emp_id = body.get("employee_id")
    if not emp_id:
        raise HTTPException(400, "employee_id wajib.")
    emp = await db.rahaza_employees.find_one({"id": emp_id}, {"_id": 0})
    if not emp:
        raise HTTPException(404, f"Pegawai dengan id={emp_id} tidak ditemukan.")
    doc = _normalize_profile(body)
    existing = await db.rahaza_payroll_profiles.find_one({"employee_id": emp_id, "active": True}, {"_id": 0})
    _keep_unused_period(doc, body, existing)   # HR2
    doc.update(await _isian_komponen(db, body, existing))   # 30 Nov 2026: komponen per staf + kelompok aturan
    if existing:
        doc = _manual_rate_edit(existing, doc, body.get("effective_from"))
    now = _now()
    doc.update({
        "active": True,
        "updated_at": now,
        "updated_by": user["id"],
        "updated_by_name": user.get("name", ""),
    })
    if existing:
        await db.rahaza_payroll_profiles.update_one({"id": existing["id"]}, {"$set": doc})
        out = await db.rahaza_payroll_profiles.find_one({"id": existing["id"]}, {"_id": 0})
    else:
        doc["id"] = _uid()
        doc["created_at"] = now
        doc["created_by"] = user["id"]
        doc["created_by_name"] = user.get("name", "")
        await db.rahaza_payroll_profiles.insert_one(doc)
        out = await db.rahaza_payroll_profiles.find_one({"id": doc["id"]}, {"_id": 0})
    await log_activity(user["id"], user.get("name", ""), "upsert", "rahaza.payroll_profile", emp_id)
    out["employee_code"] = emp.get("employee_code")
    out["employee_name"] = emp.get("name")
    return serialize_doc(out)


@router.put("/payroll-profiles/{pid}")
async def update_profile(pid: str, request: Request):
    user = await _require_hr(request)
    db = get_db()
    existing = await db.rahaza_payroll_profiles.find_one({"id": pid}, {"_id": 0})
    if not existing:
        raise HTTPException(404, "Profile tidak ditemukan.")
    body = await request.json()
    body["employee_id"] = existing["employee_id"]  # cannot change
    doc = _manual_rate_edit(existing, _keep_unused_period(_normalize_profile(body), body, existing),
                            body.get("effective_from"))
    doc.update(await _isian_komponen(db, body, existing))   # 30 Nov 2026: komponen per staf + kelompok aturan
    doc.update({
        "updated_at": _now(),
        "updated_by": user["id"],
        "updated_by_name": user.get("name", ""),
    })
    await db.rahaza_payroll_profiles.update_one({"id": pid}, {"$set": doc})
    out = await db.rahaza_payroll_profiles.find_one({"id": pid}, {"_id": 0})
    return serialize_doc(out)


@router.delete("/payroll-profiles/{pid}")
async def delete_profile(pid: str, request: Request, hard: bool = False):
    """Tanpa `hard`: nonaktifkan (perilaku lama — dulu layar menyebutnya "Hapus"). `?hard=true` (10 Nov 2026, owner
    "master data bisa dihapus"): hapus permanen bila karyawannya belum pernah digaji (slip gaji) dan belum punya
    penyesuaian gaji; selain itu 409 dan layar menawarkan Nonaktifkan."""
    user = await _require_hr(request)
    db = get_db()
    if hard:
        from core.hapus_master import hitung_pemakaian, tolak_bila_dipakai
        prof = await db.rahaza_payroll_profiles.find_one({"id": pid}, {"_id": 0})
        if not prof:
            raise HTTPException(404, "Profil gaji tidak ditemukan.")
        eid = prof.get("employee_id")
        emp = await db.rahaza_employees.find_one({"id": eid}, {"_id": 0, "name": 1, "employee_code": 1}) if eid else None
        nama = (emp or {}).get("name") or (emp or {}).get("employee_code") or ""
        cek = [("slip gaji", "rahaza_payslips", {"employee_id": eid}),
               ("penyesuaian gaji", "rahaza_salary_adjustments", {"employee_id": eid})] if eid else []
        tolak_bila_dipakai("Profil gaji", nama, await hitung_pemakaian(db, cek))
        await db.rahaza_payroll_profiles.delete_one({"id": pid})
        await log_activity(user["id"], user.get("name", ""), "delete", "rahaza.payroll_profile", f"{eid} {nama}")
        return {"status": "deleted", "deleted": True}
    res = await db.rahaza_payroll_profiles.update_one({"id": pid, "active": True}, {"$set": {"active": False, "updated_at": _now(), "updated_by": user["id"]}})
    if res.matched_count == 0:
        raise HTTPException(404, "Profile tidak ditemukan atau sudah nonaktif.")
    return {"status": "deleted"}


# ╔══════════════════════════════════════════════════════════════════════════╗
# ║ FASE 8c — PAYROLL RUN & PAYSLIP                                           ║
# ╚══════════════════════════════════════════════════════════════════════════╝

def _to_date(s: str) -> date:
    return datetime.strptime(s, "%Y-%m-%d").date()


def _date_range_filter(from_iso: str, to_iso: str) -> dict:
    return {"$gte": from_iso, "$lte": to_iso}


async def _generate_run_number(db) -> str:
    # RC-5 fix: atomic race-safe numbering (was count_documents()+1)
    from utils.counters import gen_prefixed_number
    today = today_wib().strftime("%Y%m%d")
    return await gen_prefixed_number(db, "rahaza_payroll_runs", "run_number", f"PR-{today}-", 3)


# FASE 15 — fungsi `_compute_payslip_for_employee` DIHAPUS dari modul ini.
# Dulu ada DUA versi bernama sama: yang di sini punya PPh21/BPJS/LWOP tapi TIDAK
# PERNAH DIPANGGIL, sementara `rahaza_payroll_runs.py` memakai versi di
# `rahaza_payroll_shared.py` yang TIDAK punya pajak/BPJS ⇒ potongan pajak & BPJS
# hilang dari payroll run sungguhan. Sekarang SSOT-nya satu, di shared.py
# (sudah diimpor di baris `from routes.rahaza_payroll_shared import ...` di atas).


