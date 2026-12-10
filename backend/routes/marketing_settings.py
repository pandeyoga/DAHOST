"""routes/marketing_settings.py — setelan Portal Marketing.

Bulan Marketing (keputusan pengguna 7 Des 2026: "marketing cutoff setiap tanggal 1 juga, dan sekarang cutoff bisa di
adjust tanggalnya di pengaturan"):
* ``GET  /api/marketing/settings/bulan`` — aturan tanggal mulai berversi + bulan berjalan (terbuka untuk semua
  pengguna yang masuk: dipakai semua layar yang menampilkan bulan Marketing).
* ``PUT  /api/marketing/settings/bulan`` — atur tanggal mulai, berlaku mulai bulan tertentu (centang
  Target & Anggaran · Ubah). Hanya bulan SESUDAH bulan Marketing berjalan, supaya angka bulan yang sedang
  berjalan dan bulan lama tidak berubah.
Aturan rumusnya ada di ``core/bulan_marketing.py``.

Periode anggaran Marketing (keputusan pemilik 10 Des 2026: tanggal bebas, diatur di pengaturan oleh yang diberi
akses, untuk semua toko, mulai Desember 2026):
* ``GET  /api/marketing/settings/periode?bulan=YYYY-MM`` — periode satu bulan Marketing (diatur / bawaan / minggu
  Senin lama) + celah + riwayat + kunci lama yang masih punya data. Terbuka untuk semua pengguna yang masuk.
* ``GET  /api/marketing/settings/periode/sekitar?tanggal=YYYY-MM-DD`` — periode tanggal itu + sebelum/sesudahnya.
* ``PUT  /api/marketing/settings/periode`` — simpan daftar periode satu bulan (centang Periode Marketing · Ubah).
Aturan rumusnya ada di ``core/periode_anggaran.py``.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from auth import log_activity, require_auth
from core import bulan_marketing as _bulan
from core import marketing_cycle as _cycle
from core import periode_anggaran as _periode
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


# ── Periode anggaran Marketing (10 Des 2026) ────────────────────────────────────────────────────────────────────
_RX_BULAN = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


class BarisPeriode(BaseModel):
    dari: str
    sampai: str


class UbahPeriode(BaseModel):
    bulan: str
    periode: List[BarisPeriode]


def _bulan_sah(bulan: Optional[str]) -> str:
    ym = str(bulan or "").strip()[:7]
    if not ym:
        y, m = _bulan.bulan_berjalan(_hari_ini())
        return f"{y:04d}-{m:02d}"
    if not _RX_BULAN.match(ym):
        raise HTTPException(422, "Bulan harus berbentuk tahun-bulan, mis. 2026-12.")
    return ym


async def _isi_periode(db, ym: str) -> dict:
    doc = await _periode.baca_dokumen(db, ym)
    isi = _periode.susun_bulan(ym, doc)
    hari_lama = await _periode.hari_lama(db)
    lama = []
    for k in await _periode.kunci_lama(db, ym):
        a, b = await _periode.rentang(db, k, hari_lama)
        lama.append({"dari": a, "sampai": b, "label": _periode.label(a, b)})
    berjalan = await _periode.berjalan(db, _hari_ini())
    bawaan = [{"dari": a.isoformat(), "sampai": b.isoformat()} for a, b in _periode.bawaan(ym)]
    return {**isi, "lama": lama, "riwayat": _riwayat(doc), "bawaan": bawaan,
            "boleh_diatur": not _periode.pakai_minggu_senin(ym),
            "berjalan": berjalan if berjalan.get("bulan") == ym else None,
            "mulai_bulan": _periode.MULAI_BULAN}


@router.get("/periode")
async def baca_periode(request: Request, bulan: Optional[str] = Query(None, description="YYYY-MM; kosong = bulan berjalan")):
    await require_auth(request)
    return await _isi_periode(get_db(), _bulan_sah(bulan))


@router.get("/periode/sekitar")
async def periode_sekitar(request: Request, tanggal: Optional[str] = Query(None, description="YYYY-MM-DD; kosong = hari ini")):
    await require_auth(request)
    try:
        return await _periode.tetangga(get_db(), tanggal or _hari_ini().isoformat())
    except ValueError as e:
        raise HTTPException(422, str(e)) from None


@router.put("/periode")
async def ubah_periode(body: UbahPeriode, request: Request):
    user = await require_auth(request)
    db = get_db()
    ym = _bulan_sah(body.bulan)
    if _periode.pakai_minggu_senin(ym):
        raise HTTPException(409, f"Bulan sebelum {_periode.nama_bulan(_periode.MULAI_BULAN)} memakai minggu "
                                 "Senin–Minggu dan tidak diubah, supaya rencana yang sudah tersimpan tetap sama.")
    try:
        daftar = _periode.normalisasi(ym, [r.model_dump() for r in body.periode])
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    terkunci = sum(1 for x in await _cycle.locked_periods(db) if x.get("period") == ym)
    if terkunci:
        raise HTTPException(409, f"{_periode.nama_bulan(ym)} sudah ditutup untuk {terkunci} toko. Buka periodenya "
                                 "dulu (Target & anggaran › Siklus) sebelum mengubah periode anggaran.")
    now = datetime.now(timezone.utc)
    periode = [{"dari": a.isoformat(), "sampai": b.isoformat()} for a, b in daftar]
    catat = {"pada": now, "oleh": user.get("id"), "oleh_nama": user.get("name") or user.get("email") or "",
             "periode": periode}
    await db[_periode.KOLEKSI].update_one(
        {"id": _periode.id_setelan(ym)},
        {"$set": {"bulan": ym, "jenis": "periode_anggaran", "periode": periode, "updated_at": now,
                  "updated_by": user.get("id")},
         "$push": {"riwayat": catat},
         "$setOnInsert": {"id": _periode.id_setelan(ym), "created_at": now}},
        upsert=True)
    ringkas = ", ".join(_periode.label(a, b) for a, b in daftar)
    await log_activity(user.get("id"), user.get("name", ""), "ubah_periode_anggaran_marketing", "marketing_settings",
                       f"Periode anggaran Marketing {_periode.nama_bulan(ym)}: {ringkas}")
    return await _isi_periode(db, ym)


@router.get("/periode/selesai")
async def periode_selesai(request: Request, n: int = Query(8, ge=1, le=26)):
    """Periode yang sudah berakhir, terbaru dulu (pilihan Laporan AI mingguan)."""
    await require_auth(request)
    return {"periode": await _periode.selesai_terakhir(get_db(), _hari_ini(), n)}
