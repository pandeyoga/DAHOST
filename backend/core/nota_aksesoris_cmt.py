"""core.nota_aksesoris_cmt — NOTA JUAL AKSESORIS ke vendor CMT (permintaan owner 10–11 Nov 2026).

Kata owner: "aksesoris yang dikirimkan ke CMT itu dibeli oleh cmt, jadi tolong buatkan nota invoicenya. untuk
nominalnya harganya berapa bisa diinputkan saja langsung di portal produksi dan maklon. pembayarannya bisa potong
hutang atau dibayar langsung."

KEPUTUSAN OWNER (11 Nov 2026)
  1. SEMUA aksesoris yang diserahkan ke CMT luar masuk nota. Harga jual per satuan serah diisi setiap kiriman
     (bisa beda per CMT dan berubah setiap saat); 0 = gratis. Nilai stok (HPP) aksesoris tampil sebagai acuan.
     Potongan & kain tidak pernah dijual.
  2. (diubah 14 Des, lihat di bawah)
  3. Aksesoris TETAP dihitung di HPP PO senilai harga beli (jurnal pengeluaran Kirim ke CMT tidak berubah). Seluruh
     nilai nota dicatat sebagai penjualan aksesoris ke CMT (pendapatan lain-lain).
  Tim jahit CV sendiri (vendor ber-`owner_entity`, mis. tim Sukma) bukan CMT luar → tidak dibuatkan nota
  (aturan yang sama dengan denda ke CMT, `core.denda_po`).

PERUBAHAN OWNER (14 Des 2026)
  * PENERBIT = CV pemilik PO: PO maklon → CV Sukma, PO internal / tanpa PO → CV Dewi Aditya. Untuk PO maklon
    aksesoris sudah DIPINDAHKAN DA → Sukma seharga HPP (nota antar CV NA-DA, `core.intercompany`), lalu Sukma yang
    menjual ke CMT dan memperoleh untungnya. Dulu penerbit selalu DA → Sukma membayar aksesoris yang sama dua kali.
  * POTONG BON hanya dari tagihan jahit PO nota itu (nota tanpa PO: tagihan vendor itu di CV yang sama). Nota
    menunggu tagihan PO itu lahir saat lolos QC. PO DITUTUP dan nota masih bersisa → sisanya DITAGIH TERPISAH
    (cara `langsung`, tetap piutang CMT di Keuangan › Piutang) — `sisa_ke_piutang`.
  * HARGA BAWAAN: harga di rencana aksesoris PO (`po_accessories.harga_jual_cmt_dasar`) → bila kosong, master
    aksesoris (`rahaza_materials.harga_jual_cmt`, per satuan dasar). Tetap bisa diubah per kiriman.
  * Cara `langsung` berlabel "Ditagih terpisah (piutang)": tidak memotong upah, CMT membayar sendiri.

DOKUMEN — piutang biasa, bukan modul kedua
  Nota = satu dokumen `rahaza_ar_invoices` (`source_module='cmt_accessory'`, nomor `NAC-#####`, `entity` = CV
  penerbit) sehingga langsung tampil di Keuangan › Piutang, umur piutang, dan "Bayar" (pembayaran tunai/transfer
  memakai jalur piutang yang sudah ada; jurnal Dr Kas/Bank / Cr akun piutang nota). Lawan transaksi = vendor CMT.

JURNAL (buku CV penerbit)
  * Terbit : Dr Piutang Vendor CMT (sub-ledger per vendor 1-1307-<kode>, profil `cmt_accessory_note.debit_ar`)
             Cr Penjualan Aksesoris ke CMT (`credit_other_income`, bawaan 4-9400, pendapatan lain-lain).
  * Potong tagihan jahit (cara `potong_tagihan`) — SAMA dengan "potong bon" denda (`core.denda_po`): tagihan CMT
    PO nota itu (CV yang sama). Tagihan CMT berkurang (`potongan_nota_aksesoris`, `nota_aksesoris_dipotong`);
    jurnal per potongan di buku penerbit: Dr Hutang vendor CMT / Cr Piutang Vendor CMT.
  * Ditagih terpisah: Keuangan › Piutang › Bayar (jalur `/ar-invoices/{id}/payment` yang sudah ada).
  * Batal (belum dibayar/dipotong): jurnal terbit dibalik.
"""
from __future__ import annotations

import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from fastapi import HTTPException

from core.entities import DA, SMU

logger = logging.getLogger(__name__)

COLL = 'rahaza_ar_invoices'
SOURCE = 'cmt_accessory'                 # rahaza_ar_invoices.source_module
JE_MODULE = 'cmt_accessory_note'         # jurnal terbit (source_ref `nac:<id>`)
JE_OFFSET = 'cmt_accessory_offset'       # jurnal potong tagihan (source_ref `nacpot:<id potongan>`)
PROFILE = 'cmt_accessory_note'
ISSUER = DA                              # penerbit bawaan (nota lama tanpa `entity`, nota tanpa PO)
PREFIX = 'NAC-'
NUMBER_KEY = 'rahaza_ar_invoices.nota_aksesoris_cmt'
SUBLEDGER_TYPE = 'cmt_vendor_ar'         # routes.coa_auto: piutang per vendor CMT di bawah 1-1307
# Akun bawaan profil `cmt_accessory_note` (dicerminkan di routes/rahaza_posting_profiles.DEFAULT_PROFILES).
DEFAULT_MAPPING = {'debit_ar': '1-1307', 'credit_other_income': '4-9400'}
ACCOUNTS = (
    {'code': '1-1307', 'name': 'Piutang Vendor CMT', 'type': 'ASSET', 'parent_code': '1-1300',
     'normal_balance': 'DEBIT', 'flags': {'is_ar': True}, 'cash_flow_group': 'OPR'},
    {'code': '4-9400', 'name': 'Penjualan Aksesoris ke CMT', 'type': 'OTHER_INCOME', 'parent_code': '4-0000',
     'normal_balance': 'CREDIT', 'flags': {}, 'cash_flow_group': None},
)
CARA_BAYAR = {'potong_tagihan': 'Potong tagihan jahit', 'langsung': 'Ditagih terpisah (piutang)'}
CARA_BAWAAN = 'potong_tagihan'
OPEN = ('issued', 'partial_paid', 'overdue')
STATUS_LABEL = {'issued': 'Belum dibayar', 'partial_paid': 'Sebagian', 'overdue': 'Belum dibayar', 'paid': 'Lunas',
                'cancelled': 'Batal'}
KIND_OFFSET = 'cmt_accessory_offset'     # = core.intercompany.KIND_CMT_ACCESSORY_OFFSET (label antar CV)
_EPS = 0.004


def _uid() -> str:
    return str(uuid.uuid4())


def _now():
    return datetime.now(timezone.utc)


def _f(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _rp0(v) -> float:
    """Piutang dicatat dalam rupiah bulat (sama dengan jalur pembayaran piutang)."""
    return float(round(_f(v)))


def fmt_rp(v) -> str:
    return 'Rp ' + f"{round(_f(v)):,.0f}".replace(',', '.')


def fmt_num(v) -> str:
    x = round(_f(v), 4)
    return (f"{x:,.0f}" if float(x).is_integer() else f"{x:,.4f}".rstrip('0').rstrip('.')).replace(',', '#') \
        .replace('.', ',').replace('#', '.')


# ══════════════════════════════ masukan (murni) ══════════════════════════════
def parse_input(raw) -> Optional[dict]:
    """`nota_aksesoris` dari form → {'cara_bayar', 'harga': {kunci: harga}} (kunci = `key` baris & `material_id`).
    None bila form tidak mengirim isian nota (klien lama / jalur lain). Harga tidak sah → 400 berkalimat staf."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise HTTPException(400, 'Isian nota aksesoris tidak dikenali.')
    cara = str(raw.get('cara_bayar') or CARA_BAWAAN).strip()
    if cara not in CARA_BAYAR:
        raise HTTPException(400, 'Cara bayar nota aksesoris harus "Potong tagihan jahit" atau "Ditagih terpisah (piutang)".')
    rows = raw.get('harga') or []
    if isinstance(rows, dict):
        rows = [{'key': k, 'harga': v} for k, v in rows.items()]
    harga: dict = {}
    for r in rows:
        if not isinstance(r, dict):
            continue
        v = r.get('harga')
        if v is None or str(v).strip() == '':
            continue                                    # kosong = belum diisi (diperiksa per baris)
        try:
            x = float(v)
        except (TypeError, ValueError):
            raise HTTPException(400, f"Harga jual aksesoris '{r.get('nama') or r.get('material_id') or ''}' harus angka.")
        if x < 0:
            raise HTTPException(400, 'Harga jual aksesoris tidak boleh minus (isi 0 bila gratis).')
        for k in (r.get('key'), r.get('material_id')):
            if k:
                harga[str(k)] = round(x, 2)
    return {'cara_bayar': cara, 'harga': harga}


def harga_baris(row: dict, harga: dict) -> Optional[float]:
    for k in (row.get('key'), row.get('material_id')):
        if k and str(k) in (harga or {}):
            return harga[str(k)]
    return None


def pasang_harga_bawaan(rows: list, bawaan: dict) -> list:
    """Murni: tempel harga jual BAWAAN per satuan serah baris (`harga_bawaan` = harga dasar × isi satuan serah,
    dihitung dari `qty_base / qty_handover`) dan asalnya (`harga_sumber`: 'PO' / 'master'). Baris tanpa harga
    bawaan dibiarkan (tetap diketik)."""
    for r in rows or []:
        b = (bawaan or {}).get(r.get('material_id'))
        if not b:
            continue
        q, qb = _f(r.get('qty_handover')), _f(r.get('qty_base'))
        factor = (qb / q) if q > 0 and qb > 0 else 1.0
        r['harga_bawaan'] = round(_f(b.get('dasar')) * factor, 2)
        r['harga_sumber'] = b.get('sumber') or ''
    return rows


async def harga_bawaan_dasar(db, po_id: Optional[str], material_ids) -> dict:
    """Harga jual bawaan ke CMT PER SATUAN DASAR (owner 14 Des 2026): rencana aksesoris PO (`po_accessories`) dulu,
    lalu master aksesoris (`rahaza_materials.harga_jual_cmt`). → {material_id: {'dasar', 'sumber'}}."""
    ids = sorted({str(m) for m in material_ids or [] if m})
    if not ids:
        return {}
    out: dict = {}
    async for m in db.rahaza_materials.find({'id': {'$in': ids}}, {'_id': 0, 'id': 1, 'harga_jual_cmt': 1}).limit(len(ids)):
        if m.get('harga_jual_cmt') not in (None, ''):
            out[m['id']] = {'dasar': round(_f(m['harga_jual_cmt']), 6), 'sumber': 'master'}
    if po_id:
        async for r in db.po_accessories.find({'po_id': po_id, 'accessory_id': {'$in': ids}},
                                              {'_id': 0, 'accessory_id': 1, 'harga_jual_cmt_dasar': 1}).limit(2000):
            if r.get('harga_jual_cmt_dasar') not in (None, ''):
                out[r['accessory_id']] = {'dasar': round(_f(r['harga_jual_cmt_dasar']), 6), 'sumber': 'PO'}
    return out


def belum_berharga(rows: list, harga: dict) -> list:
    """Nama aksesoris (qty serah > 0) yang harganya belum diisi. Murni."""
    out = []
    for r in rows or []:
        q = _f(r.get('qty_handover', r.get('qty_sent')))
        if q > 0 and harga_baris(r, harga) is None:
            out.append(r.get('name') or r.get('accessory_name') or r.get('code') or r.get('material_id') or '?')
    return out


def _baris(*, material_id, code, name, qty, satuan, harga, hpp_satuan, qty_base, usage_unit) -> dict:
    return {'material_id': material_id or '', 'sku': code or '', 'code': code or '', 'name': name or '',
            'qty': round(_f(qty), 4), 'unit': satuan or '', 'unit_label': satuan or '', 'harga': round(_f(harga), 2),
            'price': round(_f(harga), 2), 'jumlah': _rp0(_f(qty) * _f(harga)), 'amount': _rp0(_f(qty) * _f(harga)),
            'hpp_satuan': round(_f(hpp_satuan), 2), 'qty_base': round(_f(qty_base), 4), 'usage_unit': usage_unit or ''}


def baris_dari_hitungan(aksesoris: list, harga: dict) -> list:
    """Baris nota dari hitungan kiriman (`core.kirim_cmt.compute()['aksesoris']`). Murni.
    HPP per satuan serah = nilai stok per satuan dasar × isi satuan serah (acuan, tidak dijurnal)."""
    out = []
    for a in aksesoris or []:
        q = _f(a.get('qty_handover'))
        if q <= 0:
            continue
        h = harga_baris(a, harga)
        out.append(_baris(material_id=a.get('material_id'), code=a.get('code'), name=a.get('name'), qty=q,
                          satuan=a.get('handover_label') or a.get('handover_uom'), harga=h or 0,
                          hpp_satuan=_f(a.get('unit_cost')) * (_f(a.get('handover_factor')) or 1.0),
                          qty_base=a.get('qty_base'), usage_unit=a.get('usage_unit')))
    return out


def baris_kiriman(aksesoris: list) -> list:
    """Aksesoris yang SUDAH diserahkan (isi kiriman, `kirim_cmt.shipment_lines()['aksesoris']`) → baris isian nota
    (tanpa harga) untuk layar "Buat nota" di rincian kiriman. Murni."""
    out = []
    for a in aksesoris or []:
        q = _f(a.get('qty_handover'))
        if q <= 0:
            continue
        out.append({'key': a.get('material_id') or a.get('code'), 'material_id': a.get('material_id') or '',
                    'code': a.get('code') or '', 'name': a.get('name') or '', 'qty_handover': round(q, 4),
                    'handover_label': a.get('handover_label') or '', 'qty_base': a.get('qty_base'),
                    'usage_unit': a.get('usage_unit') or '', 'hpp_satuan': round(_f(a.get('value')) / q, 2) if q else 0.0,
                    'value': round(_f(a.get('value')), 2)})
    return out


def baris_dari_kiriman(aksesoris: list, harga: dict) -> list:
    return [_baris(material_id=r['material_id'], code=r['code'], name=r['name'], qty=r['qty_handover'],
                   satuan=r['handover_label'], harga=harga_baris(r, harga) or 0, hpp_satuan=r['hpp_satuan'],
                   qty_base=r['qty_base'], usage_unit=r['usage_unit']) for r in baris_kiriman(aksesoris)]


def status_bayar(total: float, terbayar: float) -> str:
    if terbayar <= _EPS:
        return 'issued'
    return 'paid' if total - terbayar <= _EPS + 0.5 else 'partial_paid'


# ══════════════════════════════ vendor & akun ══════════════════════════════
async def vendor_doc(db, vendor_id: Optional[str]) -> dict:
    from core.cmt_vendor_master import canonical_id
    if not vendor_id:
        return {}
    vid = await canonical_id(db, vendor_id) or vendor_id
    return await db.vendor_partners.find_one({'id': vid}, {'_id': 0}) or {}


async def berlaku(db, *, vendor_id: Optional[str], shipment: Optional[dict] = None) -> dict:
    """Apakah kiriman/vendor ini dibuatkan nota? → {berlaku, alasan, vendor}."""
    s = shipment or {}
    if s.get('opening'):
        return {'berlaku': False, 'alasan': 'Kiriman saldo awal cutoff — aksesorisnya diserahkan sebelum cutoff.',
                'vendor': {}}
    v = await vendor_doc(db, vendor_id or s.get('vendor_id'))
    if not v:
        return {'berlaku': False, 'alasan': 'Vendor CMT tidak ditemukan di master Vendor CMT.', 'vendor': {}}
    if v.get('owner_entity'):
        return {'berlaku': False, 'vendor': v,
                'alasan': f"{v.get('name') or 'Vendor ini'} adalah tim jahit CV sendiri — aksesoris tidak dijual."}
    return {'berlaku': True, 'alasan': '', 'vendor': v}


async def penerbit(db, po_id: Optional[str]) -> str:
    """CV penerbit nota (owner 14 Des 2026): CV pemilik PO — maklon → CV Sukma, internal / tanpa PO → DA.
    Aturan yang sama dengan CV tagihan jahit (`entity_of_po_id`), jadi nota & tagihan yang dipotongnya satu buku."""
    from core.entities import entity_of_po_id
    return await entity_of_po_id(db, po_id) if po_id else ISSUER


def cv_nota(doc: Optional[dict]) -> str:
    """CV nota tersimpan (nota sebelum 14 Des tanpa `entity` = DA)."""
    return (doc or {}).get('entity') or ISSUER


async def ensure_accounts(db) -> None:
    """1-1307 Piutang Vendor CMT & 4-9400 Penjualan Aksesoris ke CMT — dibuat bila belum ada; berlaku di kedua CV
    (14 Des 2026: nota PO maklon terbit di buku CV Sukma)."""
    for a in ACCOUNTS:
        acc = await db.rahaza_coa_accounts.find_one({'code': a['code']}, {'_id': 0, 'code': 1, 'active': 1, 'entities': 1})
        if acc:
            upd = {}
            if acc.get('active') is False:
                upd['active'] = True
            if acc.get('entities') and set(acc['entities']) != {DA, SMU}:
                upd['entities'] = [DA, SMU]
            if upd:
                await db.rahaza_coa_accounts.update_one({'code': a['code']}, {'$set': {**upd, 'updated_at': _now()}})
            continue
        parent = a['parent_code'] if await db.rahaza_coa_accounts.find_one({'code': a['parent_code']}, {'_id': 1}) else None
        await db.rahaza_coa_accounts.insert_one({
            'id': _uid(), 'code': a['code'], 'name': a['name'], 'type': a['type'], 'parent_code': parent,
            'is_group': False, 'normal_balance': a['normal_balance'], 'active': True, 'entities': [DA, SMU],
            'flags': dict(a['flags']), 'cash_flow_group': a['cash_flow_group'],
            'created_at': _now(), 'updated_at': _now(), 'created_by': 'system', 'created_by_name': 'Nota aksesoris CMT'})


async def mapping(db) -> dict:
    from routes.rahaza_posting_profiles import get_mapping
    m = dict(DEFAULT_MAPPING)
    m.update({k: v for k, v in ((await get_mapping(db, PROFILE)) or {}).items() if v})
    return m


async def piutang_account(db, vendor: dict, control: str, user: dict) -> str:
    """Sub-ledger piutang per vendor CMT (1-1307-<kode>); gagal → akun kontrol (sama dengan pola hutang CMT)."""
    try:
        from routes.coa_auto import resolve_subledger_account
        code = await resolve_subledger_account(db, SUBLEDGER_TYPE, entity_id=vendor.get('id'),
                                               entity_name=vendor.get('name', ''), user=user)
        if code:
            return code
    except Exception:  # noqa: BLE001 — jatuh ke akun kontrol
        logger.exception('sub-ledger piutang vendor CMT %s gagal', vendor.get('id'))
    return control


async def _accounts(db, vendor: dict, user: dict) -> tuple:
    await ensure_accounts(db)
    m = await mapping(db)
    if not m.get('debit_ar') or not m.get('credit_other_income'):
        raise HTTPException(400, 'Akun piutang vendor CMT atau akun penjualan aksesoris belum diatur — '
                                 'lengkapi di Keuangan › Pemetaan akun otomatis (Nota aksesoris CMT).')
    return await piutang_account(db, vendor, m['debit_ar'], user), m['credit_other_income']


# ══════════════════════════════ sumber nota ══════════════════════════════
# Setiap PENYERAHAN aksesoris ke CMT = satu nota (owner 11 Nov: "invoice juga bisa diterbitkan untuk setiap
# transaksi"). Dua jenis penyerahan: kiriman ke CMT (normal/tambahan/pengganti, `vendor_shipments`) dan serah
# permintaan tambahan/pengganti vendor di Portal Aksesoris (`dewi_accessory_requests`, tanpa surat jalan).
SUMBER_KIRIMAN = 'kiriman'
SUMBER_PERMINTAAN = 'permintaan_aksesoris'
_SUMBER = {SUMBER_KIRIMAN: ('vendor_shipments', 'shipment_id', 'shipment_number', 'Kiriman'),
           SUMBER_PERMINTAAN: ('dewi_accessory_requests', 'permintaan_id', 'permintaan_nomor', 'Permintaan aksesoris')}


def sumber_dari(*, shipment: Optional[dict] = None, permintaan: Optional[dict] = None) -> dict:
    """Bentuk seragam sumber nota (murni)."""
    if (shipment is None) == (permintaan is None):
        raise ValueError('nota butuh tepat satu sumber: kiriman atau permintaan aksesoris')
    if shipment is not None:
        s = shipment
        return {'jenis': SUMBER_KIRIMAN, 'id': s['id'], 'nomor': s.get('shipment_number') or '',
                'vendor_id': s.get('vendor_id') or '', 'vendor_name': s.get('vendor_name') or '',
                'po_id': s.get('po_id') or '', 'po_number': s.get('po_number') or '',
                'business_type': s.get('business_type') or '', 'opening': bool(s.get('opening'))}
    r = permintaan
    return {'jenis': SUMBER_PERMINTAAN, 'id': r['id'], 'nomor': r.get('request_code') or '',
            'vendor_id': r.get('vendor_id') or '', 'vendor_name': r.get('vendor_name') or '',
            'po_id': r.get('po_id') or '', 'po_number': r.get('po_number') or '', 'business_type': '', 'opening': False}


def label_sumber(doc: dict) -> str:
    if doc.get('permintaan_id'):
        return f"Permintaan aksesoris {doc.get('permintaan_nomor') or ''}".strip()
    return f"Kiriman {doc.get('shipment_number') or ''}".strip()


# ══════════════════════════════ baca ══════════════════════════════
async def nota_sumber(db, jenis: str, sid: str) -> Optional[dict]:
    field = _SUMBER[jenis][1]
    return await db[COLL].find_one({'source_module': SOURCE, field: sid, 'status': {'$ne': 'cancelled'}}, {'_id': 0})


async def nota_kiriman(db, shipment_id: str) -> Optional[dict]:
    return await nota_sumber(db, SUMBER_KIRIMAN, shipment_id)


def _q_daftar(*, vendor_id=None, status=None, po_id=None, shipment_id=None, dari=None, sampai=None) -> dict:
    q: dict = {'source_module': SOURCE}
    if vendor_id:
        q['vendor_id'] = vendor_id
    if po_id:
        q['po_id'] = po_id
    if shipment_id:
        q['shipment_id'] = shipment_id
    if status == 'terbuka':
        q['status'] = {'$in': list(OPEN)}
    elif status == 'aktif':
        q['status'] = {'$ne': 'cancelled'}
    elif status:
        q['status'] = status
    if dari or sampai:
        q['issue_date'] = {**({'$gte': str(dari)[:10]} if dari else {}), **({'$lte': str(sampai)[:10]} if sampai else {})}
    return q


async def daftar(db, *, vendor_id: Optional[str] = None, status: Optional[str] = None, po_id: Optional[str] = None,
                 shipment_id: Optional[str] = None, dari: Optional[str] = None, sampai: Optional[str] = None,
                 limit: int = 500) -> list:
    q = _q_daftar(vendor_id=vendor_id, status=status, po_id=po_id, shipment_id=shipment_id, dari=dari, sampai=sampai)
    return await db[COLL].find(q, {'_id': 0}).sort('created_at', -1).limit(limit).to_list(limit)


def ringkas(doc: Optional[dict]) -> Optional[dict]:
    """Bentuk ringkas untuk rincian kiriman, daftar nota & portal vendor."""
    if not doc:
        return None
    return {k: doc.get(k) for k in (
        'id', 'invoice_number', 'entity', 'issue_date', 'vendor_id', 'vendor_name', 'po_id', 'po_number', 'shipment_id',
        'shipment_number', 'permintaan_id', 'permintaan_nomor', 'items', 'total', 'paid_amount', 'balance',
        'jumlah_dipotong', 'potongan', 'status', 'cara_bayar', 'gl_je_number', 'potong_error', 'cancel_reason',
        'created_by_name')} | {
        'status_label': STATUS_LABEL.get(doc.get('status'), doc.get('status') or ''),
        'cara_bayar_label': CARA_BAYAR.get(doc.get('cara_bayar'), ''), 'sumber_label': label_sumber(doc),
        'dibayar_langsung': _rp0(_f(doc.get('paid_amount')) - _f(doc.get('jumlah_dipotong')))}


# ══════════════════════════════ terbitkan ══════════════════════════════
async def buat(db, *, lines: list, cara_bayar: str, user: dict, shipment: Optional[dict] = None,
               permintaan: Optional[dict] = None, tanggal: Optional[date] = None) -> Optional[dict]:
    """Terbitkan nota untuk SATU penyerahan — kiriman ke CMT (`shipment`) atau serah permintaan aksesoris vendor
    (`permintaan`); satu nota aktif per penyerahan. Total 0 (semua gratis) → None.
    Jurnal: Dr Piutang Vendor CMT / Cr Penjualan Aksesoris ke CMT di buku CV pemilik PO (`penerbit`). Cara potong →
    memotong tagihan jahit PO ini yang terbuka; sisanya menunggu tagihan PO ini berikutnya."""
    from routes.rahaza_posting import _create_posted_je
    from utils.counters import gen_prefixed_number
    from utils.waktu import today_wib
    src = sumber_dari(shipment=shipment, permintaan=permintaan)
    coll, f_id, f_no, label = _SUMBER[src['jenis']]
    if cara_bayar not in CARA_BAYAR:
        raise HTTPException(400, 'Cara bayar nota aksesoris tidak dikenal.')
    ok = await berlaku(db, vendor_id=src['vendor_id'], shipment={'opening': src['opening']})
    if not ok['berlaku']:
        raise HTTPException(400, ok['alasan'])
    if await nota_sumber(db, src['jenis'], src['id']):
        raise HTTPException(400, f"{label} {src['nomor']} sudah punya nota aksesoris.")
    lines = [ln for ln in lines or [] if _f(ln.get('qty')) > 0]
    if not lines:
        return None                                     # penyerahan tanpa aksesoris dari gudang
    total = _rp0(sum(_f(ln.get('jumlah')) for ln in lines))
    if total <= 0:
        await db[coll].update_one({'id': src['id']}, {'$set': {'nota_aksesoris_status': 'gratis', 'updated_at': _now()}})
        return None
    vendor = ok['vendor']
    ar_code, rev_code = await _accounts(db, vendor, user)
    po = await db.production_pos.find_one({'id': src['po_id']}, {'_id': 0, 'po_number': 1, 'business_type': 1}) \
        if src['po_id'] else None
    cv = await penerbit(db, src['po_id'])
    d = tanggal or today_wib()
    nid = _uid()
    nomor = await gen_prefixed_number(db, COLL, 'invoice_number', PREFIX, 5, config_key=NUMBER_KEY)
    po_number = src['po_number'] or (po or {}).get('po_number') or ''
    ref_txt = f"{label.lower()} {src['nomor']}{' · PO ' + po_number if po_number else ''}"
    memo = f"Nota aksesoris {nomor} · {vendor.get('name', '')} · {ref_txt}"
    je = await _create_posted_je(
        db, je_date=d, memo=memo, source_module=JE_MODULE, source_ref=f'nac:{nid}', user=user, entity=cv,
        lines_raw=[{'account_code': ar_code, 'debit': total, 'credit': 0, 'description': memo},
                   {'account_code': rev_code, 'debit': 0, 'credit': total, 'description': memo}])
    if not je.get('ok'):
        raise HTTPException(400, f"Nota aksesoris tidak dibuat — jurnal gagal: {je.get('error')}")
    doc = {
        'id': nid, 'invoice_number': nomor, 'entity': cv, 'source_module': SOURCE, 'sumber': src['jenis'],
        'vendor_id': vendor['id'], 'vendor_name': vendor.get('name') or src['vendor_name'] or '',
        'customer_id': None, 'customer_name': vendor.get('name') or src['vendor_name'] or '',
        f_id: src['id'], f_no: src['nomor'],
        'po_id': src['po_id'], 'po_number': po_number,
        'po_business_type': (po or {}).get('business_type') or src['business_type'] or 'internal',
        # jatuh tempo 30 hari (sama dengan nota aksesoris antar CV): potong tagihan menunggu tagihan jahit lahir
        'issue_date': d.isoformat(), 'invoice_date': d.isoformat(), 'due_date': (d + timedelta(days=30)).isoformat(),
        'items': lines, 'subtotal': total, 'tax_pct': 0, 'tax_amount': 0, 'discount_amount': 0,
        'total': total, 'paid_amount': 0.0, 'balance': total, 'credited_amount': 0.0,
        'total_amount': total, 'amount_paid': 0.0, 'amount_due': total,
        'status': 'issued', 'cara_bayar': cara_bayar, 'potongan': [], 'jumlah_dipotong': 0.0,
        'gl_je_id': je.get('je_id'), 'gl_je_number': je.get('je_number'), 'gl_posted_at': _now(),
        'gl_ar_account_code': ar_code, 'revenue_account_code': rev_code,
        'notes': f"Nota aksesoris untuk {ref_txt} — {CARA_BAYAR[cara_bayar].lower()}.",
        'created_at': _now(), 'updated_at': _now(),
        'created_by': user.get('id', ''), 'created_by_name': user.get('name', ''),
    }
    await db[COLL].insert_one(dict(doc))
    await db[coll].update_one({'id': src['id']}, {'$set': {
        'nota_aksesoris_id': nid, 'nota_aksesoris_number': nomor, 'nota_aksesoris_status': 'terbit',
        'updated_at': _now()}})
    if cara_bayar == 'potong_tagihan':
        try:
            doc = await potong(db, doc, user, saat='terbit')
        except Exception:  # noqa: BLE001 — nota tetap sah; potongan dicoba lagi saat tagihan berikutnya lahir
            logger.exception('potong tagihan nota %s gagal', nomor)
    try:
        from auth import log_activity
        await log_activity(user.get('id', ''), user.get('name', ''), 'nota_aksesoris_cmt.create',
                           'Vendor Shipment' if src['jenis'] == SUMBER_KIRIMAN else 'Accessory Request',
                           f"{nomor} {vendor.get('name', '')} {fmt_rp(total)} ({CARA_BAYAR[cara_bayar]}) · {ref_txt}")
    except Exception:  # noqa: BLE001 — jejak aktivitas tidak boleh menggagalkan nota yang sudah dijurnal
        logger.exception('jejak aktivitas nota %s gagal', nomor)
    return doc


def baris_dari_serah(issued: list, harga: dict) -> list:
    """Baris nota dari hasil serah Portal Aksesoris (`issued_items`: qty & harga pokok per satuan material). Murni."""
    out = []
    for r in issued or []:
        q = _f(r.get('qty'))
        if q <= 0:
            continue
        row = {'key': r.get('material_id'), 'material_id': r.get('material_id')}
        out.append(_baris(material_id=r.get('material_id'), code=r.get('material_code'), name=r.get('material_name'),
                          qty=q, satuan=r.get('unit') or '', harga=harga_baris(row, harga) or 0,
                          hpp_satuan=r.get('unit_cost'), qty_base=q, usage_unit=r.get('unit') or ''))
    return out


# ══════════════════════════════ potong tagihan jahit ══════════════════════════════
async def _jurnal_potong(db, doc: dict, bill: dict, ent: str, x: float, pot_id: str, user: dict) -> dict:
    """Jurnal satu potongan di buku CV nota (= CV tagihan): Dr Hutang vendor CMT / Cr Piutang Vendor CMT.
    14 Des 2026: nota & tagihan selalu satu CV (nota PO maklon terbit di CV Sukma), tidak ada lagi pasangan antar CV."""
    from core import denda_po
    from routes.rahaza_posting import _create_posted_je
    from utils.waktu import today_wib
    cv = cv_nota(doc)
    if ent != cv:
        return {'ok': False, 'error': f"tagihan {bill.get('payment_code', '')} ada di buku CV lain"}
    vendor = await vendor_doc(db, doc.get('vendor_id'))
    ap = await denda_po._ap_account(db, vendor or {'id': doc.get('vendor_id'), 'name': doc.get('vendor_name', '')}, user)
    if not ap:
        return {'ok': False, 'error': 'akun hutang vendor CMT belum ada'}
    memo = (f"Potong tagihan {bill.get('payment_code', '')} dengan nota aksesoris {doc['invoice_number']} · "
            f"{doc.get('vendor_name', '')}")
    r = await _create_posted_je(db, je_date=today_wib(), memo=memo, source_module=JE_OFFSET, source_ref=f'nacpot:{pot_id}',
                                user=user, entity=cv, lines_raw=[
                                    {'account_code': ap, 'debit': x, 'credit': 0, 'description': memo},
                                    {'account_code': doc['gl_ar_account_code'], 'debit': 0, 'credit': x,
                                     'description': memo}])
    return {'ok': bool(r.get('ok')), 'error': r.get('error'), 'je_numbers': [r.get('je_number')]}


def tagihan_untuk_nota(doc: dict, tagihan: list) -> list:
    """Murni: tagihan yang BOLEH dipotong nota ini — PO nota itu saja (owner 14 Des 2026); nota tanpa PO: semua
    tagihan vendor (CV sama sudah disaring pemanggil). Urutan terlama tetap."""
    po = doc.get('po_id') or ''
    return [t for t in tagihan if not po or (t.get('po_id') or '') == po]


async def _catat_bayar(db, nid: str, x: float, entry: dict) -> dict:
    """Tambah `paid_amount` nota sebesar potongan (penjaga konkurensi: nilai lama ikut di filter)."""
    for _ in range(3):
        cur = await db[COLL].find_one({'id': nid}, {'_id': 0})
        paid = _f(cur.get('paid_amount'))
        owed = _f(cur.get('total')) - _f(cur.get('credited_amount'))
        new_paid = _rp0(paid + x)
        bal = _rp0(max(0.0, owed - new_paid))
        res = await db[COLL].update_one({'id': nid, 'paid_amount': cur.get('paid_amount')}, {
            '$set': {'paid_amount': new_paid, 'balance': bal, 'amount_paid': new_paid, 'amount_due': bal,
                     'status': status_bayar(owed, new_paid), 'updated_at': _now(),
                     'jumlah_dipotong': _rp0(_f(cur.get('jumlah_dipotong')) + x)},
            '$push': {'potongan': entry}})
        if res.matched_count:
            return await db[COLL].find_one({'id': nid}, {'_id': 0})
    raise RuntimeError('nota berubah bersamaan — potongan dicatat ulang nanti')


async def potong(db, doc: dict, user: dict, *, hanya: Optional[list] = None, saat: str = 'terbit') -> dict:
    """Sisa nota memotong tagihan jahit PO nota itu yang terbuka (CV nota, terlama dulu; `tagihan_untuk_nota`).
    Alokasi & pengurangan tagihan memakai mesin denda (`core.denda_po`) — satu cara "potong bon"."""
    from core import denda_po
    from routes.dewi_maklon_finance import cmt_bill_entity
    doc = await db[COLL].find_one({'id': doc['id']}, {'_id': 0}) or doc
    if doc.get('status') not in OPEN:
        return doc
    sisa = _rp0(_f(doc.get('total')) - _f(doc.get('credited_amount')) - _f(doc.get('paid_amount')))
    if sisa <= _EPS:
        return doc
    tagihan = tagihan_untuk_nota(doc, hanya if hanya is not None else
                                 await denda_po._tagihan_terbuka(db, doc['vendor_id'], cv_nota(doc), doc.get('po_id')))
    by_id = {t['id']: t for t in tagihan}
    for bid, x in denda_po.alokasi(sisa, tagihan):
        x = _rp0(x)
        if x <= 0:
            continue
        bill = by_id[bid]
        ent = await cmt_bill_entity(db, bill)
        pot_id = _uid()
        j = await _jurnal_potong(db, doc, bill, ent, x, pot_id, user)
        if not j.get('ok'):
            await db[COLL].update_one({'id': doc['id']}, {'$set': {
                'potong_error': f"Tagihan {bill.get('payment_code', '')}: {j.get('error')}", 'updated_at': _now()}})
            logger.warning('potong tagihan %s dengan nota %s gagal: %s', bill.get('payment_code'),
                           doc.get('invoice_number'), j.get('error'))
            break
        await denda_po._kurangi_tagihan(db, bill, x, {'id': doc['id'], 'nomor': doc['invoice_number'],
                                                      'po_number': doc.get('po_number', '')},
                                        saat, user, jenis=denda_po.JENIS_NOTA_AKSESORIS)
        doc = await _catat_bayar(db, doc['id'], x, {
            'id': pot_id, 'dokumen': 'tagihan_cmt', 'tagihan_id': bid, 'nomor': bill.get('payment_code', ''),
            'po_number': bill.get('po_number', ''), 'entity': ent, 'jumlah': x, 'saat': saat,
            'je_numbers': [n for n in j.get('je_numbers') or [] if n], 'antar_cv': bool(j.get('antar_cv')),
            'at': _now(), 'by': user.get('name', '')})
        if doc.get('potong_error'):
            await db[COLL].update_one({'id': doc['id']}, {'$unset': {'potong_error': ''}})
            doc.pop('potong_error', None)
    return doc


async def potong_sekarang(db, nid: str, user: dict) -> dict:
    """Tombol "Potong dari tagihan jahit" (nota ditagih terpisah yang ternyata dipotong, atau coba ulang)."""
    doc = await db[COLL].find_one({'id': nid, 'source_module': SOURCE}, {'_id': 0})
    if not doc:
        raise HTTPException(404, 'Nota aksesoris tidak ditemukan.')
    if doc.get('status') not in OPEN:
        raise HTTPException(400, 'Nota ini sudah lunas atau dibatalkan.')
    if doc.get('cara_bayar') != 'potong_tagihan':
        await db[COLL].update_one({'id': nid}, {'$set': {'cara_bayar': 'potong_tagihan', 'updated_at': _now()}})
        doc['cara_bayar'] = 'potong_tagihan'
    return await potong(db, doc, user, saat='manual')


async def potong_tagihan_baru(db, bill_id: str, user: dict) -> list:
    """Tagihan CMT baru lahir (lolos QC) → nota "potong tagihan" PO itu (CV sama; nota tanpa PO: vendor itu) yang
    masih bersisa memotongnya (terlama dulu, sesudah denda). Tidak pernah menggagalkan pematangan tagihan
    (pemanggil membungkus try)."""
    from core import denda_po
    from core.maklon_ledger import cmt_bill_payable
    from routes.dewi_maklon_finance import cmt_bill_entity
    bill = await db.dewi_cmt_payments.find_one({'id': bill_id}, {'_id': 0})
    if not bill or not bill.get('vendor_id') or bill.get('status') in denda_po.BILL_CLOSED:
        return []
    ent = await cmt_bill_entity(db, bill)
    q = {'source_module': SOURCE, 'vendor_id': bill['vendor_id'], 'cara_bayar': 'potong_tagihan',
         'status': {'$in': list(OPEN)}, 'po_id': {'$in': [bill.get('po_id') or '', '', None]}}
    hasil = []
    async for n in db[COLL].find(q, {'_id': 0}).sort('created_at', 1).limit(100):
        if cv_nota(n) != ent:
            continue
        bill = await db.dewi_cmt_payments.find_one({'id': bill_id}, {'_id': 0})
        bisa = cmt_bill_payable(bill)
        if bisa <= _EPS:
            break
        before = _f(n.get('paid_amount'))
        n2 = await potong(db, n, user, hanya=[{**bill, 'bisa': bisa}], saat='tagihan_baru')
        if _f(n2.get('paid_amount')) > before:
            hasil.append({'nomor': n2['invoice_number'], 'dipotong': _rp0(_f(n2.get('paid_amount')) - before)})
    return hasil


async def sisa_ke_piutang(db, po_id: str, user: dict) -> list:
    """PO DITUTUP (owner 14 Des 2026): nota "potong tagihan" PO itu dicoba dipotong sekali lagi dari tagihannya yang
    masih terbuka; sisa yang tidak lagi punya tagihan untuk dipotong → DITAGIH TERPISAH (cara `langsung`). Nota
    tetap piutang CMT yang sama (tanpa jurnal baru) dan tampil di Keuangan › Piutang untuk dibayar CMT."""
    if not po_id:
        return []
    hasil = []
    async for n in db[COLL].find({'source_module': SOURCE, 'po_id': po_id, 'cara_bayar': 'potong_tagihan',
                                  'status': {'$in': list(OPEN)}}, {'_id': 0}).sort('created_at', 1).limit(200):
        try:
            n = await potong(db, n, user, saat='tutup_po')
        except Exception:  # noqa: BLE001 — sisa tetap dialihkan; potongan gagal tercatat di nota
            logger.exception('potong nota %s saat tutup PO gagal', n.get('invoice_number'))
        sisa = _rp0(_f(n.get('total')) - _f(n.get('credited_amount')) - _f(n.get('paid_amount')))
        if n.get('status') not in OPEN or sisa <= _EPS:
            continue
        catatan = f"PO ditutup — sisa {fmt_rp(sisa)} ditagih terpisah ke CMT."
        await db[COLL].update_one({'id': n['id'], 'cara_bayar': 'potong_tagihan'}, {'$set': {
            'cara_bayar': 'langsung', 'dialihkan_ke_piutang': {'at': _now(), 'by': user.get('name', ''), 'sisa': sisa},
            'notes': f"{n.get('notes') or ''} {catatan}".strip(), 'updated_at': _now()}})
        hasil.append({'nomor': n.get('invoice_number'), 'sisa': sisa})
    if hasil:
        try:
            from auth import log_activity
            await log_activity(user.get('id', ''), user.get('name', ''), 'nota_aksesoris_cmt.ke_piutang', 'Production PO',
                               '; '.join(f"{h['nomor']} {fmt_rp(h['sisa'])}" for h in hasil) + ' ditagih terpisah (PO ditutup)')
        except Exception:  # noqa: BLE001
            logger.exception('jejak aktivitas nota ke piutang gagal')
    return hasil


# ══════════════════════════════ batal ══════════════════════════════
async def batal(db, nid: str, user: dict, alasan: str = '') -> dict:
    from routes.rahaza_posting import _void_je_by_source
    doc = await db[COLL].find_one({'id': nid, 'source_module': SOURCE}, {'_id': 0})
    if not doc:
        raise HTTPException(404, 'Nota aksesoris tidak ditemukan.')
    if doc.get('status') == 'cancelled':
        return doc
    if _f(doc.get('paid_amount')) > 0 or doc.get('potongan'):
        raise HTTPException(400, 'Nota sudah dibayar atau sudah memotong tagihan CMT — tidak bisa dibatalkan.')
    alasan = str(alasan or '').strip()
    if len(alasan) < 3:
        raise HTTPException(400, 'Isi alasan pembatalan (mis. harga salah ketik).')
    res = await _void_je_by_source(db, JE_MODULE, f'nac:{nid}', user, f'Nota aksesoris dibatalkan: {alasan}', entity=cv_nota(doc))
    if not res.get('ok'):
        raise HTTPException(400, f"Jurnal nota tidak bisa dibalik: {res.get('error') or res.get('reason')}")
    upd = {'status': 'cancelled', 'balance': 0.0, 'amount_due': 0.0, 'cancel_reason': alasan, 'cancelled_at': _now(),
           'cancelled_by': user.get('name', ''), 'updated_at': _now()}
    await db[COLL].update_one({'id': nid}, {'$set': upd})
    coll, f_id = ('dewi_accessory_requests', 'permintaan_id') if doc.get('permintaan_id') else ('vendor_shipments', 'shipment_id')
    await db[coll].update_one({'id': doc.get(f_id)}, {
        '$set': {'nota_aksesoris_status': 'batal', 'updated_at': _now()},
        '$unset': {'nota_aksesoris_id': '', 'nota_aksesoris_number': ''}})
    try:
        from auth import log_activity
        await log_activity(user.get('id', ''), user.get('name', ''), 'nota_aksesoris_cmt.cancel', 'Vendor Shipment',
                           f"{doc.get('invoice_number')} dibatalkan: {alasan}")
    except Exception:  # noqa: BLE001
        logger.exception('jejak aktivitas batal nota %s gagal', doc.get('invoice_number'))
    return {**doc, **upd}


# ══════════════════════════════ cetak ══════════════════════════════
def build_pdf(doc: dict, *, vendor: dict, profile: dict, template: dict, printed_by: str = '') -> bytes:
    """Nota aksesoris (PDF) — kop & tanda tangan dari template nota penjualan (Pengaturan › Dokumen)."""
    import io

    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, Spacer, Table, TableStyle

    from core.pdf_template import footer_flowables, header_flowables, signature_flowables
    from routes.operations_pdf_helpers import CONTENT_W_PORTRAIT, _build_pdf
    from routes.rahaza_payment_receipt import terbilang
    from routes.sales_direct import _fmt_d

    styles = getSampleStyleSheet()
    body = ParagraphStyle('body', parent=styles['Normal'], fontSize=9, leading=12, textColor=colors.HexColor('#1f2937'))
    muted = ParagraphStyle('muted', parent=body, fontSize=8, leading=10, textColor=colors.HexColor('#64748b'))
    avail = CONTENT_W_PORTRAIT
    elems = header_flowables(template.get('header'), profile, 'NOTA AKSESORIS', avail=avail, info_pairs=[
        ('No. Nota', doc.get('invoice_number')), ('Tanggal', _fmt_d(doc.get('issue_date'))),
        ('Sumber', label_sumber(doc)), ('PO', doc.get('po_number') or '-'),
        ('Pembayaran', f"{CARA_BAYAR.get(doc.get('cara_bayar'), '')} · {STATUS_LABEL.get(doc.get('status'), '')}")])
    addr = ' · '.join(x for x in (vendor.get('address'), vendor.get('phone')) if x)
    elems += [Paragraph(f"<b>Kepada:</b><br/>{vendor.get('name') or doc.get('vendor_name') or '-'}"
                        f"{'<br/><font size=8 color=#64748b>' + addr + '</font>' if addr else ''}", body), Spacer(1, 3 * mm)]
    rows = [['No', 'Aksesoris', 'Qty', 'Satuan', 'Harga', 'Jumlah']]
    for i, it in enumerate(doc.get('items') or [], start=1):
        rows.append([str(i), Paragraph(f"{it.get('name') or '-'}<br/><font size=7 color=#64748b>{it.get('code') or ''}</font>",
                                       body), fmt_num(it.get('qty')), it.get('unit_label') or '', fmt_rp(it.get('harga')),
                     fmt_rp(it.get('jumlah'))])
    rows.append(['', Paragraph('<b>Total</b>', body), '', '', '', fmt_rp(doc.get('total'))])
    t = Table(rows, colWidths=[avail * w for w in (0.06, 0.40, 0.10, 0.14, 0.14, 0.16)], repeatRows=1)
    t.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#f1f5f9')), ('FONTSIZE', (0, 0), (-1, -1), 8.5),
                           ('ALIGN', (2, 0), (2, -1), 'RIGHT'), ('ALIGN', (4, 0), (-1, -1), 'RIGHT'),
                           ('LINEBELOW', (0, 0), (-1, -1), 0.3, colors.HexColor('#e2e8f0')), ('VALIGN', (0, 0), (-1, -1), 'TOP')]))
    elems += [t, Spacer(1, 3 * mm),
              Paragraph(f"<i>Terbilang: {terbilang(round(_f(doc.get('total')))).capitalize()} rupiah</i>", body)]
    dipotong, langsung = _f(doc.get('jumlah_dipotong')), _f(doc.get('paid_amount')) - _f(doc.get('jumlah_dipotong'))
    bayar = [f"dipotong dari tagihan jahit {fmt_rp(dipotong)}" if dipotong > 0 else '',
             f"dibayar terpisah {fmt_rp(langsung)}" if langsung > 0 else '', f"sisa {fmt_rp(doc.get('balance'))}"]
    kalimat = ' · '.join(b for b in bayar if b)
    elems.append(Paragraph(kalimat[:1].upper() + kalimat[1:] + '.', body))
    for p in doc.get('potongan') or []:
        elems.append(Paragraph(f"• Tagihan {p.get('nomor') or ''}{' PO ' + p['po_number'] if p.get('po_number') else ''}: "
                               f"{fmt_rp(p.get('jumlah'))}", muted))
    if doc.get('status') == 'cancelled':
        elems.append(Paragraph(f"<b>DIBATALKAN</b> — {doc.get('cancel_reason') or ''}", body))
    elems.append(Spacer(1, 4 * mm))
    elems.extend(signature_flowables(template.get('signatures'), {
        'customer_name': vendor.get('name') or doc.get('vendor_name') or '', 'invoice_number': doc.get('invoice_number') or '',
        'note_number': doc.get('invoice_number') or '', 'printed_by': printed_by,
        'confirmed_by': doc.get('created_by_name') or ''}, avail=avail))
    elems.extend(footer_flowables(template.get('footer'), profile))
    return _build_pdf(io.BytesIO(), elems, page=template.get('page')).getvalue()


# ══════════════════════════════ rekap per CMT per periode ══════════════════════════════
# Owner 11 Nov: selain nota per penyerahan, ada satu lembar REKAP gabungan per CMT per periode (daftar nota,
# yang sudah dipotong dari tagihan jahit / dibayar terpisah, dan sisanya). Hanya membaca — tidak menulis apa pun.
def jumlah_rekap(rows: list) -> dict:
    """Total kolom rekap (murni). `rows` = bentuk `ringkas`."""
    t = {'total': 0.0, 'dipotong': 0.0, 'dibayar_langsung': 0.0, 'sisa': 0.0}
    for r in rows or []:
        t['total'] += _f(r.get('total'))
        t['dipotong'] += _f(r.get('jumlah_dipotong'))
        t['dibayar_langsung'] += _f(r.get('dibayar_langsung'))
        t['sisa'] += _f(r.get('balance'))
    return {k: _rp0(v) for k, v in t.items()}


async def rekap(db, *, vendor_id: str, dari: Optional[str] = None, sampai: Optional[str] = None) -> dict:
    v = await vendor_doc(db, vendor_id)
    if not v:
        raise HTTPException(404, 'Vendor CMT tidak ditemukan.')
    rows = await daftar(db, vendor_id=v['id'], status='aktif', dari=dari, sampai=sampai, limit=2000)
    rows.sort(key=lambda r: (r.get('issue_date') or '', r.get('invoice_number') or ''))
    out = [ringkas(r) for r in rows]
    terbuka = await daftar(db, vendor_id=v['id'], status='terbuka', limit=2000)
    return {'vendor': {k: v.get(k) for k in ('id', 'code', 'name', 'address', 'phone')},
            'dari': str(dari or '')[:10], 'sampai': str(sampai or '')[:10], 'rows': out, 'jumlah': jumlah_rekap(out),
            'count': len(out), 'sisa_semua': _rp0(sum(_f(r.get('balance')) for r in terbuka))}


def build_rekap_pdf(data: dict, *, profile: dict, template: dict, printed_by: str = '') -> bytes:
    import io

    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, Spacer, Table, TableStyle

    from core.pdf_template import footer_flowables, header_flowables, signature_flowables
    from routes.operations_pdf_helpers import CONTENT_W_PORTRAIT, _build_pdf
    from routes.sales_direct import _fmt_d

    styles = getSampleStyleSheet()
    body = ParagraphStyle('body', parent=styles['Normal'], fontSize=8.5, leading=11, textColor=colors.HexColor('#1f2937'))
    avail = CONTENT_W_PORTRAIT
    v = data.get('vendor') or {}
    periode = (f"{_fmt_d(data['dari']) if data.get('dari') else 'awal'} – {_fmt_d(data['sampai']) if data.get('sampai') else 'sekarang'}")
    elems = header_flowables(template.get('header'), profile, 'REKAP NOTA AKSESORIS', avail=avail, info_pairs=[
        ('Periode', periode), ('Jumlah nota', str(data.get('count') or 0))])
    addr = ' · '.join(x for x in (v.get('address'), v.get('phone')) if x)
    elems += [Paragraph(f"<b>Kepada:</b><br/>{v.get('name') or '-'}"
                        f"{'<br/><font size=8 color=#64748b>' + addr + '</font>' if addr else ''}", body), Spacer(1, 3 * mm)]
    rows = [['No', 'No. nota', 'Tanggal', 'Sumber / PO', 'Total', 'Dipotong', 'Dibayar', 'Sisa']]
    for i, r in enumerate(data.get('rows') or [], start=1):
        rows.append([str(i), r.get('invoice_number') or '', _fmt_d(r.get('issue_date')),
                     Paragraph(f"{r.get('sumber_label') or ''}<br/><font size=7 color=#64748b>"
                               f"{'PO ' + r['po_number'] if r.get('po_number') else ''}</font>", body),
                     fmt_rp(r.get('total')), fmt_rp(r.get('jumlah_dipotong')), fmt_rp(r.get('dibayar_langsung')),
                     fmt_rp(r.get('balance'))])
    j = data.get('jumlah') or {}
    rows.append(['', Paragraph('<b>Jumlah</b>', body), '', '', fmt_rp(j.get('total')), fmt_rp(j.get('dipotong')),
                 fmt_rp(j.get('dibayar_langsung')), fmt_rp(j.get('sisa'))])
    t = Table(rows, colWidths=[avail * w for w in (0.05, 0.13, 0.12, 0.22, 0.12, 0.12, 0.12, 0.12)], repeatRows=1)
    t.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#f1f5f9')), ('FONTSIZE', (0, 0), (-1, -1), 8),
                           ('ALIGN', (4, 0), (-1, -1), 'RIGHT'), ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                           ('LINEBELOW', (0, 0), (-1, -1), 0.3, colors.HexColor('#e2e8f0')),
                           ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#f8fafc'))]))
    elems += [t, Spacer(1, 3 * mm),
              Paragraph(f"Sisa seluruh nota yang belum lunas (semua periode): <b>{fmt_rp(data.get('sisa_semua'))}</b>.", body),
              Paragraph('Sisa nota "potong tagihan jahit" otomatis memotong tagihan jahit PO itu berikutnya; bila PO '
                        'ditutup, sisanya ditagih terpisah.', body),
              Spacer(1, 4 * mm)]
    elems.extend(signature_flowables(template.get('signatures'), {
        'customer_name': v.get('name') or '', 'invoice_number': '', 'note_number': '', 'printed_by': printed_by,
        'confirmed_by': printed_by}, avail=avail))
    elems.extend(footer_flowables(template.get('footer'), profile))
    return _build_pdf(io.BytesIO(), elems, page=template.get('page')).getvalue()
