"""Uji unit HERMETIK — tanggal transaksi asli untuk dokumen SDM/kas yang dicatat terlambat (owner 30 Nov 2026, B6a).

Penyelesaian perjalanan dinas · klaim biaya · pertanggungjawaban uang muka (kas kecil). Setiap dokumen membawa
`tanggal_transaksi` (tanggal nota): boleh mundur ke bulan yang belum ditutup, tidak boleh ke masa depan (WIB), jurnal
mengikuti tanggal itu; kosong = hari ini WIB. Pembantu bersama + dokumen gudang ada di `test_tanggal_transaksi_asli.py`.

Jam dibekukan 1 Des 2026 10:00 WIB. Buku DA: Oktober 2026 DITUTUP, November & Desember buka.
Jalankan:  cd backend && python -m pytest tests/unit/test_tanggal_transaksi_sdm.py -q
"""
import asyncio
import os
import sys
from datetime import date, datetime, timezone

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)
os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "uji")

from fastapi import HTTPException  # noqa: E402

from _fake_mongo import FakeDB  # noqa: E402
import routes.employee_expense_claims as eec  # noqa: E402
import routes.employee_travel_settlements as ets  # noqa: E402
import routes.rahaza_petty_cash as pc  # noqa: E402
import routes.rahaza_posting as posting  # noqa: E402
import routes.rahaza_posting_profiles as profiles_mod  # noqa: E402
import utils.waktu as waktu  # noqa: E402

run = asyncio.run
UTC = timezone.utc
FIN = {"id": "u-fin", "role": "staff_keuangan", "name": "Fatimah", "email": "fin@x"}
ACC = {"id": "u-acc", "role": "accounting", "name": "Tutut", "email": "acc@x"}
HARI_INI = date(2026, 12, 1)


def _coa(code, name):
    return {"code": code, "name": name, "is_group": False, "active": True}


@pytest.fixture(autouse=True)
def jam_1des_10wib(monkeypatch):
    t = datetime(2026, 12, 1, 3, 0, tzinfo=UTC)
    monkeypatch.setattr(waktu, "now_utc", lambda: t)
    monkeypatch.setattr(waktu, "now_wib", lambda: t.astimezone(waktu.WIB))


@pytest.fixture
def env(monkeypatch):
    db = FakeDB()
    for code, st in (("2026-10", "closed"), ("2026-11", "open"), ("2026-12", "open")):
        db.rahaza_periods.docs.append({"id": f"p-{code}", "entity": "DA", "period_code": code, "status": st})
    db.rahaza_coa_accounts.docs = [_coa("1-1101", "Kas Kecil"), _coa("1-1201", "Bank BCA"), _coa("1-1610", "Uang Muka"),
                                   _coa("6-2400", "Beban"), _coa("6-3400", "Dinas"), _coa("6-3500", "Klaim")]
    db.rahaza_cash_accounts.docs = [
        {"id": "ca-kk", "code": "1-1101", "name": "Kas Kecil", "gl_account_code": "1-1101", "type": "cash", "active": True},
        {"id": "ca-bca", "code": "1-1201", "name": "Bank BCA", "gl_account_code": "1-1201", "type": "bank", "active": True}]
    db.rahaza_employees.docs = [{"id": "e1", "name": "Budi", "employee_code": "K-01", "active": True}]
    jes = []

    async def fake_je(dbx, je_date, memo, source_module, source_ref, lines_raw, user, **kw):
        assert isinstance(je_date, date)
        if getattr(fake_je, "gagal_bayar", False) and str(source_ref).endswith("#bayar"):
            return {"ok": False, "error": "akun bank tidak aktif"}
        d = round(sum(float(ln.get("debit") or 0) for ln in lines_raw), 2)
        c = round(sum(float(ln.get("credit") or 0) for ln in lines_raw), 2)
        assert d == c, lines_raw                                   # setiap jurnal seimbang
        jes.append({"date": je_date, "source_module": source_module, "source_ref": source_ref,
                    "lines": sorted((ln["account_code"], round(float(ln.get("debit") or 0), 2),
                                     round(float(ln.get("credit") or 0), 2)) for ln in lines_raw)})
        return {"ok": True, "je_id": f"je-{len(jes)}", "je_number": f"JE-{len(jes):04d}"}

    voided = []

    async def fake_void(dbx, source_module, source_ref, user, reason="", **kw):
        voided.append((source_module, source_ref))
        return {"ok": True, "voided": True}
    monkeypatch.setattr(posting, "_void_je_by_source", fake_void)

    async def fake_mapping(dbx, event_type):
        return {"credit_cash_default": "1-1201", "debit_petty_cash": "1-1101", "debit_employee_advance": "1-1610"}

    async def noop(*a, **k):
        return None

    async def none(*a, **k):
        return None
    monkeypatch.setattr(posting, "_create_posted_je", fake_je)
    monkeypatch.setattr(profiles_mod, "get_mapping", fake_mapping)
    monkeypatch.setattr(pc, "_create_posted_je", fake_je)
    monkeypatch.setattr(pc, "_find_existing_je", none)
    monkeypatch.setattr(pc, "get_mapping", fake_mapping)
    for mod in (ets, eec, pc):
        monkeypatch.setattr(mod, "get_db", lambda: db)
        monkeypatch.setattr(mod, "log_activity", noop)
    import core.fin_statements as fs
    import core.doc_number_policy as dnp

    async def cash_codes(db_):
        return {"1-1101", "1-1201"}

    async def nomor(db_, key, **kw):
        return f"NO-{len(db.employee_travel_settlements.docs) + len(db.rahaza_expense_claims.docs) + 1}"
    monkeypatch.setattr(fs, "cash_account_codes", cash_codes)
    monkeypatch.setattr(dnp, "issue_number", nomor)

    class E:
        pass
    e = E()
    e.db, e.jes, e.fake_je, e.voided = db, jes, fake_je, voided
    return e


HUTANG = "2-1600"   # Hutang Jangka Pendek Lainnya — perantara beban (tanggal nota) ↔ uang keluar (tanggal bayar)


def _err(coro):
    with pytest.raises(HTTPException) as e:
        run(coro)
    return e.value


# ══════════════════════════════ 1. Penyelesaian perjalanan dinas ══════════════════════════════
# Beban dinas ikut tanggal nota; selisih yang dibayar/diterima lewat bank ikut tanggal bayar. Beda bulan → dua jurnal:
# (a) tanggal nota: Dr beban / Cr uang muka / Cr hutang (2-1600) · (b) tanggal bayar: Dr hutang / Cr bank.
def _trip(db, paid=0):
    db.employee_travel_requests.docs.append({"id": "t1", "trip_number": "TR-1", "employee_id": "u-acc",
                                             "employee_name": "Tutut", "destination": "Bandung", "status": "completed",
                                             "cash_advance_approved": paid, "cash_advance_paid": paid,
                                             "start_date": "2026-11-20", "end_date": "2026-11-22"})


def _stl(db, **kw):
    db.employee_travel_settlements.docs.append({"id": "s1", "travel_request_id": "t1", "settlement_number": "TS-1",
                                                "trip_number": "TR-1", "status": "approved", "advance_received": 0.0,
                                                "total_actual": 300000.0, "difference": -300000.0,
                                                "settlement_type": "additional", **kw})


def _items():
    return [{"date": "2026-11-21", "category": "Transportasi", "amount": 300000}]


def test_dinas_beda_bulan_beban_tanggal_nota_bank_tanggal_bayar(env):
    _trip(env.db)
    out = run(ets.create_settlement("t1", ets.SettlementCreate(actual_items=_items(), tanggal_transaksi="2026-11-22"),
                                    user=ACC))
    assert out["tanggal_transaksi"] == "2026-11-22"
    env.db.employee_travel_settlements.docs[0]["status"] = "approved"
    run(ets.post_settlement_gl(out["id"], ets.PostPayload(bank_account_id="ca-bca"), user=FIN))
    beban, bayar = env.jes
    assert beban["date"] == date(2026, 11, 22) and beban["source_ref"] == out["settlement_number"]
    assert beban["lines"] == [(HUTANG, 0, 300000.0), ("6-3400", 300000.0, 0)]
    assert bayar["date"] == HARI_INI and bayar["source_ref"] == f"{out['settlement_number']}#bayar"
    assert bayar["lines"] == [("1-1201", 0, 300000.0), (HUTANG, 300000.0, 0)]
    assert {j["source_module"] for j in env.jes} == {"travel_settlement"}
    doc = env.db.employee_travel_settlements.docs[0]
    assert doc["gl_je_number"] == "JE-0001" and doc["gl_je_bayar_number"] == "JE-0002"
    assert doc["tanggal_bayar"] == "2026-12-01"


def test_dinas_kembalian_karyawan_lewat_uang_muka(env):
    _trip(env.db, paid=500000.0)
    _stl(env.db, tanggal_transaksi="2026-11-20", advance_received=500000.0, difference=200000.0,
         settlement_type="return")
    run(ets.post_settlement_gl("s1", ets.PostPayload(bank_account_id="ca-bca"), user=FIN))
    beban, bayar = env.jes
    assert beban["date"] == date(2026, 11, 20) and beban["lines"] == [("1-1610", 0, 300000.0), ("6-3400", 300000.0, 0)]
    assert bayar["date"] == HARI_INI and bayar["lines"] == [("1-1201", 200000.0, 0), ("1-1610", 0, 200000.0)]


def test_dinas_bulan_sama_satu_jurnal_tanggal_bayar(env):
    _stl(env.db, tanggal_transaksi="2026-11-20")
    run(ets.post_settlement_gl("s1", ets.PostPayload(bank_account_id="ca-bca", payment_date="2026-11-30"), user=FIN))
    assert len(env.jes) == 1 and env.jes[0]["date"] == date(2026, 11, 30) and env.jes[0]["source_ref"] == "TS-1"
    assert env.jes[0]["lines"] == [("1-1201", 0, 300000.0), ("6-3400", 300000.0, 0)]


def test_dinas_tanggal_bayar_ditutup_atau_masa_depan_ditolak(env):
    _stl(env.db, tanggal_transaksi="2026-11-20")
    e = _err(ets.post_settlement_gl("s1", ets.PostPayload(bank_account_id="ca-bca", payment_date="2026-10-30"), user=FIN))
    assert e.status_code == 409 and env.jes == []
    e = _err(ets.post_settlement_gl("s1", ets.PostPayload(bank_account_id="ca-bca", payment_date="2026-12-05"), user=FIN))
    assert e.status_code == 400 and env.jes == []


def test_dinas_bayar_gagal_jurnal_beban_dibatalkan(env):
    _stl(env.db, tanggal_transaksi="2026-11-20")
    env.fake_je.gagal_bayar = True
    e = _err(ets.post_settlement_gl("s1", ets.PostPayload(bank_account_id="ca-bca"), user=FIN))
    assert e.status_code == 400 and env.voided == [("travel_settlement", "TS-1")]
    assert env.db.employee_travel_settlements.docs[0]["status"] == "approved"


def test_dinas_keuangan_boleh_mengganti_tanggal_saat_posting(env):
    _stl(env.db, tanggal_transaksi="2026-10-20")         # bulan nota sudah ditutup sebelum Keuangan memposting
    e = _err(ets.post_settlement_gl("s1", ets.PostPayload(bank_account_id="ca-bca"), user=FIN))
    assert e.status_code == 409 and "Oktober 2026" in e.detail and env.jes == []
    run(ets.post_settlement_gl("s1", ets.PostPayload(bank_account_id="ca-bca", tanggal_transaksi="2026-11-02"),
                               user=FIN))
    assert env.jes[0]["date"] == date(2026, 11, 2) and env.jes[1]["date"] == HARI_INI
    assert env.db.employee_travel_settlements.docs[0]["tanggal_transaksi"] == "2026-11-02"


def test_dinas_bulan_ditutup_dan_masa_depan_ditolak_saat_dibuat(env):
    _trip(env.db)
    e = _err(ets.create_settlement("t1", ets.SettlementCreate(actual_items=_items(), tanggal_transaksi="2026-10-31"),
                                   user=ACC))
    assert e.status_code == 409 and env.db.employee_travel_settlements.docs == []
    e = _err(ets.create_settlement("t1", ets.SettlementCreate(actual_items=_items(), tanggal_transaksi="2026-12-02"),
                                   user=ACC))
    assert e.status_code == 400


def test_dinas_bawaan_hari_ini(env):
    _trip(env.db)
    out = run(ets.create_settlement("t1", ets.SettlementCreate(actual_items=_items()), user=ACC))
    assert out["tanggal_transaksi"] == "2026-12-01"
    _stl(env.db, id="s2", settlement_number="TS-2")       # penyelesaian lama tanpa tanggal transaksi
    run(ets.post_settlement_gl("s2", ets.PostPayload(bank_account_id="ca-bca"), user=FIN))
    assert [j["date"] for j in env.jes] == [HARI_INI]


def test_dinas_posting_massal_ikut_tanggal_tiap_dokumen(env):
    _stl(env.db, tanggal_transaksi="2026-11-25")
    _stl(env.db, id="s2", settlement_number="TS-2", tanggal_transaksi="2026-10-25")
    out = run(ets.bulk_post_settlements(ets.BulkPostSettlementRequest(settlement_ids=["s1", "s2"]), user=FIN))
    assert out["success_count"] == 1
    assert [(j["date"], j["source_ref"]) for j in env.jes] == [(date(2026, 11, 25), "TS-1"), (HARI_INI, "TS-1#bayar")]
    gagal = out["results"]["failed"][0]
    assert gagal["id"] == "s2" and "Oktober 2026" in gagal["reason"]


# ══════════════════════════════ 2. Klaim biaya ══════════════════════════════
def _claim(db, **kw):
    db.rahaza_expense_claims.docs.append({"id": "c1", "claim_number": "EC-1", "status": "approved",
                                          "total_amount": 150000.0, "employee_id": "u-acc", "employee_name": "Tutut",
                                          **kw})


def test_klaim_dibuat_dengan_tanggal_nota(env):
    out = run(eec.create_claim(eec.ClaimCreate(title="Bensin", items=[{"date": "2026-11-28", "category": "Transportasi",
                                                                        "amount": 50000}],
                                               tanggal_transaksi="2026-11-28"), user=ACC))
    assert out["tanggal_transaksi"] == "2026-11-28"
    e = _err(eec.create_claim(eec.ClaimCreate(title="Bensin", tanggal_transaksi="2026-10-28"), user=ACC))
    assert e.status_code == 409 and "Oktober 2026" in e.detail
    e = _err(eec.create_claim(eec.ClaimCreate(title="Bensin", tanggal_transaksi="2026-12-09"), user=ACC))
    assert e.status_code == 400


def test_klaim_beda_bulan_beban_tanggal_nota_bank_tanggal_cair(env):
    _claim(env.db, tanggal_transaksi="2026-11-28")
    run(eec.disburse_claim("c1", eec.DisbursePayload(bank_account_id="ca-kk", payment_date="2026-12-01"), user=FIN))
    beban, bayar = env.jes
    assert beban["date"] == date(2026, 11, 28) and beban["source_ref"] == "EC-1"
    assert beban["lines"] == [(HUTANG, 0, 150000.0), ("6-3500", 150000.0, 0)]
    assert bayar["date"] == date(2026, 12, 1) and bayar["source_ref"] == "EC-1#bayar"
    assert bayar["lines"] == [("1-1101", 0, 150000.0), (HUTANG, 150000.0, 0)]
    doc = env.db.rahaza_expense_claims.docs[0]
    assert doc["tanggal_transaksi"] == "2026-11-28" and doc["paid_date"] == "2026-12-01"
    assert doc["gl_je_number"] == "JE-0001" and doc["gl_je_bayar_number"] == "JE-0002"


def test_klaim_bulan_sama_satu_jurnal_tanggal_cair(env):
    _claim(env.db, tanggal_transaksi="2026-11-20")
    run(eec.disburse_claim("c1", eec.DisbursePayload(bank_account_id="ca-kk", payment_date="2026-11-28"), user=FIN))
    assert len(env.jes) == 1 and env.jes[0]["date"] == date(2026, 11, 28) and env.jes[0]["source_ref"] == "EC-1"
    assert env.jes[0]["lines"] == [("1-1101", 0, 150000.0), ("6-3500", 150000.0, 0)]
    assert "gl_je_bayar_id" not in env.db.rahaza_expense_claims.docs[0]


def test_klaim_bayar_gagal_jurnal_beban_dibatalkan_klaim_tetap_disetujui(env):
    _claim(env.db, tanggal_transaksi="2026-11-28")
    env.fake_je.gagal_bayar = True
    e = _err(eec.disburse_claim("c1", eec.DisbursePayload(bank_account_id="ca-kk"), user=FIN))
    assert e.status_code == 400 and "akun bank tidak aktif" in e.detail
    assert env.voided == [("expense_claim", "EC-1")] and env.db.rahaza_expense_claims.docs[0]["status"] == "approved"


def test_klaim_tanggal_cair_ditutup_atau_masa_depan_ditolak(env):
    _claim(env.db, tanggal_transaksi="2026-11-28")
    e = _err(eec.disburse_claim("c1", eec.DisbursePayload(bank_account_id="ca-kk", payment_date="2026-10-31"), user=FIN))
    assert e.status_code == 409 and env.jes == []
    e = _err(eec.disburse_claim("c1", eec.DisbursePayload(bank_account_id="ca-kk", payment_date="2026-12-03"), user=FIN))
    assert e.status_code == 400 and env.jes == []


def test_klaim_bulan_ditutup_ditolak_lalu_keuangan_ganti_tanggal(env):
    _claim(env.db, tanggal_transaksi="2026-10-30")
    e = _err(eec.disburse_claim("c1", eec.DisbursePayload(bank_account_id="ca-kk"), user=FIN))
    assert e.status_code == 409 and "Oktober 2026" in e.detail and env.jes == []
    assert env.db.rahaza_expense_claims.docs[0]["status"] == "approved"
    run(eec.disburse_claim("c1", eec.DisbursePayload(bank_account_id="ca-kk", tanggal_transaksi="2026-11-03"),
                           user=FIN))
    assert [j["date"] for j in env.jes] == [date(2026, 11, 3), HARI_INI]


def test_klaim_masa_depan_ditolak_saat_cair(env):
    _claim(env.db)
    e = _err(eec.disburse_claim("c1", eec.DisbursePayload(bank_account_id="ca-kk", tanggal_transaksi="2026-12-02"),
                                user=FIN))
    assert e.status_code == 400 and env.jes == []


def test_klaim_bawaan_hari_ini_dan_klaim_lama_tetap_tanggal_cair(env):
    out = run(eec.create_claim(eec.ClaimCreate(title="Parkir"), user=ACC))
    assert out["tanggal_transaksi"] == "2026-12-01"
    _claim(env.db)                                         # klaim lama (sebelum fitur): tanpa tanggal transaksi
    run(eec.disburse_claim("c1", eec.DisbursePayload(bank_account_id="ca-kk", payment_date="2026-11-25"), user=FIN))
    assert [j["date"] for j in env.jes] == [date(2026, 11, 25)]


# ══════════════════════════════ 3. Pertanggungjawaban uang muka ══════════════════════════════
# Nota (Dr beban / Cr uang muka) ikut tanggal nota; sisa uang yang kembali (Dr kas / Cr uang muka) ikut tanggal kembali.
def _adv(db):
    db.rahaza_petty_cash_txns.docs.append({
        "id": "a1", "fund_id": None, "txn_type": "advance", "amount": 500.0, "txn_date": "2026-11-10",
        "cash_account_id": "ca-bca", "cash_gl_code": "1-1201", "employee_id": "e1", "employee_name": "Budi",
        "advance_account_code": "1-1610", "settled_amount": 0.0, "open_amount": 500.0, "advance_status": "open",
        "settlements": [], "gl_posted": True, "gl_je_number": "JE-ADV"})


def _settle(**kw):
    return pc.AdvanceSettleIn(items=[pc.SettleItem(account_code="6-2400", amount=380)], returned_amount=120,
                              return_cash_account_id="ca-kk", **kw)


def test_pertanggungjawaban_beda_bulan_nota_dan_uang_kembali(env):
    _adv(env.db)
    out = run(pc.settle_advance("a1", _settle(tanggal_transaksi="2026-11-29"), ACC))
    stl = out["settlement"]
    assert stl["tanggal_transaksi"] == "2026-11-29" and stl["txn_date"] == "2026-11-29"
    assert stl["tanggal_kembali"] == "2026-12-01"
    nota, kembali = env.jes
    assert nota["date"] == date(2026, 11, 29) and nota["lines"] == [("1-1610", 0, 380.0), ("6-2400", 380.0, 0)]
    assert kembali["date"] == HARI_INI and kembali["source_ref"] == f"pctxn:{stl['id']}#bayar"
    assert kembali["lines"] == [("1-1101", 120.0, 0), ("1-1610", 0, 120.0)]
    fresh = next(t for t in env.db.rahaza_petty_cash_txns.docs if t["id"] == stl["id"])
    assert fresh["gl_je_number"] == "JE-0001" and fresh["gl_je_bayar_number"] == "JE-0002"


def test_pertanggungjawaban_bulan_sama_satu_jurnal_tanggal_kembali(env):
    _adv(env.db)
    run(pc.settle_advance("a1", _settle(tanggal_transaksi="2026-11-28", tanggal_kembali="2026-11-30"), ACC))
    assert len(env.jes) == 1 and env.jes[0]["date"] == date(2026, 11, 30)
    assert env.jes[0]["lines"] == [("1-1101", 120.0, 0), ("1-1610", 0, 500.0), ("6-2400", 380.0, 0)]


def test_pertanggungjawaban_tanpa_uang_kembali_satu_jurnal_tanggal_nota(env):
    _adv(env.db)
    run(pc.settle_advance("a1", pc.AdvanceSettleIn(items=[pc.SettleItem(account_code="6-2400", amount=380)],
                                                   tanggal_transaksi="2026-11-27"), ACC))
    assert [j["date"] for j in env.jes] == [date(2026, 11, 27)]


def test_pertanggungjawaban_posting_ulang_hanya_melengkapi_bagian_yang_belum(env, monkeypatch):
    txn = {"id": "st1", "txn_type": "advance_settlement", "amount": 500.0, "txn_date": "2026-11-29",
           "tanggal_transaksi": "2026-11-29", "tanggal_kembali": "2026-12-01", "advance_ref": "JE-ADV",
           "advance_account_code": "1-1610", "cash_gl_code": "1-1101", "employee_name": "Budi", "returned_amount": 120,
           "items": [{"account_code": "6-2400", "amount": 380}]}
    env.db.rahaza_petty_cash_txns.docs.append(dict(txn))

    async def sudah_ada(db_, mod, ref, **kw):           # jurnal nota sudah ada, bagian uang kembali belum
        return {"id": "je-lama", "je_number": "JE-LAMA"} if ref == "pctxn:st1" else None
    monkeypatch.setattr(pc, "_find_existing_je", sudah_ada)
    res = run(pc._post_petty_cash_txn(env.db, txn, ACC))
    assert res["ok"] and [j["source_ref"] for j in env.jes] == ["pctxn:st1#bayar"]
    fresh = env.db.rahaza_petty_cash_txns.docs[0]
    assert fresh["gl_je_number"] == "JE-LAMA" and fresh["gl_je_bayar_number"] == "JE-0001" and fresh["gl_posted"]


def test_pertanggungjawaban_bulan_ditutup_ditolak_uang_muka_utuh(env):
    _adv(env.db)
    e = _err(pc.settle_advance("a1", _settle(tanggal_transaksi="2026-10-29"), ACC))
    assert e.status_code == 409 and "Oktober 2026" in e.detail and env.jes == []
    adv = env.db.rahaza_petty_cash_txns.docs[0]
    assert adv["open_amount"] == 500.0 and len(env.db.rahaza_petty_cash_txns.docs) == 1
    e = _err(pc.settle_advance("a1", _settle(settle_date="2026-10-29"), ACC))     # isian lama `settle_date` juga
    assert e.status_code == 409
    e = _err(pc.settle_advance("a1", _settle(tanggal_kembali="2026-10-29"), ACC))  # tanggal uang kembali juga
    assert e.status_code == 409 and env.db.rahaza_petty_cash_txns.docs[0]["open_amount"] == 500.0


def test_pertanggungjawaban_masa_depan_ditolak(env):
    _adv(env.db)
    e = _err(pc.settle_advance("a1", _settle(tanggal_transaksi="2026-12-03"), ACC))
    assert e.status_code == 400 and env.db.rahaza_petty_cash_txns.docs[0]["open_amount"] == 500.0


def test_pertanggungjawaban_bawaan_hari_ini(env):
    _adv(env.db)
    out = run(pc.settle_advance("a1", _settle(), ACC))
    assert out["settlement"]["tanggal_transaksi"] == "2026-12-01" and [j["date"] for j in env.jes] == [HARI_INI]
