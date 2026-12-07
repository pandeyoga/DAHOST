"""Kunci entri pcs kreator: jendela periode kreator yang sudah masuk batch insentif DISETUJUI tidak bisa diubah
(nominalnya sudah dijurnal dan menunggu/sudah dicairkan). Modul terpisah supaya rute KOL tidak mengimpor mesin batch."""
from __future__ import annotations

BATCH = "marketing_incentive_batches"
SKEMA = "marketing_incentive_schemes"
STATUS_TERKUNCI = ("disetujui",)


async def jendela_terkunci(db, creator_id: str, tanggal: str) -> bool:
    """True bila ``tanggal`` (YYYY-MM-DD) berada di jendela kreator yang sudah disetujui."""
    t = str(tanggal or "")[:10]
    async for b in db[BATCH].find({"status": {"$in": list(STATUS_TERKUNCI)}}, {"_id": 0, "baris": 1}):
        for r in b.get("baris") or []:
            if r.get("jenis") != "kreator" or r.get("kreator_id") != creator_id:
                continue
            j = r.get("jendela") or {}
            if (j.get("start") or "") <= t < (j.get("end") or ""):
                return True
    return False


async def jendela_disetujui(db, creator_id: str) -> list:
    """Jendela kreator yang sudah masuk batch disetujui → [{start, end}]."""
    out = []
    async for b in db[BATCH].find({"status": {"$in": list(STATUS_TERKUNCI)}}, {"_id": 0, "baris": 1}):
        for r in b.get("baris") or []:
            if r.get("jenis") == "kreator" and r.get("kreator_id") == creator_id and r.get("jendela"):
                out.append(dict(r["jendela"]))
    return out


async def periksa_awal_baru(db, creator: dict, awal_baru: str, entries_koleksi: str) -> None:
    """Tinjauan akhir 7 Des: memindah tanggal mulai periode kreator (tombol "Tutup periode" atau ubah setelan) tidak
    boleh (a) tumpang tindih dengan jendela yang sudah disetujui, atau (b) membuang pcs yang belum masuk insentif yang
    disetujui (batch hanya membayar jendela yang BERAKHIR). 409 dengan kalimat jelas bila melanggar."""
    from fastapi import HTTPException
    if ((creator.get("incentive") or {}).get("mode") or "none") == "none":
        return
    jendela = await jendela_disetujui(db, creator["id"])
    if any((j.get("end") or "") > awal_baru for j in jendela):
        raise HTTPException(409, "Tanggal mulai baru tumpang tindih dengan periode insentif kreator yang sudah "
                                 "disetujui — pilih tanggal sesudah periode itu berakhir.")
    pcs = 0
    async for e in db[entries_koleksi].find({"creator_id": creator["id"], "date": {"$lt": awal_baru}}, {"_id": 0}):
        t = str(e.get("date") or "")[:10]
        if not any((j.get("start") or "") <= t < (j.get("end") or "") for j in jendela):
            pcs += int(float(e.get("pcs") or 0))
    if pcs:
        raise HTTPException(409, f"Masih ada {pcs} pcs sebelum {awal_baru} yang belum masuk insentif yang disetujui — "
                                 "hitung dan setujui insentif bulannya dulu di Insentif & bonus, baru periode ditutup.")
