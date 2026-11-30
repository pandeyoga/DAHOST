"""30 Nov 2026 (owner, B10a): periode Januari–Oktober 2026 kedua CV ditutup lewat skrip — bulan sebelum ERP dipakai,
kosong. Migrasi 2026_12_04: hanya menutup bulan TANPA jurnal (status apa pun) dan tanpa dokumen "belum masuk jurnal"."""
import asyncio
import importlib.util
import os
import sys

os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")
BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BACKEND)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from _fake_mongo import FakeDB  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "mig_tutup_jan_okt", os.path.join(BACKEND, "scripts", "migrations", "2026_12_04_tutup_periode_jan_okt.py"))


def _mig():
    m = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(m)
    return m


def run(coro):
    return asyncio.run(coro)


def _db():
    db = FakeDB()
    db.rahaza_periods.docs = []
    for ent in ("DA", "SMU"):
        for m in range(1, 13):
            kode = f"2026-{m:02d}"
            db.rahaza_periods.docs.append({"id": f"{ent}-{kode}", "entity": ent, "period_code": kode, "year": 2026,
                                           "month": m, "status": "open"})
    # Sukma: satu jurnal draf di Maret → Maret Sukma TIDAK ditutup; DA Oktober sudah closed sebelumnya
    db.rahaza_journal_entries.docs = [{"id": "j1", "entity": "SMU", "date": "2026-03-15", "status": "draft"},
                                      {"id": "j2", "entity": "DA", "date": "2026-11-09", "status": "posted"}]
    next(p for p in db.rahaza_periods.docs if p["id"] == "DA-2026-10")["status"] = "closed"
    return db


def _status(db, pid):
    return next(p for p in db.rahaza_periods.docs if p["id"] == pid)["status"]


def test_tutup_jan_okt_kosong_saja(monkeypatch):
    mig = _mig()

    async def tertunda(db):
        return {"data": [{"tanggal": "2026-05-02", "cv": "DA"}]}       # satu dokumen DA Mei belum masuk jurnal
    monkeypatch.setattr(mig, "_daftar_tertunda", tertunda)
    db = _db()
    out = run(mig.run(db, apply=True))
    assert out["ditutup"] == 17                                       # 20 − DA Okt (sudah) − SMU Mar − DA Mei
    assert {s["periode"] for s in out["dilewati"]} == {"SMU 2026-03", "DA 2026-05"}
    assert _status(db, "DA-2026-01") == "closed" and _status(db, "SMU-2026-10") == "closed"
    assert _status(db, "SMU-2026-03") == "open" and _status(db, "DA-2026-05") == "open"
    assert _status(db, "DA-2026-11") == "open" and _status(db, "DA-2026-12") == "open"   # Nov/Des tidak disentuh
    jan = next(p for p in db.rahaza_periods.docs if p["id"] == "DA-2026-01")
    assert jan["closed_by_name"] and jan["alasan_tutup"] and jan["closed_at"]
    assert len([a for a in db.rahaza_audit_logs.docs if a.get("entity_type") == "period"]) == 17


def test_pratinjau_tidak_menulis_dan_idempoten(monkeypatch):
    mig = _mig()

    async def kosong(db):
        return {"data": []}
    monkeypatch.setattr(mig, "_daftar_tertunda", kosong)
    db = _db()
    pratinjau = run(mig.run(db, apply=False))
    assert pratinjau["ditutup"] == 18 and _status(db, "DA-2026-01") == "open"
    run(mig.run(db, apply=True))
    lagi = run(mig.run(db, apply=True))
    assert lagi["ditutup"] == 0
