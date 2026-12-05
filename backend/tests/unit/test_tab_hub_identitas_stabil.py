"""Uji sumber HERMETIK — isi tab hub tidak boleh dibuat ulang setiap kali halaman digambar.

5 Des 2026 (owner): di Master Produk › Harga jual per SKU, kata pencarian terhapus sendiri dan daftar kembali tidak
tersaring. Penyebab: peta komponen tab dibuat DI DALAM badan `RahazaModelsAndBOMModule`, sehingga setiap kali halaman
digambar ulang (App.js menyinkronkan `/auth/me` tiap 60 detik dan saat jendela kembali aktif) React menganggap isi
tab komponen baru dan memasangnya dari awal. Peta kini di tingkat modul.
Jalankan:  cd backend && python -m pytest tests/unit/test_tab_hub_identitas_stabil.py -q
"""
import re
from pathlib import Path

import pytest

ERP = Path(__file__).resolve().parents[3] / "frontend" / "src" / "components" / "erp"


def _src(rel: str) -> str:
    p = ERP / rel
    if not p.exists():
        pytest.skip("frontend tidak ada di lingkungan ini")
    return p.read_text(encoding="utf-8")


def test_peta_tab_master_produk_di_tingkat_modul():
    s = _src("RahazaModelsAndBOMModule.jsx")
    i_peta = s.index("const TAB_COMPONENTS = {")
    i_komponen = s.index("export default function RahazaModelsAndBOMModule(")
    assert i_peta < i_komponen
    assert "const COMP = {" not in s
    assert "Component: TAB_COMPONENTS[t.key]" in s


def test_hub_lain_tidak_membuat_komponen_tab_di_dalam_render():
    """Pola yang sama di layar hub lain: `Component: (p) => <X …/>` di dalam badan komponen."""
    pola = re.compile(r"Component:\s*\(?[A-Za-z{}, ]*\)?\s*=>\s*<")
    temuan = []
    for f in ERP.rglob("*.jsx"):
        teks = f.read_text(encoding="utf-8", errors="ignore")
        if "<HubTabs" in teks and pola.search(teks):
            temuan.append(str(f.relative_to(ERP)))
    assert temuan == []
