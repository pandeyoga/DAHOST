"""API Aturan Kehadiran & Potongan Gaji (30 Nov 2026, keputusan owner).

Owner: aturan potongan (terlambat, izin, sakit, alpa, setengah hari, hari tanpa catatan) harus bisa diatur HR dan
pemegang izin, per kelompok staf, mudah disesuaikan, dan dampaknya terlihat sebelum disimpan. Centang sendiri:
"Aturan Kehadiran & Potongan Gaji" (Lihat / Ubah) — tidak ikut terbuka dari centang Penggajian.

  GET  /api/rahaza/payroll-attendance-rules                     kelompok + versi berlaku + shift (toleransi) + bawaan
  POST /api/rahaza/payroll-attendance-rules/groups              kelompok baru (salinan aturan Umum)        [Ubah]
  GET  /api/rahaza/payroll-attendance-rules/{group_id}/versions riwayat versi
  PUT  /api/rahaza/payroll-attendance-rules/{group_id}          simpan versi {aturan, berlaku_mulai}       [Ubah]
  POST /api/rahaza/payroll-attendance-rules/preview             contoh hitung (tanpa basis data)
  POST /api/rahaza/payroll-attendance-rules/{group_id}/impact-preview   dampak aturan draf ke gaji periode (tanpa menulis)

Penyimpanan berversi: `core.aturan_kehadiran_simpan`; rumus: `core.aturan_kehadiran`; mesin gaji satu-satunya:
`routes.rahaza_payroll_shared._compute_payslip_for_employee` (dipakai pratinjau dampak dengan `aturan_override`).
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from auth import log_activity, require_auth, serialize_doc
from core import aturan_kehadiran as ak
from core import aturan_kehadiran_simpan as simpan
from core.authz import boleh_centang, wajib_centang
from database import get_db
from routes.rahaza_payroll_shared import PAYROLL_HR_ROLES, can_view_payroll_detail

router = APIRouter(prefix="/api/rahaza/payroll-attendance-rules", tags=["rahaza-payroll-aturan-kehadiran"])

KUNCI_LIHAT = ("mod.hr_payroll_rules.view", "hr.payroll_rules.view", "hr.payroll_rules.manage")
KUNCI_UBAH = ("mod.hr_payroll_rules.edit", "hr.payroll_rules.manage")


async def _log(user: dict, aksi: str, ket: str):
    await log_activity(user.get("id"), user.get("name", ""), aksi, "rahaza.payroll_attendance_rules", ket)


async def _pengguna(request: Request, *, ubah: bool = False) -> dict:
    user = await require_auth(request)
    return wajib_centang(user, *(KUNCI_UBAH if ubah else KUNCI_LIHAT), peran_lama=PAYROLL_HR_ROLES,
                         apa="mengubah aturan kehadiran & potongan gaji" if ubah else
                         "melihat aturan kehadiran & potongan gaji")


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except Exception:  # noqa: BLE001 — tanpa isi
        b = None
    return b if isinstance(b, dict) else {}


def _400(fn, *a, **k):
    try:
        return fn(*a, **k)
    except ValueError as e:
        raise HTTPException(400, str(e))


async def _bulan_gaji_berjalan(db) -> str:
    from core.workdays import bulan_gaji_dari, hari_cutoff
    from utils.waktu import today_wib
    return bulan_gaji_dari(today_wib(), await hari_cutoff(db))


@router.get("")
async def daftar(request: Request):
    user = await _pengguna(request)
    db = get_db()
    bulan = await _bulan_gaji_berjalan(db)
    kelompok = await simpan.daftar_kelompok(db)
    ids = {k["id"] for k in kelompok}
    jumlah: dict = {}
    async for p in db.rahaza_payroll_profiles.find({"active": True}, {"_id": 0, "rule_group_id": 1}):
        gid = p.get("rule_group_id") if p.get("rule_group_id") in ids else simpan.KELOMPOK_UMUM
        jumlah[gid] = jumlah.get(gid, 0) + 1
    out = []
    for k in kelompok:
        berlaku = await simpan.aturan_berlaku(db, k["id"], bulan)
        out.append({**k, "jumlah_staf": jumlah.get(k["id"], 0), "versi_berlaku": berlaku["versi_id"],
                    "aturan_berlaku": berlaku["aturan"]})
    from core.attendance_rules import _grace_of   # toleransi telat = isian shift (satu sumber)
    from utils.employee_identity import DEFAULT_GRACE_MINUTES
    shift = []
    async for s in db.rahaza_shifts.find({"active": {"$ne": False}}, {"_id": 0}):
        g = _grace_of(s)
        shift.append({"kode": s.get("code"), "nama": s.get("name"),
                      "toleransi_menit": int(g if g is not None else DEFAULT_GRACE_MINUTES)})
    from core.workdays import get_work_calendar, hari_cutoff, holiday_set, periode_gaji, working_days_between
    pf, pt = periode_gaji(bulan, await hari_cutoff(db))
    cal = await get_work_calendar(db)
    hari_kerja = len(working_days_between(pf, pt, cal["off_weekdays"], await holiday_set(db, pf, pt)))
    return serialize_doc({"bulan_gaji": bulan, "periode": {"dari": pf, "sampai": pt, "hari_kerja": hari_kerja},
                          "kelompok": out, "shift": shift, "aturan_bawaan": ak.DEFAULT_ATURAN,
                          "label_baris": ak.LABEL_BARIS,
                          "boleh_ubah": boleh_centang(user, *KUNCI_UBAH, peran_lama=PAYROLL_HR_ROLES),
                          "boleh_lihat_dampak": can_view_payroll_detail(user)})


@router.post("/groups")
async def buat_kelompok(request: Request):
    user = await _pengguna(request, ubah=True)
    b = await _body(request)
    try:
        k = await simpan.buat_kelompok(get_db(), b.get("nama") or "", user)
    except ValueError as e:
        raise HTTPException(400, str(e))
    await _log(user, "create_group", k["nama"])
    return serialize_doc(k)


@router.get("/{group_id}/versions")
async def daftar_versi(group_id: str, request: Request):
    await _pengguna(request)
    db = get_db()
    bulan = await _bulan_gaji_berjalan(db)
    berlaku = await simpan.aturan_berlaku(db, group_id, bulan)
    rows = await simpan.daftar_versi(db, group_id)
    for r in rows:
        r["berlaku_sekarang"] = r.get("id") == berlaku["versi_id"]
    return serialize_doc({"group_id": group_id, "versi": rows})


@router.put("/{group_id}")
async def simpan_aturan(group_id: str, request: Request):
    user = await _pengguna(request, ubah=True)
    b = await _body(request)
    try:
        v = await simpan.simpan_versi(get_db(), group_id, b.get("aturan") or {}, b.get("berlaku_mulai"), user)
    except ValueError as e:
        raise HTTPException(400, str(e))
    await _log(user, "save_version", f"{group_id} mulai {v.get('berlaku_mulai') or 'semua periode'}")
    return serialize_doc(v)


@router.post("/preview")
async def preview(request: Request):
    """Contoh hitung untuk panel layar: gaji per hari, upah per menit, potongan telat, potongan per baris."""
    await _pengguna(request)
    b = await _body(request)
    aturan = _400(ak.normalisasi, b.get("aturan") or {})
    try:
        dasar = float(b.get("gaji_pokok") or 0) + float(b.get("komponen_harian_rp") or 0)
        hari = int(b.get("hari_kerja") or 0)
        menit = int(b.get("menit_telat") or 0)
    except (TypeError, ValueError):
        raise HTTPException(400, "Isian contoh hitung harus berupa angka.")
    gh = ak.gaji_harian(dasar, hari)
    per_baris = {nama: ak.efek_kejadian(nama, aturan, gh)["potong_rp"] for nama in ak.BARIS}
    per_baris["tanpa_catatan"] = ak.efek_kejadian("tanpa_catatan", aturan, gh)["potong_rp"]
    return {"gaji_harian": round(gh), "upah_menit": round(ak.upah_menit(gh, aturan["jam_kerja_per_hari"]), 2),
            "potong_telat": ak.potong_telat(menit, aturan, gh), "per_baris": per_baris}


@router.post("/{group_id}/impact-preview")
async def dampak(group_id: str, request: Request):
    """Gaji bersih per staf kelompok ini untuk periode berjalan: aturan sekarang vs aturan draf. Tidak menulis."""
    user = await _pengguna(request)
    if not can_view_payroll_detail(user):
        raise HTTPException(403, "Dampak per staf memuat gaji per orang — butuh centang Ubah Penggajian.")
    b = await _body(request)
    aturan = _400(ak.normalisasi, b.get("aturan") or {})
    pf, pt = str(b.get("period_from") or "")[:10], str(b.get("period_to") or "")[:10]
    if len(pf) != 10 or len(pt) != 10 or pf > pt:
        raise HTTPException(400, "Periode gaji tidak valid.")
    from routes.rahaza_payroll_shared import _compute_payslip_for_employee, employee_is_active
    db = get_db()
    rows, sekarang, baru = [], 0.0, 0.0
    async for prof in db.rahaza_payroll_profiles.find({"active": True}, {"_id": 0}):
        if await simpan.kelompok_profil(db, prof) != group_id:
            continue
        emp = await db.rahaza_employees.find_one({"id": prof.get("employee_id")}, {"_id": 0})
        if not emp or not employee_is_active(emp):
            continue
        a = await _compute_payslip_for_employee(db, prof, pf, pt, emp)
        n = await _compute_payslip_for_employee(db, prof, pf, pt, emp, aturan_override=aturan)
        rows.append({"employee_id": emp.get("id"), "nama": emp.get("name") or "", "kode": emp.get("employee_code"),
                     "bersih_sekarang": round(a["net_pay"]), "bersih_baru": round(n["net_pay"]),
                     "selisih": round(n["net_pay"]) - round(a["net_pay"]),
                     "potongan_baru": round(n["deductions_total"])})
        sekarang += a["net_pay"]
        baru += n["net_pay"]
    rows.sort(key=lambda r: (-abs(r["selisih"]), r["nama"]))
    return {"group_id": group_id, "period_from": pf, "period_to": pt, "staf": rows,
            "total_sekarang": round(sekarang), "total_baru": round(baru), "total_selisih": round(baru - sekarang)}
