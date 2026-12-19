"""Uji 19 Des 2026 (owner: "Ya, perbaiki") — Jembatan SKU tidak lagi menyarankan "Buat master" untuk produk yang
modelnya SUDAH ada. Data VPS: 126 dari 161 usulan "Buat master" ternyata model lama (Mave DA-4301/4302 dengan SKU
penjual salah ketik 4031/4032, Rasha 70123, Cilla tanpa SKU penjual, …)."""
import asyncio
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[2]))
sys.path.insert(0, str(HERE.parent))
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "uji")

from _fake_mongo import FakeDB  # noqa: E402
from core import sku_bridge as sb  # noqa: E402


def run(c):
    return asyncio.run(c)


def _v(code, name, warna, ukuran, sing):
    return {'id': f'{code}-{sing}-{ukuran}', 'sku': f'{code}-{sing}-{ukuran}', 'model_id': f'id-{code}',
            'model_code': code, 'model_name': name, 'color_name': warna, 'size_code': ukuran}


VARIAN = [
    _v('DA-4301', 'Mave', 'DUSTY', 'M', 'DST'), _v('DA-4301', 'Mave', 'PUTIH', 'M', 'PTH'),
    _v('DA-4302', 'Mave', 'DUSTY', 'XL', 'DST'), _v('DA-4302', 'Mave', 'PUTIH', 'XL', 'PTH'),
    _v('DA-3701', 'Rasha', 'PUTIH', 'M', 'PTH'), _v('DA-3701', 'Rasha', 'HITAM', 'M', 'HTM'),
    _v('DA-6101', 'Inner knit', 'HITAM', 'ALLSIZE', 'HTM'),
]
MODELS = [{'id': f'id-{c}', 'code': c, 'name': n, 'category': '', 'toks': sb.identity_tokens(n)}
          for c, n in (('DA-4301', 'Mave'), ('DA-4302', 'Mave'), ('DA-3701', 'Rasha'), ('DA-6101', 'Inner knit'))]


def _kp():
    kp = {'models': {}, 'skus': {}, 'tails': {}}
    for v in VARIAN:
        kp['models'].setdefault(v['model_code'], []).append(v)
        kp['skus'][v['sku']] = v
        kp['tails'].setdefault(v['model_code'], [v['model_code']])
        kp['tails'].setdefault(v['model_code'].split('-', 1)[1], [v['model_code']])
    return kp


def _usul(nama, variasi, sku=''):
    return run(sb.suggest(None, product_name=nama, variation=variasi, seller_sku=sku, kpool=_kp(), models=MODELS, pool=[]))


def test_keluarga_model_dari_nama_di_judul():
    f = sb.keluarga_dari_judul(MODELS, 'MAVE VEST - Atasan Vest Knit Rompi Kancing Sleeveless')
    assert f['name'] == 'Mave' and f['codes'] == ['DA-4301', 'DA-4302']
    assert sb.keluarga_dari_judul(MODELS, 'INNER KNIT - Baju Dalaman Wanita')['codes'] == ['DA-6101']
    assert sb.keluarga_dari_judul(MODELS, 'Kemeja polos lengan panjang') == {}
    # "knit" saja tidak cukup untuk "Inner knit": nama model harus tertulis UTUH
    assert sb.keluarga_dari_judul(MODELS, 'Cardigan knit oversize') == {}


def test_pilih_kode_per_ukuran_dan_istilah_standar_jumbo():
    kp, mave = _kp(), ['DA-4301', 'DA-4302']
    assert sb.pilih_anggota(kp, mave, 'XL') == 'DA-4302'
    assert sb.pilih_anggota(kp, mave, 'STD') == 'DA-4301'          # "STANDAR" di listing = M
    assert sb.pilih_anggota(kp, mave, 'JMB') == 'DA-4302'          # "JUMBO" di listing = XL
    assert sb.pilih_anggota(kp, mave, None) is None                # ukuran tidak ditulis = ragu
    assert sb.pilih_anggota(kp, ['DA-6101'], None) == 'DA-6101'


def test_catatan_sku_penjual():
    assert 'salah ketik dari 4302' in sb.catatan_sku_penjual('4032', 'DA-4302')
    assert 'kosong' in sb.catatan_sku_penjual('', 'DA-0012') and '0012' in sb.catatan_sku_penjual('', 'DA-0012')
    assert 'bukan kode model ini (3701)' in sb.catatan_sku_penjual('70123', 'DA-3701')


def test_mave_sku_salah_ketik_diusulkan_tautkan_bukan_buat_master():
    sg = _usul('MAVE VEST - Atasan Vest Knit Rompi Kancing', 'DUSTY, XL / JUMBO', '4032')
    mm = sg['model_match']
    assert sg['recommended_action'] == 'map' and mm['variant_sku'] == 'DA-4302-DST-XL'
    assert 'salah ketik dari 4302' in sg['reason'] and 'SUDAH ada di master' in sg['reason']
    # tetap USULAN: tidak pernah ditautkan / dibuat otomatis (auto_map & Selesaikan massal minta sumber kode)
    assert mm['source'] == sb.SUMBER_NAMA and mm['source'] != sb.SUMBER_KODE
    assert mm['match_confidence'] < sb.AUTO_MIN_CONFIDENCE


def test_rasha_warna_inggris_dan_standar_dicocokkan_ke_varian_model():
    sg = _usul('RASHA BLOUSE - Atasan Blouse Wanita Lengan Puffy', 'WHITE, STANDAR', '70123')
    assert sg['recommended_action'] == 'map' and sg['model_match']['variant_sku'] == 'DA-3701-PTH-M'
    assert 'bukan kode model ini (3701)' in sg['reason']


def test_warna_belum_ada_atau_ukuran_ragu_tetap_tidak_buat_master():
    sg = _usul('MAVE VEST - Atasan Vest Knit', 'NAVY, XL')
    assert sg['recommended_action'] == 'create_variant' and 'jangan buat master baru' in sg['reason']
    assert 'SKU penjual kosong' in sg['reason']
    sg2 = _usul('MAVE VEST - Atasan Vest Knit', 'DUSTY')                # ukuran tidak ditulis, model dipecah M/XL
    assert sg2['recommended_action'] == 'create_variant' and sg2['model_match']['family_codes'] == ['DA-4301', 'DA-4302']
    assert 'jangan buat master baru' in sg2['reason']


def test_sku_penjual_benar_tetap_jalur_kode_pasti():
    sg = _usul('apa saja', 'PUTIH, M', '4301')
    assert sg['model_match']['source'] == sb.SUMBER_KODE and sg['model_match']['variant_sku'] == 'DA-4301-PTH-M'


def test_buat_master_ditolak_bila_nama_model_lama_tertulis_di_judul():
    db = FakeDB()
    db.rahaza_models.docs = [{'id': f'id-{c}', 'code': c, 'name': n, 'active': True}
                             for c, n in (('DA-4301', 'Mave'), ('DA-4302', 'Mave'))]
    out = run(sb.create_master_and_map(db, 'SKU-TIKTOK-1', product_name='MAVE VEST - Atasan Vest Knit',
                                       variation='DUSTY, XL', account_id='acc1', dry_run=True))
    assert out['ok'] is False and out['status'] == 409
    assert 'Mave (DA-4301, DA-4302) sudah ada' in out['message']


def test_rute_buat_master_meneruskan_paksa_baru():
    src = (HERE.parents[2] / 'routes' / 'sku_bridge.py').read_text(encoding='utf-8')
    assert 'paksa_baru: bool = Field(default=False' in src and 'paksa_baru=body.paksa_baru' in src
