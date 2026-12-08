"""Pencairan insentif Marketing — setelan (tanggal cair, frekuensi, minimum, tahan), jatuh tempo, ringkasan per penerima
(keputusan pengguna 7 Des 2026: pencairan terpisah dari gaji, semuanya bisa diatur; minus tidak pernah dari gaji)."""
import asyncio
import os
from datetime import date

import pytest

os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")

from core.insentif_marketing import pencairan as P  # noqa: E402

UMUM = dict(P.PENCAIRAN_BAWAAN)


def run(c):
    return asyncio.run(c)


def _batch(periode, *baris, snap=None):
    return {"id": f"b-{periode}", "periode": periode, "status": "disetujui", "skema_snap": snap or {},
            "baris": [dict(b) for b in baris]}


def _b(nominal, penerima="u-a", status="menunggu", jenis="toko", skema="s1", **kw):
    return {"id": f"r-{penerima}-{nominal}-{jenis}", "jenis": jenis, "skema_id": skema, "penerima_id": penerima,
            "penerima_nama": "Staf A" if penerima == "u-a" else penerima,
            "penerima_jenis": "kreator" if jenis == "kreator" else "staf", "employee_id": "e-a",
            "nominal": nominal, "pph21_mode": "masuk_gaji", "status_cair": status, **kw}


def test_jatuh_tempo_bulanan():
    assert P.jatuh_tempo("2026-11", UMUM) == date(2026, 12, 5)
    assert P.jatuh_tempo("2026-12", UMUM) == date(2027, 1, 5)


def test_jatuh_tempo_tiap_3_bulan_mulai_januari():
    s = {**UMUM, "frekuensi": "tiap_n_bulan", "n_bulan": 3}
    assert P.jatuh_tempo("2027-01", s) == date(2027, 4, 5)
    assert P.jatuh_tempo("2026-12", s) == date(2027, 1, 5)
    assert P.jatuh_tempo("2027-03", s) == date(2027, 4, 5)


def test_setelan_skema_menimpa_umum():
    snap = {"pencairan": {"tanggal_cair": 10, "frekuensi": None, "n_bulan": None, "minimum": None,
                          "tahan_sampai_dilepas": None}}
    s = P.setelan_baris(UMUM, snap)
    assert s["tanggal_cair"] == 10 and s["minimum"] == 0 and s["frekuensi"] == "bulanan"
    assert P.setelan_baris(UMUM, None) == UMUM


@pytest.mark.parametrize("raw", [{"tanggal_cair": 29}, {"frekuensi": "harian"}, {"n_bulan": 0}, {"minimum": -1}])
def test_normalisasi_tolak(raw):
    with pytest.raises(ValueError):
        P.normalisasi_pencairan({**UMUM, **raw})


def test_normalisasi_bawaan():
    assert P.normalisasi_pencairan({}) == UMUM


def _satu(rows, pid="u-a"):
    return next(r for r in rows if r["penerima_id"] == pid)


def test_siap():
    r = _satu(P.ringkas_penerima([_batch("2026-11", _b(2_100_000))], UMUM, date(2026, 12, 7)))
    assert (r["status"], r["bruto"], len(r["baris"])) == ("siap", 2_100_000, 1)
    assert r["baris"][0]["batch_id"] == "b-2026-11"


def test_belum_jatuh_tempo():
    r = _satu(P.ringkas_penerima([_batch("2026-11", _b(2_100_000))], UMUM, date(2026, 12, 4)))
    assert r["status"] == "belum_jatuh_tempo" and r["bruto"] == 0 and r["jatuh_tempo"] == "2026-12-05"


def test_minus_dibawa():   # Review Focus 3: minus tidak pernah dipotong dari gaji — dibawa
    rows = P.ringkas_penerima([_batch("2026-11", _b(2_100_000)),
                               _batch("2026-12", _b(-2_500_000, jenis="koreksi", koreksi_dari="2026-11"))],
                              UMUM, date(2027, 1, 10))
    r = _satu(rows)
    assert r["status"] == "minus" and r["bruto"] == -400_000


def test_di_bawah_minimum():
    r = _satu(P.ringkas_penerima([_batch("2026-11", _b(300_000))], {**UMUM, "minimum": 500_000}, date(2026, 12, 7)))
    assert (r["status"], r["minimum"]) == ("di_bawah_minimum", 500_000)


def test_ditahan():
    r = _satu(P.ringkas_penerima([_batch("2026-11", _b(300_000, status="ditahan"))], UMUM, date(2026, 12, 7)))
    assert r["status"] == "ditahan" and r["ditahan"] == 1


def test_baris_cair_tidak_dihitung():
    rows = P.ringkas_penerima([_batch("2026-11", _b(300_000, status="cair"))], UMUM, date(2026, 12, 7))
    assert rows == []


def test_override_tanggal_cair_skema():
    snap = {"s1": {"pencairan": {"tanggal_cair": 10}}}
    r = _satu(P.ringkas_penerima([_batch("2026-11", _b(2_100_000), snap=snap)], UMUM, date(2026, 12, 7)))
    assert r["status"] == "belum_jatuh_tempo" and r["jatuh_tempo"] == "2026-12-10"


def test_kreator_terpisah_dari_staf():
    rows = P.ringkas_penerima([_batch("2026-11", _b(2_100_000), _b(10_000, penerima="k1", jenis="kreator"))],
                              UMUM, date(2026, 12, 7))
    assert sorted((r["penerima_id"], r["jenis"], r["bruto"]) for r in rows) == [("k1", "kreator", 10_000),
                                                                                ("u-a", "staf", 2_100_000)]


def test_setelan_tersimpan():
    from tests.unit._fake_mongo import FakeDB
    db = FakeDB()
    assert run(P.setelan_pencairan(db)) == UMUM
    db.marketing_settings.docs = [{"id": "pencairan", "nilai": {**UMUM, "minimum": 250_000}}]
    assert run(P.setelan_pencairan(db))["minimum"] == 250_000
