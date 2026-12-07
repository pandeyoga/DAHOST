"""routes/marketing_settings.py — setelan Portal Marketing.

Bulan Marketing (keputusan pengguna 7 Des 2026: "marketing cutoff setiap tanggal 1 juga, dan sekarang cutoff bisa di
adjust tanggalnya di pengaturan"):
* ``GET  /api/marketing/settings/bulan`` — aturan tanggal mulai berversi + bulan berjalan (terbuka untuk semua
  pengguna yang masuk: dipakai semua layar yang menampilkan bulan Marketing).
* ``PUT  /api/marketing/settings/bulan`` — atur tanggal mulai, berlaku mulai bulan tertentu (centang
  Target & Anggaran · Ubah). Hanya bulan SESUDAH bulan Marketing berjalan, supaya angka bulan yang sedang
  berjalan dan bulan lama tidak berubah.
Aturan rumusnya ada di ``core/bulan_marketing.py``.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from auth import log_activity, require_auth
from core import bulan_marketing as _bulan
from database import get_db
from utils.waktu import today_wib

router = APIRouter(prefix="/api/marketing/settings", tags=["marketing-settings"])


def _hari_ini() -> date:
    return today_wib()


class UbahBulan(BaseModel):
    hari_mulai: int
    berlaku_mulai: str


def _sekarang() -> dict:
    y, m = _bulan.bulan_berjalan(_hari_ini())
    dari, sampai = _bulan.rentang(y, m)
    return {"periode": f"{y:04d}-{m:02d}", "dari": dari, "sampai": sampai, "label": _bulan.label(y, m)}


def _riwayat(doc: dict | None) -> list:
    out = []
    for r in (doc or {}).get("riwayat") or []:
        r = dict(r)
        if isinstance(r.get("pada"), datetime):
            r["pada"] = r["pada"].isoformat()
        out.append(r)
    return out


@router.get("/bulan")
async def baca_bulan(request: Request):
    await require_auth(request)
    db = get_db()
    doc = await db[_bulan.KOLEKSI].find_one({"id": _bulan.ID_SETELAN}, {"_id": 0})
    await _bulan.muat(db)
    return {"versi": _bulan.versi_aktif(), "sekarang": _sekarang(), "riwayat": _riwayat(doc)}


@router.put("/bulan")
async def ubah_bulan(body: UbahBulan, request: Request):
    user = await require_auth(request)
    db = get_db()
    berjalan = _sekarang()["periode"]
    mulai = str(body.berlaku_mulai or "")[:7]
    try:
        _bulan.normalisasi_versi([{"berlaku_mulai": mulai, "hari_mulai": body.hari_mulai}])
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    if mulai <= berjalan:
        raise HTTPException(409, "Bulan yang sedang berjalan atau sudah lewat tidak bisa diubah — "
                                 "pilih bulan berikutnya.")
    doc = await db[_bulan.KOLEKSI].find_one({"id": _bulan.ID_SETELAN}, {"_id": 0}) or {}
    lama = doc.get("versi") or list(_bulan.VERSI_BAWAAN)
    try:
        lama = _bulan.normalisasi_versi(lama)
    except ValueError:
        lama = list(_bulan.VERSI_BAWAAN)
    versi = _bulan.normalisasi_versi([v for v in lama if v["berlaku_mulai"] != mulai]
                                     + [{"berlaku_mulai": mulai, "hari_mulai": int(body.hari_mulai)}])
    now = datetime.now(timezone.utc)
    catat = {"pada": now, "oleh": user.get("id"), "oleh_nama": user.get("name") or user.get("email") or "",
             "berlaku_mulai": mulai, "hari_mulai": int(body.hari_mulai)}
    if doc:
        await db[_bulan.KOLEKSI].update_one({"id": _bulan.ID_SETELAN}, {
            "$set": {"versi": versi, "updated_at": now, "updated_by": user.get("id")},
            "$push": {"riwayat": catat}})
    else:
        await db[_bulan.KOLEKSI].insert_one({"id": _bulan.ID_SETELAN, "versi": versi, "riwayat": [catat],
                                             "created_at": now, "updated_at": now, "updated_by": user.get("id")})
    _bulan.atur_versi(versi)
    await log_activity(user.get("id"), user.get("name", ""), "ubah_bulan_marketing", "marketing_settings",
                       f"Bulan Marketing mulai tanggal {int(body.hari_mulai)}, berlaku mulai {mulai}")
    baru = await db[_bulan.KOLEKSI].find_one({"id": _bulan.ID_SETELAN}, {"_id": 0})
    return {"versi": _bulan.versi_aktif(), "sekarang": _sekarang(), "riwayat": _riwayat(baru)}
