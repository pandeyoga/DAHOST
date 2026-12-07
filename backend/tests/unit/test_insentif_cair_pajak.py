"""Pencairan insentif Marketing oleh Keuangan + PPh 21 (keputusan pengguna 7 Des 2026; aturan PPh di rancangan):
* ``potong_saat_cair`` — perkiraan TER(gaji pokok + insentif) − TER(gaji pokok); gaji bulan pajak menghitung akhir;
* ``masuk_gaji``       — dicairkan penuh; proses gaji bulan pajak memasukkan insentif ke dasar PPh 21;
* ``luar_erp``         — dicairkan bruto tanpa pajak (kreator).
Jurnal: Dr hutang insentif / Cr bank (neto) / Cr 2-1301 Hutang PPh 21."""
import asyncio
import os
from datetime import date

import pytest
from fastapi import HTTPException

os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")

from core.insentif_marketing import batch as B  # noqa: E402
from core.insentif_marketing import pajak as Pj  # noqa: E402
from core.insentif_marketing import pencairan as P  # noqa: E402
from routes import rahaza_payroll_shared as shared  # noqa: E402
from routes import rahaza_posting as rp  # noqa: E402
from tests.unit._fake_mongo import FakeDB  # noqa: E402

FIN = {"id": "u-fin", "name": "Keuangan Uji", "role": "finance"}
TGL = "2026-12-07"


def run(c):
    return asyncio.run(c)


def _baris(nominal, mode="potong_saat_cair", penerima="u-a", jenis="toko", status="menunggu"):
    return {"id": f"r-{penerima}-{nominal}-{mode}", "jenis": jenis, "skema_id": "s1", "penerima_id": penerima,
            "penerima_nama": "Staf A" if penerima == "u-a" else "Kreator Uji",
            "penerima_jenis": "kreator" if jenis == "kreator" else "staf", "employee_id": None,
            "nominal": nominal, "pph21_mode": mode, "status_cair": status}


@pytest.fixture
def env(monkeypatch):
    db = FakeDB()
    jes, voids = [], []

    async def create_je(db_, je_date, memo, source_module, source_ref, lines, user, **kw):
        jes.append({"date": je_date, "source_module": source_module, "source_ref": source_ref, "lines": lines, **kw})
        return {"ok": True, "je_id": f"je{len(jes)}", "je_number": f"JE-{len(jes)}"}

    async def void_je(db_, source_module, source_ref, user, reason="", entity=None, boleh_balik=True):
        voids.append((source_module, source_ref))
        return {"ok": True, "voided": True}

    async def rekening(db_, *, cash_account_id=None, gl_code=None, default_code=None, purpose=""):
        return {"gl_code": "1-1201", "name": "Bank Uji", "cash_account_id": cash_account_id}

    monkeypatch.setattr(rp, "_create_posted_je", create_je)
    monkeypatch.setattr(rp, "_void_je_by_source", void_je)
    monkeypatch.setattr(shared, "resolve_payment_account", rekening)
    db.users.docs = [{"id": "u-a", "name": "Staf A", "employee_id": "e-a"}]
    db.rahaza_employees.docs = [{"id": "e-a", "name": "Staf A", "tax_ptkp": "TK/0", "ktp_number": "3201234567890123"}]
    db.rahaza_payroll_profiles.docs = [{"id": "pp1", "employee_id": "e-a", "active": True, "pay_scheme": "monthly",
                                        "base_rate": 5_000_000}]
    db[B.BATCH].docs = [{"id": "b1", "periode": "2026-11", "status": "disetujui", "skema_snap": {"s1": {"pencairan": {}}},
                         "baris": [_baris(1_000_000)]}]
    return {"db": db, "jes": jes, "voids": voids}


def _ringkas(lines):
    return [(l["account_code"], l["debit"], l["credit"]) for l in lines]


def test_perkiraan_pph21_ter(env):
    # TER A: 5.000.000 → 0%; 6.000.000 → 0,75% = 45.000
    r = run(Pj.perkiraan_pph21(env["db"], "e-a", 1_000_000))
    assert r["pph21"] == 45_000 and r["dasar"] == 5_000_000


def test_cair_potong_saat_cair(env):
    db = env["db"]
    p = run(P.cairkan(db, "u-a", tanggal=TGL, cash_account_id="c1", user=FIN))
    assert (p["bruto"], p["pph21"], p["neto"], p["bulan_pajak"]) == (1_000_000, 45_000, 955_000, "2026-12")
    je = env["jes"][0]
    assert je["source_module"] == "marketing_incentive_payment" and je["date"] == date(2026, 12, 7)
    assert _ringkas(je["lines"]) == [("2-1210", 1_000_000, 0), ("1-1201", 0, 955_000), ("2-1301", 0, 45_000)]
    assert db[B.BATCH].docs[0]["baris"][0]["status_cair"] == "cair"
    assert db[B.BATCH].docs[0]["baris"][0]["payout_id"] == p["id"]


def test_cair_dua_kali(env):   # Review Focus 4
    db = env["db"]
    run(P.cairkan(db, "u-a", tanggal=TGL, cash_account_id="c1", user=FIN))
    with pytest.raises(HTTPException) as e:
        run(P.cairkan(db, "u-a", tanggal=TGL, cash_account_id="c1", user=FIN))
    assert e.value.status_code == 409 and len(env["jes"]) == 1


def test_belum_terhubung_karyawan(env):   # Review Focus 5
    db = env["db"]
    db.users.docs[0].pop("employee_id")
    with pytest.raises(HTTPException) as e:
        run(P.cairkan(db, "u-a", tanggal=TGL, cash_account_id="c1", user=FIN))
    assert e.value.status_code == 409 and "data karyawan" in e.value.detail and env["jes"] == []


def test_bulan_buku_ditutup(env):
    db = env["db"]
    db.rahaza_periods.docs = [{"id": "p1", "period_code": "2026-12", "status": "closed", "entity": "DA"}]
    with pytest.raises(HTTPException) as e:
        run(P.cairkan(db, "u-a", tanggal=TGL, cash_account_id="c1", user=FIN))
    assert e.value.status_code == 409 and env["jes"] == []


def test_minus_tidak_bisa_dicairkan(env):
    db = env["db"]
    db[B.BATCH].docs[0]["baris"] = [_baris(-100_000)]
    with pytest.raises(HTTPException) as e:
        run(P.cairkan(db, "u-a", tanggal=TGL, cash_account_id="c1", user=FIN))
    assert e.value.status_code == 409


def test_kreator_di_luar_erp(env):
    db = env["db"]
    db[B.BATCH].docs[0]["baris"] = [_baris(10_000, mode="luar_erp", penerima="k1", jenis="kreator")]
    p = run(P.cairkan(db, "k1", tanggal=TGL, cash_account_id="c1", user=FIN))
    assert (p["pph21"], p["bulan_pajak"]) == (0, None)
    assert _ringkas(env["jes"][0]["lines"]) == [("2-1600", 10_000, 0), ("1-1201", 0, 10_000)]


def test_masuk_gaji_figs_bulan_pajak(env):
    db = env["db"]
    db[B.BATCH].docs[0]["baris"] = [_baris(1_000_000, mode="masuk_gaji")]
    p = run(P.cairkan(db, "u-a", tanggal=TGL, cash_account_id="c1", user=FIN))
    assert p["pph21"] == 0 and p["neto"] == 1_000_000
    figs = run(Pj.figs_insentif(db, "e-a", "2026"))
    assert [(f["tax_month"], f["taxable"], f["pph21"], f["bpjs_base"]) for f in figs] == [("2026-12", 1_000_000, 0, 0)]
    assert run(Pj.figs_insentif(db, "e-a", "2027")) == []


def test_pph21_gaji_memasukkan_insentif():
    """Slip gaji bulan pajak: TER atas (gaji + insentif) dikurangi PPh yang sudah dipotong saat cair."""
    from routes.rahaza_payroll_tax import default_pph21_config
    cfg = default_pph21_config()
    emp = {"tax_ptkp": "TK/0", "ktp_number": "3201234567890123"}
    fig = {"tax_month": "2026-11", "taxable": 1_000_000.0, "bpjs_base": 0.0, "pph21": 0.0, "kes": 0.0, "jht": 0.0,
           "jp": 0.0, "er": {"kes": 0, "jht": 0, "jp": 0, "jkk": 0, "jkm": 0}}
    kw = dict(pph_cfg=cfg, tax_month="2026-11", taxable=5_000_000, jht_jp_this=0, emp=emp, scheme="monthly",
              pt=date(2026, 11, 25), end=None)
    assert shared.pph21_line(figs=[fig], **kw)["amount"] == 45_000                       # masuk gaji
    assert shared.pph21_line(figs=[{**fig, "pph21": 45_000.0}], **kw)["amount"] == 0     # sudah dipotong saat cair


def test_riwayat_pajak_gaji_memuat_insentif(env):
    db = env["db"]
    db[B.BATCH].docs[0]["baris"] = [_baris(1_000_000, mode="masuk_gaji")]
    run(P.cairkan(db, "u-a", tanggal=TGL, cash_account_id="c1", user=FIN))
    figs = run(shared.angka_pajak_tahun(db, "e-a", "2026", run_id=None))
    assert any(f.get("sumber") == "insentif_marketing" and f["taxable"] == 1_000_000 for f in figs)


def test_bulan_pajak_geser_bila_gaji_sudah_lewat_draf(env):
    db = env["db"]
    db.rahaza_payroll_runs.docs = [{"id": "run1", "period_to": "2026-12-25", "status": "finalized"}]
    assert run(Pj.bulan_pajak(db, date(2026, 12, 7))) == ("2027-01", None)
    db.rahaza_payroll_runs.docs = [{"id": "run2", "period_to": "2026-12-25", "status": "draft", "warnings": []}]
    assert run(Pj.bulan_pajak(db, date(2026, 12, 7))) == ("2026-12", "run2")


def test_run_draf_mendapat_peringatan(env):
    db = env["db"]
    db.rahaza_payroll_runs.docs = [{"id": "run2", "period_to": "2026-12-25", "status": "draft", "warnings": []}]
    run(P.cairkan(db, "u-a", tanggal=TGL, cash_account_id="c1", user=FIN))
    w = db.rahaza_payroll_runs.docs[0]["warnings"]
    assert [x["type"] for x in w] == ["insentif_baru"] and w[0]["employee_name"] == "Staf A"
    assert "insentif_baru" in shared.LABEL_PERINGATAN


def test_batal_cair(env):
    db = env["db"]
    p = run(P.cairkan(db, "u-a", tanggal=TGL, cash_account_id="c1", user=FIN))
    run(P.batal_cair(db, p["id"], FIN, "Salah rekening tujuan"))
    assert env["voids"] == [("marketing_incentive_payment", f"insentifcair:{p['id']}")]
    assert db[B.BATCH].docs[0]["baris"][0]["status_cair"] == "menunggu"
    assert "payout_id" not in db[B.BATCH].docs[0]["baris"][0]
    assert db[P.PAYOUT].docs[0]["status"] == "batal"


def test_batal_cair_ditolak_bila_gaji_sudah_diajukan(env):
    db = env["db"]
    p = run(P.cairkan(db, "u-a", tanggal=TGL, cash_account_id="c1", user=FIN))
    db.rahaza_payroll_runs.docs = [{"id": "run3", "period_to": "2026-12-25", "status": "submitted"}]
    with pytest.raises(HTTPException) as e:
        run(P.batal_cair(db, p["id"], FIN, "Salah rekening tujuan"))
    assert e.value.status_code == 409 and env["voids"] == []


def test_lepas_tahan(env):
    db = env["db"]
    db[B.BATCH].docs[0]["baris"] = [_baris(1_000_000, status="ditahan"), _baris(5_000, mode="masuk_gaji", status="ditahan")]
    n = run(P.lepas_tahan(db, "b1", [db[B.BATCH].docs[0]["baris"][0]["id"]], FIN))
    assert n == 1
    assert [r["status_cair"] for r in db[B.BATCH].docs[0]["baris"]] == ["menunggu", "ditahan"]


# ── tinjauan akhir (7 Des) ──
def test_cair_bersamaan_tidak_membayar_dua_kali(env, monkeypatch):
    """Dua permintaan cair untuk orang yang sama berjalan bersamaan: satu berhasil, satu 409, baris tetap 'cair'."""
    db = env["db"]
    asli = P.setelan_pencairan

    async def setelan_lambat(db_):
        await asyncio.sleep(0)            # titik giliran: keduanya sudah membaca baris "menunggu"
        return await asli(db_)
    monkeypatch.setattr(P, "setelan_pencairan", setelan_lambat)

    async def dua():
        return await asyncio.gather(*(P.cairkan(db, "u-a", tanggal=TGL, cash_account_id="c1", user=FIN) for _ in range(2)),
                                    return_exceptions=True)
    hasil = run(dua())
    ok = [h for h in hasil if isinstance(h, dict)]
    gagal = [h for h in hasil if isinstance(h, HTTPException)]
    assert len(ok) == 1 and len(gagal) == 1 and gagal[0].status_code == 409
    assert len(env["jes"]) == 1 and len(db[P.PAYOUT].docs) == 1
    baris = db[B.BATCH].docs[0]["baris"][0]
    assert baris["status_cair"] == "cair" and baris["payout_id"] == ok[0]["id"]


def test_cair_harus_sama_dengan_yang_dilihat(env):
    db = env["db"]
    rid = db[B.BATCH].docs[0]["baris"][0]["id"]
    with pytest.raises(HTTPException) as e:
        run(P.cairkan(db, "u-a", tanggal=TGL, cash_account_id="c1", user=FIN, harap_bruto=900_000, harap_baris_ids=[rid]))
    assert e.value.status_code == 409 and env["jes"] == []
    p = run(P.cairkan(db, "u-a", tanggal=TGL, cash_account_id="c1", user=FIN, harap_bruto=1_000_000, harap_baris_ids=[rid]))
    assert p["bruto"] == 1_000_000


def test_perkiraan_pph_dan_neto_sebelum_cair(env):
    db = env["db"]
    rows = P.ringkas_penerima(db[B.BATCH].docs, dict(P.PENCAIRAN_BAWAAN), date(2026, 12, 7))
    rows = run(P.lengkapi_perkiraan(db, rows))
    assert (rows[0]["pph21_perkiraan"], rows[0]["neto_perkiraan"]) == (45_000, 955_000)


def test_label_pph_slip_menyebut_insentif():
    fig = {"tax_month": "2026-11", "taxable": 1_000_000.0, "sumber": "insentif_marketing"}
    lain = {"tax_month": "2026-10", "taxable": 2_000_000.0, "sumber": "insentif_marketing"}
    assert shared.insentif_bulan_pajak([fig, lain], "2026-11") == 1_000_000
    assert shared.label_pph21_insentif("PPh21 TER A (0,75%) — TK/0", [fig, lain], "2026-11") == (
        "PPh21 TER A (0,75%) — TK/0 · termasuk insentif Marketing dibayar terpisah Rp1.000.000")
    assert shared.label_pph21_insentif("PPh21 TER A", [lain], "2026-11") == "PPh21 TER A"
