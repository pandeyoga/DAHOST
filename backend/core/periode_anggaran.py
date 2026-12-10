"""Periode anggaran Marketing — SATU-SATUNYA aturan "minggu" Marketing (anggaran, Dashboard, Laporan Rapat Mingguan).

Keputusan pemilik 10 Des 2026 (staf Marketing: "setting anggaran untuk tanggalnya apakah tidak bisa by custom saja …
mengikuti tanggal sesuai bulan, biasanya minggu ke-4 dr tgl 28 kita tambahkan sekaligus sampai tgl 30/31"):

* Periode anggaran = rentang tanggal BEBAS per bulan Marketing, diatur di Portal Marketing › Periode Marketing oleh
  yang diberi centang "Periode Marketing · Ubah", berlaku untuk SEMUA toko. Disimpan di ``marketing_settings``
  id ``periode:YYYY-MM`` (``periode: [{dari, sampai}]`` + riwayat).
* Bulan yang belum diatur memakai pembagian bawaan: hari ke-1–7, 8–14, 15–21, dan 22 s/d akhir bulan Marketing
  (bulan kalender: 1–7, 8–14, 15–21, 22–28/29/30/31).
* Berlaku mulai bulan Marketing ``MULAI_BULAN`` (Desember 2026). Bulan sebelumnya tetap minggu Senin–Minggu (aturan
  lama 11 Nov 2026) supaya rencana & catatan yang sudah tersimpan tetap terbaca dengan rentang aslinya.
* Kunci periode di data tidak berubah bentuk: ``YYYY-MM-DD`` = tanggal MULAI periode (anggaran, belanja manual).
  Tanggal akhirnya dibaca dari sini (``rentang``), bukan "mulai + 6 hari".
* Satu periode tidak boleh melewati bulan Marketing-nya dan tidak boleh tumpang tindih (angka terpakai tidak boleh
  terhitung di dua periode). Tanggal yang tidak masuk periode mana pun boleh (dilaporkan sebagai ``celah``).

Bulan Marketing (tanggal mulai bulan) tetap dari ``core/bulan_marketing.py``.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Iterable, List, Optional, Tuple, Union

from core import bulan_marketing as _bulan

KOLEKSI = "marketing_settings"
MULAI_BULAN = "2026-12"           # keputusan pemilik 10 Des 2026: "Desember 2026"
AWAL_BAWAAN = (0, 7, 14, 21)      # hari ke-1, 8, 15, 22 bulan Marketing; periode terakhir s/d akhir bulan
MAKS_PERIODE = 31
_NAMA = ("Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des")
_NAMA_PANJANG = ("Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September",
                 "Oktober", "November", "Desember")

Tanggal = Union[str, date, datetime]
Rentang = Tuple[date, date]


# ── bantu ───────────────────────────────────────────────────────────────────────────────────────────────────────
def _ke_date(tgl: Tanggal) -> date:
    if isinstance(tgl, datetime):
        return tgl.date()
    if isinstance(tgl, date):
        return tgl
    s = str(tgl or "")[:10]
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise ValueError(f"Tanggal '{s}' tidak sah; pakai bentuk tahun-bulan-tanggal.") from None


def _ym(y: int, m: int) -> str:
    return f"{int(y):04d}-{int(m):02d}"


def _pisah(ym: str) -> Tuple[int, int]:
    return int(ym[:4]), int(ym[5:7])


def geser_bulan(ym: str, n: int) -> str:
    y, m = _pisah(ym)
    k = y * 12 + (m - 1) + int(n)
    return _ym(k // 12, k % 12 + 1)


def id_setelan(ym: str) -> str:
    return f"periode:{ym}"


def nama_bulan(ym: str) -> str:
    y, m = _pisah(ym)
    return f"{_NAMA_PANJANG[m - 1]} {y}"


def label(dari: Tanggal, sampai: Tanggal) -> str:
    """``'1 Des – 7 Des 2026'`` / ``'29 Des 2026 – 4 Jan 2027'``."""
    a, b = _ke_date(dari), _ke_date(sampai)
    kiri = f"{a.day} {_NAMA[a.month - 1]}" + (f" {a.year}" if a.year != b.year else "")
    return f"{kiri} – {b.day} {_NAMA[b.month - 1]} {b.year}"


def _baris(ke: int, a: date, b: date) -> dict:
    return {"ke": ke, "dari": a.isoformat(), "sampai": b.isoformat(), "hari": (b - a).days + 1, "label": label(a, b)}


# ── aturan murni ────────────────────────────────────────────────────────────────────────────────────────────────
def pakai_minggu_senin(ym: str) -> bool:
    """Bulan sebelum ``MULAI_BULAN`` tetap minggu Senin–Minggu (aturan lama, data lama tetap terbaca)."""
    return ym < MULAI_BULAN


def rentang_bulan(ym: str) -> Rentang:
    return _bulan.rentang_date(*_pisah(ym))


def minggu_senin(ym: str) -> List[Rentang]:
    """Aturan lama: minggu Senin–Minggu yang MULAI di dalam bulan Marketing ``ym`` (boleh berakhir di bulan berikutnya)."""
    a, b = rentang_bulan(ym)
    d = a + timedelta(days=(7 - a.weekday()) % 7)      # Senin pertama ≥ awal bulan
    out = []
    while d <= b:
        out.append((d, d + timedelta(days=6)))
        d += timedelta(days=7)
    return out


def bawaan(ym: str) -> List[Rentang]:
    """Pembagian bawaan: hari ke-1–7, 8–14, 15–21, 22 s/d akhir bulan Marketing ``ym``."""
    a, b = rentang_bulan(ym)
    awal = [a + timedelta(days=o) for o in AWAL_BAWAAN if a + timedelta(days=o) <= b]
    return [(s, (awal[i + 1] - timedelta(days=1)) if i + 1 < len(awal) else b) for i, s in enumerate(awal)]


def normalisasi(ym: str, rows: Iterable[dict]) -> List[Rentang]:
    """Periksa daftar periode isian untuk bulan ``ym``. ``ValueError`` berisi kalimat untuk staf bila tidak sah."""
    a, b = rentang_bulan(ym)
    out: List[Rentang] = []
    for i, r in enumerate(rows or [], start=1):
        dari, sampai = (r or {}).get("dari"), (r or {}).get("sampai")
        if not dari or not sampai:
            raise ValueError(f"Periode ke-{i}: isi tanggal mulai dan tanggal sampai.")
        d0, d1 = _ke_date(dari), _ke_date(sampai)
        if d1 < d0:
            raise ValueError(f"Periode ke-{i}: tanggal sampai tidak boleh sebelum tanggal mulai.")
        if d0 < a or d1 > b:
            raise ValueError(f"Periode ke-{i} ({label(d0, d1)}) keluar dari bulan Marketing {nama_bulan(ym)} "
                             f"({label(a, b)}).")
        out.append((d0, d1))
    if not out:
        raise ValueError("Isi minimal satu periode.")
    if len(out) > MAKS_PERIODE:
        raise ValueError(f"Paling banyak {MAKS_PERIODE} periode dalam satu bulan.")
    out.sort()
    for (p0, p1), (q0, q1) in zip(out, out[1:]):
        if q0 <= p1:
            raise ValueError(f"Periode {label(p0, p1)} dan {label(q0, q1)} tumpang tindih; satu tanggal hanya boleh "
                             "masuk satu periode.")
    return out


def celah(ym: str, periode: List[Rentang]) -> List[Rentang]:
    """Tanggal di bulan Marketing ``ym`` yang tidak masuk periode mana pun."""
    a, b = rentang_bulan(ym)
    out, d = [], a
    for p0, p1 in sorted(periode):
        if p0 > d:
            out.append((d, min(p0 - timedelta(days=1), b)))
        d = max(d, p1 + timedelta(days=1))
    if d <= b:
        out.append((d, b))
    return [(x, y) for x, y in out if x <= y]


def _dari_dokumen(ym: str, doc: Optional[dict]) -> Optional[List[Rentang]]:
    """Periode yang tersimpan (tanpa memeriksa ulang batas bulan: aturan bulan bisa berubah sesudah disimpan)."""
    out = []
    for r in (doc or {}).get("periode") or []:
        try:
            d0, d1 = _ke_date(r.get("dari")), _ke_date(r.get("sampai"))
        except (ValueError, AttributeError):
            continue
        if d1 >= d0:
            out.append((d0, d1))
    return sorted(out) or None


def susun_bulan(ym: str, doc: Optional[dict] = None) -> dict:
    """Isi satu bulan: sumber (``lama`` | ``diatur`` | ``bawaan``), daftar periode, dan celah."""
    a, b = rentang_bulan(ym)
    if pakai_minggu_senin(ym):
        sumber, daftar = "lama", minggu_senin(ym)
    else:
        tersimpan = _dari_dokumen(ym, doc)
        sumber, daftar = ("diatur", tersimpan) if tersimpan else ("bawaan", bawaan(ym))
    return {
        "bulan": ym, "nama_bulan": nama_bulan(ym),
        "rentang_bulan": {"dari": a.isoformat(), "sampai": b.isoformat(), "label": label(a, b)},
        "sumber": sumber,
        "periode": [_baris(i, p0, p1) for i, (p0, p1) in enumerate(daftar, start=1)],
        "celah": [] if sumber == "lama" else [{"dari": x.isoformat(), "sampai": y.isoformat(), "label": label(x, y)}
                                               for x, y in celah(ym, daftar)],
    }


# ── baca dari database ──────────────────────────────────────────────────────────────────────────────────────────
async def hari_lama(db) -> int:
    """Panjang periode untuk kunci yang bukan awal periode mana pun (setelan lama ``period_days``, bawaan 7)."""
    doc = await db["marketing_budget_settings"].find_one({"id": "GLOBAL"}, {"_id": 0, "period_days": 1}) or {}
    try:
        return max(1, int(doc.get("period_days") or 7))
    except (TypeError, ValueError):
        return 7


async def baca_dokumen(db, ym: str) -> Optional[dict]:
    if pakai_minggu_senin(ym):
        return None
    return await db[KOLEKSI].find_one({"id": id_setelan(ym)}, {"_id": 0})


async def daftar_bulan(db, ym: str) -> dict:
    return susun_bulan(ym, await baca_dokumen(db, ym))


async def _sekitar(db, ym: str) -> List[dict]:
    """Periode bulan sebelum, bulan itu, dan bulan sesudahnya — urut tanggal mulai, tanpa kembar."""
    seen, out = set(), []
    for k in (geser_bulan(ym, -1), ym, geser_bulan(ym, 1)):
        for p in (await daftar_bulan(db, k))["periode"]:
            if p["dari"] not in seen:
                seen.add(p["dari"])
                out.append({**p, "bulan": k})
    return sorted(out, key=lambda p: p["dari"])


async def rentang(db, kunci: str, hari_lama: int = 7) -> Tuple[str, str]:
    """Kunci periode anggaran → ``(dari, sampai)`` inklusif ``'YYYY-MM-DD'``.

    ``YYYY-MM`` = bulan Marketing penuh. ``YYYY-MM-DD`` = periode yang mulai tanggal itu; bila tanggal itu bukan awal
    periode mana pun (rencana lama yang periodenya kemudian diubah) → ``hari_lama`` hari mulai tanggal itu.
    """
    k = str(kunci or "").strip()
    if len(k) == 7:
        return _bulan.rentang_periode(k)
    d = _ke_date(k)
    for p in (await daftar_bulan(db, _bulan.periode_dari(d)))["periode"]:
        if p["dari"] == k:
            return p["dari"], p["sampai"]
    return d.isoformat(), (d + timedelta(days=max(1, int(hari_lama or 7)) - 1)).isoformat()


async def jumlah_hari(db, kunci: str, hari_lama: int = 7) -> int:
    a, b = await rentang(db, kunci, hari_lama)
    return (_ke_date(b) - _ke_date(a)).days + 1


async def memuat(db, tgl: Tanggal) -> Optional[dict]:
    """Periode yang memuat tanggal ``tgl`` (``None`` bila tanggal itu di celah)."""
    d = _ke_date(tgl)
    ym = _bulan.periode_dari(d)
    for k in (ym, geser_bulan(ym, -1)):            # bulan sebelumnya: minggu Senin lama bisa melewati akhir bulan
        for p in (await daftar_bulan(db, k))["periode"]:
            if p["dari"] <= d.isoformat() <= p["sampai"]:
                return {**p, "bulan": k}
    return None


async def berjalan(db, tgl: Tanggal) -> dict:
    """Periode untuk tanggal ``tgl``; di celah → periode terakhir yang sudah mulai di bulan itu, atau yang pertama."""
    p = await memuat(db, tgl)
    if p:
        return p
    d = _ke_date(tgl).isoformat()
    ym = _bulan.periode_dari(d)
    daftar = (await daftar_bulan(db, ym))["periode"]
    sudah = [x for x in daftar if x["dari"] <= d]
    return {**(sudah[-1] if sudah else daftar[0]), "bulan": ym}


async def tetangga(db, kunci: str) -> dict:
    """Periode yang dimaksud ``kunci`` (tanggal mulai, atau tanggal apa pun di dalamnya) + sebelum/sesudahnya."""
    ini = await berjalan(db, kunci)
    urut = await _sekitar(db, ini["bulan"])
    i = next((n for n, p in enumerate(urut) if p["dari"] == ini["dari"]), None)
    if i is None:
        return {"ini": ini, "sebelum": None, "sesudah": None}
    # pembanding tidak boleh tumpang tindih (peralihan: minggu Senin 30 Nov–6 Des vs 1–7 Des → pembandingnya 23–29 Nov)
    j = i - 1
    while j >= 0 and urut[j]["sampai"] >= urut[i]["dari"]:
        j -= 1
    return {"ini": urut[i], "sebelum": urut[j] if j >= 0 else None,
            "sesudah": urut[i + 1] if i + 1 < len(urut) else None}


async def kunci_lama(db, ym: str) -> List[dict]:
    """Kunci periode ``YYYY-MM-DD`` di bulan ``ym`` yang punya rencana/belanja tersimpan tetapi bukan awal periode
    sekarang (periodenya diubah sesudah diisi) — tetap ditampilkan supaya datanya tidak hilang dari layar."""
    a, b = rentang_bulan(ym)
    q = {"period": {"$gte": a.isoformat(), "$lte": b.isoformat(), "$regex": r"^\d{4}-\d{2}-\d{2}$"}}
    kunci = set()
    for kol in ("marketing_budgets", "marketing_spend_entries"):
        kunci |= {d.get("period") for d in await db[kol].find(q, {"_id": 0, "period": 1}).to_list(5000)}
    awal = {p["dari"] for p in (await daftar_bulan(db, ym))["periode"]}
    return sorted(k for k in kunci if k not in awal)


async def selesai_terakhir(db, tgl: Tanggal, n: int = 8) -> List[dict]:
    """``n`` periode terakhir yang SUDAH berakhir sebelum ``tgl``, terbaru dulu (pilihan Laporan AI mingguan)."""
    d = _ke_date(tgl).isoformat()
    ym, out, seen = _bulan.periode_dari(d), [], set()
    for _ in range(24):
        for p in reversed((await daftar_bulan(db, ym))["periode"]):
            if p["sampai"] < d and p["dari"] not in seen:
                seen.add(p["dari"])
                out.append({**p, "bulan": ym})
        if len(out) >= n:
            break
        ym = geser_bulan(ym, -1)
    return sorted(out, key=lambda p: p["dari"], reverse=True)[:max(1, int(n))]
