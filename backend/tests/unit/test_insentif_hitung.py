"""Insentif & bonus Marketing — rumus murni (keputusan pengguna 7 Des 2026: bonus bila target toko tercapai, persen
omzet toko, Rp per pcs; penerima PIC toko atau dibagi beberapa staf)."""
import pytest

from core.insentif_marketing import hitung as h

T = [{"capaian_min_pct": 100, "nominal": 1_000_000}, {"capaian_min_pct": 120, "nominal": 1_500_000}]


def _skema(**ubah):
    s = {
        "nama": "Bonus toko uji", "aktif": True, "berlaku_mulai": "2026-12", "berlaku_sampai": None, "toko_ids": [],
        "penerima": {"cara": "pic", "bagi": []}, "periode_bulan": 1, "pph21": "masuk_gaji", "pencairan": {},
        "komponen": {
            "bonus_target": {"aktif": False, "dasar": "omzet", "nominal": 0, "tingkat": []},
            "persen_omzet": {"aktif": False, "persen": 0, "capaian_min_pct": 0},
            "per_pcs": {"aktif": False, "rp_per_pcs": 0},
        },
    }
    for k, v in ubah.items():
        if k in s["komponen"]:
            s["komponen"][k] = {**s["komponen"][k], **v}
        else:
            s[k] = v
    return s


SKEMA_BONUS_DAN_PERSEN_1PCT = _skema(bonus_target={"aktif": True, "tingkat": T},
                                     persen_omzet={"aktif": True, "persen": 1})
SKEMA_BAGI_60_40 = _skema(per_pcs={"aktif": True, "rp_per_pcs": 1_000},
                          penerima={"cara": "bagi", "bagi": [{"user_id": "u1", "persen": 60}, {"user_id": "u2", "persen": 40}]})
SKEMA_PIC = _skema(per_pcs={"aktif": True, "rp_per_pcs": 1_000})


def test_tingkat():
    assert [h.nilai_bonus_target({"aktif": True, "tingkat": T}, c) for c in (125, 110, 99)] == [1_500_000, 1_000_000, 0]


def test_tanpa_tingkat():
    k = {"aktif": True, "nominal": 750_000, "tingkat": []}
    assert (h.nilai_bonus_target(k, 100.0), h.nilai_bonus_target(k, 99.9), h.nilai_bonus_target(k, None)) == (750_000, 0, 0)


def test_komponen_mati_nol():
    assert h.nilai_bonus_target({"aktif": False, "nominal": 750_000, "tingkat": []}, 150) == 0
    assert h.nilai_persen_omzet({"aktif": False, "persen": 2}, 50_000_000, None) == 0
    assert h.nilai_per_pcs({"aktif": False, "rp_per_pcs": 1_000}, 10) == 0


def test_persen():
    assert h.nilai_persen_omzet({"aktif": True, "persen": 2, "capaian_min_pct": 0}, 50_000_000, None) == 1_000_000


def test_persen_syarat_capaian():
    k = {"aktif": True, "persen": 2, "capaian_min_pct": 90}
    assert h.nilai_persen_omzet(k, 50_000_000, 80.0) == 0
    assert h.nilai_persen_omzet(k, 50_000_000, None) == 0
    assert h.nilai_persen_omzet(k, 50_000_000, 90.0) == 1_000_000


def test_persen_omzet_minus_nol():
    assert h.nilai_persen_omzet({"aktif": True, "persen": 2, "capaian_min_pct": 0}, -5_000_000, None) == 0


def test_per_pcs():
    assert h.nilai_per_pcs({"aktif": True, "rp_per_pcs": 1_000}, 320) == 320_000


def test_capaian():
    assert h.capaian_pct(110_000_000, 100_000_000) == 110.0
    assert h.capaian_pct(1, 3) == 33.3
    assert h.capaian_pct(5, 0) is None and h.capaian_pct(5, None) is None


def test_hitung_toko_bertingkat_dan_persen():
    r = h.hitung_toko(SKEMA_BONUS_DAN_PERSEN_1PCT, {"omzet_setelah_retur": 110_000_000, "pesanan": 500, "unit": 600,
                                                   "target_omzet": 100_000_000, "target_pesanan": 0})
    assert r["dasar"]["capaian_omzet_pct"] == 110.0 and r["dasar"]["capaian_pesanan_pct"] is None
    assert [(k["kode"], k["nominal"]) for k in r["komponen"]] == [("bonus_target", 1_000_000), ("persen_omzet", 1_100_000)]
    assert r["total"] == 2_100_000


def test_bonus_dasar_pesanan():
    s = _skema(bonus_target={"aktif": True, "dasar": "pesanan", "nominal": 500_000})
    r = h.hitung_toko(s, {"omzet_setelah_retur": 1, "pesanan": 520, "unit": 0, "target_omzet": 100, "target_pesanan": 500})
    assert r["total"] == 500_000


def test_tanpa_target():   # Review Focus 1: toko tanpa target → bonus 0, persen tanpa syarat tetap dibayar
    r = h.hitung_toko(SKEMA_BONUS_DAN_PERSEN_1PCT, {"omzet_setelah_retur": 10_000_000, "pesanan": 50, "unit": 60,
                                                   "target_omzet": 0, "target_pesanan": 0})
    assert r["dasar"]["capaian_omzet_pct"] is None and r["total"] == 100_000


def test_bagi():
    assert [(p["user_id"], p["nominal"]) for p in h.bagi_penerima(SKEMA_BAGI_60_40, 1_000_001, None)] == [
        ("u1", 600_001), ("u2", 400_000)]


def test_bagi_minus_koreksi():
    assert sum(p["nominal"] for p in h.bagi_penerima(SKEMA_BAGI_60_40, -1_001, None)) == -1_001


def test_pic():
    assert h.bagi_penerima(SKEMA_PIC, 500_000, "u-pic") == [{"user_id": "u-pic", "persen": 100, "nominal": 500_000}]


def test_pic_kosong():
    assert h.bagi_penerima(SKEMA_PIC, 500_000, None) == []


def test_siklus_3_bulan():
    s = _skema(berlaku_mulai="2026-12", periode_bulan=3, per_pcs={"aktif": True, "rp_per_pcs": 1})
    assert (h.skema_berlaku(s, "2027-02"), h.skema_berlaku(s, "2027-01"), h.skema_berlaku(s, "2027-05")) == (True, False, True)
    assert h.bulan_siklus(s, "2027-02") == ["2026-12", "2027-01", "2027-02"]


def test_berlaku_rentang_dan_aktif():
    s = _skema(berlaku_mulai="2026-12", berlaku_sampai="2027-01", per_pcs={"aktif": True, "rp_per_pcs": 1})
    assert [h.skema_berlaku(s, p) for p in ("2026-11", "2026-12", "2027-01", "2027-02")] == [False, True, True, False]
    assert h.skema_berlaku({**s, "aktif": False}, "2026-12") is False
    assert h.bulan_siklus(s, "2026-12") == ["2026-12"]


def test_normalisasi_bawaan():
    s = h.normalisasi_skema({"nama": " Bonus ", "berlaku_mulai": "2026-12",
                             "komponen": {"per_pcs": {"aktif": True, "rp_per_pcs": 1000}}})
    assert s["nama"] == "Bonus" and s["aktif"] is True and s["periode_bulan"] == 1 and s["pph21"] == "masuk_gaji"
    assert s["penerima"] == {"cara": "pic", "bagi": []} and s["toko_ids"] == []
    assert s["komponen"]["bonus_target"]["aktif"] is False


def test_normalisasi_tingkat_diurutkan():
    s = h.normalisasi_skema({"nama": "B", "berlaku_mulai": "2026-12", "komponen": {"bonus_target": {
        "aktif": True, "tingkat": [{"capaian_min_pct": 120, "nominal": 2}, {"capaian_min_pct": 100, "nominal": 1}]}}})
    assert [t["capaian_min_pct"] for t in s["komponen"]["bonus_target"]["tingkat"]] == [100, 120]


@pytest.mark.parametrize("raw", [
    {"nama": "", "berlaku_mulai": "2026-12", "komponen": {"per_pcs": {"aktif": True, "rp_per_pcs": 1}}},
    {"nama": "B", "berlaku_mulai": "2026-12", "komponen": {}},
    {"nama": "B", "berlaku_mulai": "2026-12", "komponen": {"persen_omzet": {"aktif": True, "persen": 0}}},
    {"nama": "B", "berlaku_mulai": "2026-12", "komponen": {"persen_omzet": {"aktif": True, "persen": 101}}},
    {"nama": "B", "berlaku_mulai": "2026-12", "berlaku_sampai": "2026-11",
     "komponen": {"per_pcs": {"aktif": True, "rp_per_pcs": 1}}},
    {"nama": "B", "berlaku_mulai": "2026-12", "komponen": {"per_pcs": {"aktif": True, "rp_per_pcs": 1}},
     "penerima": {"cara": "bagi", "bagi": [{"user_id": "u1", "persen": 60}, {"user_id": "u2", "persen": 30}]}},
    {"nama": "B", "berlaku_mulai": "2026-12", "komponen": {"per_pcs": {"aktif": True, "rp_per_pcs": 1}}, "pph21": "x"},
    {"nama": "B", "berlaku_mulai": "12-2026", "komponen": {"per_pcs": {"aktif": True, "rp_per_pcs": 1}}},
    {"nama": "B", "berlaku_mulai": "2026-12", "komponen": {"per_pcs": {"aktif": True, "rp_per_pcs": 1}}, "periode_bulan": 13},
    {"nama": "B", "berlaku_mulai": "2026-12", "komponen": {"bonus_target": {
        "aktif": True, "tingkat": [{"capaian_min_pct": 100, "nominal": 0}]}}},          # tingkat Rp0 tidak bermakna
])
def test_normalisasi_tolak(raw):
    with pytest.raises(ValueError):
        h.normalisasi_skema(raw)
