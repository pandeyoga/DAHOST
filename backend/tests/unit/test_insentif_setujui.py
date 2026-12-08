"""Insentif Marketing — setujui (pemilik), jurnal akrual bertanggal akhir bulan Marketing, batal setujui.

Akun (profil posting ``marketing_incentive``): staf Dr 6-1530 Biaya Bonus Target Karyawan Online Shop / Cr 2-1210 Hutang
Bonus Karyawan; kreator Dr 6-1120 Biaya Endorsement / Cr 2-1600 Hutang Jangka Pendek Lainnya. CV Dewi Aditya."""
import asyncio
import os
from datetime import date

import pytest
from fastapi import HTTPException

os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")

from core import batal_setuju as bs  # noqa: E402
from core.insentif_marketing import batch as B  # noqa: E402
from core.insentif_marketing import jurnal as J  # noqa: E402
from routes import rahaza_posting as rp  # noqa: E402
from tests.unit._fake_mongo import FakeDB  # noqa: E402

OWNER = {"id": "u-owner", "name": "Pemilik Uji", "role": "owner"}
SPV = {"id": "u-hitung", "name": "Penghitung Uji", "role": "spv_marketing"}


def run(c):
    return asyncio.run(c)


def _baris(jenis, nominal, **kw):
    r = {"id": f"r-{jenis}-{nominal}", "jenis": jenis, "penerima_jenis": "kreator" if jenis == "kreator" else "staf",
         "penerima_id": "k1" if jenis == "kreator" else "u-a", "nominal": nominal, "koreksi_dari": None}
    r.update(kw)
    return r


@pytest.fixture
def env(monkeypatch):
    db = FakeDB()
    jes, voids = [], []

    async def create_je(db_, je_date, memo, source_module, source_ref, lines, user, **kw):
        jes.append({"date": je_date, "source_module": source_module, "source_ref": source_ref, "lines": lines, **kw})
        return {"ok": True, "je_id": f"je{len(jes)}", "je_number": f"JE-{len(jes)}"}

    async def void_je(db_, source_module, source_ref, user, reason="", entity=None, boleh_balik=True):
        voids.append((source_module, source_ref, entity))
        return {"ok": True, "voided": True}

    async def noop(*a, **k):
        return None

    monkeypatch.setattr(rp, "_create_posted_je", create_je)
    monkeypatch.setattr(rp, "_void_je_by_source", void_je)
    monkeypatch.setattr(bs, "_kabari", noop, raising=False)
    import auth
    monkeypatch.setattr(auth, "log_activity", noop)
    db[B.BATCH].docs = [{"id": "b1", "periode": "2026-11", "nomor": "INS-2026-11", "dari": "2026-11-01",
                         "sampai": "2026-11-30", "status": "draf", "dihitung_oleh": "u-hitung",
                         "baris": [_baris("toko", 2_100_000), _baris("kreator", 10_000)], "total": 2_110_000}]
    return {"db": db, "jes": jes, "voids": voids}


def _ringkas(lines):
    return [(l["account_code"], l["debit"], l["credit"]) for l in lines]


def test_setujui_jurnal_akrual(env):
    db = env["db"]
    b = run(B.setujui(db, "b1", OWNER))
    assert b["status"] == "disetujui" and b["disetujui_oleh"] == "u-owner" and b["je_id"] == "je1"
    je = env["jes"][0]
    assert je["date"] == date(2026, 11, 30) and je["source_module"] == "marketing_incentive"
    assert je["source_ref"] == "insentif:b1" and je["entity"] == "DA"
    assert _ringkas(je["lines"]) == [("6-1530", 2_100_000, 0), ("2-1210", 0, 2_100_000),
                                     ("6-1120", 10_000, 0), ("2-1600", 0, 10_000)]
    assert {r["status_cair"] for r in db[B.BATCH].docs[0]["baris"]} == {"menunggu"}


def test_koreksi_minus_dibalik(env):
    db = env["db"]
    db[B.BATCH].docs[0]["baris"] = [_baris("koreksi", -100_000, koreksi_dari="2026-10")]
    run(B.setujui(db, "b1", OWNER))
    assert _ringkas(env["jes"][0]["lines"]) == [("2-1210", 100_000, 0), ("6-1530", 0, 100_000)]


def test_toko_dan_koreksi_dijumlah(env):
    m = dict(J.DEFAULT_MAPPING)
    lines = J.baris_jurnal({"baris": [_baris("toko", 300_000), _baris("koreksi", -100_000)]}, m)
    assert _ringkas(lines) == [("6-1530", 200_000, 0), ("2-1210", 0, 200_000)]


def test_total_nol_tanpa_jurnal(env):
    db = env["db"]
    db[B.BATCH].docs[0]["baris"] = []
    b = run(B.setujui(db, "b1", OWNER))
    assert b["status"] == "disetujui" and b["je_id"] is None and env["jes"] == []


def test_penghitung_tidak_boleh_menyetujui(env):
    with pytest.raises(HTTPException) as e:
        run(B.setujui(env["db"], "b1", SPV))
    assert e.value.status_code == 403 and env["jes"] == []


def test_peran_super_boleh_menyetujui_hitungannya_sendiri(env):
    db = env["db"]
    db[B.BATCH].docs[0]["dihitung_oleh"] = "u-owner"
    assert run(B.setujui(db, "b1", OWNER))["status"] == "disetujui"


def test_bulan_buku_ditutup_ditolak(env):
    db = env["db"]
    db.rahaza_periods.docs = [{"id": "p1", "period_code": "2026-11", "status": "closed", "entity": "DA"}]
    with pytest.raises(HTTPException) as e:
        run(B.setujui(db, "b1", OWNER))
    assert e.value.status_code == 409 and "ditutup" in e.value.detail and env["jes"] == []
    assert db[B.BATCH].docs[0]["status"] == "draf"


def test_setujui_dua_kali(env):   # Review Focus 4
    db = env["db"]
    run(B.setujui(db, "b1", OWNER))
    with pytest.raises(HTTPException) as e:
        run(B.setujui(db, "b1", OWNER))
    assert e.value.status_code == 409 and len(env["jes"]) == 1


def test_batal_setuju_membalik_jurnal(env):
    db = env["db"]
    run(B.setujui(db, "b1", OWNER))
    run(bs.batalkan(db, "marketing-insentif", "b1", OWNER, "Salah hitung, ulang bulan ini"))
    doc = db[B.BATCH].docs[0]
    assert doc["status"] == "draf" and not doc.get("je_id")
    assert env["voids"] == [("marketing_incentive", "insentif:b1", "DA")]
    assert all("status_cair" not in r for r in doc["baris"])


def test_batal_ditolak_bila_sudah_cair(env):
    db = env["db"]
    run(B.setujui(db, "b1", OWNER))
    db[B.BATCH].docs[0]["baris"][0]["status_cair"] = "cair"
    with pytest.raises(HTTPException) as e:
        run(bs.batalkan(db, "marketing-insentif", "b1", OWNER, "Salah hitung, ulang bulan ini"))
    assert e.value.status_code == 409 and env["voids"] == []


def test_batal_ditolak_bila_koreksinya_sudah_disetujui(env):
    db = env["db"]
    run(B.setujui(db, "b1", OWNER))
    db[B.BATCH].docs.append({"id": "b2", "periode": "2026-12", "status": "disetujui",
                             "baris": [_baris("koreksi", -50_000, koreksi_dari="2026-11")]})
    with pytest.raises(HTTPException) as e:
        run(bs.batalkan(db, "marketing-insentif", "b1", OWNER, "Salah hitung, ulang bulan ini"))
    assert e.value.status_code == 409


# ── 7 Des 2026 (pencairan): setelan "tahan sampai dilepas" — umum atau per skema ──
def test_setelan_tahan_umum_baris_ditahan(env):
    db = env["db"]
    db.marketing_settings.docs = [{"id": "pencairan", "nilai": {"tahan_sampai_dilepas": True}}]
    run(B.setujui(db, "b1", OWNER))
    assert {r["status_cair"] for r in db[B.BATCH].docs[0]["baris"]} == {"ditahan"}


def test_setelan_tahan_per_skema(env):
    db = env["db"]
    doc = db[B.BATCH].docs[0]
    doc["baris"][0]["skema_id"] = "s1"
    doc["skema_snap"] = {"s1": {"pencairan": {"tahan_sampai_dilepas": True}}}
    run(B.setujui(db, "b1", OWNER))
    assert [r["status_cair"] for r in db[B.BATCH].docs[0]["baris"]] == ["ditahan", "menunggu"]


# ── tinjauan akhir (7 Des) ──
def test_batal_setuju_ditolak_bila_jurnal_gagal_dibatalkan(env, monkeypatch):
    db = env["db"]
    run(B.setujui(db, "b1", OWNER))

    async def gagal(*a, **k):
        return {"ok": False, "error": "periode terkunci"}
    monkeypatch.setattr(rp, "_void_je_by_source", gagal)
    with pytest.raises(HTTPException) as e:
        run(bs.batalkan(db, "marketing-insentif", "b1", OWNER, "Salah hitung, ulang bulan ini"))
    assert e.value.status_code == 409
    doc = db[B.BATCH].docs[0]
    assert doc["status"] == "disetujui" and doc["je_id"] == "je1"
    assert {r["status_cair"] for r in doc["baris"]} == {"menunggu"}


def test_setujui_ditolak_bila_dihitung_ulang_sesudah_dilihat(env):
    db = env["db"]
    db[B.BATCH].docs[0]["versi_hitung"] = "v2"
    with pytest.raises(HTTPException) as e:
        run(B.setujui(db, "b1", OWNER, harap_versi="v1"))
    assert e.value.status_code == 409 and env["jes"] == []
    assert run(B.setujui(db, "b1", OWNER, harap_versi="v2"))["status"] == "disetujui"


def test_setujui_tidak_mereset_baris_yang_sudah_cair(env):
    db = env["db"]
    db[B.BATCH].docs[0]["baris"][0]["status_cair"] = "cair"
    run(B.setujui(db, "b1", OWNER))
    assert [r["status_cair"] for r in db[B.BATCH].docs[0]["baris"]] == ["cair", "menunggu"]
