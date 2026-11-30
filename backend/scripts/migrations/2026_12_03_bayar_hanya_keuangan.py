"""Migrasi 2026-12-03 — gaji (dan uang keluar lain) hanya dibayar Keuangan (keputusan owner 30 Nov 2026: "Finance only pays").

KENAPA: data server 30 Nov — peran HR Generalist & hr_manager memegang Penggajian › Ubah (mengajukan gaji) DAN
Keuangan › Pembayaran & Pencairan Uang › Setujui, sehingga HR bisa membayar gaji yang diajukannya sendiri. Pemisahan
tugas K25: centang modul SDM tidak membuka pembayaran.

Langkah (idempoten, hanya MENCABUT satu centang):
  - Peran non-super yang memegang Ubah Penggajian DAN Pencairan → centang Pencairan dicabut. Ikut tertutup untuk peran
    itu: bayar/batal bayar gaji, BPJS, PPh 21, pencairan kasbon, klaim biaya, pinjaman karyawan, uang muka perjalanan,
    tagihan pemasok/CMT. Pengajuan gaji (Ubah Penggajian) tetap.
  - Akun yang perannya kena aturan di atas dan memegang Pencairan sebagai izin tambahan per orang → ikut dicabut.
  - Peran Keuangan (tanpa Ubah Penggajian) dan peran super tidak disentuh. Pemilik bisa mencentang ulang di Kontrol Akses.
Hanya mencetak nama peran, jumlah akun, dan kunci. Bawaan PRATINJAU; tulis dengan --apply (backup DB dulu).

Runbook (VPS):
    docker exec dahost-backend-1 python scripts/migrations/2026_12_03_bayar_hanya_keuangan.py
    docker exec dahost-backend-1 python scripts/migrations/2026_12_03_bayar_hanya_keuangan.py --apply
"""
import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

MONGO_URL = os.environ.get('MONGO_URL', 'mongodb://localhost:27017')
DB_NAME = os.environ.get('DB_NAME', 'test_database')
PELAKU = {'id': 'migrasi-2026-12-03-bayar-keuangan', 'name': 'Skrip bayar hanya Keuangan', 'role': 'sistem'}
KUNCI_BAYAR = "mod.fin_pencairan.approve"
KUNCI_UBAH_GAJI = "mod.hr_payroll.edit"


async def run(db, apply: bool = False) -> dict:
    from routes.shared import SUPER_ROLES
    print(f"[bayar-keuangan] {'TULIS' if apply else 'PRATINJAU (tanpa perubahan — tambahkan --apply untuk menulis)'}")
    out = {'peran_dicabut': [], 'akun_dicabut': 0}
    users = await db.users.find({}, {'_id': 0, 'id': 1, 'role': 1, 'is_active': 1, 'extra_permissions': 1}).to_list(20000)
    for r in await db.roles.find({}, {'_id': 0}).sort('name', 1).to_list(1000):
        nama = str(r.get('name') or '')
        if nama.lower() in SUPER_ROLES:
            continue
        keys = [x['permission_key'] async for x in db.role_permissions.find({'role_id': r['id']}, {'_id': 0})
                if x.get('permission_key')]
        anggota = [u for u in users if str(u.get('role') or '').lower() == nama.lower()]
        if not (KUNCI_UBAH_GAJI in keys and (KUNCI_BAYAR in keys
                                              or any(KUNCI_BAYAR in (u.get('extra_permissions') or []) for u in anggota))):
            continue
        aktif = sum(1 for u in anggota if u.get('is_active') is not False)
        tambahan = [u for u in anggota if KUNCI_BAYAR in (u.get('extra_permissions') or [])]
        if KUNCI_BAYAR in keys:
            out['peran_dicabut'].append(nama)
            print(f"- Peran {nama} ({aktif} akun aktif): -{KUNCI_BAYAR} (tetap Ubah Penggajian = mengajukan gaji)")
        if tambahan:
            print(f"- Peran {nama}: {len(tambahan)} akun memegang Pencairan sebagai izin tambahan → ikut dicabut")
        out['akun_dicabut'] += len(tambahan)
        if not apply:
            continue
        if KUNCI_BAYAR in keys:
            await db.role_permissions.delete_many({'role_id': r['id'], 'permission_key': KUNCI_BAYAR})
            from routes.rahaza_audit import log_audit
            await log_audit(db, entity_type='role', entity_id=r['id'], action='update',
                            before={'name': nama, 'permissions': sorted(keys)},
                            after={'name': nama, 'permissions': sorted(set(keys) - {KUNCI_BAYAR})}, user=PELAKU)
        for u in tambahan:
            sisa = [p for p in (u.get('extra_permissions') or []) if p != KUNCI_BAYAR]
            await db.users.update_one({'id': u['id']}, {'$set': {'extra_permissions': sisa}})
    print(f"Ringkas: {len(out['peran_dicabut'])} peran · {out['akun_dicabut']} akun izin tambahan"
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
