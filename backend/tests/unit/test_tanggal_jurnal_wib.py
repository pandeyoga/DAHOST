"""Uji unit HERMETIK — tanggal jurnal = tanggal kalender WIB (30 Nov 2026).

Buku = bulan kalender WIB (UTC+7). Stempel waktu disimpan UTC (aware, atau naive = UTC). Dulu tanggal jurnal diambil
dari HARI UTC stempel itu (`datetime.fromisoformat(...).date()` / `str(ts)[:10]`), sehingga kejadian 00:00–06:59 WIB
tanggal 1 masuk bulan LALU (mis. terima bahan 1 Des 00:30 WIB → jurnal 30 Nov). Sekarang semua jalur memakai SATU
pembantu `utils.waktu.wib_date_of`; tanggal isian 'YYYY-MM-DD' (tanggal dokumen) tetap apa adanya.

Batas yang diuji: 2026-11-30T17:30:00Z = 1 Des 00:30 WIB → 2026-12-01 · 2026-11-30T16:59:00Z = 30 Nov 23:59 WIB →
2026-11-30. Jalur kode ASLI poster dijalankan di atas FakeDB; hanya `_create_posted_je` & peta akun yang dipalsukan.
Jalankan:  cd backend && python -m pytest tests/unit/test_tanggal_jurnal_wib.py -q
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

from _fake_mongo import FakeDB  # noqa: E402

import routes.rahaza_posting as rp  # noqa: E402
import routes.rahaza_posting_profiles as pp  # noqa: E402
import utils.waktu as waktu  # noqa: E402

run = asyncio.run
U = {"id": "u-keu", "name": "Staf Keuangan", "role": "accounting"}
UTC = timezone.utc

# (nilai tersimpan, tanggal jurnal yang benar) — string ISO, datetime naive dari Mongo (= UTC), datetime aware
BATAS = [
    ("2026-11-30T17:30:00Z", "2026-12-01"),
    ("2026-11-30T17:30:00+00:00", "2026-12-01"),
    (datetime(2026, 11, 30, 17, 30), "2026-12-01"),
    (datetime(2026, 11, 30, 17, 30, tzinfo=UTC), "2026-12-01"),
    ("2026-11-30T16:59:00Z", "2026-11-30"),
    (datetime(2026, 11, 30, 16, 59), "2026-11-30"),
]
ID_BATAS = ["iso_z_0030wib", "iso_offset_0030wib", "naive_0030wib", "aware_0030wib", "iso_z_2359wib", "naive_2359wib"]


@pytest.fixture
def jurnal(monkeypatch):
    """`_create_posted_je` palsu: kumpulkan jurnal (tanggal, modul, ref, baris); peta akun = profil bawaan."""
    maps = {p["event_type"]: dict(p["mapping"]) for p in pp.DEFAULT_PROFILES}
    jes = []

    async def mapping(db, key):
        return dict(maps.get(key, {}))

    async def create(db, je_date, memo, mod, ref, lines, user, **kw):
        assert isinstance(je_date, date)
        jes.append({"date": je_date, "source_module": mod, "source_ref": ref, "memo": memo, "lines": lines})
        return {"ok": True, "je_id": f"je-{len(jes)}", "je_number": f"JE-{len(jes):04d}"}
    monkeypatch.setattr(rp, "get_mapping", mapping)
    monkeypatch.setattr(rp, "_create_posted_je", create)
    return jes


@pytest.fixture
def jam_1des_0030_wib(monkeypatch):
    """Jam server dibekukan pada 1 Des 2026 00:30 WIB (= 30 Nov 17:30 UTC)."""
    t = datetime(2026, 11, 30, 17, 30, tzinfo=UTC)
    monkeypatch.setattr(waktu, "now_utc", lambda: t)
    monkeypatch.setattr(waktu, "now_wib", lambda: t.astimezone(waktu.WIB))
    return t


def _db_bahan():
    db = FakeDB()
    db.rahaza_materials.docs = [{"id": "m1", "code": "KN-1", "name": "Kain uji", "type": "fabric", "unit_cost": 10_000}]
    return db


# ── _je_date_of (revaluasi HPP & retur material) ─────────────────────────────
@pytest.mark.parametrize("nilai,harap", BATAS, ids=ID_BATAS)
def test_je_date_of_tanggal_kalender_wib(nilai, harap):
    assert rp._je_date_of(nilai) == date.fromisoformat(harap)


def test_je_date_of_tanggal_isian_tetap_dan_kosong_hari_ini_wib(jam_1des_0030_wib):
    assert rp._je_date_of("2026-11-30") == date(2026, 11, 30)      # tanggal dokumen isian: tidak digeser
    assert rp._je_date_of(date(2026, 11, 30)) == date(2026, 11, 30)
    assert rp._je_date_of(None) == date(2026, 12, 1)               # kosong → hari ini menurut WIB, bukan UTC
    assert rp._je_date_of("bukan tanggal") == date(2026, 12, 1)


def test_revaluasi_hpp_tanggal_dibuat_wib(jurnal):
    reval = {"id": "rv1", "kind": "bahan", "delta_value": 5000, "qty": 1, "new_unit_cost": 15000,
             "old_unit_cost": 10000, "created_at": datetime(2026, 11, 30, 17, 30)}
    assert run(rp.post_inventory_revaluation(FakeDB(), reval, U))["ok"]
    assert jurnal[-1]["date"] == date(2026, 12, 1) and jurnal[-1]["source_module"] == "inventory_revaluation"


# ── Terima bahan (inventory_receive) ─────────────────────────────────────────
@pytest.mark.parametrize("nilai,harap", BATAS, ids=ID_BATAS)
def test_terima_bahan_tanggal_jurnal_wib(jurnal, nilai, harap):
    mv = {"id": "mv1", "material_id": "m1", "qty": 5, "unit_cost": 10_000, "timestamp": nilai}
    assert run(rp.post_inventory_receive(_db_bahan(), mv, U))["ok"]
    assert jurnal[-1]["date"] == date.fromisoformat(harap) and jurnal[-1]["source_module"] == "inventory_receive"


def test_terima_bahan_tanpa_timestamp_pakai_created_at_lalu_hari_ini_wib(jurnal, jam_1des_0030_wib):
    db = _db_bahan()
    run(rp.post_inventory_receive(db, {"id": "mv1", "material_id": "m1", "qty": 1,
                                       "created_at": datetime(2026, 11, 30, 17, 30)}, U))
    assert jurnal[-1]["date"] == date(2026, 12, 1)
    # tanpa stempel sama sekali → hari ini WIB (dulu: hari UTC jam server = 30 Nov)
    run(rp.post_inventory_receive(db, {"id": "mv2", "material_id": "m1", "qty": 1}, U))
    assert jurnal[-1]["date"] == date(2026, 12, 1)


# ── Penyesuaian stok (inventory_adjust) ──────────────────────────────────────
@pytest.mark.parametrize("nilai,harap", BATAS, ids=ID_BATAS)
def test_penyesuaian_stok_tanggal_jurnal_wib(jurnal, nilai, harap):
    mv = {"id": "mv-adj", "material_id": "m1", "qty": -5, "timestamp": nilai}
    assert run(rp.post_inventory_adjust(_db_bahan(), mv, U))["ok"]
    assert jurnal[-1]["date"] == date.fromisoformat(harap) and jurnal[-1]["source_module"] == "inventory_adjust"


# ── HPP pengiriman (cogs_shipment) ───────────────────────────────────────────
def _db_snapshot():
    db = FakeDB()
    db.rahaza_hpp_snapshots.docs = [{"work_order_id": "W1", "qty_completed": 10, "material_cost": 500_000}]
    return db


@pytest.mark.parametrize("nilai,harap", BATAS, ids=ID_BATAS)
def test_hpp_pengiriman_tanggal_kirim_wib(jurnal, nilai, harap):
    shp = {"id": "SH1", "shipment_number": "SJ-1", "dispatched_at": nilai,
           "items": [{"sku": "X", "qty": 2, "work_order_id": "W1"}]}
    res = run(rp.post_cogs_shipment(_db_snapshot(), shp, U))
    assert res["ok"] and res["total_cogs"] == 100_000
    assert jurnal[-1]["date"] == date.fromisoformat(harap) and jurnal[-1]["source_module"] == "cogs_shipment"


def test_hpp_pengiriman_tanggal_surat_jalan_isian_tetap(jurnal, jam_1des_0030_wib):
    shp = {"id": "SH2", "shipment_number": "SJ-2", "shipment_date": "2026-11-30",
           "items": [{"sku": "X", "qty": 2, "work_order_id": "W1"}]}
    assert run(rp.post_cogs_shipment(_db_snapshot(), shp, U))["ok"]
    assert jurnal[-1]["date"] == date(2026, 11, 30)              # tanggal isian staf, walau jam server sudah 1 Des


# ── Terima FG dari CMT: WIP → FG ─────────────────────────────────────────────
def _db_terima_cmt():
    db = FakeDB()
    db.cmt_receipts.docs = [{"id": "rc1", "receipt_code": "CMT-RCV-1"}]
    db.fg_cost_layers.docs = [{"id": "L1", "total_cost": 250_000, "gl_je_id": None}]
    return db


@pytest.mark.parametrize("nilai,harap", BATAS, ids=ID_BATAS)
def test_terima_cmt_wip_ke_fg_tanggal_qc_wib(jurnal, nilai, harap):
    rc = {"id": "rc1", "receipt_code": "CMT-RCV-1", "qc_completed_at": nilai, "receipt_date": "2026-11-29"}
    assert run(rp.post_wip_to_fg_on_cmt_receipt(_db_terima_cmt(), rc, ["L1"], U))["ok"]
    assert jurnal[-1]["date"] == date.fromisoformat(harap) and jurnal[-1]["source_module"] == "cmt_receipt"


def test_terima_cmt_hanya_tanggal_terima_isian_tetap(jurnal, jam_1des_0030_wib):
    rc = {"id": "rc1", "receipt_code": "CMT-RCV-1", "receipt_date": "2026-11-30"}
    assert run(rp.post_wip_to_fg_on_cmt_receipt(_db_terima_cmt(), rc, ["L1"], U))["ok"]
    assert jurnal[-1]["date"] == date(2026, 11, 30)


# ── Tagihan pemasok otomatis dari penerimaan PO (core.hutang_otomatis) ───────
@pytest.mark.parametrize("nilai,harap", BATAS, ids=ID_BATAS)
def test_tagihan_otomatis_tanggal_terima_wib(nilai, harap):
    from core import hutang_otomatis as ho
    assert ho._tgl(nilai) == harap


def test_tagihan_otomatis_tanggal_isian_tetap_dan_kosong():
    from core import hutang_otomatis as ho
    assert ho._tgl("2026-11-30") == "2026-11-30" and ho._tgl(date(2026, 11, 30)) == "2026-11-30"
    assert ho._tgl(None) is None and ho._tgl("") is None


def test_penerimaan_po_1des_0030_wib_jadi_tagihan_tanggal_1des(monkeypatch):
    import auth
    from core import hutang_otomatis as ho
    import routes.rahaza_ap_from_gr as apgr
    tangkap = {}

    async def _nolog(*a, **k):
        return None

    async def _buat(db, payload, user):
        tangkap["payload"] = payload
        doc = {"id": "ap1", "invoice_number": "AP-1", "status": "draft", "total": 1_000_000}
        await db.rahaza_ap_invoices.insert_one(dict(doc))
        return doc

    async def _post(db, inv, user):
        return {"ok": True, "je_id": "je1", "je_number": "JE-1"}
    monkeypatch.setattr(auth, "log_activity", _nolog)
    monkeypatch.setattr(apgr, "_create_ap_invoice_from_gr_locked", _buat)
    monkeypatch.setattr(rp, "post_ap_invoice", _post)
    db = FakeDB()
    db.rahaza_purchase_orders.docs = [{"id": "po1", "po_number": "PO-1", "tax_pct": 0, "payment_terms": "net14"}]
    db.warehouse_receiving.docs = [{
        "id": "gr1", "receipt_number": "GR-1", "po_id": "po1", "po_number": "PO-1", "status": "received",
        "received_at": datetime(2026, 11, 30, 17, 30),           # naive dari Mongo = UTC = 1 Des 00:30 WIB
        "items": [{"id": "l1", "material_id": "m1", "received_qty": 100, "rejected_qty": 0, "unit_cost": 10_000}]}]
    assert run(ho.tagih_penerimaan(db, "gr1", U))["ok"]
    assert tangkap["payload"].issue_date == "2026-12-01"


# ── Piutang jasa jahit antar CV (core.intercompany) — cadangan created_at ────
@pytest.mark.parametrize("nilai,harap", BATAS, ids=ID_BATAS)
def test_tagihan_jahit_antar_cv_cadangan_created_at_wib(jurnal, monkeypatch, nilai, harap):
    from core import intercompany as ic
    nomor = []

    async def _accs(db, user=None, **kw):
        return {ic.DA: {}, ic.SMU: {"ar": "1-1305-DA", "revenue": "4-1500-DA"},
                "records": {"smu_client": {"id": "c-da", "name": "CV Dewi Aditya", "code": "DA"}}}

    async def _nomor(db, coll, prefix, d):
        nomor.append(d)
        return f"{prefix}-UJI"
    monkeypatch.setattr(ic, "ic_accounts", _accs)
    monkeypatch.setattr(ic, "_doc_number", _nomor)
    bill = {"id": "b1", "payment_code": "CMT-PAY-1", "net_amount": 120_000, "created_at": nilai}
    db = FakeDB()
    assert run(ic.post_sewing_mirror(db, bill, U))["ok"]
    assert jurnal[-1]["date"] == date.fromisoformat(harap) and nomor[-1] == date.fromisoformat(harap)
    assert db.rahaza_ar_invoices.docs[0]["issue_date"] == harap


# ── Rapor valuasi aksesoris bulanan: batas bulan kalender WIB ────────────────
def test_rapor_valuasi_batas_bulan_wib():
    from services import accessory_valuation_mailer as mailer
    assert mailer.month_bounds("2026-12") == (datetime(2026, 11, 30, 17, 0, tzinfo=UTC),
                                              datetime(2026, 12, 31, 17, 0, tzinfo=UTC))
    mulai, akhir = mailer.month_bounds("2026-01")
    assert mulai == datetime(2025, 12, 31, 17, 0, tzinfo=UTC) and akhir == datetime(2026, 1, 31, 17, 0, tzinfo=UTC)
    with pytest.raises(ValueError):
        mailer.month_bounds("2026-13")


def test_rapor_valuasi_mutasi_ikut_bulan_wib(monkeypatch):
    from services import accessory_valuation_mailer as mailer

    async def _summary(db, **kw):
        return {"items": [], "total_value": 0}
    monkeypatch.setattr(mailer.accessory_valuation, "summary", _summary)
    db = FakeDB()
    db.rahaza_materials.docs = [{"id": "a1", "type": "accessory"}]

    def mv(i, ts):
        return {"id": i, "material_id": "a1", "movement_type": "receive", "qty": 1, "unit_cost": 100, "created_at": ts}
    db.rahaza_material_movements.docs = [
        mv("nov-2359", datetime(2026, 11, 30, 16, 59, tzinfo=UTC)),   # 30 Nov 23:59 WIB → November
        mv("des-0030", datetime(2026, 11, 30, 17, 30, tzinfo=UTC)),   # 1 Des 00:30 WIB → Desember
        mv("des-akhir", datetime(2026, 12, 31, 16, 30, tzinfo=UTC)),  # 31 Des 23:30 WIB → Desember
        mv("jan-0030", datetime(2026, 12, 31, 17, 30, tzinfo=UTC)),   # 1 Jan 00:30 WIB → Januari
    ]
    ctx = run(mailer.build_report_context(db, "2026-12"))
    waktu_masuk = sorted(m["created_at"] for m in ctx["movements"])
    assert waktu_masuk == [datetime(2026, 11, 30, 17, 30, tzinfo=UTC), datetime(2026, 12, 31, 16, 30, tzinfo=UTC)]


# ── Biaya umum produksi per pcs: bulan bawaan = bulan WIB ────────────────────
def test_biaya_umum_bulan_bawaan_wib(monkeypatch, jam_1des_0030_wib):
    import routes.rahaza_hpp as rh
    diminta = []

    async def _baca(request):
        return U

    async def _overhead(db, ym, business_type="internal", **kw):
        diminta.append(ym)
        return {"month": ym}
    monkeypatch.setattr(rh, "_read_hpp", _baca)
    monkeypatch.setattr(rh, "get_db", lambda: FakeDB())
    monkeypatch.setattr(rh._ha, "overhead_month", _overhead)
    assert run(rh.hpp_overhead_info(None))["month"] == "2026-12"     # dulu bulan UTC = 2026-11
    assert run(rh.hpp_overhead_info(None, month="2026-10"))["month"] == "2026-10"
