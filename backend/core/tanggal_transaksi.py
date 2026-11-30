"""Tanggal transaksi asli untuk dokumen yang dicatat terlambat (keputusan owner 30 Nov 2026, opsi B6a).

Aturan owner: buku mengikuti bulan kalender, dan setiap tanggal 1 semua divisi menyerahkan nota/tagihan/opname bulan lalu
ke Akunting. Dulu dokumen dijurnal pada hari DICATAT — nota November yang dicatat 1 Des menjadi beban Desember. Sekarang
dokumen berikut membawa satu isian yang sama, `tanggal_transaksi` ('YYYY-MM-DD', tanggal nota/terima/hitung):

  penerimaan barang (+ hutang otomatis & aset dari penerimaan) · stock opname · penyelesaian perjalanan dinas ·
  klaim biaya · pertanggungjawaban uang muka · kirim bahan ke CMT · Terima & QC dari CMT (jurnal WIP→FG + tagihan CMT)

Aturan tanggal (SATU tempat, dipakai semua dokumen di atas):
  * kosong → hari ini WIB (staf yang tidak mengubahnya tidak merasakan perbedaan);
  * tidak boleh melewati hari ini WIB (transaksi belum terjadi);
  * boleh mundur ke bulan yang BELUM ditutup — periode dibaca per CV (`rahaza_periods`, sama dengan mesin posting
    `routes.rahaza_posting._ensure_period_open`); bulan ditutup/dikunci → HTTP 409 yang menyebut bulannya.

Yang TIDAK berubah: urutan riwayat stok & HPP rata-rata bergerak (diproses saat dokumen dikonfirmasi, seperti dulu) dan
`created_at` dokumen. Hanya tanggal dokumen serta tanggal jurnal/tagihannya yang mengikuti `tanggal_transaksi`.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Iterable, Optional, Union

from fastapi import HTTPException

from core import entities as ent_mod
from core.entities import DA
from utils.waktu import BULAN_ID, today_wib, wib_date_of

FIELD = "tanggal_transaksi"

EntityArg = Union[str, Iterable[str], None]


def tanggal_id(d: date) -> str:
    """date(2026, 11, 30) → '30 November 2026'."""
    return f"{d.day} {BULAN_ID[d.month - 1]} {d.year}"


def bulan_id(d: date) -> str:
    return f"{BULAN_ID[d.month - 1]} {d.year}"


def baca_tanggal(nilai, *, label: str = "Tanggal transaksi") -> Optional[date]:
    """Isian tanggal → `date` (None bila kosong). 'YYYY-MM-DD' apa adanya; stempel waktu → tanggal kalender WIB.
    Bentuk lain → HTTP 400."""
    if nilai is None or nilai == "":
        return None
    if isinstance(nilai, datetime):
        return date.fromisoformat(wib_date_of(nilai))
    if isinstance(nilai, date):
        return nilai
    s = str(nilai).strip()
    if not s:
        return None
    try:
        if len(s) == 10:
            return date.fromisoformat(s)
        return date.fromisoformat(wib_date_of(datetime.fromisoformat(s.replace("Z", "+00:00"))))
    except ValueError:
        raise HTTPException(400, f"{label} tidak terbaca ({s!r}). Pilih tanggal dari kalender.")


def iso(nilai) -> str:
    """Nilai tanggal tersimpan → 'YYYY-MM-DD' ('' bila kosong / tidak terbaca). Tidak pernah melempar."""
    try:
        d = baca_tanggal(nilai)
    except HTTPException:
        return ""
    return d.isoformat() if d else ""


def _entities(entity: EntityArg) -> list:
    if entity is None or entity == "":
        return [DA]
    if isinstance(entity, str):
        return [ent_mod.entity_of_value(entity)]
    out = []
    for e in entity:
        v = ent_mod.entity_of_value(e)
        if v not in out:
            out.append(v)
    return out or [DA]


async def galat_tanggal_transaksi(db, d: date, *, entity: EntityArg = DA, sumber: str = "") -> Optional[tuple]:
    """(kode HTTP, pesan) bila `d` tidak boleh dipakai sebagai tanggal transaksi buku `entity`; None bila boleh.
    `entity` boleh satu CV atau beberapa (dokumen yang dijurnal ke dua buku — semuanya harus buka)."""
    from routes.rahaza_posting import _ensure_period_open, find_period
    today = today_wib()
    if d > today:
        return 400, (f"Tanggal transaksi {tanggal_id(d)} belum terjadi — paling akhir hari ini "
                     f"({tanggal_id(today)}).")
    for ent in _entities(entity):
        label = "" if ent == DA else f" di buku {ent_mod.entity_short(ent)}"
        per = await find_period(db, d.strftime("%Y-%m"), ent, {"_id": 0, "status": 1})
        status = (per or {}).get("status")
        if status == "locked":
            return 409, (f"Bulan {bulan_id(d)} sudah dikunci{label} — tanggal transaksi tidak boleh masuk bulan itu. "
                         "Pilih tanggal di bulan yang masih buka.")
        if status == "closed":
            return 409, (f"Bulan {bulan_id(d)} sudah ditutup{label} — tanggal transaksi tidak boleh masuk bulan itu. "
                         f"Pilih tanggal di bulan yang masih buka, atau minta Keuangan membuka kembali {bulan_id(d)}.")
        err = await _ensure_period_open(db, d, {"source_module": sumber or "tanggal_transaksi"}, entity=ent)
        if err:
            if per is None:      # tahun jauh di belakang yang belum pernah dibuka di Periode Fiskal
                return 409, (f"Bulan {bulan_id(d)} belum dibuka{label}. Pilih tanggal yang lebih baru, atau minta "
                             f"Keuangan membuka tahun {d.year} di Periode Fiskal.")
            return 409, err
    return None


async def periksa_tanggal_transaksi(db, nilai=None, *, entity: EntityArg = DA, sumber: str = "",
                                    bawaan: Optional[date] = None) -> date:
    """Tanggal transaksi yang sah untuk satu dokumen — SATU aturan untuk semua dokumen (lihat docstring modul).

    `nilai` kosong → `bawaan` → hari ini WIB. Melempar HTTP 400 (format / masa depan) atau 409 (bulan ditutup)."""
    d = baca_tanggal(nilai) or bawaan or today_wib()
    err = await galat_tanggal_transaksi(db, d, entity=entity, sumber=sumber)
    if err:
        raise HTTPException(*err)
    return d
