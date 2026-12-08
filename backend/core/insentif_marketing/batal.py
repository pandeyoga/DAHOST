"""Batalkan persetujuan batch insentif Marketing (mesin `core.batal_setuju`, keputusan owner 24 Nov 2026).

Ditahan bila sebagian sudah dicairkan Keuangan, atau koreksi bulan ini sudah ikut batch bulan lain yang disetujui.
Efek yang dibalik: jurnal akrual (jurnal pembalik bila bulannya sudah ditutup) dan status cair per baris."""
from __future__ import annotations

from core.batal_setuju import Jenis, daftar
from core.insentif_marketing.kunci import BATCH


async def _hambatan(db, doc: dict) -> list:
    from core.insentif_marketing.batch import nama_bulan
    out = []
    if any(r.get("status_cair") == "cair" for r in doc.get("baris") or []):
        out.append("Sebagian insentif sudah dicairkan Keuangan — batalkan pencairannya dulu.")
    async for b in db[BATCH].find({"status": "disetujui", "id": {"$ne": doc.get("id")}}, {"_id": 0}):
        if any(r.get("koreksi_dari") == doc.get("periode") for r in b.get("baris") or []):
            out.append(f"Insentif {nama_bulan(b['periode'])} sudah memuat koreksi bulan ini — batalkan "
                       "persetujuannya dulu.")
    return out


async def _balikkan(db, doc: dict, user: dict, alasan: str) -> dict:
    from fastapi import HTTPException
    from core.insentif_marketing import jurnal as J
    from core.insentif_marketing.pencairan import _ubah_baris
    hasil = await J.batal_akrual(db, doc, user, alasan)
    if not (hasil or {}).get("ok", True):     # tinjauan akhir: jangan kembali ke draf bila jurnal masih tercatat
        raise HTTPException(409, f"Jurnal insentif tidak bisa dibatalkan: {hasil.get('error')}")
    for r in doc.get("baris") or []:          # per baris (atomik) — baris yang terlanjur cair tidak disentuh
        await _ubah_baris(db, doc["id"], r.get("id"), ("menunggu", "ditahan"), None)
    return {"jurnal": hasil}


daftar(Jenis(
    kode="marketing-insentif", label="Insentif Marketing", portal="toko", koleksi=BATCH, modul="marketing-incentive",
    status_setuju=("disetujui",), kembali_ke="draf", label_kembali="draf",
    izin=("mod.mkt_incentive.approve",),
    hapus_field=("disetujui_oleh", "disetujui_oleh_nama", "disetujui_pada", "je_id", "je_number"),
    nama=lambda d: d.get("nomor") or d.get("periode") or "",
    pemohon=lambda d: d.get("dihitung_oleh"),
    penyetuju=lambda d: d.get("disetujui_oleh"),
    waktu_setuju="disetujui_pada",
    hambatan=_hambatan,
    balikkan=_balikkan,
))
