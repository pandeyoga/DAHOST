"""Migrasi 2026-12-04 — tutup periode Januari–Oktober 2026 kedua CV (keputusan owner 30 Nov 2026, B10a).

KENAPA: aturan tutup buku per bulan kalender mulai November 2026. Ke-24 periode 2026 (DA + Sukma) masih terbuka,
padahal jurnal pertama di ERP bertanggal 9 Nov 2026. Bulan Januari–Oktober kosong; menutupnya tidak mengubah angka,
tetapi mencegah dokumen baru atau tanggal mundur masuk ke bulan sebelum ERP dipakai.

Langkah (idempoten, hanya status open → closed):
  - untuk CV DA dan Sukma, periode 2026-01 … 2026-10 yang masih "open";
  - DILEWATI (tetap terbuka, dilaporkan) bila bulan itu punya jurnal (status apa pun) atau dokumen yang masih
    "belum masuk jurnal" (`core.jurnal_tertunda`) bertanggal bulan itu — Accounting menyelesaikannya dulu;
  - mencatat siapa/kapan/alasan pada periode + jejak audit per periode. Bisa dibuka lagi dari layar Tutup buku.
Bawaan PRATINJAU; tulis dengan --apply (backup DB dulu).

Runbook (VPS):
    docker exec dahost-backend-1 python scripts/migrations/2026_12_04_tutup_periode_jan_okt.py
    docker exec dahost-backend-1 python scripts/migrations/2026_12_04_tutup_periode_jan_okt.py --apply
"""
import argparse
import asyncio
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

MONGO_URL = os.environ.get('MONGO_URL', 'mongodb://localhost:27017')
DB_NAME = os.environ.get('DB_NAME', 'test_database')
PELAKU = {'id': 'migrasi-2026-12-04-tutup-jan-okt', 'name': 'Skrip tutup Jan–Okt 2026', 'role': 'sistem'}
KODE_PERIODE = [f"2026-{m:02d}" for m in range(1, 11)]
ALASAN = "Bulan sebelum ERP dipakai (jurnal pertama 9 Nov 2026), tanpa transaksi — ditutup sesuai aturan tutup buku."


async def _daftar_tertunda(db) -> dict:
    from core import jurnal_tertunda
    return await jurnal_tertunda.daftar(db)


async def run(db, apply: bool = False) -> dict:
    from core.entities import ENTITY_CODES, entity_match, entity_short
    print(f"[tutup-jan-okt] {'TULIS' if apply else 'PRATINJAU (tanpa perubahan — tambahkan --apply untuk menulis)'}")
    out = {'ditutup': 0, 'dilewati': []}
    tertunda = (await _daftar_tertunda(db)).get('data') or []
    now = datetime.now(timezone.utc)
    for ent in ENTITY_CODES:
        for kode in KODE_PERIODE:
            per = await db.rahaza_periods.find_one({'period_code': kode, **entity_match(ent)}, {'_id': 0})
            nama = f"{ent} {kode}"
            if not per or per.get('status') != 'open':
                continue
            jurnal = await db.rahaza_journal_entries.count_documents({'date': {'$regex': f"^{kode}"}, **entity_match(ent)})
            belum = sum(1 for t in tertunda if str(t.get('tanggal') or '').startswith(kode)
                        and (t.get('cv') or 'DA') == ent)
            if jurnal or belum:
                out['dilewati'].append({'periode': nama, 'jurnal': jurnal, 'belum_jurnal': belum})
                print(f"- {entity_short(ent)} {kode}: DILEWATI — {jurnal} jurnal, {belum} dokumen belum masuk jurnal")
                continue
            out['ditutup'] += 1
            print(f"- {entity_short(ent)} {kode}: tutup")
            if not apply:
                continue
            res = await db.rahaza_periods.update_one(
                {'id': per['id'], 'status': 'open'},
                {'$set': {'status': 'closed', 'closed_at': now, 'closed_by': PELAKU['id'],
                          'closed_by_name': PELAKU['name'], 'alasan_tutup': ALASAN}})
            if not res.matched_count:
                print(f"  (status {nama} berubah saat skrip berjalan — dilewati)")
                out['ditutup'] -= 1
                continue
            from routes.rahaza_audit import log_audit
            await log_audit(db, entity_type='period', entity_id=per['id'], action='update',
                            before={'period': nama, 'status': 'open'},
                            after={'period': nama, 'status': 'closed', 'alasan': ALASAN}, user=PELAKU)
    print(f"Ringkas: {out['ditutup']} periode ditutup · {len(out['dilewati'])} dilewati"
          + (" (DITULIS)" if apply else " (belum ditulis)"))
    return out


async def main(apply: bool) -> int:
    from motor.motor_asyncio import AsyncIOMotorClient
    await run(AsyncIOMotorClient(MONGO_URL)[DB_NAME], apply)
    return 0


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--apply', action='store_true', help='tulis perubahan (bawaan: pratinjau)')
    sys.exit(asyncio.run(main(ap.parse_args().apply)))
