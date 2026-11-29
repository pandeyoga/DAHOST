"""Aturan kehadiran & potongan gaji — fungsi hitung MURNI (30 Nov 2026, keputusan owner).

Owner: aturan potongan (terlambat, izin, sakit, alpa, setengah hari, dll.) harus bisa diatur HR tanpa ubah
program, belum final sehingga harus mudah disesuaikan. Gaji per hari = (gaji pokok + komponen bertanda "ikut
dihitung dalam gaji per hari") ÷ hari kerja aktif periode; angka itu dipakai sebagai nilai potongan tidak masuk.
Upah per menit = gaji per hari ÷ (jam kerja per hari × 60), jam kerja bawaan 7 (8 jam shift − 1 jam istirahat).

Modul ini tanpa basis data. Penyimpanan berversi per kelompok ada di `core.aturan_kehadiran_simpan`; mesin hitung
satu-satunya (`routes.rahaza_payroll_shared._compute_payslip_for_employee`) memakai fungsi di sini.

Toleransi terlambat TIDAK diatur di sini — hanya di master shift (menit terlambat yang tersimpan sudah dikurangi
toleransi). Aturan lama `late_penalty`/`attendance_bonus` (rahaza_payroll_settings) dikonversi tanpa kehilangan
arti oleh `dari_pengaturan_lama`.
"""
from __future__ import annotations

import copy
import math
from typing import Optional

CARA_TELAT = ("tidak", "rp_per_menit", "prorata_menit", "prorata_blok", "flat", "bertingkat")
TINDAKAN_TINGKAT = ("rp", "prorata", "setengah_hari", "satu_hari")
NILAI_POTONG = ("0", "0.5", "1", "rp")
BARIS = ("alpa", "izin_tanpa_bukti", "izin_dengan_bukti", "sakit_tanpa_surat", "sakit_dengan_surat",
         "cuti_dibayar", "cuti_tanpa_gaji", "setengah_hari")
LABEL_BARIS = {
    "alpa": "Alpa", "izin_tanpa_bukti": "Izin tanpa bukti", "izin_dengan_bukti": "Izin dengan bukti",
    "sakit_tanpa_surat": "Sakit tanpa surat dokter", "sakit_dengan_surat": "Sakit dengan surat dokter",
    "cuti_dibayar": "Cuti dibayar", "cuti_tanpa_gaji": "Cuti tanpa gaji", "setengah_hari": "Izin setengah hari",
    "tanpa_catatan": "Hari tanpa catatan absen",
}
# Kalimat alasan bonus hangus per baris (angka hari diisi pemanggil).
_ALASAN = {
    "alpa": "{n} hari alpa", "izin_tanpa_bukti": "{n} hari izin tanpa bukti",
    "izin_dengan_bukti": "{n} hari izin dengan bukti", "sakit_tanpa_surat": "{n} hari sakit tanpa surat",
    "sakit_dengan_surat": "{n} hari sakit dengan surat", "cuti_dibayar": "{n} hari cuti",
    "cuti_tanpa_gaji": "{n} hari cuti tanpa gaji", "setengah_hari": "{n} kali izin setengah hari",
}


def _baris(potong="0", uang_harian="hilang", bonus="tetap") -> dict:
    return {"potong": potong, "rp": 0, "uang_harian": uang_harian, "bonus": bonus, "bonus_toleransi": 0}


DEFAULT_ATURAN: dict = {
    "jam_kerja_per_hari": 7,
    "telat": {"cara": "tidak", "rp_per_menit": 0, "flat": 0, "blok_menit": 60, "tingkat": []},
    "pulang_cepat": "catat",
    "kejadian": {
        "alpa": _baris("1", "hilang", "hangus"),
        "izin_tanpa_bukti": _baris("1", "hilang", "hangus"),
        "izin_dengan_bukti": _baris("0", "hilang", "tetap"),
        "sakit_tanpa_surat": _baris("1", "hilang", "hangus"),
        "sakit_dengan_surat": _baris("0", "hilang", "tetap"),
        "cuti_dibayar": _baris("0", "hilang", "tetap"),
        "cuti_tanpa_gaji": _baris("1", "hilang", "tetap"),
        "setengah_hari": _baris("0.5", "dibayar", "hangus"),
    },
    "terlambat_bonus": {"bonus": "hangus", "toleransi_kali": 0, "batas_menit": 0},
    "tanpa_catatan": "hr_wajib_pilih",
    "min_hari_hadir_bonus": 0,
    "bonus_aktif": True,
}


# ═══ Validasi ════════════════════════════════════════════════════════════════
def _angka(v, nama: str, *, lo: float = 0, hi: Optional[float] = None, bulat: bool = False) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{nama} harus berupa angka.")
    if not math.isfinite(x) or x < lo or (hi is not None and x > hi):
        batas = f"{lo:g}" + (f"–{hi:g}" if hi is not None else " atau lebih")
        raise ValueError(f"{nama} harus {batas}.")
    return int(round(x)) if bulat else x


def _pilihan(v, nama: str, pilihan: tuple) -> str:
    s = str(v)
    if s not in pilihan:
        raise ValueError(f"Pilihan {nama} tidak dikenal.")
    return s


def normalisasi(data: Optional[dict]) -> dict:
    """Aturan lengkap = bawaan ditimpa `data`; kunci asing dibuang. Nilai tidak sah → ValueError (kalimat staf)."""
    d = data or {}
    out = copy.deepcopy(DEFAULT_ATURAN)
    if "jam_kerja_per_hari" in d:
        out["jam_kerja_per_hari"] = _angka(d["jam_kerja_per_hari"], "Jam kerja per hari", lo=1, hi=24)
    t_in = d.get("telat") or {}
    t = out["telat"]
    if "cara" in t_in:
        t["cara"] = _pilihan(t_in["cara"], "cara potong terlambat", CARA_TELAT)
    for k, nama in (("rp_per_menit", "Potongan per menit"), ("flat", "Potongan per kejadian")):
        if k in t_in:
            t[k] = _angka(t_in[k], nama, bulat=True)
    if "blok_menit" in t_in:
        t["blok_menit"] = _angka(t_in["blok_menit"], "Blok menit", lo=1, hi=480, bulat=True)
    if "tingkat" in t_in:
        tingkat = []
        for i, r in enumerate(t_in.get("tingkat") or [], start=1):
            dari = _angka(r.get("dari", 0), f"Tingkat {i}: dari menit", bulat=True)
            sampai = r.get("sampai")
            sampai = None if sampai in (None, "") else _angka(sampai, f"Tingkat {i}: sampai menit", bulat=True)
            if sampai is not None and sampai < dari:
                raise ValueError(f"Tingkat {i}: 'sampai menit' lebih kecil dari 'dari menit'.")
            tindakan = _pilihan(r.get("tindakan", "rp"), f"tindakan tingkat {i}", TINDAKAN_TINGKAT)
            tingkat.append({"dari": dari, "sampai": sampai, "tindakan": tindakan,
                            "rp": _angka(r.get("rp", 0) or 0, f"Tingkat {i}: Rp", bulat=True)})
        t["tingkat"] = sorted(tingkat, key=lambda r: r["dari"])
    if "pulang_cepat" in d:
        out["pulang_cepat"] = _pilihan(d["pulang_cepat"], "pulang cepat", ("catat", "seperti_telat"))
    for nama, row in (d.get("kejadian") or {}).items():
        if nama not in out["kejadian"]:
            continue
        r = out["kejadian"][nama]
        label = LABEL_BARIS[nama]
        if "potong" in row:
            r["potong"] = _pilihan(row["potong"], f"potong gaji ({label})", NILAI_POTONG)
        if "rp" in row:
            r["rp"] = _angka(row["rp"] or 0, f"Potongan Rp ({label})", bulat=True)
        if "uang_harian" in row:
            r["uang_harian"] = _pilihan(row["uang_harian"], f"uang harian ({label})", ("hilang", "dibayar"))
        if "bonus" in row:
            r["bonus"] = _pilihan(row["bonus"], f"bonus kehadiran ({label})", ("tetap", "hangus"))
        if "bonus_toleransi" in row:
            r["bonus_toleransi"] = _angka(row["bonus_toleransi"] or 0, f"Toleransi bonus ({label})")
    tb_in = d.get("terlambat_bonus") or {}
    tb = out["terlambat_bonus"]
    if "bonus" in tb_in:
        tb["bonus"] = _pilihan(tb_in["bonus"], "bonus kehadiran (terlambat)", ("tetap", "hangus"))
    for k, nama in (("toleransi_kali", "Toleransi terlambat"), ("batas_menit", "Batas menit terlambat")):
        if k in tb_in:
            tb[k] = _angka(tb_in[k] or 0, nama, bulat=True)
    if "tanpa_catatan" in d:
        out["tanpa_catatan"] = _pilihan(d["tanpa_catatan"], "hari tanpa catatan", ("hr_wajib_pilih", "anggap_alpa"))
    if "min_hari_hadir_bonus" in d:
        out["min_hari_hadir_bonus"] = _angka(d["min_hari_hadir_bonus"] or 0, "Minimal hari hadir", bulat=True)
    if "bonus_aktif" in d:
        out["bonus_aktif"] = bool(d["bonus_aktif"])
    return out


# ═══ Konversi pengaturan lama ════════════════════════════════════════════════
def dari_pengaturan_lama(late: Optional[dict], bonus: Optional[dict]) -> dict:
    """`late_penalty` + `attendance_bonus` lama (rahaza_payroll_settings) → aturan baru dengan arti yang sama."""
    d: dict = {"telat": {"cara": "tidak"}, "kejadian": {}}
    lt = late or {}
    if lt.get("enabled"):
        mode = lt.get("mode") or "per_minute"
        if mode == "per_minute":
            d["telat"] = {"cara": "rp_per_menit", "rp_per_menit": lt.get("amount_per_minute") or 0}
        elif mode == "per_occurrence":
            d["telat"] = {"cara": "flat", "flat": lt.get("amount_per_occurrence") or 0}
        elif mode == "tiered":
            d["telat"] = {"cara": "bertingkat", "tingkat": [
                {"dari": r.get("from_minutes") or 0, "sampai": r.get("to_minutes"), "tindakan": "rp",
                 "rp": r.get("amount") or 0} for r in (lt.get("tiers") or [])]}
    b = bonus or {}
    if b:
        if b.get("enabled") is False:
            d["bonus_aktif"] = False
        alpa_on = b.get("forfeit_if_alpa", b.get("require_full_attendance", True))
        d["kejadian"]["alpa"] = {"bonus": "hangus" if alpa_on else "tetap",
                                 "bonus_toleransi": b.get("max_alpa_days") or 0}
        izin_on = b.get("forfeit_if_izin_no_note", True)
        for nama in ("izin_tanpa_bukti", "sakit_tanpa_surat"):
            d["kejadian"][nama] = {"bonus": "hangus" if izin_on else "tetap",
                                   "bonus_toleransi": b.get("max_izin_no_note_days") or 0}
        d["terlambat_bonus"] = {"bonus": "hangus" if b.get("forfeit_if_late", True) else "tetap",
                                "toleransi_kali": b.get("max_late_days_allowed") or 0,
                                "batas_menit": b.get("late_minutes_limit") or 0}
        d["min_hari_hadir_bonus"] = b.get("min_days_present") or 0
    return normalisasi(d)


# ═══ Hitung ══════════════════════════════════════════════════════════════════
def gaji_harian(dasar_bulanan: float, hari_kerja_periode: int) -> float:
    n = int(hari_kerja_periode or 0)
    return float(dasar_bulanan or 0) / n if n > 0 else 0.0


def upah_menit(gaji_hari: float, jam_kerja: float) -> float:
    j = float(jam_kerja or 0)
    return float(gaji_hari or 0) / (j * 60) if j > 0 else 0.0


def potong_telat(menit: int, aturan: dict, gaji_hari: float) -> int:
    """Potongan terlambat SATU hari. Dibatasi paling besar satu gaji harian (bila gaji harian diketahui)."""
    m = int(menit or 0)
    if m <= 0:
        return 0
    t = aturan.get("telat") or {}
    cara = t.get("cara") or "tidak"
    per_menit = upah_menit(gaji_hari, aturan.get("jam_kerja_per_hari") or 7)
    amt = 0.0
    if cara == "rp_per_menit":
        amt = m * float(t.get("rp_per_menit") or 0)
    elif cara == "prorata_menit":
        amt = m * per_menit
    elif cara == "prorata_blok":
        blok = int(t.get("blok_menit") or 60)
        amt = math.ceil(m / blok) * blok * per_menit
    elif cara == "flat":
        amt = float(t.get("flat") or 0)
    elif cara == "bertingkat":
        for r in t.get("tingkat") or []:
            if m >= int(r.get("dari") or 0) and (r.get("sampai") is None or m <= int(r["sampai"])):
                tindakan = r.get("tindakan") or "rp"
                amt = {"rp": float(r.get("rp") or 0), "prorata": m * per_menit,
                       "setengah_hari": gaji_hari / 2, "satu_hari": gaji_hari}.get(tindakan, 0.0)
                break
    if gaji_hari > 0:
        amt = min(amt, gaji_hari)
    return int(round(amt))


def baris_kejadian(hari: dict) -> Optional[str]:
    """Baris tabel kejadian untuk satu hari kerja hasil `rahaza_payroll_rules.classify_days`.

    Keputusan HR per pengajuan (dibayar / tidak) memilih baris: dibayar → "dengan bukti/surat", tidak → "tanpa".
    Izin/sakit/cuti SETENGAH hari yang tidak dibayar → baris "setengah_hari"."""
    kind = hari.get("kind")
    if kind == "alpa":
        return "alpa"
    if kind == "tanpa_catatan":
        return "tanpa_catatan"
    if kind not in ("cuti_dibayar", "tidak_dibayar"):
        return None
    status = hari.get("status") or "cuti"
    dibayar = kind == "cuti_dibayar"
    setengah = bool(hari.get("half")) or float(hari.get("weight") or 0) == 0.5
    if not dibayar and setengah:
        return "setengah_hari"
    if status == "izin":
        return "izin_dengan_bukti" if dibayar else "izin_tanpa_bukti"
    if status == "sakit":
        return "sakit_dengan_surat" if dibayar else "sakit_tanpa_surat"
    return "cuti_dibayar" if dibayar else "cuti_tanpa_gaji"


def efek_kejadian(baris: str, aturan: dict, gaji_hari: float, setengah: bool = False) -> dict:
    """Akibat satu hari kejadian: potongan Rp, bobot hari, uang harian dibayar?, bonus kehadiran hangus?

    `setengah` = kejadian setengah hari (mis. alpa setengah hari) → potongan baris dikali 0,5; baris
    "setengah_hari" sudah berarti setengah hari sehingga tidak dikali lagi."""
    if baris == "tanpa_catatan":
        if aturan.get("tanpa_catatan") == "anggap_alpa":
            return efek_kejadian("alpa", aturan, gaji_hari, setengah)
        return {"potong_rp": 0, "bobot": 0.0, "uang_harian": False, "bonus_hangus": False}
    r = (aturan.get("kejadian") or {}).get(baris) or DEFAULT_ATURAN["kejadian"].get(baris) or _baris()
    faktor = 0.5 if (setengah and baris != "setengah_hari") else 1.0
    if r.get("potong") == "rp":
        rp = float(r.get("rp") or 0) * faktor
        bobot = (rp / gaji_hari) if gaji_hari > 0 else 0.0
    else:
        bobot = float(r.get("potong") or 0) * faktor
        rp = bobot * gaji_hari
    # Tinjauan 30 Nov: izin/sakit/cuti DIBAYAR setengah hari → uang harian mengikuti baris "setengah hari" (staf
    # masih masuk setengah hari). Dulu baris "dengan bukti" (uang harian hilang) → setengah hari dibayar kehilangan
    # uang makan, sedangkan setengah hari TIDAK dibayar mendapatkannya.
    r_uang = r
    if setengah and baris in ("izin_dengan_bukti", "sakit_dengan_surat", "cuti_dibayar"):
        r_uang = ((aturan.get("kejadian") or {}).get("setengah_hari")
                  or DEFAULT_ATURAN["kejadian"]["setengah_hari"])
    return {"potong_rp": int(round(rp)), "bobot": bobot, "uang_harian": r_uang.get("uang_harian") == "dibayar",
            "bonus_hangus": r.get("bonus") == "hangus"}


def _n(x) -> str:
    return f"{float(x):g}"


def alasan_bonus_hangus(aturan: dict, hitung: dict) -> list:
    """Alasan bonus kehadiran hangus; [] = tetap dibayar.

    `hitung` = {"baris": {nama_baris: jumlah_hari}, "hari_telat": int, "menit_telat": int, "hari_hadir": int}
    (hari_hadir sudah termasuk hari kerja tanpa catatan yang dianggap hadir)."""
    if not aturan.get("bonus_aktif", True):
        return []
    out = []
    hadir = int(hitung.get("hari_hadir") or 0)
    if hadir <= 0:
        out.append("tidak ada hari hadir")
    rows = aturan.get("kejadian") or {}
    for nama in BARIS:
        n = float((hitung.get("baris") or {}).get(nama) or 0)
        r = rows.get(nama) or {}
        if n > 0 and r.get("bonus") == "hangus" and n > float(r.get("bonus_toleransi") or 0):
            out.append(_ALASAN[nama].format(n=_n(n)))
    tb = aturan.get("terlambat_bonus") or {}
    hari_telat = int(hitung.get("hari_telat") or 0)
    if tb.get("bonus") == "hangus" and hari_telat > int(tb.get("toleransi_kali") or 0):
        out.append(f"terlambat {hari_telat} hari")
    batas = int(tb.get("batas_menit") or 0)
    menit = int(hitung.get("menit_telat") or 0)
    if batas > 0 and menit > batas:
        out.append(f"terlambat {menit} menit (batas {batas})")
    minimal = int(aturan.get("min_hari_hadir_bonus") or 0)
    if minimal > 0 and hadir < minimal:
        out.append(f"hadir {hadir} hari (minimal {minimal})")
    return out
