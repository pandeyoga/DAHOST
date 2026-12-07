"""Layanan Insentif & bonus Marketing + centang modul sendiri (keputusan pengguna 7 Des 2026)."""
import asyncio
import os
from datetime import date

import pytest
from fastapi import HTTPException

os.environ.setdefault("JWT_SECRET", "uji-hermetik-secret")

from core.insentif_marketing import batch as B  # noqa: E402
from data import module_catalog as mc  # noqa: E402
from routes import marketing_incentive as mi  # noqa: E402
from tests.unit._fake_mongo import FakeDB  # noqa: E402

P = "/api/marketing/incentive"
SPV = {"id": "u-spv", "name": "SPV Uji", "role": "spv_marketing"}


def run(c):
    return asyncio.run(c)


@pytest.mark.parametrize("method,path,aksi", [
    ("GET", f"{P}/skema", "view"),
    ("POST", f"{P}/skema", "create"),
    ("PUT", f"{P}/skema/s1", "edit"),
    ("DELETE", f"{P}/skema/s1", "delete"),
    ("GET", f"{P}/pilihan", "view"),
    ("GET", f"{P}/periode", "view"),
    ("GET", f"{P}/batch/2026-11", "view"),
    ("POST", f"{P}/batch/2026-11/hitung", "create"),
    ("POST", f"{P}/batch/2026-11/setujui", "approve"),
])
def test_rute_milik_modul_insentif(method, path, aksi):
    mod, act = mc.resolve(method, path)
    assert (mod["id"], act) == ("mkt_incentive", aksi)


def test_modul_dicentang_sendiri():
    m = mc.MODULE_BY_ID["mkt_incentive"]
    assert m["portal"] == "toko" and "marketing-incentive" in m["menus"]
    assert "mkt_incentive" in mc.MODUL_TANPA_IKUT_OTOMATIS
    assert set(m["actions"]) >= {"view", "create", "edit", "delete", "approve"}


class _Req:
    def __init__(self, user):
        self.state = type("S", (), {"user": user})()


@pytest.fixture
def db(monkeypatch):
    d = FakeDB()

    async def gate(request, *a, **k):
        return request.state.user

    async def noop(*a, **k):
        return None

    monkeypatch.setattr(mi, "get_db", lambda: d)
    monkeypatch.setattr(mi, "require_auth", gate)
    monkeypatch.setattr(mi, "log_activity", noop)
    monkeypatch.setattr(mi, "_hari_ini", lambda: date(2026, 12, 7))
    d.marketing_platform_accounts.docs = [
        {"id": "A1", "account_name": "Toko Uji", "platform": "shopee", "status": "active", "pic_user_id": "u-a"}]
    d.users.docs = [{"id": "u-a", "name": "Staf A", "role": "pic_toko", "employee_id": "e-a", "is_active": True},
                    {"id": "u-x", "name": "Staf Gudang", "role": "staff_gudang", "is_active": True}]
    return d


SKEMA = {"nama": "Bonus toko", "berlaku_mulai": "2026-11", "komponen": {"per_pcs": {"aktif": True, "rp_per_pcs": 1000}}}


def test_skema_tambah_ubah_daftar(db):
    s = run(mi.tambah_skema(mi.SkemaIn(data=SKEMA), _Req(SPV)))
    assert s["id"] and s["nama"] == "Bonus toko" and s["dibuat_oleh_nama"] == "SPV Uji"
    run(mi.ubah_skema(s["id"], mi.SkemaIn(data={**SKEMA, "nama": "Bonus toko 2"}), _Req(SPV)))
    rows = run(mi.daftar_skema(_Req(SPV)))
    assert [r["nama"] for r in rows["skema"]] == ["Bonus toko 2"]


def test_skema_salah_422(db):
    with pytest.raises(HTTPException) as e:
        run(mi.tambah_skema(mi.SkemaIn(data={**SKEMA, "komponen": {}}), _Req(SPV)))
    assert e.value.status_code == 422


def test_skema_terpakai_tidak_bisa_dihapus(db):
    s = run(mi.tambah_skema(mi.SkemaIn(data=SKEMA), _Req(SPV)))
    db[B.BATCH].docs = [{"id": "b1", "periode": "2026-11", "status": "draf",
                         "rincian_toko": [{"skema_id": s["id"], "toko_id": "A1"}], "baris": []}]
    with pytest.raises(HTTPException) as e:
        run(mi.hapus_skema(s["id"], _Req(SPV)))
    assert e.value.status_code == 409
    db[B.BATCH].docs = []
    run(mi.hapus_skema(s["id"], _Req(SPV)))
    assert db[B.SKEMA].docs == []


def test_pilihan_toko_dan_staf_internal(db):
    r = run(mi.pilihan(_Req(SPV)))
    assert r["toko"] == [{"id": "A1", "nama": "Toko Uji", "platform": "shopee", "pic_user_id": "u-a", "pic_nama": "Staf A"}]
    assert [(s["id"], s["terhubung_karyawan"]) for s in r["staf"]] == [("u-a", True), ("u-x", False)]


def test_batch_belum_dihitung(db):
    r = run(mi.baca_batch("2026-11", _Req(SPV)))
    assert r["status"] == "belum" and r["baris"] == [] and (r["dari"], r["sampai"]) == ("2026-11-01", "2026-11-30")


def test_daftar_periode_bulan_siap(db):
    r = run(mi.daftar_periode(_Req(SPV)))
    assert r["bulan_siap"] == "2026-11" and r["periode"] == []


# ── PR 3: pencairan (hanya Keuangan yang mencairkan) ──
@pytest.mark.parametrize("method,path,modul,aksi", [
    ("GET", f"{P}/pencairan", "mkt_incentive", "view"),
    ("POST", f"{P}/pencairan", "fin_pencairan", "approve"),
    ("POST", f"{P}/pencairan/x1/batal", "fin_pencairan", "approve"),
    ("POST", f"{P}/batch/2026-11/lepas", "mkt_incentive", "approve"),
    ("GET", f"{P}/setelan-pencairan", "mkt_incentive", "view"),
    ("PUT", f"{P}/setelan-pencairan", "mkt_incentive", "edit"),
])
def test_rute_pencairan(method, path, modul, aksi):
    mod, act = mc.resolve(method, path)
    assert (mod["id"], act) == (modul, aksi)


def test_layar_insentif_juga_di_portal_keuangan():
    assert "finance" in mc.MODULE_BY_ID["mkt_incentive"]["also_portals"]


def test_setelan_pencairan_simpan_dan_tolak(db):
    r = run(mi.ubah_setelan_pencairan(mi.SetelanIn(nilai={"tanggal_cair": 10, "minimum": 250_000}), _Req(SPV)))
    assert r["tanggal_cair"] == 10 and r["minimum"] == 250_000
    assert run(mi.baca_setelan_pencairan(_Req(SPV)))["tanggal_cair"] == 10
    with pytest.raises(HTTPException) as e:
        run(mi.ubah_setelan_pencairan(mi.SetelanIn(nilai={"tanggal_cair": 31}), _Req(SPV)))
    assert e.value.status_code == 422


def test_daftar_pencairan_kosong(db):
    r = run(mi.daftar_pencairan(_Req(SPV)))
    assert r["penerima"] == [] and r["riwayat"] == [] and r["setelan"]["tanggal_cair"] == 5
