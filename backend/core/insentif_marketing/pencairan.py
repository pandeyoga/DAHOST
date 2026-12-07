"""Pencairan insentif Marketing — terpisah dari gaji, semua bisa diatur (keputusan pengguna 7 Des 2026).

Setelan umum ``marketing_settings`` id ``pencairan`` (`nilai`), bisa ditimpa per skema (`skema.pencairan`, nilai kosong
= ikut umum):
* ``tanggal_cair`` (1–28, bawaan 5) — baris bulan Marketing M jatuh tempo tanggal itu di bulan sesudah M;
* ``frekuensi`` ``bulanan`` / ``tiap_n_bulan`` (N) — tiap N bulan dimulai Januari (N=3 → Jan/Apr/Jul/Okt);
* ``minimum`` — total penerima di bawahnya dibawa ke pencairan berikutnya;
* ``tahan_sampai_dilepas`` — baris baru berstatus "ditahan" sampai pemegang centang Setujui melepasnya.
Status cair per baris (di batch yang disetujui): ``menunggu`` / ``ditahan`` / ``cair``. Total penerima minus (koreksi
lebih besar dari insentifnya) TIDAK dicairkan dan tidak pernah dipotong dari gaji — dibawa ke bulan berikutnya.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

KOLEKSI_SETELAN = "marketing_settings"
ID_PENCAIRAN = "pencairan"
PENCAIRAN_BAWAAN = {"tanggal_cair": 5, "frekuensi": "bulanan", "n_bulan": 1, "minimum": 0, "tahan_sampai_dilepas": False}
STATUS_TERBUKA = ("menunggu", "ditahan")
LABEL_STATUS = {"siap": "Siap dicairkan", "di_bawah_minimum": "Di bawah minimum — dibawa",
                "minus": "Minus — dibawa ke bulan berikutnya", "ditahan": "Ditahan sampai dilepas",
                "belum_jatuh_tempo": "Belum jatuh tempo"}


def _f(v, d=0.0) -> float:
    try:
        return float(v if v not in (None, "") else d)
    except (TypeError, ValueError):
        return float(d)


def normalisasi_pencairan(raw: Optional[dict]) -> dict:
    """Setelan umum lengkap. ``ValueError`` (kalimat untuk staf) bila tidak sah."""
    r = {**PENCAIRAN_BAWAAN, **{k: v for k, v in (raw or {}).items() if v not in (None, "")}}
    t = int(_f(r["tanggal_cair"]))
    if not 1 <= t <= 28:
        raise ValueError("Tanggal cair harus 1 sampai 28.")
    if r["frekuensi"] not in ("bulanan", "tiap_n_bulan"):
        raise ValueError("Frekuensi pencairan tidak dikenal.")
    n = int(_f(r["n_bulan"], 1))
    if not 1 <= n <= 12:
        raise ValueError("Pencairan tiap N bulan: N harus 1 sampai 12.")
    if _f(r["minimum"]) < 0:
        raise ValueError("Minimum pencairan tidak boleh minus.")
    return {"tanggal_cair": t, "frekuensi": r["frekuensi"], "n_bulan": n,
            "minimum": int(round(_f(r["minimum"]))), "tahan_sampai_dilepas": bool(r["tahan_sampai_dilepas"])}


async def setelan_pencairan(db) -> dict:
    doc = await db[KOLEKSI_SETELAN].find_one({"id": ID_PENCAIRAN}, {"_id": 0, "nilai": 1})
    try:
        return normalisasi_pencairan((doc or {}).get("nilai"))
    except ValueError:
        return dict(PENCAIRAN_BAWAAN)


def setelan_baris(umum: dict, skema_snap: Optional[dict]) -> dict:
    """Setelan efektif satu baris: setelan skema (yang terisi) menimpa setelan umum."""
    out = dict(umum)
    for k, v in ((skema_snap or {}).get("pencairan") or {}).items():
        if v is not None and k in out:
            out[k] = v
    return out


def jatuh_tempo(periode: str, setelan: dict) -> date:
    """Tanggal cair baris bulan Marketing ``periode``."""
    y, m = int(periode[:4]), int(periode[5:7])
    y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    n = int(setelan.get("n_bulan") or 1) if setelan.get("frekuensi") == "tiap_n_bulan" else 1
    while (m - 1) % n:
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return date(y, m, int(setelan.get("tanggal_cair") or 5))


def ringkas_penerima(batches: list, umum: dict, hari_ini: date) -> list:
    """Per penerima dari batch yang disetujui: baris jatuh tempo, bruto, minimum, status. Baris ``cair`` diabaikan."""
    peta: dict = {}
    for b in batches or []:
        if b.get("status") != "disetujui":
            continue
        for r in b.get("baris") or []:
            st = r.get("status_cair")
            if st not in STATUS_TERBUKA:
                continue
            s = setelan_baris(umum, (b.get("skema_snap") or {}).get(r.get("skema_id")))
            tempo = jatuh_tempo(b["periode"], s)
            p = peta.setdefault(r.get("penerima_id"), {
                "penerima_id": r.get("penerima_id"), "nama": r.get("penerima_nama") or r.get("penerima_id"),
                "jenis": r.get("penerima_jenis") or "staf", "employee_id": r.get("employee_id"),
                "baris": [], "bruto": 0, "minimum": int(umum.get("minimum") or 0), "ditahan": 0,
                "belum": 0, "jatuh_tempo": None})
            if st == "ditahan":
                p["ditahan"] += 1
                continue
            if tempo > hari_ini:
                p["belum"] += 1
                if not p["jatuh_tempo"] or tempo.isoformat() < p["jatuh_tempo"]:
                    p["jatuh_tempo"] = tempo.isoformat()
                continue
            p["baris"].append({**r, "batch_id": b["id"], "periode": b["periode"]})
            p["bruto"] += int(r.get("nominal") or 0)
            p["minimum"] = max(p["minimum"], int(s.get("minimum") or 0))
    out = []
    for p in peta.values():
        if p["baris"]:
            p["status"] = ("minus" if p["bruto"] <= 0 else
                           "di_bawah_minimum" if p["bruto"] < p["minimum"] else "siap")
        elif p["ditahan"]:
            p["status"] = "ditahan"
        else:
            p["status"] = "belum_jatuh_tempo"
        out.append(p)
    return sorted(out, key=lambda p: (p["status"] != "siap", -p["bruto"], (p["nama"] or "").lower()))
