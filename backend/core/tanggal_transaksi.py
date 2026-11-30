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
                                    bawaan: Optional[date] = None, label: str = "Tanggal transaksi") -> date:
    """Tanggal transaksi yang sah untuk satu dokumen — SATU aturan untuk semua dokumen (lihat docstring modul).

    `nilai` kosong → `bawaan` → hari ini WIB. Melempar HTTP 400 (format / masa depan) atau 409 (bulan ditutup).
    `label` hanya mengganti kata pembuka pesan (mis. "Tanggal bayar")."""
    d = baca_tanggal(nilai, label=label) or bawaan or today_wib()
    err = await galat_tanggal_transaksi(db, d, entity=entity, sumber=sumber)
    if err:
        code, msg = err
        if label != "Tanggal transaksi":
            msg = msg.replace("Tanggal transaksi", label).replace("tanggal transaksi", label.lower())
        raise HTTPException(code, msg)
    return d


# ══════════════════════════ BEBAN (tanggal nota) vs UANG (tanggal bayar) ══════════════════════════
# Review 30 Nov 2026: pada klaim biaya, penyelesaian dinas, dan pertanggungjawaban uang muka, satu jurnal memuat sisi
# BEBAN (ikut tanggal nota) dan sisi KAS/BANK (uang benar-benar keluar/masuk). Bila sisi bank ikut tanggal nota, saldo
# bank November tidak cocok dengan rekening koran. Aturan: bulan sama → SATU jurnal bertanggal bayar (seperti dulu);
# bulan beda → DUA jurnal: (a) tanggal nota: baris non-kas + akun perantara; (b) tanggal bayar: baris kas + perantara.

# Bagan akun tidak punya akun "hutang karyawan" khusus; yang terdekat dan sudah dipakai untuk biaya yang masih harus
# dibayar (profil `accrual_expense`, ongkos permak) adalah 2-1600 Hutang Jangka Pendek Lainnya.
AKUN_HUTANG_KARYAWAN = "2-1600"
SUFIKS_BAYAR = "#bayar"


def bulan_sama(a: date, b: date) -> bool:
    return (a.year, a.month) == (b.year, b.month)


def _f(v) -> float:
    return round(float(v or 0), 2)


def pisah_baris(lines: list, akun_kas: Iterable[str], perantara: str, keterangan: str = "") -> tuple:
    """Baris satu jurnal → (baris beban, baris bayar). Baris akun kas/bank pindah ke jurnal bayar; selisihnya ditutup
    lewat `perantara` (dinettokan ke baris perantara yang sudah ada di jurnal beban, mis. uang muka karyawan)."""
    kas = set(akun_kas)
    beban = [dict(ln) for ln in lines if ln.get("account_code") not in kas]
    bayar = [dict(ln) for ln in lines if ln.get("account_code") in kas]
    selisih = _f(sum(_f(ln.get("debit")) - _f(ln.get("credit")) for ln in bayar))   # + = kas didebit
    desc = keterangan or "Perantara beban ↔ pembayaran"
    sisi = {"debit": selisih, "credit": 0} if selisih > 0 else {"debit": 0, "credit": -selisih}
    bayar.append({"account_code": perantara, "debit": sisi["credit"], "credit": sisi["debit"], "description": desc})
    ada = next((ln for ln in beban if ln.get("account_code") == perantara), None)
    if ada is None:
        beban.append({"account_code": perantara, "description": desc, **sisi})
    else:
        bersih = _f(ada.get("debit")) - _f(ada.get("credit")) + sisi["debit"] - sisi["credit"]
        ada["debit"], ada["credit"] = (_f(bersih), 0) if bersih > 0 else (0, _f(-bersih))
    return [ln for ln in beban if _f(ln.get("debit")) or _f(ln.get("credit"))], bayar


async def posting_beban_dan_bayar(db, *, posting, cari, tgl_beban: date, tgl_bayar: date, memo: str,
                                  source_module: str, source_ref: str, lines: list, akun_kas: Iterable[str],
                                  perantara: str, user: dict, entity: Optional[str] = None) -> dict:
    """Satu (bulan sama / tanpa baris kas) atau dua jurnal (bulan beda). Idempoten per bagian: jurnal yang sudah ada
    (`cari`) dipakai ulang, sehingga posting ulang hanya melengkapi bagian yang belum. Bila jurnal bayar gagal, jurnal
    beban yang BARU dibuat dibatalkan lagi (dokumen tetap belum dibayar dan bisa diulang).

    `posting`/`cari` = `_create_posted_je`/`_find_existing_je` milik pemanggil (supaya penggantinya di uji ikut terpakai).
    Hasil: {ok, je_id, je_number, je_bayar_id?, je_bayar_number?, terpisah, lines, lines_bayar} | {ok: False, error}."""
    kas = set(akun_kas)
    ada_kas = any(ln.get("account_code") in kas for ln in lines)
    kw = {"entity": entity} if entity else {}

    async def satu(d, ref, baris, catatan):
        lama = await cari(db, source_module, ref)
        if lama:
            return {"ok": True, "je_id": lama.get("id"), "je_number": lama.get("je_number"), "already_posted": True}
        return await posting(db, d, catatan, source_module, ref, baris, user, **kw)

    if not ada_kas or bulan_sama(tgl_beban, tgl_bayar):
        res = await satu(tgl_bayar if ada_kas else tgl_beban, source_ref, lines, memo)
        return {**res, "terpisah": False, "lines": lines, "lines_bayar": []}
    beban, bayar = pisah_baris(lines, kas, perantara, f"{memo} — perantara pembayaran")
    a = await satu(tgl_beban, source_ref, beban, memo)
    if not a.get("ok"):
        return {**a, "terpisah": True}
    b = await satu(tgl_bayar, f"{source_ref}{SUFIKS_BAYAR}", bayar, f"{memo} — pembayaran")
    if not b.get("ok"):
        if not a.get("already_posted"):
            from routes import rahaza_posting as rp
            await rp._void_je_by_source(db, source_module, source_ref, user,
                                        reason="jurnal pembayaran gagal", boleh_balik=False, **kw)
        return {"ok": False, "error": b.get("error"), "terpisah": True}
    return {"ok": True, "je_id": a.get("je_id"), "je_number": a.get("je_number"), "je_bayar_id": b.get("je_id"),
            "je_bayar_number": b.get("je_number"), "terpisah": True, "lines": beban, "lines_bayar": bayar}
