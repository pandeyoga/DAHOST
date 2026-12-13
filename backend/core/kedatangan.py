"""Catat kedatangan barang PO (owner 13 Des 2026, Fase 3a).

Keputusan owner: "harusnya ketika po sudah konfirm langsung saja buat 1 gr jika partial juga tetap di gr yang sama"
— satu PO punya SATU nomor penerimaan (GR-xxxxx, lahir saat PO disetujui); setiap kiriman pemasok dicatat sebagai
KEDATANGAN ke-n di nomor itu (GR-xxxxx-1, -2, …). Gudang tidak lagi "membuat GR" sendiri.

Isian per baris (dalam satuan beli PO): qty di surat jalan, qty yang benar-benar datang (dihitung), qty bermasalah
(bagian dari yang datang) + jenis masalahnya. Dipetakan ke bentuk baris penerimaan yang SUDAH ada sehingga stok,
karantina, HPP, roll, jurnal, qty PO, dan tagihan otomatis memakai logika konfirmasi yang sama:
  received_qty = qty surat jalan · rejected_qty = (surat jalan − datang) + bermasalah
  alasan: QUANTITY_SHORT (kurang dari surat jalan — catatan saja, tidak ditagih) + kode fisik (→ karantina).
"""
from __future__ import annotations

JENIS_MASALAH = {
    "salah_barang": ("WRONG_ITEM", "Salah barang"),
    "rusak": ("FABRIC_DEFECT", "Rusak / cacat"),
    "kemasan_rusak": ("DAMAGED_PACKAGING", "Kemasan rusak"),
    "warna": ("COLOR_MISMATCH", "Warna tidak sesuai"),
    "ukuran": ("MEASUREMENT_OUT", "Ukuran tidak sesuai"),
    "lainnya": ("OTHER", "Lainnya"),
}
EPS = 1e-6


def _f(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def baris_kedatangan(sisa: list, isian: list) -> tuple[list, list]:
    """(baris penerimaan siap dikonfirmasi, daftar galat). `sisa` = `compute_po_remaining()["items_remaining"]`.
    Fungsi murni (diuji unit)."""
    per_baris = {s.get("po_item_id"): s for s in (sisa or [])}
    baris, galat = [], []
    for row in isian or []:
        s = per_baris.get((row or {}).get("po_item_id"))
        if not s:
            galat.append("Baris PO tidak ditemukan — muat ulang daftar.")
            continue
        nama = s.get("material_name") or s.get("description") or "barang"
        satuan = s.get("uom") or s.get("base_uom") or ""
        f = _f(s.get("uom_factor")) or 1.0
        sj = _f(row.get("qty_sj") if row.get("qty_sj") not in (None, "") else row.get("qty_datang"))
        datang = _f(row.get("qty_datang") if row.get("qty_datang") not in (None, "") else sj)
        masalah = _f(row.get("qty_bermasalah"))
        if sj <= 0 and datang <= 0:
            continue
        if min(sj, datang, masalah) < 0:
            galat.append(f"{nama}: qty tidak boleh negatif.")
            continue
        if datang - sj > EPS:
            galat.append(f"{nama}: qty datang {datang:g} melebihi surat jalan {sj:g} {satuan} — samakan surat jalannya.")
            continue
        if masalah - datang > EPS:
            galat.append(f"{nama}: qty bermasalah {masalah:g} melebihi yang datang {datang:g} {satuan}.")
            continue
        jenis = str(row.get("jenis_masalah") or "").strip()
        if masalah > EPS and jenis not in JENIS_MASALAH:
            galat.append(f"{nama}: pilih jenis masalah untuk {masalah:g} {satuan} yang bermasalah.")
            continue
        bersih = datang - masalah
        sisa_base = _f(s.get("qty_remaining"))
        if bersih * f - sisa_base > 1e-4:
            galat.append(f"{nama}: diterima {bersih:g} {satuan} melebihi sisa PO {sisa_base / f:g} {satuan}.")
            continue
        alasan = []
        if sj - datang > EPS:
            alasan.append({"code": "QUANTITY_SHORT", "qty": round((sj - datang) * f, 6),
                           "notes": f"Kurang dari surat jalan ({sj:g} di surat jalan, {datang:g} datang)"})
        if masalah > EPS:
            kode, label = JENIS_MASALAH[jenis]
            alasan.append({"code": kode, "qty": round(masalah * f, 6),
                           "notes": (str(row.get("catatan") or "").strip() or label)})
        base = s.get("base_uom") or s.get("unit") or "pcs"
        item = {
            "po_item_id": s.get("po_item_id"),
            "product_name": nama, "sku": s.get("material_code") or "",
            "material_id": s.get("material_id"), "material_name": nama,
            "expected_qty": round(sisa_base, 6),
            "received_qty": round(sj * f, 6),
            "rejected_qty": round((sj - datang + masalah) * f, 6),
            "accepted_qty": round(bersih * f, 6),
            "reject_reasons": alasan,
            "unit": base, "base_uom": base, "po_uom": satuan or base, "uom_factor": f,
            "unit_cost": _f(s.get("unit_cost")), "unit_cost_input": _f(s.get("unit_cost_input")),
            "rolls": list(row.get("rolls") or []),
            "inspection_status": "pending", "inspection_notes": "",
        }
        if s.get("item_type") == "asset":
            item.update({"item_type": "asset", "asset_category": s.get("asset_category") or "lain-lain",
                         "unit_price": _f(s.get("unit_cost"))})
        baris.append(item)
    return baris, galat


def ringkas_baris_penerimaan(gr: dict) -> list:
    """Baris satu kedatangan untuk panel Penerimaan di PO (dibaca Pengadaan tanpa akses Gudang)."""
    out = []
    for it in gr.get("items") or []:
        f = _f(it.get("uom_factor")) or 1.0
        alasan = [{"kode": r.get("code"), "qty": round(_f(r.get("qty")) / f, 4), "catatan": r.get("notes") or ""}
                  for r in (it.get("reject_reasons") or []) if isinstance(r, dict)]
        out.append({
            "barang": it.get("material_name") or it.get("product_name") or "",
            "satuan": it.get("po_uom") or it.get("unit") or "",
            "surat_jalan": round(_f(it.get("received_qty")) / f, 4),
            "diterima": round(_f(it.get("accepted_qty", _f(it.get("received_qty")) - _f(it.get("rejected_qty")))) / f, 4),
            "bermasalah": round(_f(it.get("rejected_qty")) / f, 4),
            "alasan": alasan,
            "karantina": round(_f(it.get("quarantined_qty")) / f, 4),
            "roll": it.get("roll_numbers") or [],
        })
    return out
