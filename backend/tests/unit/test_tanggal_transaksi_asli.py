"""Uji unit HERMETIK — tanggal transaksi asli dokumen yang dicatat terlambat (owner 30 Nov 2026, opsi B6a).

Aturan owner: buku = bulan kalender; tiap tanggal 1 semua divisi menyerahkan nota/tagihan/opname bulan lalu ke Akunting.
Dokumen berikut dulu dijurnal pada hari DICATAT (nota November yang dicatat 1 Des jadi beban Desember). Sekarang tiap
dokumen membawa `tanggal_transaksi` ('YYYY-MM-DD'): boleh mundur ke bulan yang BELUM ditutup, tidak boleh ke masa depan
(WIB), dan jurnalnya (serta hutang otomatis penerimaan PO) mengikuti tanggal itu. Kosong = hari ini WIB.
Riwayat stok/HPP rata-rata TIDAK diurutkan ulang — hanya tanggal dokumen & jurnalnya yang berubah.

Berkas ini: pembantu bersama `core.tanggal_transaksi` + dokumen gudang/produksi (penerimaan barang, opname, kirim bahan ke
CMT, Terima & QC CMT). Dokumen SDM/kas ada di `test_tanggal_transaksi_sdm.py`.

Jam dibekukan 1 Des 2026 10:00 WIB. Buku DA: Oktober 2026 DITUTUP, September 2026 DIKUNCI, November & Desember buka.
Jalankan:  cd backend && python -m pytest tests/unit/test_tanggal_transaksi_asli.py -q
"""
import asyncio
import copy
import os
import sys
import types
from datetime import date, datetime, timedelta, timezone

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)
os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "uji")

from fastapi import HTTPException  # noqa: E402

import _fake_mongo as fm  # noqa: E402
from _fake_mongo import FakeRequest  # noqa: E402
from core import stock_service  # noqa: E402
import routes.rahaza_posting as rp  # noqa: E402
import routes.rahaza_posting_profiles as pp  # noqa: E402
import utils.waktu as waktu  # noqa: E402

run = asyncio.run
UTC = timezone.utc
WH = {"id": "u-gd", "name": "Gudang Uji", "email": "gd@x", "role": "admin_gudang"}
SA = {"id": "u-sa", "name": "Super", "email": "sa@x", "role": "superadmin"}
DEFAULT_MAP = {p["event_type"]: dict(p["mapping"]) for p in pp.DEFAULT_PROFILES}
HARI_INI = date(2026, 12, 1)


# ── Mongo palsu + find_one_and_update / array_filters (opname) ────────────────────────────────
class Coll(fm.FakeCollection):
    async def update_one(self, q, upd, upsert=False, array_filters=None):
        if array_filters:
            flt = {k[2:]: v for k, v in array_filters[0].items()}
            n = 0
            for d in self.docs:
                if not fm.match(d, q):
                    continue
                for path, val in (upd.get("$set") or {}).items():
                    arr, field = path.split(".$[l].")
                    for el in d.get(arr) or []:
                        if fm.match(el, flt):
                            el[field] = copy.deepcopy(val)
                n += 1
            return fm._Result(matched=n, modified=n)
        return await super().update_one(q, upd, upsert=upsert)

    async def find_one_and_update(self, q, upd, **kw):
        for d in self.docs:
            if fm.match(d, q):
                before = copy.deepcopy(d)
                for k, v in (upd.get("$set") or {}).items():
                    d[k] = copy.deepcopy(v)
                return before
        return None


class DB(fm.FakeDB):
    def __getitem__(self, name):
        if name not in self._cols:
            self._cols[name] = Coll(name)
        return self._cols[name]


def _periode(db):
    """Buku DA: Sep dikunci, Okt ditutup, Nov & Des buka. CV Sukma: November ditutup."""
    for code, st in (("2026-09", "locked"), ("2026-10", "closed"), ("2026-11", "open"), ("2026-12", "open")):
        db.rahaza_periods.docs.append({"id": f"p-{code}", "entity": "DA", "period_code": code, "status": st})
    db.rahaza_periods.docs.append({"id": "p-smu-11", "entity": "SMU", "period_code": "2026-11", "status": "closed"})
    return db


def _db():
    return _periode(DB())


@pytest.fixture(autouse=True)
def jam_1des_10wib(monkeypatch):
    t = datetime(2026, 12, 1, 3, 0, tzinfo=UTC)          # 1 Des 2026 10:00 WIB
    monkeypatch.setattr(waktu, "now_utc", lambda: t)
    monkeypatch.setattr(waktu, "now_wib", lambda: t.astimezone(waktu.WIB))
    return t


@pytest.fixture
def jurnal(monkeypatch):
    """`_create_posted_je` palsu: catat tanggal & sumber jurnal; peta akun = profil bawaan."""
    jes = []

    async def mapping(db, key):
        return dict(DEFAULT_MAP.get(key, {}))

    async def none(*a, **k):
        return None

    async def create(db, d, memo, mod, ref, lines, user, **kw):
        assert isinstance(d, date)
        jes.append({"date": d, "source_module": mod, "source_ref": ref, "lines": lines, **kw})
        return {"ok": True, "je_id": f"je-{len(jes)}", "je_number": f"JE-{len(jes)}"}
    monkeypatch.setattr(rp, "get_mapping", mapping)
    monkeypatch.setattr(pp, "get_mapping", mapping)
    monkeypatch.setattr(rp, "_find_existing_je", none)
    monkeypatch.setattr(rp, "_create_posted_je", create)
    return jes


def _noop_factory():
    async def noop(*a, **k):
        return None
    return noop


# ══════════════════════════════ 0. Pembantu bersama ══════════════════════════════
def test_pembantu_tanggal_mundur_ke_bulan_buka_diterima():
    from core.tanggal_transaksi import periksa_tanggal_transaksi
    assert run(periksa_tanggal_transaksi(_db(), "2026-11-28")) == date(2026, 11, 28)
    assert run(periksa_tanggal_transaksi(_db(), date(2026, 11, 30))) == date(2026, 11, 30)


def test_pembantu_kosong_hari_ini_wib():
    from core.tanggal_transaksi import periksa_tanggal_transaksi
    assert run(periksa_tanggal_transaksi(_db(), None)) == HARI_INI
    assert run(periksa_tanggal_transaksi(_db(), "")) == HARI_INI
    assert run(periksa_tanggal_transaksi(_db(), "", bawaan=date(2026, 11, 29))) == date(2026, 11, 29)


def test_pembantu_masa_depan_ditolak():
    from core.tanggal_transaksi import periksa_tanggal_transaksi
    with pytest.raises(HTTPException) as e:
        run(periksa_tanggal_transaksi(_db(), "2026-12-02"))
    assert e.value.status_code == 400 and "2 Desember 2026" in e.value.detail and "1 Desember 2026" in e.value.detail


def test_pembantu_bulan_ditutup_dan_dikunci_ditolak_dengan_nama_bulan():
    from core.tanggal_transaksi import periksa_tanggal_transaksi
    with pytest.raises(HTTPException) as e:
        run(periksa_tanggal_transaksi(_db(), "2026-10-31"))
    assert e.value.status_code == 409 and "Oktober 2026 sudah ditutup" in e.value.detail
    with pytest.raises(HTTPException) as e:
        run(periksa_tanggal_transaksi(_db(), "2026-09-15"))
    assert e.value.status_code == 409 and "September 2026 sudah dikunci" in e.value.detail


def test_pembantu_periode_per_cv():
    from core.tanggal_transaksi import periksa_tanggal_transaksi
    assert run(periksa_tanggal_transaksi(_db(), "2026-11-20", entity="DA")) == date(2026, 11, 20)
    with pytest.raises(HTTPException) as e:          # November CV Sukma sudah ditutup
        run(periksa_tanggal_transaksi(_db(), "2026-11-20", entity="SMU"))
    assert e.value.status_code == 409 and "November 2026" in e.value.detail and "Sukma" in e.value.detail
    with pytest.raises(HTTPException):               # dokumen yang dijurnal ke dua buku: keduanya harus buka
        run(periksa_tanggal_transaksi(_db(), "2026-11-20", entity=("DA", "SMU")))


def test_pembantu_format_salah_400():
    from core.tanggal_transaksi import periksa_tanggal_transaksi
    with pytest.raises(HTTPException) as e:
        run(periksa_tanggal_transaksi(_db(), "28/11/2026"))
    assert e.value.status_code == 400


# ══════════════════════════════ 1. Penerimaan barang (GR) ══════════════════════════════
def _gr_env(monkeypatch, db, user=WH):
    import routes.warehouse as wh
    st = types.SimpleNamespace(adds=[], costs=[])

    async def auth(_r):
        return user

    async def add(mid, loc, qty, **kw):
        st.adds.append((mid, loc, qty))
        return {}

    async def vonhand(db_, mid):
        return 0.0

    async def apply_cost(db_, mid, q, cost, **kw):
        st.costs.append((mid, q, cost))                  # HPP rata-rata tetap diproses saat dikonfirmasi
        return {"old_unit_cost": 0.0, "new_unit_cost": cost}
    monkeypatch.setattr(wh, "require_auth", auth)
    monkeypatch.setattr(wh, "get_db", lambda: db)
    monkeypatch.setattr(wh, "log_activity", _noop_factory())
    monkeypatch.setattr(wh.stock_service, "add", add)
    monkeypatch.setattr(wh.quarantine, "valued_onhand", vonhand)
    monkeypatch.setattr(wh.accessory_valuation, "apply_receipt_cost", apply_cost)
    return wh, st


def _gr_db(**gr):
    db = _db()
    db.rahaza_materials.docs.append({"id": "A", "code": "A-KCG", "name": "Kancing", "type": "accessory",
                                     "unit": "pcs", "unit_cost": 1000.0})
    db.warehouse_receiving.docs.append({
        "id": "GR1", "receipt_number": "GR-00001", "status": "draft", "location_id": "GD-L1", "supplier_name": "PT Uji",
        "items": [{"id": "L1", "material_id": "A", "sku": "A-KCG", "received_qty": 10, "rejected_qty": 0,
                   "unit": "pcs", "unit_price": 1000.0}], **gr})
    return db


def test_gr_jurnal_ikut_tanggal_terima_yang_diisi(monkeypatch, jurnal):
    db = _gr_db()
    wh, st = _gr_env(monkeypatch, db)
    out = run(wh.update_receiving("GR1", FakeRequest({"status": "received", "tanggal_transaksi": "2026-11-28"})))
    assert out["status"] == "received" and out["tanggal_transaksi"] == "2026-11-28"
    rcv = [j for j in jurnal if j["source_module"] == "inventory_receive"]
    assert len(rcv) == 1 and rcv[0]["date"] == date(2026, 11, 28)
    mv = db.rahaza_material_movements.docs[0]
    assert mv["tanggal_transaksi"] == "2026-11-28"          # posting ulang dari mutasi memakai tanggal yang sama
    assert st.costs == [("A", 10.0, 1000.0)]                # HPP rata-rata tetap dihitung saat konfirmasi


def test_gr_bulan_ditutup_ditolak_stok_tidak_berubah(monkeypatch, jurnal):
    db = _gr_db()
    wh, st = _gr_env(monkeypatch, db)
    with pytest.raises(HTTPException) as e:
        run(wh.update_receiving("GR1", FakeRequest({"status": "received", "tanggal_transaksi": "2026-10-30"})))
    assert e.value.status_code == 409 and "Oktober 2026" in e.value.detail
    assert db.warehouse_receiving.docs[0]["status"] == "draft" and st.adds == [] and jurnal == []


def test_gr_masa_depan_ditolak(monkeypatch, jurnal):
    db = _gr_db()
    wh, st = _gr_env(monkeypatch, db)
    with pytest.raises(HTTPException) as e:
        run(wh.update_receiving("GR1", FakeRequest({"status": "received", "tanggal_transaksi": "2026-12-05"})))
    assert e.value.status_code == 400 and st.adds == [] and jurnal == []


def test_gr_bawaan_hari_ini_lalu_tanggal_tersimpan_dipakai(monkeypatch, jurnal):
    db = _gr_db()
    wh, _st = _gr_env(monkeypatch, db)
    out = run(wh.update_receiving("GR1", FakeRequest({"status": "received"})))
    assert out["tanggal_transaksi"] == "2026-12-01" and jurnal[0]["date"] == HARI_INI
    # GR draf yang sudah membawa tanggal (diisi saat dibuat) → tanggal itu yang dipakai saat dikonfirmasi
    db2 = _gr_db(tanggal_transaksi="2026-11-27")
    wh, _st = _gr_env(monkeypatch, db2)
    run(wh.update_receiving("GR1", FakeRequest({"status": "received"})))
    assert jurnal[-1]["date"] == date(2026, 11, 27)


def test_gr_baru_menyimpan_dan_memeriksa_tanggal(monkeypatch):
    import utils.counters as uc
    db = _gr_db()
    wh, _st = _gr_env(monkeypatch, db)

    async def nomor(*a, **k):
        return "GR-00002"
    monkeypatch.setattr(wh, "gen_prefixed_number", nomor)
    monkeypatch.setattr(uc, "gen_prefixed_number", nomor)
    body = {"source_type": "supplier", "supplier_name": "PT Uji", "location_id": "GD-L1", "items": [],
            "tanggal_transaksi": "2026-11-29"}
    assert run(wh.create_receiving(FakeRequest(body)))["tanggal_transaksi"] == "2026-11-29"
    with pytest.raises(HTTPException) as e:
        run(wh.create_receiving(FakeRequest({**body, "tanggal_transaksi": "2026-10-02"})))
    assert e.value.status_code == 409


def test_gr_aset_tetap_tanggal_beli_ikut_tanggal_terima(monkeypatch):
    import routes.rahaza_fixed_assets as fa
    import routes.warehouse as wh
    tangkap = {}

    async def reg(db, payload, user, code=None, extra=None):
        tangkap["payload"] = payload
        return {"id": "fa1", "name": payload["name"], "_posting_result": {"ok": True}}

    async def nomor(*a, **k):
        return "FA-00001"
    monkeypatch.setattr(fa, "register_fixed_asset", reg)
    monkeypatch.setattr(wh, "gen_prefixed_number", nomor)
    items = [{"id": "L9", "item_type": "asset", "product_name": "Mesin jahit", "received_qty": 1, "rejected_qty": 0,
              "unit_price": 5_000_000}]
    grn = {"receipt_number": "GR-9", "tanggal_transaksi": "2026-11-26"}
    run(wh._capitalize_assets_from_grn(_db(), "GR9", grn, items, WH))
    assert tangkap["payload"]["purchase_date"] == "2026-11-26"


def test_hutang_otomatis_tanggal_tagihan_ikut_tanggal_transaksi_penerimaan(monkeypatch):
    import auth
    from core import hutang_otomatis as ho
    import routes.rahaza_ap_from_gr as apgr
    tangkap = {}

    async def _buat(db, payload, user):
        tangkap["payload"] = payload
        doc = {"id": "ap1", "invoice_number": "AP-1", "status": "draft", "total": 1_000_000}
        await db.rahaza_ap_invoices.insert_one(dict(doc))
        return doc

    async def _post(db, inv, user):
        return {"ok": True, "je_id": "je1", "je_number": "JE-1"}
    monkeypatch.setattr(auth, "log_activity", _noop_factory())
    monkeypatch.setattr(apgr, "_create_ap_invoice_from_gr_locked", _buat)
    monkeypatch.setattr(rp, "post_ap_invoice", _post)
    db = _db()
    db.rahaza_purchase_orders.docs = [{"id": "po1", "po_number": "PO-1", "tax_pct": 0, "payment_terms": "net14"}]
    db.warehouse_receiving.docs = [{
        "id": "gr1", "receipt_number": "GR-1", "po_id": "po1", "po_number": "PO-1", "status": "received",
        "received_at": datetime(2026, 12, 1, 2, 0), "tanggal_transaksi": "2026-11-28",
        "items": [{"id": "l1", "material_id": "m1", "received_qty": 100, "rejected_qty": 0, "unit_cost": 10_000}]}]
    assert run(ho.tagih_penerimaan(db, "gr1", WH))["ok"]
    assert tangkap["payload"].issue_date == "2026-11-28"


def test_posting_terima_bahan_memakai_tanggal_transaksi_mutasi(jurnal):
    db = _db()
    db.rahaza_materials.docs = [{"id": "m1", "code": "KN-1", "name": "Kain", "type": "fabric", "unit_cost": 10_000}]
    mv = {"id": "mv1", "material_id": "m1", "qty": 5, "unit_cost": 10_000,
          "created_at": datetime(2026, 12, 1, 2, 0), "tanggal_transaksi": "2026-11-30"}
    assert run(rp.post_inventory_receive(db, mv, WH))["ok"]
    assert jurnal[-1]["date"] == date(2026, 11, 30)


# ══════════════════════════════ 2. Stock opname ══════════════════════════════
T0 = datetime(2026, 12, 1, 1, 0, tzinfo=UTC)          # dihitung 1 Des 08:00 WIB


@pytest.fixture
def opn(monkeypatch, jurnal):
    from core import opname_engine as eng
    db = _db()
    db.rahaza_locations.docs.append({"id": "L2", "code": "GD-L2", "name": "Gudang L2", "storage_role": "bahan"})
    db.rahaza_materials.docs.append({"id": "K", "code": "KN-1", "name": "Kain", "type": "fabric", "unit": "kg",
                                     "unit_cost": 10000.0})
    db[stock_service.STOCK].docs.append({"id": "s1", "material_id": "K", "location_id": "L2", "qty": 100.0})
    db[eng.SESS].docs.append({
        "id": "S1", "session_no": "OPN-1", "engine": eng.ENGINE, "level": "lokasi", "status": "submitted",
        "location_id": "L2", "location_code": "GD-L2", "location_ids": ["L2"], "snapshot_at": T0,
        "count_date": "2026-12-01",
        "lines": [{"key": "K", "material_id": "K", "material_code": "KN-1", "kind": "bahan", "unit": "kg",
                   "snapshot_qty": 100.0, "unit_cost": 10000.0, "status": "belum", "reason": "", "bin_id": ""}]})
    db[eng.CNT].docs.append({"session_id": "S1", "material_id": "K", "bin_id": "", "counted_qty": 98.0,
                             "counted_at": T0 + timedelta(minutes=5)})

    async def adjust_by(material_id, location_id, delta, *, meta=None, ref=None, actor=None, db=None):
        row = next(r for r in db[stock_service.STOCK].docs
                   if r["material_id"] == material_id and r["location_id"] == location_id)
        row["qty"] = round(row["qty"] + delta, 4)
        return row
    monkeypatch.setattr(stock_service, "adjust_by", adjust_by)

    def sess():
        return run(eng.get_session(db, "S1"))

    def stock():
        return db[stock_service.STOCK].docs[0]["qty"]
    return types.SimpleNamespace(db=db, eng=eng, sess=sess, stock=stock, jes=jurnal)


def test_opname_dihitung_1des_bertanggal_akhir_november(opn):
    out = run(opn.eng.approve(opn.db, SA, opn.sess(), tanggal_transaksi="2026-11-30"))
    assert out["status"] == "approved" and out["tanggal_transaksi"] == "2026-11-30"
    assert out["count_date"] == "2026-12-01"                 # tanggal hitung fisik tetap dicatat apa adanya
    assert [j["date"] for j in opn.jes] == [date(2026, 11, 30)]


def test_opname_tanggal_tersimpan_di_sesi_dipakai(opn):
    opn.db[opn.eng.SESS].docs[0]["tanggal_transaksi"] = "2026-11-29"
    run(opn.eng.approve(opn.db, SA, opn.sess()))
    assert opn.jes[-1]["date"] == date(2026, 11, 29)


def test_opname_bulan_ditutup_ditolak_stok_tetap(opn):
    with pytest.raises(HTTPException) as e:
        run(opn.eng.approve(opn.db, SA, opn.sess(), tanggal_transaksi="2026-10-31"))
    assert e.value.status_code == 409 and "Oktober 2026" in e.value.detail
    s = opn.sess()
    assert s["status"] == "submitted" and opn.stock() == 100.0 and opn.jes == []


def test_opname_masa_depan_ditolak(opn):
    with pytest.raises(HTTPException) as e:
        run(opn.eng.approve(opn.db, SA, opn.sess(), tanggal_transaksi="2026-12-02"))
    assert e.value.status_code == 400 and opn.stock() == 100.0


def test_opname_bawaan_tanggal_hitung(opn):
    out = run(opn.eng.approve(opn.db, SA, opn.sess()))
    assert opn.jes[-1]["date"] == date(2026, 12, 1) and out["tanggal_transaksi"] == "2026-12-01"


def test_opname_diajukan_tanpa_pilihan_tanggal_jurnal_ikut_tanggal_hitung(opn):
    """Sesi dibuka 28 Nov tanpa memilih tanggal, dihitung sampai 1 Des → jurnal 1 Des (tanggal hitung), bukan 28 Nov;
    tanggal transaksi hanya tersimpan bila staf memilihnya."""
    s = opn.db[opn.eng.SESS].docs[0]
    s.update({"status": "counting", "created_at": datetime(2026, 11, 28, 2, 0, tzinfo=UTC), "count_date": None})
    sess = run(opn.eng.submit(opn.db, SA, opn.sess()))
    assert sess["count_date"] == "2026-12-01" and not sess.get("tanggal_transaksi")
    run(opn.eng.approve(opn.db, SA, opn.sess()))
    assert [j["date"] for j in opn.jes] == [date(2026, 12, 1)]


def test_opname_diajukan_dengan_pilihan_tanggal_disimpan(opn):
    opn.db[opn.eng.SESS].docs[0].update({"status": "counting", "count_date": None})
    sess = run(opn.eng.submit(opn.db, SA, opn.sess(), tanggal_transaksi="2026-11-30"))
    assert sess["tanggal_transaksi"] == "2026-11-30"


def test_opname_sesi_baru_menyimpan_tanggal_per_akhir_bulan(monkeypatch):
    from core import opname_engine as eng
    import utils.counters as uc
    db = _db()
    loc = {"id": "L2", "code": "GD-L2", "name": "Gudang L2"}

    async def scope(db_, location_id, **kw):
        return {"location": loc, "location_ids": ["L2"], "zones": [], "racks": [], "positions": [],
                "zone_home": {}, "excluded_production": []}

    async def nomor(*a, **k):
        return "OPN-202612-0001"
    monkeypatch.setattr(eng, "location_scope", scope)
    monkeypatch.setattr(uc, "gen_prefixed_number", nomor)
    doc = run(eng.create_session(db, WH, location_id="L2", tanggal_transaksi="2026-11-30"))
    assert doc["tanggal_transaksi"] == "2026-11-30"
    with pytest.raises(HTTPException) as e:
        run(eng.create_session(db, WH, location_id="L2", tanggal_transaksi="2026-10-31"))
    assert e.value.status_code == 409


def test_opname_route_meneruskan_tanggal(monkeypatch, opn):
    import routes.wms_opname3 as wo

    async def auth(_r):
        return SA
    monkeypatch.setattr(wo, "require_auth", auth)
    monkeypatch.setattr(wo, "get_db", lambda: opn.db)
    monkeypatch.setattr(wo, "log_activity", _noop_factory())
    run(wo.approve_session(wo.SessionRefIn(session_id="S1", tanggal_transaksi="2026-11-30"), FakeRequest()))
    assert opn.jes[-1]["date"] == date(2026, 11, 30)


# ══════════════════════════════ 3. Kirim bahan ke CMT ══════════════════════════════
def test_kirim_cmt_dokumen_pengeluaran_membawa_tanggal_kiriman(monkeypatch):
    from core import kirim_cmt as kc
    from core import material_issue_engine as mie
    import routes.rahaza_inventory_shared as ris
    tangkap = {}

    async def nomor(db, requested="", *, sistem=False):
        return "MI-0001"

    async def issue(db, mi, user, **kw):
        tangkap["mi"] = mi
        return {**mi, "status": "issued"}
    monkeypatch.setattr(ris, "_gen_mi_number", nomor)
    monkeypatch.setattr(mie, "issue_material_issue", issue)
    calc = {"aksesoris": [{"material_id": "A", "qty_base": 10, "unit_cost": 500, "handover_uom": "pcs",
                           "handover_factor": 1, "qty_handover": 10, "handover_label": "pcs",
                           "allocations": [{"location_id": "L1", "qty": 10}]}],
            "business_type": "internal", "po_id": "P1"}
    ship = {"id": "SH1", "shipment_number": "SJ-1", "tanggal_transaksi": "2026-11-29"}
    run(kc.issue_calc(_db(), shipment=ship, calc=calc, user=WH))
    assert tangkap["mi"]["tanggal_transaksi"] == "2026-11-29"


def test_jurnal_pengeluaran_bahan_ikut_tanggal_transaksi(jurnal):
    db = _db()
    db.rahaza_materials.docs = [{"id": "A", "code": "A-1", "type": "accessory", "unit_cost": 500}]
    mi = {"id": "mi1", "mi_number": "MI-1", "issued_at": datetime(2026, 12, 1, 2, 0), "tanggal_transaksi": "2026-11-29",
          "items": [{"material_id": "A", "qty_issued": 10, "unit_cost_applied": 500}]}
    assert run(rp.post_inventory_issue(db, mi, WH))["ok"]
    assert jurnal[-1]["date"] == date(2026, 11, 29)
    mi2 = {**mi, "id": "mi2"}
    mi2.pop("tanggal_transaksi")
    run(rp.post_inventory_issue(db, mi2, WH))
    assert jurnal[-1]["date"] == HARI_INI                     # tanpa tanggal transaksi = hari dikeluarkan (lama)


def _ship_env(monkeypatch, business_type="internal"):
    import routes.vendor_shipment as vs
    import core.doc_number_policy as dnp
    import core.material_issue_engine as mie
    import routes.production_maklon_bridge as bridge
    db = _db()
    db.vendor_partners.docs = [{"id": "v1", "code": "CMT-01", "name": "CMT Sejahtera", "active": True}]
    db.production_pos.docs = [{"id": "p1", "po_number": "PO-UJI-1", "status": "Confirmed",
                               "business_type": business_type, "vendor_id": "v1", "vendor_name": "CMT Sejahtera"}]
    db.po_items.docs = [{"id": "i1", "po_id": "p1", "qty": 10, "product_name": "Kaos", "sku": "S1",
                         "cmt_price_snapshot": 9000}]
    calls = {"numbers": 0, "ship": None}

    async def number(*_a, **_k):
        calls["numbers"] += 1
        return "SJ-UJI-1"

    async def issue(db_, shipment, items, user, **kw):
        calls["ship"] = dict(shipment)
        return {"ok": True, "mi": {"mi_number": "MI-1"}, "accessory_lines": 0}
    monkeypatch.setattr(dnp, "issue_number", number)
    monkeypatch.setattr(dnp, "release_number", _noop_factory())
    monkeypatch.setattr(mie, "issue_for_vendor_shipment", issue)
    monkeypatch.setattr(mie, "issue_for_maklon_shipment", issue)
    monkeypatch.setattr(bridge, "try_sync_maklon_finance", _noop_factory())
    monkeypatch.setattr(vs, "log_activity", _noop_factory())
    return vs, db, calls


def _ship_body(**kw):
    return {"vendor_id": "v1", "shipment_type": "NORMAL", "accessory_items": [],
            "items": [{"po_id": "p1", "po_number": "PO-UJI-1", "po_item_id": "i1", "qty_sent": 4}], **kw}


USER = {"id": "u1", "name": "Admin Uji", "role": "admin"}


def test_kirim_cmt_tanggal_transaksi_disimpan_dan_diteruskan(monkeypatch):
    vs, db, calls = _ship_env(monkeypatch)
    out = run(vs.create_vendor_shipment_internal(db, _ship_body(tanggal_transaksi="2026-11-29"), USER))
    assert out["tanggal_transaksi"] == "2026-11-29" and calls["ship"]["tanggal_transaksi"] == "2026-11-29"


def test_kirim_cmt_bulan_ditutup_ditolak_sebelum_nomor_terbit(monkeypatch):
    vs, db, calls = _ship_env(monkeypatch)
    with pytest.raises(HTTPException) as e:
        run(vs.create_vendor_shipment_internal(db, _ship_body(tanggal_transaksi="2026-10-20"), USER))
    assert e.value.status_code == 409 and "Oktober 2026" in e.value.detail
    assert calls["numbers"] == 0 and db.vendor_shipments.docs == [] and calls["ship"] is None


def test_kirim_cmt_masa_depan_ditolak(monkeypatch):
    vs, db, calls = _ship_env(monkeypatch)
    with pytest.raises(HTTPException) as e:
        run(vs.create_vendor_shipment_internal(db, _ship_body(shipment_date="2026-12-03"), USER))
    assert e.value.status_code == 400 and db.vendor_shipments.docs == []


def test_kirim_cmt_bawaan_tanggal_kirim_lalu_hari_ini(monkeypatch):
    vs, db, calls = _ship_env(monkeypatch)
    run(vs.create_vendor_shipment_internal(db, _ship_body(shipment_date="2026-11-30"), USER))
    assert calls["ship"]["tanggal_transaksi"] == "2026-11-30"   # klien lama: tanggal kirim = tanggal transaksi
    vs, db, calls = _ship_env(monkeypatch)
    run(vs.create_vendor_shipment_internal(db, _ship_body(), USER))
    assert calls["ship"]["tanggal_transaksi"] == "2026-12-01"


def test_kirim_cmt_maklon_juga_memeriksa_buku_sukma(monkeypatch):
    vs, db, calls = _ship_env(monkeypatch, business_type="maklon")
    with pytest.raises(HTTPException) as e:          # aksesoris DA untuk maklon dijurnal juga di buku CV Sukma
        run(vs.create_vendor_shipment_internal(db, _ship_body(tanggal_transaksi="2026-11-20"), USER))
    assert e.value.status_code == 409 and "Sukma" in e.value.detail


# ══════════════════════════════ 4. Terima & QC dari CMT ══════════════════════════════
def test_qc_cmt_wip_ke_fg_ikut_tanggal_transaksi_penerimaan(jurnal):
    db = _db()
    db.cmt_receipts.docs = [{"id": "rc1", "receipt_code": "CMT-RCV-1"}]
    db.fg_cost_layers.docs = [{"id": "L1", "total_cost": 250_000, "gl_je_id": None}]
    rc = {"id": "rc1", "receipt_code": "CMT-RCV-1", "qc_completed_at": datetime(2026, 12, 1, 2, 0),
          "receipt_date": "2026-11-27", "tanggal_transaksi": "2026-11-28"}
    assert run(rp.post_wip_to_fg_on_cmt_receipt(db, rc, ["L1"], WH))["ok"]
    assert jurnal[-1]["date"] == date(2026, 11, 28)


def test_qc_cmt_tagihan_bertanggal_transaksi_penerimaan():
    from routes.production_maklon_bridge import tanggal_tagihan_cmt
    assert tanggal_tagihan_cmt({"tanggal_transaksi": "2026-11-28", "receipt_date": "2026-11-25"}) == "2026-11-28"
    assert tanggal_tagihan_cmt({"receipt_date": "2026-11-25"}) == "2026-11-25"          # penerimaan lama


def _receipt_env(monkeypatch, *, receipt_date="2026-11-29", business_type="internal"):
    import routes.dewi_cmt_packing as dcp
    import routes.production_maklon_bridge as bridge
    import routes.shared as shared
    from core import production_qty_ledger as qled
    db = _db()
    db.cmt_receipts.docs = [{"id": "r1", "receipt_code": "RCV-1", "status": "on_qc", "po_id": "po1", "po_number": "PO-1",
                             "cmt_name": "CMT A", "cmt_vendor_id": "v1", "receipt_date": receipt_date}]
    db.production_pos.docs = [{"id": "po1", "business_type": business_type}]
    db.cmt_receipt_lines.docs = [{"id": "l1", "receipt_id": "r1", "sku_code": "SKU-A", "qty_actual": 5, "reject_qty": 0,
                                  "qty_shipped_by_cmt": 5, "po_item_id": "pi1"}]
    seen = {"ap": [], "wip": [], "post": 0}

    async def user(*_a, **_k):
        return dict(USER)

    async def ensure_fg(_db, ln, *_a, **_k):
        return {"id": "fg-a", "code": ln.get("sku_code")}

    async def post(_db, *, material_id, qty, ref, **_k):
        seen["post"] += 1
        return {"location_id": "loc-fg", "cost_layer": {"id": "ly-1"}}

    async def loc(_db):
        return "loc-fg"

    async def ledger(*_a, **_k):
        return {"applied": True}

    async def ap(db_, rid, u):
        seen["ap"].append((await db_.cmt_receipts.find_one({"id": rid}))["tanggal_transaksi"])
        return {"ok": True}

    async def wip(db_, receipt, layer_ids, u, **kw):
        seen["wip"].append(receipt.get("tanggal_transaksi"))
        return {"ok": True}
    monkeypatch.setattr(shared, "require_perm", user)
    monkeypatch.setattr(dcp, "require_auth", user)
    monkeypatch.setattr(dcp, "get_db", lambda: db)
    monkeypatch.setattr(dcp, "_ensure_fg_for_cmt_line", ensure_fg)
    monkeypatch.setattr(qled, "post_fg_accepted", post)
    monkeypatch.setattr(qled, "resolve_fg_location_id", loc)
    monkeypatch.setattr(qled, "apply_receipt_result", ledger)
    monkeypatch.setattr(bridge, "mature_ap_from_cmt_receipt", ap)
    monkeypatch.setattr(rp, "post_wip_to_fg_on_cmt_receipt", wip)
    return dcp, db, seen


def test_qc_cmt_selesai_jurnal_dan_tagihan_satu_tanggal(monkeypatch):
    dcp, db, seen = _receipt_env(monkeypatch)
    out = run(dcp._finish_receipt("r1", FakeRequest({"tanggal_transaksi": "2026-11-28"})))
    assert out["tanggal_transaksi"] == "2026-11-28"
    assert seen["ap"] == ["2026-11-28"] and seen["wip"] == ["2026-11-28"]


def test_qc_cmt_bulan_ditutup_ditolak_sebelum_stok_masuk(monkeypatch):
    dcp, db, seen = _receipt_env(monkeypatch)
    with pytest.raises(HTTPException) as e:
        run(dcp._finish_receipt("r1", FakeRequest({"tanggal_transaksi": "2026-10-28"})))
    assert e.value.status_code == 409 and "Oktober 2026" in e.value.detail
    assert seen["post"] == 0 and db.cmt_receipts.docs[0]["status"] == "on_qc"


def test_qc_cmt_masa_depan_ditolak(monkeypatch):
    dcp, db, seen = _receipt_env(monkeypatch)
    with pytest.raises(HTTPException) as e:
        run(dcp._finish_receipt("r1", FakeRequest({"tanggal_transaksi": "2026-12-04"})))
    assert e.value.status_code == 400 and seen["post"] == 0


def test_qc_cmt_bawaan_tanggal_terima_penerimaan(monkeypatch):
    dcp, db, seen = _receipt_env(monkeypatch, receipt_date="2026-11-29")
    run(dcp._finish_receipt("r1", FakeRequest()))
    assert seen["ap"] == ["2026-11-29"] and seen["wip"] == ["2026-11-29"]
    dcp, db, seen = _receipt_env(monkeypatch, receipt_date="")
    run(dcp._finish_receipt("r1", FakeRequest()))
    assert seen["wip"] == ["2026-12-01"]                     # tanpa tanggal sama sekali → hari ini WIB


def test_qc_cmt_ubah_tanggal_selama_qc(monkeypatch):
    dcp, db, _seen = _receipt_env(monkeypatch)
    out = run(dcp.update_receipt("r1", FakeRequest({"tanggal_transaksi": "2026-11-27"})))
    assert out["tanggal_transaksi"] == "2026-11-27" and out["receipt_date"] == "2026-11-27"
    with pytest.raises(HTTPException) as e:
        run(dcp.update_receipt("r1", FakeRequest({"receipt_date": "2026-10-27"})))
    assert e.value.status_code == 409
