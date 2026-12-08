"""Batch insentif Marketing per bulan Marketing — hitung draf, koreksi, setujui (keputusan pengguna 7 Des 2026).

Satu batch per bulan Marketing (``periode`` 'YYYY-MM', rentang dari ``core.bulan_marketing``) berisi:

* baris ``toko``    — per skema × toko × penerima (rumus ``hitung.hitung_toko`` + ``hitung.bagi_penerima``);
* baris ``kreator`` — per jendela kreator yang BERAKHIR di bulan itu (rumus ``_summary`` layar KOL, satu sumber);
* baris ``koreksi`` — selisih bulan yang sudah disetujui (2 bulan ke belakang) karena retur/data terlambat, ke
  penerima yang tersimpan saat disetujui. Koreksi minus dikurangkan dari pencairan berikutnya, tidak pernah dari gaji.

``rincian_toko`` menyimpan total & pembagian tiap (skema, toko) — termasuk yang nol — sebagai dasar koreksi;
``skema_snap`` menyimpan skema saat dihitung supaya koreksi memakai aturan yang sama.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from typing import Optional

from fastapi import HTTPException

from core import bulan_marketing as _bulan
from core import ukuran_penjualan as _ukuran
from core.insentif_marketing import hitung as H
from core.insentif_marketing.kunci import BATCH, SKEMA

AKUN_TOKO = "marketing_platform_accounts"
TARGET_TOKO = "marketing_account_targets"
KREATOR = "marketing_kol_creators"
MUNDUR_KOREKSI = 2               # bulan Marketing yang diperiksa ulang sesudah disetujui
MODE_BUTUH_KARYAWAN = ("masuk_gaji", "potong_saat_cair")
_NAMA_BULAN = ("Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober",
               "November", "Desember")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uid() -> str:
    return str(uuid.uuid4())


def nama_bulan(periode: str) -> str:
    return f"{_NAMA_BULAN[int(periode[5:7]) - 1]} {periode[:4]}"


def geser(periode: str, n: int) -> str:
    i = int(periode[:4]) * 12 + int(periode[5:7]) - 1 + n
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


def _rp(v) -> str:
    return "Rp" + f"{int(round(v or 0)):,}".replace(",", ".")


# ── data ─────────────────────────────────────────────────────────────────────────────────────────────────────────
async def data_toko(db, toko_ids: Optional[list], bulan: list) -> dict:
    """Omzet setelah retur, pesanan, pcs, target (dijumlah atas ``bulan``), PIC, dan nama per toko.
    ``toko_ids`` kosong/None = semua toko aktif."""
    q = {"id": {"$in": list(toko_ids)}} if toko_ids else {"status": "active"}
    accounts = await db[AKUN_TOKO].find(q, {"_id": 0}).to_list(500)
    if not accounts or not bulan:
        return {}
    dari = _bulan.rentang_periode(bulan[0])[0]
    sampai = _bulan.rentang_periode(bulan[-1])[1]
    oms = await _ukuran.ringkas_omzet(db, accounts, dari, sampai)
    ids = [a["id"] for a in accounts]
    kunci_bulan = {(int(b[:4]), int(b[5:7])) for b in bulan}
    target: dict = {}
    async for t in db[TARGET_TOKO].find({"account_id": {"$in": ids}}, {"_id": 0}):
        if (int(t.get("year") or 0), int(t.get("month") or 0)) not in kunci_bulan:
            continue
        x = target.setdefault(t["account_id"], [0.0, 0.0])
        x[0] += float(t.get("revenue_target") or 0)
        x[1] += float(t.get("orders_target") or 0)
    out = {}
    for a in accounts:
        tot = oms["per_toko"].get(a["id"]) or _ukuran.jumlahkan([])
        tg = target.get(a["id"], [0.0, 0.0])
        out[a["id"]] = {"nama": a.get("account_name") or a.get("name") or a["id"], "pic_user_id": a.get("pic_user_id"),
                        "omzet_setelah_retur": tot["omzet_setelah_retur"], "pesanan": tot["pesanan"],
                        "unit": tot["unit"], "target_omzet": tg[0], "target_pesanan": tg[1]}
    return out


async def _pengguna(db, ids) -> dict:
    ids = [i for i in set(ids) if i]
    if not ids:
        return {}
    rows = await db.users.find({"id": {"$in": ids}}, {"_id": 0, "id": 1, "name": 1, "email": 1, "employee_id": 1}
                               ).to_list(len(ids))
    return {u["id"]: u for u in rows}


def _baris(**kw) -> dict:
    base = {"id": _uid(), "jenis": "toko", "skema_id": None, "skema_nama": "", "toko_id": None, "toko_nama": "",
            "kreator_id": None, "jendela": None, "penerima_jenis": "staf", "penerima_id": None, "penerima_nama": "",
            "employee_id": None, "dasar": {}, "komponen": [], "persen_bagi": None, "nominal": 0,
            "pph21_mode": "masuk_gaji", "koreksi_dari": None, "keterangan": ""}
    base.update(kw)
    return base


# ── susun baris ──────────────────────────────────────────────────────────────────────────────────────────────────
async def susun_baris_toko(db, skema_list: list, periode: str) -> tuple:
    """→ (baris, rincian_toko, peringatan) untuk skema yang berlaku di ``periode``."""
    baris, rincian, peringatan, pakai = [], [], [], []
    for s in skema_list:
        bulan = H.bulan_siklus(s, periode)
        data = await data_toko(db, s.get("toko_ids") or None, bulan)
        for toko_id, d in data.items():
            hasil = H.hitung_toko(s, {k: d[k] for k in ("omzet_setelah_retur", "pesanan", "unit", "target_omzet",
                                                         "target_pesanan")})
            bagian = H.bagi_penerima(s, hasil["total"], d.get("pic_user_id"))
            rincian.append({"skema_id": s["id"], "toko_id": toko_id, "toko_nama": d["nama"], "bulan": bulan,
                            "total": hasil["total"],
                            "penerima": [{"user_id": p["user_id"], "persen": p["persen"]} for p in bagian]})
            if not bagian and hasil["total"]:
                peringatan.append(f"Toko {d['nama']} belum punya PIC — insentif {s['nama']} {_rp(hasil['total'])} "
                                  "belum punya penerima.")
            for p in bagian:
                if not p["nominal"]:
                    continue
                pakai.append(p["user_id"])
                baris.append(_baris(skema_id=s["id"], skema_nama=s["nama"], toko_id=toko_id, toko_nama=d["nama"],
                                    penerima_id=p["user_id"], dasar=hasil["dasar"], komponen=hasil["komponen"],
                                    persen_bagi=p["persen"], nominal=p["nominal"], pph21_mode=s.get("pph21") or "masuk_gaji"))
    return baris, rincian, peringatan


async def susun_baris_kreator(db, periode: str) -> list:
    """Baris kreator: jendela periode kreator yang berakhir di bulan Marketing ini (rumus layar KOL)."""
    from routes import marketing_kol_incentive as ki
    from core import kreator_per_toko as _kt
    dari, sampai = (date.fromisoformat(x) for x in _bulan.rentang_periode(periode))
    out = []
    async for c in db[KREATOR].find({}, {"_id": 0, "login_password_hash": 0}):
        cfg = ki._norm_cfg(c.get("incentive"))
        if cfg["mode"] == "none" or _kt.tipe_insentif(c) in ki.INCENTIVE_TYPES:
            continue
        for w in ki.jendela_berakhir_dalam(cfg, dari, sampai):
            s = await ki._summary(db, c, jendela=w)
            nominal = int(round(s["total_incentive"]))
            if not nominal:
                continue
            komponen = [k for k in (
                {"kode": "per_pcs", "label": H.LABEL_KOMPONEN["per_pcs"], "nominal": int(round(s["per_pcs_amount"]))},
                {"kode": "bonus_target", "label": H.LABEL_KOMPONEN["bonus_target"],
                 "nominal": int(round(s["bonus_amount"]))}) if k["nominal"]]
            out.append(_baris(jenis="kreator", kreator_id=c["id"], jendela={"start": w["start"], "end": w["end"]},
                              penerima_jenis="kreator", penerima_id=c["id"], penerima_nama=c.get("name") or "",
                              dasar={"pcs": s["pcs_sold"], "target_pcs": s["target_pcs"], "target_tercapai": s["target_hit"]},
                              komponen=komponen, nominal=nominal, pph21_mode="luar_erp"))
    return out


async def _batch_disetujui(db, periode: Optional[str] = None) -> list:
    q = {"status": "disetujui"}
    if periode:
        q["periode"] = periode
    return await db[BATCH].find(q, {"_id": 0}).to_list(500)


async def susun_koreksi(db, periode: str) -> tuple:
    """Selisih bulan yang sudah disetujui (``MUNDUR_KOREKSI`` bulan ke belakang) → (baris koreksi, peringatan)."""
    disetujui = await _batch_disetujui(db)
    # Tinjauan akhir 7 Des: koreksi yang sudah ada di batch LAIN — disetujui maupun masih draf — dihitung "tercatat",
    # supaya bulan yang masih draf dan bulan sesudahnya tidak sama-sama memuat koreksi yang sama.
    lain = [b for b in await db[BATCH].find({"periode": {"$ne": periode}}, {"_id": 0, "periode": 1, "baris": 1}).to_list(500)]
    baris, peringatan = [], []
    for n in range(1, MUNDUR_KOREKSI + 1):
        asal = geser(periode, -n)
        b = next((x for x in disetujui if x.get("periode") == asal), None)
        if not b:
            continue
        for r in b.get("rincian_toko") or []:
            s = (b.get("skema_snap") or {}).get(r["skema_id"])
            if not s or not r.get("penerima"):
                continue
            data = await data_toko(db, [r["toko_id"]], r.get("bulan") or [asal])
            d = data.get(r["toko_id"])
            if d is None:
                continue
            baru = H.hitung_toko(s, {k: d[k] for k in ("omzet_setelah_retur", "pesanan", "unit", "target_omzet",
                                                       "target_pesanan")})
            bagian = H.bagi_penerima({"penerima": {"cara": "bagi", "bagi": r["penerima"]}}, baru["total"], None)
            for p in bagian:
                kunci = (r["skema_id"], r["toko_id"], p["user_id"])
                tercatat = sum(int(x.get("nominal") or 0) for x in b.get("baris") or []
                               if x.get("jenis") == "toko" and (x.get("skema_id"), x.get("toko_id"), x.get("penerima_id")) == kunci)
                tercatat += sum(int(x.get("nominal") or 0) for o in lain
                                for x in o.get("baris") or []
                                if x.get("jenis") == "koreksi" and x.get("koreksi_dari") == asal
                                and (x.get("skema_id"), x.get("toko_id"), x.get("penerima_id")) == kunci)
                selisih = int(p["nominal"]) - tercatat
                if not selisih:
                    continue
                baris.append(_baris(jenis="koreksi", skema_id=r["skema_id"], skema_nama=s.get("nama") or "",
                                    toko_id=r["toko_id"], toko_nama=r.get("toko_nama") or d["nama"],
                                    penerima_id=p["user_id"], dasar=baru["dasar"], komponen=baru["komponen"],
                                    persen_bagi=p["persen"], nominal=selisih, pph21_mode=s.get("pph21") or "masuk_gaji",
                                    koreksi_dari=asal,
                                    keterangan=f"Koreksi {nama_bulan(asal)}: angka berubah sesudah disetujui."))
    return baris, peringatan


# ── hitung draf ──────────────────────────────────────────────────────────────────────────────────────────────────
async def hitung_draf(db, periode: str, user: dict, hari_ini: Optional[date] = None) -> dict:
    """Buat / hitung ulang draf batch satu bulan Marketing yang sudah berakhir."""
    if hari_ini is None:
        from utils.waktu import today_wib
        hari_ini = today_wib()
    dari, sampai = _bulan.rentang_periode(periode)
    if hari_ini <= date.fromisoformat(sampai):
        raise HTTPException(409, f"Bulan Marketing {nama_bulan(periode)} belum selesai (sampai {sampai}) — "
                                 "insentif dihitung sesudah bulannya berakhir.")
    lama = await db[BATCH].find_one({"periode": periode}, {"_id": 0})
    if lama and lama.get("status") != "draf":
        raise HTTPException(409, f"Insentif {nama_bulan(periode)} sudah disetujui — batalkan persetujuannya dulu "
                                 "untuk menghitung ulang.")
    skema = [s for s in await db[SKEMA].find({"aktif": True}, {"_id": 0}).to_list(500) if H.skema_berlaku(s, periode)]
    baris, rincian, peringatan = await susun_baris_toko(db, skema, periode)
    baris += await susun_baris_kreator(db, periode)
    kor, p2 = await susun_koreksi(db, periode)
    baris += kor
    peringatan += p2
    orang = await _pengguna(db, [r["penerima_id"] for r in baris if r["penerima_jenis"] == "staf"])
    for r in baris:
        if r["penerima_jenis"] != "staf":
            continue
        u = orang.get(r["penerima_id"]) or {}
        r["penerima_nama"] = u.get("name") or u.get("email") or r["penerima_id"]
        r["employee_id"] = u.get("employee_id")
    belum = sorted({r["penerima_nama"] for r in baris if r["penerima_jenis"] == "staf"
                    and r["pph21_mode"] in MODE_BUTUH_KARYAWAN and not r["employee_id"]})
    for nama in belum:
        peringatan.append(f"{nama} belum terhubung ke data karyawan — PPh 21 insentifnya belum bisa dihitung saat cair. "
                          "Hubungkan di Portal SDM.")
    snap = {s["id"]: s for s in skema}
    for b in await _batch_disetujui(db):        # koreksi memakai skema bulan asal — simpan juga di batch ini
        for sid in {r["skema_id"] for r in kor if r["koreksi_dari"] == b.get("periode")}:
            snap.setdefault(sid, (b.get("skema_snap") or {}).get(sid))
    doc = {
        "periode": periode, "nomor": f"INS-{periode}", "dari": dari, "sampai": sampai, "status": "draf",
        "baris": baris, "rincian_toko": rincian, "total": int(sum(r["nominal"] for r in baris)),
        "peringatan": peringatan, "skema_snap": snap,
        "dihitung_oleh": user.get("id"), "dihitung_oleh_nama": user.get("name") or user.get("email") or "",
        "dihitung_pada": _now(), "updated_at": _now(), "versi_hitung": _uid(),
    }
    if lama:
        await db[BATCH].update_one({"id": lama["id"], "status": "draf"}, {"$set": doc})
        doc["id"] = lama["id"]
    else:
        doc.update(id=_uid(), created_at=_now())
        await db[BATCH].insert_one(dict(doc))
    return doc


# ── setujui ──────────────────────────────────────────────────────────────────────────────────────────────────────
async def setujui(db, batch_id: str, user: dict, harap_versi: Optional[str] = None) -> dict:
    """Setujui draf: kunci batch + jurnal akrual bertanggal akhir bulan Marketing (pemisahan tugas: penghitung ≠
    penyetuju kecuali peran super). Ditolak bila bulan buku itu sudah ditutup/dikunci."""
    from core.approval_route import is_super_approver
    from core.entities import DA
    from core.insentif_marketing import jurnal as J
    from core.tanggal_transaksi import galat_tanggal_transaksi
    from routes.rahaza_posting import find_period, posting_error_message

    doc = await db[BATCH].find_one({"id": batch_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Batch insentif tidak ditemukan.")
    bulan = nama_bulan(doc["periode"])
    if doc.get("status") != "draf":
        raise HTTPException(409, f"Insentif {bulan} sudah disetujui.")
    if harap_versi and doc.get("versi_hitung") and harap_versi != doc["versi_hitung"]:
        raise HTTPException(409, f"Insentif {bulan} baru saja dihitung ulang — muat ulang, periksa angkanya, lalu setujui.")
    if doc.get("dihitung_oleh") and doc.get("dihitung_oleh") == user.get("id") and not is_super_approver(user):
        raise HTTPException(403, "Yang menghitung insentif tidak boleh menyetujuinya sendiri — minta pemilik atau "
                                 "penyetuju lain.")
    akhir = date.fromisoformat(doc["sampai"])
    per = await find_period(db, akhir.strftime("%Y-%m"), DA, {"_id": 0, "status": 1})
    if (per or {}).get("status") in ("closed", "locked"):
        kata = "dikunci" if per["status"] == "locked" else "ditutup"
        raise HTTPException(409, f"Buku bulan {_NAMA_BULAN[akhir.month - 1]} {akhir.year} sudah {kata} — insentif "
                                 f"{bulan} dijurnal bertanggal {akhir.isoformat()}, jadi minta Keuangan membuka kembali "
                                 "bulan itu dulu.")
    err = await galat_tanggal_transaksi(db, akhir, entity=DA, sumber=J.SUMBER_AKRUAL)
    if err:
        raise HTTPException(err[0], f"Insentif {bulan} tidak bisa disetujui: {err[1]}")
    now = _now()
    syarat = {"id": batch_id, "status": "draf"}
    if doc.get("versi_hitung"):
        syarat["versi_hitung"] = doc["versi_hitung"]          # hitung ulang di antara baca & klaim → ditolak
    klaim = await db[BATCH].update_one(syarat, {"$set": {
        "status": "disetujui", "disetujui_oleh": user.get("id"),
        "disetujui_oleh_nama": user.get("name") or user.get("email") or "", "disetujui_pada": now, "updated_at": now}})
    if not getattr(klaim, "matched_count", 1):
        raise HTTPException(409, f"Insentif {bulan} sudah disetujui atau baru saja dihitung ulang — muat ulang.")
    hasil = await J.posting_akrual(db, doc, user, bulan)
    if not hasil.get("ok"):
        await db[BATCH].update_one({"id": batch_id}, {"$set": {"status": "draf", "updated_at": _now()},
                                                      "$unset": {"disetujui_oleh": "", "disetujui_oleh_nama": "",
                                                                 "disetujui_pada": ""}})
        raise HTTPException(409, f"Jurnal insentif {bulan} gagal dibuat: {posting_error_message(hasil)}")
    from core.insentif_marketing import pencairan as Pc
    umum = await Pc.setelan_pencairan(db)
    snap = doc.get("skema_snap") or {}
    baris = [r if r.get("status_cair") == "cair" else
             {**r, "status_cair": "ditahan" if Pc.setelan_baris(umum, snap.get(r.get("skema_id")))["tahan_sampai_dilepas"]
              else "menunggu"} for r in doc.get("baris") or []]
    await db[BATCH].update_one({"id": batch_id}, {"$set": {"baris": baris, "je_id": hasil.get("je_id"),
                                                           "je_number": hasil.get("je_number")}})
    return await db[BATCH].find_one({"id": batch_id}, {"_id": 0})
