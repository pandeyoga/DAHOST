"""Uji unit HERMETIK — daftar periksa tutup buku (keputusan owner B9a, 30 Nov 2026).

Aturan owner: buku ikut bulan kalender; tanggal 1 tiap divisi menyerahkan laporan + bukti ke Accounting; tanggal 2–5
Accounting mencocokkan rekening koran dan menyelesaikan laporan bulanan. Daftar periksa = 10 pemeriksaan otomatis
(dihitung saat dibaca) + tanda "laporan + bukti diterima" per divisi. Menutup bulan yang belum lengkap tetap boleh,
tetapi wajib alasan (disimpan di periode dan riwayatnya).
Data di bawah ini contoh buatan, bukan data klien.
Jalankan:  cd backend && python -m pytest tests/unit/test_daftar_periksa_tutup_buku.py -q
"""
import asyncio
import os
import sys
from datetime import date

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)
os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "uji")

from fastapi import HTTPException  # noqa: E402

import _fake_mongo as fm  # noqa: E402
from core import tutup_buku as tb  # noqa: E402
from core import tutup_buku_fakta as tbf  # noqa: E402

AKUNTAN = {"id": "u-acc", "name": "Staf Akuntansi", "role": "accounting"}
BULAN = "2026-10"
HARI = date(2026, 11, 3)


def run(c):
    return asyncio.run(c)


class Req(fm.FakeRequest):
    def __init__(self, body=None, query=None, headers=None):
        super().__init__(body)
        self.query_params = dict(query or {})
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}


@pytest.fixture(autouse=True)
def _tanpa_log(monkeypatch):
    import auth

    async def _log(*a, **k):
        return None
    monkeypatch.setattr(auth, "log_activity", _log)


@pytest.fixture(autouse=True)
def _simpanan_bersih():
    """Simpanan sementara fakta (Beranda) dikunci per objek DB — dibersihkan supaya uji tidak saling bocor."""
    tbf.bersihkan_cache()
    yield
    tbf.bersihkan_cache()


def _semua_kosong():
    """Fakta server yang belum memakai modul apa pun (aset, akrual, kas kecil, rekonsiliasi, antar CV kosong)."""
    return {
        "jurnal": {"jumlah": 0, "per_jenis": {}},
        "draf": {"jurnal": 0, "pencairan": {}},
        "bank": {"dipakai": False, "rekening": []},
        "marketplace": {"berlaku": True, "dipakai": False, "toko": []},
        "opname": {"berlaku": True, "dipakai": False, "disetujui": [], "tertunda": [], "dari": "2026-10-25",
                   "sampai": "2026-11-05"},
        "tagihan": {"dipakai": False, "pemasok": 0, "cmt": 0, "nilai": 0.0},
        "kasbon": {"dipakai": False, "kasbon": [], "uang_muka": 0},
        "gaji": {"berlaku": True, "dipakai": False, "run": []},
        "penyusutan": {"aset_dipakai": False, "akrual_dipakai": False, "penyusutan_belum": 0, "akrual_draf": 0,
                       "akrual_belum_balik": 0, "berulang_belum": 0},
        "antar_cv": {"dipakai": False, "seimbang": True, "selisih": []},
        "insentif": {"berlaku": True, "dipakai": False, "status": None},
    }


def _semua_diterima():
    return [{"divisi": k, "diterima": True, "dicatat_oleh_nama": "Staf Akuntansi", "dicatat_pada": "2026-11-01T09:00:00"}
            for k, _ in tb.DIVISI]


def _item(dp, kode):
    return next(i for i in dp["items"] if i["kode"] == kode)


# ══════════════════════════════ fungsi murni ════════════════════════════════════════════
def test_tanggal_target_ikut_bulan_kalender():
    assert tb.tanggal_target("2026-10") == {"serah_divisi": "2026-11-01", "tutup": "2026-11-05"}
    assert tb.tanggal_target("2026-12") == {"serah_divisi": "2027-01-01", "tutup": "2027-01-05"}
    assert tb.label_bulan("2026-10") == "Oktober 2026"
    assert tb.tgl_id("2026-11-05") == "05 Nov 2026"
    with pytest.raises(ValueError):
        tb.rentang("2026-13")


def test_modul_tak_dipakai_terbaca_tidak_ada_data_bukan_gagal():
    dp = tb.susun_daftar(_semua_kosong(), period_code=BULAN, entity="DA", today=HARI, serah=_semua_diterima())
    assert [i["kode"] for i in dp["items"]] == [k for k, _ in tb.PEMERIKSAAN] and len(dp["items"]) == 11
    status = {i["kode"]: i["status"] for i in dp["items"]}
    assert status["jurnal"] == tb.OK and status["draf"] == tb.OK
    for kode in ("bank", "marketplace", "opname", "tagihan", "kasbon", "gaji", "penyusutan", "antar_cv"):
        assert status[kode] == tb.KOSONG, kode
    assert dp["lengkap"] is True and dp["kurang"] == []
    assert dp["ringkas"]["periksa_belum"] == 0 and dp["ringkas"]["divisi_diterima"] == 6
    assert "belum pernah dipakai" in _item(dp, "bank")["keterangan"]


def test_divisi_belum_menyerahkan_membuat_belum_lengkap():
    serah = _semua_diterima()[:4]
    dp = tb.susun_daftar(_semua_kosong(), period_code=BULAN, entity="DA", today=HARI, serah=serah)
    assert dp["lengkap"] is False
    belum = [d["label"] for d in dp["divisi"] if not d["diterima"]]
    assert belum == ["HRD", "Kas"]
    assert "Bukti divisi HRD" in dp["kurang"] and "Bukti divisi Kas" in dp["kurang"]
    assert dp["target"]["serah_lewat"] is True and dp["target"]["tutup_lewat"] is False
    dp2 = tb.susun_daftar(_semua_kosong(), period_code=BULAN, entity="DA", today=date(2026, 11, 6), serah=serah)
    assert dp2["target"]["tutup_lewat"] is True


def test_divisi_tidak_berlaku_dihitung_beres():
    """Keputusan review 30 Nov: status ketiga "Tidak berlaku" (mis. Marketing di CV Sukma) = beres."""
    serah = _semua_diterima()[:3] + [{"divisi": "pengadaan", "status": "tidak_berlaku"},
                                     {"divisi": "hrd", "status": "tidak_berlaku", "catatan": "HR di CV Dewi Aditya"},
                                     {"divisi": "kas", "status": "belum"}]
    dp = tb.susun_daftar(_semua_kosong(), period_code=BULAN, entity="SMU", today=HARI, serah=serah)
    st = {d["kode"]: (d["status"], d["beres"]) for d in dp["divisi"]}
    assert st["hrd"] == ("tidak_berlaku", True) and st["marketing"] == ("diterima", True) and st["kas"] == ("belum", False)
    r = dp["ringkas"]
    assert (r["divisi_diterima"], r["divisi_tidak_berlaku"], r["divisi_beres"]) == (3, 2, 5)
    assert dp["kurang"] == ["Bukti divisi Kas"] and dp["lengkap"] is False
    serah[-1] = {"divisi": "kas", "status": "tidak_berlaku"}
    assert tb.susun_daftar(_semua_kosong(), period_code=BULAN, entity="SMU", today=HARI, serah=serah)["lengkap"] is True


def test_marketplace_hanya_toko_yang_berjualan_wajib_pencairan():
    f = _semua_kosong()
    f["marketplace"] = {"berlaku": True, "dipakai": True, "toko": [
        {"nama": "Toko A", "jumlah": 1, "selisih": 0, "pesanan": True},
        {"nama": "Toko Sepi", "jumlah": 0, "selisih": 0, "pesanan": False}]}
    it = _item(tb.susun_daftar(f, period_code=BULAN, entity="DA", today=HARI), "marketplace")
    assert it["status"] == tb.OK and "tidak ada penjualan" in it["keterangan"] and "Toko Sepi" in it["keterangan"]
    f["marketplace"]["toko"][0] = {"nama": "Toko A", "jumlah": 0, "selisih": 0, "pesanan": True}
    it = _item(tb.susun_daftar(f, period_code=BULAN, entity="DA", today=HARI), "marketplace")
    assert it["status"] == tb.BELUM and "Toko A" in it["keterangan"] and "Toko Sepi" not in it["keterangan"]


def test_gaji_sebelum_run_erp_pertama_tidak_ada_data():
    f = _semua_kosong()
    f["gaji"] = {"berlaku": True, "dipakai": True, "mulai": "2026-12", "run": []}
    it = _item(tb.susun_daftar(f, period_code="2026-11", entity="DA", today=date(2026, 12, 2)), "gaji")
    assert it["status"] == tb.KOSONG and "penggajian ERP belum dipakai" in it["keterangan"]
    it = _item(tb.susun_daftar(f, period_code="2026-12", entity="DA", today=date(2027, 1, 2)), "gaji")
    assert it["status"] == tb.BELUM


def test_temuan_terbaca_dengan_jumlah_dan_tautan():
    f = _semua_kosong()
    f["jurnal"] = {"jumlah": 3, "per_jenis": {"Faktur pemasok": 2, "Tagihan CMT": 1}}
    f["draf"] = {"jurnal": 2, "pencairan": {"kasbon": 1, "klaim": 0}}
    f["bank"] = {"dipakai": True, "rekening": [{"nama": "BCA DA", "selesai": True}, {"nama": "Mandiri DA", "selesai": False}]}
    f["marketplace"] = {"berlaku": True, "dipakai": True, "toko": [
        {"nama": "Toko A", "jumlah": 2, "selisih": 0, "pesanan": True},
        {"nama": "Toko B", "jumlah": 0, "selisih": 0, "pesanan": True},
        {"nama": "Toko C", "jumlah": 1, "selisih": 1, "pesanan": True}]}
    f["opname"] = {**f["opname"], "dipakai": True}
    f["tagihan"] = {"dipakai": True, "pemasok": 1, "cmt": 2, "nilai": 1_500_000.0}
    f["kasbon"] = {"dipakai": True, "kasbon": ["KSB-1 Budi"], "uang_muka": 1}
    f["gaji"] = {"berlaku": True, "dipakai": True, "run": [{"nomor": "PR-1", "status": "checked", "label": "Dicek Accounting"}]}
    f["penyusutan"] = {"aset_dipakai": True, "akrual_dipakai": True, "penyusutan_belum": 2, "akrual_draf": 1,
                       "akrual_belum_balik": 1, "berulang_belum": 0}
    f["antar_cv"] = {"dipakai": True, "seimbang": False, "selisih": [{"label": "Hutang DA ke Sukma", "selisih": 250_000.0}]}
    f["insentif"] = {"berlaku": True, "dipakai": True, "status": "draf"}
    dp = tb.susun_daftar(f, period_code=BULAN, entity="DA", today=HARI, serah=_semua_diterima())
    assert all(i["status"] == tb.BELUM for i in dp["items"]), [(i["kode"], i["status"]) for i in dp["items"]]
    assert dp["lengkap"] is False and dp["ringkas"]["periksa_belum"] == 11
    j = _item(dp, "jurnal")
    assert j["jumlah"] == 3 and "Faktur pemasok 2" in j["keterangan"]
    d = _item(dp, "draf")
    assert d["jumlah"] == 3 and "1 kasbon disetujui HR belum dicairkan" in d["keterangan"]
    assert [t["modul"] for t in d["tautan"]] == ["fin-journal-hub", "fin-kasbon"]
    assert j["tautan"][0] == {"label": "Belum masuk jurnal", "modul": "fin-journal-hub", "tab": "tertunda"}
    assert "Mandiri DA" in _item(dp, "bank")["keterangan"] and _item(dp, "bank")["jumlah"] == 1
    mp = _item(dp, "marketplace")
    assert "Toko B" in mp["keterangan"] and "1 pencairan" in mp["keterangan"] and mp["jumlah"] == 2
    assert "25 Okt 2026" in _item(dp, "opname")["keterangan"] and "Portal Gudang" in _item(dp, "opname")["petunjuk"]
    assert _item(dp, "gaji")["petunjuk"] and "Dicek Accounting" in _item(dp, "gaji")["keterangan"]
    assert _item(dp, "antar_cv")["tautan"][0]["modul"] == "fin-saldo-antar-cv"
    assert "Rekonsiliasi bank" in dp["kurang"]


def test_opname_dan_gaji_beres():
    f = _semua_kosong()
    f["opname"] = {**f["opname"], "dipakai": True, "disetujui": [{"nomor": "OPN-202610-0001", "tanggal": "2026-10-31",
                                                                    "cakupan": "GDG — Gudang"}]}
    f["gaji"] = {"berlaku": True, "dipakai": True, "run": [{"nomor": "PR-1", "status": "finalized", "label": "Final"}]}
    dp = tb.susun_daftar(f, period_code=BULAN, entity="DA", today=HARI, serah=[])
    assert _item(dp, "opname")["status"] == tb.OK and "OPN-202610-0001" in _item(dp, "opname")["keterangan"]
    assert _item(dp, "gaji")["status"] == tb.OK
    f["gaji"]["run"] = []
    assert _item(tb.susun_daftar(f, period_code=BULAN, entity="DA", today=HARI), "gaji")["status"] == tb.BELUM


def test_cv_sukma_modul_milik_dewi_aditya_tidak_berlaku():
    f = _semua_kosong()
    for k in ("marketplace", "opname", "gaji"):
        f[k] = {**f[k], "berlaku": False}
    dp = tb.susun_daftar(f, period_code=BULAN, entity="SMU", today=HARI, serah=_semua_diterima())
    for k in ("marketplace", "opname", "gaji"):
        it = _item(dp, k)
        assert it["status"] == tb.KOSONG and "CV Dewi Aditya" in it["keterangan"], k
    assert dp["entity_label"] == "CV Sukma"


def test_galat_sumber_tidak_dianggap_beres():
    f = _semua_kosong()
    f["bank"] = {"galat": True}
    it = _item(tb.susun_daftar(f, period_code=BULAN, entity="DA", today=HARI, serah=_semua_diterima()), "bank")
    assert it["status"] == tb.BELUM and "gagal" in it["keterangan"]


# ══════════════════════════════ pengumpulan fakta (FakeDB) ═══════════════════════════════════
def _db():
    return fm.FakeDB()


def test_fakta_draf_jurnal_per_bulan_dan_cv():
    db = _db()
    db.rahaza_journal_entries.docs = [
        {"id": "j1", "status": "draft", "date": "2026-10-12", "entity": "DA"},
        {"id": "j2", "status": "draft", "date": "2026-10-20"},                     # lama tanpa CV = DA
        {"id": "j3", "status": "draft", "date": "2026-11-02", "entity": "DA"},     # bulan lain
        {"id": "j4", "status": "draft", "date": "2026-10-05", "entity": "SMU"},    # CV lain
        {"id": "j5", "status": "posted", "date": "2026-10-05", "entity": "DA"},
    ]
    db.dewi_kasbon_requests.docs = [
        {"id": "k1", "status": "hr_approved", "created_at": "2026-10-28T03:00:00+00:00"},
        {"id": "k2", "status": "hr_approved", "created_at": "2026-11-02T03:00:00+00:00"},   # sesudah akhir bulan
    ]
    f = run(tbf.kumpulkan_fakta(db, BULAN, "DA"))
    assert f["draf"]["jurnal"] == 2
    assert sum(f["draf"]["pencairan"].values()) == 1
    assert run(tbf.kumpulkan_fakta(db, BULAN, "SMU"))["draf"]["jurnal"] == 1


def test_fakta_rekonsiliasi_bank():
    db = _db()
    db.rahaza_cash_accounts.docs = [
        {"id": "b1", "name": "BCA DA", "type": "bank", "active": True},
        {"id": "b2", "name": "Mandiri DA", "type": "bank", "active": True, "entity": "DA"},
        {"id": "b3", "name": "BCA Sukma", "type": "bank", "active": True, "entity": "SMU"},
        {"id": "c1", "name": "Kas kecil", "type": "cash", "active": True},
    ]
    assert run(tbf.kumpulkan_fakta(db, BULAN, "DA"))["bank"]["dipakai"] is False
    db.bank_recon_sessions.docs = [{"id": "s1", "period": BULAN, "cash_account_id": "b1", "status": "approved"},
                                   {"id": "s2", "period": BULAN, "cash_account_id": "b2", "status": "draft"}]
    bank = run(tbf.kumpulkan_fakta(db, BULAN, "DA"))["bank"]
    assert bank["dipakai"] is True
    assert sorted((r["nama"], r["selesai"]) for r in bank["rekening"]) == [("BCA DA", True), ("Mandiri DA", False)]
    rows = run(tbf.rekening_bank(db, BULAN, "SMU"))
    assert [(r["nama"], r["selesai"]) for r in rows] == [("BCA Sukma", False)]


def test_fakta_marketplace_per_toko():
    db = _db()
    db.marketing_platform_accounts.docs = [
        {"id": "t1", "account_name": "Toko A", "platform": "shopee", "status": "active", "created_at": "2026-09-01"},
        {"id": "t2", "account_name": "Toko B", "platform": "tiktokshop", "status": "active"},
        {"id": "t3", "account_name": "Toko Lama", "platform": "shopee", "status": "inactive"},
        {"id": "t4", "account_name": "Toko Baru", "platform": "shopee", "status": "active", "created_at": "2026-11-10"},
    ]
    db.marketing_settlements.docs = [
        {"id": "s1", "account_id": "t1", "settlement_date": "2026-10-15", "math_verified": True},
        {"id": "s2", "account_id": "t1", "settlement_date": "2026-10-30", "math_verified": False},
        {"id": "s3", "account_id": "t2", "settlement_date": "2026-09-30", "math_verified": True},
    ]
    db.marketing_platform_accounts.docs.append(
        {"id": "t5", "account_name": "Toko Sepi", "platform": "shopee", "status": "active"})
    # pesanan impor (jam dinding WIB berlabel UTC — core.ukuran_penjualan): t2 berjualan Oktober, t5 hanya pesanan
    # batal / belum dibayar / bulan lain / input manual → tidak wajib ada pencairan
    db.marketing_orders.docs = [
        {"id": "o1", "account_id": "t2", "order_date": "2026-10-12 10:00:00", "status": "completed"},
        {"id": "o2", "account_id": "t5", "order_date": "2026-10-12 10:00:00", "status": "cancelled"},
        {"id": "o3", "account_id": "t5", "order_date": "2026-10-13 10:00:00", "status": "new"},
        {"id": "o4", "account_id": "t5", "order_date": "2026-11-01 08:00:00", "status": "completed"},
        {"id": "o5", "account_id": "t5", "order_date": "2026-10-14 08:00:00", "status": "completed",
         "_source_type": "manual_input"},
    ]
    mp = run(tbf.kumpulkan_fakta(db, BULAN, "DA"))["marketplace"]
    assert mp["berlaku"] and mp["dipakai"]
    assert sorted((t["nama"], t["jumlah"], t["selisih"], t["pesanan"]) for t in mp["toko"]) == [
        ("Toko A", 2, 1, False), ("Toko B", 0, 0, True), ("Toko Sepi", 0, 0, False)]
    assert run(tbf.kumpulkan_fakta(db, BULAN, "SMU"))["marketplace"]["berlaku"] is False


def test_fakta_opname_jendela_akhir_bulan():
    db = _db()
    db.wh_opname3_sessions.docs = [
        {"id": "o0", "engine": "k9", "mode": "opening", "status": "approved", "count_date": "2026-10-31",
         "session_no": "OPN-STOK-AWAL"},
        {"id": "o1", "engine": "k9", "mode": "full", "status": "approved", "count_date": "2026-10-15",
         "session_no": "OPN-TENGAH"},
    ]
    op = run(tbf.kumpulkan_fakta(db, BULAN, "DA"))["opname"]
    assert op["dipakai"] is True and op["disetujui"] == [] and (op["dari"], op["sampai"]) == ("2026-10-25", "2026-11-05")
    db.wh_opname3_sessions.docs += [
        {"id": "o2", "engine": "k9", "mode": "full", "status": "approved", "count_date": "2026-11-01",
         "session_no": "OPN-202611-0001", "scope_label": "GDG — Gudang Utama"},
        {"id": "o3", "engine": "k9", "mode": "cycle", "status": "submitted", "count_date": "2026-10-31",
         "session_no": "OPN-202610-0009", "scope_label": "AKS — Ruang Aksesoris"},
    ]
    op = run(tbf.kumpulkan_fakta(db, BULAN, "DA"))["opname"]
    assert [s["nomor"] for s in op["disetujui"]] == ["OPN-202611-0001"]
    assert [s["nomor"] for s in op["tertunda"]] == ["OPN-202610-0009"]


def test_fakta_opname_ikut_tanggal_transaksi():
    """Dihitung 1 Nov tetapi bertanggal transaksi "per 30 Sep" → milik September, bukan Oktober."""
    db = _db()
    db.wh_opname3_sessions.docs = [
        {"id": "o1", "engine": "k9", "mode": "full", "status": "approved", "count_date": "2026-11-01",
         "tanggal_transaksi": "2026-09-30", "session_no": "OPN-PER-30SEP"},
        {"id": "o2", "engine": "k9", "mode": "full", "status": "approved", "count_date": "2026-11-20",
         "tanggal_transaksi": "2026-10-31", "session_no": "OPN-PER-31OKT"},
    ]
    op = run(tbf.kumpulkan_fakta(db, BULAN, "DA"))["opname"]
    assert [(s["nomor"], s["tanggal"]) for s in op["disetujui"]] == [("OPN-PER-31OKT", "2026-10-31")]
    sep = run(tbf.kumpulkan_fakta(db, "2026-09", "DA"))["opname"]
    assert [s["nomor"] for s in sep["disetujui"]] == ["OPN-PER-30SEP"]


def test_fakta_tagihan_pemasok_dan_cmt_belum_dijurnal():
    db = _db()
    db.rahaza_ap_invoices.docs = [
        {"id": "a1", "issue_date": "2026-10-10", "status": "draft", "total": 1_000_000},
        {"id": "a2", "issue_date": "2026-10-11", "status": "sent", "gl_je_id": "je1", "total": 500_000},
        {"id": "a3", "issue_date": "2026-10-12", "status": "cancelled", "total": 9},
        {"id": "a4", "issue_date": "2026-10-13", "status": "draft", "entity": "SMU", "total": 7},
    ]
    db.production_pos.docs = [{"id": "po-mkl", "business_type": "maklon"}, {"id": "po-int", "business_type": "internal"}]
    db.dewi_cmt_payments.docs = [
        {"id": "c1", "status": "draft", "po_id": "po-int", "issue_date": "2026-10-20", "net_amount": 300_000},
        {"id": "c2", "status": "draft", "po_id": "po-mkl", "issue_date": "2026-10-21", "net_amount": 200_000},
        {"id": "c3", "status": "posted", "po_id": "po-int", "issue_date": "2026-10-22", "gl_je_id": "je9"},
    ]
    t = run(tbf.kumpulkan_fakta(db, BULAN, "DA"))["tagihan"]
    assert (t["dipakai"], t["pemasok"], t["cmt"], t["nilai"]) == (True, 1, 1, 1_300_000.0)
    t2 = run(tbf.kumpulkan_fakta(db, BULAN, "SMU"))["tagihan"]
    assert (t2["pemasok"], t2["cmt"]) == (1, 1)


def test_fakta_kasbon_dan_uang_muka_lewat_jatuh_tempo():
    db = _db()
    db.dewi_kasbon_requests.docs = [
        {"id": "k1", "request_number": "KSB-1", "employee_name": "Budi", "type": "kasbon", "status": "disbursed",
         "outstanding_balance": 500_000, "deduction_start_period": "2026-10"},
        {"id": "k2", "request_number": "PJM-1", "employee_name": "Sari", "type": "pinjaman", "status": "disbursed",
         "outstanding_balance": 900_000, "deduction_start_period": "2026-09", "installment_count": 3},  # lunas Nov
        {"id": "k3", "request_number": "KSB-2", "employee_name": "Tono", "type": "kasbon", "status": "paid_off",
         "outstanding_balance": 0, "deduction_start_period": "2026-10"},
    ]
    db.rahaza_petty_cash_txns.docs = [
        {"id": "u1", "txn_type": "advance", "open_amount": 100_000, "due_date": "2026-10-30"},
        {"id": "u2", "txn_type": "advance", "open_amount": 100_000, "due_date": "2026-11-10"},
    ]
    k = run(tbf.kumpulkan_fakta(db, BULAN, "DA"))["kasbon"]
    assert k["dipakai"] is True and k["kasbon"] == ["KSB-1 Budi"] and k["uang_muka"] == 1


def test_fakta_gaji_bulan_run_dari_period_to():
    db = _db()
    db.rahaza_payroll_runs.docs = [
        {"id": "r1", "run_number": "PR-OKT", "period_from": "2026-09-26", "period_to": "2026-10-25", "status": "checked"},
        {"id": "r2", "run_number": "PR-NOV", "period_from": "2026-10-26", "period_to": "2026-11-25", "status": "draft"},
        {"id": "r3", "run_number": "PR-BATAL", "period_from": "2026-09-26", "period_to": "2026-10-25", "status": "cancelled"},
    ]
    g = run(tbf.kumpulkan_fakta(db, BULAN, "DA"))["gaji"]
    assert g["dipakai"] and [(r["nomor"], r["status"]) for r in g["run"]] == [("PR-OKT", "checked")]
    assert g["run"][0]["label"] == "Dicek Accounting"
    assert run(tbf.kumpulkan_fakta(db, BULAN, "SMU"))["gaji"]["berlaku"] is False


def test_fakta_penyusutan_dan_akrual():
    db = _db()
    db.rahaza_fixed_assets.docs = [{"id": "fa1", "status": "active", "entity": "DA"},
                                   {"id": "fa2", "status": "disposed", "entity": "DA"}]
    db.rahaza_depr_schedules.docs = [
        {"id": "d1", "asset_id": "fa1", "period": BULAN, "posted": False, "depr_amount": 100_000},
        {"id": "d2", "asset_id": "fa1", "period": "2026-11", "posted": False, "depr_amount": 100_000},
        {"id": "d3", "asset_id": "fa2", "period": BULAN, "posted": False, "depr_amount": 100_000},
    ]
    db.rahaza_accruals.docs = [
        {"id": "ac1", "period": BULAN, "status": "draft", "entity": "DA"},
        {"id": "ac2", "period": "2026-09", "status": "posted", "entity": "DA"},
        {"id": "ac3", "period": "2026-09", "status": "reversed", "entity": "DA"},
        {"id": "tpl", "period": "2026-08", "status": "posted", "entity": "DA", "is_recurring": True},
    ]
    p = run(tbf.kumpulkan_fakta(db, BULAN, "DA"))["penyusutan"]
    assert (p["aset_dipakai"], p["akrual_dipakai"]) == (True, True)
    assert (p["penyusutan_belum"], p["akrual_draf"], p["akrual_belum_balik"], p["berulang_belum"]) == (1, 1, 1, 1)


def test_fakta_jurnal_tertunda_disaring_bulan_dan_cv():
    db = _db()
    db.rahaza_ap_invoices.docs = [
        {"id": "a1", "invoice_number": "AP-1", "issue_date": "2026-10-10", "invoice_date": "2026-10-10",
         "status": "sent", "post_error": "mapping CoA missing"},
        {"id": "a2", "invoice_number": "AP-2", "invoice_date": "2026-11-10", "status": "sent", "post_error": "x"},
    ]
    j = run(tbf.kumpulkan_fakta(db, BULAN, "DA"))["jurnal"]
    assert j["jumlah"] == 1 and j["per_jenis"] == {"Faktur pemasok": 1}


def test_fakta_jurnal_tertunda_tagihan_cmt_ikut_cv_po_dan_tanggal_wib():
    """Tagihan CMT tidak punya field entity: CV dari PO-nya (maklon → CV Sukma), tanggal = tanggal WIB created_at."""
    from datetime import datetime, timezone
    db = _db()
    db.production_pos.docs = [{"id": "po-mkl", "business_type": "maklon"}, {"id": "po-int", "business_type": "internal"}]
    db.dewi_maklon_pos.docs = [{"id": "mpo-1"}]
    db.dewi_cmt_payments.docs = [
        {"id": "c1", "payment_code": "CMT-1", "status": "draft", "po_id": "po-mkl",
         "created_at": datetime(2026, 10, 10, 3, 0, tzinfo=timezone.utc)},
        {"id": "c2", "payment_code": "CMT-2", "status": "draft", "po_id": "po-int",
         "created_at": datetime(2026, 10, 11, 3, 0, tzinfo=timezone.utc)},
        {"id": "c3", "payment_code": "CMT-3", "status": "draft", "po_id": "mpo-1",       # hanya di Portal Maklon
         "created_at": datetime(2026, 10, 12, 3, 0, tzinfo=timezone.utc)},
        {"id": "c4", "payment_code": "CMT-4", "status": "draft", "po_id": "po-int",      # 31 Okt 20:00 UTC = 1 Nov WIB
         "created_at": datetime(2026, 10, 31, 20, 0, tzinfo=timezone.utc)},
    ]
    db.dewi_cmt_disbursements.docs = [
        {"id": "d1", "payment_id": "c1", "payment_code": "CMT-1", "payment_date": "2026-10-20", "post_error": "x",
         "status": "posted", "amount": 5},
    ]
    da = run(tbf.kumpulkan_fakta(db, BULAN, "DA"))["jurnal"]
    smu = run(tbf.kumpulkan_fakta(db, BULAN, "SMU"))["jurnal"]
    assert da["per_jenis"] == {"Tagihan CMT": 1}, da
    assert smu["per_jenis"] == {"Tagihan CMT": 2, "Pembayaran CMT": 1}, smu
    assert run(tbf.kumpulkan_fakta(db, "2026-11", "DA"))["jurnal"]["per_jenis"] == {"Tagihan CMT": 1}


def test_fakta_tagihan_cmt_dibaca_dengan_saringan_tanggal():
    db = _db()
    kueri = []
    asli = db.dewi_cmt_payments.find

    def mata(q=None, proj=None):
        kueri.append(q)
        return asli(q, proj)
    db.dewi_cmt_payments.find = mata
    db.dewi_cmt_payments.docs = [{"id": "c1", "status": "draft", "issue_date": "2026-03-01"}]
    run(tbf.kumpulkan_fakta(db, BULAN, "DA"))
    q = next(k for k in kueri if "gl_je_id" in str(k))
    assert "2026-10" in str(q), q          # tagihan bulan lain tidak dimuat dari basis data


def test_fakta_gaji_bulan_pertama_run_erp():
    db = _db()
    db.rahaza_payroll_runs.docs = [
        {"id": "r0", "run_number": "PR-UJI", "period_to": "2026-10-25", "status": "cancelled"},
        {"id": "r1", "run_number": "PR-DES", "period_from": "2026-11-26", "period_to": "2026-12-25", "status": "draft"},
    ]
    g = run(tbf.kumpulkan_fakta(db, "2026-11", "DA"))["gaji"]
    assert g["mulai"] == "2026-12" and g["run"] == []
    dp = tb.susun_daftar(run(tbf.kumpulkan_fakta(db, "2026-11", "DA")), period_code="2026-11", entity="DA",
                         today=date(2026, 12, 2))
    assert _item(dp, "gaji")["status"] == tb.KOSONG


def test_pengingat_beranda_murah_antar_cv_sekali_dan_tersimpan(monkeypatch):
    from core import intercompany
    tbf.bersihkan_cache()
    db = _db()
    db.rahaza_periods.docs = [{"id": "a", "entity": "DA", "period_code": "2026-10", "status": "open"},
                              {"id": "b", "entity": "SMU", "period_code": "2026-10", "status": "open"}]
    panggil = {"antar": 0, "fakta": 0}
    asli_br, asli_kf = intercompany.balance_report, tbf.kumpulkan_fakta

    async def br(*a, **k):
        panggil["antar"] += 1
        return await asli_br(*a, **k)

    async def kf(*a, **k):
        panggil["fakta"] += 1
        return await asli_kf(*a, **k)
    monkeypatch.setattr(intercompany, "balance_report", br)
    monkeypatch.setattr(tbf, "kumpulkan_fakta", kf)
    out = run(tbf.pengingat(db, date(2026, 11, 2), "ALL"))
    assert sorted(x["key"] for x in out) == ["tutup_buku_DA", "tutup_buku_SMU"]
    assert panggil == {"antar": 1, "fakta": 2}
    run(tbf.pengingat(db, date(2026, 11, 2), "ALL"))          # Beranda dibuka lagi: dari simpanan sementara
    assert panggil == {"antar": 1, "fakta": 2}
    # tanda divisi selalu dibaca segar (bukan dari simpanan)
    db.finance_tutup_buku_serah.docs = [{"entity": "DA", "period_code": "2026-10", "divisi": k, "status": "diterima"}
                                        for k, _ in tb.DIVISI]
    da = [x for x in run(tbf.pengingat(db, date(2026, 11, 2), "ALL")) if x["key"] == "tutup_buku_DA"][0]
    assert da["count"] == 1 and "siap ditutup" in da["label"]
    tbf.bersihkan_cache()


def test_fakta_antar_cv_kosong_bila_tidak_ada_jurnal():
    f = run(tbf.kumpulkan_fakta(_db(), BULAN, "DA"))
    assert f["antar_cv"]["dipakai"] is False
    dp = tb.susun_daftar(f, period_code=BULAN, entity="DA", today=HARI, serah=_semua_diterima())
    assert dp["lengkap"] is True, dp["kurang"]


# ══════════════════════════════ endpoint ═══════════════════════════════════════════════════
@pytest.fixture
def api(monkeypatch):
    import routes.rahaza_periods as rper
    db = _db()
    db.rahaza_periods.docs = [{"id": "p10", "entity": "DA", "period_code": BULAN, "year": 2026, "month": 10,
                               "status": "open"},
                              {"id": "p10s", "entity": "SMU", "period_code": BULAN, "year": 2026, "month": 10,
                               "status": "open"}]

    async def _auth(_req):
        return dict(AKUNTAN)

    async def _noop(*a, **k):
        return None
    monkeypatch.setattr(rper, "get_db", lambda: db)
    monkeypatch.setattr(rper, "_require_fin_mgr", _auth)
    monkeypatch.setattr(rper, "require_auth", _auth)
    monkeypatch.setattr(rper, "log_activity", _noop)
    from utils import waktu
    monkeypatch.setattr(waktu, "today_wib", lambda: HARI)
    return rper, db


def test_api_daftar_periksa_dan_tanda_divisi(api):
    rper, db = api
    dp = run(rper.daftar_periksa(BULAN, Req()))
    assert dp["entity"] == "DA" and dp["label"] == "Oktober 2026" and len(dp["divisi"]) == 6
    assert dp["target"] == {"serah_divisi": "2026-11-01", "tutup": "2026-11-05", "serah_lewat": True,
                            "tutup_lewat": False}
    out = run(rper.tandai_divisi(BULAN, "gudang", Req({"diterima": True, "catatan": "Laporan stok + foto opname"})))
    assert out["divisi"]["diterima"] is True and out["divisi"]["dicatat_oleh_nama"] == "Staf Akuntansi"
    doc = db.finance_tutup_buku_serah.docs[0]
    assert (doc["entity"], doc["period_code"], doc["divisi"], doc["catatan"]) == ("DA", BULAN, "gudang",
                                                                                  "Laporan stok + foto opname")
    assert doc["dicatat_pada"] and len(doc["riwayat"]) == 1
    run(rper.tandai_divisi(BULAN, "gudang", Req({"diterima": False})))
    doc = db.finance_tutup_buku_serah.docs[0]
    assert doc["diterima"] is False and len(doc["riwayat"]) == 2 and len(db.finance_tutup_buku_serah.docs) == 1
    # tanda per CV: CV Sukma terpisah
    run(rper.tandai_divisi(BULAN, "kas", Req({"diterima": True}, headers={"X-CV": "SMU"})))
    smu = run(rper.daftar_periksa(BULAN, Req(headers={"X-CV": "SMU"})))
    assert [d["kode"] for d in smu["divisi"] if d["diterima"]] == ["kas"]
    with pytest.raises(HTTPException) as e:
        run(rper.tandai_divisi(BULAN, "keuangan", Req({"diterima": True})))
    assert e.value.status_code == 400
    with pytest.raises(HTTPException) as e:
        run(rper.daftar_periksa(BULAN, Req(headers={"X-CV": "ALL"})))
    assert e.value.status_code == 400 and "per CV" in e.value.detail


def test_api_tanda_ditolak_di_periode_terkunci(api):
    rper, db = api
    db.rahaza_periods.docs[0]["status"] = "locked"
    with pytest.raises(HTTPException) as e:
        run(rper.tandai_divisi(BULAN, "gudang", Req({"diterima": True})))
    assert e.value.status_code == 409


def test_api_divisi_tidak_berlaku_dicatat_dan_menutup_lengkap(api):
    rper, db = api
    hdr = {"X-CV": "SMU"}
    out = run(rper.tandai_divisi(BULAN, "marketing", Req({"status": "tidak_berlaku", "catatan": "Toko milik DA"},
                                                           headers=hdr)))
    assert out["divisi"]["status"] == "tidak_berlaku" and out["divisi"]["diterima"] is False
    doc = db.finance_tutup_buku_serah.docs[0]
    assert (doc["entity"], doc["status"], doc["dicatat_oleh_nama"]) == ("SMU", "tidak_berlaku", "Staf Akuntansi")
    assert doc["riwayat"][-1]["status"] == "tidak_berlaku"
    for kode in ("gudang", "produksi", "pengadaan", "hrd"):
        run(rper.tandai_divisi(BULAN, kode, Req({"status": "tidak_berlaku"}, headers=hdr)))
    run(rper.tandai_divisi(BULAN, "kas", Req({"status": "diterima"}, headers=hdr)))
    dp = run(rper.daftar_periksa(BULAN, Req(headers=hdr)))
    assert dp["lengkap"] is True and dp["ringkas"]["divisi_beres"] == 6
    assert run(rper.close_period(BULAN, Req(headers=hdr)))["daftar_periksa_lengkap"] is True
    with pytest.raises(HTTPException) as e:
        run(rper.tandai_divisi(BULAN, "kas", Req({"status": "lupa"}, headers=hdr)))
    assert e.value.status_code == 400


def test_api_tutup_belum_lengkap_wajib_alasan_dan_tercatat(api):
    rper, db = api
    with pytest.raises(HTTPException) as e:
        run(rper.close_period(BULAN, Req()))
    assert e.value.status_code == 400 and "alasan" in e.value.detail.lower()
    assert db.rahaza_periods.docs[0]["status"] == "open"
    out = run(rper.close_period(BULAN, Req({"alasan": "Bukti Kas menyusul, laporan bulanan harus terkirim"})))
    assert out["status"] == "closed" and out["daftar_periksa_lengkap"] is False
    per = db.rahaza_periods.docs[0]
    assert per["status"] == "closed" and per["close_reason"].startswith("Bukti Kas menyusul")
    assert "Bukti divisi Kas" in per["close_incomplete"]
    h = per["history"][-1]
    assert h["aksi"] == "tutup" and h["alasan"] == per["close_reason"] and h["oleh_nama"] == "Staf Akuntansi"
    assert h["lengkap"] is False and "Bukti divisi Kas" in h["belum"]
    run(rper.reopen_period(BULAN, Req()))
    per = db.rahaza_periods.docs[0]
    assert per["status"] == "open" and [x["aksi"] for x in per["history"]] == ["tutup", "buka"]
    assert per.get("close_reason") is None
    # daftar periksa menampilkan riwayat periode
    assert [x["aksi"] for x in run(rper.daftar_periksa(BULAN, Req()))["riwayat"]] == ["tutup", "buka"]


def test_api_tutup_lengkap_tanpa_alasan(api):
    rper, db = api
    for kode, _ in tb.DIVISI:
        run(rper.tandai_divisi(BULAN, kode, Req({"diterima": True})))
    out = run(rper.close_period(BULAN, Req()))
    assert out["status"] == "closed" and out["daftar_periksa_lengkap"] is True
    per = db.rahaza_periods.docs[0]
    assert per["history"][-1]["lengkap"] is True and not per.get("close_reason")
    # CV Sukma tidak ikut tertutup
    assert db.rahaza_periods.docs[1]["status"] == "open"


# ══════════════════════════════ Beranda Keuangan ═══════════════════════════════════════════
def _todo(db, today, entity="DA"):
    from routes import finance_home as fh
    ar = {"overdue_count": 0, "overdue": 0, "due_7d_count": 0, "due_7d": 0}
    ap = {**ar, "unposted_cmt_count": 0, "unposted_cmt": 0}
    return run(fh._todo(db, today, ar, ap, entity))


def test_beranda_pengingat_dari_tanggal_satu_sampai_bulan_lalu_ditutup():
    db = _db()
    db.rahaza_periods.docs = [{"id": "p9", "entity": "DA", "period_code": "2026-09", "status": "open"},
                              {"id": "p10", "entity": "DA", "period_code": "2026-10", "status": "open"},
                              {"id": "p11", "entity": "DA", "period_code": "2026-11", "status": "open"}]
    items = {t["key"]: t for t in _todo(db, date(2026, 11, 1))}
    tb_item = items["tutup_buku"]
    assert tb_item["module"] == "fin-acctg-adjust-hub" and tb_item["tab"] == "periods"
    assert "2026-10" in tb_item["label"] and "05 Nov 2026" in tb_item["label"]
    assert tb_item["count"] == 6 and tb_item["level"] == "warning"      # 6 divisi belum menyerahkan bukti
    assert items["period"]["count"] == 1 and "sebelum 2026-10" in items["period"]["label"]  # tidak dobel
    assert {t["key"]: t for t in _todo(db, date(2026, 11, 6))}["tutup_buku"]["level"] == "danger"
    db.rahaza_periods.docs[1]["status"] = "closed"
    assert "tutup_buku" not in {t["key"] for t in _todo(db, date(2026, 11, 2))}


# ── 7 Des 2026: butir "Insentif Marketing disetujui" (core.insentif_marketing) ──
def test_insentif_marketing_butir_daftar_periksa():
    f = _semua_kosong()
    it = _item(tb.susun_daftar(f, period_code=BULAN, entity="DA", today=HARI), "insentif")
    assert it["status"] == tb.KOSONG
    f["insentif"] = {"berlaku": True, "dipakai": True, "status": None}
    it = _item(tb.susun_daftar(f, period_code=BULAN, entity="DA", today=HARI), "insentif")
    assert it["status"] == tb.BELUM and "belum dihitung" in it["keterangan"]
    assert it["tautan"][0]["modul"] == "marketing-incentive"
    f["insentif"]["status"] = "draf"
    it = _item(tb.susun_daftar(f, period_code=BULAN, entity="DA", today=HARI), "insentif")
    assert it["status"] == tb.BELUM and "draf" in it["keterangan"]
    f["insentif"]["status"] = "disetujui"
    assert _item(tb.susun_daftar(f, period_code=BULAN, entity="DA", today=HARI), "insentif")["status"] == tb.OK
    f["insentif"] = {"berlaku": False}
    it = _item(tb.susun_daftar(f, period_code=BULAN, entity="SMU", today=HARI), "insentif")
    assert it["status"] == tb.KOSONG and "CV Dewi Aditya" in it["keterangan"]


def test_fakta_insentif_marketing():
    db = _db()
    assert run(tbf._insentif(db, "2026-11", "SMU")) == {"berlaku": False}
    assert run(tbf._insentif(db, "2026-11", "DA")) == {"berlaku": True, "dipakai": False, "status": None}
    db.marketing_incentive_schemes.docs = [{"id": "s1", "aktif": True}]
    db.marketing_incentive_batches.docs = [{"id": "b1", "periode": "2026-11", "status": "draf"}]
    assert run(tbf._insentif(db, "2026-11", "DA")) == {"berlaku": True, "dipakai": True, "status": "draf"}
    assert run(tbf._insentif(db, "2026-10", "DA"))["status"] is None
