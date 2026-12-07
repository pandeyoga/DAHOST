"""Daftar periksa tutup buku — aturan MURNI (keputusan owner B9a, 30 Nov 2026).

Aturan owner: buku ikut bulan kalender. Tanggal 1 bulan berikutnya tiap divisi menyerahkan laporan + bukti ke
Accounting; tanggal 2–5 Accounting mencocokkan rekening koran dan menyelesaikan laporan bulanan. Dulu tidak ada daftar
periksa, tanggal target, atau catatan divisi mana yang sudah menyerahkan bukti, dan tombol Tutup tidak memeriksa apa pun.

Berkas ini hanya MENILAI fakta yang sudah dikumpulkan (`core.tutup_buku_fakta.kumpulkan_fakta`) — tanpa basis data,
supaya setiap kalimat dan status bisa diuji. Tiga status per pemeriksaan:
  * ``ok``     — beres;
  * ``belum``  — ada yang harus dibereskan (jumlah + tautan ke menu tempat memperbaikinya);
  * ``kosong`` — modul sumbernya belum pernah dipakai / tidak berlaku untuk CV ini → "tidak ada data", TIDAK menahan.
Daftar lengkap = tidak ada pemeriksaan ``belum`` dan keenam divisi sudah ditandai "laporan + bukti diterima" atau
"tidak berlaku" (review 30 Nov: mis. Marketing/Gudang/HRD di CV Sukma).
Menutup bulan yang belum lengkap tetap boleh, tetapi wajib alasan (`routes.rahaza_periods.close_period`).
"""
from __future__ import annotations

from calendar import monthrange
from datetime import date
from typing import Iterable, Optional

from core.entities import entity_short

OK, BELUM, KOSONG = "ok", "belum", "kosong"
KOLEKSI_SERAH = "finance_tutup_buku_serah"      # tanda serah bukti per (CV, periode, divisi)

# Divisi yang menyerahkan laporan + bukti ke Accounting tanggal 1 (urutan = urutan di layar).
DIVISI: tuple[tuple[str, str], ...] = (
    ("marketing", "Marketing"), ("gudang", "Gudang"), ("produksi", "Produksi/CMT"),
    ("pengadaan", "Pengadaan"), ("hrd", "HRD"), ("kas", "Kas"),
)
LABEL_DIVISI = dict(DIVISI)
# Status tanda per (CV, bulan, divisi). "Tidak berlaku" (review 30 Nov: mis. Marketing/Gudang/HRD di CV Sukma) dihitung
# beres sama seperti "diterima"; keduanya dicatat siapa & kapan.
DITERIMA, TIDAK_BERLAKU, BELUM_SERAH = "diterima", "tidak_berlaku", "belum"
STATUS_SERAH = (DITERIMA, TIDAK_BERLAKU, BELUM_SERAH)


def status_serah(tanda: Optional[dict]) -> str:
    """Status tanda divisi; dokumen lama hanya punya `diterima` (bool)."""
    t = tanda or {}
    st = t.get("status")
    if st in STATUS_SERAH:
        return st
    return DITERIMA if t.get("diterima") else BELUM_SERAH

PEMERIKSAAN: tuple[tuple[str, str], ...] = (
    ("jurnal", "Semua dokumen masuk jurnal"),
    ("draf", "Tidak ada jurnal draf atau pencairan tertahan"),
    ("bank", "Rekonsiliasi bank"),
    ("marketplace", "Pencairan marketplace per toko"),
    ("opname", "Opname stok akhir bulan"),
    ("tagihan", "Tagihan pemasok & CMT dijurnal"),
    ("kasbon", "Kasbon & uang muka lewat jatuh tempo"),
    ("gaji", "Penggajian bulan ini final"),
    ("penyusutan", "Penyusutan & akrual"),
    ("antar_cv", "Saldo antar CV cocok"),
    # 7 Des 2026: insentif Marketing dijurnal bertanggal akhir bulan — disetujui sebelum bulan ditutup.
    ("insentif", "Insentif Marketing disetujui"),
)

HARI_SERAH, HARI_TUTUP = 1, 5          # tanggal di bulan berikutnya
OPNAME_DARI_HARI = 25                  # jendela opname akhir bulan: tgl 25 bulan ini … tgl 5 bulan berikutnya

_BULAN = ("Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober",
          "November", "Desember")
_BULAN_PENDEK = ("Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des")
_CV_DA = "CV Dewi Aditya"


# ── tanggal ─────────────────────────────────────────────────────────────────────────────────────────────────────
def _ym(period_code: str) -> tuple[int, int]:
    try:
        y, m = int(str(period_code)[:4]), int(str(period_code)[5:7])
    except (TypeError, ValueError):
        raise ValueError(f"Kode periode '{period_code}' tidak valid (format YYYY-MM).")
    if len(str(period_code)) != 7 or str(period_code)[4] != "-" or not 1 <= m <= 12:
        raise ValueError(f"Kode periode '{period_code}' tidak valid (format YYYY-MM).")
    return y, m


def geser_bulan(period_code: str, n: int) -> str:
    y, m = _ym(period_code)
    k = y * 12 + (m - 1) + n
    return f"{k // 12:04d}-{k % 12 + 1:02d}"


def rentang(period_code: str) -> tuple[str, str]:
    """('YYYY-MM-01', 'YYYY-MM-<akhir>')."""
    y, m = _ym(period_code)
    return f"{period_code}-01", f"{period_code}-{monthrange(y, m)[1]:02d}"


def tanggal_target(period_code: str) -> dict:
    nxt = geser_bulan(period_code, 1)
    return {"serah_divisi": f"{nxt}-{HARI_SERAH:02d}", "tutup": f"{nxt}-{HARI_TUTUP:02d}"}


def jendela_opname(period_code: str) -> tuple[str, str]:
    return f"{period_code}-{OPNAME_DARI_HARI:02d}", f"{geser_bulan(period_code, 1)}-{HARI_TUTUP:02d}"


def label_bulan(period_code: str) -> str:
    y, m = _ym(period_code)
    return f"{_BULAN[m - 1]} {y}"


def tgl_id(iso: str) -> str:
    """'2026-11-05' → '05 Nov 2026' (sama dengan formatDateID di layar)."""
    s = str(iso or "")[:10]
    try:
        y, m, d = int(s[:4]), int(s[5:7]), int(s[8:10])
        return f"{d:02d} {_BULAN_PENDEK[m - 1]} {y}"
    except (ValueError, IndexError):
        return s or "—"


def _rp(v) -> str:
    return "Rp " + f"{round(float(v or 0)):,.0f}".replace(",", ".")


def _gabung(nama: Iterable[str], batas: int = 4) -> str:
    nama = [str(x) for x in nama if x]
    lebih = len(nama) - batas
    return ", ".join(nama[:batas]) + (f", dan {lebih} lainnya" if lebih > 0 else "")


def _per_jenis(d: dict) -> str:
    return ", ".join(f"{k} {v}" for k, v in d.items() if v)


# ── penilai per pemeriksaan: fakta → (status, keterangan, jumlah, tautan, petunjuk) ──────────────────────────────
def _t(label: str, modul: str, tab: Optional[str] = None) -> dict:
    return {"label": label, "modul": modul, "tab": tab}


def _jurnal(f, ctx):
    n = int(f.get("jumlah") or 0)
    if not n:
        return OK, f"Tidak ada dokumen {ctx['bulan']} yang jurnalnya gagal.", 0, [], None
    return (BELUM, f"{n} dokumen bulan ini belum masuk jurnal: {_per_jenis(f.get('per_jenis') or {})}.", n,
            [_t("Belum masuk jurnal", "fin-journal-hub", "tertunda")], None)


# Pencairan uang yang sudah disetujui tetapi belum dibayar/diposting (kode fakta → kalimat, menu tempat mencairkan).
PENCAIRAN = {
    "kasbon": ("kasbon disetujui HR belum dicairkan", ("Kasbon & uang muka", "fin-kasbon", "kasbon")),
    "klaim": ("klaim biaya karyawan disetujui belum dicairkan", ("Klaim karyawan", "fin-expenses", "settlement")),
    "dinas": ("penyelesaian perjalanan dinas belum diposting", ("Perjalanan dinas", "fin-settlement-queue", None)),
}


def _draf(f, ctx):
    nj = int(f.get("jurnal") or 0)
    cair = {k: int(v or 0) for k, v in (f.get("pencairan") or {}).items() if v and k in PENCAIRAN}
    n = nj + sum(cair.values())
    if not n:
        return OK, "Tidak ada jurnal draf atau pencairan yang tertahan.", 0, [], None
    bagian = ([f"{nj} jurnal bulan ini masih draf"] if nj else []) + [f"{v} {PENCAIRAN[k][0]}" for k, v in cair.items()]
    tautan = ([_t("Daftar jurnal", "fin-journal-hub", "list")] if nj else []) + [_t(*PENCAIRAN[k][1]) for k in cair]
    return BELUM, " · ".join(bagian) + ".", n, tautan, None


def _bank(f, ctx):
    rek = f.get("rekening") or []
    if not f.get("dipakai"):
        return (KOSONG, "Rekonsiliasi bank belum pernah dipakai — belum ada data untuk diperiksa.", None,
                [_t("Rekonsiliasi bank", "fin-bank-recon")] if rek else [], None)
    if not rek:
        return KOSONG, "Tidak ada rekening bank aktif untuk CV ini.", None, [], None
    belum = [r.get("nama") for r in rek if not r.get("selesai")]
    if not belum:
        return OK, f"Semua {len(rek)} rekening bank sudah direkonsiliasi untuk {ctx['bulan']}.", 0, [], None
    return (BELUM, f"{len(belum)} dari {len(rek)} rekening belum direkonsiliasi (sesi disetujui): {_gabung(belum)}.",
            len(belum), [_t("Rekonsiliasi bank", "fin-bank-recon")], None)


def _marketplace(f, ctx):
    if not f.get("berlaku"):
        return KOSONG, f"Toko marketplace dibukukan di {_CV_DA} — tidak berlaku untuk CV ini.", None, [], None
    toko = f.get("toko") or []
    if not toko or not f.get("dipakai"):
        return KOSONG, "Tidak ada data toko atau pencairan marketplace.", None, [], None
    # Review 30 Nov: pencairan hanya WAJIB untuk toko yang punya pesanan impor (dihitung omzet) di bulan ini (WIB).
    jual = [t for t in toko if t.get("pesanan")]
    sepi = [t.get("nama") for t in toko if not t.get("pesanan") and not t.get("jumlah")]
    kosong = [t.get("nama") for t in jual if not t.get("jumlah")]
    selisih = sum(int(t.get("selisih") or 0) for t in toko)
    tambahan = f" {len(sepi)} toko tidak ada penjualan: {_gabung(sepi)}." if sepi else ""
    if not kosong and not selisih:
        if not jual:
            return OK, f"Tidak ada penjualan toko marketplace di {ctx['bulan']}.{tambahan}", 0, [], None
        return (OK, f"Pencairan {len(jual)} toko yang berjualan tercatat untuk {ctx['bulan']}.{tambahan}", 0, [],
                None)
    bagian = ([f"{len(kosong)} toko berjualan tetapi belum ada pencairan bulan ini: {_gabung(kosong)}"] if kosong
              else []) + ([f"{selisih} pencairan masih ada selisih hitungan"] if selisih else [])
    return (BELUM, " · ".join(bagian) + ".", len(kosong) + selisih,
            [_t("Dana dilepas", "fin-marketplace-settlement", "settlements")], None)


def _opname(f, ctx):
    if not f.get("berlaku"):
        return KOSONG, f"Stok dibukukan di {_CV_DA} — tidak berlaku untuk CV ini.", None, [], None
    if not f.get("dipakai"):
        return KOSONG, "Opname stok belum pernah dipakai — belum ada data untuk diperiksa.", None, [], None
    ok, tunda = f.get("disetujui") or [], f.get("tertunda") or []
    jendela = f"{tgl_id(f.get('dari'))} – {tgl_id(f.get('sampai'))}"
    petunjuk = "Diselesaikan Gudang di Portal Gudang › Opname."
    if ok and not tunda:
        daftar = _gabung(f"{s.get('nomor')} ({tgl_id(s.get('tanggal'))})" for s in ok)
        return OK, f"Opname akhir bulan sudah disetujui: {daftar}.", 0, [], None
    bagian = ([] if ok else [f"Belum ada opname stok yang disetujui pada {jendela}"]) + \
             ([f"{len(tunda)} sesi opname belum disetujui: {_gabung(s.get('nomor') for s in tunda)}"] if tunda else [])
    return BELUM, " · ".join(bagian) + ".", len(tunda) or 1, [], petunjuk


def _tagihan(f, ctx):
    if not f.get("dipakai"):
        return KOSONG, "Belum ada tagihan pemasok atau CMT.", None, [], None
    ap, cmt = int(f.get("pemasok") or 0), int(f.get("cmt") or 0)
    if not ap and not cmt:
        return OK, f"Semua tagihan pemasok & CMT bertanggal {ctx['bulan']} sudah dijurnal.", 0, [], None
    bagian = ([f"{ap} tagihan pemasok"] if ap else []) + ([f"{cmt} tagihan CMT"] if cmt else [])
    return (BELUM, f"{' dan '.join(bagian)} bertanggal bulan ini belum dijurnal (termasuk draf), "
                   f"senilai {_rp(f.get('nilai'))}.", ap + cmt, [_t("Hutang", "fin-ap-hub", "belum_dibayar")], None)


def _kasbon(f, ctx):
    if not f.get("dipakai"):
        return KOSONG, "Belum ada kasbon atau uang muka karyawan untuk CV ini.", None, [], None
    ks, um = list(f.get("kasbon") or []), int(f.get("uang_muka") or 0)
    if not ks and not um:
        return OK, f"Tidak ada kasbon atau uang muka yang lewat jatuh tempo sampai akhir {ctx['bulan']}.", 0, [], None
    bagian = ([f"{len(ks)} kasbon/pinjaman lewat jatuh tempo potong gaji belum lunas: {_gabung(ks)}"] if ks else []) + \
             ([f"{um} uang muka karyawan lewat batas nota"] if um else [])
    tautan = ([_t("Kasbon & pinjaman", "fin-kasbon", "kasbon")] if ks else []) + \
             ([_t("Uang muka", "fin-kasbon", "advances")] if um else [])
    return BELUM, " · ".join(bagian) + ".", len(ks) + um, tautan, None


def _gaji(f, ctx):
    if not f.get("berlaku"):
        return KOSONG, f"Gaji karyawan dibukukan di {_CV_DA} — tidak berlaku untuk CV ini.", None, [], None
    if not f.get("dipakai"):
        return KOSONG, "Penggajian belum pernah dipakai — belum ada data untuk diperiksa.", None, [], None
    mulai = f.get("mulai")
    if mulai and ctx["period_code"] < mulai:   # review 30 Nov: gaji sebelum run ERP pertama dicatat lewat jurnal manual
        return (KOSONG, f"Tidak ada data — penggajian ERP belum dipakai untuk bulan ini (run pertama: gaji "
                        f"{label_bulan(mulai)}).", None, [], None)
    runs = f.get("run") or []
    petunjuk = "Diselesaikan di Portal SDM › Penggajian (Dicek Accounting, Final oleh pemilik)."
    if not runs:
        return (BELUM, f"Belum ada penggajian yang berakhir di {ctx['bulan']} (bulan gaji = bulan tanggal akhir "
                       "periode).", 1, [], petunjuk)
    belum = [r for r in runs if r.get("status") != "finalized"]
    if not belum:
        return OK, f"Penggajian {ctx['bulan']} sudah final: {_gabung(r.get('nomor') for r in runs)}.", 0, [], None
    daftar = _gabung(f"{r.get('nomor')} ({r.get('label') or r.get('status')})" for r in belum)
    return BELUM, f"{len(belum)} penggajian bulan ini belum final: {daftar}.", len(belum), [], petunjuk


def _penyusutan(f, ctx):
    aset, akr = bool(f.get("aset_dipakai")), bool(f.get("akrual_dipakai"))
    if not aset and not akr:
        return KOSONG, "Aset tetap dan akrual belum pernah dipakai untuk CV ini.", None, [], None
    dep = int(f.get("penyusutan_belum") or 0) if aset else 0
    draf = int(f.get("akrual_draf") or 0) if akr else 0
    balik = int(f.get("akrual_belum_balik") or 0) if akr else 0
    ulang = int(f.get("berulang_belum") or 0) if akr else 0
    n = dep + draf + balik + ulang
    if not n:
        return OK, f"Penyusutan & akrual {ctx['bulan']} sudah diposting dan akrual bulan lalu sudah dibalik.", 0, [], None
    bagian = ([f"{dep} jadwal penyusutan belum diposting"] if dep else []) + \
             ([f"{draf} akrual bulan ini masih draf"] if draf else []) + \
             ([f"{ulang} akrual berulang belum dibuat untuk bulan ini"] if ulang else []) + \
             ([f"{balik} akrual {ctx['bulan_lalu']} belum dibalik"] if balik else [])
    tautan = ([_t("Penyusutan", "fin-fixed-assets", "depreciation")] if dep else []) + \
             ([_t("Akrual", "fin-acctg-adjust-hub", "accruals")] if draf or balik or ulang else [])
    return BELUM, " · ".join(bagian) + ".", n, tautan, None


def _antar_cv(f, ctx):
    if not f.get("dipakai"):
        return KOSONG, "Belum ada transaksi antar CV.", None, [], None
    if f.get("seimbang"):
        return OK, f"Hutang-piutang antar CV per akhir {ctx['bulan']} sama di kedua buku.", 0, [], None
    sel = f.get("selisih") or []
    daftar = "; ".join(f"{s.get('label')}: selisih {_rp(abs(float(s.get('selisih') or 0)))}" for s in sel)
    return BELUM, f"Saldo antar CV belum cocok — {daftar}.", len(sel) or 1, [_t("Saldo antar CV", "fin-saldo-antar-cv")], None


def _insentif(f, ctx):
    if not f.get("berlaku"):
        return KOSONG, f"Insentif Marketing dibukukan di {_CV_DA} — tidak berlaku untuk CV ini.", None, [], None
    if not f.get("dipakai"):
        return KOSONG, "Insentif Marketing belum dipakai — belum ada skema insentif.", None, [], None
    tautan = [_t("Insentif & bonus", "marketing-incentive")]
    st = f.get("status")
    if st == "disetujui":
        return OK, f"Insentif Marketing {ctx['bulan']} sudah disetujui dan dijurnal.", 0, [], None
    if st == "draf":
        return (BELUM, f"Insentif Marketing {ctx['bulan']} masih draf — menunggu persetujuan pemilik.", 1, tautan,
                "Disetujui di Portal Marketing › Insentif & bonus.")
    return (BELUM, f"Insentif Marketing {ctx['bulan']} belum dihitung.", 1, tautan,
            "Dihitung di Portal Marketing › Insentif & bonus, lalu disetujui pemilik.")


_PENILAI = {"jurnal": _jurnal, "draf": _draf, "bank": _bank, "marketplace": _marketplace, "opname": _opname,
            "tagihan": _tagihan, "kasbon": _kasbon, "gaji": _gaji, "penyusutan": _penyusutan, "antar_cv": _antar_cv,
            "insentif": _insentif}


def _nilai(kode: str, f: Optional[dict], ctx: dict) -> tuple:
    if f is None or f.get("galat"):
        return BELUM, "Pemeriksaan ini gagal dijalankan — muat ulang; bila tetap gagal, hubungi admin.", None, [], None
    return _PENILAI[kode](f, ctx)


# ── susun daftar ────────────────────────────────────────────────────────────────────────────────────────────────
def susun_daftar(fakta: dict, *, period_code: str, entity: str, today: date, serah: Iterable[dict] = (),
                 periode: Optional[dict] = None) -> dict:
    """Daftar periksa satu (CV, bulan) dari fakta + tanda serah bukti divisi + dokumen periode."""
    ctx = {"bulan": label_bulan(period_code), "bulan_lalu": label_bulan(geser_bulan(period_code, -1)),
           "period_code": period_code}
    items = []
    for no, (kode, judul) in enumerate(PEMERIKSAAN, start=1):
        status, ket, jumlah, tautan, petunjuk = _nilai(kode, (fakta or {}).get(kode), ctx)
        items.append({"no": no, "kode": kode, "judul": judul, "status": status, "keterangan": ket, "jumlah": jumlah,
                      "tautan": tautan, "petunjuk": petunjuk})
    tanda = {s.get("divisi"): s for s in (serah or [])}
    divisi = []
    for kode, label in DIVISI:
        s = tanda.get(kode) or {}
        st = status_serah(s)
        divisi.append({"kode": kode, "label": label, "status": st, "diterima": st == DITERIMA,
                       "tidak_berlaku": st == TIDAK_BERLAKU, "beres": st != BELUM_SERAH,
                       "catatan": s.get("catatan") or "", "dicatat_oleh_nama": s.get("dicatat_oleh_nama") or "",
                       "dicatat_pada": s.get("dicatat_pada")})
    n_belum = sum(1 for i in items if i["status"] == BELUM)
    n_terima = sum(1 for d in divisi if d["diterima"])
    n_beres = sum(1 for d in divisi if d["beres"])
    kurang = [i["judul"] for i in items if i["status"] == BELUM] + \
             [f"Bukti divisi {d['label']}" for d in divisi if not d["beres"]]
    target = tanggal_target(period_code)
    status_periode = (periode or {}).get("status")
    hari = today.isoformat()
    return {
        "period_code": period_code, "label": ctx["bulan"], "entity": entity, "entity_label": entity_short(entity),
        "status_periode": status_periode,
        "target": {**target, "serah_lewat": hari > target["serah_divisi"] and n_beres < len(divisi),
                   "tutup_lewat": hari > target["tutup"] and status_periode not in ("closed", "locked")},
        "items": items, "divisi": divisi,
        "ringkas": {"periksa_total": len(items), "periksa_beres": sum(1 for i in items if i["status"] == OK),
                    "periksa_belum": n_belum, "periksa_kosong": sum(1 for i in items if i["status"] == KOSONG),
                    "divisi_total": len(divisi), "divisi_diterima": n_terima, "divisi_tidak_berlaku": n_beres - n_terima,
                    "divisi_beres": n_beres},
        "lengkap": not kurang, "kurang": kurang,
        "riwayat": list((periode or {}).get("history") or []),
    }
