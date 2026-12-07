"""Jurnal insentif Marketing — profil posting ``marketing_incentive`` (Accounting bisa mengganti akun di Profil Posting).

Akrual saat disetujui, bertanggal AKHIR bulan Marketing, buku CV Dewi Aditya (semua toko marketplace milik DA):
* staf (baris toko + koreksi): Dr 6-1530 Biaya Bonus Target Karyawan Online Shop / Cr 2-1210 Hutang Bonus Karyawan;
* kreator:                     Dr 6-1120 Biaya Endorsement / Cr 2-1600 Hutang Jangka Pendek Lainnya.
Jumlah minus (koreksi lebih besar dari insentif bulan itu) dibalik: Dr hutang / Cr beban.
"""
from __future__ import annotations

from datetime import date

from core.entities import DA

PROFILE = "marketing_incentive"
SUMBER_AKRUAL = "marketing_incentive"
# Akun bawaan profil `marketing_incentive` (dicerminkan di routes/rahaza_posting_profiles.DEFAULT_PROFILES).
DEFAULT_MAPPING = {
    "debit_expense_staf": "6-1530",
    "debit_expense_kreator": "6-1120",
    "credit_payable_staf": "2-1210",
    "credit_payable_kreator": "2-1600",
    "credit_tax_pph21": "2-1301",
}
_KELOMPOK = (("staf", "debit_expense_staf", "credit_payable_staf", "staf"),
             ("kreator", "debit_expense_kreator", "credit_payable_kreator", "kreator"))


async def mapping(db) -> dict:
    from routes.rahaza_posting_profiles import get_mapping
    m = dict(DEFAULT_MAPPING)
    m.update({k: v for k, v in ((await get_mapping(db, PROFILE)) or {}).items() if v})
    return m


def total_per_kelompok(baris: list) -> dict:
    """{'staf': n, 'kreator': n} — baris toko & koreksi = staf."""
    out = {"staf": 0, "kreator": 0}
    for r in baris or []:
        out["kreator" if r.get("penerima_jenis") == "kreator" else "staf"] += int(r.get("nominal") or 0)
    return out


def baris_jurnal(batch: dict, m: dict, keterangan: str = "Insentif Marketing") -> list:
    """Baris jurnal akrual (murni). Kelompok nol tidak dijurnal; minus dibalik."""
    tot = total_per_kelompok(batch.get("baris"))
    lines = []
    for kel, beban, hutang, label in _KELOMPOK:
        n = tot[kel]
        if not n:
            continue
        desc = f"{keterangan} — {label}"
        if n > 0:
            lines += [{"account_code": m[beban], "debit": n, "credit": 0, "description": desc},
                      {"account_code": m[hutang], "debit": 0, "credit": n, "description": desc}]
        else:
            lines += [{"account_code": m[hutang], "debit": -n, "credit": 0, "description": desc + " (koreksi)"},
                      {"account_code": m[beban], "debit": 0, "credit": -n, "description": desc + " (koreksi)"}]
    return lines


def ref_akrual(batch_id: str) -> str:
    return f"insentif:{batch_id}"


async def posting_akrual(db, batch: dict, user: dict, judul: str = "") -> dict:
    """Jurnal akrual satu batch → {ok, je_id, je_number[, error]}. Total nol → tanpa jurnal."""
    from routes import rahaza_posting as rp
    lines = baris_jurnal(batch, await mapping(db), f"Insentif Marketing {judul}".strip())
    if not lines:
        return {"ok": True, "je_id": None, "je_number": None}
    memo = f"Insentif Marketing {judul} ({batch.get('nomor')})".replace("  ", " ")
    return await rp._create_posted_je(db, date.fromisoformat(batch["sampai"]), memo, SUMBER_AKRUAL,
                                      ref_akrual(batch["id"]), lines, user, entity=DA)


async def batal_akrual(db, batch: dict, user: dict, alasan: str) -> dict:
    from routes import rahaza_posting as rp
    return await rp._void_je_by_source(db, SUMBER_AKRUAL, ref_akrual(batch["id"]), user, alasan, entity=DA)
