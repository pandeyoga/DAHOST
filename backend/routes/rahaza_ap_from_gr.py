"""
CV. Dewi Aditya / Rahaza — AP Invoice from GR + 3-way Match Dashboard
Phase 27 — P2P Flow Completion

Endpoints:
- GET  /api/rahaza/grs/available-for-invoice  — list GRs received but not yet invoiced
- POST /api/rahaza/ap-invoices/from-gr        — create AP Invoice from one or more GRs
- GET  /api/rahaza/3way-match                 — dashboard PO ↔ GR ↔ AP Invoice reconciliation
- GET  /api/rahaza/3way-match/{po_id}         — detail view for one PO

3-way Match Logic:
- For each PO: compute ordered_qty/value, received_qty/value (from GR), invoiced_qty/value (from AP Invoice linked via po_id/gr_id).
- Variance = invoiced - received (qty), or invoiced_amount - (received_qty * po_price).
- Status:
    matched    → all 3 align within tolerance (default 0.5%)
    variance   → variance > tolerance
    over       → invoiced > received (over-billing)
    under      → invoiced < received (under-billing)
    pending    → no invoice yet
"""

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any
from datetime import datetime, timezone
from database import get_db
from auth import serialize_doc, log_activity
from utils.counters import gen_prefixed_number
from routes.rahaza_posting_profiles import get_mapping
from core import purchase_returns as pr  # 2026-11-02 (K11): qty susulan & nota debit dibaca tagihan
import uuid
import logging
from utils.waktu import today_wib

log = logging.getLogger(__name__)
router = APIRouter(prefix='/api/rahaza', tags=['rahaza-ap-from-gr'])

VARIANCE_TOLERANCE_PCT = 0.5  # ± 0.5% considered matched
BILLABLE_GR_STATUSES = ('received', 'completed', 'partial_received')
# GR yang MUNGKIN masih punya baris belum ditagih: belum pernah difaktur, ATAU punya penerimaan
# susulan / baris yang belum difaktur (penanda `has_unbilled_lines`).
_UNBILLED_OR = [
    {'ap_invoice_id': {'$exists': False}},
    {'ap_invoice_id': None},
    {'ap_invoice_id': ''},
    {'has_unbilled_lines': True},
]
RTP_COUNTED = ('awaiting_settlement', 'settled')

# ─────────────────────────────────────────────────────────────────────────────
# PERAN KEUANGAN — SSOT, JANGAN DITULIS ULANG DI TEMPAT LAIN
# ─────────────────────────────────────────────────────────────────────────────
# BUG DITEMUKAN 2026-08-07 DI LAYAR: `_require_finance` memakai daftar peran
# yang ditulis SENDIRI di berkas ini — ('finance', 'manager', 'accountant') —
# padahal peran keuangan yang BENAR-BENAR ada di aplikasi ini adalah
# `accounting`, `staff_keuangan`, `manager_keuangan` (lihat
# `backend/scripts/seed_role_accounts.py` dan `core/pr_approval.FINANCE_APPROVER_ROLES`).
#
# Akibat nyatanya: akun staf keuangan sungguhan (`finance@dewiaditya.id`,
# role `accounting`) mendapat **403** di DUA pintu yang justru pekerjaannya:
#   · 3-Way Match (mencocokkan PO ↔ Penerimaan ↔ Faktur SEBELUM supplier dibayar)
#   · daftar penerimaan yang siap difakturkan
# Menu-nya tampil, layarnya terbuka, tapi datanya selalu kosong — kontrol uang
# yang MATI DIAM-DIAM. Ini kelas bug yang sama dengan laporan owner soal
# Request Aksesoris: DAFTAR PERAN YANG DIDUPLIKASI lalu menyimpang dari kenyataan.
#
# Sekarang gerbangnya memakai helper SSOT `routes.shared.require_perm` (izin
# dinamis menang; daftar peran lama hanya jaring pengaman) — sama seperti modul
# keuangan lain (mis. `dewi_bank_reconciliation.py`).
FINANCE_LEGACY_ROLES = (
    'accounting', 'staff_keuangan', 'manager_keuangan', 'finance', 'finance_manager',
    'accountant', 'manager', 'owner', 'admin', 'superadmin',
)


def _uid(): return str(uuid.uuid4())
def _now(): return datetime.now(timezone.utc)
def _today_iso(): return today_wib().isoformat()


async def _require_finance_view(request: Request):
    """Boleh MELIHAT hutang/3-way-match (read-only).

    3-Way Match & daftar penerimaan siap-faktur adalah layar READ-ONLY di dalam
    **Portal Pengadaan**. Kalau gerbangnya keuangan-saja, maka `admin_pengadaan`,
    `manager_pengadaan`, `purchasing`, dan `admin_gudang` — yang menu-nya JELAS
    menampilkan pintu itu — semuanya kena 403 di portalnya sendiri. Jadi izin
    baca mengikuti akses Portal Pengadaan + izin keuangan; yang MENGUBAH hutang
    (membuat faktur) tetap keuangan saja (`_require_finance`).
    """
    from routes.shared import PORTAL_ACCESS, require_perm
    return await require_perm(
        request, 'fin.ap.view', 'fin.ap.manage', 'finance.manage', 'proc.po.manage',
        legacy_roles=FINANCE_LEGACY_ROLES + tuple(PORTAL_ACCESS.get('procurement', ())),
        message='Akses ditolak: butuh akses Portal Pengadaan atau keuangan.')


async def _require_finance(request: Request):
    """Boleh MENGUBAH hutang (membuat faktur dari penerimaan)."""
    from routes.shared import require_perm
    return await require_perm(
        request, 'fin.ap.manage', 'finance.manage',
        legacy_roles=FINANCE_LEGACY_ROLES,
        message='Akses ditolak: butuh izin mengelola hutang supplier (AP).')


# ─────────────────────────────────────────────────────────────────────────────
# Number generators
# ─────────────────────────────────────────────────────────────────────────────
async def _gen_ap_number(db) -> str:
    """Nomor invoice hutang AP-YYMM-NNNN — race-safe & formatnya bisa diatur owner
    (kunci `rahaza_ap_invoices.invoice_number`)."""
    yymm = today_wib().strftime('%y%m')
    return await gen_prefixed_number(db, 'rahaza_ap_invoices', 'invoice_number',
                                     f'AP-{yymm}-', 4)


# ─────────────────────────────────────────────────────────────────────────────
# 2026-11-06 (Tahap 1): termin bayar → jatuh tempo. Daftar kode termin = SSOT master pemasok
# (`procurement_suppliers.PAYMENT_TERM_DAYS`: cod, cbd, net7 … net90).
# ─────────────────────────────────────────────────────────────────────────────
def _term_days_of(code) -> Optional[int]:
    import re as _re
    from routes.procurement_suppliers import PAYMENT_TERM_DAYS
    key = _re.sub(r'[\s_\-]', '', str(code or '')).lower()
    if not key:
        return None
    if key in PAYMENT_TERM_DAYS:
        return int(PAYMENT_TERM_DAYS[key])
    m = _re.fullmatch(r'net(\d{1,3})', key)
    return int(m.group(1)) if m else None


async def _resolve_payment_term(db, payload_terms, po_doc, supplier_id) -> tuple:
    """(kode termin, hari) — isian faktur → PO (hari / kode) → master pemasok (hari / kode).
    (None, None) bila tidak ada data termin sama sekali."""
    days = _term_days_of(payload_terms)
    if days is not None:
        return payload_terms, days
    sources = [po_doc or {}]
    if supplier_id:
        sources.append(await db.rahaza_suppliers.find_one(
            {'id': supplier_id}, {'_id': 0, 'payment_terms': 1, 'payment_term_days': 1}) or {})
    for src in sources:
        d = src.get('payment_term_days')
        if d not in (None, ''):
            try:
                return src.get('payment_terms'), max(0, int(d))
            except (TypeError, ValueError):
                pass
        days = _term_days_of(src.get('payment_terms'))
        if days is not None:
            return src.get('payment_terms'), days
    return None, None


def _due_from_terms(issue_date: str, days: Optional[int]) -> str:
    from datetime import date, timedelta
    try:
        d0 = date.fromisoformat(str(issue_date)[:10])
    except ValueError:
        raise HTTPException(400, 'Format tanggal faktur harus YYYY-MM-DD.')
    return (d0 + timedelta(days=int(days or 0))).isoformat()


# ─────────────────────────────────────────────────────────────────────────────
# GRs Available for Invoice
# ─────────────────────────────────────────────────────────────────────────────
@router.get('/grs/available-for-invoice')
async def grs_available_for_invoice(
    vendor_name: Optional[str] = None,
    po_id: Optional[str] = None,
    request: Request = None,
):
    """
    List GRs that are received but NOT yet invoiced.
    
    Criteria:
    - status in ('received', 'completed', 'partial_received') — GR sudah dikerjakan
    - At least one item has received_qty > 0
    - GR doc has no `ap_invoice_id` field yet (not yet invoiced)
    
    Filters: vendor_name, po_id.
    """
    await _require_finance_view(request)
    db = get_db()
    q: Dict[str, Any] = {
        'status': {'$in': list(BILLABLE_GR_STATUSES)},
        '$or': _UNBILLED_OR,
    }
    if vendor_name:
        q['supplier_name'] = {'$regex': vendor_name, '$options': 'i'}
    if po_id:
        q['po_id'] = po_id

    grs = await db.warehouse_receiving.find(q, {'_id': 0}).sort('created_at', -1).limit(200).to_list(200)
    # 13 Des 2026 (Fase 1): PPN bawaan faktur manual = PPN PO-nya (dulu selalu 0% → PPN pemasok PKP terlewat).
    _po_ids = list({g.get('po_id') for g in grs if g.get('po_id')})
    po_ppn = {p['id']: p.get('tax_pct') for p in await db.rahaza_purchase_orders.find(
        {'id': {'$in': _po_ids}}, {'_id': 0, 'id': 1, 'tax_pct': 1}).to_list(len(_po_ids) + 1)} if _po_ids else {}

    out = []
    for gr in grs:
        items = gr.get('items') or []
        total_received = sum(float(i.get('received_qty', 0) or 0) for i in items)
        if total_received <= 0:
            # Skip GR with no actual received qty (might still be a draft)
            continue
        total_rejected = sum(float(i.get('rejected_qty', 0) or 0) for i in items)
        total_net = total_received - total_rejected
        # 2026-11-02 (K11): yang bisa ditagih = qty bersih belum ditagih − potongan nota debit +
        # penerimaan susulan (lepas reject / pengganti) yang belum ditagih — SATU rumus
        # `core.purchase_returns.gr_billable_lines` (dipakai juga saat faktur dibuat).
        billable = pr.gr_billable_lines(gr)
        if not billable:
            continue
        # 2026-11-06 (Tahap 2): nama & satuan baris supaya Keuangan bisa mengetik qty/harga FAKTUR per baris
        by_line = {pr.line_id_of(li): li for li in items}
        for b in billable:
            li = by_line.get(b['gr_item_id']) or {}
            b['material_name'] = li.get('material_name') or li.get('product_name') or li.get('sku') or ''
            if b['type'] == 'late':
                b['material_name'] = f"{b['material_name']} — penerimaan susulan"
            b['unit'] = li.get('base_uom') or li.get('unit') or ''
        receivable_amount = sum(b['amount'] for b in billable)
        out.append({
            'id': gr['id'],
            'receipt_number': gr.get('receipt_number'),
            'po_id': gr.get('po_id'),
            'po_number': gr.get('po_number'),
            'po_tax_pct': po_ppn.get(gr.get('po_id')),
            'supplier_name': gr.get('supplier_name'),
            'supplier_id': gr.get('supplier_id'),
            'supplier_code': gr.get('supplier_code'),
            'status': gr.get('status'),
            'received_at': gr.get('received_at') or gr.get('completed_at') or gr.get('updated_at'),
            'items_count': len(items),
            'total_expected': sum(float(i.get('expected_qty', 0) or 0) for i in items),
            'total_received': total_received,
            'total_rejected': total_rejected,
            'total_net': total_net,
            'receivable_amount': round(receivable_amount, 2),
            'billable_qty': round(sum(b['qty'] for b in billable), 4),
            'late_billable_qty': round(sum(b['qty'] for b in billable if b['type'] == 'late'), 4),
            'already_invoiced': bool(gr.get('ap_invoice_id')),
            'billable_lines': billable,
        })
    return {'total': len(out), 'items': serialize_doc(out)}


# ─────────────────────────────────────────────────────────────────────────────
# 2026-11-02 (K11): faktur MANUAL untuk pemasok yang masih punya GR belum ditagih
# ─────────────────────────────────────────────────────────────────────────────
async def uninvoiced_gr_warning(db, *, vendor_name: Optional[str] = None,
                                supplier_id: Optional[str] = None) -> Dict[str, Any]:
    """Peringatan "gunakan Tagihan dari GR" untuk faktur manual (dipakai layar/endpoint faktur manual).

    Faktur manual didebit ke beban/akun pilihan, BUKAN GRNI — bila pemasok yang sama punya GR yang
    belum ditagih, GRNI tidak pernah tertutup dan barang yang sama bisa ditagih dua kali."""
    if not vendor_name and not supplier_id:
        return {'warning': None, 'grs': [], 'amount': 0.0}
    q: Dict[str, Any] = {'status': {'$in': list(BILLABLE_GR_STATUSES)}, '$or': _UNBILLED_OR}
    if supplier_id:
        q['supplier_id'] = supplier_id
    else:
        import re as _re
        q['supplier_name'] = {'$regex': f'^{_re.escape(vendor_name.strip())}$', '$options': 'i'}
    rows = []
    async for gr in db.warehouse_receiving.find(q, {'_id': 0}):
        billable = pr.gr_billable_lines(gr)
        if billable:
            rows.append({'id': gr['id'], 'receipt_number': gr.get('receipt_number'), 'po_number': gr.get('po_number'),
                         'amount': round(sum(b['amount'] for b in billable), 2)})
    amount = round(sum(r['amount'] for r in rows), 2)
    warning = None
    if rows:
        warning = (f"Pemasok ini masih punya {len(rows)} penerimaan (GR) yang belum ditagih senilai "
                   f"Rp {amount:,.0f} ({', '.join(r['receipt_number'] or '?' for r in rows[:5])}). "
                   "Gunakan Tagihan dari GR — faktur manual tidak menutup Hutang Belum Ditagih (GRNI) "
                   "dan barang yang sama bisa tertagih dua kali.")
    return {'warning': warning, 'grs': rows, 'amount': amount}


@router.get('/grs/uninvoiced-warning')
async def get_uninvoiced_gr_warning(request: Request, vendor_name: Optional[str] = None,
                                    supplier_id: Optional[str] = None):
    await _require_finance_view(request)
    return serialize_doc(await uninvoiced_gr_warning(get_db(), vendor_name=vendor_name, supplier_id=supplier_id))


# ─────────────────────────────────────────────────────────────────────────────
# Create AP Invoice from GR(s)
# ─────────────────────────────────────────────────────────────────────────────
class CreateAPFromGRItem(BaseModel):
    gr_item_id: str
    invoiced_qty: float = Field(..., gt=0)
    unit_price: Optional[float] = Field(default=None, ge=0)  # Override price; default = GR unit_cost
    description: Optional[str] = None


class CreateAPFromGRPayload(BaseModel):
    gr_ids: List[str] = Field(..., min_length=1)
    items_override: Optional[List[CreateAPFromGRItem]] = None  # optional partial invoicing
    tax_pct: Optional[float] = Field(default=0.0, ge=0)   # PPN yang DITAGIH supplier (sesuai fakturnya)
    issue_date: Optional[str] = None
    due_date: Optional[str] = None
    notes: Optional[str] = None
    payment_terms: Optional[str] = None
    supplier_faktur_number: Optional[str] = None             # nomor faktur pajak / invoice supplier
    # 2026-11-06 (Tahap 2): ongkos kirim & potongan di faktur pemasok — dibagi ke baris menurut nilai
    # dan ikut masuk HPP bahan saat faktur dijurnal (core.purchase_costing).
    freight_amount: Optional[float] = Field(default=0.0, ge=0)
    invoice_discount: Optional[float] = Field(default=0.0, ge=0)


# 2026-11-06 (Tahap 2): dua faktur dari GR yang sama pada saat bersamaan dulu sama-sama membaca baris
# "belum ditagih" lalu sama-sama menandainya → GR tertagih dua kali. GR kini DIKLAIM atomik selama faktur
# disusun (pola kunci disposisi karantina); klaim basi (proses mati) dilepas sesudah batas waktu ini.
INVOICE_CLAIM_STALE_MIN = 10


async def _claim_grs(db, gr_ids: list, token: str) -> list:
    from datetime import timedelta
    now = _now()
    claimed = []
    for gid in sorted(set(gr_ids)):
        res = await db.warehouse_receiving.update_one(
            {'id': gid, '$or': [{'invoicing_lock': None},
                                {'invoicing_lock_at': {'$lt': now - timedelta(minutes=INVOICE_CLAIM_STALE_MIN)}}]},
            {'$set': {'invoicing_lock': token, 'invoicing_lock_at': now}})
        if not res.matched_count:
            await _release_grs(db, claimed, token)
            if not await db.warehouse_receiving.find_one({'id': gid}, {'_id': 0, 'id': 1}):
                raise HTTPException(404, f'GR tidak ditemukan: {[gid]}')
            raise HTTPException(409, 'Penerimaan ini sedang dibuatkan faktur oleh pengguna lain. Tunggu sebentar '
                                     'lalu muat ulang daftar "siap ditagih".')
        claimed.append(gid)
    return claimed


async def _release_grs(db, gr_ids: list, token: str) -> None:
    for gid in gr_ids:
        await db.warehouse_receiving.update_one({'id': gid, 'invoicing_lock': token},
                                                {'$set': {'invoicing_lock': None, 'invoicing_lock_at': None}})


@router.post('/ap-invoices/from-gr', status_code=201)
async def create_ap_invoice_from_gr(payload: CreateAPFromGRPayload, request: Request):
    """
    Create AP Invoice from one or more Goods Receipts.

    Workflow:
    1. Validate all GRs exist, status received/completed, not yet invoiced, same vendor.
    2. Build invoice lines from GR.items (received_qty - rejected_qty) × unit_cost.
    3. If `items_override` provided, only invoice those specific lines with custom qty/price.
    4. Create AP Invoice in `rahaza_ap_invoices` with status='draft', linkages to PO + GR(s).
    5. Mark all GRs with ap_invoice_id, ap_invoice_number, invoiced_at.

    2026-11-06 (Tahap 2): GR diklaim atomik selama faktur disusun; harga/qty override = angka faktur
    pemasok yang sebenarnya (Keuangan), ongkir & potongan faktur ikut disimpan.

    Returns the new AP invoice doc.
    """
    user = await _require_finance(request)
    db = get_db()
    token = _uid()
    claimed = await _claim_grs(db, payload.gr_ids, token)
    try:
        return await _create_ap_invoice_from_gr_locked(db, payload, user)
    finally:
        await _release_grs(db, claimed, token)


async def _create_ap_invoice_from_gr_locked(db, payload: CreateAPFromGRPayload, user: dict):
    """Isi `create_ap_invoice_from_gr` — dipanggil SETELAH semua GR-nya diklaim (dibaca ulang di sini)."""
    grs = await db.warehouse_receiving.find(
        {'id': {'$in': payload.gr_ids}}, {'_id': 0}
    ).to_list(length=len(payload.gr_ids))
    found_ids = {g['id'] for g in grs}
    missing = set(payload.gr_ids) - found_ids
    if missing:
        raise HTTPException(404, f'GR tidak ditemukan: {sorted(missing)}')

    # Validate all GRs: status, not yet invoiced, same vendor
    vendor_name = None
    po_ids = set()
    po_numbers = set()
    for gr in grs:
        if gr.get('status') not in BILLABLE_GR_STATUSES:
            raise HTTPException(400, f"GR {gr.get('receipt_number')} status '{gr.get('status')}' belum siap di-invoice.")
        # 2026-11-02 (K11): GR yang sudah difaktur boleh ditagih lagi HANYA untuk baris yang belum
        # ditagih (penerimaan susulan: lepas reject, pengganti tukar barang, musnah ditanggung DA).
        if not pr.gr_billable_lines(gr):
            raise HTTPException(400, f"GR {gr.get('receipt_number')} sudah ditagih seluruhnya"
                                     f"{' (AP ' + str(gr.get('ap_invoice_number')) + ')' if gr.get('ap_invoice_id') else ''}.")
        gr_vendor = (gr.get('supplier_name') or '').strip()
        if not gr_vendor:
            raise HTTPException(400, f"GR {gr.get('receipt_number')} tidak ada supplier_name.")
        if vendor_name is None:
            vendor_name = gr_vendor
        elif vendor_name.lower() != gr_vendor.lower():
            raise HTTPException(400, f'GRs harus dari supplier yang sama. Mismatch: {vendor_name} vs {gr_vendor}.')
        if gr.get('po_id'):
            po_ids.add(gr['po_id'])
        if gr.get('po_number'):
            po_numbers.add(gr['po_number'])

    if not vendor_name:
        raise HTTPException(400, 'Vendor tidak teridentifikasi dari GRs.')

    # Build override map if provided
    override_map = {it.gr_item_id: it for it in (payload.items_override or [])}
    # 2026-11-06 (Tahap 1): qty tagihan dibatasi qty yang BELUM ditagih per baris. Dulu tanpa batas
    # (bisa menagih melebihi barang yang diterima) dan kunci yang tidak dikenal diabaikan diam-diam.
    billable_by_gr = {gr['id']: {b['key']: b for b in pr.gr_billable_lines(gr)} for gr in grs}
    if override_map:
        known = {k: b for m in billable_by_gr.values() for k, b in m.items()}
        unknown = [k for k in override_map if k not in known]
        if unknown:
            raise HTTPException(400, 'Baris tagihan tidak ditemukan atau sudah ditagih seluruhnya: '
                                     + ', '.join(unknown[:5]) + '.')
        label = {pr.line_id_of(li): (li.get('material_name') or li.get('product_name') or li.get('sku') or '?')
                 for gr in grs for li in (gr.get('items') or [])}
        over = [f"{label.get(known[k]['gr_item_id'], '?')}: {ov.invoiced_qty:g} > sisa {known[k]['qty']:g}"
                for k, ov in override_map.items() if ov.invoiced_qty - known[k]['qty'] > 1e-6]
        if over:
            raise HTTPException(400, 'Qty tagihan melebihi qty yang belum ditagih: ' + '; '.join(over[:5]) + '.')

    # Build invoice items
    # 2026-11-02 (K11): baris = `pr.gr_billable_lines` — qty bersih belum ditagih dikurangi qty/nilai
    # yang sudah diselesaikan nota debit, ditambah penerimaan susulan yang belum ditagih (baris
    # tersendiri pada harganya). Kunci override: `gr_item_id` (baris dasar) atau
    # `<gr_item_id>:late:<id>` (penerimaan susulan).
    inv_items: List[Dict[str, Any]] = []
    for gr in grs:
        by_id = {pr.line_id_of(li): li for li in (gr.get('items') or [])}
        for b in pr.gr_billable_lines(gr):
            li = by_id.get(b['gr_item_id']) or {}
            li_id = b['gr_item_id']
            unit_cost = b['price']   # harga GR bersih (setelah potongan nota debit) = dasar GRNI
            if override_map:
                if b['key'] not in override_map:
                    continue
                ov = override_map[b['key']]
                inv_qty = ov.invoiced_qty
                inv_price = ov.unit_price if ov.unit_price is not None else unit_cost
                inv_desc = ov.description or li.get('material_name') or li.get('product_name') or ''
            else:
                if b['qty'] <= 0:
                    continue
                inv_qty = b['qty']
                inv_price = unit_cost
                inv_desc = li.get('material_name') or li.get('product_name') or 'Item'
                if b['type'] == 'late':
                    inv_desc = f"{inv_desc} — penerimaan susulan ({b.get('source') or '-'})"

            amt = round(inv_qty * inv_price, 2)
            inv_items.append({
                'id': _uid(),
                'gr_id': gr['id'],
                'gr_number': gr.get('receipt_number'),
                'gr_line_type': b['type'],
                'late_id': b.get('late_id'),
                'gr_item_id': li_id,
                'po_item_id': li.get('po_item_id'),
                'material_id': li.get('material_id'),
                'material_name': li.get('material_name') or li.get('product_name'),
                'description': inv_desc,
                # `unit` = satuan DASAR (qty di GR selalu satuan dasar, INV-UOM-2);
                # `po_uom` = satuan beli PO supaya faktur bisa dicetak dalam kemasan
                'unit': li.get('base_uom') or li.get('unit') or 'pcs',
                'po_uom': li.get('po_uom') or li.get('base_uom') or li.get('unit') or 'pcs',
                'uom_factor': float(li.get('uom_factor') or 1),
                'qty': inv_qty,
                'qty_input': round(inv_qty / (float(li.get('uom_factor') or 1) or 1), 6),
                'price': inv_price,
                'price_input': round(inv_price * (float(li.get('uom_factor') or 1) or 1), 4),
                'amount': amt,
                'gr_unit_cost': unit_cost,
                'gr_amount': round(inv_qty * unit_cost, 2),
                # 13 Des 2026 (Pengadaan Fase 4): baris jasa — PPN non-PKP-nya ikut ke akun biaya jasa
                **({'item_type': 'service', 'akun_biaya': li.get('akun_biaya') or ''}
                   if li.get('item_type') == 'service' else {}),
            })

    if not inv_items:
        raise HTTPException(400, 'Tidak ada item yang bisa di-invoice (semua sudah di-invoice / quantity 0).')

    subtotal = sum(it['amount'] for it in inv_items)
    # B-10: selisih harga tagihan vs GR tidak boleh mengendap di GRNI. 2026-11-06 (Tahap 2): selisih itu
    # (plus ongkir − potongan, dan PPN non-PKP) masuk HPP bahan saat dijurnal — sisa yang barangnya sudah
    # terpakai ke 5-1900 (core.purchase_costing). `gl_price_variance` = selisih harga baris saja.
    grni_amount = round(sum(it['gr_amount'] for it in inv_items), 2)
    price_variance = round(subtotal - grni_amount, 2)
    freight = round(float(payload.freight_amount or 0), 2)
    discount = round(float(payload.invoice_discount or 0), 2)
    if discount - subtotal > 0.005:
        raise HTTPException(400, 'Potongan faktur tidak boleh melebihi nilai barang.')
    tax_pct = float(payload.tax_pct or 0)
    # DPP PPN = nilai barang − potongan; ongkir dicatat terpisah tanpa PPN (lihat catatan Tahap 2)
    # 13 Des 2026 (Fase 1 pengadaan): PPN & total tagihan dibulatkan ke RUPIAH. Dulu 2 desimal (mis. PPN
    # Rp366.666,63) sementara pembayaran selalu rupiah bulat → tagihan tidak pernah lunas / bayar penuh ditolak.
    tax_amount = float(round((subtotal - discount) * tax_pct / 100))
    total = float(round(subtotal - discount + freight + tax_amount))
    # 2026-11-03 (saklar PKP): non-PKP → PPN supplier tidak dapat dikreditkan = bagian harga beli.
    from core.tax_status import get_tax_profile, input_tax_treatment
    treatment = input_tax_treatment(await get_tax_profile(db), payload.issue_date or _today_iso())

    # Determine supplier linkage (SSOT master) + vendor_code dari PO bila ada
    vendor_code = ''
    supplier_id = None
    supplier_code = None
    po_doc = None
    for gr in grs:
        if gr.get('supplier_id'):
            supplier_id = gr['supplier_id']
            supplier_code = gr.get('supplier_code')
            break
    if po_ids:
        po_doc = await db.rahaza_purchase_orders.find_one(
            {'id': {'$in': list(po_ids)}},
            {'_id': 0, 'vendor_code': 1, 'supplier_id': 1, 'supplier_code': 1,
             'payment_terms': 1, 'payment_term_days': 1})
        if po_doc:
            vendor_code = po_doc.get('vendor_code', '') or po_doc.get('supplier_code', '') or ''
            supplier_id = supplier_id or po_doc.get('supplier_id')
            supplier_code = supplier_code or po_doc.get('supplier_code')
    if not supplier_id and vendor_name:
        # PO/GR lama tanpa tautan: resolusi lewat nama ternormalisasi master supplier
        try:
            from routes.procurement_suppliers import name_key as _nk
            sup = await db.rahaza_suppliers.find_one(
                {'name_key': _nk(vendor_name)}, {'_id': 0, 'id': 1, 'code': 1})
            if sup:
                supplier_id = sup['id']
                supplier_code = sup.get('code')
        except Exception:
            log.debug('resolusi supplier via name_key gagal', exc_info=True)
    if supplier_code and not vendor_code:
        vendor_code = supplier_code

    # 2026-11-06 (Tahap 1): jatuh tempo bawaan = tanggal faktur + termin bayar yang SUDAH ada di data
    # (isian termin → PO → master pemasok). Dulu bawaannya hari ini, jadi tagihan NET 30 langsung
    # tampil jatuh tempo/terlambat.
    issue_date = payload.issue_date or _today_iso()
    term_code, term_days = await _resolve_payment_term(db, payload.payment_terms, po_doc, supplier_id)
    due_date = payload.due_date or _due_from_terms(issue_date, term_days)

    invoice_number = await _gen_ap_number(db)
    doc = {
        'id': _uid(),
        'invoice_number': invoice_number,
        'vendor_name': vendor_name,
        'vendor_code': vendor_code,
        'supplier_id': supplier_id,
        'supplier_code': supplier_code,
        'issue_date': issue_date,
        'due_date': due_date,
        'items': inv_items,
        'subtotal': round(subtotal, 2),
        'freight_amount': freight,
        'invoice_discount': discount,
        'tax_pct': tax_pct,
        'tax_amount': tax_amount,
        'input_tax_treatment': treatment,
        'supplier_faktur_number': (payload.supplier_faktur_number or '').strip()[:40],
        'total': total,
        'paid_amount': 0,
        'balance': total,
        'status': 'draft',
        'notes': payload.notes or f'Auto-created from GR(s) {", ".join(sorted(gr.get("receipt_number","") for gr in grs))}',
        'payment_terms': payload.payment_terms or term_code,
        # P2P 3-way match linkage
        'source': 'gr',
        # C-02: tagihan atas barang yang SUDAH diterima → Dr GRNI (bukan beban), Cr AP
        'gl_debit_code': (await get_mapping(db, 'ap_invoice')).get('debit_grni'),
        'gl_grni_amount': grni_amount,
        'gl_price_variance': price_variance,
        'gr_ids': sorted([gr['id'] for gr in grs]),
        'gr_numbers': sorted([gr.get('receipt_number', '') for gr in grs]),
        'po_ids': sorted(po_ids),
        'po_numbers': sorted(po_numbers),
        'created_at': _now(),
        'updated_at': _now(),
        'created_by': user['id'],
        'created_by_name': user.get('name', ''),
    }
    await db.rahaza_ap_invoices.insert_one(doc)

    # Stamp ap_invoice_id on all GRs — 2026-11-02 (K11): tanda per baris (dasar & susulan) supaya
    # baris yang belum ikut faktur ini tetap bisa ditagih; `ap_invoice_id` dokumen tetap diisi
    # (dibaca layar lain) dan `ap_invoice_ids` menyimpan semua faktur GR ini.
    # 2026-11-06 (Tahap 1): yang dicatat per baris = QTY & nilai GR yang ditagih (bukan sekadar tanda
    # "sudah ditagih"). Tagihan sebagian dulu menandai SELURUH baris tertagih → sisanya tak pernah
    # bisa ditagih dan GRNI-nya mengendap. Tanda faktur baris hanya diisi bila baris tertagih penuh.
    for gr in grs:
        billed: Dict[tuple, list] = {}
        for it in inv_items:
            if it['gr_id'] != gr['id']:
                continue
            k = (it['gr_item_id'], it['gr_line_type'], it.get('late_id'))
            acc = billed.setdefault(k, [0.0, 0.0])
            acc[0] += float(it['qty'])
            acc[1] += float(it['gr_amount'])
        avail = billable_by_gr.get(gr['id']) or {}
        items = gr.get('items') or []
        for li in items:
            lid = pr.line_id_of(li)
            if (lid, 'base', None) in billed:
                q, v = billed[(lid, 'base', None)]
                li['base_billed_qty'] = round(float(li.get('base_billed_qty') or 0) + q, 4)
                li['base_billed_value'] = round(float(li.get('base_billed_value') or 0) + v, 2)
                li['base_ap_invoice_ids'] = list(li.get('base_ap_invoice_ids') or []) + [doc['id']]
                left = float((avail.get(lid) or {}).get('qty') or 0) - q
                li['base_ap_invoice_id'] = doc['id'] if left <= 1e-6 else None
            elif not pr.base_billed(gr, li):
                li['base_ap_invoice_id'] = None     # belum ditagih — tetap muncul di "siap ditagih"
            for lr in li.get('late_receipts') or []:
                k = (lid, 'late', lr.get('id'))
                if k in billed:
                    q, v = billed[k]
                    lr['billed_qty'] = round(float(lr.get('billed_qty') or 0) + q, 4)
                    lr['billed_value'] = round(float(lr.get('billed_value') or 0) + v, 2)
                    lr['ap_invoice_ids'] = list(lr.get('ap_invoice_ids') or []) + [doc['id']]
                    left = float((avail.get(f'{lid}:late:{lr.get("id")}') or {}).get('qty') or 0) - q
                    if left <= 1e-6:
                        lr['ap_invoice_id'] = doc['id']
                        lr['ap_invoice_number'] = invoice_number
        after = {**gr, 'items': items, 'ap_invoice_id': doc['id']}
        await db.warehouse_receiving.update_one({'id': gr['id']}, {
            '$set': {
                'items': items,
                'ap_invoice_id': doc['id'],
                'ap_invoice_number': invoice_number,
                'invoiced_at': _now(),
                'has_unbilled_lines': bool(pr.gr_billable_lines(after)),
                'updated_at': _now(),
            },
            '$addToSet': {'ap_invoice_ids': doc['id']},
        })

    await log_activity(
        user['id'], user.get('name', ''),
        'create_from_gr', 'rahaza_ap_invoices',
        f'Buat AP Invoice {invoice_number} dari {len(grs)} GR. Total Rp {int(total):,}',
    )
    return serialize_doc(doc)


async def release_gr_for_cancelled_invoice(db, inv: Dict[str, Any]) -> List[str]:
    """2026-11-06 (Tahap 1): faktur dari GR DIBATALKAN → baris GR yang ditagihnya bisa ditagih lagi.

    Dulu pembatalan hanya mem-void jurnal faktur (GRNI kembali terbuka) tetapi GR tetap bertanda
    "sudah ditagih" — GRNI mengendap selamanya dan barangnya tidak bisa ditagih ulang. Yang dibalik
    persis qty & nilai yang dicatat faktur itu (`qty`, `gr_amount` per baris). Return nomor GR."""
    released = []
    inv_id = inv.get('id')
    by_gr: Dict[str, list] = {}
    for it in inv.get('items') or []:
        if it.get('gr_id'):
            by_gr.setdefault(it['gr_id'], []).append(it)
    for gr_id, inv_lines in by_gr.items():
        gr = await db.warehouse_receiving.find_one({'id': gr_id}, {'_id': 0})
        if not gr:
            continue
        items = gr.get('items') or []
        by_line = {pr.line_id_of(li): li for li in items}
        for it in inv_lines:
            li = by_line.get(it.get('gr_item_id'))
            if li is None:
                continue
            q, v = float(it.get('qty') or 0), float(it.get('gr_amount') or it.get('amount') or 0)
            if (it.get('gr_line_type') or 'base') == 'late':
                lr = next((x for x in li.get('late_receipts') or [] if x.get('id') == it.get('late_id')), None)
                if lr is None:
                    continue
                lr['billed_qty'] = round(max(0.0, float(lr.get('billed_qty') or 0) - q), 4)
                lr['billed_value'] = round(max(0.0, float(lr.get('billed_value') or 0) - v), 2)
                lr['ap_invoice_ids'] = [x for x in lr.get('ap_invoice_ids') or [] if x != inv_id]
                lr['ap_invoice_id'] = None
                lr['ap_invoice_number'] = None
            else:
                li['base_billed_qty'] = round(max(0.0, float(li.get('base_billed_qty') or 0) - q), 4)
                li['base_billed_value'] = round(max(0.0, float(li.get('base_billed_value') or 0) - v), 2)
                li['base_ap_invoice_ids'] = [x for x in li.get('base_ap_invoice_ids') or [] if x != inv_id]
                li['base_ap_invoice_id'] = None     # baris punya qty belum ditagih lagi
        others = [x for x in (gr.get('ap_invoice_ids') or []) if x != inv_id]
        upd: Dict[str, Any] = {'items': items, 'ap_invoice_ids': others, 'updated_at': _now()}
        if gr.get('ap_invoice_id') == inv_id:
            last = others[-1] if others else None
            last_doc = await db.rahaza_ap_invoices.find_one({'id': last}, {'_id': 0, 'invoice_number': 1}) \
                if last else None
            upd['ap_invoice_id'] = last
            upd['ap_invoice_number'] = (last_doc or {}).get('invoice_number')
        after = {**gr, **upd}
        upd['has_unbilled_lines'] = bool(pr.gr_billable_lines(after))
        await db.warehouse_receiving.update_one({'id': gr_id}, {'$set': upd})
        released.append(gr.get('receipt_number') or gr_id)
    return released


# ─────────────────────────────────────────────────────────────────────────────
# 3-way Match Dashboard
# ─────────────────────────────────────────────────────────────────────────────
def invoice_line_belongs(li: Dict[str, Any], gr_ids: set, po_item_ids: set, single_po: bool) -> bool:
    """Baris faktur milik PO ini? (murni) — lewat GR-nya, atau baris PO-nya; baris lama tanpa keduanya
    dianggap milik PO ini hanya bila fakturnya menagih SATU PO."""
    if li.get('gr_id'):
        return li['gr_id'] in gr_ids
    if li.get('po_item_id'):
        return li['po_item_id'] in po_item_ids
    return single_po


def invoice_share_for_po(inv: Dict[str, Any], gr_ids: set, po_item_ids: set) -> Dict[str, float]:
    """Porsi satu faktur yang milik satu PO (murni, 2026-11-06 Tahap 2) — {subtotal, qty, ratio}.

    `subtotal` = nilai baris barang milik PO ini (dasar pencocokan dengan nilai terima); `ratio` = porsi
    nilai baris itu dari seluruh baris faktur, dipakai membagi total ber-PPN/ongkir & pembayaran."""
    single = len(inv.get('po_ids') or []) <= 1
    items = inv.get('items') or []
    if not items:
        sub = inv.get('subtotal')
        if sub is None:
            sub = float(inv.get('total', 0) or 0) - float(inv.get('tax_amount', 0) or 0)
        return {'subtotal': float(sub or 0) if single else 0.0, 'qty': 0.0, 'ratio': 1.0 if single else 0.0}
    sub_all = sum(float(li.get('amount', 0) or 0) for li in items)
    mine = [li for li in items if invoice_line_belongs(li, gr_ids, po_item_ids, single)]
    sub_mine = sum(float(li.get('amount', 0) or 0) for li in mine)
    if sub_all > 0:
        ratio = sub_mine / sub_all
    else:
        ratio = (len(mine) / len(items)) if items else 0.0
    return {'subtotal': sub_mine, 'qty': sum(float(li.get('qty', 0) or 0) for li in mine), 'ratio': ratio}


@router.get('/3way-match')
async def three_way_match_dashboard(
    request: Request,
    status: Optional[str] = Query(None, description='Filter: matched|variance|over|under|pending'),
    vendor_name: Optional[str] = None,
    supplier_id: Optional[str] = None,
    limit: int = Query(100, ge=1, le=500),
):
    """
    PO ↔ GR ↔ AP Invoice reconciliation dashboard.
    
    Returns one row per PO with:
    - po_id, po_number, vendor_name, total_value (ordered)
    - gr_count, total_received_qty, total_received_value
    - invoice_count, total_invoiced_value, total_paid
    - qty_variance, value_variance, variance_pct
    - status (matched / variance / over / under / pending)
    """
    await _require_finance_view(request)
    db = get_db()

    # 2026-11-06 (Tahap 2): PO yang DIBATALKAN tetap tampil (dengan statusnya) — barang yang sudah
    # diterima/ditagih atas PO itu tetap harus bisa dicocokkan; dulu PO batal hilang dari rekonsiliasi.
    po_query: Dict[str, Any] = {
        'status': {'$in': ['approved', 'partially_received', 'fully_received', 'cancelled']}
    }
    if vendor_name:
        po_query['vendor_name'] = {'$regex': vendor_name, '$options': 'i'}
    if supplier_id:
        po_query['supplier_id'] = supplier_id

    pos = await db.rahaza_purchase_orders.find(
        po_query, {'_id': 0}
    ).sort('po_date', -1).limit(limit).to_list(limit)

    rows = []
    for po in pos:
        po_id = po['id']
        items = po.get('items', []) or []
        total_ordered_qty = sum(float(it.get('qty_ordered', 0) or 0) for it in items)
        # Compute ordered_value: prefer doc field, fallback to summed line subtotals (handles older POs without total_value)
        total_ordered_value = float(po.get('total_value', 0) or 0)
        if total_ordered_value <= 0 and items:
            total_ordered_value = sum(
                float(it.get('subtotal', 0) or 0) or (float(it.get('qty_ordered', 0) or 0) * float(it.get('unit_cost', 0) or 0))
                for it in items
            )

        # GRs
        grs = await db.warehouse_receiving.find(
            {'po_id': po_id, 'status': {'$in': ['received', 'completed', 'partial_received']}},
            {'_id': 0}
        ).to_list(length=200)
        gr_count = len(grs)
        total_received_qty = 0.0
        total_received_value = 0.0
        total_late_qty = 0.0
        for gr in grs:
            for li in (gr.get('items') or []):
                # 2026-11-02 (K11): dasar tagihan = bersih + penerimaan susulan − qty/nilai yang
                # diselesaikan nota debit sebelum faktur (SATU rumus core.purchase_returns.line_values)
                v = pr.line_values(li)
                total_received_qty += v['net_qty'] + v['late_qty'] - v['deducted_qty']
                total_received_value += v['received_value']
                total_late_qty += v['late_qty']
        returned_qty = 0.0
        async for rtp in db[pr.RTP_COLL].find({'po_id': po_id, 'status': {'$in': list(RTP_COUNTED)}}, {'_id': 0}):
            returned_qty += sum(float(ln.get('qty') or 0) for ln in rtp.get('lines') or [])

        # AP Invoices linked
        invoices = await db.rahaza_ap_invoices.find(
            {'po_ids': po_id, 'status': {'$ne': 'cancelled'}},
            {'_id': 0}
        ).to_list(length=200)
        invoice_count = len(invoices)
        total_invoiced_qty = 0.0
        total_invoiced_value = 0.0      # tax-inclusive (for display)
        total_invoiced_subtotal = 0.0   # pre-tax (matching basis vs goods value)
        total_paid = 0.0
        gr_ids_of_po = {g['id'] for g in grs} | {
            g['id'] for g in await db.warehouse_receiving.find({'po_id': po_id}, {'_id': 0, 'id': 1}).to_list(1000)}
        po_item_ids = {it.get('id') for it in items if it.get('id')}
        for inv in invoices:
            # 2026-11-06 (Tahap 2): satu faktur bisa menagih beberapa PO — dulu SELURUH nilainya dihitung
            # di setiap PO. Sekarang hanya baris milik PO ini (lewat GR / baris PO-nya); total ber-PPN,
            # ongkir, dan pembayaran dibagi menurut porsi nilai baris itu.
            share = invoice_share_for_po(inv, gr_ids_of_po, po_item_ids)
            inv_total = float(inv.get('total', 0) or 0)
            total_invoiced_value += inv_total * share['ratio']
            total_invoiced_subtotal += share['subtotal']
            total_paid += float(inv.get('paid_amount', 0) or 0) * share['ratio']
            total_invoiced_qty += share['qty']

        # Variance — compare pre-tax invoice value against goods received value
        # (PPN/tax is not part of the goods value, so it must be excluded here).
        qty_variance = round(total_invoiced_qty - total_received_qty, 4)
        value_variance = round(total_invoiced_subtotal - total_received_value, 2)
        variance_pct = (
            (value_variance / total_received_value * 100) if total_received_value > 0 else 0
        )

        if invoice_count == 0:
            match_status = 'pending'
        elif abs(variance_pct) <= VARIANCE_TOLERANCE_PCT:
            match_status = 'matched'
        elif value_variance > 0:
            match_status = 'over'
        else:
            match_status = 'under'

        if status and status != match_status:
            continue

        rows.append({
            'po_id': po_id,
            'po_number': po.get('po_number'),
            'po_date': po.get('po_date'),
            'vendor_name': po.get('vendor_name'),
            'vendor_code': po.get('vendor_code', '') or po.get('supplier_code', ''),
            'supplier_id': po.get('supplier_id'),
            'supplier_code': po.get('supplier_code'),
            'po_status': po.get('status'),
            'total_ordered_qty': round(total_ordered_qty, 4),
            'total_ordered_value': round(total_ordered_value, 2),
            'gr_count': gr_count,
            'total_received_qty': round(total_received_qty, 4),
            'total_received_value': round(total_received_value, 2),
            'total_late_qty': round(total_late_qty, 4),        # 2026-11-02 (K11) penerimaan susulan
            'total_returned_qty': round(returned_qty, 4),      # 2026-11-02 (K11) kolom "diretur"
            'invoice_count': invoice_count,
            'total_invoiced_qty': round(total_invoiced_qty, 4),
            'total_invoiced_value': round(total_invoiced_value, 2),
            'total_paid': round(total_paid, 2),
            'qty_variance': qty_variance,
            'value_variance': value_variance,
            'variance_pct': round(variance_pct, 2),
            'match_status': match_status,
        })

    # Summary KPIs
    kpis = {
        'total_pos': len(rows),
        'matched': sum(1 for r in rows if r['match_status'] == 'matched'),
        'pending': sum(1 for r in rows if r['match_status'] == 'pending'),
        'variance': sum(1 for r in rows if r['match_status'] in ('over', 'under')),
        'over': sum(1 for r in rows if r['match_status'] == 'over'),
        'under': sum(1 for r in rows if r['match_status'] == 'under'),
        'total_ordered_value': round(sum(r['total_ordered_value'] for r in rows), 2),
        'total_received_value': round(sum(r['total_received_value'] for r in rows), 2),
        'total_invoiced_value': round(sum(r['total_invoiced_value'] for r in rows), 2),
        'total_paid': round(sum(r['total_paid'] for r in rows), 2),
    }

    return {'kpis': kpis, 'rows': rows, 'tolerance_pct': VARIANCE_TOLERANCE_PCT}


@router.get('/3way-match/{po_id}')
async def three_way_match_detail(po_id: str, request: Request):
    """Detail line-by-line PO ↔ GR ↔ AP Invoice reconciliation for one PO."""
    await _require_finance_view(request)
    db = get_db()

    po = await db.rahaza_purchase_orders.find_one({'id': po_id}, {'_id': 0})
    if not po:
        raise HTTPException(404, 'PO tidak ditemukan')

    grs = await db.warehouse_receiving.find({'po_id': po_id}, {'_id': 0}).to_list(length=200)
    invoices = await db.rahaza_ap_invoices.find(
        {'po_ids': po_id, 'status': {'$ne': 'cancelled'}}, {'_id': 0}
    ).to_list(length=200)

    # ── Per-line breakdown ───────────────────────────────────────────────────
    # 2026-08-06 (Portal Pengadaan) BUGFIX: dulu kunci baris = `material_id`.
    # Satu PO yang memesan MATERIAL SAMA dua kali (mis. 10 karton + 5 bungkus,
    # atau harga beda per batch) membuat kedua baris SALING MENIMPA ⇒ satu baris
    # hilang dari rekonsiliasi dan variance jadi salah. Kunci kanonik sekarang
    # adalah `po_items[].id` (stabil & unik), dengan peta bantu material_id →
    # baris HANYA bila material itu muncul sekali (kompatibilitas GR/invoice lama
    # yang tidak menyimpan `po_item_id`).
    po_items = po.get('items') or []
    line_map: Dict[str, Dict[str, Any]] = {}
    mid_alias: Dict[str, Any] = {}   # material_id -> line key | None (bila ambigu)
    for idx, it in enumerate(po_items):
        key = it.get('id') or f"line-{idx}"
        factor = float(it.get('uom_factor') or 1) or 1
        line_map[key] = {
            'po_item_id': it.get('id'),
            'material_id': it.get('material_id'),
            'material_code': it.get('material_code'),
            'material_name': (it.get('material_name') or it.get('description')
                              or '(item bebas)'),
            'unit': it.get('base_uom') or it.get('unit', 'pcs'),
            'uom': it.get('uom') or it.get('base_uom') or it.get('unit', 'pcs'),
            'uom_factor': factor,
            'po_qty': float(it.get('qty_ordered', 0) or 0),
            'po_qty_input': round(float(it.get('qty_ordered', 0) or 0) / factor, 6),
            'po_unit_cost': float(it.get('unit_cost', 0) or 0),
            'po_unit_cost_input': float(it.get('unit_cost_input')
                                        or float(it.get('unit_cost', 0) or 0) * factor),
            'po_subtotal': float(it.get('subtotal', 0) or 0)
            or round(float(it.get('qty_ordered', 0) or 0) * float(it.get('unit_cost', 0) or 0), 2),
            'received_qty': 0,
            'rejected_qty': 0,
            'net_qty': 0,
            'late_qty': 0,        # 2026-11-02 (K11): penerimaan susulan (lepas reject / pengganti)
            'returned_qty': 0,    # 2026-11-02 (K11): qty Retur Pembelian (dikirim/selesai)
            'deducted_qty': 0,    # qty yang diselesaikan nota debit sebelum faktur
            'received_value': 0,
            'invoiced_qty': 0,
            'invoiced_amount': 0,
        }
        mid = it.get('material_id')
        if mid:
            mid_alias[mid] = key if mid not in mid_alias else None

    def _resolve_line(li: Dict[str, Any]):
        k = li.get('po_item_id')
        if k and k in line_map:
            return k
        mid = li.get('material_id')
        if mid and mid_alias.get(mid):
            return mid_alias[mid]
        return None

    for gr in grs:
        for li in (gr.get('items') or []):
            key = _resolve_line(li)
            if not key:
                continue
            rq = float(li.get('received_qty', 0) or 0)
            rj = float(li.get('rejected_qty', 0) or 0)
            v = pr.line_values(li)   # 2026-11-02 (K11): harga baris SSOT + susulan − nota debit
            line_map[key]['received_qty'] += rq
            line_map[key]['rejected_qty'] += rj
            line_map[key]['late_qty'] += v['late_qty']
            line_map[key]['deducted_qty'] += v['deducted_qty']
            line_map[key]['net_qty'] += v['net_qty'] + v['late_qty'] - v['deducted_qty']
            line_map[key]['received_value'] += v['received_value']

    async for rtp in db[pr.RTP_COLL].find({'po_id': po_id, 'status': {'$in': list(RTP_COUNTED)}}, {'_id': 0}):
        for ln in rtp.get('lines') or []:
            key = _resolve_line(ln)
            if key:
                line_map[key]['returned_qty'] += float(ln.get('qty') or 0)

    gr_ids_of_po = {g['id'] for g in grs}
    po_item_ids = {it.get('id') for it in po_items if it.get('id')}
    for inv in invoices:
        single = len(inv.get('po_ids') or []) <= 1
        for li in (inv.get('items') or []):
            # 2026-11-06 (Tahap 2): faktur multi-PO — baris PO lain (material sama) tidak ikut terhitung
            if not invoice_line_belongs(li, gr_ids_of_po, po_item_ids, single):
                continue
            key = _resolve_line(li)
            if not key:
                continue
            line_map[key]['invoiced_qty'] += float(li.get('qty', 0) or 0)
            line_map[key]['invoiced_amount'] += float(li.get('amount', 0) or 0)

    # Compute variance + status per line
    lines = []
    for key, ld in line_map.items():
        qty_variance = round(ld['invoiced_qty'] - ld['net_qty'], 4)
        value_variance = round(ld['invoiced_amount'] - ld['received_value'], 2)
        variance_pct = (value_variance / ld['received_value'] * 100) if ld['received_value'] > 0 else 0
        if ld['invoiced_qty'] == 0:
            status = 'pending'
        elif abs(variance_pct) <= VARIANCE_TOLERANCE_PCT:
            status = 'matched'
        elif value_variance > 0:
            status = 'over'
        else:
            status = 'under'
        ld.update({
            'qty_variance': qty_variance,
            'value_variance': value_variance,
            'variance_pct': round(variance_pct, 2),
            'match_status': status,
            'po_subtotal': round(ld['po_subtotal'], 2),
            'received_value': round(ld['received_value'], 2),
            'invoiced_amount': round(ld['invoiced_amount'], 2),
        })
        lines.append(ld)

    return {
        'po': serialize_doc(po),
        'grs': serialize_doc(grs),
        'invoices': serialize_doc(invoices),
        'lines': lines,
        'tolerance_pct': VARIANCE_TOLERANCE_PCT,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 2026-11-02 (K11): Retur Pembelian & Nota Debit — router-nya DIGABUNG ke router ini (prefix
# /api/rahaza, satu pendaftaran di server.py), karena keduanya satu siklus hutang pemasok.
# Diimpor di AKHIR berkas: modul itu memakai `_require_finance` dari berkas ini (impor malas).
# ─────────────────────────────────────────────────────────────────────────────
from routes.rahaza_purchase_returns import router as _purchase_returns_router  # noqa: E402

router.include_router(_purchase_returns_router)
