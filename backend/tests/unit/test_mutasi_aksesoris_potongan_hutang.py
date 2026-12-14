"""Uji 14 Des 2026 (owner): (1) Hutang CMT menampilkan komponen pengurang upah — potongan nota aksesoris & denda,
serta nota yang masih menunggu dipotong; (2) Portal Aksesoris › Laporan: mutasi harian + cek silang per item.

Owner: "saya butuh detail tetap ada informasi komponen pengurang penjualan aksesoris" dan "butuh mutasi harian
pengeluaran aksesoris di portal aksesoris … untuk melihat pergerakan mutasi dan crosscheck"."""
import asyncio
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[2]))
sys.path.insert(0, str(HERE.parent))
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "uji")

from _fake_mongo import FakeDB  # noqa: E402
from core import mutasi_aksesoris as ma  # noqa: E402
from core import posisi_cmt as pc  # noqa: E402

REPO = HERE.parents[3]


def run(c):
    return asyncio.run(c)


def _utc(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


# ══════════════════════════════ Hutang: komponen pengurang ══════════════════════════════
def test_tagihan_cmt_membawa_upah_kotor_potongan_nota_dan_denda():
    b = {"id": "b1", "payment_code": "PAY-CMT-1", "po_id": "PO1", "net_amount": 76000.0, "subtotal": 100000,
         "paid_amount": 0, "status": "posted", "total_pcs": 10, "nota_aksesoris_dipotong": 14000.0,
         "denda_dipotong": 10000.0,
         "potongan_nota_aksesoris": [{"nomor": "NAC-00001", "jumlah": 14000.0}],
         "potongan_denda": [{"nomor": "DND-CMT-00001", "jumlah": 10000.0}]}
    t = pc.baris_tagihan(b, "v1", "DA")
    assert (t["nilai"], t["upah"], t["potong_nota"], t["denda"]) == (76000.0, 100000.0, 14000.0, 10000.0)
    assert t["nota_nomor"] == ["NAC-00001"] and t["denda_nomor"] == ["DND-CMT-00001"]
    tanpa = pc.baris_tagihan({"id": "b2", "net_amount": 50000.0, "status": "posted"}, "v1", "DA")
    assert (tanpa["upah"], tanpa["potong_nota"], tanpa["denda"], tanpa["nota_nomor"]) == (50000.0, 0.0, 0.0, [])
    jadwal = [{"po_id": "PO1", "vendor_id": "v1", "po_number": "PO-1", "scheduled_amount": 150000, "scheduled_qty": 15}]
    vendors = pc.susun_posisi(jadwal, [t, {**tanpa, "po_id": "PO1"}], {"PO1": {"po_number": "PO-1"}}, {"v1": "CMT A"})
    r = vendors[0]["pos"][0]
    assert (r["setor_qc"], r["upah_qc"], r["potong_nota"], r["denda"]) == (126000.0, 150000.0, 14000.0, 10000.0)
    pc.pasang_nota_menunggu(vendors, [{"invoice_number": "NAC-00002", "po_id": "PO1", "vendor_id": "v1", "balance": 8000},
                                      {"invoice_number": "NAC-00003", "po_id": "PO9", "vendor_id": "v1", "balance": 5000}])
    assert (r["nota_menunggu"], r["nota_menunggu_nomor"]) == (8000.0, ["NAC-00002"])


def test_layar_hutang_menampilkan_potongan_dan_nota_menunggu():
    src = (REPO / "frontend" / "src" / "components" / "erp" / "finance" / "HutangModule.jsx").read_text(encoding="utf-8")
    for frag in ("Potongan nota aksesoris", "Potongan denda", "Tagihan bersih", "upah_qc", "nota_menunggu",
                 "hutang-rincian-pocmt-nota", "ditagih terpisah"):
        assert frag in src, frag


# ══════════════════════════════ mutasi harian (murni) ══════════════════════════════
MAT = {"KCG": {"id": "KCG", "code": "A-KCG", "name": "Kancing", "unit": "pcs", "unit_cost": 50.0},
       "REN": {"id": "REN", "code": "A-REN", "name": "Renda", "unit": "m", "unit_cost": 0}}


def test_batas_periode_wib_dan_pindah_lokasi():
    mulai, akhir = ma.batas_periode(date(2026, 12, 1), date(2026, 12, 14))
    assert mulai == _utc("2026-11-30T17:00:00") and akhir == _utc("2026-12-14T17:00:00")
    assert ma.pindah_lokasi({"move_to": "L2"}) and ma.pindah_lokasi({"move_from": "L1"}) and not ma.pindah_lokasi({})
    assert ma.qty_dokumen({"movement_type": "issue", "qty_signed": -5}) == -5
    assert ma.qty_dokumen({"type": "adjust", "qty": -7}) == -7 and ma.qty_dokumen({"type": "issue", "qty": 3}) == -3
    assert ma.waktu_utc("2026-12-08T07:25:00Z") == _utc("2026-12-08T07:25:00")
    assert ma.waktu_utc(datetime(2026, 12, 8, 7, 25)) == _utc("2026-12-08T07:25:00") and ma.waktu_utc("x") is None


def test_baris_mutasi_dari_mi_dokumen_bernilai_dan_tanpa_dokumen():
    led_mi = {"id": "l1", "op": "issue", "material_id": "KCG", "delta": -432, "qty_after": 68,
              "created_at": _utc("2026-12-08T03:00:00"),
              "ref": {"source": "material_issue", "mi_number": "MI-7", "ref_id": "mi7"}}
    mi = {"id": "mi7", "mi_number": "MI-7", "po_number_snapshot": "PO-UJI-1", "gl_je_number": "JE-DA-1",
          "items": [{"material_id": "KCG", "unit_cost_applied": 55.0}], "issued_by_name": "Rina"}
    r = ma.baris_mutasi(led_mi, MAT["KCG"], mi=mi)
    assert (r["tanggal"], r["jam"], r["jenis"], r["keluar"], r["masuk"]) == ("2026-12-08", "10:00", "keluar", 432.0, 0.0)
    assert (r["dokumen"], r["tujuan"], r["jurnal"], r["nilai"], r["nilai_perkiraan"], r["oleh"]) == (
        "Pengeluaran bahan MI-7", "PO PO-UJI-1", "JE-DA-1", 23760.0, False, "Rina")
    led = {"id": "l2", "op": "issue", "material_id": "KCG", "delta": -10, "created_at": _utc("2026-12-09T01:00:00"),
           "ref": {"source": "accessory"}}
    mv = {"movement_type": "issue", "qty_signed": -10, "value": 500.0, "divisi": "Cutting", "gl_je_number": "JE-DA-2",
          "created_by_name": "Budi"}
    r2 = ma.baris_mutasi(led, MAT["KCG"], mv=mv)
    assert (r2["dokumen"], r2["tujuan"], r2["nilai"], r2["jurnal"]) == ("Pengeluaran aksesoris", "Cutting", 500.0, "JE-DA-2")
    adj = {"id": "l3", "op": "issue", "material_id": "KCG", "delta": -4, "created_at": _utc("2026-12-09T02:00:00"),
           "ref": {"source": "material_adjust", "reason": "DATA REAL"}}
    r3 = ma.baris_mutasi(adj, MAT["KCG"])
    assert (r3["dokumen"], r3["nilai"], r3["nilai_perkiraan"]) == ("Penyesuaian stok · DATA REAL", 200.0, True)
    op = {"id": "l4", "op": "adjust", "material_id": "REN", "delta": 25, "created_at": _utc("2026-12-09T02:00:00"),
          "ref": {"source": "opname", "session_no": "OPN-202612-0001"}}
    r4 = ma.baris_mutasi(op, MAT["REN"])
    assert (r4["jenis"], r4["masuk"], r4["dokumen"], r4["nilai"]) == ("opname", 25.0, "Stok opname OPN-202612-0001", None)
    # tidak ada istilah program yang bocor ke layar
    for x in (r, r2, r3, r4):
        assert "_" not in x["dokumen"]


def test_cocokkan_dokumen_per_material_jumlah_dan_waktu():
    ledger = [{"id": "a", "material_id": "KCG", "delta": -10, "created_at": _utc("2026-12-09T01:00:00")},
              {"id": "b", "material_id": "KCG", "delta": -10, "created_at": _utc("2026-12-09T05:00:00")},
              {"id": "c", "material_id": "REN", "delta": 3, "created_at": _utc("2026-12-09T05:00:00")}]
    docs = [{"material_id": "KCG", "movement_type": "issue", "qty_signed": -10, "created_at": _utc("2026-12-09T05:00:30"),
             "gl_je_number": "JE-B"},
            {"material_id": "KCG", "type": "adjust", "qty": -10, "timestamp": _utc("2026-12-09T01:00:40"),
             "gl_je_number": "JE-A"},
            {"material_id": "REN", "movement_type": "receive", "qty_signed": 3, "created_at": _utc("2026-12-09T09:00:00")}]
    p = ma.cocokkan(ledger, docs)
    assert p["a"]["gl_je_number"] == "JE-A" and p["b"]["gl_je_number"] == "JE-B" and "c" not in p   # REN > 2 menit


def test_ringkas_harian_dan_cek_silang():
    rows = [{"material_id": "KCG", "tanggal": "2026-12-09", "masuk": 0.0, "keluar": 10.0, "nilai": 500.0},
            {"material_id": "KCG", "tanggal": "2026-12-09", "masuk": 100.0, "keluar": 0.0, "nilai": 5000.0},
            {"material_id": "REN", "tanggal": "2026-12-08", "masuk": 0.0, "keluar": 4.0, "nilai": None}]
    h = ma.ringkas_harian(rows)
    assert [d["tanggal"] for d in h] == ["2026-12-09", "2026-12-08"]
    assert (h[0]["baris_keluar"], h[0]["baris_masuk"], h[0]["nilai_keluar"], h[0]["nilai_masuk"]) == (1, 1, 500.0, 5000.0)
    mats = {**MAT, "LBL": {"id": "LBL", "code": "A-LBL", "name": "Label", "unit": "pcs"},
            "TAG": {"id": "TAG", "code": "A-TAG", "name": "Hangtag", "unit": "pcs"}}
    awal = {"KCG": 20.0, "REN": 10.0, "LBL": 5.0, "TAG": 3.0}
    sistem = {"KCG": 110.0, "REN": 5.0, "LBL": 5.0, "TAG": 2.0}
    cek = {x["material_id"]: x for x in ma.cek_silang(mats, awal, rows, sistem)}
    assert (cek["KCG"]["awal"], cek["KCG"]["masuk"], cek["KCG"]["keluar"], cek["KCG"]["akhir"]) == (20.0, 100.0, 10.0, 110.0)
    assert cek["KCG"]["selisih"] == 0.0
    assert cek["REN"]["akhir"] == 6.0 and cek["REN"]["selisih"] == -1.0           # stok berubah tanpa buku stok
    assert "LBL" not in cek                                                      # tidak bergerak & cocok
    assert cek["TAG"]["selisih"] == -1.0 and cek["TAG"]["baris"] == 0             # tak bergerak tapi berselisih
    urut = [x["material_id"] for x in ma.cek_silang(mats, awal, rows, sistem)]
    assert urut[:2] == ["REN", "TAG"]                                             # berselisih di atas
    tanpa = ma.cek_silang(mats, awal, rows, None)                                # periode lampau: tidak dibandingkan
    assert {x["material_id"] for x in tanpa} == {"KCG", "REN"} and all(x["selisih"] is None for x in tanpa)


def test_laporan_menggabung_buku_stok_dokumen_dan_stok_sistem(monkeypatch):
    import core.accessory_stock as acs
    db = FakeDB()
    db.rahaza_materials.docs = [dict(MAT["KCG"], type="accessory"), dict(MAT["REN"], type="accessory"),
                                {"id": "KAIN", "type": "fabric", "code": "K", "name": "Kain"}]
    db.rahaza_stock_ledger.docs = [
        {"id": "l0", "op": "add", "material_id": "KCG", "delta": 30, "created_at": _utc("2026-11-20T01:00:00"), "ref": {}},
        {"id": "l1", "op": "issue", "material_id": "KCG", "delta": -10, "created_at": _utc("2026-12-09T01:00:00"),
         "ref": {"source": "accessory"}},
        {"id": "l2", "op": "reserve", "material_id": "KCG", "delta": -5, "created_at": _utc("2026-12-09T01:10:00"), "ref": {}},
        {"id": "l3", "op": "issue", "material_id": "KCG", "delta": -2, "created_at": _utc("2026-12-09T02:00:00"),
         "ref": {"move_to": "L2"}},
        {"id": "l4", "op": "add", "material_id": "KCG", "delta": 2, "created_at": _utc("2026-12-09T02:00:00"),
         "ref": {"move_from": "L1"}},
        {"id": "l5", "op": "issue", "material_id": "KAIN", "delta": -9, "created_at": _utc("2026-12-09T02:00:00"), "ref": {}}]
    db.rahaza_material_movements.docs = [{"material_id": "KCG", "movement_type": "issue", "qty_signed": -10,
                                          "value": 520.0, "divisi": "Cutting", "gl_je_number": "JE-1",
                                          "created_at": _utc("2026-12-09T01:00:05")}]

    async def agg(pipeline):
        cutoff = pipeline[0]["$match"]["created_at"]["$lt"]
        tot = {}
        for d in db.rahaza_stock_ledger.docs:
            if d["op"] in ma.OP_STOK and d["created_at"] < cutoff and d["material_id"] in ("KCG", "REN"):
                tot[d["material_id"]] = tot.get(d["material_id"], 0) + d["delta"]
        for k, v in tot.items():
            yield {"_id": k, "q": v}
    db.rahaza_stock_ledger.aggregate = agg

    async def stok(_db):
        return {"KCG": 20.0, "REN": 0.0}
    monkeypatch.setattr(acs, "all_accessory_stock", stok)
    out = run(ma.laporan(db, dari=date(2026, 12, 1), sampai=date(2026, 12, 14), today=date(2026, 12, 14)))
    assert [r["id"] for r in out["rows"]] == ["l1"]                      # reserve, pindah lokasi & kain tidak ikut
    r = out["rows"][0]
    assert (r["keluar"], r["nilai"], r["jurnal"], r["tujuan"]) == (10.0, 520.0, "JE-1", "Cutting")
    assert out["cek_dengan_stok_sistem"] and out["cek"][0]["material_id"] == "KCG"
    assert (out["cek"][0]["awal"], out["cek"][0]["akhir"], out["cek"][0]["selisih"]) == (30.0, 20.0, 0.0)
    assert out["per_hari"][0]["tanggal"] == "2026-12-09"
    lalu = run(ma.laporan(db, dari=date(2026, 12, 1), sampai=date(2026, 12, 10), today=date(2026, 12, 14), arah="masuk"))
    assert lalu["rows"] == [] and not lalu["cek_dengan_stok_sistem"]


def test_layar_laporan_aksesoris_mutasi_harian_dan_cek_silang():
    erp = REPO / "frontend" / "src" / "components" / "erp"
    rep = (erp / "AccessoriesReports.jsx").read_text(encoding="utf-8")
    assert "MutasiHarianTab" in rep and "CekSilangTab" in rep and "label: 'Pemakaian'" not in rep
    tab = (erp / "accessory" / "MutasiHarianAksesoris.jsx").read_text(encoding="utf-8")
    for frag in ("/acc/mutasi-harian", "PageLayout", "PeriodPicker", "TombolUnduh", "Cek silang", "Stok sistem"):
        assert frag in tab, frag
    route = (REPO / "backend" / "routes" / "dewi_accessories_valuation.py").read_text(encoding="utf-8")
    assert '@router.get("/mutasi-harian")' in route
