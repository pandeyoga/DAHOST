"""Bulan Marketing — SATU-SATUNYA aturan tanggal bulan Marketing (target, anggaran bulanan, kunci periode, laporan).

Aturan berversi (keputusan pengguna 7 Des 2026: "marketing cutoff setiap tanggal 1 juga, dan sekarang cutoff bisa
di adjust tanggalnya di pengaturan"):

* Setelan ``marketing_settings`` id ``bulan`` berisi ``versi: [{berlaku_mulai: 'YYYY-MM', hari_mulai: 1..28}]``.
  ``hari_mulai = 1`` → bulan kalender (1 s/d akhir bulan). ``hari_mulai = 26`` → tanggal 26 bulan lalu s/d 25
  (aturan lama owner 11 Nov 2026). Setelan kosong = bulan kalender untuk SEMUA bulan.
* Bulan dinamai menurut bulan tempat periodenya BERAKHIR (``hari_mulai = 26``: "November 2026" = 26 Okt – 25 Nov).
* Akhir bulan (y, m) mengikuti versi yang berlaku untuk bulan itu; awalnya = sehari sesudah akhir bulan sebelumnya.
  Jadi bulan transisi (versi berganti) tidak kehilangan atau menggandakan tanggal.
* Data per (tahun, bulan) — target toko, target kreator, kunci periode, anggaran bulanan — tidak berubah bentuk;
  hanya rentang tanggal realisasinya yang mengikuti aturan ini.

Pemanggil sinkron dilayani dari cache proses: dimuat saat server start (``muat``), disegarkan paling lama tiap
5 menit (``segarkan``, dipanggil middleware) dan langsung saat setelan disimpan (``atur_versi``).
Jangan menulis ``f"{y}-{m}-01"`` atau angka 25/26 di tempat lain — pakai fungsi di sini (frontend: ``lib/waktu.js``).
"""
from __future__ import annotations

import calendar
import logging
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Iterable, List, Optional, Tuple, Union

log = logging.getLogger(__name__)

KOLEKSI = "marketing_settings"
ID_SETELAN = "bulan"
VERSI_BAWAAN = ({"berlaku_mulai": "2000-01", "hari_mulai": 1},)
_NAMA = ("Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des")
_RX_BULAN = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

Tanggal = Union[str, date, datetime]

_VERSI: List[dict] = [dict(v) for v in VERSI_BAWAAN]
_DIMUAT_PADA: float = 0.0


# ── setelan berversi ────────────────────────────────────────────────────────────────────────────────────────────
def normalisasi_versi(versi: Iterable[dict]) -> List[dict]:
    """Periksa + urutkan daftar versi. ``ValueError`` (kalimat untuk staf) bila tidak sah."""
    out: List[dict] = []
    for v in versi or []:
        mulai = str((v or {}).get("berlaku_mulai") or "")
        if not _RX_BULAN.match(mulai):
            raise ValueError("Bulan berlaku harus berbentuk tahun-bulan, mis. 2027-01.")
        try:
            hari = int((v or {}).get("hari_mulai"))
        except (TypeError, ValueError):
            raise ValueError("Tanggal mulai bulan Marketing harus angka 1 sampai 28.") from None
        if not 1 <= hari <= 28:
            raise ValueError("Tanggal mulai bulan Marketing harus angka 1 sampai 28.")
        out.append({"berlaku_mulai": mulai, "hari_mulai": hari})
    if not out:
        raise ValueError("Aturan bulan Marketing kosong.")
    out.sort(key=lambda v: v["berlaku_mulai"])
    bulan = [v["berlaku_mulai"] for v in out]
    if len(set(bulan)) != len(bulan):
        raise ValueError("Satu bulan hanya boleh punya satu aturan tanggal mulai.")
    return out


def atur_versi(versi: Iterable[dict]) -> None:
    """Pasang aturan berversi ke cache proses (dipanggil saat muat dan saat setelan disimpan)."""
    global _VERSI, _DIMUAT_PADA
    _VERSI = normalisasi_versi(versi)
    _DIMUAT_PADA = time.monotonic()


def versi_aktif() -> List[dict]:
    return [dict(v) for v in _VERSI]


async def muat(db) -> List[dict]:
    """Baca setelan dari database; kosong/rusak → bulan kalender (yang rusak dicatat di log)."""
    doc = await db[KOLEKSI].find_one({"id": ID_SETELAN}, {"_id": 0, "versi": 1})
    versi = list(VERSI_BAWAAN)
    if doc and doc.get("versi"):
        try:
            versi = normalisasi_versi(doc["versi"])
        except ValueError as e:
            log.warning("[bulan_marketing] setelan bulan Marketing rusak, dipakai bulan kalender: %s", e)
    atur_versi(versi)
    return versi_aktif()


async def segarkan(db, umur_maks: float = 300.0) -> None:
    """Muat ulang bila cache lebih tua dari ``umur_maks`` detik (setelan bisa diubah di proses lain)."""
    if time.monotonic() - _DIMUAT_PADA >= umur_maks:
        await muat(db)


# ── rumus ───────────────────────────────────────────────────────────────────────────────────────────────────────
def _sebelum(y: int, m: int) -> Tuple[int, int]:
    return (y - 1, 12) if m == 1 else (y, m - 1)


def _sesudah(y: int, m: int) -> Tuple[int, int]:
    return (y + 1, 1) if m == 12 else (y, m + 1)


def hari_mulai(y: int, m: int) -> int:
    """Tanggal mulai yang berlaku untuk bulan Marketing (y, m)."""
    kunci = f"{int(y):04d}-{int(m):02d}"
    hari = _VERSI[0]["hari_mulai"]
    for v in _VERSI:
        if v["berlaku_mulai"] <= kunci:
            hari = v["hari_mulai"]
        else:
            break
    return hari


def akhir(y: int, m: int) -> date:
    """Tanggal terakhir bulan Marketing (y, m)."""
    y, m = int(y), int(m)
    h = hari_mulai(y, m)
    if h == 1:
        return date(y, m, calendar.monthrange(y, m)[1])
    return date(y, m, h - 1)


def rentang_date(y: int, m: int) -> Tuple[date, date]:
    """(awal, akhir) inklusif sebagai ``date``."""
    py, pm = _sebelum(int(y), int(m))
    return akhir(py, pm) + timedelta(days=1), akhir(y, m)


def rentang(y: int, m: int) -> Tuple[str, str]:
    """(awal, akhir) inklusif sebagai ``'YYYY-MM-DD'``."""
    a, b = rentang_date(y, m)
    return a.isoformat(), b.isoformat()


def rentang_periode(period: str) -> Tuple[str, str]:
    """``'YYYY-MM'`` → (awal, akhir) inklusif ``'YYYY-MM-DD'``."""
    return rentang(int(period[:4]), int(period[5:7]))


def rentang_utc(y: int, m: int) -> Tuple[datetime, datetime]:
    """[awal, akhir+1 hari) sebagai datetime UTC tengah malam — untuk field bertipe datetime."""
    a, b = rentang_date(y, m)
    return (datetime(a.year, a.month, a.day, tzinfo=timezone.utc),
            datetime(b.year, b.month, b.day, tzinfo=timezone.utc) + timedelta(days=1))


def _ke_date(tgl: Tanggal) -> date:
    if isinstance(tgl, datetime):
        return tgl.date()
    if isinstance(tgl, date):
        return tgl
    s = str(tgl)[:10]
    return date(int(s[:4]), int(s[5:7]), int(s[8:10]))


def bulan_dari(tgl: Tanggal) -> Tuple[int, int]:
    """Tanggal → (tahun, bulan) Marketing tempat tanggal itu jatuh."""
    d = _ke_date(tgl)
    if d <= akhir(d.year, d.month):
        return d.year, d.month
    return _sesudah(d.year, d.month)


def periode_dari(tgl: Tanggal) -> str:
    """Tanggal → ``'YYYY-MM'`` bulan Marketing."""
    y, m = bulan_dari(tgl)
    return f"{y:04d}-{m:02d}"


def bulan_berjalan(hari_ini: Optional[Tanggal] = None) -> Tuple[int, int]:
    """(tahun, bulan) Marketing hari ini (WIB bila ``hari_ini`` kosong)."""
    if hari_ini is None:
        from utils.waktu import now_wib  # impor lokal: modul ini tetap bebas ketergantungan
        hari_ini = now_wib()
    return bulan_dari(hari_ini)


def jumlah_hari(y: int, m: int) -> int:
    a, b = rentang_date(y, m)
    return (b - a).days + 1


def hari_berlalu(y: int, m: int, hari_ini: Tanggal) -> int:
    """Hari yang sudah lewat di bulan Marketing itu, termasuk hari ini (0 bila belum mulai)."""
    a, b = rentang_date(y, m)
    d = _ke_date(hari_ini)
    if d < a:
        return 0
    if d > b:
        return (b - a).days + 1
    return (d - a).days + 1


def label(y: int, m: int) -> str:
    """``'1 Des – 31 Des 2026'`` / ``'26 Okt – 25 Nov 2026'``."""
    a, b = rentang_date(y, m)
    kiri = f"{a.day} {_NAMA[a.month - 1]}" + (f" {a.year}" if a.year != b.year else "")
    return f"{kiri} – {b.day} {_NAMA[b.month - 1]} {b.year}"
