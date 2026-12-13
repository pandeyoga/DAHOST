"""Keuangan × pembelian (owner 13 Des 2026, Fase 4).

* `daftar_tindak_lanjut` — satu daftar kerja Keuangan setelah barang diterima: tagihan otomatis yang belum dicocokkan
  dengan nota pemasok, potongan harga dari Pengadaan yang menunggu Nota Debit, retur belum selesai, permintaan koreksi
  tagihan, uang muka belum terpakai, tagihan lewat jatuh tempo.
* `laporan_ppn_masukan` — PPN dari tagihan pemasok per bulan (nomor faktur pajak, DPP, PPN, perlakuan) — tetap berguna
  walau DA non-PKP (bukti biaya; siap dipakai saat PKP).
* `rekonsiliasi_grni` — saldo buku besar "Hutang belum ditagih" (2-1150) dibandingkan nilai penerimaan yang belum
  ditagih; sisa selisih dirinci per sumber jurnal supaya kelihatan pintu yang tidak lewat penerimaan PO.
"""
from __future__ import annotations

from datetime import date

GRNI_DEFAULT = "2-1150"
AP_TERBUKA = ("sent", "partial_paid", "overdue")
JENIS_LABEL = {
    "cocokkan_nota": "Cocokkan nota pemasok",
    "potongan_harga": "Potongan harga menunggu Nota Debit",
    "retur": "Retur pembelian belum selesai",
    "koreksi": "Koreksi tagihan menunggu persetujuan",
    "uang_muka": "Uang muka belum terpakai",
    "jatuh_tempo": "Lewat jatuh tempo",
}
GR_REF = ("goods_receipt", "goods_receipt_late")
SUMBER_LABEL = {"inventory_receive": "Barang masuk dari penerimaan PO / gudang",
                "tanpa_penerimaan": "Barang masuk di luar penerimaan (Stok / Aksesoris)",
                "jasa": "Jasa dari PO", "ap_invoice": "Tagihan pemasok",
                "asset_acquisition": "Aset tetap", "purchase_return": "Retur & Nota Debit",
                "manual": "Jurnal manual", "journal": "Jurnal manual"}


def _f(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _sisa_ap(inv: dict) -> float:
    return round(_f(inv.get("total")) - _f(inv.get("paid_amount")) - _f(inv.get("debit_note_amount")), 2)


def _tgl(v) -> str:
    return str(v or "")[:10]


def baris_tagihan(inv: dict, hari_ini: str) -> list:
    """Butir tindak lanjut dari SATU tagihan pemasok (fungsi murni)."""
    out = []
    if inv.get("status") == "cancelled":
        return out
    sisa = _sisa_ap(inv)
    dasar = {"ref_id": inv.get("id"), "nomor": inv.get("invoice_number"), "pemasok": inv.get("vendor_name") or "",
             "tanggal": _tgl(inv.get("issue_date")), "nilai": sisa if sisa > 0 else _f(inv.get("total")),
             "po": ", ".join(inv.get("po_numbers") or [])}
    if inv.get("auto_from_gr") and not inv.get("nota_dicocokkan"):
        out.append({**dasar, "jenis": "cocokkan_nota",
                    "keterangan": "Tagihan dibuat otomatis saat barang diterima — isi nomor nota & faktur pajak "
                                  "pemasok, atau ajukan koreksi bila nilainya berbeda."})
    jt = _tgl(inv.get("due_date"))
    if inv.get("status") in AP_TERBUKA and sisa > 0.5 and jt and jt < hari_ini:
        out.append({**dasar, "jenis": "jatuh_tempo", "tanggal": jt,
                    "keterangan": f"Jatuh tempo {jt}, sisa belum dibayar."})
    return out


async def daftar_tindak_lanjut(db, hari_ini: str | None = None) -> dict:
    from core import kasus_penerimaan as kp
    from core import purchase_returns as pr
    from core import uang_muka_pemasok as um
    hari_ini = hari_ini or date.today().isoformat()
    rows: list = []
    async for inv in db.rahaza_ap_invoices.find(
            {"status": {"$nin": ["cancelled", "paid", "draft"]}},
            {"_id": 0, "id": 1, "invoice_number": 1, "vendor_name": 1, "issue_date": 1, "due_date": 1, "total": 1,
             "paid_amount": 1, "debit_note_amount": 1, "status": 1, "auto_from_gr": 1, "nota_dicocokkan": 1,
             "po_numbers": 1}).limit(3000):
        rows.extend(baris_tagihan(inv, hari_ini))
    # tagihan otomatis yang sudah lunas tetapi notanya belum dicocokkan tetap perlu nomor faktur pajak
    async for inv in db.rahaza_ap_invoices.find(
            {"status": "paid", "auto_from_gr": True, "nota_dicocokkan": {"$ne": True}},
            {"_id": 0, "id": 1, "invoice_number": 1, "vendor_name": 1, "issue_date": 1, "total": 1, "status": 1,
             "auto_from_gr": 1, "po_numbers": 1}).limit(1000):
        rows.extend(baris_tagihan(inv, hari_ini))
    async for k in db[kp.KOLEKSI].find({"status": "menunggu_keuangan"}, {"_id": 0}).limit(500):
        rows.append({"jenis": "potongan_harga", "ref_id": k.get("rtp_id"), "nomor": k.get("rtp_number"),
                     "pemasok": "", "tanggal": _tgl(k.get("created_at")), "po": k.get("po_number") or "",
                     "nilai": round(_f(k.get("qty")) * _f(k.get("harga")), 2),
                     "keterangan": f"{k.get('barang')} · {k.get('jenis_label')} — Pengadaan memutuskan terima dengan "
                                   "potongan harga; terbitkan Nota Debit dengan harga akhirnya."})
    async for r in db[pr.RTP_COLL].find({"status": {"$in": ["draft", "awaiting_settlement"]}},
                                        {"_id": 0}).limit(500):
        if r.get("settlement") == "accept_discount" and r.get("status") == "draft":
            continue   # sudah tampil sebagai potongan harga (bila dari kasus) atau menunggu Nota Debit
        rows.append({"jenis": "retur", "ref_id": r.get("id"), "nomor": r.get("rtp_number"),
                     "pemasok": r.get("supplier_name") or "", "tanggal": _tgl(r.get("created_at")),
                     "po": r.get("po_number") or "", "nilai": _f(r.get("total_claim_amount") or r.get("total_amount")),
                     "keterangan": f"{pr.STATUS_LABELS.get(r.get('status'), r.get('status'))} — "
                                   f"{r.get('reason') or 'retur pembelian'}"})
    async for q in db.invoice_edit_requests.find({"status": "Pending", "target_collection": "rahaza_ap_invoices"},
                                                 {"_id": 0}).limit(300):
        rows.append({"jenis": "koreksi", "ref_id": q.get("target_invoice_id"), "nomor": q.get("invoice_number"),
                     "pemasok": "", "tanggal": _tgl(q.get("requested_at")), "po": q.get("po_number") or "",
                     "nilai": _f((q.get("after_snapshot") or {}).get("total_amount")),
                     "keterangan": f"{q.get('change_summary') or 'Koreksi tagihan'} · diajukan "
                                   f"{q.get('requested_by_name') or '—'} — putuskan di Persetujuan Perubahan Faktur."})
    async for a in db[um.COLL].find({"status": um.AKTIF}, {"_id": 0}).limit(500):
        s = um.sisa(a)
        if s > 0.5:
            rows.append({"jenis": "uang_muka", "ref_id": a.get("po_id"), "nomor": a.get("nomor"),
                         "pemasok": a.get("supplier_name") or "", "tanggal": _tgl(a.get("tanggal") or a.get("created_at")),
                         "po": a.get("po_number") or "", "nilai": round(s, 2),
                         "keterangan": "Uang muka ke pemasok belum terpakai — terpotong otomatis saat barang diterima "
                                       "dan ditagih, atau minta pengembalian bila PO ditutup."})
    for r in rows:
        r["jenis_label"] = JENIS_LABEL.get(r["jenis"], r["jenis"])
    urut = list(JENIS_LABEL)
    rows.sort(key=lambda r: (urut.index(r["jenis"]) if r["jenis"] in urut else 99, r.get("tanggal") or ""))
    ringkas = {j: sum(1 for r in rows if r["jenis"] == j) for j in JENIS_LABEL}
    return {"items": rows, "ringkas": ringkas, "jenis_label": JENIS_LABEL}


def perlakuan_label(inv: dict) -> str:
    t = (inv.get("input_tax_treatment") or "").lower()
    if t == "kredit":
        return "Dikreditkan (PPN masukan)"
    if t == "kapitalisasi":
        return "Masuk harga beli (non-PKP)"
    return "—"


def baris_ppn(inv: dict) -> dict:
    sub = _f(inv.get("subtotal"))
    disc = _f(inv.get("discount_amount") or inv.get("invoice_discount"))
    return {"id": inv.get("id"), "tanggal": _tgl(inv.get("issue_date")), "nomor": inv.get("invoice_number"),
            "pemasok": inv.get("vendor_name") or "", "nota_pemasok": inv.get("supplier_invoice_no") or "",
            "faktur_pajak": inv.get("supplier_faktur_number") or "",
            "tanggal_faktur": _tgl(inv.get("supplier_faktur_date")),
            "dpp": round(sub - disc, 2), "ppn_pct": _f(inv.get("tax_pct")),
            "ppn": round(_f(inv.get("tax_amount") if inv.get("tax_amount") is not None else inv.get("tax")), 2),
            "perlakuan": perlakuan_label(inv), "faktur_lengkap": bool(inv.get("supplier_faktur_number")),
            "status": inv.get("status")}


async def laporan_ppn_masukan(db, bulan: str) -> dict:
    """bulan = 'YYYY-MM'. Tagihan pemasok (bukan draf/batal) berPPN dengan tanggal tagihan di bulan itu."""
    rows = []
    async for inv in db.rahaza_ap_invoices.find(
            {"issue_date": {"$regex": f"^{bulan}"}, "status": {"$nin": ["draft", "cancelled"]}},
            {"_id": 0}).sort("issue_date", 1).limit(5000):
        b = baris_ppn(inv)
        if b["ppn"] > 0:
            rows.append(b)
    tot = {"dpp": round(sum(r["dpp"] for r in rows), 2), "ppn": round(sum(r["ppn"] for r in rows), 2),
           "jumlah": len(rows), "tanpa_faktur": sum(1 for r in rows if not r["faktur_lengkap"]),
           "dikreditkan": round(sum(r["ppn"] for r in rows if r["perlakuan"].startswith("Dikreditkan")), 2)}
    tot["masuk_harga_beli"] = round(tot["ppn"] - tot["dikreditkan"], 2)
    return {"bulan": bulan, "items": rows, "totals": tot}


async def rekonsiliasi_grni(db, per: str) -> dict:
    """Saldo buku besar Hutang belum ditagih (kredit − debit, s.d. `per`) vs penerimaan yang belum ditagih."""
    from core import purchase_returns as pr
    from routes.rahaza_posting import get_mapping
    mp = await get_mapping(db, "inventory_receive")
    kode = mp.get("credit_ap_clearing") or GRNI_DEFAULT
    saldo, per_sumber = 0.0, {}
    async for ln in db.rahaza_journal_lines.aggregate([
            {"$match": {"account_code": kode, "date": {"$lte": per}}},
            {"$group": {"_id": "$je_id", "debit": {"$sum": "$debit"}, "credit": {"$sum": "$credit"}}}]):
        saldo += _f(ln.get("credit")) - _f(ln.get("debit"))
        per_sumber.setdefault("_je", {})[ln["_id"]] = _f(ln.get("credit")) - _f(ln.get("debit"))
    je_ids = list((per_sumber.pop("_je", {}) or {}).items())
    sumber_tot: dict = {}
    for i in range(0, len(je_ids), 500):
        potong = dict(je_ids[i:i + 500])
        mv_je: dict = {}
        async for je in db.rahaza_journal_entries.find({"id": {"$in": list(potong)}},
                                                       {"_id": 0, "id": 1, "source_module": 1, "source_ref": 1}):
            src = je.get("source_module") or "manual"
            ref = str(je.get("source_ref") or "")
            if src == "inventory_receive" and ref.startswith("mvrcv:"):
                mv_je[ref[6:].split("#")[0]] = je["id"]
                continue
            if src == "inventory_receive" and ref.startswith("jasa:"):
                src = "jasa"
            sumber_tot[src] = round(sumber_tot.get(src, 0.0) + potong.get(je["id"], 0.0), 2)
        jenis_mv = {}
        if mv_je:
            async for mv in db.rahaza_material_movements.find({"id": {"$in": list(mv_je)}},
                                                              {"_id": 0, "id": 1, "reference_type": 1}):
                jenis_mv[mv["id"]] = mv.get("reference_type")
        for mv_id, je_id in mv_je.items():
            src = "inventory_receive" if jenis_mv.get(mv_id) in GR_REF else "tanpa_penerimaan"
            sumber_tot[src] = round(sumber_tot.get(src, 0.0) + potong.get(je_id, 0.0), 2)
    belum = []
    async for gr in db.warehouse_receiving.find(
            {"status": {"$in": ["received", "completed", "partial_received", "accepted"]},
             "has_unbilled_lines": {"$ne": False}}, {"_id": 0}).limit(5000):
        if _tgl(gr.get("tanggal_transaksi") or gr.get("received_at")) > per:
            continue
        nilai = round(sum(_f(b.get("amount")) for b in pr.gr_billable_lines(gr)), 2)
        if nilai > 0.5:
            belum.append({"id": gr.get("id"), "nomor": gr.get("receipt_number"), "po": gr.get("po_number") or "",
                          "pemasok": gr.get("supplier_name") or "",
                          "tanggal": _tgl(gr.get("tanggal_transaksi") or gr.get("received_at")), "nilai": nilai,
                          "tanpa_po": not gr.get("po_id")})
    belum.sort(key=lambda r: r["tanggal"])
    nilai_belum = round(sum(r["nilai"] for r in belum), 2)
    saldo = round(saldo, 2)
    sumber = [{"sumber": k, "label": SUMBER_LABEL.get(k, k), "saldo": v} for k, v in
              sorted(sumber_tot.items(), key=lambda kv: -abs(kv[1])) if abs(v) >= 0.5]
    return {"per": per, "akun": kode, "saldo_buku": saldo, "nilai_belum_ditagih": nilai_belum,
            "selisih": round(saldo - nilai_belum, 2), "cocok": abs(saldo - nilai_belum) < 1,
            "penerimaan": belum, "per_sumber": sumber}
