"""Pembelian jasa lewat PR → PO (owner 13 Des 2026, Fase 4).

PR jenis Jasa (perbaikan, tenaga ahli, ekspedisi, dll.) memakai baris ketik bebas + akun biaya. PO jasa TIDAK lewat
Gudang: Pengadaan mencatat "Jasa selesai" di detail PO. Catatan itu menjadi penerimaan (nomor penerimaan PO yang sama,
kedatangan ke-n) supaya alurnya sama dengan barang:
  jasa selesai → jurnal Dr akun biaya / Cr Hutang belum ditagih (GRNI 2-1150)
              → tagihan otomatis dari penerimaan (Dr GRNI / Cr Hutang usaha, PPN & termin dari PO).
"""
from __future__ import annotations

AKUN_BIAYA_JENIS = ("EXPENSE", "COGS", "OTHER_EXPENSE")


def _f(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def baris_jasa_selesai(sisa: list, isian: list) -> tuple[list, list]:
    """Baris penerimaan jasa dari sisa PO (`compute_po_remaining`) + isian {po_item_id, qty} (satuan PO).
    Kembali (baris_gr, galat). Fungsi murni."""
    per_id = {s.get("po_item_id"): s for s in sisa or []}
    out, galat = [], []
    for i in isian or []:
        qty = _f(i.get("qty"))
        if qty <= 0:
            continue
        s = per_id.get(i.get("po_item_id"))
        if not s:
            galat.append("Baris PO tidak ditemukan.")
            continue
        nama = s.get("description") or s.get("material_name") or "Jasa"
        if (s.get("item_type") or "material") != "service":
            galat.append(f"{nama} bukan baris jasa — barang diterima Gudang lewat Catat kedatangan.")
            continue
        f = _f(s.get("uom_factor")) or 1.0
        dasar = qty * f
        if dasar - _f(s.get("qty_remaining")) > 1e-6:
            galat.append(f"{nama}: {qty:g} melebihi sisa {_f(s.get('qty_remaining_input')):g}.")
            continue
        harga = _f(s.get("unit_cost"))
        if harga <= 0:
            galat.append(f"{nama}: harga PO masih 0 — Keuangan mengisi harga dulu.")
            continue
        out.append({
            "po_item_id": s.get("po_item_id"), "item_type": "service", "material_id": None,
            "material_name": nama, "product_name": nama, "akun_biaya": s.get("akun_biaya") or "",
            "received_qty": round(dasar, 6), "rejected_qty": 0, "qty_input": qty,
            "unit": s.get("base_uom") or s.get("uom") or "", "po_uom": s.get("uom") or "", "uom_factor": f,
            "unit_cost": harga, "unit_price": harga, "unit_cost_input": _f(s.get("unit_cost_input")) or harga * f,
        })
    return out, galat


def nilai_jasa(baris: list) -> float:
    return round(sum(_f(b.get("received_qty")) * _f(b.get("unit_cost")) for b in baris or []), 2)
