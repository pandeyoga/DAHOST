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
