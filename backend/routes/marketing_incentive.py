"""routes/marketing_incentive.py — Insentif & bonus Marketing (keputusan pengguna 7 Des 2026).

Centang modul sendiri "Insentif & Bonus Marketing" (`data/module_catalog.py` `mkt_incentive`): Lihat = layar & angka per
orang; Tambah = hitung draf; Ubah = skema; Hapus = skema yang belum pernah dipakai; Setujui = setujui batch.
Rumus & aturan ada di `core/insentif_marketing/` — rute ini hanya membaca isian, memanggil inti, dan mencatat jejak.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from auth import log_activity, require_auth
from core import bulan_marketing as _bulan
from core.insentif_marketing import batch as B
from core.insentif_marketing import hitung as H
from database import get_db
from utils.waktu import today_wib

router = APIRouter(prefix="/api/marketing/incentive", tags=["marketing-incentive"])


def _hari_ini() -> date:
    return today_wib()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _nama(user: dict) -> str:
    return user.get("name") or user.get("email") or ""


class SkemaIn(BaseModel):
    data: dict


def _isi_skema(body: SkemaIn) -> dict:
    try:
        return H.normalisasi_skema(body.data)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None


# ── skema ────────────────────────────────────────────────────────────────────────────────────────────────────────
@router.get("/skema")
async def daftar_skema(request: Request):
    await require_auth(request)
    rows = await get_db()[B.SKEMA].find({}, {"_id": 0}).to_list(500)
    return {"skema": sorted(rows, key=lambda s: (not s.get("aktif"), (s.get("nama") or "").lower()))}


@router.post("/skema")
async def tambah_skema(body: SkemaIn, request: Request):
    user = await require_auth(request)
    db = get_db()
    doc = {**_isi_skema(body), "id": str(uuid.uuid4()), "dibuat_oleh": user.get("id"), "dibuat_oleh_nama": _nama(user),
           "created_at": _now(), "updated_at": _now()}
    await db[B.SKEMA].insert_one(dict(doc))
    await log_activity(user.get("id"), _nama(user), "create", "marketing_incentive", f"Skema insentif baru: {doc['nama']}")
    return doc


@router.put("/skema/{skema_id}")
async def ubah_skema(skema_id: str, body: SkemaIn, request: Request):
    user = await require_auth(request)
    db = get_db()
    lama = await db[B.SKEMA].find_one({"id": skema_id}, {"_id": 0})
    if not lama:
        raise HTTPException(404, "Skema insentif tidak ditemukan.")
    isi = {**_isi_skema(body), "diubah_oleh": user.get("id"), "diubah_oleh_nama": _nama(user), "updated_at": _now()}
    await db[B.SKEMA].update_one({"id": skema_id}, {"$set": isi})
    await log_activity(user.get("id"), _nama(user), "update", "marketing_incentive", f"Skema insentif diubah: {isi['nama']}")
    return await db[B.SKEMA].find_one({"id": skema_id}, {"_id": 0})


@router.delete("/skema/{skema_id}")
async def hapus_skema(skema_id: str, request: Request):
    user = await require_auth(request)
    db = get_db()
    s = await db[B.SKEMA].find_one({"id": skema_id}, {"_id": 0})
    if not s:
        raise HTTPException(404, "Skema insentif tidak ditemukan.")
    async for b in db[B.BATCH].find({}, {"_id": 0, "baris": 1, "rincian_toko": 1}):
        if any(r.get("skema_id") == skema_id for r in (b.get("baris") or []) + (b.get("rincian_toko") or [])):
            raise HTTPException(409, "Skema ini sudah dipakai perhitungan insentif — nonaktifkan saja, jangan dihapus.")
    await db[B.SKEMA].delete_one({"id": skema_id})
    await log_activity(user.get("id"), _nama(user), "delete", "marketing_incentive", f"Skema insentif dihapus: {s.get('nama')}")
    return {"ok": True}


@router.get("/pilihan")
async def pilihan(request: Request):
    """Pilihan formulir skema: toko aktif (+ PIC) dan staf internal aktif (+ terhubung data karyawan)."""
    await require_auth(request)
    db = get_db()
    from core.authz import EXTERNAL_ROLES
    from utils.notif_recipients import ACTIVE_USER_FILTER
    users = await db.users.find({**ACTIVE_USER_FILTER, "role": {"$nin": list(EXTERNAL_ROLES)}},
                                {"_id": 0, "id": 1, "name": 1, "email": 1, "employee_id": 1, "is_active": 1}).to_list(2000)
    users = [u for u in users if u.get("is_active") is not False]
    nama = {u["id"]: u.get("name") or u.get("email") or u["id"] for u in users}
    toko = await db[B.AKUN_TOKO].find({"status": "active"}, {"_id": 0}).to_list(500)
    return {
        "toko": [{"id": a["id"], "nama": a.get("account_name") or a["id"], "platform": a.get("platform"),
                  "pic_user_id": a.get("pic_user_id"), "pic_nama": nama.get(a.get("pic_user_id"), "")}
                 for a in sorted(toko, key=lambda a: (a.get("account_name") or "").lower())],
        "staf": [{"id": u["id"], "nama": nama[u["id"]], "terhubung_karyawan": bool(u.get("employee_id"))}
                 for u in sorted(users, key=lambda u: nama[u["id"]].lower())],
    }


# ── batch ────────────────────────────────────────────────────────────────────────────────────────────────────────
def _ringkas(b: dict) -> dict:
    return {"id": b.get("id"), "periode": b.get("periode"), "nomor": b.get("nomor"), "status": b.get("status"),
            "total": b.get("total") or 0, "jumlah_penerima": len({r.get("penerima_id") for r in b.get("baris") or []}),
            "dihitung_pada": b.get("dihitung_pada"), "disetujui_pada": b.get("disetujui_pada")}


@router.get("/periode")
async def daftar_periode(request: Request):
    """Batch per bulan Marketing (terbaru dulu) + bulan terakhir yang sudah selesai (siap dihitung)."""
    await require_auth(request)
    rows = await get_db()[B.BATCH].find({}, {"_id": 0}).to_list(500)
    y, m = _bulan.bulan_berjalan(_hari_ini())
    return {"periode": [_ringkas(b) for b in sorted(rows, key=lambda b: b.get("periode") or "", reverse=True)],
            "bulan_siap": B.geser(f"{y:04d}-{m:02d}", -1)}


@router.get("/batch/{periode}")
async def baca_batch(periode: str, request: Request):
    await require_auth(request)
    b = await get_db()[B.BATCH].find_one({"periode": periode}, {"_id": 0})
    if b:
        return b
    dari, sampai = _bulan.rentang_periode(periode)
    return {"periode": periode, "status": "belum", "dari": dari, "sampai": sampai, "baris": [], "total": 0,
            "peringatan": []}


@router.post("/batch/{periode}/hitung")
async def hitung(periode: str, request: Request):
    user = await require_auth(request)
    b = await B.hitung_draf(get_db(), periode, user, hari_ini=_hari_ini())
    await log_activity(user.get("id"), _nama(user), "create", "marketing_incentive",
                       f"Hitung insentif {B.nama_bulan(periode)}: total {b['total']}")
    return b


class SetujuiIn(BaseModel):
    versi_hitung: str | None = None     # versi hitungan yang dilihat penyetuju (tolak bila sudah dihitung ulang)


@router.post("/batch/{periode}/setujui")
async def setujui(periode: str, request: Request, body: SetujuiIn | None = None):
    user = await require_auth(request)
    db = get_db()
    b = await db[B.BATCH].find_one({"periode": periode}, {"_id": 0, "id": 1})
    if not b:
        raise HTTPException(404, f"Insentif {B.nama_bulan(periode)} belum dihitung.")
    hasil = await B.setujui(db, b["id"], user, harap_versi=(body.versi_hitung if body else None))
    await log_activity(user.get("id"), _nama(user), "approve", "marketing_incentive",
                       f"Setujui insentif {B.nama_bulan(periode)}: total {hasil.get('total')}, jurnal {hasil.get('je_number') or '-'}")
    return hasil


# ── pencairan (PR 3) ─────────────────────────────────────────────────────────────────────────────────────────────
# Mencairkan & membatalkan pencairan = Keuangan › Pembayaran & Pencairan Uang · Setujui (ENDPOINT_RULES). Melepas baris
# yang ditahan = Insentif · Setujui. Setelan pencairan = Insentif · Ubah.
from core.insentif_marketing import pencairan as Pc  # noqa: E402


class SetelanIn(BaseModel):
    nilai: dict


class CairIn(BaseModel):
    penerima_id: str
    tanggal: str | None = None
    cash_account_id: str | None = None
    harap_bruto: int | None = None            # yang dilihat Keuangan di layar — tolak bila berubah
    harap_baris_ids: list[str] | None = None


class BatalCairIn(BaseModel):
    alasan: str = ""


class LepasIn(BaseModel):
    baris_ids: list[str] = []


@router.get("/setelan-pencairan")
async def baca_setelan_pencairan(request: Request):
    await require_auth(request)
    return await Pc.setelan_pencairan(get_db())


@router.put("/setelan-pencairan")
async def ubah_setelan_pencairan(body: SetelanIn, request: Request):
    user = await require_auth(request)
    db = get_db()
    try:
        nilai = Pc.normalisasi_pencairan(body.nilai)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    lama = await db[Pc.KOLEKSI_SETELAN].find_one({"id": Pc.ID_PENCAIRAN}, {"_id": 0})
    isi = {"nilai": nilai, "updated_at": _now(), "updated_by": user.get("id"), "updated_by_name": _nama(user)}
    if lama:
        await db[Pc.KOLEKSI_SETELAN].update_one({"id": Pc.ID_PENCAIRAN}, {"$set": isi})
    else:
        await db[Pc.KOLEKSI_SETELAN].insert_one({"id": Pc.ID_PENCAIRAN, **isi, "created_at": _now()})
    await log_activity(user.get("id"), _nama(user), "update", "marketing_incentive",
                       f"Setelan pencairan insentif: tanggal {nilai['tanggal_cair']}, {nilai['frekuensi']}, "
                       f"minimum {nilai['minimum']}, tahan {nilai['tahan_sampai_dilepas']}")
    return nilai


@router.get("/pencairan")
async def daftar_pencairan(request: Request):
    """Penerima dengan baris menunggu/ditahan (status siap, di bawah minimum, minus, ditahan, belum jatuh tempo)
    + riwayat pencairan."""
    await require_auth(request)
    db = get_db()
    umum = await Pc.setelan_pencairan(db)
    batches = await db[B.BATCH].find({"status": "disetujui"}, {"_id": 0}).to_list(500)
    riwayat = await db[Pc.PAYOUT].find({}, {"_id": 0}).to_list(500)
    riwayat.sort(key=lambda p: str(p.get("created_at") or ""), reverse=True)
    penerima = await Pc.lengkapi_perkiraan(db, Pc.ringkas_penerima(batches, umum, _hari_ini()))
    return {"penerima": penerima, "riwayat": riwayat[:100], "setelan": umum,
            "label_status": Pc.LABEL_STATUS}


@router.post("/pencairan")
async def cairkan(body: CairIn, request: Request):
    user = await require_auth(request)
    p = await Pc.cairkan(get_db(), body.penerima_id, tanggal=body.tanggal, cash_account_id=body.cash_account_id,
                         user=user, harap_bruto=body.harap_bruto, harap_baris_ids=body.harap_baris_ids)
    await log_activity(user.get("id"), _nama(user), "pay", "marketing_incentive",
                       f"Cairkan insentif {p['nomor']} {p['penerima_nama']}: bruto {p['bruto']}, PPh 21 {p['pph21']}")
    return p


@router.post("/pencairan/{payout_id}/batal")
async def batal_cair(payout_id: str, body: BatalCairIn, request: Request):
    user = await require_auth(request)
    p = await Pc.batal_cair(get_db(), payout_id, user, body.alasan)
    await log_activity(user.get("id"), _nama(user), "void", "marketing_incentive",
                       f"Batal cair insentif {p.get('nomor')}: {body.alasan.strip()}")
    return p


@router.post("/batch/{periode}/lepas")
async def lepas_tahan(periode: str, body: LepasIn, request: Request):
    user = await require_auth(request)
    db = get_db()
    b = await db[B.BATCH].find_one({"periode": periode, "status": "disetujui"}, {"_id": 0, "id": 1})
    if not b:
        raise HTTPException(404, f"Insentif {B.nama_bulan(periode)} belum disetujui.")
    n = await Pc.lepas_tahan(db, b["id"], body.baris_ids, user)
    await log_activity(user.get("id"), _nama(user), "approve", "marketing_incentive",
                       f"Lepas tahan insentif {B.nama_bulan(periode)}: {n} baris")
    return {"dilepas": n}
