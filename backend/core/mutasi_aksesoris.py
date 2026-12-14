"""core.mutasi_aksesoris — MUTASI HARIAN aksesoris + CEK SILANG per item (owner 14 Des 2026).

Owner: "butuh mutasi harian pengeluaran aksesoris di portal aksesoris … fungsinya untuk melihat pergerakan mutasi dan
crosscheck." Layar: Portal Aksesoris › Laporan › tab Mutasi harian & Cek silang. Hanya membaca.

SUMBER (tidak ada catatan kedua)
  * Buku stok fisik `rahaza_stock_ledger` — SETIAP perubahan stok lewat `core.stock_service` tercatat di sini
    (op `add` / `issue` / `issue_row` / `adjust`). `reserve`/`release` tidak mengubah stok; pindah lokasi (ref
    `move_to`/`move_from`) tidak mengubah stok total → tidak ditampilkan sebagai masuk/keluar.
  * Nilai & nomor jurnal diambil dari dokumen asalnya: mutasi bernilai `rahaza_material_movements` (dua bentuk
    lama/baru; dicocokkan per material + jumlah + waktu ±2 menit) dan pengeluaran bahan `rahaza_material_issues`
    (ref `ref_id` = MI, mis. Kirim ke CMT). Tanpa dokumen → nilai perkiraan = jumlah × HPP aksesoris sekarang.

CEK SILANG per item: stok awal (Σ buku stok sebelum periode) + masuk − keluar = stok akhir. Bila periode sampai hari
ini, stok akhir dibandingkan dengan stok sistem sekarang; selisih = perubahan stok yang tidak tercatat di buku stok.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Optional

OP_STOK = ('add', 'issue', 'issue_row', 'adjust')
JENDELA_COCOK = 120            # detik: buku stok & dokumen ditulis dalam satu permintaan
_EPS = 1e-6
BATAS_BARIS = 20000

# Label asal mutasi untuk staf (ref.source buku stok) — tanpa istilah program
_SUMBER = {
    'material_issue': 'Pengeluaran bahan',
    'material_issue_rollback': 'Batal pengeluaran bahan',
    'opname': 'Stok opname',
    'material_adjust': 'Penyesuaian stok',
    'production_return': 'Retur dari produksi',
    'production_return_rollback': 'Batal retur dari produksi',
    'quarantine_in': 'Masuk karantina',
    'vendor_shipment': 'Kirim ke CMT',
    'cmt_receipt': 'Terima dari CMT',
    'cmt_receipt_koreksi': 'Koreksi terima dari CMT',
    'excel_import': 'Impor stok',
    'wms_stock_reset': 'Atur ulang stok',
}
_JENIS_MV = {'issue': 'Pengeluaran aksesoris', 'receive': 'Penerimaan aksesoris', 'scrap': 'Barang rusak / dibuang',
             'adjust': 'Penyesuaian stok', 'opname': 'Stok opname', 'opname_adjust': 'Stok opname',
             'return': 'Retur aksesoris', 'opening': 'Saldo awal'}


def _f(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _r(v, n: int = 4) -> float:
    return round(_f(v), n)


def waktu_utc(v) -> Optional[datetime]:
    """Nilai waktu tersimpan (datetime naive=UTC / aware / teks ISO) → datetime aware UTC. Murni."""
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    if isinstance(v, str) and v:
        try:
            d = datetime.fromisoformat(v.replace('Z', '+00:00'))
        except ValueError:
            return None
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    return None


WIB = timezone(timedelta(hours=7))


def batas_periode(dari: date, sampai: date) -> tuple[datetime, datetime]:
    """[awal hari `dari`, awal hari setelah `sampai`) WIB, dalam UTC. Murni."""
    mulai = datetime(dari.year, dari.month, dari.day, tzinfo=WIB)
    akhir = datetime(sampai.year, sampai.month, sampai.day, tzinfo=WIB) + timedelta(days=1)
    return mulai.astimezone(timezone.utc), akhir.astimezone(timezone.utc)


def pindah_lokasi(ref: Optional[dict]) -> bool:
    r = ref or {}
    return bool(r.get('move_to') or r.get('move_from'))


def qty_dokumen(mv: dict) -> float:
    """Jumlah bertanda mutasi bernilai (bentuk baru `movement_type`+`qty_signed`, bentuk lama `type`+`qty`). Murni."""
    if mv.get('qty_signed') is not None:
        return _f(mv.get('qty_signed'))
    q = _f(mv.get('qty'))
    t = mv.get('movement_type') or mv.get('type') or ''
    return -abs(q) if t in ('issue', 'scrap') else q


def cocokkan(ledger: list, dokumen: list) -> dict:
    """Murni: pasangkan baris buku stok (bukan MI) dengan mutasi bernilai — material sama, |jumlah| sama, waktu
    terdekat dalam `JENDELA_COCOK`. Satu dokumen hanya untuk satu baris. → {id baris buku stok: dokumen}."""
    sisa: dict = {}
    for d in dokumen:
        sisa.setdefault(d.get('material_id'), []).append(d)
    out: dict = {}
    for ln in ledger:
        calon = sisa.get(ln.get('material_id')) or []
        t = waktu_utc(ln.get('created_at'))
        best, jarak = None, None
        for d in calon:
            if abs(abs(qty_dokumen(d)) - abs(_f(ln.get('delta')))) > 1e-3:
                continue
            td = waktu_utc(d.get('created_at') or d.get('timestamp'))
            if not t or not td:
                continue
            j = abs((td - t).total_seconds())
            if j <= JENDELA_COCOK and (jarak is None or j < jarak):
                best, jarak = d, j
        if best is not None:
            calon.remove(best)
            out[ln['id']] = best
    return out


def label_sumber(ln: dict) -> str:
    """Murni: asal mutasi dari buku stok saja (nomor opname / alasan penyesuaian bila ada)."""
    ref = ln.get('ref') or {}
    sumber = ref.get('source') or ''
    teks = _SUMBER.get(sumber) or {'add': 'Stok masuk', 'adjust': 'Penyesuaian stok'}.get(ln.get('op'), 'Stok keluar')
    if sumber == 'opname' and ref.get('session_no'):
        return f"{teks} {ref['session_no']}"
    if sumber == 'material_adjust' and ref.get('reason'):
        return f"{teks} · {ref['reason']}"
    return teks


def baris_mutasi(ln: dict, mat: dict, *, mv: Optional[dict] = None, mi: Optional[dict] = None) -> dict:
    """Murni: satu baris layar Mutasi harian dari baris buku stok + dokumen asalnya (bila ada)."""
    ref = ln.get('ref') or {}
    delta = _f(ln.get('delta'))
    t = waktu_utc(ln.get('created_at'))
    wib = t.astimezone(WIB) if t else None
    sumber = ref.get('source') or ''
    jenis = 'opname' if ln.get('op') == 'adjust' else ('masuk' if delta > 0 else 'keluar')
    dokumen, tujuan, jurnal, nilai, perkiraan, oleh = '', '', '', None, False, ''
    if mi is not None:
        dokumen = f"{_SUMBER.get(sumber, 'Pengeluaran bahan')} {mi.get('mi_number') or ref.get('mi_number') or ''}".strip()
        tujuan = f"PO {mi['po_number_snapshot']}" if mi.get('po_number_snapshot') else ''
        jurnal = mi.get('gl_je_number') or ''
        cost = next((_f(it.get('unit_cost_applied')) for it in mi.get('items') or []
                     if it.get('material_id') == ln.get('material_id') and _f(it.get('unit_cost_applied')) > 0), 0.0)
        if cost > 0:
            nilai = round(abs(delta) * cost, 2)
        oleh = mi.get('issued_by_name') or mi.get('created_by_name') or ''
    elif mv is not None:
        t_mv = mv.get('movement_type') or mv.get('type') or ''
        dokumen = label_sumber(ln) if sumber in ('opname', 'material_adjust') else _JENIS_MV.get(t_mv, 'Mutasi aksesoris')
        bagian = [f"PO {mv['po_number']}" if mv.get('po_number') else '', mv.get('divisi') or '',
                  mv.get('request_code') or '']
        tujuan = ' · '.join(b for b in bagian if b)
        jurnal = mv.get('gl_je_number') or ''
        if mv.get('value') not in (None, ''):
            nilai = round(abs(_f(mv.get('value'))), 2)
        elif _f(mv.get('unit_cost')) > 0:
            nilai = round(abs(delta) * _f(mv.get('unit_cost')), 2)
        oleh = mv.get('created_by_name') or mv.get('created_by') or ''
    else:
        dokumen = label_sumber(ln)
    if nilai is None and _f(mat.get('unit_cost')) > 0:
        nilai, perkiraan = round(abs(delta) * _f(mat.get('unit_cost')), 2), True
    return {
        'id': ln.get('id'), 'waktu': t.isoformat() if t else '', 'tanggal': wib.strftime('%Y-%m-%d') if wib else '',
        'jam': wib.strftime('%H:%M') if wib else '', 'material_id': ln.get('material_id'),
        'kode': mat.get('code') or '', 'nama': mat.get('name') or '', 'satuan': mat.get('unit') or '',
        'jenis': jenis, 'masuk': _r(delta) if delta > 0 else 0.0, 'keluar': _r(-delta) if delta < 0 else 0.0,
        'sisa_lokasi': _r(ln.get('qty_after')), 'dokumen': dokumen, 'tujuan': tujuan, 'jurnal': jurnal,
        'nilai': nilai, 'nilai_perkiraan': perkiraan, 'oleh': oleh,
    }


def ringkas_harian(rows: list) -> list:
    """Murni: jumlah per tanggal (terbaru dulu) — banyak baris, nilai masuk & keluar."""
    per: dict = {}
    for r in rows:
        d = per.setdefault(r['tanggal'], {'tanggal': r['tanggal'], 'baris': 0, 'baris_masuk': 0, 'baris_keluar': 0,
                                          'nilai_masuk': 0.0, 'nilai_keluar': 0.0})
        d['baris'] += 1
        arah = 'masuk' if r['masuk'] > 0 else 'keluar'
        d[f'baris_{arah}'] += 1
        d[f'nilai_{arah}'] += _f(r.get('nilai'))
    return [{**d, 'nilai_masuk': round(d['nilai_masuk'], 2), 'nilai_keluar': round(d['nilai_keluar'], 2)}
            for d in sorted(per.values(), key=lambda x: x['tanggal'], reverse=True)]


def cek_silang(mats: dict, awal: dict, rows: list, stok_sistem: Optional[dict]) -> list:
    """Murni: per item — stok awal + masuk − keluar = stok akhir; `stok_sistem` (periode sampai hari ini) →
    selisih = stok sistem − stok akhir. Item tampil bila bergerak di periode atau berselisih."""
    gerak: dict = {}
    for r in rows:
        g = gerak.setdefault(r['material_id'], {'masuk': 0.0, 'keluar': 0.0, 'baris': 0})
        g['masuk'] += r['masuk']
        g['keluar'] += r['keluar']
        g['baris'] += 1
    out = []
    for mid in sorted(set(gerak) | (set(stok_sistem or {}) | set(awal)) & set(mats)):
        m = mats.get(mid) or {}
        g = gerak.get(mid) or {'masuk': 0.0, 'keluar': 0.0, 'baris': 0}
        a = _r(awal.get(mid))
        akhir = _r(a + g['masuk'] - g['keluar'])
        sistem = None if stok_sistem is None else _r((stok_sistem or {}).get(mid))
        selisih = None if sistem is None else _r(sistem - akhir)
        if not g['baris'] and not (selisih and abs(selisih) > _EPS):
            continue
        out.append({'material_id': mid, 'kode': m.get('code') or '', 'nama': m.get('name') or '',
                    'satuan': m.get('unit') or '', 'awal': a, 'masuk': _r(g['masuk']), 'keluar': _r(g['keluar']),
                    'akhir': akhir, 'stok_sistem': sistem, 'selisih': selisih, 'baris': g['baris']})
    out.sort(key=lambda x: (0 if x['selisih'] and abs(x['selisih']) > _EPS else 1, x['kode'], x['nama']))
    return out


async def laporan(db, *, dari: date, sampai: date, today: date, arah: str = '', cari: str = '') -> dict:
    """Mutasi harian + cek silang aksesoris untuk periode [dari, sampai] (tanggal WIB)."""
    from core.accessory_stock import all_accessory_stock
    if sampai < dari:
        dari, sampai = sampai, dari
    mats = {m['id']: m async for m in db.rahaza_materials.find(
        {'type': 'accessory'}, {'_id': 0, 'id': 1, 'code': 1, 'name': 1, 'unit': 1, 'unit_cost': 1}).limit(10000)}
    ids = list(mats)
    if not ids:
        return {'dari': dari.isoformat(), 'sampai': sampai.isoformat(), 'rows': [], 'per_hari': [], 'cek': [],
                'cek_dengan_stok_sistem': sampai >= today, 'terpotong': False}
    mulai, akhir = batas_periode(dari, sampai)
    q = {'material_id': {'$in': ids}, 'op': {'$in': list(OP_STOK)}, 'created_at': {'$gte': mulai, '$lt': akhir}}
    ledger = [ln async for ln in db.rahaza_stock_ledger.find(q, {'_id': 0, 'actor': 0}).sort('created_at', 1)
              .limit(BATAS_BARIS)]
    terpotong = len(ledger) >= BATAS_BARIS
    ledger = [ln for ln in ledger if abs(_f(ln.get('delta'))) > _EPS and not pindah_lokasi(ln.get('ref'))]
    awal: dict = {}
    async for g in db.rahaza_stock_ledger.aggregate([
            {'$match': {'material_id': {'$in': ids}, 'op': {'$in': list(OP_STOK)}, 'created_at': {'$lt': mulai}}},
            {'$group': {'_id': '$material_id', 'q': {'$sum': '$delta'}}}]):
        awal[g['_id']] = _f(g.get('q'))
    mi_ids = sorted({(ln.get('ref') or {}).get('ref_id') for ln in ledger
                     if str((ln.get('ref') or {}).get('source') or '').startswith('material_issue')
                     and (ln.get('ref') or {}).get('ref_id')})
    mis = {m['id']: m async for m in db.rahaza_material_issues.find(
        {'id': {'$in': mi_ids}}, {'_id': 0, 'id': 1, 'mi_number': 1, 'po_number_snapshot': 1, 'gl_je_number': 1,
                                  'items': 1, 'issued_by_name': 1, 'created_by_name': 1}).limit(len(mi_ids) or 1)} \
        if mi_ids else {}
    lain = [ln for ln in ledger if (ln.get('ref') or {}).get('ref_id') not in mis]
    pad = timedelta(seconds=JENDELA_COCOK)
    dokumen = [d async for d in db.rahaza_material_movements.find(
        {'material_id': {'$in': sorted({ln['material_id'] for ln in lain})},
         '$or': [{'created_at': {'$gte': mulai - pad, '$lt': akhir + pad}},
                 {'created_at': {'$gte': (mulai - pad).isoformat(), '$lt': (akhir + pad).isoformat()}},
                 {'timestamp': {'$gte': mulai - pad, '$lt': akhir + pad}}]},
        {'_id': 0}).limit(BATAS_BARIS)] if lain else []
    pasangan = cocokkan(lain, dokumen)
    rows = []
    for ln in ledger:
        mat = mats.get(ln.get('material_id')) or {}
        mi = mis.get((ln.get('ref') or {}).get('ref_id'))
        rows.append(baris_mutasi(ln, mat, mv=pasangan.get(ln.get('id')), mi=mi))
    stok = await all_accessory_stock(db) if sampai >= today else None
    cek = cek_silang(mats, awal, rows, stok)
    if arah in ('masuk', 'keluar', 'opname'):
        rows = [r for r in rows if r['jenis'] == arah]
    c = (cari or '').strip().lower()
    if c:
        rows = [r for r in rows if c in r['kode'].lower() or c in r['nama'].lower() or c in r['dokumen'].lower()
                or c in r['tujuan'].lower()]
        cek = [x for x in cek if c in x['kode'].lower() or c in x['nama'].lower()]
    rows.sort(key=lambda r: r['waktu'], reverse=True)
    return {'dari': dari.isoformat(), 'sampai': sampai.isoformat(), 'rows': rows, 'per_hari': ringkas_harian(rows),
            'cek': cek, 'cek_dengan_stok_sistem': stok is not None, 'terpotong': terpotong}
