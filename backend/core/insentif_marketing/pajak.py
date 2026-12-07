"""PPh 21 insentif Marketing (keputusan pengguna 7 Des 2026 + keputusan pembangun di rancangan).

* ``masuk_gaji``       — cair penuh; insentif masuk dasar PPh 21 slip gaji BULAN PAJAK-nya (lewat ``figs_insentif``).
* ``potong_saat_cair`` — saat cair dipotong PERKIRAAN: TER(gaji pokok profil + insentif) − TER(gaji pokok); slip gaji
  bulan pajak menghitung PPh akhir atas (gaji + insentif) dan mengurangkan yang sudah dipotong. Kelebihan potong
  dikembalikan perhitungan setahun (Desember / bulan terakhir bekerja) yang sudah ada.
* ``luar_erp``         — tanpa hitung pajak (kreator bukan pegawai; Accounting mengurus manual).
Bulan pajak = bulan gaji yang memuat tanggal cair (periode gaji 26–25, ``core.workdays``); bila run gaji bulan itu sudah
lewat draf → bulan gaji berikutnya.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

PAYOUT = "marketing_incentive_payouts"
MODE_KENA_GAJI = ("masuk_gaji", "potong_saat_cair")


def _geser(ym: str, n: int = 1) -> str:
    i = int(ym[:4]) * 12 + int(ym[5:7]) - 1 + n
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


async def _run_bulan(db, bulan: str) -> list:
    return await db.rahaza_payroll_runs.find(
        {"status": {"$ne": "cancelled"}, "period_to": {"$regex": f"^{bulan}"}},
        {"_id": 0, "id": 1, "status": 1}).to_list(50)


async def bulan_pajak(db, tanggal: date) -> tuple:
    """(bulan pajak 'YYYY-MM', id run gaji DRAF bulan itu bila ada)."""
    from core.workdays import bulan_gaji_dari, hari_cutoff
    bulan = bulan_gaji_dari(tanggal, await hari_cutoff(db))
    for _ in range(12):
        runs = await _run_bulan(db, bulan)
        if any(r.get("status") != "draft" for r in runs):
            bulan = _geser(bulan)
            continue
        return bulan, (runs[0]["id"] if runs else None)
    return bulan, None


async def run_bulan_sudah_lewat_draf(db, bulan: str) -> bool:
    return any(r.get("status") != "draft" for r in await _run_bulan(db, bulan))


async def perkiraan_pph21(db, employee_id: str, bruto: float) -> dict:
    """Perkiraan PPh 21 dipotong saat cair → {pph21, dasar (gaji pokok bulanan), tarif}."""
    from routes.rahaza_payroll_settings import get_pph21_settings
    from routes.rahaza_payroll_tax import has_tax_id, pph21_ter_month
    cfg = await get_pph21_settings(db)
    if not cfg.get("enabled") or bruto <= 0:
        return {"pph21": 0, "dasar": 0, "tarif": 0.0}
    emp = await db.rahaza_employees.find_one({"id": employee_id}, {"_id": 0}) or {}
    prof = await db.rahaza_payroll_profiles.find_one(
        {"employee_id": employee_id, "active": True, "pay_scheme": "monthly"}, {"_id": 0, "base_rate": 1}) or {}
    dasar = float(prof.get("base_rate") or 0)
    ptkp = (emp.get("tax_ptkp") or "TK/0").upper()
    tanpa_id = not has_tax_id(emp)
    dengan = pph21_ter_month(dasar + bruto, ptkp, cfg, no_tax_id=tanpa_id)
    tanpa = pph21_ter_month(dasar, ptkp, cfg, no_tax_id=tanpa_id)
    return {"pph21": int(max(0, dengan["tax"] - tanpa["tax"])), "dasar": int(round(dasar)), "tarif": dengan["rate"]}


async def figs_insentif(db, employee_id: str, tahun: str) -> list:
    """Angka pajak insentif yang sudah cair (bentuk = ``_slip_tax_figures`` slip gaji) untuk riwayat PPh 21 tahun itu."""
    if not employee_id:
        return []
    out = []
    async for p in db[PAYOUT].find({"employee_id": employee_id, "status": "cair"}, {"_id": 0}):
        pj = p.get("pajak") or {}
        bulan = p.get("bulan_pajak") or ""
        if not bulan.startswith(str(tahun)) or float(pj.get("taxable") or 0) <= 0:
            continue
        out.append({"tax_month": bulan, "taxable": float(pj["taxable"]), "bpjs_base": 0.0,
                    "pph21": float(pj.get("pph21") or 0), "kes": 0.0, "jht": 0.0, "jp": 0.0,
                    "er": {"kes": 0.0, "jht": 0.0, "jp": 0.0, "jkk": 0.0, "jkm": 0.0},
                    "sumber": "insentif_marketing", "payout_id": p.get("id")})
    return out
