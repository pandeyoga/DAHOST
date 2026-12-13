"""
CV. Dewi Aditya ERP — Procurement Request (Request Pengadaan)

Workflow pengadaan aset/barang internal dengan approval multi-level:
  Draft → Submitted → Dept Approval → Finance Approval → Approved / Rejected

Collections:
  dewi_procurement_requests — request utama
  dewi_procurement_items    — item detail per request
  dewi_procurement_approvals — log approval per request

Endpoints:
  GET    /api/procurement/dashboard         — summary stats
  GET    /api/procurement/requests          — list requests (paginated)
  POST   /api/procurement/requests          — buat request baru
  GET    /api/procurement/requests/{id}     — detail request
  PUT    /api/procurement/requests/{id}     — update (only draft)
  POST   /api/procurement/requests/{id}/submit   — submit ke approval
  POST   /api/procurement/requests/{id}/approve  — approve (dept/finance)
  POST   /api/procurement/requests/{id}/reject   — reject
  POST   /api/procurement/requests/{id}/cancel   — cancel (by requester)
  POST   /api/procurement/requests/{id}/complete — mark completed + optional link asset
  GET    /api/procurement/inbox             — items awaiting my approval
  GET    /api/procurement/requests/{id}/timeline — approval timeline
"""
from fastapi import APIRouter, Request, HTTPException, Query
from database import get_db
from utils.counters import gen_prefixed_number
from core.doc_number_policy import issue_number
from auth import require_auth
from core import uom as _uom          # SSOT konversi satuan (INV-UOM-1/2)
from core import bom_uom as _bom_uom  # cakupan lebar: kemasan + global + kain
from datetime import datetime, timezone
import re
from typing import Optional
import uuid
import math
import logging
from utils.waktu import today_wib, wib_day_bounds_utc

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/procurement", tags=["procurement"])
# SESI #19 — kunci kebijakan penomoran PR (registry `data/doc_number_registry.py`).
PR_DOCNUM_KEY = "dewi_procurement_requests.request_number"


def _uid(): return str(uuid.uuid4())
def _now(): return datetime.now(timezone.utc)


# ─── Communication Hub Notification Helper ────────────────────────────────
PROCUREMENT_CHANNEL_NAME = "procurement-notifications"


async def _get_or_create_procurement_channel(db) -> dict:
    """Lazily create the system channel for procurement notifications.

    Channel ini bersifat public (semua user dapat join/lihat). Initial members
    diisi user yang berperan sebagai dept_head/finance/admin/manager.
    """
    ch = await db.comm_channels.find_one({"name": PROCUREMENT_CHANNEL_NAME}, {"_id": 0})
    if ch:
        return ch
    # Auto-populate members with privileged roles (best-effort)
    initial_members = []
    try:
        users_cursor = db.users.find(
            {"$or": [
                {"role": {"$in": ["admin", "manager", "dept_head", "finance"]}},
                {"is_admin": True},
            ]},
            {"_id": 0, "id": 1},
        )
        async for u in users_cursor:
            if u.get("id"):
                initial_members.append(u["id"])
    except Exception:
        logging.getLogger(__name__).debug("suppressed exception", exc_info=True)
    # Also add ALL active users so everyone gets procurement notifications
    try:
        all_users_cursor = db.users.find({"is_active": {"$ne": False}}, {"_id": 0, "id": 1})
        async for u in all_users_cursor:
            if u.get("id"):
                initial_members.append(u["id"])
    except Exception:
        logging.getLogger(__name__).debug("suppressed exception", exc_info=True)
    initial_members = list(set(initial_members))
    doc = {
        "id": _uid(),
        "name": PROCUREMENT_CHANNEL_NAME,
        "description": "Notifikasi otomatis approval/penolakan permintaan pengadaan.",
        "type": "public",
        "members": initial_members,
        "department": None,
        "created_by": "system",
        "created_by_name": "System",
        "archived": False,
        "created_at": _now(),
        "updated_at": _now(),
        "last_message": None,
        "last_message_at": None,
        "is_system": True,
    }
    await db.comm_channels.insert_one(dict(doc))
    return doc


async def _notify_procurement_event(
    db,
    pr: dict,
    actor: dict,
    action: str,            # "approved" | "rejected" | "final_approved"
    new_status: str,
    comment: str = "",
):
    """Post system message ke channel #procurement-notifications dan DM ke requester.

    Best-effort: error apapun di-log tapi tidak mem-block flow approval utama.
    """
    try:
        # Lazy import untuk hindari circular dependency
        from routes.dewi_communication import comm_manager  # type: ignore

        req_no = pr.get("request_number", "")
        title = pr.get("title", "")
        requester_id = pr.get("requested_by")
        status_label = STATUS_LABELS.get(new_status, new_status)
        action_label = {
            "approved": "✅ Disetujui",
            "rejected": "❌ Ditolak",
            "final_approved": "🎉 Disetujui (Final)",
        }.get(action, action.capitalize())

        body_lines = [
            f"{action_label} — Permintaan Pengadaan",
            f"No: {req_no}",
            f"Judul: {title}",
            f"Status: {status_label}",
            f"Oleh: {actor.get('name', '') or actor.get('email', '')}",
        ]
        if comment:
            body_lines.append(f"Catatan: {comment}")
        content = "\n".join(body_lines)

        # 1) Post ke channel #procurement-notifications
        try:
            ch = await _get_or_create_procurement_channel(db)
            ch_msg = {
                "id": _uid(),
                "channel_id": ch["id"],
                "conversation_id": None,
                "sender_id": "system",
                "sender_name": "System",
                "sender_email": "",
                "content": content,
                "message_type": "system_procurement",
                "file_url": None,
                "file_name": None,
                "file_size": None,
                "reply_to_id": None,
                "reply_to_preview": None,
                "reactions": {},
                "edited": False,
                "deleted": False,
                "meta": {
                    "pr_id": pr.get("id"),
                    "request_number": req_no,
                    "action": action,
                    "new_status": new_status,
                },
                "created_at": _now(),
                "updated_at": _now(),
            }
            await db.comm_messages.insert_one(ch_msg)
            await db.comm_channels.update_one(
                {"id": ch["id"]},
                {"$set": {
                    "last_message": content.split("\n", 1)[0],
                    "last_message_at": _now(),
                    "updated_at": _now(),
                }},
            )
            # Pastikan requester ada di channel agar bisa melihat
            if requester_id and requester_id not in (ch.get("members") or []):
                await db.comm_channels.update_one(
                    {"id": ch["id"]},
                    {"$addToSet": {"members": requester_id}},
                )
            members = list(set((ch.get("members") or []) + ([requester_id] if requester_id else [])))
            msg_out = {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in ch_msg.items() if k != "_id"}
            await comm_manager.broadcast_to_users(members, {
                "type": "new_message",
                "data": {"message": msg_out, "channel_id": ch["id"], "scope": "channel"},
            })
        except Exception as e:
            logger.warning(f"[procurement-notif] gagal post ke channel: {e}")

        # 2) DM ke requester (jika bukan dirinya sendiri)
        if requester_id and requester_id != actor.get("id"):
            try:
                from routes.dewi_communication import _get_or_create_conversation  # type: ignore
                conv = await _get_or_create_conversation(db, "system", requester_id)
                dm_msg = {
                    "id": _uid(),
                    "channel_id": None,
                    "conversation_id": conv["id"],
                    "sender_id": "system",
                    "sender_name": "System",
                    "sender_email": "",
                    "content": content,
                    "message_type": "system_procurement",
                    "file_url": None,
                    "file_name": None,
                    "file_size": None,
                    "reply_to_id": None,
                    "reply_to_preview": None,
                    "reactions": {},
                    "edited": False,
                    "deleted": False,
                    "meta": {
                        "pr_id": pr.get("id"),
                        "request_number": req_no,
                        "action": action,
                        "new_status": new_status,
                    },
                    "created_at": _now(),
                    "updated_at": _now(),
                }
                await db.comm_messages.insert_one(dm_msg)
                await db.comm_conversations.update_one(
                    {"id": conv["id"]},
                    {"$set": {
                        "last_message": content.split("\n", 1)[0],
                        "last_message_at": _now(),
                        "updated_at": _now(),
                    }},
                )
                dm_out = {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in dm_msg.items() if k != "_id"}
                await comm_manager.send_to_user(requester_id, {
                    "type": "new_message",
                    "data": {"message": dm_out, "conv_id": conv["id"], "scope": "dm"},
                })
            except Exception as e:
                logger.warning(f"[procurement-notif] gagal DM requester: {e}")
    except Exception as e:
        # Top-level safety net — jangan pernah mem-block flow approval karena notif
        logger.warning(f"[procurement-notif] error tak terduga: {e}")


def _ser(doc):
    if not doc:
        return doc
    doc = {k: v for k, v in doc.items() if k != '_id'}
    for k, v in doc.items():
        if isinstance(v, datetime):
            doc[k] = v.isoformat()
        elif isinstance(v, list):
            doc[k] = [_ser(i) if isinstance(i, dict) else i for i in v]
    return doc


STATUS_FLOW = {
    "draft":            ["submitted", "cancelled"],
    "submitted":        ["dept_approved", "rejected", "cancelled"],
    "dept_approved":    ["finance_approved", "rejected"],
    "finance_approved": ["approved"],
    "approved":         ["in_procurement", "completed"],
    "in_procurement":   ["partially_received", "received", "approved", "completed"],
    "partially_received": ["received", "completed"],
    "received":         ["completed"],
    "rejected":         [],
    "completed":        [],
    "cancelled":        [],
}

STATUS_LABELS = {
    "draft":            "Draft",
    "submitted":        "Menunggu Persetujuan Dept",
    "dept_approved":    "Menunggu Persetujuan Finance",
    "finance_approved": "Menunggu Final Approval",
    "approved":         "Disetujui",
    "in_procurement":   "Dipesan",
    "partially_received": "Diterima sebagian",
    "received":         "Diterima",
    "completed":        "Selesai",
    "rejected":         "Ditolak",
    "cancelled":        "Dibatalkan",
}


async def _gen_pr_number(db, requested: str = "") -> str:
    """Nomor PR lewat SATU PINTU kebijakan penomoran (SESI #19).

    Dulu selalu otomatis (`gen_prefixed_number`), sehingga owner yang memindah
    "Permintaan Pengadaan (PR)" ke MANUAL di Administrasi Sistem → Penomoran Dokumen
    melihat setelannya tersimpan tetapi PR baru tetap bernomor otomatis.
    `issue_number` menegakkan modenya: MANUAL → nomor wajib diisi & wajib mengikuti
    pola; OTOMATIS → nomor ketikan ditolak dengan menyebut nomor yang akan dipakai.
    """
    return await issue_number(db, PR_DOCNUM_KEY, requested=requested)


# ─── Dashboard ────────────────────────────────────────────────────────────

@router.get("/dashboard")
async def procurement_dashboard(request: Request):
    user = await require_auth(request)
    db = get_db()
    total = await db.dewi_procurement_requests.count_documents({})
    pending = await db.dewi_procurement_requests.count_documents(
        {"status": {"$in": ["submitted", "dept_approved", "finance_approved"]}}
    )
    approved = await db.dewi_procurement_requests.count_documents({"status": "approved"})
    completed = await db.dewi_procurement_requests.count_documents({"status": "completed"})
    rejected = await db.dewi_procurement_requests.count_documents({"status": "rejected"})
    my_requests = await db.dewi_procurement_requests.count_documents({"requested_by": user["id"]})
    # "Menunggu persetujuan SAYA" — dulu menghitung SEMUA PR di status
    # submitted/dept_approved tanpa peduli apakah user memang approvernya (dan
    # melewatkan finance_approved sama sekali), jadi angkanya menyesatkan.
    # Sekarang memakai mesin yang sama dengan inbox.
    _pending = await db.dewi_procurement_requests.find(
        {"status": {"$in": list(PENDING_STATUSES)}}, {"_id": 0}
    ).to_list(500)
    _cfg = await _chain_config(db)
    _u = await _with_department(db, user)
    try:
        from core.pr_approval import pending_for_user
        my_pending_approval = len(await pending_for_user(db, user))
    except Exception:  # noqa: BLE001
        # F13 — DULU jatuh ke perhitungan lama TANPA SUARA. Bahayanya spesifik:
        # angka badge di dashboard akan dihitung dengan ATURAN BERBEDA dari inbox
        # (`pending_for_user` adalah SSOT-nya). Jadi dashboard bilang "3 menunggu
        # persetujuan Anda" sementara inbox-nya kosong — dan karena mesinnya
        # rusak diam-diam, tidak ada yang tahu mana yang benar. Fallback tetap
        # dipakai supaya dashboard tidak 500, tapi kini bersuara.
        logger.exception(
            "[procurement] mesin persetujuan SSOT (core.pr_approval.pending_for_user) "
            "gagal — badge dashboard memakai perhitungan cadangan yang bisa BERBEDA "
            "dari inbox; user=%s", (user or {}).get('id'))
        my_pending_approval = sum(
            1 for p in _pending
            if _eval_approval(p, _u, _pr_chain(p, _cfg))["can_approve"]
        )

    # Total value approved this month
    # Awal bulan WIB dalam UTC. `submitted_at` disimpan sebagai datetime BSON (`_now()`); dulu
    # dibandingkan dengan string 'YYYY-MM-01' ⇒ beda tipe ⇒ total selalu 0. String lama tetap diterima.
    month_start = wib_day_bounds_utc(today_wib().replace(day=1))[0]
    agg = await db.dewi_procurement_requests.aggregate([
        {"$match": {"status": {"$in": ["approved", "completed"]},
                    "$or": [{"submitted_at": {"$gte": month_start}},
                            {"submitted_at": {"$gte": month_start.isoformat()}}]}},
        {"$group": {"_id": None, "total": {"$sum": "$total_estimated"}}}
    ]).to_list(1)
    total_value_approved = agg[0]["total"] if agg else 0

    recent = await db.dewi_procurement_requests.find(
        {}, {"_id": 0, "id": 1, "request_number": 1, "title": 1, "status": 1, "total_estimated": 1,
             "created_at": 1, "requested_by_name": 1}
    ).sort("created_at", -1).limit(5).to_list(5)

    return {
        "summary": {"total": total, "pending": pending, "approved": approved,
                    "completed": completed, "rejected": rejected,
                    "my_requests": my_requests, "my_pending_approval": my_pending_approval,
                    "total_value_approved_this_month": round(total_value_approved, 2)},
        "recent": [_ser(r) for r in recent],
    }


# ─── Requests CRUD ────────────────────────────────────────────────────────

@router.get("/requests")
async def list_requests(
    request: Request,
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    status: Optional[str] = None,
    my_only: bool = Query(False),
    search: Optional[str] = None,
    priority: Optional[str] = None,
    # F13-B (sesi #12) — pengurutan WAJIB dikerjakan SERVER.
    # Kalau layar mengurutkan sendiri, ia hanya bisa mengurutkan halaman yang
    # sedang dibuka. Pertanyaan yang membuat kolom ini ada — "PR mana yang
    # nilainya PALING BESAR?" — akan dijawab dengan urutan 15 baris pertama,
    # dan jawabannya terlihat meyakinkan padahal salah. Itu lebih berbahaya
    # daripada tidak ada pengurutan sama sekali.
    sort_by: str = Query("created_at"),
    sort_dir: str = Query("desc", pattern="^(asc|desc)$"),
    asal: Optional[str] = None,
):
    user = await require_auth(request)
    db = get_db()
    query = {}
    if status:
        query["status"] = status
    # 13 Des 2026 (Fase 2b, D7): menu Request Aksesoris = layar PR yang sama, disaring ke permintaan aksesoris
    if asal == "aksesoris":
        query["origin"] = {"$in": list(PR_ASAL_AKSESORIS)}
    if my_only:
        query["requested_by"] = user["id"]
    if priority:
        query["priority"] = priority
    if search:
        query["$or"] = [
            {"title": {"$regex": search, "$options": "i"}},
            {"request_number": {"$regex": search, "$options": "i"}},
        ]
    total = await db.dewi_procurement_requests.count_documents(query)
    skip = (page - 1) * limit
    # Daftar putih: nama kolom datang dari browser, jadi ia tidak boleh langsung
    # masuk ke kueri. Kolom yang tidak dikenal jatuh ke `created_at` — diam-diam
    # mengurutkan dengan kolom karangan akan menghasilkan urutan acak yang
    # terlihat sah.
    _SORTABLE = {
        "created_at", "submitted_at", "needed_by", "total_estimated",
        "request_number", "title", "priority", "status", "department",
        "request_type", "requested_by_name",
    }
    _key = sort_by if sort_by in _SORTABLE else "created_at"
    _dir = -1 if sort_dir == "desc" else 1
    items = await db.dewi_procurement_requests.find(
        query, {"_id": 0}
    ).sort(_key, _dir).skip(skip).limit(limit).to_list(limit)
    # Flag izin dari SERVER (SSOT). Frontend dilarang menghitung ulang daftar
    # peran — itulah penyebab tombol Setujui/Tolak hilang bagi approver asli.
    cfg = await _chain_config(db)
    out_items = []
    _u = await _with_department(db, user)
    for i in items:
        o = _ser(i)
        o.update(_eval_approval(i, _u, _pr_chain(i, cfg)))
        out_items.append(o)
    return {
        "items": out_items,
        "pagination": {"page": page, "page_size": limit, "total": total,
                       "total_pages": math.ceil(total / limit) if total else 1}
    }


async def _norm_pr_items(db, raw_items, *, reject_fg: bool = False, wajib_master: bool = False):
    """Normalisasi item PR **dengan dukungan material master + satuan SSOT**.

    `reject_fg` (2026-11-07, Tahap 6 PG1): PR yang DIKETIK (tanpa `origin`) menolak barang jadi — barang jadi
    tidak dibeli. PR otomatis (belanja mingguan, kekurangan aksesoris) tidak diubah perilakunya.

    2026-08-06 (Portal Pengadaan) — sebelumnya item PR hanya teks bebas
    (`name`, `unit` default "pcs"), sehingga saat PR dijadikan PO barisnya
    kehilangan `material_id` dan satuan tidak pernah dikonversi. Sekarang:

      · `material_id` OPSIONAL — bila diisi, kode/nama/satuan dasar diambil dari
        master dan qty dikonversi ke satuan dasar (INV-UOM-2).
      · `uom` = satuan beli yang diminta pemohon (mis. "ktn"). `qty` tetap
        angka yang diketik pemohon dalam satuan itu; `qty_base` hasil konversi.
      · `estimated_price` = harga per satuan `uom`; `estimated_price_base`
        harga per satuan dasar (INV-UOM-1).
    """
    raw_items = list(raw_items or [])
    ids = [i.get("material_id") for i in raw_items if i.get("material_id")]
    mats = await db.rahaza_materials.find(
        {"id": {"$in": list(set(ids))}}, {"_id": 0}).to_list(len(ids) + 5) if ids else []
    mmap = {m["id"]: m for m in mats}
    if reject_fg:
        from core.procurement_guards import finished_goods_error
        fg_err = finished_goods_error(mats, "Permintaan Pengadaan")
        if fg_err:
            raise HTTPException(400, fg_err)

    out = []
    for i in raw_items:
        mid = i.get("material_id") or None
        mat = mmap.get(mid) if mid else None
        if mid and not mat:
            raise HTTPException(400, f"Material {mid} tidak ditemukan di master.")

        name = (i.get("name") or (mat or {}).get("name") or "").strip()
        if not name:
            continue
        # 13 Des 2026 (Fase 2b): baris ASET = barang inventaris tanpa master barang (kategori aset wajib);
        # PR Bahan / Bahan pembantu wajib memilih barang dari master (barang baru dibuat lewat "Barang baru").
        jenis = "asset" if (i.get("item_type") == "asset" and not mat) else ("material" if mat else "bebas")
        if i.get("item_type") == "service" and not mat:
            jenis = "service"   # 13 Des 2026 (Fase 4): baris JASA (tanpa master barang, berakun biaya)
        kategori_aset = None
        akun_biaya = ""
        if jenis == "service":
            akun_biaya = str(i.get("akun_biaya") or "").strip()
            if akun_biaya:
                acc = await db.rahaza_coa_accounts.find_one({"code": akun_biaya}, {"_id": 0, "type": 1, "is_group": 1})
                from core.jasa_po import AKUN_BIAYA_JENIS
                if not acc or acc.get("is_group") or str(acc.get("type") or "").upper() not in AKUN_BIAYA_JENIS:
                    raise HTTPException(400, f"Akun biaya {akun_biaya} untuk {name} bukan akun beban.")
        if jenis == "asset":
            from routes.rahaza_fixed_assets import ASSET_CATEGORIES
            kategori_aset = str(i.get("asset_category") or "").strip().lower()
            if kategori_aset not in ASSET_CATEGORIES:
                raise HTTPException(400, f"Pilih kategori aset untuk {name}.")
        elif jenis == "bebas" and wajib_master:
            raise HTTPException(400, f"'{name}' belum ada di master barang. Pilih dari master, atau buat lewat "
                                     "tombol Barang baru dengan spesifikasi lengkap.")
        base = _uom.base_uom_of(mat) if mat else (
            _bom_uom.norm_unit(i.get("uom") or i.get("unit")) or "pcs")
        uom_in = _bom_uom.norm_unit(i.get("uom") or i.get("unit") or base) or base
        if mat:
            try:
                factor, source = _bom_uom.factor_to_base(mat, uom_in)
            except _uom.UomError as e:
                raise HTTPException(400, f"{mat.get('code') or mid}: {e}")
        else:
            factor, source = 1.0, "freeform"

        qty = float(i.get("qty") or 1)
        price = float(i.get("estimated_price") or 0)
        qty_base = round(qty * factor, 4)
        price_base = round(price / factor, 6) if factor else price
        out.append({
            "id": i.get("id") or _uid(),
            "material_id": mid,
            "material_code": (mat or {}).get("code") or i.get("material_code") or "",
            "name": name,
            "specification": i.get("specification", ""),
            "qty": round(qty, 6),
            "unit": uom_in,          # kompatibilitas lama (dulu teks bebas)
            "uom": uom_in,
            "uom_factor": round(float(factor), 8),
            "uom_source": source,
            "base_uom": base,
            "qty_base": qty_base,
            "estimated_price": round(price, 4),
            "estimated_price_base": price_base,
            "total_price": round(qty * price, 2),
            "suggested_supplier_id": i.get("suggested_supplier_id") or None,
            "notes": i.get("notes", ""),
            "item_type": jenis,
            **({"asset_category": kategori_aset} if kategori_aset else {}),
            **({"akun_biaya": akun_biaya} if jenis == "service" else {}),
        })
    return out


async def build_pr_doc(db, user: dict, body: dict, *, origin: str = "",
                       origin_week: str = "") -> dict:
    """Susun dokumen PR (BELUM disimpan) — SATU definisi untuk semua jalur.

    2026-08-23 (sesi #33) — dipakai `POST /requests` (diketik manual) **dan**
    Daftar Belanja Mingguan (`core/shopping_list` → `/api/rahaza/shopping-list/
    create-pr`). Dulu jalur kedua tidak ada; kalau ia menyusun dokumennya sendiri,
    satuan/harga-per-satuan-dasar/penomoran bisa menyimpang dari PR manual tanpa
    ada yang tahu. `origin` + `origin_week` = jejak asal usul (dipakai layar
    riwayat belanja mingguan & penjaga anti dobel belanja).
    """
    body = body or {}
    title = (body.get("title") or "").strip()
    if not title:
        raise HTTPException(400, "Judul permintaan wajib diisi.")
    items = await _norm_pr_items(db, body.get("items", []), reject_fg=not origin,
                                 wajib_master=(body.get("request_type") in PR_JENIS_WAJIB_MASTER))
    if not items:
        raise HTTPException(400, "Minimal 1 item harus diisi.")

    total_est = sum(float(i["total_price"]) for i in items)
    pr_number = await _gen_pr_number(db, (body.get("request_number") or "").strip())
    # 2026-11-07 (OR1): departemen dari Struktur Organisasi (ejaan unit); kosong = departemen KARYAWAN
    # pemohon — sumber & kunci yang sama dengan penyetuju tahap departemen (`core.departments`).
    from core.departments import canonical_department, user_department
    department = await canonical_department(db, body.get("department") or await user_department(db, user))
    doc = {
        "id": _uid(),
        "request_number": pr_number,
        "title": title,
        "description": (body.get("description") or "").strip(),
        "items": items,
        "total_estimated": round(total_est, 2),
        "justification": (body.get("justification") or "").strip(),
        "priority": body.get("priority", "medium"),  # low | medium | high | urgent
        "request_type": body.get("request_type") or "bahan",  # bahan | bahan_pembantu | asset (+ jenis lama)
        "department": department,
        "needed_by": body.get("needed_by") or None,
        "suggested_supplier_id": body.get("suggested_supplier_id") or None,
        "requested_by": user["id"],
        "requested_by_name": user.get("name", ""),
        "status": "draft",
        "approval_steps": [],
        # Rantai persetujuan baru dibekukan saat submit (nilai PR masih bisa
        # berubah selama draft), jadi di sini masih kosong.
        "approval_chain": [],
        "current_approver_stage": None,
        "current_approver_role": None,
        "submitted_at": None,
        "approved_at": None,
        "rejected_at": None,
        "rejection_reason": None,
        "linked_asset_ids": [],
        "created_at": _now(),
        "updated_at": _now(),
    }
    if origin:
        doc["origin"] = origin
        doc["origin_week"] = origin_week
    return doc


@router.post("/requests")
async def create_request(request: Request):
    user = await require_auth(request)
    db = get_db()
    body = await request.json()
    # 13 Des 2026 (Fase 2b, D7): menu Request Aksesoris memakai layar PR yang sama dan menandai asalnya
    asal = "aksesoris" if body.get("asal") == "aksesoris" else ""
    doc = await build_pr_doc(db, user, body)
    if asal:
        doc["origin"] = asal
    # 12 Nov 2026 (K-M2): pengaman Merchandiser — bahan yang (menurut BOM) hanya dipakai model lambat/mati wajib
    # beralasan (HTTP 428 + `alasan_merchandiser`). Draf otomatis dari sistem (build_pr_doc langsung) tidak lewat sini.
    from core import merchandiser as mc
    temuan, alasan = await mc.jaga(db, langkah="pr_bahan", alasan=body.get("alasan_merchandiser"), user=user,
                                   hari_ini=today_wib(), material_ids=[i.get("material_id") for i in doc["items"]])
    if temuan:
        doc["merchandiser_events"] = [mc.jejak("pr_bahan", temuan, alasan, user)]
    await db.dewi_procurement_requests.insert_one(doc)
    return _ser(doc)


# ─── Barang baru & satuan beli dari Pengadaan (owner 13 Des 2026, Fase 2b) ──────────────────────────────────
@router.post("/requests/barang-baru")
async def buat_barang_baru(request: Request):
    """Barang yang belum ada di master dibuat langsung dari form PR — WAJIB lengkap (jenis, kategori, kelompok,
    nama, spesifikasi, satuan stok, satuan beli + isinya; kain: warna, lebar, gramasi). Kode dibuat otomatis.
    Barang serupa (jenis + nama + warna sama) ditolak dan kodenya disebutkan supaya dipilih saja."""
    from core import barang_baru as bb, material_fields, uom
    from routes.rahaza_inventory_shared import MATERIAL_UNITS
    user = await require_auth(request)
    db = get_db()
    isian, galat = bb.periksa_barang_baru(await request.json(), MATERIAL_UNITS)
    if galat:
        raise HTTPException(400, "Barang baru belum lengkap: " + " ".join(galat))
    kat = await db.rahaza_material_categories.find_one(
        {"$or": [{"id": isian["category"]}, {"code": isian["category"]}]}, {"_id": 0})
    if not kat:
        raise HTTPException(400, "Kategori barang tidak dikenal — pilih dari daftar.")
    rx = {"$regex": f"^{re.escape(isian['name'])}$", "$options": "i"}
    kembar = await db.rahaza_materials.find_one(
        {"type": isian["type"], "name": rx, "active": {"$ne": False},
         **({"color": {"$regex": f"^{re.escape(isian['color'])}$", "$options": "i"}} if isian["color"] else {})},
        {"_id": 0, "code": 1, "name": 1})
    if kembar:
        raise HTTPException(409, f"Barang serupa sudah ada di master: {kembar.get('code')} — {kembar.get('name')}. "
                                 "Pilih barang itu saja.")
    awalan = bb.awalan_kode(isian["type"], isian["sub_category"])
    kode_ada = [m.get("code") async for m in db.rahaza_materials.find(
        {"code": {"$regex": f"^{re.escape(awalan)}"}}, {"_id": 0, "code": 1})]
    kode = bb.kode_berikut(awalan, kode_ada)
    try:
        uom_patch = uom.apply_payload({"unit": isian["unit"], "purchase_uom": isian["satuan_beli"],
                                       "uoms": bb.baris_uoms(isian["unit"], isian["satuan_beli"], isian["isi_satuan_beli"])})
    except uom.UomError as e:
        raise HTTPException(400, f"Satuan tidak valid: {e}")
    doc = {
        "id": _uid(), "code": kode, "name": isian["name"], "type": isian["type"], "unit": isian["unit"],
        "category": kat.get("id") or kat.get("code"), "category_name": kat.get("name") or "",
        "sub_category": isian["sub_category"],
        **material_fields.mirror("composition", isian["spesifikasi"]),
        "color": isian["color"], "notes": isian["notes"], "min_stock": 0.0, "unit_cost": 0.0,
        "reorder_point": 0.0, "gsm": isian["gsm"], "width_cm": isian["width_cm"],
        **uom_patch,
        "active": True, "dibuat_dari": "pengadaan", "created_by": user["id"],
        "created_by_name": user.get("name", ""), "created_at": _now(), "updated_at": _now(),
    }
    await db.rahaza_materials.insert_one(doc)
    from auth import log_activity
    await log_activity(user["id"], user.get("name", ""), "create", "rahaza.material", f"{kode} (dari Pengadaan)")
    return _ser(doc)


@router.post("/requests/satuan-beli")
async def tambah_satuan_beli(request: Request):
    """Tambah satuan beli pemasok ke barang master (mis. 1 roll = 2.240 cm) dan jadikan bawaan di PR/PO."""
    from core import barang_baru as bb, uom
    from routes.rahaza_inventory_shared import MATERIAL_UNITS
    user = await require_auth(request)
    db = get_db()
    body = await request.json()
    mat = await db.rahaza_materials.find_one({"id": body.get("material_id"), "active": {"$ne": False}}, {"_id": 0})
    if not mat:
        raise HTTPException(404, "Barang tidak ditemukan di master.")
    kode = uom.canonical_unit(body.get("code"))
    try:
        isi = float(body.get("factor") or 0)
    except (TypeError, ValueError):
        isi = 0.0
    if kode not in MATERIAL_UNITS:
        raise HTTPException(400, "Pilih satuan beli dari daftar.")
    base = uom.base_uom_of(mat)
    if isi <= 0:
        raise HTTPException(400, f"Isi 1 {kode} dalam {base} wajib lebih dari 0.")
    rows, galat = bb.tambah_satuan_beli(mat.get("uoms") or [], base, kode, isi)
    if galat:
        raise HTTPException(409 if "sudah ada" in galat else 400, galat)
    try:
        patch = uom.apply_payload({"unit": base, "uoms": rows, "purchase_uom": kode}, current=mat)
    except uom.UomError as e:
        raise HTTPException(400, f"Satuan tidak valid: {e}")
    await db.rahaza_materials.update_one({"id": mat["id"]}, {"$set": {**patch, "updated_at": _now()}})
    from auth import log_activity
    await log_activity(user["id"], user.get("name", ""), "update", "rahaza.material",
                       f"{mat.get('code')}: satuan beli 1 {kode} = {isi:g} {base}")
    return {"ok": True, "material_id": mat["id"], "purchase_unit": kode, "factor": isi, "base_unit": base}


@router.get("/requests/akun-biaya-jasa")
async def akun_biaya_jasa(request: Request):
    """13 Des 2026 (Fase 4): pilihan akun biaya untuk baris PR Jasa (akun beban aktif, bukan grup)."""
    await require_auth(request)
    from core.jasa_po import AKUN_BIAYA_JENIS
    db = get_db()
    rows = await db.rahaza_coa_accounts.find(
        {"active": True, "is_group": {"$ne": True}, "type": {"$in": list(AKUN_BIAYA_JENIS)}},
        {"_id": 0, "code": 1, "name": 1, "type": 1}).sort("code", 1).to_list(500)
    return {"items": rows}


@router.get("/requests/{req_id}")
async def get_request(req_id: str, request: Request):
    user = await require_auth(request)
    db = get_db()
    req = await db.dewi_procurement_requests.find_one({"id": req_id}, {"_id": 0})
    if not req:
        raise HTTPException(404, "Request tidak ditemukan.")
    user = await _with_department(db, user)
    cfg = await _chain_config(db)
    out = _ser(req)
    out.update(_eval_approval(req, user, _pr_chain(req, cfg)))
    return out


@router.put("/requests/{req_id}")
async def update_request(req_id: str, request: Request):
    user = await require_auth(request)
    db = get_db()
    req = await db.dewi_procurement_requests.find_one({"id": req_id})
    if not req:
        raise HTTPException(404, "Request tidak ditemukan.")
    if req["status"] != "draft":
        raise HTTPException(400, "Hanya request berstatus draft yang bisa diubah.")
    if req["requested_by"] != user["id"] and user.get("role") not in ("superadmin", "admin"):
        raise HTTPException(403, "Tidak diizinkan.")
    body = await request.json()
    update = {}
    if "title" in body:
        update["title"] = body["title"]
    if "description" in body:
        update["description"] = body["description"]
    if "justification" in body:
        update["justification"] = body["justification"]
    if "priority" in body:
        update["priority"] = body["priority"]
    if "department" in body:   # 2026-11-07 (OR1): ejaan unit Struktur Organisasi
        from core.departments import canonical_department
        update["department"] = await canonical_department(db, body["department"])
    m_temuan, m_alasan = [], ""
    if "items" in body:
        items = await _norm_pr_items(db, body["items"], reject_fg=not req.get("origin"),
                                     wajib_master=(body.get("request_type") or req.get("request_type")) in PR_JENIS_WAJIB_MASTER)
        if not items:
            raise HTTPException(400, "Minimal 1 item harus diisi.")
        update["items"] = items
        update["total_estimated"] = round(sum(float(i["total_price"]) for i in items), 2)
        # 12 Nov 2026 (K-M2): hanya bahan yang BARU ditambahkan ke draf yang diperiksa pengaman Merchandiser.
        from core import merchandiser as mc
        m_temuan, m_alasan = await mc.jaga(db, langkah="pr_bahan", alasan=body.get("alasan_merchandiser"),
                                           user=user, hari_ini=today_wib(),
                                           material_ids=mc.bahan_baru(req.get("items"), items))
    if "needed_by" in body:
        update["needed_by"] = body["needed_by"] or None
    if "suggested_supplier_id" in body:
        update["suggested_supplier_id"] = body["suggested_supplier_id"] or None
    if "request_type" in body:
        update["request_type"] = body["request_type"]
    if update:
        update["updated_at"] = _now()
        await db.dewi_procurement_requests.update_one({"id": req_id}, {"$set": update})
    if m_temuan:
        await mc.catat(db, "dewi_procurement_requests", req_id, "pr_bahan", m_temuan, m_alasan, user)
    return {"ok": True}


# ═════════════════════════════════════════════════════════════════════════════
# MESIN PERSETUJUAN — DIPINDAH ke `core/pr_approval.py` (2026-08-07)
# ═════════════════════════════════════════════════════════════════════════════
# Alasan: laporan owner "purchase request di aksesoris & gudang harusnya
# tersambung ke procurement". Request Pembelian Aksesoris (`acc_purchase_requests`)
# sekarang memakai aturan yang SAMA, jadi mesinnya tidak boleh tinggal di satu
# router. Daftar peran / aturan tahap yang ditulis dua kali adalah akar bug
# 2026-08-06 (inbox) dan 2026-08-07 (tombol UI) — jangan diulang.
#
# Nama-nama lama di-ekspor ulang di bawah supaya konsumen yang sudah ada
# (routes/approval_badge.py, scripts/poc_approval_chain.py) tidak perlu diubah.
from core.pr_approval import (  # noqa: E402
    PENDING_STATUSES, STAGE_DEPT, STAGE_LABELS,
    SUPER_APPROVER_ROLES,
    chain_config as _chain_config,
    compute_chain as _compute_chain,
    doc_chain as _pr_chain,
    eval_approval as _eval_approval,
    next_stage_after as _next_stage_after,
    status_after_stage as _status_after_stage,
    with_department as _with_department,
)
from core.pr_approval import notify_requester as _notify_requester_bell  # noqa: E402
from core.pr_approval import notify_stage_approvers as _notify_stage_bell  # noqa: E402


async def _notify_stage_approvers(db, pr: dict, stage: str, chain: list):
    await _notify_stage_bell(db, pr, stage, chain, module_id="proc-requests",
                             number=pr.get("request_number", ""),
                             title=pr.get("title", ""),
                             kind_label="Permintaan Pengadaan")


async def _notify_requester(db, pr: dict, *, title: str, body: str, severity: str = "info"):
    await _notify_requester_bell(db, pr, title=title, body=body, severity=severity,
                                 module_id="proc-requests",
                                 number=pr.get("request_number", ""))


# ─── Workflow Actions ─────────────────────────────────────────────────────

@router.post("/requests/{req_id}/submit")
async def submit_request(req_id: str, request: Request):
    user = await require_auth(request)
    db = get_db()
    req = await db.dewi_procurement_requests.find_one({"id": req_id})
    if not req:
        raise HTTPException(404, "Request tidak ditemukan.")
    if req["status"] != "draft":
        raise HTTPException(400, "Hanya request draft yang bisa disubmit.")
    if req["requested_by"] != user["id"] and (user.get("role") or "").lower() not in SUPER_APPROVER_ROLES:
        raise HTTPException(403, "Tidak diizinkan.")
    return await submit_pr_doc(db, req, user)


async def submit_pr_doc(db, req: dict, user: dict) -> dict:
    """Transisi draft → submitted untuk SATU PR (validasi status/hak di pemanggil).

    2026-11-06 (Tahap 2): diekstrak dari endpoint /submit supaya PR yang lahir otomatis dari
    Request Pembelian Aksesoris & kekurangan aksesoris PO memakai transisi yang SAMA persis."""
    req_id = req["id"]
    # Rantai persetujuan DIBEKUKAN di sini — bukan dihitung ulang setiap kali
    # dibaca. Kalau owner mengubah ambang nilai besok, PR yang sudah berjalan
    # tidak boleh tiba-tiba berpindah jalur atau kehilangan tahap yang sudah
    # disetujui (jejak audit harus tetap masuk akal).
    cfg = await _chain_config(db)
    chain = _compute_chain(req.get("total_estimated"), cfg)

    step = {
        "id": _uid(),
        "step": "submit",
        "stage": None,
        "actor_id": user["id"],
        "actor_name": user.get("name", ""),
        "actor_role": (user.get("role") or "").lower(),
        "action": "submitted",
        "action_label": "Diajukan",
        "comment": "",
        "timestamp": _now().isoformat(),
    }
    await db.dewi_procurement_requests.update_one(
        {"id": req_id},
        {"$set": {"status": "submitted", "submitted_at": _now(),
                  "approval_chain": chain,
                  "approval_thresholds": dict(cfg),
                  "current_approver_stage": STAGE_DEPT,
                  # Field lama menyimpan "dept_head" (peran yang tidak ada di app
                  # ini). Sekarang berisi KUNCI TAHAP yang sah supaya konsumen
                  # lama tidak menunjuk peran hantu.
                  "current_approver_role": STAGE_DEPT,
                  "updated_at": _now()},
         "$push": {"approval_steps": step}}
    )
    pr_after = {**req, "status": "submitted", "approval_chain": chain}
    await _notify_stage_approvers(db, pr_after, STAGE_DEPT, chain)
    return {"ok": True, "new_status": "submitted", "approval_chain": chain,
            "stage": STAGE_DEPT, "stage_label": STAGE_LABELS[STAGE_DEPT],
            "total_stages": len(chain)}


@router.post("/requests/{req_id}/approve")
async def approve_request(req_id: str, request: Request):
    """Setujui tahap persetujuan yang sedang aktif.

    Gerbangnya adalah `_eval_approval` (SSOT) — tahap, peran, larangan
    self-approval, larangan dua tahap oleh orang yang sama, dan batas departemen
    ditegakkan di satu tempat yang SAMA dengan yang dipakai inbox & tombol UI.
    admin/owner boleh menembus, tapi penembusannya dicatat.
    """
    user = await require_auth(request)
    db = get_db()
    req = await db.dewi_procurement_requests.find_one({"id": req_id})
    if not req:
        raise HTTPException(404, "Request tidak ditemukan.")
    if req["status"] not in PENDING_STATUSES:
        raise HTTPException(400, f"Status '{req['status']}' tidak bisa diapprove.")

    cfg = await _chain_config(db)
    chain = _pr_chain(req, cfg)
    ev = _eval_approval(req, await _with_department(db, user), chain)
    if not ev["can_approve"]:
        raise HTTPException(403, ev["blocked_reason"]
                            or "Akses ditolak: Anda tidak berhak menyetujui permintaan ini.")
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 — body opsional
        body = {}
    comment = (body.get("comment") or "").strip()

    stage = ev["stage"]
    next_status = _status_after_stage(chain, stage)
    next_stage = _next_stage_after(chain, stage)
    action_label = f"Disetujui — {STAGE_LABELS.get(stage, stage)}"
    if ev["is_override"]:
        action_label += " (override admin)"

    step = {
        "id": _uid(),
        "step": req["status"],          # status SEBELUM approve (kompatibilitas riwayat lama)
        "stage": stage,
        "actor_id": user["id"],
        "actor_name": user.get("name", "") or user.get("email", ""),
        "actor_role": (user.get("role") or "").lower(),
        "action": "approved",
        "action_label": action_label,
        "comment": comment,
        "override": bool(ev["is_override"]),
        "override_reasons": list(ev["override_reasons"]),
        "timestamp": _now().isoformat(),
    }
    update_fields = {
        "status": next_status,
        "approval_chain": chain,
        "current_approver_stage": next_stage,
        "current_approver_role": next_stage,
        "updated_at": _now(),
    }
    if next_status == "approved":
        update_fields["approved_at"] = _now()
    # 2026-11-06 (pola P9): status & tahap aktif di filter — klik ganda / setuju-tolak bersamaan tidak
    # lagi mencatat tahap yang sama dua kali atau menimpa keputusan lain.
    res = await db.dewi_procurement_requests.update_one(
        {"id": req_id, "status": req["status"], "current_approver_stage": req.get("current_approver_stage")},
        {"$set": update_fields, "$push": {"approval_steps": step}}
    )
    if not res.matched_count:
        raise HTTPException(409, "Permintaan ini baru saja diproses pengguna lain — muat ulang daftar.")
    # Notifikasi ke Communication Hub (best-effort)
    pr_after = {**req, **update_fields}
    await _notify_procurement_event(
        db,
        pr_after,
        actor=user,
        action=("final_approved" if next_status == "approved" else "approved"),
        new_status=next_status,
        comment=comment,
    )
    # Bel notifikasi: approver TAHAP BERIKUTNYA, atau pembuat PR bila sudah tuntas.
    if next_stage:
        await _notify_stage_approvers(db, pr_after, next_stage, chain)
    else:
        await _notify_requester(
            db, pr_after, severity="success",
            title="Permintaan Pengadaan Anda disetujui penuh",
            body=(f"{req.get('request_number', '')} — {req.get('title', '')}\n"
                  "Semua tahap persetujuan selesai. Langkah berikutnya: "
                  "terbitkan Purchase Order ke supplier."))
    return {"ok": True, "new_status": next_status, "stage_approved": stage,
            "stage_label": STAGE_LABELS.get(stage, ""),
            "next_stage": next_stage,
            "next_stage_label": STAGE_LABELS.get(next_stage, "") if next_stage else "",
            "override": bool(ev["is_override"]),
            "override_reasons": list(ev["override_reasons"]),
            "approval_chain": chain, "total_stages": len(chain)}


@router.post("/requests/{req_id}/reject")
async def reject_request(req_id: str, request: Request):
    """Tolak permintaan. Gerbang & pencatatan override sama dengan `/approve`."""
    user = await require_auth(request)
    db = get_db()
    req = await db.dewi_procurement_requests.find_one({"id": req_id})
    if not req:
        raise HTTPException(404, "Request tidak ditemukan.")
    if req["status"] not in PENDING_STATUSES:
        raise HTTPException(400, "Tidak bisa ditolak pada status ini.")

    cfg = await _chain_config(db)
    chain = _pr_chain(req, cfg)
    ev = _eval_approval(req, await _with_department(db, user), chain)
    if not ev["can_reject"]:
        raise HTTPException(403, ev["blocked_reason"]
                            or "Akses ditolak: Anda tidak berhak menolak permintaan ini.")
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    reason = (body.get("reason") or body.get("comment") or "").strip()
    if not reason:
        # Dulu alasan opsional ⇒ PR ditolak tanpa penjelasan dan pemohon tidak
        # tahu apa yang harus diperbaiki.
        raise HTTPException(400, "Alasan penolakan wajib diisi agar pemohon tahu "
                                 "apa yang harus diperbaiki.")
    action_label = f"Ditolak — {STAGE_LABELS.get(ev['stage'], ev['stage'] or '')}"
    if ev["is_override"]:
        action_label += " (override admin)"
    step = {
        "id": _uid(),
        "step": req["status"],
        "stage": ev["stage"],
        "actor_id": user["id"],
        "actor_name": user.get("name", "") or user.get("email", ""),
        "actor_role": (user.get("role") or "").lower(),
        "action": "rejected",
        "action_label": action_label,
        "comment": reason,
        "override": bool(ev["is_override"]),
        "override_reasons": list(ev["override_reasons"]),
        "timestamp": _now().isoformat(),
    }
    res = await db.dewi_procurement_requests.update_one(
        {"id": req_id, "status": req["status"]},   # 2026-11-06 (pola P9)
        {"$set": {"status": "rejected", "rejected_at": _now(), "rejection_reason": reason,
                  "current_approver_stage": None, "current_approver_role": None,
                  "updated_at": _now()},
         "$push": {"approval_steps": step}}
    )
    if not res.matched_count:
        raise HTTPException(409, "Permintaan ini baru saja diproses pengguna lain — muat ulang daftar.")
    # Notifikasi ke Communication Hub (best-effort)
    pr_after = {**req, "status": "rejected", "rejection_reason": reason}
    await _notify_procurement_event(
        db,
        pr_after,
        actor=user,
        action="rejected",
        new_status="rejected",
        comment=reason,
    )
    await _notify_requester(
        db, pr_after, severity="warning",
        title="Permintaan Pengadaan Anda ditolak",
        body=(f"{req.get('request_number', '')} — {req.get('title', '')}\n"
              f"Tahap: {STAGE_LABELS.get(ev['stage'], '-')}\n"
              f"Alasan: {reason}"))
    return {"ok": True, "new_status": "rejected", "override": bool(ev["is_override"])}



@router.post("/requests/{req_id}/cancel")
async def cancel_request(req_id: str, request: Request):
    user = await require_auth(request)
    db = get_db()
    req = await db.dewi_procurement_requests.find_one({"id": req_id})
    if not req:
        raise HTTPException(404, "Request tidak ditemukan.")
    if req["status"] not in ("draft", "submitted"):
        raise HTTPException(400, "Hanya request draft/submitted yang bisa dibatalkan.")
    if req["requested_by"] != user["id"] and user.get("role") not in ("superadmin", "admin"):
        raise HTTPException(403, "Tidak diizinkan.")
    res = await db.dewi_procurement_requests.update_one(
        {"id": req_id, "status": {"$in": ["draft", "submitted"]}},   # 2026-11-06 (pola P9)
        {"$set": {"status": "cancelled", "updated_at": _now()}}
    )
    if not res.matched_count:
        raise HTTPException(409, "Permintaan ini baru saja diproses pengguna lain — muat ulang daftar.")
    return {"ok": True}


@router.post("/requests/{req_id}/complete")
async def complete_request(req_id: str, request: Request):
    await require_auth(request)
    db = get_db()
    req = await db.dewi_procurement_requests.find_one({"id": req_id})
    if not req:
        raise HTTPException(404, "Request tidak ditemukan.")
    if req["status"] not in ("approved", "in_procurement", "partially_received", "received"):
        raise HTTPException(400, "Hanya PR yang sudah disetujui/dipesan/diterima yang bisa ditandai selesai.")
    body = await request.json()
    linked_asset_ids = body.get("linked_asset_ids", [])
    from core import doc_lock
    res = await db.dewi_procurement_requests.update_one(
        {"id": req_id, "status": {"$in": ["approved", "in_procurement", "partially_received", "received"]},
         **doc_lock.lock_free("po_lock")},
        {"$set": {"status": "completed", "linked_asset_ids": linked_asset_ids, "updated_at": _now()}}
    )
    if not res.matched_count:
        raise HTTPException(409, "Permintaan ini baru saja diproses pengguna lain — muat ulang daftar.")
    return {"ok": True}


@router.get("/inbox")
async def get_approval_inbox(
    request: Request,
    scope: str = Query("relevant", description="relevant | all | mine"),
    department: Optional[str] = Query(None),
):
    """Kotak persetujuan GABUNGAN: semua permintaan pembelian yang menunggu
    KEPUTUSAN SAYA — Permintaan Pengadaan **dan** Request Pembelian Aksesoris.

    2026-08-07 (laporan owner "purchase request aksesoris/gudang harusnya
    tersambung ke procurement"): `acc_purchase_requests` dulu punya alur
    persetujuan sendiri TANPA RBAC (siapa pun yang login bisa menyetujui, bahkan
    pembuatnya) dan tidak pernah muncul di sini. Sekarang keduanya memakai satu
    mesin `core/pr_approval.py`, jadi pekerjaan pembelian tidak lagi tersebar di
    dua inbox. Setiap item membawa `kind` ("pr"/"acc_pr") dan `api_base` supaya
    UI tahu ke endpoint mana aksi disetujui/ditolak dikirim.

    scope:
      relevant (bawaan) — hanya yang benar-benar bisa saya setujui sekarang
      mine              — permintaan saya sendiri yang sedang menunggu persetujuan
      all               — semua PR pending (admin/owner saja; selain itu jatuh ke relevant)
    """
    user = await require_auth(request)
    db = get_db()
    is_admin = (user.get("role") or "").lower() in SUPER_APPROVER_ROLES

    if scope == "relevant" or (scope == "all" and not is_admin):
        from core.pr_approval import pending_for_user
        items = await pending_for_user(db, user)
        if department and is_admin:   # 2026-11-07 (OR1): kunci departemen yang sama dengan persetujuan
            from core.departments import same_department
            items = [i for i in items if same_department(i.get("department"), department)]
        return items

    query = {"status": {"$in": list(PENDING_STATUSES)}}
    if scope == "mine":
        query["requested_by"] = user["id"]
    if department and is_admin:
        query["department"] = department

    items = await db.dewi_procurement_requests.find(
        query, {"_id": 0}
    ).sort("submitted_at", 1).to_list(500)

    cfg = await _chain_config(db)
    result = []
    _u = await _with_department(db, user)
    for i in items:
        ev = _eval_approval(i, _u, _pr_chain(i, cfg))
        out = _ser(i)
        out.update(ev)
        out.update({"kind": "pr", "kind_label": "Pengadaan",
                    "api_base": "/api/procurement/requests",
                    "module_id": "proc-requests"})
        result.append(out)

    if scope == "mine":
        # Request Aksesoris milik saya juga harus bisa dilacak di satu tempat.
        from core.pr_approval import acc_material_map, normalize_acc_pr
        accs = await db.acc_purchase_requests.find(
            {"status": "Submitted", "requested_by": user["id"]}, {"_id": 0}
        ).to_list(500)
        cfgc = cfg
        mats = await acc_material_map(db, accs)
        for d in accs:
            chain = _pr_chain(d, cfgc)
            ev = _eval_approval(d, _u, chain,
                                stage=d.get("current_approver_stage") or STAGE_DEPT)
            out = _ser(normalize_acc_pr(d, mats))
            out.update(ev)
            result.append(out)
    return result


@router.get("/requests/{req_id}/timeline")
async def get_request_timeline(req_id: str, request: Request):
    user = await require_auth(request)
    db = get_db()
    req = await db.dewi_procurement_requests.find_one({"id": req_id}, {"_id": 0})
    if not req:
        raise HTTPException(404, "Request tidak ditemukan.")
    cfg = await _chain_config(db)
    ev = _eval_approval(req, user, _pr_chain(req, cfg))
    return {"steps": req.get("approval_steps", []), "current_status": req["status"],
            "chain": ev["chain"], "approval_chain": ev["approval_chain"],
            "total_stages": ev["total_stages"], "stage": ev["stage"],
            "stage_label": ev["stage_label"],
            "next_approver_label": ev["next_approver_label"]}


@router.delete("/requests/{req_id}")
async def delete_request(req_id: str, request: Request):
    """Hapus permintaan.

    Dibuat 2026-08-07: `scripts/verify_pr_inbox_roles.py` memanggil endpoint ini
    untuk membersihkan PR uji, tetapi endpoint-nya TIDAK PERNAH ADA (404 ditelan
    karena best-effort) — itulah sebabnya PR uji `UJI INBOX — kancing plastik`
    menumpuk di data demo. Aturan:
      · pemohon boleh menghapus PR-nya sendiri selama masih `draft`;
      · admin/owner boleh menghapus PR apa pun yang BELUM punya PO terkait
        (PR yang sudah menghasilkan PO tidak boleh hilang dari jejak audit).
    """
    user = await require_auth(request)
    db = get_db()
    req = await db.dewi_procurement_requests.find_one({"id": req_id}, {"_id": 0})
    if not req:
        raise HTTPException(404, "Request tidak ditemukan.")
    is_admin = (user.get("role") or "").lower() in SUPER_APPROVER_ROLES
    if not is_admin:
        if req.get("requested_by") != user.get("id"):
            raise HTTPException(403, "Hanya pemohon atau admin yang boleh menghapus permintaan ini.")
        if req.get("status") != "draft":
            raise HTTPException(400, "Hanya permintaan berstatus draft yang bisa dihapus. "
                                     "Gunakan Batalkan untuk permintaan yang sudah diajukan.")
    elif req.get("linked_po_id") or req.get("linked_po_number"):
        raise HTTPException(400, "Permintaan ini sudah menghasilkan Purchase Order "
                                 f"({req.get('linked_po_number')}) — tidak boleh dihapus.")
    await db.dewi_procurement_requests.delete_one({"id": req_id})
    logger.info("[procurement] PR %s dihapus oleh %s (%s)",
                req.get("request_number"), user.get("email"), user.get("role"))
    return {"ok": True, "deleted": req.get("request_number")}


# ─── Create PO from Approved PR ──────────────────────────────────────────────

async def _gen_po_number_proc(db) -> str:
    prefix = f"PO-{today_wib().strftime('%Y%m%d')}-"
    # RC-5 fix: atomic race-safe numbering (was count_documents()+1 -> dup/E11000; po_number is unique-indexed)
    return await gen_prefixed_number(db, "rahaza_purchase_orders", "po_number", prefix, 3)



def _po_nilai_ppn(po_items: list, body: dict, sup_fields: dict) -> dict:
    """Nilai + PPN PO dari PR — aturan yang SAMA dengan PO biasa (routes.rahaza_po._nilai_po/_ppn_po)."""
    from routes.rahaza_po import _nilai_po, _ppn_po
    return _nilai_po(po_items, _ppn_po(body, {}, sup_fields.get("supplier_pkp")))


@router.post("/requests/{req_id}/create-po")
async def create_po_from_pr(req_id: str, request: Request):
    """Buat Purchase Order (PO) dari PR yang sudah Approved.

    2026-08-06 (Portal Pengadaan) — versi lama membuang `material_id`, tidak
    mengenal Master Supplier, dan tidak mengonversi satuan. Akibatnya PO hasil PR
    tidak bisa masuk stok kanonik saat GR (item tanpa `material_id` dilewati oleh
    `warehouse.py`) dan harganya bisa salah kali/bagi. Sekarang PR→PO membawa:
    `material_id`, satuan beli + faktor, harga per satuan dasar, dan `supplier_id`.

    Body:
        supplier_id            (str, disarankan — Master Supplier)
        vendor_name            (str, dipakai bila supplier_id kosong)
        vendor_contact / vendor_address (str, optional — override)
        expected_delivery_date (str YYYY-MM-DD, optional)
        notes                  (str, optional)
        items_override         (list, optional: [{item_id, uom, qty, unit_cost}])
    """
    user = await require_auth(request)
    db = get_db()
    # 2026-11-06 (pola P9): PR DIKUNCI selama PO disusun. Dulu klik ganda sama-sama lolos cek
    # `linked_po_id` kosong → DUA PO terbit untuk satu PR (PR hanya menaut yang terakhir).
    from core import doc_lock
    token = await doc_lock.claim(db, "dewi_procurement_requests", req_id, field="po_lock", actor=user,
                                 not_found="PR tidak ditemukan.",
                                 busy="PO untuk PR ini sedang dibuat pengguna lain. Muat ulang daftar PR.")
    try:
        return await _create_po_from_pr_locked(db, req_id, request, user)
    finally:
        await doc_lock.release(db, "dewi_procurement_requests", req_id, token, field="po_lock")


async def _create_po_from_pr_locked(db, req_id: str, request: Request, user: dict):
    """13 Des 2026 (Fase 2a, keputusan owner — analisis alur PR–PO §9):
      * HARGA AKTUAL wajib diisi per baris (perkiraan PR hanya pembanding);
      * satu PR boleh dipecah ke beberapa PO — hanya baris/qty yang dipilih ikut, sisanya tetap bisa dipesan;
      * PO ≤ nilai PR + 5% → langsung DISETUJUI (PR-nya sudah melewati persetujuan); bila lebih, hanya
        KELEBIHANNYA yang diajukan sesuai batas nilai (termasuk PPN);
      * data pemasok (kontak, alamat, PKP, termin bawaan) dari master — tidak diketik ulang; yang dipilih adalah
        lokasi kirim, cara bayar (tempo/COD/bayar di muka/DP), dan PPN.
    Body: {supplier_id, lokasi_kirim_id, payment_terms, dp_pct?, payment_term_days?, tax_pct?,
           expected_delivery_date?, notes?, items: [{item_id, qty, unit_cost}]}  (qty & harga per satuan baris PR).
    Kompatibilitas: `items_override` lama = semua baris yang masih bisa dipesan."""
    from core import pengadaan_alur as alur
    from core.pr_approval import (PO_STAGE_ROLES, chain_config, notify_stage_approvers)
    from routes.rahaza_po import (
        _norm_po_items as _po_items, _resolve_supplier as _po_supplier,
        _gen_po_number as _po_number, _enrich_po as _po_enrich, _lokasi_kirim,
    )
    pr = await db.dewi_procurement_requests.find_one({"id": req_id}, {"_id": 0})
    if not pr:
        raise HTTPException(404, "PR tidak ditemukan.")
    if pr["status"] not in ("approved", "in_procurement", "partially_received"):
        raise HTTPException(400, f"PO hanya bisa dibuat dari PR yang sudah disetujui. Status saat ini: {pr['status']}")
    if not alur.pr_masih_bisa_dipesan(pr):
        raise HTTPException(400, "Semua barang di PR ini sudah dipesan — tidak ada sisa untuk PO baru.")
    if pr.get("linked_po_id") and not any(it.get("qty_dipesan") is not None for it in (pr.get("items") or [])):
        # PR lama (sebelum Fase 2a): satu PR = satu PO
        raise HTTPException(400, f"PR ini sudah memiliki PO terhubung: {pr.get('linked_po_number', pr['linked_po_id'])}")

    body = await request.json()
    if not (body.get("supplier_id") or "").strip():
        raise HTTPException(400, "Pilih pemasok dari Master Pemasok.")
    sup_fields = await _po_supplier(db, {k: body.get(k) for k in (
        "supplier_id", "payment_terms", "dp_pct", "payment_term_days") if body.get(k) not in (None, "")})
    if not sup_fields.get("supplier_id"):
        raise HTTPException(400, "Pemasok tidak ditemukan di Master Pemasok.")

    pr_items = {it.get("id"): it for it in (pr.get("items") or [])}
    pilihan = body.get("items")
    if not isinstance(pilihan, list):
        ov = {o.get("item_id"): o for o in (body.get("items_override") or []) if isinstance(o, dict)}
        pilihan = [{"item_id": it.get("id"), "qty": (ov.get(it.get("id")) or {}).get("qty", alur.sisa_baris_pr(it)),
                    "unit_cost": (ov.get(it.get("id")) or {}).get("unit_cost", it.get("estimated_price"))}
                   for it in (pr.get("items") or []) if alur.sisa_baris_pr(it) > alur.EPS]

    raw_items, meta, galat = [], [], []
    for row in pilihan:
        it = pr_items.get((row or {}).get("item_id"))
        if not it:
            raise HTTPException(400, "Baris PR tidak ditemukan — muat ulang PR.")
        nama = it.get("name") or it.get("material_code") or "baris"
        try:
            qty = float(row.get("qty") or 0)
            harga = float(row.get("unit_cost") or 0)
        except (TypeError, ValueError):
            raise HTTPException(400, f"Qty dan harga {nama} harus angka.")
        if qty <= 0:
            continue
        sisa = alur.sisa_baris_pr(it)
        if qty - sisa > 1e-6:
            galat.append(f"{nama}: qty {qty:g} melebihi sisa PR {sisa:g} {it.get('uom') or it.get('unit') or ''}")
            continue
        if harga <= 0:
            galat.append(f"{nama}: harga aktual belum diisi")
            continue
        raw_items.append({
            "material_id": it.get("material_id") or None, "description": nama,
            "item_type": it.get("item_type"), "asset_category": it.get("asset_category"),
            "akun_biaya": it.get("akun_biaya") or "",
            "specification": it.get("specification", ""), "uom": it.get("uom") or it.get("unit") or "pcs",
            "qty_input": qty, "unit_cost_input": harga, "notes": it.get("notes", ""),
        })
        meta.append({"pr_item_id": it.get("id"), "pr_qty": qty})
    if galat:
        raise HTTPException(400, "PO belum bisa dibuat: " + "; ".join(galat[:6]) + ".")
    if not raw_items:
        raise HTTPException(400, "Pilih minimal satu barang dengan qty dan harga aktual.")
    po_items = await _po_items(db, raw_items)
    if len(po_items) != len(meta):
        raise HTTPException(400, "Sebagian baris PR tidak bisa dijadikan PO (qty 0 atau satuan tidak dikenal).")
    for it, m in zip(po_items, meta):
        it.update(m)

    nilai = _po_nilai_ppn(po_items, body, sup_fields)
    nilai_pr = alur.nilai_pr_untuk_po(pr_items, po_items)
    cfg = await chain_config(db)
    kep = alur.keputusan_persetujuan(nilai_pr, nilai["total_value"], nilai["tax_pct"], cfg)
    now = _now()
    actor = {"actor_id": user["id"], "actor_name": user.get("name", "") or user.get("email", ""),
             "actor_role": (user.get("role") or "").lower(), "timestamp": now.isoformat(), "comment": ""}
    if kep["otomatis"]:
        status = "approved"
        steps = [{"id": _uid(), "step": "auto", "stage": None, **actor, "action": "approved",
                  "action_label": (f"Disetujui otomatis — nilai ≤ PR {pr.get('request_number', '')} + "
                                   f"{int(alur.TOLERANSI_PR * 100)}% (PR sudah disetujui)")}]
    else:
        status = "pending_approval"
        steps = [{"id": _uid(), "step": "submit", "stage": None, **actor, "action": "submitted",
                  "action_label": (f"Diajukan otomatis — melebihi PR {pr.get('request_number', '')} sebesar "
                                   f"Rp {kep['kelebihan']:,.0f}".replace(",", "."))}]
    po_number = await _po_number(db, (body.get("po_number") or "").strip())
    po_doc = {
        "id": _uid(),
        "po_number": po_number,
        "from_pr_id": pr["id"],
        "from_pr_number": pr.get("request_number", ""),
        **sup_fields,
        "po_date": today_wib().isoformat(),
        "expected_delivery_date": body.get("expected_delivery_date") or pr.get("needed_by") or None,
        **(await _lokasi_kirim(db, body)),
        "items": po_items,
        **nilai,
        "status": status,
        "notes": (body.get("notes") or "").strip() or f"Dibuat dari PR {pr.get('request_number', '')}",
        "pr_approved_value": nilai_pr,
        "pr_excess_value": kep["kelebihan"],
        "exceeds_pr_value": not kep["otomatis"],
        "approval_flow_key": "value_based",
        "approval_steps": steps,
        "approval_chain": kep["rantai"],
        "current_approver_stage": (kep["rantai"][0] if kep["rantai"] else None),
        "requested_by": user["id"],
        # `department` sengaja tidak diisi (lihat catatan aturan departemen di eval_approval); asal untuk informasi.
        "source_department": (pr.get("department") or "").strip(),
        "approvals": [],
        "created_by": user["id"],
        "created_by_name": user.get("name", ""),
        "created_at": now,
        "updated_at": now,
    }
    if kep["otomatis"]:
        po_doc.update({"approved_at": now, "approved_by": "otomatis-dari-pr", "auto_approved_from_pr": True})
    else:
        po_doc.update({"submitted_at": now, "submitted_by": user["id"], "approval_thresholds": dict(cfg)})
    await db.rahaza_purchase_orders.insert_one(po_doc)

    # PR: qty per baris tercatat sudah dipesan; status mengikuti PO-nya
    dipesan = {m["pr_item_id"]: m["pr_qty"] for m in meta}
    items = []
    for it in pr.get("items") or []:
        it = dict(it)
        it["qty_dipesan"] = round(float(it.get("qty_dipesan") or 0) + dipesan.get(it.get("id"), 0.0), 6)
        items.append(it)
    await db.dewi_procurement_requests.update_one(
        {"id": req_id}, {"$set": {"items": items, "status": "in_procurement", "linked_po_id": po_doc["id"],
                                  "linked_po_number": po_number, "updated_at": _now()}})
    await alur.sinkron_pr(db, req_id)
    if kep["otomatis"]:
        # 13 Des 2026 (Fase 3a): PO langsung disetujui → nomor penerimaannya lahir (muncul di Gudang › Menunggu barang)
        from routes.rahaza_po import pastikan_nomor_penerimaan
        try:
            po_doc["nomor_penerimaan"] = await pastikan_nomor_penerimaan(db, po_doc["id"])
        except Exception as e:  # noqa: BLE001 — dibuat saat kedatangan pertama bila penomoran gagal sekarang
            logger.warning(f"nomor penerimaan PO {po_number} belum dibuat: {e}")
    else:
        try:
            await notify_stage_approvers(
                db, po_doc, kep["rantai"][0], kep["rantai"], module_id="proc-purchase-orders", number=po_number,
                title=f"PO ke {po_doc.get('vendor_name') or 'pemasok'}", kind_label="Purchase Order",
                roles_map=PO_STAGE_ROLES, value_field="grand_total")
        except Exception as e:  # noqa: BLE001 — notifikasi tidak menggagalkan PO
            logger.error(f"notifikasi PO {po_number} gagal: {e}")

    out = {k: v for k, v in po_doc.items() if k != "_id"}
    await _po_enrich(db, out)
    return _ser(out)



# ─── Supporting Data: Request Types ─────────────────────────────────────────
# Extended request_type list (Phase 5B)
# 13 Des 2026 (Fase 2b, keputusan owner): tiga jenis utama — Bahan, Bahan pembantu, Aset/inventaris. Jenis lama
# tetap dikenali (PR lama) tetapi ditandai `lama` dan tidak ditawarkan lagi di form.
PR_JENIS_WAJIB_MASTER = ('bahan', 'bahan_pembantu')
PR_ASAL_AKSESORIS = ('aksesoris', 'accessory_pr', 'accessory_request', 'po_accessory_shortage')
PROCUREMENT_REQUEST_TYPES = [
    {'value': 'bahan',          'label': 'Bahan baku',            'description': 'Kain, aksesoris, benang, kemasan untuk produksi'},
    {'value': 'bahan_pembantu', 'label': 'Bahan pembantu & ATK',  'description': 'Kertas pola, amplas, perlengkapan kerja, alat tulis'},
    {'value': 'asset',        'label': 'Aset / inventaris',   'description': 'Mesin, peralatan, furnitur, komputer — tercatat di Manajemen Aset saat diterima'},
    {'value': 'consumable',   'label': 'Barang Habis Pakai',  'description': 'Bahan habis pakai (ATK, bahan baku minor, supplies)', 'lama': True},
    # 13 Des 2026 (Fase 4): Jasa aktif lagi — baris ketik bebas + akun biaya; selesai dicatat Pengadaan di detail PO
    {'value': 'service',      'label': 'Jasa',                'description': 'Perbaikan, ekspedisi, tenaga ahli, jahit luar — dicatat selesai di PO lalu jadi biaya'},
    {'value': 'subscription', 'label': 'Langganan / SaaS',    'description': 'Langganan software, SaaS, atau layanan berulang', 'lama': True},
    {'value': 'maintenance',  'label': 'Kontrak Maintenance',  'description': 'Kontrak maintenance/servis peralatan atau fasilitas', 'lama': True},
    {'value': 'rental',       'label': 'Sewa Alat/Fasilitas', 'description': 'Sewa alat, kendaraan, atau fasilitas operasional', 'lama': True},
    {'value': 'project',      'label': 'Berbasis Proyek',     'description': 'Pengadaan untuk kebutuhan proyek tertentu', 'lama': True},
    {'value': 'other',        'label': 'Lainnya',             'description': 'Jenis pengadaan lainnya yang tidak termasuk kategori di atas', 'lama': True},
]


@router.get('/request-types')
async def get_request_types(request: Request):
    """
    Daftar jenis pengadaan (request_type) yang tersedia.
    Digunakan untuk dropdown di form buat PR.
    RBAC read-guard (BUG-AUTH-1): butuh akses portal finance/assets/management.
    """
    # 13 Des 2026 (Fase 2b): daftar label read-only — semua yang bisa membuat PR boleh membacanya (dulu Pengadaan 403)
    await require_auth(request)
    return {'items': PROCUREMENT_REQUEST_TYPES}