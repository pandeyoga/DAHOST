"""Kasus selisih penerimaan (owner 13 Des 2026, Fase 3b).

Keputusan owner: barang kurang / salah / rusak / warna tidak sesuai saat kedatangan → "Pengadaan putuskan, tapi
harus jelas dari gudang bagaimana". Setiap masalah yang dicatat Gudang di "Catat kedatangan" menjadi SATU kasus
yang menunggu keputusan Pengadaan:
  * kurang dari surat jalan (tidak ditagih otomatis): tunggu kiriman susulan · tutup sisa barang ini;
  * barang bermasalah (di karantina): tukar barang · kembalikan & tutup sisa · terima dengan potongan harga.
Keputusan yang mengembalikan/menukar barang membuat Retur Pembelian draf (modul yang sudah ada — Gudang mengirim,
pengganti diterima di sana). "Terima dengan potongan harga" diteruskan ke Keuangan: harga akhirnya diketik
Keuangan saat menerbitkan Nota Debit (persetujuan Keuangan atas keputusan yang mengubah nilai).
"""
from __future__ import annotations

KOLEKSI = "rahaza_kasus_penerimaan"
JENIS_LABEL = {"QUANTITY_SHORT": "Kurang dari surat jalan", "WRONG_ITEM": "Salah barang",
               "FABRIC_DEFECT": "Rusak / cacat", "COLOR_MISMATCH": "Warna tidak sesuai",
               "MEASUREMENT_OUT": "Ukuran tidak sesuai", "DAMAGED_PACKAGING": "Kemasan rusak", "OTHER": "Lainnya"}
PILIHAN = {
    "tunggu_susulan": "Tunggu kiriman susulan",
    "tutup_sisa": "Tutup sisa barang ini",
    "tukar": "Tukar barang (retur, tunggu pengganti)",
    "kembalikan_tutup": "Kembalikan ke pemasok & tutup sisa",
    "potongan_harga": "Terima dengan potongan harga (disetujui Keuangan)",
}
PILIHAN_KURANG = ("tunggu_susulan", "tutup_sisa")
PILIHAN_FISIK = ("tukar", "kembalikan_tutup", "potongan_harga")
STATUS_LABEL = {"menunggu": "Menunggu keputusan Pengadaan", "di_retur": "Diteruskan ke Retur Pembelian",
                "menunggu_keuangan": "Menunggu Keuangan (Nota Debit)", "selesai": "Selesai"}


def _f(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def kasus_dari_kedatangan(gr: dict) -> list:
    """Kasus dari satu kedatangan yang sudah dikonfirmasi (fungsi murni). Qty dalam satuan beli PO."""
    out = []
    for it in gr.get("items") or []:
        f = _f(it.get("uom_factor")) or 1.0
        for n, r in enumerate(it.get("reject_reasons") or []):
            if not isinstance(r, dict) or _f(r.get("qty")) <= 0:
                continue
            kode = str(r.get("code") or "OTHER").upper()
            fisik = kode != "QUANTITY_SHORT"
            out.append({
                "nomor": f"{gr.get('receipt_number') or 'GR'}/{len(out) + 1}",
                "po_id": gr.get("po_id"), "po_number": gr.get("po_number"),
                "gr_id": gr.get("id"), "receipt_number": gr.get("receipt_number"),
                "gr_item_id": it.get("id"), "po_item_id": it.get("po_item_id"),
                "material_id": it.get("material_id"), "barang": it.get("material_name") or it.get("product_name") or "",
                "satuan": it.get("po_uom") or it.get("unit") or "", "faktor": f,
                "qty": round(_f(r.get("qty")) / f, 4), "qty_dasar": round(_f(r.get("qty")), 6),
                "jenis": kode, "jenis_label": JENIS_LABEL.get(kode, kode), "catatan_gudang": r.get("notes") or "",
                "fisik": fisik, "quarantine_item_id": it.get("quarantine_item_id") if fisik else None,
                "harga": _f(it.get("unit_cost_input")) or _f(it.get("unit_cost")) * f,
                "status": "menunggu", "pilihan_boleh": list(PILIHAN_FISIK if fisik else PILIHAN_KURANG),
            })
    return out


def periksa_keputusan(kasus: dict, pilihan: str) -> str:
    """'' bila keputusan sah untuk kasus ini; selain itu alasannya."""
    if kasus.get("status") != "menunggu":
        return "Kasus ini sudah diputuskan."
    if pilihan not in PILIHAN:
        return "Pilihan keputusan tidak dikenal."
    if pilihan not in (PILIHAN_FISIK if kasus.get("fisik") else PILIHAN_KURANG):
        return ("Barang yang kurang dari surat jalan hanya bisa ditunggu susulannya atau ditutup sisanya."
                if not kasus.get("fisik") else "Barang bermasalah diselesaikan dengan tukar, kembalikan, atau potongan harga.")
    if kasus.get("fisik") and not kasus.get("quarantine_item_id"):
        return "Barang bermasalah ini tidak tercatat di karantina — selesaikan lewat Retur Pembelian."
    return ""


def kurangi_baris_po(items: list, po_item_id: str, qty_dasar: float) -> tuple[list, str]:
    """Tutup sisa: kurangi qty pesanan satu baris PO (tidak di bawah qty yang sudah diterima). Fungsi murni."""
    out, ketemu = [], False
    for it in items or []:
        it = dict(it)
        if it.get("id") == po_item_id:
            ketemu = True
            baru = max(_f(it.get("qty_ordered")) - _f(qty_dasar), _f(it.get("qty_received")))
            f = _f(it.get("uom_factor")) or 1.0
            it["qty_ordered"] = round(baru, 6)
            it["qty_input"] = round(baru / f, 6)
            it["subtotal"] = round(baru * _f(it.get("unit_cost")), 2)
        out.append(it)
    return out, ("" if ketemu else "Baris PO tidak ditemukan.")


def status_po_setelah(items: list, status: str) -> str:
    if status not in ("approved", "partially_received"):
        return status
    if items and all(_f(i.get("qty_received")) + 1e-6 >= _f(i.get("qty_ordered")) for i in items):
        return "fully_received"
    return status
