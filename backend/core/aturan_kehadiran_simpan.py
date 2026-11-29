"""Aturan kehadiran & potongan — penyimpanan BERVERSI per KELOMPOK staf (30 Nov 2026, keputusan owner).

Owner: aturan boleh berbeda per kelompok staf (mis. Produksi, Kantor, Online shop) dan belum final, jadi setiap
perubahan disimpan sebagai VERSI baru yang berlaku mulai bulan gaji tertentu (bulan `period_to` run). Gaji yang
sudah final tidak pernah dihitung ulang; koreksi sesudah final memakai versi yang tercatat di slip asalnya.

Koleksi:
  rahaza_payroll_rule_groups  {id, nama, aktif, created_at, created_by, created_by_name}
                              Kelompok "umum" tidak disimpan (selalu ada, bawaan untuk staf tanpa kelompok).
  rahaza_payroll_rule_sets    {id, group_id, berlaku_mulai ('YYYY-MM' | None = semua bulan), aturan,
                               created_at, created_by, created_by_name, diganti_oleh}
                              Dokumen versi TIDAK pernah diubah isinya: menyimpan ulang bulan yang sama membuat dokumen
                              baru dan menandai yang lama `diganti_oleh` (slip lama tetap bisa membaca versinya).
Staf → kelompok: `rahaza_payroll_profiles.rule_group_id` (kosong / kelompok tidak ada → Umum).
Sebelum ada versi apa pun, aturan dibaca dari pengaturan lama `late_penalty`/`attendance_bonus` (konversi setara).
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Optional

from core import aturan_kehadiran as ak

GROUPS = "rahaza_payroll_rule_groups"
SETS = "rahaza_payroll_rule_sets"
KELOMPOK_UMUM = "umum"
_BULAN_RX = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _now():
    return datetime.now(timezone.utc)


def _umum() -> dict:
    return {"id": KELOMPOK_UMUM, "nama": "Umum", "bawaan": True, "aktif": True}


async def daftar_kelompok(db) -> list:
    rows = [r async for r in db.rahaza_payroll_rule_groups.find({"aktif": {"$ne": False}}, {"_id": 0})]
    rows = [r for r in rows if r.get("id") != KELOMPOK_UMUM]
    return [_umum()] + sorted(rows, key=lambda r: str(r.get("nama") or "").lower())


async def _kelompok_ada(db, group_id: str) -> bool:
    if group_id == KELOMPOK_UMUM:
        return True
    return bool(await db.rahaza_payroll_rule_groups.find_one({"id": group_id, "aktif": {"$ne": False}}, {"_id": 0, "id": 1}))


async def kelompok_profil(db, profile: Optional[dict]) -> str:
    """Kelompok aturan dari dokumen Profil Gaji; kosong / kelompok tidak ada atau nonaktif → Umum."""
    gid = (profile or {}).get("rule_group_id")
    if not gid or not await _kelompok_ada(db, gid):
        return KELOMPOK_UMUM
    return gid


async def kelompok_staf(db, employee_id: str) -> str:
    prof = await db.rahaza_payroll_profiles.find_one({"employee_id": employee_id, "active": True},
                                                      {"_id": 0, "rule_group_id": 1})
    return await kelompok_profil(db, prof)


async def _versi_terbaru(db, group_id: str, bulan_gaji: str) -> Optional[dict]:
    rows = [r async for r in db.rahaza_payroll_rule_sets.find({"group_id": group_id}, {"_id": 0})]
    cocok = [r for r in rows if not r.get("diganti_oleh")
             and (not r.get("berlaku_mulai") or str(r["berlaku_mulai"]) <= str(bulan_gaji))]
    if not cocok:
        return None
    return max(cocok, key=lambda r: (str(r.get("berlaku_mulai") or ""), str(r.get("created_at") or "")))


async def aturan_berlaku(db, group_id: str, bulan_gaji: str) -> dict:
    """{"aturan", "versi_id", "group_id"} untuk staf kelompok `group_id` pada bulan gaji `YYYY-MM`.

    Urutan: versi kelompok itu → versi Umum → konversi pengaturan lama → bawaan."""
    gid = group_id or KELOMPOK_UMUM
    v = await _versi_terbaru(db, gid, bulan_gaji)
    if v is None and gid != KELOMPOK_UMUM:
        v = await _versi_terbaru(db, KELOMPOK_UMUM, bulan_gaji)
    if v is not None:
        return {"aturan": ak.normalisasi(v.get("aturan")), "versi_id": v["id"], "group_id": gid}
    late = await db.rahaza_payroll_settings.find_one({"key": "late_penalty"}, {"_id": 0})
    bonus = await db.rahaza_payroll_settings.find_one({"key": "attendance_bonus"}, {"_id": 0})
    return {"aturan": ak.dari_pengaturan_lama(late, bonus), "versi_id": None, "group_id": gid}


async def ambil_versi(db, versi_id: str) -> Optional[dict]:
    if not versi_id:
        return None
    return await db.rahaza_payroll_rule_sets.find_one({"id": versi_id}, {"_id": 0})


async def daftar_versi(db, group_id: str) -> list:
    rows = [r async for r in db.rahaza_payroll_rule_sets.find({"group_id": group_id}, {"_id": 0})]
    return sorted(rows, key=lambda r: (str(r.get("berlaku_mulai") or ""), str(r.get("created_at") or "")),
                  reverse=True)


async def simpan_versi(db, group_id: str, aturan: dict, berlaku_mulai: Optional[str], user: dict) -> dict:
    """Versi baru (aturan dinormalisasi). Bulan sama dengan versi aktif → versi lama ditandai `diganti_oleh`."""
    gid = group_id or KELOMPOK_UMUM
    if not await _kelompok_ada(db, gid):
        raise ValueError("Kelompok aturan tidak ditemukan.")
    bulan = (str(berlaku_mulai).strip() or None) if berlaku_mulai else None
    if bulan is not None and not _BULAN_RX.match(bulan):
        raise ValueError("Bulan berlaku harus berformat tahun-bulan, mis. 2026-12.")
    doc = {"id": str(uuid.uuid4()), "group_id": gid, "berlaku_mulai": bulan, "aturan": ak.normalisasi(aturan),
           "created_at": _now(), "created_by": (user or {}).get("id"), "created_by_name": (user or {}).get("name", ""),
           "diganti_oleh": None}
    await db.rahaza_payroll_rule_sets.insert_one(doc)
    await db.rahaza_payroll_rule_sets.update_many({"group_id": gid, "berlaku_mulai": bulan, "diganti_oleh": None, "id": {"$ne": doc["id"]}},
                               {"$set": {"diganti_oleh": doc["id"]}})
    doc.pop("_id", None)
    return doc


async def buat_kelompok(db, nama: str, user: dict, *, bulan_gaji: Optional[str] = None) -> dict:
    """Kelompok baru; versi pertamanya (berlaku semua bulan) = salinan aturan Umum yang berlaku sekarang."""
    nama = (nama or "").strip()
    if not nama:
        raise ValueError("Nama kelompok wajib diisi.")
    ada = [k for k in await daftar_kelompok(db) if str(k.get("nama") or "").strip().lower() == nama.lower()]
    if ada:
        raise ValueError(f"Kelompok '{nama}' sudah ada.")
    if bulan_gaji is None:
        from utils.waktu import today_wib
        bulan_gaji = today_wib().strftime("%Y-%m")
    k = {"id": f"kel-{uuid.uuid4().hex[:8]}", "nama": nama, "aktif": True, "created_at": _now(),
         "created_by": (user or {}).get("id"), "created_by_name": (user or {}).get("name", "")}
    await db.rahaza_payroll_rule_groups.insert_one(k)
    k.pop("_id", None)
    umum = await aturan_berlaku(db, KELOMPOK_UMUM, bulan_gaji)
    await simpan_versi(db, k["id"], umum["aturan"], None, user)
    return k
