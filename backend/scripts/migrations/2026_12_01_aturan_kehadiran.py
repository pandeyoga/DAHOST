"""Migrasi 2026-12-01 — Aturan Kehadiran & Potongan Gaji (keputusan owner 30 Nov 2026).

KENAPA: aturan terlambat (`late_penalty`) dan bonus kehadiran (`attendance_bonus`) pindah ke Aturan Kehadiran &
Potongan per kelompok staf (`core.aturan_kehadiran*`). Endpoint lama dihapus; mesin gaji membaca aturan berversi.

Langkah (idempoten, hanya MENAMBAH):
  1. Kelompok Umum mendapat versi pertama (berlaku SEMUA bulan) = konversi setara pengaturan lama.
  2. Komponen bonus kehadiran ditandai `bonus_kehadiran` (dari daftar pengaturan bonus lama; kosong → template yang
     namanya memuat "kehadiran").
  3. Centang baru "Aturan Kehadiran & Potongan Gaji" (Lihat + Ubah) untuk peran yang punya Ubah Penggajian.
Hanya mencetak nama peran, jumlah akun, dan kunci. Bawaan PRATINJAU; tulis dengan --apply (backup DB dulu).

Runbook (VPS):
    docker exec dahost-backend-1 python scripts/migrations/2026_12_01_aturan_kehadiran.py
    docker exec dahost-backend-1 python scripts/migrations/2026_12_01_aturan_kehadiran.py --apply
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
PELAKU = {'id': 'migrasi-2026-12-01-aturan-kehadiran', 'name': 'Skrip aturan kehadiran', 'role': 'sistem'}
KUNCI_BARU = ("mod.hr_payroll_rules.view", "mod.hr_payroll_rules.edit")


def usulan_centang(keys: list) -> list:
    """Centang baru untuk satu peran (fungsi murni): pemegang Ubah Penggajian mendapat Lihat + Ubah aturan."""
    if "mod.hr_payroll.edit" not in set(keys or []):
        return []
    return sorted(set(KUNCI_BARU) - set(keys or []))


async def run(db, apply: bool = False) -> dict:
    from core import aturan_kehadiran as ak
    from core import aturan_kehadiran_simpan as simpan
    from routes.shared import SUPER_ROLES
    print(f"[aturan-kehadiran] {'TULIS' if apply else 'PRATINJAU (tanpa perubahan — tambahkan --apply untuk menulis)'}")
    out = {'versi_umum': 0, 'komponen_bonus': 0, 'peran_berubah': 0, 'centang_baru': 0}

    # 1 · versi pertama kelompok Umum
    ada = await db.rahaza_payroll_rule_sets.find_one({'group_id': simpan.KELOMPOK_UMUM}, {'_id': 0, 'id': 1})
    late = await db.rahaza_payroll_settings.find_one({'key': 'late_penalty'}, {'_id': 0})
    bonus = await db.rahaza_payroll_settings.find_one({'key': 'attendance_bonus'}, {'_id': 0}) or {}
    if not ada:
        aturan = ak.dari_pengaturan_lama(late, bonus or None)
        print(f"- Kelompok Umum: versi pertama (semua bulan) · terlambat: {aturan['telat']['cara']} · "
              f"hari tanpa catatan: {aturan['tanpa_catatan']}")
        out['versi_umum'] = 1
        if apply:
            await simpan.simpan_versi(db, simpan.KELOMPOK_UMUM, aturan, None, PELAKU)

    # 2 · penanda komponen bonus kehadiran
    tpl = await db.da_payroll_allowances.find({}, {'_id': 0}).to_list(1000)
    if not any(t.get('bonus_kehadiran') for t in tpl):
        ids = [i for i in (bonus.get('allowance_ids') or []) if i]
        pilih = [t for t in tpl if (t.get('allowance_id') in ids) if ids] or \
                [t for t in tpl if 'kehadiran' in str(t.get('name') or '').lower()]
        for t in pilih:
            print(f"- Komponen '{t.get('name')}': ditandai bonus kehadiran")
            out['komponen_bonus'] += 1
            if apply:
                await db.da_payroll_allowances.update_one({'allowance_id': t['allowance_id']},
                                                          {'$set': {'bonus_kehadiran': True}})

    # 3 · centang baru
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
        baru = usulan_centang(keys)
        if not baru:
            continue
        print(f"- Peran {nama} ({akun.get(nama.lower(), 0)} akun aktif): +{', '.join(baru)}")
        out['peran_berubah'] += 1
        out['centang_baru'] += len(baru)
        if apply:
            await db.role_permissions.insert_many([
                {'id': str(uuid.uuid4()), 'role_id': r['id'], 'permission_key': k, 'created_at': now} for k in baru])
            from routes.rahaza_audit import log_audit
            await log_audit(db, entity_type='role', entity_id=r['id'], action='update',
                            before={'name': nama, 'permissions': sorted(keys)},
                            after={'name': nama, 'permissions': sorted(set(keys) | set(baru))}, user=PELAKU)
    print(f"Ringkas: versi Umum {out['versi_umum']} · komponen bonus {out['komponen_bonus']} · "
          f"{out['peran_berubah']} peran · {out['centang_baru']} centang baru"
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
