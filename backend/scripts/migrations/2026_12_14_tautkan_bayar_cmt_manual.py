"""Migrasi 2026-12-14 — tautkan pembayaran upah CMT yang dicatat lewat JURNAL MANUAL ke tagihannya.

KENAPA: upah penjahit 11 & 14 Nov 2026 dibayar dari rekening CV Sukma dan dicatat sebagai jurnal manual
("Pembayaran cmt …", Dr hutang CMT 2-1110-<penjahit> / Cr bank) — bukan lewat tombol Bayar. Akibatnya tagihan CMT di
Keuangan › Hutang tetap "belum dibayar" (risiko bayar dua kali) dan hutang CMT di buku Sukma bersaldo debit
(lebih bayar Rp32 jt). Owner (14 Des 2026): kelebihannya = UPAH BARANG SEBELUM CUTOFF (9 Nov 2026).

Per penjahit (akun 2-1110-xxxx), uang jurnal manual dibagi terlama dulu ke tagihan CMT yang masih terbuka:
  * tagihan PO maklon (buku CV Sukma): dicatat lunas/sebagian — catatan pembayaran menunjuk jurnal manualnya, TANPA
    jurnal baru (jurnal manual sudah mendebit hutang yang sama di buku yang sama);
  * tagihan PO internal (buku CV Dewi Aditya) yang dibayar uang Sukma: dicatat lunas/sebagian + SATU transaksi antar CV
    "talangan" per penjahit (Sukma Dr piutang DA / Cr 2-1110-x; DA Dr 2-1110-x / Cr hutang ke Sukma);
  * sisa yang tidak punya tagihan = upah sebelum cutoff → jurnal buku CV Sukma bertanggal cutoff:
    Dr 3-2000 Laba Ditahan / Cr 2-1110-x (hutang upah yang seharusnya ada di saldo awal, lalu dilunasi jurnal manual).
Jadwal hutang CMT PO yang tersentuh disegarkan.

Sifat: bawaan PRATINJAU. `--apply` menulis cadangan JSON tagihan yang disentuh lebih dulu. Idempoten: tagihan yang
sudah ditautkan (catatan pembayaran `sumber=jurnal_manual` untuk jurnal yang sama) tidak ditautkan lagi; jurnal cutoff
& transaksi antar CV memakai acuan unik per akun.

Runbook (VPS, sesudah disetujui owner + backup DB):
    docker exec dahost-backend-1 python scripts/migrations/2026_12_14_tautkan_bayar_cmt_manual.py
    docker exec dahost-backend-1 python scripts/migrations/2026_12_14_tautkan_bayar_cmt_manual.py --apply --cadangan /app/backups
"""
import argparse
import asyncio
import json
import os
import sys
import uuid
from datetime import date, datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

MONGO_URL = os.environ.get('MONGO_URL', 'mongodb://localhost:27017')
DB_NAME = os.environ.get('DB_NAME', 'test_database')
AKTOR = {'id': 'skrip-tautkan-bayar-cmt', 'name': 'Skrip tautkan bayar CMT manual', 'role': 'system'}
TANGGAL_CUTOFF = '2026-11-09'
AKUN_LABA_DITAHAN = '3-2000'
SUMBER_MANUAL = ('', 'manual', 'journal', 'manual_journal')
MATI = ('cancelled', 'void', 'voided')


def _f(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _r2(v) -> float:
    return round(_f(v), 2)


def _rp(v) -> str:
    return f"Rp{_f(v):,.0f}".replace(',', '.')


def _now():
    return datetime.now(timezone.utc)


def bagi_terlama(bayar: list, tagihan: list) -> tuple[list, list]:
    """Murni. `bayar` = [{je_id, je_number, tanggal, jumlah}], `tagihan` = [{id, tanggal, sisa, ...}] → (alokasi, sisa
    bayar). Keduanya diurut terlama dulu; tiap potongan = (tagihan, jurnal, jumlah)."""
    b = [dict(x, sisa=_r2(x['jumlah'])) for x in sorted(bayar, key=lambda x: (x['tanggal'], x['je_number'] or ''))]
    t = [dict(x, kurang=_r2(x['sisa'])) for x in sorted(tagihan, key=lambda x: (x['tanggal'], x['nomor'] or ''))]
    alokasi, i = [], 0
    for tg in t:
        while tg['kurang'] > 0.005 and i < len(b):
            ambil = _r2(min(tg['kurang'], b[i]['sisa']))
            if ambil > 0.005:
                alokasi.append({'tagihan_id': tg['id'], 'je_id': b[i]['je_id'], 'je_number': b[i]['je_number'],
                                'tanggal': b[i]['tanggal'], 'jumlah': ambil})
                tg['kurang'] = _r2(tg['kurang'] - ambil)
                b[i]['sisa'] = _r2(b[i]['sisa'] - ambil)
            if b[i]['sisa'] <= 0.005:
                i += 1
    sisa = [{'je_id': x['je_id'], 'je_number': x['je_number'], 'tanggal': x['tanggal'], 'jumlah': x['sisa']}
            for x in b if x['sisa'] > 0.005]
    return alokasi, sisa


async def kumpulkan(db) -> dict:
    """Baca saja: jurnal manual per akun hutang CMT + tagihan terbuka per akun."""
    from core import posisi_cmt
    from core.maklon_ledger import _bill_amount
    baris = [ln async for ln in db.rahaza_journal_lines.find(
        {'account_code': {'$regex': '^2-111'}}, {'_id': 0}).limit(20000)]
    ids = sorted({ln.get('je_id') for ln in baris if ln.get('je_id')})
    jes = {}
    for i in range(0, len(ids), 500):
        async for je in db.rahaza_journal_entries.find({'id': {'$in': ids[i:i + 500]}, 'status': 'posted'}, {'_id': 0}):
            jes[je['id']] = je
    bayar: dict = {}
    for ln in baris:
        je = jes.get(ln.get('je_id'))
        if not je or str(je.get('source_module') or '').lower() not in SUMBER_MANUAL:
            continue
        jml = _f(ln.get('debit')) - _f(ln.get('credit'))
        if jml <= 0.005:
            continue
        bank = None
        async for lw in db.rahaza_journal_lines.find({'je_id': je['id'], 'credit': {'$gt': 0}}, {'_id': 0}).limit(20):
            if str(lw.get('account_code') or '').startswith('1-1'):
                bank = lw.get('account_code')
                break
        bayar.setdefault(ln['account_code'], []).append({
            'je_id': je['id'], 'je_number': je.get('je_number') or '', 'tanggal': str(je.get('date') or '')[:10],
            'jumlah': _r2(jml), 'entity': je.get('entity') or 'DA', 'bank_code': bank,
            'memo': str(je.get('memo') or je.get('description') or '')[:80]})
    sudah = {(d.get('payment_id'), d.get('gl_je_id')) async for d in db.dewi_cmt_disbursements.find(
        {'sumber': 'jurnal_manual', 'status': {'$ne': 'voided'}}, {'_id': 0, 'payment_id': 1, 'gl_je_id': 1}).limit(5000)}
    tagihan: dict = {}
    async for p in db.dewi_cmt_payments.find(
            {'gl_ap_account_code': {'$in': list(bayar)}, 'status': {'$nin': list(MATI)}}, {'_id': 0}).limit(5000):
        nilai = _r2(_bill_amount(p))
        sisa = _r2(nilai - _f(p.get('paid_amount')))
        if nilai <= 0.005 or sisa <= 0.005 or not p.get('gl_je_id'):
            continue
        je_tg = await db.rahaza_journal_entries.find_one({'id': p['gl_je_id']}, {'_id': 0, 'entity': 1}) or {}
        tagihan.setdefault(p['gl_ap_account_code'], []).append({
            'id': p['id'], 'nomor': p.get('payment_code') or '', 'tanggal': posisi_cmt.tanggal_tagihan(p),
            'nilai': nilai, 'sisa': sisa, 'po_id': p.get('po_id'), 'po_number': p.get('po_number') or '',
            'cmt_name': p.get('cmt_name') or '', 'buku': je_tg.get('entity') or 'DA', 'doc': p})
    # tagihan yang sudah pernah ditautkan dari jurnal yang sama: jurnal itu dianggap terpakai (idempoten)
    for akun, daftar in bayar.items():
        for x in daftar:
            pakai = 0.0
            async for d in db.dewi_cmt_disbursements.find(
                    {'sumber': 'jurnal_manual', 'gl_je_id': x['je_id'], 'status': {'$ne': 'voided'}},
                    {'_id': 0, 'amount': 1}).limit(500):
                pakai += _f(d.get('amount'))
            x['jumlah'] = _r2(x['jumlah'] - pakai)
        bayar[akun] = [x for x in daftar if x['jumlah'] > 0.005]
    return {'bayar': bayar, 'tagihan': tagihan, 'sudah': sudah}


async def run(db, apply: bool, cadangan: str, cutoff: str = TANGGAL_CUTOFF) -> dict:
    from core.entities import DA, SMU
    from routes.rahaza_posting import _create_posted_je, _find_existing_je
    print(f"[tautkan-bayar-cmt] {'TULIS' if apply else 'PRATINJAU (tanpa perubahan — tambahkan --apply untuk menulis)'}")
    data = await kumpulkan(db)
    nama_vendor = {v.get('ap_account_code'): v.get('name') async for v in db.vendor_partners.find(
        {'ap_account_code': {'$regex': '^2-111'}}, {'_id': 0, 'ap_account_code': 1, 'name': 1}).limit(5000)}
    rencana, tot = [], {'manual': 0.0, 'tagihan_smu': 0.0, 'tagihan_da': 0.0, 'cutoff': 0.0}
    for akun in sorted(data['bayar']):
        bayar = data['bayar'][akun]
        tg = data['tagihan'].get(akun, [])
        alok, sisa = bagi_terlama(bayar, tg)
        per_tg = {t['id']: t for t in tg}
        ke_da = _r2(sum(a['jumlah'] for a in alok if per_tg[a['tagihan_id']]['buku'] == DA))
        r = {'akun': akun, 'penjahit': nama_vendor.get(akun) or (tg[0]['cmt_name'] if tg else '(tanpa penjahit)'),
             'manual': _r2(sum(x['jumlah'] for x in bayar)), 'alokasi': alok, 'ke_da': ke_da,
             'cutoff': _r2(sum(x['jumlah'] for x in sisa)), 'tagihan': tg, 'bayar': bayar}
        r['ke_smu'] = _r2(sum(a['jumlah'] for a in alok) - ke_da)
        rencana.append(r)
        tot['manual'] += r['manual']
        tot['tagihan_smu'] += r['ke_smu']
        tot['tagihan_da'] += ke_da
        tot['cutoff'] += r['cutoff']
        print(f"  {akun} {r['penjahit']}: jurnal manual {_rp(r['manual'])} → tagihan Sukma {_rp(r['ke_smu'])} · "
              f"tagihan DA (talangan Sukma) {_rp(ke_da)} · upah sebelum cutoff {_rp(r['cutoff'])}")
        for a in alok:
            t = per_tg[a['tagihan_id']]
            print(f"      {t['nomor']} {t['po_number']} (buku {t['buku']}) {t['tanggal']} sisa {_rp(t['sisa'])} ← {a['je_number']} "
                  f"{a['tanggal']} {_rp(a['jumlah'])}")
    print(f"  TOTAL jurnal manual {_rp(tot['manual'])} = tagihan Sukma {_rp(tot['tagihan_smu'])} + tagihan DA "
          f"{_rp(tot['tagihan_da'])} + upah sebelum cutoff {_rp(tot['cutoff'])}")
    if not apply:
        return {'ok': True, 'rencana': rencana, 'total': tot}

    os.makedirs(cadangan, exist_ok=True)
    jalur = os.path.join(cadangan, f"cadangan_tautkan_bayar_cmt_{_now():%Y%m%d_%H%M%S}.json")
    with open(jalur, 'w', encoding='utf-8') as fh:
        json.dump([t['doc'] for r in rencana for t in r['tagihan']], fh, default=str, ensure_ascii=False, indent=1)
    print(f"  cadangan ditulis: {jalur}")
    from core import intercompany as ic
    from core.maklon_ledger import refresh_ap_schedules
    po_disentuh = set()
    for r in rencana:
        per_tg = {t['id']: t for t in r['tagihan']}
        da_ok = True
        if r['ke_da'] > 0.005:
            # dulu: transaksi antar CV (DA berhutang ke Sukma) — baru setelah itu tagihan DA boleh ditandai dibayar
            tgl = max(a['tanggal'] for a in r['alokasi'] if per_tg[a['tagihan_id']]['buku'] == DA)
            try:
                tx = await ic.create_transaction(db, {
                    'kind': 'talangan', 'amount': r['ke_da'], 'date': tgl, 'client_ref': f"cmt-manual-da:{r['akun']}",
                    'description': f"Upah CMT PO DA {r['penjahit']} dibayar dari rekening Sukma (jurnal manual)",
                    'source_account_code': r['akun'], 'other_account_code': r['akun']}, SMU, AKTOR)
                print(f"  antar CV {r['akun']}: {tx.get('number')} {_rp(r['ke_da'])}"
                      f"{' (sudah ada)' if tx.get('already') else ''}")
            except ValueError as e:
                da_ok = False
                print(f"  GAGAL antar CV {r['akun']} — tagihan DA penjahit ini TIDAK ditandai dibayar: {e}")
        for a in r['alokasi']:
            if (a['tagihan_id'], a['je_id']) in data['sudah']:
                continue
            if not da_ok and per_tg[a['tagihan_id']]['buku'] == DA:
                continue
            t = per_tg[a['tagihan_id']]
            p = await db.dewi_cmt_payments.find_one({'id': t['id']}, {'_id': 0})
            nilai = t['nilai']
            dibayar = _r2(_f(p.get('paid_amount')) + a['jumlah'])
            status = 'paid' if dibayar >= nilai - 0.01 else 'partial_paid'
            bank = next((x for x in r['bayar'] if x['je_id'] == a['je_id']), {}).get('bank_code')
            acc = await db.rahaza_cash_accounts.find_one({'gl_account_code': bank}, {'_id': 0, 'id': 1, 'name': 1}) \
                if bank else None
            await db.dewi_cmt_disbursements.insert_one({
                'id': str(uuid.uuid4()), 'payment_id': t['id'], 'payment_code': t['nomor'], 'cmt_name': t['cmt_name'],
                'amount': a['jumlah'], 'payment_date': a['tanggal'], 'cash_account_id': (acc or {}).get('id'),
                'cash_account_name': (acc or {}).get('name') or bank, 'reference_no': a['je_number'],
                'notes': f"Ditautkan dari jurnal manual {a['je_number']} (dibayar dari rekening CV Sukma)",
                'status': 'posted', 'sumber': 'jurnal_manual', 'gl_je_id': a['je_id'], 'gl_je_number': a['je_number'],
                'post_error': None, 'created_at': _now(), 'created_by': AKTOR['id'], 'created_by_name': AKTOR['name']})
            await db.dewi_cmt_payments.update_one({'id': t['id']}, {'$set': {
                'paid_amount': dibayar, 'outstanding_amount': _r2(nilai - dibayar), 'status': status,
                'paid_at': _now() if status == 'paid' else None, 'last_payment_date': a['tanggal'],
                'updated_at': _now()}})
            if t.get('po_id'):
                po_disentuh.add(t['po_id'])
        if r['cutoff'] > 0.005:
            ref = f"cmt-upah-cutoff:{r['akun']}"
            if await _find_existing_je(db, 'opening_balance', ref, entity=SMU):
                print(f"  jurnal upah sebelum cutoff {r['akun']} sudah ada")
            else:
                memo = (f"Hutang upah CMT sebelum cutoff {cutoff} — {r['penjahit']} (dilunasi jurnal manual "
                        f"{', '.join(x['je_number'] for x in r['bayar'])})")
                res = await _create_posted_je(db, date.fromisoformat(cutoff), memo, 'opening_balance', ref, [
                    {'account_code': AKUN_LABA_DITAHAN, 'debit': r['cutoff'], 'credit': 0, 'description': memo},
                    {'account_code': r['akun'], 'debit': 0, 'credit': r['cutoff'], 'description': memo}],
                    AKTOR, entity=SMU)
                print(f"  jurnal upah sebelum cutoff {r['akun']}: {res.get('je_number') or res.get('error')}")
    for po_id in sorted(po_disentuh):
        try:
            await refresh_ap_schedules(db, po_id, AKTOR)
        except Exception as e:  # noqa: BLE001
            print(f"  jadwal PO {po_id} gagal disegarkan: {e}")
    await db.activity_logs.insert_one({'id': str(uuid.uuid4()), 'user_id': AKTOR['id'], 'user_name': AKTOR['name'],
                                       'action': 'tautkan_bayar_cmt_manual', 'module': 'dewi_cmt_payments',
                                       'details': f"total {_rp(tot['manual'])}", 'timestamp': _now()})
    print('  selesai.')
    return {'ok': True, 'rencana': rencana, 'total': tot}


async def main(apply: bool, cadangan: str) -> int:
    from motor.motor_asyncio import AsyncIOMotorClient
    db = AsyncIOMotorClient(MONGO_URL)[DB_NAME]
    out = await run(db, apply, cadangan)
    return 0 if out.get('ok') else 1


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--apply', action='store_true', help='tulis perubahan (bawaan: pratinjau)')
    ap.add_argument('--cadangan', default='.', help='folder cadangan JSON sebelum menulis')
    a = ap.parse_args()
    sys.exit(asyncio.run(main(a.apply, a.cadangan)))
