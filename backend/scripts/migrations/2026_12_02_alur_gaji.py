"""Migrasi 2026-12-02 — alur gaji Diajukan → Dicek Accounting → Final pemilik → Dibayar (keputusan owner 30 Nov 2026).

KENAPA: dulu HR yang memegang centang Setujui "Penggajian & Struktur Gaji" bisa memfinalkan DAN membayar gaji sendiri.
Sekarang tiap langkah punya kotak centang sendiri (`data/module_catalog.py`):
  - Ajukan             = Penggajian › Ubah (tidak berubah);
  - Cek gaji           = "Pemeriksaan Gaji oleh Accounting" › Setujui (BARU, Portal Keuangan);
  - Setujui final      = "Persetujuan Final Gaji (Pemilik)" › Setujui (BARU, Portal SDM; peran super selalu boleh);
  - Bayar / batal bayar gaji, BPJS, PPh 21 = Keuangan › Pembayaran & Pencairan Uang › Setujui.

Langkah (idempoten, hanya MENAMBAH):
  1. Centang Cek gaji (+ Lihat Penggajian bila belum, supaya layar proses gajinya bisa dibuka — Q8: hanya total &
     nilai transfer) untuk peran KEUANGAN: memegang Setujui Pembayaran & Pencairan Uang tetapi TIDAK memegang Ubah
     Penggajian. Data server 30 Nov: dua peran HR juga memegang Pencairan (kasbon) — mereka tidak menjadi pemeriksa.
  2. Centang Setujui final TIDAK diberikan ke peran mana pun: owner/superadmin/admin sudah selalu boleh. Pemilik bisa
     memberikannya ke peran lain di Kontrol Akses.
  3. Peran yang memegang Setujui Penggajian lama HANYA dilaporkan (tidak dicabut): centang itu tetap dipakai untuk
     persetujuan kenaikan gaji & posting ulang jurnal, tetapi tidak lagi bisa memfinalkan atau membayar gaji.
  4. Peran HR (Ubah Penggajian) yang juga memegang Pencairan HANYA dilaporkan: mereka masih bisa membayar gaji —
     keputusan pemilik (cabut di Kontrol Akses bila pembayaran gaji hanya oleh Keuangan).
Hanya mencetak nama peran, jumlah akun, dan kunci. Bawaan PRATINJAU; tulis dengan --apply (backup DB dulu).

Runbook (VPS):
    docker exec dahost-backend-1 python scripts/migrations/2026_12_02_alur_gaji.py
    docker exec dahost-backend-1 python scripts/migrations/2026_12_02_alur_gaji.py --apply
"""
import argparse
import asyncio
import os
import sys
import uuid
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

MONGO_URL = os.environ.get('MONGO_URL', 'mongodb://localhost:27017')
DB_NAME = os.environ.get('DB_NAME', 'test_database')
PELAKU = {'id': 'migrasi-2026-12-02-alur-gaji', 'name': 'Skrip alur gaji', 'role': 'sistem'}
KUNCI_BAYAR = "mod.fin_pencairan.approve"
KUNCI_CEK = "mod.hr_payroll_check.approve"
KUNCI_SETUJUI_LAMA = "mod.hr_payroll.approve"
KUNCI_UBAH_GAJI = "mod.hr_payroll.edit"
KUNCI_LIHAT_GAJI = "mod.hr_payroll.view"


def usulan_centang(keys: list) -> list:
    """Centang baru untuk satu peran (fungsi murni): peran Keuangan (Pencairan, bukan Ubah Penggajian) mendapat Cek gaji
    + Lihat Penggajian."""
    keys = set(keys or [])
    if KUNCI_BAYAR not in keys or KUNCI_UBAH_GAJI in keys:
        return []
    return sorted({KUNCI_LIHAT_GAJI, KUNCI_CEK} - keys)


async def run(db, apply: bool = False) -> dict:
    from routes.shared import SUPER_ROLES
    print(f"[alur-gaji] {'TULIS' if apply else 'PRATINJAU (tanpa perubahan — tambahkan --apply untuk menulis)'}")
    out = {'peran_berubah': 0, 'centang_baru': 0, 'setujui_lama': [], 'hr_bisa_bayar': []}
    akun = {}
    for u in await db.users.find({'is_active': {'$ne': False}}, {'_id': 0, 'role': 1}).to_list(20000):
        k = str(u.get('role') or '').lower()
        akun[k] = akun.get(k, 0) + 1
    now = datetime.now(timezone.utc)
    for r in await db.roles.find({}, {'_id': 0}).sort('name', 1).to_list(1000):
        nama = str(r.get('name') or '')
        if nama.lower() in SUPER_ROLES:
            continue
        keys = [x['permission_key'] async for x in db.role_permissions.find({'role_id': r['id']}, {'_id': 0})
                if x.get('permission_key')]
        if KUNCI_SETUJUI_LAMA in keys:
            out['setujui_lama'].append(nama)
            print(f"- Peran {nama} ({akun.get(nama.lower(), 0)} akun aktif): Setujui Penggajian tetap ada, tetapi "
                  "tidak lagi bisa memfinalkan atau membayar gaji")
        if KUNCI_UBAH_GAJI in keys and KUNCI_BAYAR in keys:
            out['hr_bisa_bayar'].append(nama)
            print(f"- Peran {nama} ({akun.get(nama.lower(), 0)} akun aktif): memegang Ubah Penggajian DAN Pencairan — "
                  "masih bisa membayar gaji; bukan pemeriksa (keputusan pemilik)")
        baru = usulan_centang(keys)
        if not baru:
            continue
        print(f"- Peran {nama} ({akun.get(nama.lower(), 0)} akun aktif): +{', '.join(baru)} (Cek gaji Accounting)")
        out['peran_berubah'] += 1
        out['centang_baru'] += len(baru)
        if apply:
            await db.role_permissions.insert_many([
                {'id': str(uuid.uuid4()), 'role_id': r['id'], 'permission_key': k, 'created_at': now} for k in baru])
            from routes.rahaza_audit import log_audit
            await log_audit(db, entity_type='role', entity_id=r['id'], action='update',
                            before={'name': nama, 'permissions': sorted(keys)},
                            after={'name': nama, 'permissions': sorted(set(keys) | set(baru))}, user=PELAKU)
    print(f"Ringkas: {out['peran_berubah']} peran · {out['centang_baru']} centang baru · "
          f"{len(out['setujui_lama'])} peran ber-Setujui Penggajian lama · {len(out['hr_bisa_bayar'])} peran HR bisa bayar"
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
