"""Skrip 2026-12-14 — SETOR LOLOS QC SUSULAN untuk satu PO produksi (atas permintaan owner).

KENAPA: owner 14 Des 2026 untuk PO-INT-202611-0001 (B Lilis, 9 pcs, "Perkiraan PO DA" di Hutang): "tolong anggap sudah
dikirimkan lolos qc sehingga bisa dibayar". Upah CMT baru menjadi hutang yang bisa dibayar saat barang dari penjahit
LOLOS QC; sebelum itu hanya tampil sebagai perkiraan.

Skrip menulis rantai yang SAMA dengan staf, lewat fungsi layar resmi (aturan susulan = rantai lengkap):
  1. Progres jahit job CMT PO itu (`POST /production-progress`) — sampai jumlah yang akan disetor;
  2. Terima dari CMT (`POST /cmt-receipts` + baris per item PO) — qty fisik = sisa di penjahit, reject 0;
  3. Selesai QC (`POST /cmt-receipts/{id}/complete-qc`): stok barang jadi masuk + lapisan HPP, jurnal WIP→FG (PO
     internal) dan tagihan CMT (qty × upah PO) yang tampil di Keuangan › Hutang dan bisa dibayar.

Sisa di penjahit per item = qty dikirim ke penjahit (job item) − yang sudah diterima/ditolak di penerimaan sebelumnya.
Sifat: bawaan PRATINJAU. Idempoten: catatan `susul-setor-qc:<nomor PO>` pada progres & penerimaan — PO yang sudah
punya penerimaan susulan ini dilewati.

Runbook (VPS, sesudah disetujui owner + backup DB):
    docker exec -w /app/backend dahost-backend-1 python scripts/migrations/2026_12_14_setor_qc_susulan.py --po PO-INT-202611-0001
    docker exec -w /app/backend dahost-backend-1 python scripts/migrations/2026_12_14_setor_qc_susulan.py --po PO-INT-202611-0001 --apply
"""
import argparse
import asyncio
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

AKTOR = {'id': 'skrip-setor-qc-susulan', 'name': 'Susulan atas permintaan owner', 'role': 'owner', 'email': ''}
KUNCI = 'susul-setor-qc:'


def _i(v) -> int:
    try:
        return int(round(float(v or 0)))
    except (TypeError, ValueError):
        return 0


def rencana_baris(job_items: list, ledger: dict) -> list:
    """Murni: per job item → {po_item_id, job_item_id, …, setor, tambah_progres}.

    `ledger` = {po_item_id: {'accepted', 'reject', ...}} (buku kuantitas). Setor = dikirim ke penjahit − sudah
    diterima − sudah ditolak; progres ditambah sampai produksi ≥ semua yang akan pernah diterima."""
    out = []
    for ji in job_items:
        dikirim = _i(ji.get('shipment_qty') or ji.get('available_qty'))
        lg = ledger.get(ji.get('po_item_id')) or {}
        sudah = _i(lg.get('accepted')) + _i(lg.get('reject'))
        setor = max(0, dikirim - sudah)
        if setor <= 0:
            continue
        tambah = max(0, sudah + setor - _i(ji.get('produced_qty')))
        out.append({'po_item_id': ji.get('po_item_id') or '', 'job_item_id': ji.get('id'),
                    'sku': ji.get('sku') or '', 'product_name': ji.get('product_name') or '',
                    'color': ji.get('color') or '', 'size': ji.get('size') or '',
                    'dikirim': dikirim, 'sudah_diterima': sudah, 'setor': setor, 'tambah_progres': tambah,
                    'produced_qty': _i(ji.get('produced_qty'))})
    return out


class _Req:
    """Permintaan palsu untuk memanggil fungsi layar resmi dari skrip."""
    def __init__(self, body=None):
        self._body = dict(body or {})
        self.query_params = {}
        self.headers = {}
        self.state = SimpleNamespace()
        self.url = SimpleNamespace(path='/skrip/setor-qc-susulan')

    async def json(self):
        return dict(self._body)


def pasang_aktor(user: dict) -> None:
    """Fungsi layar membaca pengguna dari token; skrip berjalan sebagai aktor susulan (tercatat di dokumen)."""
    import core.cmt_override as ov
    import routes.dewi_cmt_packing as pk
    import routes.production_execution as pe
    import routes.shared as sh

    async def _auth(_r):
        return user

    async def _perm(_r, *_a, **_k):
        return user

    async def _tanpa_override(*_a, **_k):
        return None
    pe.require_auth = _auth
    pe.require_write_actor = lambda *_a, **_k: None
    pe.deny_klien = lambda *_a, **_k: None
    pk.require_auth = _auth
    sh.require_perm = _perm
    ov.resolve_override = _tanpa_override


async def main(po_number: str, tanggal: str, apply: bool) -> int:
    from core import dispatch_capacity as dcap
    from database import get_db
    from utils.waktu import today_wib
    db = get_db()
    po = await db.production_pos.find_one({'po_number': po_number}, {'_id': 0})
    if not po:
        print(f'PO {po_number} tidak ditemukan.')
        return 1
    if str(po.get('status') or '').lower().startswith('closed'):
        print(f"PO {po_number} sudah ditutup ({po.get('status')}) — tidak ada penerimaan baru.")
        return 1
    if await db.cmt_receipts.find_one({'po_id': po['id'], 'notes': {'$regex': f'^{KUNCI}'}}, {'_id': 1}):
        print(f'PO {po_number} sudah punya penerimaan susulan ini — dilewati (idempoten).')
        return 0
    jobs = [j async for j in db.production_jobs.find(
        {'po_id': po['id'], 'parent_job_id': None, 'status': {'$nin': ['Cancelled', 'cancelled']}}, {'_id': 0}).limit(50)]
    if not jobs:
        print(f'PO {po_number} tidak punya job CMT — tidak ada yang bisa disetor.')
        return 1
    job_items = [ji async for ji in db.production_job_items.find(
        {'job_id': {'$in': [j['id'] for j in jobs]}}, {'_id': 0}).limit(2000)]
    qmap = await dcap.po_item_quantities(db, sorted({ji.get('po_item_id') for ji in job_items if ji.get('po_item_id')}))
    ledger = {k: (v or {}).get('ledger') or {} for k, v in qmap.items()}
    items = {it['id']: it async for it in db.po_items.find({'po_id': po['id']}, {'_id': 0}).limit(2000)}
    baris = rencana_baris(job_items, ledger)
    tgl = tanggal or today_wib().isoformat()
    vendor = jobs[0]
    print(f"PO {po_number} · {po.get('business_type') or 'internal'} · penjahit {vendor.get('vendor_name') or po.get('vendor_name')}"
          f" · tanggal {tgl}")
    total, upah = 0, 0.0
    for b in baris:
        rate = float((items.get(b['po_item_id']) or {}).get('cmt_price_snapshot') or 0)
        total += b['setor']
        upah += b['setor'] * rate
        print(f"  {b['sku']:<20} dikirim {b['dikirim']:>4} · sudah diterima {b['sudah_diterima']:>4} · setor lolos QC "
              f"{b['setor']:>4} · progres +{b['tambah_progres']:<4} · upah {rate:,.0f}/pcs")
    print(f'  JUMLAH: {total} pcs lolos QC · tagihan CMT ± Rp {upah:,.0f}')
    if not baris:
        print('Tidak ada sisa di penjahit — tidak ada yang ditulis.')
        return 0
    if not apply:
        print('PRATINJAU — tidak ada yang ditulis. Jalankan dengan --apply untuk menerapkan.')
        return 0

    pasang_aktor(AKTOR)
    import routes.dewi_cmt_packing as pk
    import routes.production_execution as pe
    catatan = f"{KUNCI}{po_number} — atas permintaan owner 14 Des 2026: dianggap sudah dikirim penjahit & lolos QC"
    for b in baris:
        if b['tambah_progres'] > 0:
            await pe.create_progress(_Req({'job_item_id': b['job_item_id'], 'completed_quantity': b['tambah_progres'],
                                           'progress_date': tgl, 'notes': catatan}))
    vid = vendor.get('vendor_id') or po.get('vendor_id') or ''
    rc = await pk.create_receipt(_Req({
        'cmt_name': vendor.get('vendor_name') or po.get('vendor_name') or '', 'cmt_vendor_id': vid,
        'po_id': po['id'], 'po_number': po_number, 'business_type': po.get('business_type') or 'internal',
        'tanggal_transaksi': tgl, 'notes': catatan}))
    import json
    rc = json.loads(rc.body) if hasattr(rc, 'body') else rc
    for b in baris:
        await pk.add_line(rc['id'], _Req({
            'po_item_id': b['po_item_id'], 'job_item_id': b['job_item_id'], 'sku_code': b['sku'],
            'product_name': b['product_name'], 'color': b['color'], 'size': b['size'],
            'qty_expected': b['setor'], 'qty_shipped_by_cmt': b['setor'], 'qty_actual': b['setor'],
            'reject_qty': 0, 'notes': catatan}))
    out = await pk.complete_qc(rc['id'], _Req())
    ap = out.get('ap_mature') or {}
    wf = out.get('wip_fg_posting') or {}
    print(f"DITERAPKAN: penerimaan {out.get('receipt_code')} selesai QC · stok masuk "
          f"{sum(int(s.get('qty') or 0) for s in out.get('stock_posted') or [])} pcs")
    print(f"  tagihan CMT {ap.get('payment_code') or '-'} Rp {float(ap.get('amount') or 0):,.0f}"
          f"{' (' + ap['error'] + ')' if ap.get('error') else ''}")
    print(f"  jurnal WIP→FG {wf.get('je_number') or '-'}{' — ' + str(wf.get('detail') or wf.get('error')) if not wf.get('ok') and wf else ''}")
    return 0


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--po', required=True, help='nomor PO produksi, mis. PO-INT-202611-0001')
    ap.add_argument('--tanggal', default='', help='tanggal setor/QC TTTT-BB-HH (bawaan: hari ini WIB)')
    ap.add_argument('--apply', action='store_true', help='tulis perubahan (bawaan: pratinjau)')
    a = ap.parse_args()
    sys.exit(asyncio.run(main(a.po, a.tanggal, a.apply)))
