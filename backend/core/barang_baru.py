"""Barang baru & satuan beli dari portal Pengadaan (owner 13 Des 2026, Fase 2b).

Keputusan owner: "bisa buat dari portal pengadaan saat menambah item tapi harus lengkap, dengan spek yang jelas dan
detail" — barang yang belum ada di master dibuat langsung dari form PR, tetapi SEMUA kolom master yang menentukan
spek wajib terisi (bukan ketik bebas yang kolomnya tidak sesuai). Satuan beli pemasok (roll/bungkus/pack) disimpan
sebagai baris `uoms` master dengan faktor ke satuan stok, sehingga PR/PO ditulis per satuan beli dan stok
dikonversi otomatis.
"""
from __future__ import annotations

import re

JENIS_BARANG = {"fabric": "Kain", "accessory": "Aksesoris", "packaging": "Kemasan", "yarn": "Benang",
                "other": "Bahan pembantu / lainnya"}
PREFIX_KODE = {"fabric": "KN", "accessory": "A", "packaging": "PKG", "yarn": "BNG", "other": "LN"}


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def periksa_barang_baru(body: dict, satuan_sah: list) -> tuple[dict, list]:
    """Validasi isian barang baru. Mengembalikan (isian_bersih, daftar_galat). Fungsi murni (diuji unit)."""
    from core import uom
    b = body or {}
    g: list[str] = []
    jenis = str(b.get("type") or "").strip().lower()
    if jenis not in JENIS_BARANG:
        g.append("Pilih jenis barang (kain, aksesoris, kemasan, benang, atau bahan pembantu).")
    nama = re.sub(r"\s+", " ", str(b.get("name") or "")).strip()
    if len(nama) < 3:
        g.append("Nama barang wajib diisi (minimal 3 huruf).")
    sub = re.sub(r"\s+", " ", str(b.get("sub_category") or "")).strip().lower()
    if not sub:
        g.append("Isi jenis/kelompok barang (mis. kancing, renda, karet, kertas pola).")
    spek = str(b.get("spesifikasi") or b.get("composition") or "").strip()
    if len(spek) < 3:
        g.append("Spesifikasi wajib diisi (bahan, ukuran, ketebalan, merek, dll.).")
    warna = str(b.get("color") or "").strip()
    if jenis == "fabric" and not warna:
        g.append("Warna kain wajib diisi.")
    unit = uom.canonical_unit(b.get("unit"))
    if unit not in satuan_sah:
        g.append("Pilih satuan stok dari daftar.")
    beli = uom.canonical_unit(b.get("satuan_beli") or unit)
    isi = _f(b.get("isi_satuan_beli")) if beli != unit else 1.0
    if beli not in satuan_sah:
        g.append("Pilih satuan beli dari daftar.")
    elif beli != unit and not (isi and isi > 0):
        g.append(f"Isi 1 {beli} dalam {unit or 'satuan stok'} wajib lebih dari 0.")
    lebar, gsm = _f(b.get("width_cm")), _f(b.get("gsm"))
    if jenis == "fabric":
        if not (lebar and lebar > 0):
            g.append("Lebar kain (cm) wajib diisi.")
        if not (gsm and gsm > 0):
            g.append("Gramasi kain (g/m²) wajib diisi.")
    if not str(b.get("category") or "").strip():
        g.append("Pilih kategori barang.")
    bersih = {"type": jenis, "name": nama, "sub_category": sub, "spesifikasi": spek, "color": warna, "unit": unit,
              "satuan_beli": beli, "isi_satuan_beli": isi or 1.0, "width_cm": lebar if jenis == "fabric" else None,
              "gsm": gsm if jenis == "fabric" else None, "category": str(b.get("category") or "").strip(),
              "notes": str(b.get("notes") or "").strip()}
    return bersih, g


def baris_uoms(unit: str, beli: str, isi: float) -> list:
    """Baris `uoms` master: satuan stok (dasar) + satuan beli bawaan."""
    rows = [{"code": unit, "name": unit.upper(), "factor": 1, "is_base": True}]
    if beli and beli != unit:
        rows.append({"code": beli, "name": beli.upper(), "factor": float(isi), "is_base": False,
                     "is_purchase_default": True, "notes": f"1 {beli} = {float(isi):g} {unit}"})
    else:
        rows[0]["is_purchase_default"] = True
    return rows


def awalan_kode(jenis: str, sub: str) -> str:
    huruf = re.sub(r"[^A-Za-z0-9]", "", sub or "").upper()[:3] or "UMM"
    return f"{PREFIX_KODE.get(jenis, 'LN')}-{huruf}-"


def kode_berikut(awalan: str, kode_ada: list) -> str:
    """Kode berikutnya untuk awalan (mis. A-KAR-0003) dari daftar kode yang sudah ada."""
    nomor = 0
    for k in kode_ada:
        m = re.match(re.escape(awalan) + r"(\d+)$", str(k or ""))
        if m:
            nomor = max(nomor, int(m.group(1)))
    return f"{awalan}{nomor + 1:04d}"


def tambah_satuan_beli(uoms: list, base: str, kode: str, isi: float) -> tuple[list, str]:
    """Tambah/aktifkan satuan beli bawaan. Mengembalikan (baris_baru, galat)."""
    rows = [dict(r) for r in (uoms or []) if isinstance(r, dict)]
    if not any(r.get("is_base") or str(r.get("code")) == base for r in rows):
        rows.insert(0, {"code": base, "name": base.upper(), "factor": 1, "is_base": True})
    if kode == base:
        return rows, f"{kode} adalah satuan stok barang ini — pilih satuan kemasan beli (mis. roll, pack, bungkus)."
    ada = next((r for r in rows if str(r.get("code")) == kode), None)
    if ada and abs(float(ada.get("factor") or 0) - float(isi)) > 1e-9:
        return rows, (f"Satuan {kode} sudah ada dengan isi {float(ada.get('factor') or 0):g} {base}. "
                      "Ubah lewat Master Barang bila isinya memang berubah.")
    for r in rows:
        r.pop("is_purchase_default", None)
    if ada:
        ada["is_purchase_default"] = True
    else:
        rows.append({"code": kode, "name": kode.upper(), "factor": float(isi), "is_base": False,
                     "is_purchase_default": True, "notes": f"1 {kode} = {float(isi):g} {base}"})
    return rows, ""
