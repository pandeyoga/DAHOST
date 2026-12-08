"""Beranda Keuangan: pengingat insentif Marketing siap dicairkan mulai tanggal cair (keputusan pengguna 7 Des 2026)."""
import asyncio
import os
from datetime import date

os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")

from routes import finance_home as fh  # noqa: E402
from tests.unit._fake_mongo import FakeDB  # noqa: E402

AR = {"overdue_count": 0, "overdue": 0}
AP = {"overdue_count": 0, "overdue": 0, "due_7d_count": 0, "due_7d": 0, "unposted_cmt_count": 0, "unposted_cmt": 0}


def _db():
    db = FakeDB()
    baris = [{"id": f"r{i}", "jenis": "toko", "skema_id": "s1", "penerima_id": f"u{i}", "penerima_nama": f"Staf {i}",
              "penerima_jenis": "staf", "nominal": 1_000_000, "pph21_mode": "masuk_gaji", "status_cair": "menunggu"}
             for i in (1, 2)]
    db.marketing_incentive_batches.docs = [{"id": "b1", "periode": "2026-11", "status": "disetujui", "baris": baris}]
    return db


def _butir(items):
    return next((i for i in items if i["key"] == "insentif_cair"), None)


def test_belum_tanggal_cair_tidak_muncul():
    assert _butir(asyncio.run(fh._todo(_db(), date(2026, 12, 4), AR, AP, "DA"))) is None


def test_mulai_tanggal_cair_muncul():
    b = _butir(asyncio.run(fh._todo(_db(), date(2026, 12, 5), AR, AP, "DA")))
    assert b and b["count"] == 2 and b["module"] == "marketing-incentive" and b["tab"] == "pencairan"


def test_cv_sukma_tidak_muncul():
    assert _butir(asyncio.run(fh._todo(_db(), date(2026, 12, 5), AR, AP, "SMU"))) is None
