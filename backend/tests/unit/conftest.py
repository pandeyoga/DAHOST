"""Fixture bersama uji unit.

Bulan Marketing (``core.bulan_marketing``) menyimpan aturan berversi di cache proses. Tiap uji mulai dari aturan
bawaan (bulan kalender) supaya uji tidak saling memengaruhi; uji yang memeriksa aturan lama 26–25 memakai fixture
``bulan_26_25``.
"""
import pytest

from core import bulan_marketing as _bulan


@pytest.fixture(autouse=True)
def _bulan_marketing_bawaan():
    _bulan.atur_versi(_bulan.VERSI_BAWAAN)
    yield
    _bulan.atur_versi(_bulan.VERSI_BAWAAN)


@pytest.fixture
def bulan_26_25():
    """Aturan lama: bulan Marketing = tanggal 26 bulan lalu s/d 25 (dipakai sampai 7 Des 2026)."""
    _bulan.atur_versi([{"berlaku_mulai": "2000-01", "hari_mulai": 26}])
    yield
