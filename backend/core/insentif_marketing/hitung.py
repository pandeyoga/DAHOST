"""Rumus murni insentif Marketing — tanpa database, satu-satunya tempat rumus nominal insentif toko.

Skema (koleksi ``marketing_incentive_schemes``, dibentuk oleh ``normalisasi_skema``)::

    {id, nama, aktif, berlaku_mulai 'YYYY-MM', berlaku_sampai 'YYYY-MM'|None, toko_ids [] (kosong = semua toko aktif),
     penerima {cara: 'pic'|'bagi', bagi: [{user_id, persen}]}, periode_bulan 1..12,
     komponen {bonus_target {aktif, dasar 'omzet'|'pesanan', nominal, tingkat [{capaian_min_pct, nominal}]},
               persen_omzet {aktif, persen, capaian_min_pct}, per_pcs {aktif, rp_per_pcs}},
     pph21 'masuk_gaji'|'potong_saat_cair'|'luar_erp',
     pencairan {tanggal_cair, frekuensi, n_bulan, minimum, tahan_sampai_dilepas} (None = ikut setelan umum)}

Omzet = omzet SETELAH retur (keputusan pengguna 7 Des 2026); capaian target juga memakai angka itu.
"""
from __future__ import annotations

import re
from typing import Optional

MODE_PPH = ("masuk_gaji", "potong_saat_cair", "luar_erp")
CARA_PENERIMA = ("pic", "bagi")
DASAR_TARGET = ("omzet", "pesanan")
FREKUENSI = ("bulanan", "tiap_n_bulan")
LABEL_KOMPONEN = {"bonus_target": "Bonus target", "persen_omzet": "Persen omzet", "per_pcs": "Per pcs terjual"}
_RX_BULAN = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

_KOMPONEN_BAWAAN = {
    "bonus_target": {"aktif": False, "dasar": "omzet", "nominal": 0, "tingkat": []},
    "persen_omzet": {"aktif": False, "persen": 0, "capaian_min_pct": 0},
    "per_pcs": {"aktif": False, "rp_per_pcs": 0},
}
_PENCAIRAN_KUNCI = ("tanggal_cair", "frekuensi", "n_bulan", "minimum", "tahan_sampai_dilepas")


def _f(v, d=0.0) -> float:
    try:
        return float(v if v not in (None, "") else d)
    except (TypeError, ValueError):
        return float(d)


def _bulan_idx(ym: str) -> int:
    return int(ym[:4]) * 12 + int(ym[5:7]) - 1


def _ym(idx: int) -> str:
    return f"{idx // 12:04d}-{idx % 12 + 1:02d}"


# ── nilai per komponen ───────────────────────────────────────────────────────────────────────────────────────────
def capaian_pct(aktual, target) -> Optional[float]:
    """Capaian (%) 1 desimal; target kosong/0 → None (tidak ada target)."""
    t = _f(target)
    if t <= 0:
        return None
    return round(_f(aktual) / t * 100, 1)


def nilai_bonus_target(komp: dict, capaian: Optional[float]) -> int:
    """Bonus bila capaian ≥ 100% (tanpa tingkat) atau nominal tingkat tertinggi yang tercapai."""
    if not (komp or {}).get("aktif") or capaian is None:
        return 0
    tingkat = (komp or {}).get("tingkat") or []
    if tingkat:
        kena = [t for t in tingkat if capaian >= _f(t.get("capaian_min_pct"))]
        if not kena:
            return 0
        return int(round(_f(max(kena, key=lambda t: _f(t.get("capaian_min_pct"))).get("nominal"))))
    return int(round(_f(komp.get("nominal")))) if capaian >= 100 else 0


def nilai_persen_omzet(komp: dict, omzet, capaian: Optional[float]) -> int:
    """Persen × omzet setelah retur; opsional hanya bila capaian ≥ batas. Omzet minus → 0."""
    if not (komp or {}).get("aktif"):
        return 0
    batas = _f(komp.get("capaian_min_pct"))
    if batas > 0 and (capaian is None or capaian < batas):
        return 0
    return int(round(max(0.0, _f(omzet)) * _f(komp.get("persen")) / 100))


def nilai_per_pcs(komp: dict, pcs) -> int:
    if not (komp or {}).get("aktif"):
        return 0
    return int(round(_f(komp.get("rp_per_pcs")) * max(0, int(_f(pcs)))))


def hitung_toko(skema: dict, data: dict) -> dict:
    """Insentif satu toko untuk satu periode hitung.

    ``data`` = {omzet_setelah_retur, pesanan, unit, target_omzet, target_pesanan}."""
    komp = skema.get("komponen") or {}
    cap_omzet = capaian_pct(data.get("omzet_setelah_retur"), data.get("target_omzet"))
    cap_pesanan = capaian_pct(data.get("pesanan"), data.get("target_pesanan"))
    out = []
    bt = komp.get("bonus_target") or {}
    if bt.get("aktif"):
        cap = cap_pesanan if bt.get("dasar") == "pesanan" else cap_omzet
        out.append({"kode": "bonus_target", "label": LABEL_KOMPONEN["bonus_target"], "nominal": nilai_bonus_target(bt, cap)})
    po = komp.get("persen_omzet") or {}
    if po.get("aktif"):
        out.append({"kode": "persen_omzet", "label": LABEL_KOMPONEN["persen_omzet"],
                    "nominal": nilai_persen_omzet(po, data.get("omzet_setelah_retur"), cap_omzet)})
    pp = komp.get("per_pcs") or {}
    if pp.get("aktif"):
        out.append({"kode": "per_pcs", "label": LABEL_KOMPONEN["per_pcs"], "nominal": nilai_per_pcs(pp, data.get("unit"))})
    return {"dasar": {**data, "capaian_omzet_pct": cap_omzet, "capaian_pesanan_pct": cap_pesanan},
            "komponen": out, "total": int(sum(k["nominal"] for k in out))}


def bagi_penerima(skema: dict, total: int, pic_user_id: Optional[str]) -> list:
    """Pembagian nominal ke penerima. Sisa pembulatan masuk ke penerima pertama. PIC kosong → []."""
    pen = skema.get("penerima") or {}
    total = int(total)
    if pen.get("cara") == "bagi":
        bagi = pen.get("bagi") or []
        out = [{"user_id": b["user_id"], "persen": _f(b.get("persen")),
                "nominal": int(total * _f(b.get("persen")) / 100)} for b in bagi]
        if out:
            out[0]["nominal"] += total - sum(o["nominal"] for o in out)
        return out
    if not pic_user_id:
        return []
    return [{"user_id": pic_user_id, "persen": 100, "nominal": total}]


# ── periode skema ────────────────────────────────────────────────────────────────────────────────────────────────
def skema_berlaku(skema: dict, periode: str) -> bool:
    """Skema dihitung pada bulan Marketing ``periode``? (aktif, dalam rentang berlaku, dan bulan penutup siklus N bulan)."""
    if not skema.get("aktif"):
        return False
    mulai, sampai = skema.get("berlaku_mulai") or "", skema.get("berlaku_sampai")
    if not mulai or periode < mulai or (sampai and periode > sampai):
        return False
    n = max(1, int(_f(skema.get("periode_bulan"), 1)))
    return (_bulan_idx(periode) - _bulan_idx(mulai)) % n == n - 1


def bulan_siklus(skema: dict, periode: str) -> list:
    """N bulan Marketing yang berakhir di ``periode`` (dijumlah untuk skema tiap N bulan)."""
    n = max(1, int(_f(skema.get("periode_bulan"), 1)))
    akhir = _bulan_idx(periode)
    return [_ym(i) for i in range(akhir - n + 1, akhir + 1)]


# ── normalisasi ──────────────────────────────────────────────────────────────────────────────────────────────────
def _bulan(v, label: str, wajib: bool = True) -> Optional[str]:
    s = str(v or "").strip()[:7]
    if not s:
        if wajib:
            raise ValueError(f"{label} wajib diisi.")
        return None
    if not _RX_BULAN.match(s):
        raise ValueError(f"{label} harus berbentuk tahun-bulan, mis. 2027-01.")
    return s


def _pencairan(raw: Optional[dict]) -> dict:
    raw = raw or {}
    out = {k: None for k in _PENCAIRAN_KUNCI}
    if raw.get("tanggal_cair") not in (None, ""):
        t = int(_f(raw["tanggal_cair"]))
        if not 1 <= t <= 28:
            raise ValueError("Tanggal cair harus 1 sampai 28.")
        out["tanggal_cair"] = t
    if raw.get("frekuensi") not in (None, ""):
        if raw["frekuensi"] not in FREKUENSI:
            raise ValueError("Frekuensi pencairan tidak dikenal.")
        out["frekuensi"] = raw["frekuensi"]
    if raw.get("n_bulan") not in (None, ""):
        n = int(_f(raw["n_bulan"]))
        if not 1 <= n <= 12:
            raise ValueError("Pencairan tiap N bulan: N harus 1 sampai 12.")
        out["n_bulan"] = n
    if raw.get("minimum") not in (None, ""):
        if _f(raw["minimum"]) < 0:
            raise ValueError("Minimum pencairan tidak boleh minus.")
        out["minimum"] = int(round(_f(raw["minimum"])))
    if raw.get("tahan_sampai_dilepas") is not None:
        out["tahan_sampai_dilepas"] = bool(raw["tahan_sampai_dilepas"])
    return out


def normalisasi_skema(raw: dict) -> dict:
    """Bentuk baku skema dari isian layar. ``ValueError`` (kalimat untuk staf) bila tidak sah."""
    raw = raw or {}
    nama = str(raw.get("nama") or "").strip()
    if not nama:
        raise ValueError("Nama skema wajib diisi.")
    mulai = _bulan(raw.get("berlaku_mulai"), "Berlaku mulai")
    sampai = _bulan(raw.get("berlaku_sampai"), "Berlaku sampai", wajib=False)
    if sampai and sampai < mulai:
        raise ValueError("Berlaku sampai tidak boleh sebelum berlaku mulai.")
    n = int(_f(raw.get("periode_bulan"), 1))
    if not 1 <= n <= 12:
        raise ValueError("Periode hitung harus 1 sampai 12 bulan.")
    pph = raw.get("pph21") or "masuk_gaji"
    if pph not in MODE_PPH:
        raise ValueError("Cara PPh 21 tidak dikenal.")

    rk = raw.get("komponen") or {}
    bt = {**_KOMPONEN_BAWAAN["bonus_target"], **(rk.get("bonus_target") or {})}
    po = {**_KOMPONEN_BAWAAN["persen_omzet"], **(rk.get("persen_omzet") or {})}
    pp = {**_KOMPONEN_BAWAAN["per_pcs"], **(rk.get("per_pcs") or {})}
    bt = {"aktif": bool(bt["aktif"]), "dasar": bt.get("dasar") or "omzet", "nominal": int(round(_f(bt.get("nominal")))),
          "tingkat": sorted(({"capaian_min_pct": _f(t.get("capaian_min_pct")), "nominal": int(round(_f(t.get("nominal"))))}
                             for t in (bt.get("tingkat") or [])), key=lambda t: t["capaian_min_pct"])}
    po = {"aktif": bool(po["aktif"]), "persen": _f(po.get("persen")), "capaian_min_pct": _f(po.get("capaian_min_pct"))}
    pp = {"aktif": bool(pp["aktif"]), "rp_per_pcs": int(round(_f(pp.get("rp_per_pcs"))))}
    if bt["dasar"] not in DASAR_TARGET:
        raise ValueError("Dasar bonus target harus omzet atau jumlah pesanan.")
    if bt["aktif"]:
        if any(t["capaian_min_pct"] <= 0 for t in bt["tingkat"]):
            raise ValueError("Tingkat bonus: capaian harus di atas 0%.")
        if any(t["nominal"] <= 0 for t in bt["tingkat"]):
            raise ValueError("Nominal tiap tingkat bonus harus di atas 0.")
        if not bt["tingkat"] and bt["nominal"] <= 0:
            raise ValueError("Isi nominal bonus target atau tingkat bonusnya.")
    if po["aktif"] and not 0 < po["persen"] <= 100:
        raise ValueError("Persen omzet harus di atas 0 dan paling besar 100.")
    if po["capaian_min_pct"] < 0:
        raise ValueError("Syarat capaian tidak boleh minus.")
    if pp["aktif"] and pp["rp_per_pcs"] <= 0:
        raise ValueError("Rp per pcs harus di atas 0.")
    if not (bt["aktif"] or po["aktif"] or pp["aktif"]):
        raise ValueError("Pilih paling sedikit satu dasar insentif: bonus target, persen omzet, atau per pcs.")

    rp = raw.get("penerima") or {}
    cara = rp.get("cara") or "pic"
    if cara not in CARA_PENERIMA:
        raise ValueError("Penerima harus PIC toko atau dibagi beberapa staf.")
    bagi = []
    if cara == "bagi":
        for b in rp.get("bagi") or []:
            uid = str(b.get("user_id") or "").strip()
            p = _f(b.get("persen"))
            if not uid or p <= 0:
                raise ValueError("Setiap penerima harus dipilih dan persennya di atas 0.")
            bagi.append({"user_id": uid, "persen": p})
        if len({b["user_id"] for b in bagi}) != len(bagi):
            raise ValueError("Satu staf hanya boleh muncul sekali di pembagian.")
        if not bagi or abs(sum(b["persen"] for b in bagi) - 100) > 0.001:
            raise ValueError("Jumlah persen pembagian harus 100%.")

    return {
        "nama": nama, "aktif": bool(raw.get("aktif", True)), "berlaku_mulai": mulai, "berlaku_sampai": sampai,
        "toko_ids": [str(t) for t in (raw.get("toko_ids") or []) if t],
        "penerima": {"cara": cara, "bagi": bagi}, "periode_bulan": n,
        "komponen": {"bonus_target": bt, "persen_omzet": po, "per_pcs": pp},
        "pph21": pph, "pencairan": _pencairan(raw.get("pencairan")),
    }
