"""Alur pengadaan PR → PO → penerimaan → pembayaran (owner 13 Des 2026, Fase 2a).

Keputusan owner (analisis alur PR–PO, private/audit/analisis_alur_pr_po_2026-12-13.md §9):
  * PO dari PR yang sudah disetujui LANGSUNG disetujui bila nilainya ≤ nilai PR + 5%; bila lebih, hanya
    KELEBIHANNYA yang minta persetujuan sesuai batas nilai (batas dihitung dari nilai termasuk PPN).
  * Satu PR boleh dipecah ke beberapa PO (mis. per pemasok); sisa yang belum dipesan terlihat.
  * Status PR mengikuti PO-nya: Dipesan → Diterima sebagian → Diterima → Selesai (= diterima & lunas).
  * PO punya dua jalur: Penerimaan (menunggu/sebagian/lengkap/ditutup) dan Pembayaran
    (belum ditagih/belum dibayar/sebagian/lunas). PO selesai = penerimaan lengkap/ditutup DAN lunas.

Semua fungsi murni di sini diuji unit; fungsi async membaca/menulis koleksi dan tidak pernah melempar ke alur
pemanggil (sinkronisasi status adalah efek samping yang tidak boleh menggagalkan penerimaan/pembayaran).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

log = logging.getLogger(__name__)

TOLERANSI_PR = 0.05          # PO ≤ nilai PR + 5% → langsung disetujui
EPS = 1e-6

# status PR yang dikelola otomatis oleh sinkronisasi (status lain — draf, menunggu persetujuan, ditolak, batal,
# selesai manual — tidak disentuh)
PR_STATUS_OTOMATIS = ("approved", "in_procurement", "partially_received", "received")
PO_AKTIF_TIDAK = ("cancelled",)
PO_TERIMA_SELESAI = ("fully_received", "closed")
AP_BATAL = ("cancelled", "void")

LABEL_PENERIMAAN = {"belum_disetujui": "Belum disetujui", "menunggu": "Menunggu barang", "sebagian": "Diterima sebagian",
                    "lengkap": "Diterima lengkap", "ditutup": "Ditutup", "batal": "Dibatalkan"}
LABEL_PEMBAYARAN = {"belum_ditagih": "Belum ditagih", "belum_dibayar": "Belum dibayar", "sebagian": "Dibayar sebagian",
                    "lunas": "Lunas", "batal": "Dibatalkan"}


def _f(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _now():
    return datetime.now(timezone.utc)


# ── 1. nilai & persetujuan PO dari PR ───────────────────────────────────────────────────────────────────────
def harga_pr_dasar(pr_item: dict) -> float:
    """Perkiraan harga PR per SATUAN DASAR (estimated_price_base, atau estimated_price ÷ faktor)."""
    base = pr_item.get("estimated_price_base")
    if base not in (None, ""):
        return _f(base)
    faktor = _f(pr_item.get("uom_factor")) or 1.0
    return _f(pr_item.get("estimated_price")) / faktor


def nilai_pr_untuk_po(pr_items: dict, po_items: list) -> float:
    """Nilai perkiraan PR untuk baris-baris yang dipesan di PO ini (qty dasar PO × harga PR per satuan dasar)."""
    total = 0.0
    for it in po_items:
        pr_it = pr_items.get(it.get("pr_item_id")) or {}
        total += _f(it.get("qty_ordered")) * harga_pr_dasar(pr_it)
    return round(total, 2)


def keputusan_persetujuan(nilai_pr: float, dpp_po: float, tax_pct: float, cfg: dict) -> dict:
    """PO dari PR: {otomatis: bool, kelebihan: DPP di atas nilai PR, rantai: tahap untuk kelebihan (termasuk PPN)}.

    ≤ nilai PR + 5% → disetujui otomatis (PR-nya sudah melewati rantai persetujuan penuh). Lebih dari itu → hanya
    KELEBIHANNYA yang dinilai dengan batas persetujuan biasa (Rp1 jt / Rp25 jt, nilai termasuk PPN)."""
    from core.pr_approval import compute_chain
    if nilai_pr > 0 and dpp_po <= nilai_pr * (1 + TOLERANSI_PR) + 0.005:
        return {"otomatis": True, "kelebihan": round(max(dpp_po - nilai_pr, 0.0), 2), "rantai": []}
    kelebihan = round(dpp_po - nilai_pr if nilai_pr > 0 else dpp_po, 2)
    dasar = kelebihan * (1 + _f(tax_pct) / 100)
    return {"otomatis": False, "kelebihan": kelebihan, "rantai": compute_chain(dasar, cfg)}


# ── 2. sisa PR yang belum dipesan ───────────────────────────────────────────────────────────────────────────
def sisa_baris_pr(pr_item: dict) -> float:
    """Qty PR (satuan PR) yang belum dipesan di PO mana pun."""
    return round(max(_f(pr_item.get("qty")) - _f(pr_item.get("qty_dipesan")), 0.0), 6)


def pr_masih_bisa_dipesan(pr: dict) -> bool:
    return any(sisa_baris_pr(it) > EPS for it in (pr.get("items") or []))


# ── 3. dua jalur PO ─────────────────────────────────────────────────────────────────────────────────────────
def _ada_diterima(po: dict) -> bool:
    return any(_f(i.get("qty_received")) > 0 for i in (po.get("items") or []))


def jalur_penerimaan(po: dict) -> str:
    st = po.get("status")
    if st == "cancelled":
        # PO dibatalkan SESUDAH sebagian barang datang = sisanya tidak jadi dikirim (sama dengan ditutup)
        return "ditutup" if _ada_diterima(po) else "batal"
    if st == "closed":
        return "ditutup"
    if st == "fully_received":
        return "lengkap"
    if st == "partially_received" or any(_f(i.get("qty_received")) > 0 for i in (po.get("items") or [])):
        return "sebagian"
    if st == "approved":
        return "menunggu"
    return "belum_disetujui"


def jalur_pembayaran(po: dict, tagihan: list, ada_belum_ditagih: bool) -> str:
    """tagihan = faktur pemasok PO ini (tanpa yang batal); ada_belum_ditagih = ada penerimaan PO yang belum bertagihan."""
    if po.get("status") == "cancelled" and not tagihan:
        return "batal"
    if not tagihan:
        return "belum_ditagih"
    dibayar = sum(_f(t.get("paid_amount")) + _f(t.get("debit_note_amount")) for t in tagihan)
    semua_lunas = all(t.get("status") == "paid" or _f(t.get("balance", 1)) <= 0.5 for t in tagihan)
    if semua_lunas and not ada_belum_ditagih:
        return "lunas"
    if semua_lunas and ada_belum_ditagih:
        return "belum_ditagih"
    return "sebagian" if dibayar > 0.5 else "belum_dibayar"


def ringkas_jalur(po: dict, tagihan: list, ada_belum_ditagih: bool) -> dict:
    t = jalur_penerimaan(po)
    b = jalur_pembayaran(po, tagihan, ada_belum_ditagih)
    total_tagihan = round(sum(_f(x.get("total")) for x in tagihan), 2)
    dibayar = round(sum(_f(x.get("paid_amount")) for x in tagihan), 2)
    return {"penerimaan": t, "penerimaan_label": LABEL_PENERIMAAN.get(t, t),
            "pembayaran": b, "pembayaran_label": LABEL_PEMBAYARAN.get(b, b),
            "selesai": t in ("lengkap", "ditutup") and b == "lunas",
            "total_tagihan": total_tagihan, "dibayar": dibayar,
            "sisa_tagihan": round(max(total_tagihan - dibayar
                                      - sum(_f(x.get("debit_note_amount")) for x in tagihan), 0.0), 2)}


async def jalur_banyak(db, pos: list) -> dict:
    """{po_id: ringkas_jalur} untuk banyak PO dengan DUA kueri (bukan per PO)."""
    ids = [p["id"] for p in pos if p.get("id")]
    if not ids:
        return {}
    tag = {}
    async for t in db.rahaza_ap_invoices.find(
            {"po_ids": {"$in": ids}, "status": {"$nin": list(AP_BATAL)}},
            {"_id": 0, "po_ids": 1, "status": 1, "total": 1, "paid_amount": 1, "balance": 1, "debit_note_amount": 1}):
        for pid in t.get("po_ids") or []:
            if pid in ids:
                tag.setdefault(pid, []).append(t)
    belum = set()
    async for g in db.warehouse_receiving.find(
            {"po_id": {"$in": ids}, "status": "received", "$or": [
                {"has_unbilled_lines": True}, {"ap_invoice_id": {"$in": [None, ""]}}]},
            {"_id": 0, "po_id": 1, "items": 1}):
        if any(_f(i.get("accepted_qty", _f(i.get("received_qty")) - _f(i.get("rejected_qty")))) > 0
               for i in (g.get("items") or [])):
            belum.add(g.get("po_id"))
    return {p["id"]: ringkas_jalur(p, tag.get(p["id"], []), p["id"] in belum) for p in pos if p.get("id")}


# ── 4. status PR mengikuti PO ───────────────────────────────────────────────────────────────────────────────
def status_pr_dari_po(pr: dict, pos: list, jalur: dict) -> str:
    """Status PR yang seharusnya dari PO-PO aktifnya. `pos` = PO tertaut yang tidak batal.
    PO lama (sebelum Fase 2a) tidak punya tautan per baris → dianggap memesan seluruh PR."""
    lama = any(not any(i.get("pr_item_id") for i in (p.get("items") or [])) for p in pos)
    dipesan_penuh = lama or not pr_masih_bisa_dipesan(pr)
    if not pos:
        return "approved"
    ada_terima = any(jalur_penerimaan(p) in ("sebagian", "lengkap", "ditutup") for p in pos)
    semua_terima = dipesan_penuh and all(jalur_penerimaan(p) in ("lengkap", "ditutup") for p in pos)
    if semua_terima and all((jalur.get(p["id"]) or {}).get("pembayaran") == "lunas" for p in pos):
        return "completed"
    if semua_terima:
        return "received"
    if ada_terima:
        return "partially_received"
    return "in_procurement"


async def sinkron_pr(db, pr_id: str) -> str | None:
    """Hitung ulang status PR dari PO-nya. Tidak pernah melempar; mengembalikan status baru (atau None)."""
    try:
        pr = await db.dewi_procurement_requests.find_one({"id": pr_id}, {"_id": 0})
        if not pr:
            return None
        # "Selesai" hasil sinkronisasi boleh dihitung ulang (mis. pembayaran dibatalkan); "Selesai" manual tidak.
        if pr.get("status") not in PR_STATUS_OTOMATIS and not (
                pr.get("status") == "completed" and pr.get("selesai_otomatis")):
            return None
        semua = await db.rahaza_purchase_orders.find({"from_pr_id": pr_id}, {"_id": 0}).to_list(200)
        # PO batal tanpa barang diterima tidak dihitung; PO batal yang sudah menerima sebagian = ditutup
        pos = [p for p in semua if p.get("status") not in PO_AKTIF_TIDAK or _ada_diterima(p)]
        jalur = await jalur_banyak(db, pos)
        baru = status_pr_dari_po(pr, pos, jalur)
        upd = {"updated_at": _now(), "linked_pos": [{"po_id": p["id"], "po_number": p.get("po_number")} for p in pos]}
        if pos:
            upd.update({"linked_po_id": pos[-1]["id"], "linked_po_number": pos[-1].get("po_number")})
        else:
            upd.update({"linked_po_id": None, "linked_po_number": None})
        if baru != pr.get("status"):
            upd["status"] = baru
            if baru == "completed":
                upd["completed_at"] = _now()
                upd["selesai_otomatis"] = True
        await db.dewi_procurement_requests.update_one({"id": pr_id, "status": pr.get("status")}, {"$set": upd})
        return baru
    except Exception as e:  # noqa: BLE001 — sinkronisasi tidak boleh menggagalkan alur pemanggil
        log.error(f"sinkron_pr {pr_id} gagal: {e}")
        return None


async def sinkron_pr_dari_po(db, po_ids) -> None:
    """Panggil setelah PO berubah (diterima, ditutup, dibatalkan) atau tagihannya dibayar."""
    try:
        ids = [i for i in (po_ids if isinstance(po_ids, (list, tuple, set)) else [po_ids]) if i]
        if not ids:
            return
        pr_ids = set()
        async for p in db.rahaza_purchase_orders.find({"id": {"$in": ids}}, {"_id": 0, "from_pr_id": 1}):
            if p.get("from_pr_id"):
                pr_ids.add(p["from_pr_id"])
        for pid in pr_ids:
            await sinkron_pr(db, pid)
    except Exception as e:  # noqa: BLE001
        log.error(f"sinkron_pr_dari_po gagal: {e}")


def qty_pr_belum_diterima(po_item: dict) -> float:
    """Bagian qty PR (satuan PR) dari satu baris PO yang BELUM diterima — dikembalikan ke PR saat PO ditutup/batal."""
    pesan = _f(po_item.get("qty_ordered"))
    pr_qty = _f(po_item.get("pr_qty"))
    if pesan <= 0 or pr_qty <= 0:
        return 0.0
    sisa_frac = max(pesan - _f(po_item.get("qty_received")), 0.0) / pesan
    return round(pr_qty * sisa_frac, 6)


async def kembalikan_sisa_ke_pr(db, po: dict, sebab: str, user: dict) -> None:
    """PO ditutup/dibatalkan/dihapus → qty yang belum diterima kembali 'belum dipesan' di PR-nya, lalu status PR
    disinkronkan (PR tanpa PO aktif kembali 'Disetujui' dan bisa dibuatkan PO lagi)."""
    pr_id = po.get("from_pr_id")
    if not pr_id:
        return
    try:
        pr = await db.dewi_procurement_requests.find_one({"id": pr_id}, {"_id": 0})
        if not pr:
            return
        kembali = {}
        for it in po.get("items") or []:
            if it.get("pr_item_id"):
                kembali[it["pr_item_id"]] = kembali.get(it["pr_item_id"], 0.0) + qty_pr_belum_diterima(it)
        items = []
        for it in pr.get("items") or []:
            it = dict(it)
            if it.get("id") in kembali:
                it["qty_dipesan"] = round(max(_f(it.get("qty_dipesan")) - kembali[it["id"]], 0.0), 6)
            elif not any(x.get("pr_item_id") for x in (po.get("items") or [])) and pr.get("linked_po_id") == po.get("id"):
                # PO lama (sebelum Fase 2a) tanpa tautan per baris: seluruh PR kembali belum dipesan bila
                # PO itu belum menerima apa pun
                if not any(_f(x.get("qty_received")) > 0 for x in (po.get("items") or [])):
                    it["qty_dipesan"] = 0.0
            items.append(it)
        step = {"id": f"po-{po.get('id')}-{sebab}", "step": "po_dilepas", "stage": None, "actor_id": user.get("id"),
                "actor_name": user.get("name", "") or user.get("email", ""), "actor_role": (user.get("role") or "").lower(),
                "action": "po_released",
                "action_label": f"PO {po.get('po_number') or ''} {sebab} — qty yang belum diterima bisa dipesan lagi",
                "comment": "", "timestamp": _now().isoformat()}
        await db.dewi_procurement_requests.update_one(
            {"id": pr_id}, {"$set": {"items": items, "updated_at": _now()}, "$push": {"approval_steps": step}})
        await sinkron_pr(db, pr_id)
    except Exception as e:  # noqa: BLE001
        log.error(f"kembalikan_sisa_ke_pr {pr_id} gagal: {e}")
