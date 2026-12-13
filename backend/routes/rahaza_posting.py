"""
PT Rahaza — Phase F2 Accounting Core
Shared posting helpers: translate business events into balanced JE (posted).

All posting is idempotent via (source_module, source_ref). On posting error,
we STORE the error on the source document (post_error) and return a dict with
`ok=False` so the caller can persist state — **we never raise, business ops keep going**.

Helpers:
  post_ar_invoice(db, invoice, user)         → AR Invoice issuance
  post_ar_payment(db, invoice, movement, user) → AR receipt (1 payment = 1 JE)
  post_ap_invoice(db, invoice, user)         → AP Invoice issuance
  post_ap_payment(db, invoice, movement, user) → AP disbursement
  post_expense(db, expense, user)            → Expense (cash or non-cash)
  post_payroll_run(db, run, user)            → Payroll finalize (F3)
  post_inventory_receive(db, movement, user) → Material receive (F3)
  post_inventory_issue(db, mi, user)         → Material issue (F3)
  post_inventory_adjust(db, movement, user)  → Material adjust (F3)
  post_cogs_shipment(db, shipment, user)     → COGS on dispatch (F3)
"""
import math  # FIN-15
import logging
import uuid
from datetime import datetime, timezone, date, timedelta
from typing import Optional
from pymongo.errors import DuplicateKeyError

from routes.rahaza_posting_profiles import get_mapping
from utils.waktu import today_wib, wib_date_str, wib_date_of
from core import entities as ent_mod
from core.entities import DA, entity_match, entity_of_doc, entity_for_posting

log = logging.getLogger(__name__)


def _uid(): return str(uuid.uuid4())
def _now(): return datetime.now(timezone.utc)


# ───────────────────────── Core JE builder ────────────────────────────────────
# H-08 (audit finance 2026-09-04): kontrol periode WAJIB, bukan hanya bila dokumen periode ada.
POSTING_FUTURE_DAYS = 31          # jurnal maksimal 31 hari ke depan
PERIOD_AUTO_CREATE_YEARS = 1      # tahun ini ±1 dibuka otomatis; di luar itu Finance harus ensure-year


async def ensure_year_periods(db, year: int, entity: str = DA) -> int:
    """Buat 12 periode bulanan tahun `year` untuk satu CV (idempoten). Return jumlah yang dibuat.

    Tahap 8: periode dikunci per (CV, kode periode) — tutup buku DA tidak menutup buku CV Sukma."""
    entity = ent_mod.entity_of_value(entity)
    codes = [f"{year}-{m:02d}" for m in range(1, 13)]
    existing = {d["period_code"] async for d in db.rahaza_periods.find(
        {"period_code": {"$in": codes}, **entity_match(entity)}, {"_id": 0, "period_code": 1})}
    created = 0
    for m in range(1, 13):
        code = f"{year}-{m:02d}"
        if code in existing:
            continue
        end = (date(year + 1, 1, 1) if m == 12 else date(year, m + 1, 1))
        doc = {
            "id": _uid(), "entity": entity, "period_code": code, "period_label": date(year, m, 1).strftime("%B %Y"),
            "year": year, "month": m, "start_date": date(year, m, 1).isoformat(),
            "end_date": (end - timedelta(days=1)).isoformat(),
            "status": "open", "closed_at": None, "closed_by": None, "locked_at": None, "locked_by": None,
            "created_at": _now(), "auto_created": True,
        }
        try:
            await db.rahaza_periods.insert_one(doc)
            created += 1
        except Exception:  # race dgn ensure-year lain: periode sudah ada
            pass
    return created


async def _record_period_alert(db, d: date, message: str, context: Optional[dict]):
    """Peringatan utk Finance: jurnal ditolak karena periode belum dibuka (dedupe per tahun+sumber, status open)."""
    ctx = context or {}
    key = {"year": d.year, "source_module": ctx.get("source_module") or "manual", "status": "open",
           **({"entity": ctx["entity"]} if ctx.get("entity") and ctx.get("entity") != DA else {})}
    await db.rahaza_period_alerts.update_one(
        key,
        {"$setOnInsert": {"id": _uid(), **key, "created_at": _now()},
         "$set": {"last_at": _now(), "period_code": d.strftime("%Y-%m"), "date": d.isoformat(),
                  "message": message, "source_ref": ctx.get("source_ref"), "memo": ctx.get("memo"),
                  "actor_name": ctx.get("actor_name")},
         "$inc": {"count": 1}},
        upsert=True,
    )


async def find_period(db, period_code: str, entity: str = DA, projection: Optional[dict] = None):
    """Dokumen periode satu CV (DA juga mencakup dokumen lama tanpa `entity`)."""
    return await db.rahaza_periods.find_one(
        {"period_code": period_code, **entity_match(ent_mod.entity_of_value(entity))}, projection)


async def _ensure_period_open(db, d: date, context: Optional[dict] = None, entity: str = DA) -> Optional[str]:
    """Return None if OK, else error message string (graceful, no raise).
    Aturan H-08: (1) tanggal > hari ini + POSTING_FUTURE_DAYS ditolak; (2) periode closed/locked ditolak;
    (3) periode belum terdaftar: tahun ini ±PERIOD_AUTO_CREATE_YEARS dibuka otomatis, selain itu ditolak
    (+ peringatan `rahaza_period_alerts` utk Finance).
    Tahap 8: periode dibaca per CV (`entity`); bawaan DA = perilaku lama."""
    entity = ent_mod.entity_of_value(entity)
    ym = d.strftime("%Y-%m")
    today = today_wib()
    label = "" if entity == DA else f" ({ent_mod.entity_short(entity)})"
    if (d - today).days > POSTING_FUTURE_DAYS:
        return f"Tanggal jurnal {d.isoformat()} terlalu jauh di masa depan (maks {POSTING_FUTURE_DAYS} hari). Posting ditolak."
    per = await find_period(db, ym, entity)
    if per is None:
        if abs(d.year - today.year) > PERIOD_AUTO_CREATE_YEARS:
            msg = (f"Periode {ym}{label} belum dibuka. Finance harus membuka periode tahun {d.year} "
                   f"lewat Periode Fiskal (ensure-year) sebelum posting.")
            try:
                await _record_period_alert(db, d, msg, {**(context or {}), "entity": entity})
            except Exception:
                pass
            return msg
        await ensure_year_periods(db, d.year, entity)
        return None
    if per.get("status") in ("closed", "locked"):
        return f"Periode {ym}{label} sudah {per['status']}. Posting ditolak."
    return None


async def _period_is_closed(db, d: date, entity: str = DA) -> bool:
    per = await find_period(db, d.strftime("%Y-%m"), entity, {"_id": 0, "status": 1})
    return bool(per and per.get("status") in ("closed", "locked"))


async def _get_account(db, code: str):
    if not code:
        return None
    return await db.rahaza_coa_accounts.find_one({"code": code, "active": True}, {"_id": 0})


# Tahap 8: nomor jurnal per CV. Format milik owner (`doc_number_configs` rahaza_journal_entries.je_number)
# tetap dihormati; kode CV DISISIPKAN otomatis bila formatnya belum memuat {CV}. Nomor lama tidak diubah.
JE_NUMBER_KEY = "rahaza_journal_entries.je_number"
_JE_NUMBER_RENDERED_KEY = "rahaza_journal_entries.je_number#cv"   # kunci tanpa konfigurasi: awalan sudah final


def je_prefix_with_entity(prefix: str, entity: str) -> str:
    """Sisipkan kode CV ke awalan nomor jurnal: 'JE-20261107-' → 'JE-DA-20261107-'."""
    ent = ent_mod.entity_of_value(entity)
    if f"-{ent}-" in prefix or prefix.startswith(f"{ent}-"):
        return prefix
    if prefix.startswith("JE-"):
        return f"JE-{ent}-{prefix[3:]}"
    return f"{ent}-{prefix}"


async def gen_je_number(db, d: date, entity: str = DA) -> str:
    """Nomor jurnal otomatis berawalan CV, mis. JE-DA-20261107-0001 / JE-SMU-20261107-0001.
    Urutan per CV terpisah (pencacah per awalan, race-safe)."""
    from utils.counters import gen_prefixed_number, resolve_format
    ent = ent_mod.entity_of_value(entity)
    prefix, width = await resolve_format(db, "rahaza_journal_entries", "je_number",
                                         f"JE-{ent}-{d.strftime('%Y%m%d')}-", 4, ctx={"CV": ent},
                                         config_key=JE_NUMBER_KEY)
    return await gen_prefixed_number(db, "rahaza_journal_entries", "je_number",
                                     je_prefix_with_entity(prefix, ent), width,
                                     config_key=_JE_NUMBER_RENDERED_KEY)


async def _gen_je_number(db, d: date, entity: str = DA) -> str:
    # RC-5 fix: atomic race-safe numbering (was count_documents()+1); Tahap 8: per CV
    return await gen_je_number(db, d, entity)


async def _find_existing_je(db, source_module: str, source_ref: str, entity: Optional[str] = None):
    """JE aktif untuk satu sumber. `entity=None` = CV mana pun (perilaku lama); dengan `entity` hanya buku
    CV itu. Kunci idempotensi Tahap 8 = (modul, ref, CV) supaya fase 2 bisa membuat pasangan di buku lain."""
    return await db.rahaza_journal_entries.find_one(
        {"source_module": source_module, "source_ref": source_ref, "status": {"$ne": "voided"},
         **(entity_match(entity) if entity else {})},
        {"_id": 0},
    )


async def _create_posted_je(
    db,
    je_date: date,
    memo: str,
    source_module: str,
    source_ref: str,
    lines_raw: list,
    user: dict,
    status: str = "posted",
    allow_closed_period: bool = False,
    entity: Optional[str] = None,
    labels: Optional[dict] = None,
) -> dict:
    """Create a JE + mirror lines. Validates balance + account existence.

    `labels` — Tahap 8 fase 2: label transaksi antar CV (`core.intercompany.ic_labels`: `intercompany`,
    `counterparty_entity`, `ic_kind`, `ic_pair_id`) ditulis ke kepala jurnal DAN setiap baris cermin. Baris boleh
    membawa `ic_kind` sendiri (mis. bagian margin aksesoris) — menimpa label kepala untuk baris itu.

    `entity` — Tahap 8: CV pemilik jurnal (DA | SMU). Pemanggil yang tahu CV-nya WAJIB meneruskannya;
    bila kosong, CV diturunkan dari modul sumber (`core.entities.entity_for_source_module`: modul maklon →
    SMU, lainnya → DA). Jurnal otomatis TIDAK PERNAH diblokir karena akun/rekening tidak cocok dengan CV:
    ketidakcocokan dicatat di log dan di kepala jurnal (`entity_warning`) untuk laporan cek Keuangan.

    `status` — F9 (sesi #12): laporan **pencairan marketplace** dibukukan sebagai
    **DRAFT** dulu, bukan langsung `posted`. Alasannya bukan birokrasi: angka
    pencairan berasal dari pihak LUAR (Shopee/TikTok) dan sering memuat potongan
    yang belum pernah kita lihat. Kalau ia langsung masuk buku besar, koreksinya
    harus lewat jurnal pembalik — dan jejak "pernah salah" itu ikut ke laporan
    L/R yang sudah dibagikan. Keuangan menyetujuinya lewat endpoint yang SUDAH
    ada (`POST /api/rahaza/journals/{je_id}/post`).

    Nilai bawaan tetap `posted` supaya seluruh pemanggil lama tidak berubah
    perilakunya.
    Returns dict {ok, je_id, je_number, error?}."""
    # Tahap 8: CV jurnal — eksplisit dari pemanggil, atau turunan modul sumber. Nilai tidak sah → DA (dicatat).
    try:
        ent = ent_mod.normalize_entity(entity) if entity else None
    except ValueError:
        log.warning("CV jurnal tidak sah %r (%s %s) — dipakai DA", entity, source_module, source_ref)
        ent = None
    if ent is None:
        ent = ent_mod.entity_for_source_module(source_module)
    # Normalize + validate lines
    total_d = 0.0
    total_c = 0.0
    norm = []
    accs_seen = {}
    for i, ln in enumerate(lines_raw):
        code = (ln.get("account_code") or "").strip()
        if not code:
            return {"ok": False, "error": f"Baris #{i+1}: account_code kosong (mapping CoA missing)."}
        acc = await _get_account(db, code)
        if not acc:
            return {"ok": False, "error": f"Baris #{i+1}: akun '{code}' tidak ditemukan/aktif."}
        accs_seen[code] = acc
        if acc.get("is_group"):
            return {"ok": False, "error": f"Baris #{i+1}: akun '{code}' adalah header (non-postable)."}
        d_amt = float(ln.get("debit") or 0)
        c_amt = float(ln.get("credit") or 0)
        if not (math.isfinite(d_amt) and math.isfinite(c_amt)):  # FIN-15
            return {"ok": False, "error": f"Baris #{i+1}: nilai tidak terhingga (inf/nan) ditolak."}
        if d_amt < 0 or c_amt < 0:
            return {"ok": False, "error": f"Baris #{i+1}: nilai negatif tidak boleh."}
        if d_amt > 0 and c_amt > 0:
            return {"ok": False, "error": f"Baris #{i+1}: satu baris hanya debit ATAU credit."}
        if d_amt == 0 and c_amt == 0:
            continue  # skip zero-amount lines
        norm.append({
            "line_id": _uid(),
            "account_code": code,
            "account_name": acc.get("name"),
            "account_type": acc.get("type"),
            "debit": round(d_amt, 2),
            "credit": round(c_amt, 2),
            "description": (ln.get("description") or "").strip(),
            "cost_center_id": ln.get("cost_center_id") or None,
            **({"ic_kind": ln["ic_kind"]} if labels and ln.get("ic_kind") else {}),
        })
        total_d += d_amt
        total_c += c_amt
    if len(norm) < 2:
        return {"ok": False, "error": "Jurnal harus minimal 2 baris."}
    if round(total_d, 2) != round(total_c, 2):
        return {"ok": False, "error": f"Jurnal tidak seimbang. Dr {total_d} ≠ Cr {total_c}."}

    # Period guard (M-09: jurnal penutup tahun sengaja bertanggal 31 Des periode yang sudah closed)
    err = await _ensure_period_open(db, je_date, {"source_module": source_module, "source_ref": source_ref, "memo": memo,
                                                  "actor_name": (user or {}).get("name")}, entity=ent)
    if err and not (allow_closed_period and await _period_is_closed(db, je_date, ent)):
        return {"ok": False, "error": err}

    # Tahap 8: jurnal otomatis tidak diblokir — ketidakcocokan akun/rekening dengan CV hanya DITANDAI.
    entity_warning = None
    try:
        problems = await ent_mod.entity_line_problems(db, norm, ent, accounts=accs_seen)
        if problems:
            entity_warning = ent_mod.warning_text(problems)
            log.warning("[entitas] %s %s (%s): %s", source_module, source_ref, ent, entity_warning)
    except Exception:  # noqa: BLE001 — penanda tidak boleh mematahkan posting
        log.exception("[entitas] cek CV jurnal %s %s gagal", source_module, source_ref)

    je_number = await _gen_je_number(db, je_date, ent)
    je_id = _uid()
    je_doc = {
        "id": je_id,
        "je_number": je_number,
        "entity": ent,
        "date": je_date.isoformat(),
        "memo": memo,
        "source_module": source_module,
        "source_ref": source_ref,
        "status": status,
        "total_debit": round(total_d, 2),
        "total_credit": round(total_c, 2),
        "lines": norm,
        "created_at": _now(),
        "updated_at": _now(),
        "posted_at": _now() if status == "posted" else None,
        "posted_by": ((user or {}).get("id") or "system") if status == "posted" else None,
        "created_by": (user or {}).get("id") or "system",
        "created_by_name": (user or {}).get("name", "system"),
        "voided_at": None,
        "voided_by": None,
    }
    if entity_warning:
        je_doc["entity_warning"] = entity_warning
    lab = {k: v for k, v in (labels or {}).items() if v is not None}
    if lab:
        je_doc.update(lab)
    # mirror lines for fast GL/TB — FASE 4 (T-09.2): cermin ditulis DULU, kepala TERAKHIR.
    # Kegagalan di tengah menyisakan baris yatim (terdeteksi INV-JL-1) — bukan kepala
    # `posted` tanpa cermin yang membuat buku besar diam-diam kurang.
    rows = [{
        "id": _uid(),
        "je_id": je_id,
        "je_number": je_number,
        "entity": ent,
        "date": je_doc["date"],
        "period_code": je_doc["date"][:7],
        "account_code": ln["account_code"],
        "account_name": ln["account_name"],
        "account_type": ln["account_type"],
        "debit": ln["debit"],
        "credit": ln["credit"],
        "description": ln.get("description", ""),
        "cost_center_id": ln.get("cost_center_id"),
        "source_module": source_module,
        "source_ref": source_ref,
        "created_at": _now(),
        **lab,
        **({"ic_kind": ln["ic_kind"]} if ln.get("ic_kind") else {}),
    } for ln in norm]
    # Mirror lines untuk GL/TB cepat — HANYA untuk jurnal yang benar-benar
    # `posted`. Untuk DRAFT, cermin ini sengaja TIDAK dibuat; kalau dibuat, dua
    # hal buruk terjadi sekaligus: (1) angkanya sudah muncul di buku besar &
    # neraca saldo padahal belum disetujui, dan (2) saat Keuangan menyetujuinya,
    # `POST /journals/{id}/post` memanggil `_mirror_lines()` lagi ⇒ setiap baris
    # tercatat DUA KALI. Jadi ini bukan optimasi, ini pencegah salah saldo.
    if status == "posted" and rows:
        await db.rahaza_journal_lines.insert_many(rows)
    try:
        await db.rahaza_journal_entries.insert_one(je_doc)
    except DuplicateKeyError:
        # T-10: indeks unique parsial (source_module, source_ref, status≠voided) —
        # dua permintaan paralel dari sumber yang sama → kembalikan JE yang menang;
        # cermin milik JE yang kalah dibuang supaya tidak menggandakan saldo.
        if status == "posted" and rows:
            await db.rahaza_journal_lines.delete_many({"je_id": je_id})
        existing = await _find_existing_je(db, source_module, source_ref, entity=ent)
        if existing:
            return {"ok": True, "je_id": existing["id"], "je_number": existing.get("je_number"),
                    "already_posted": True, "entity": ent_mod.entity_of_value(existing.get("entity"))}
        raise

    out = {"ok": True, "je_id": je_id, "je_number": je_number, "entity": ent}
    if entity_warning:
        out["entity_warning"] = entity_warning
    return out


async def _void_je_by_source(db, source_module: str, source_ref: str, user: dict, reason: str = "",
                             entity: Optional[str] = None, boleh_balik: bool = True):
    """Batalkan jurnal satu sumber.

    Periode asal TERBUKA → jurnal di-void di tempat (barisnya dihapus) — perilaku lama.
    Periode asal TERTUTUP/terkunci (Paket 1 audit 25 Nov 2026) → bila `boleh_balik`, dibuat JURNAL PEMBALIK bertanggal
    hari ini di buku CV yang sama (`reverse_journal_entry`); jurnal asli tetap `posted` (laporan periode tertutup tidak
    berubah) dan kunci sumbernya dipindah ke `<ref>#dibalik:<id>` supaya dokumen yang sama bisa dijurnal ulang nanti.
    Hasil: {ok, voided} | {ok, reversed, reversal_je_id, reversal_je_number} | {ok: False, error}."""
    je = await _find_existing_je(db, source_module, source_ref, entity=entity)
    if not je:
        return {"ok": True, "voided": False, "reason": "JE not found"}
    je_date = date.fromisoformat(je["date"])
    err = await _ensure_period_open(db, je_date, entity=ent_mod.entity_of_value(je.get("entity")))
    if err:
        if not boleh_balik or je.get("status") != "posted":
            return {"ok": False, "error": err}
        rev = await reverse_journal_entry(db, je, user, reason or "dibatalkan", source_module=source_module)
        if not rev.get("ok"):
            return {"ok": False, "error": f"{err} Jurnal pembalik juga gagal: {rev.get('error')}"}
        ref_baru = f"{source_ref}#dibalik:{rev['je_id'][:8]}"
        await db.rahaza_journal_entries.update_one({"id": je["id"]}, {"$set": {
            "source_ref": ref_baru, "source_ref_asli": source_ref, "updated_at": _now()}})
        await db.rahaza_journal_lines.update_many({"je_id": je["id"]}, {"$set": {"source_ref": ref_baru}})
        return {"ok": True, "voided": False, "reversed": True, "je_id": je["id"], "je_number": je.get("je_number"),
                "reversal_je_id": rev["je_id"], "reversal_je_number": rev.get("je_number"), "date": rev.get("date")}
    await db.rahaza_journal_entries.update_one(
        {"id": je["id"]},
        {"$set": {
            "status": "voided",
            "voided_at": _now(),
            "voided_by": (user or {}).get("id") or "system",
            "void_reason": reason,
            "updated_at": _now(),
        }},
    )
    await db.rahaza_journal_lines.delete_many({"je_id": je["id"]})
    return {"ok": True, "voided": True, "je_id": je["id"], "je_number": je["je_number"]}


def posting_error_message(result: dict) -> str:
    """Alasan gagal posting yang SEBENARNYA (2026-11-02).

    Poster menulis alasan dengan dua konvensi: `error` (teks) atau `reason` (kode) +
    `detail` (teks). Dulu hanya `error` yang dibaca, sehingga semua kegagalan ber-`reason`
    (mis. `zero_wip_value`) tersimpan sebagai "Unknown posting error" dan staf mencari
    masalah di tempat yang salah.
    """
    r = result or {}
    err = str(r.get("error") or "").strip()
    if err:
        return err
    detail = str(r.get("detail") or "").strip()
    reason = str(r.get("reason") or "").strip()
    if detail and reason:
        return f"{detail} ({reason})"
    return detail or reason or "Unknown posting error"


async def _save_source_posting_result(db, collection: str, doc_id: str, result: dict, prefix: str = "gl"):
    """Persist posting outcome on the source document.
    With prefix='gl' (default): stores gl_posted_at, gl_je_id, gl_je_number, post_error.
    With prefix='wip_complete': stores wip_complete_posted, wip_complete_je_id, etc.
    """
    if prefix == "gl":
        if result.get("ok"):
            upd = {
                "gl_posted_at": _now(),
                "gl_je_id": result["je_id"],
                "gl_je_number": result["je_number"],
                "post_error": None,
                "post_error_at": None,
            }
        else:
            upd = {
                "post_error": posting_error_message(result),
                "post_error_at": _now(),
            }
    else:
        if result.get("ok"):
            upd = {
                f"{prefix}_posted": True,
                f"{prefix}_je_id": result.get("je_id"),
                f"{prefix}_je_number": result.get("je_number"),
                f"{prefix}_error": None,
            }
        else:
            upd = {
                f"{prefix}_posted": False,
                f"{prefix}_je_id": None,
                f"{prefix}_je_number": None,
                f"{prefix}_error": posting_error_message(result),
                f"{prefix}_error_at": _now(),
            }
    try:
        await db[collection].update_one({"id": doc_id}, {"$set": upd})
    except Exception as e:
        log.warning(f"Failed to write posting result to {collection}/{doc_id}: {e}")


# ───────────────────────── SUBLEDGER RESOLUTION (C-01) ────────────────────────
async def _resolve_ar_code(db, control_code: str, customer_id: str = None, sales_channel: str = None, user: dict = None) -> str:
    """Akun AR untuk sebuah pelanggan/channel: subledger Auto-COA (customer > channel) → kontrol."""
    try:
        from routes.coa_auto import resolve_subledger_account
        sub = None
        if customer_id:
            sub = await resolve_subledger_account(db, "customer", entity_id=customer_id, user=user)
        if not sub and sales_channel:
            sub = await resolve_subledger_account(db, "channel", entity_code=sales_channel, user=user)
        if sub:
            return sub
    except Exception as _e:
        log.warning(f"[ar] resolve AR subledger gagal, pakai kontrol: {_e}")
    return control_code


async def _account_from_issuance_je(db, source_modules: list, source_ref: str, side: str) -> Optional[str]:
    """Akun AR/AP dari jurnal penerbitan yang sudah ada (baris debit/kredit terbesar)."""
    for sm in source_modules:
        je = await _find_existing_je(db, sm, source_ref)
        if je:
            lines = [ln for ln in je.get("lines") or [] if float(ln.get(side) or 0) > 0]
            if lines:
                return max(lines, key=lambda ln: float(ln.get(side) or 0)).get("account_code")
    return None


async def _ar_account_for_invoice(db, invoice: dict, control_code: str) -> str:
    """Semua posting lanjutan AR (payment/CN/write-off) WAJIB menutup di akun yang sama
    dgn jurnal penerbitan: kolom gl_ar_account_code → jurnal penerbitan → kontrol."""
    if invoice.get("gl_ar_account_code"):
        return invoice["gl_ar_account_code"]
    inv_id = invoice.get("id")
    code = (await _account_from_issuance_je(db, ["ar_invoice"], f"ar:{inv_id}", "debit")
            or await _account_from_issuance_je(db, ["maklon_ar_invoice"], f"maklon_ar:{inv_id}", "debit"))
    return code or control_code


async def _ap_account_for_invoice(db, invoice: dict, control_code: str) -> str:
    if invoice.get("gl_ap_account_code"):
        return invoice["gl_ap_account_code"]
    inv_id = invoice.get("id")
    code = (await _account_from_issuance_je(db, ["ap_invoice"], f"ap:{inv_id}", "credit")
            or await _account_from_issuance_je(db, ["cmt_ap_invoice"], f"cmt_ap:{inv_id}", "credit"))
    return code or control_code


def _ic_doc_posting(invoice: dict) -> dict:
    """Faktur/tagihan berlabel antar CV tidak pernah dijurnal ulang lewat profil AR/AP biasa (jurnalnya lahir dari
    tagihan CMT tim Sukma / nota aksesoris di `core.intercompany`)."""
    if invoice.get("gl_je_id"):
        return {"ok": True, "je_id": invoice["gl_je_id"], "je_number": invoice.get("gl_je_number"), "already_posted": True}
    return {"ok": False, "error": "Dokumen antar CV dijurnal otomatis dari sumbernya (tagihan CMT / nota aksesoris) — "
                                  "jalankan ulang posting sumbernya."}


# ───────────────────────── AR POSTING ─────────────────────────────────────────
async def post_ar_invoice(db, invoice: dict, user: dict) -> dict:
    """Post AR Invoice (issuance). Dr AR / Cr Revenue (+ Cr Tax if tax_pct > 0).
    Supports per-channel revenue routing via rahaza_channel_gl_mapping.
    Idempotent via source_ref = invoice.id."""
    inv_id = invoice.get("id")
    source_ref = f"ar:{inv_id}"
    if invoice.get("intercompany"):
        return _ic_doc_posting(invoice)   # Tahap 8 fase 2: dijurnal oleh core.intercompany
    if invoice.get("source_module") == "cmt_accessory":
        # 2026-11-11: nota aksesoris CMT dijurnal saat terbit (`core.nota_aksesoris_cmt`), bukan sebagai penjualan
        if invoice.get("gl_je_id"):
            return {"ok": True, "je_id": invoice["gl_je_id"], "je_number": invoice.get("gl_je_number"),
                    "already_posted": True}
        return {"ok": False, "error": "Nota aksesoris CMT dijurnal otomatis saat terbit dari Kirim ke CMT."}
    existing = await _find_existing_je(db, "ar_invoice", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}

    mapping = await get_mapping(db, "ar_invoice")

    # ── Per-channel revenue routing ──────────────────────────────────────────
    sales_channel = (invoice.get("sales_channel") or "").strip()
    channel_gl = None
    if sales_channel:
        channel_gl = await db.rahaza_channel_gl_mapping.find_one(
            {"channel_key": sales_channel, "active": True}, {"_id": 0}
        )

    # Gunakan channel GL jika ada, fallback ke posting profile default
    ar_code  = (channel_gl or {}).get("debit_ar")    or mapping.get("debit_ar")
    rev_code = (channel_gl or {}).get("credit_revenue") or mapping.get("credit_revenue")
    tax_code = mapping.get("credit_tax_output")
    # ────────────────────────────────────────────────────────────────────────

    # ── Phase 6: per-customer / per-channel AR subledger override (C-01) ──────
    if ar_code:
        ar_code = await _resolve_ar_code(db, ar_code, invoice.get("customer_id"), sales_channel, user)

    if not ar_code or not rev_code:
        result = {"ok": False, "error": "Mapping 'ar_invoice' belum lengkap (debit_ar/credit_revenue)."}
        await _save_source_posting_result(db, "rahaza_ar_invoices", inv_id, result)
        return result

    total = float(invoice.get("total") if invoice.get("total") is not None else invoice.get("total_amount") or 0)
    tax = float(invoice.get("tax_amount") or invoice.get("tax") or 0)
    
    # Phase 9C: Sales Discount Support
    discount = float(invoice.get("discount_amount") or 0)
    # Iter 119 (B-01): jurnal diturunkan dari total/PPN/diskon saja — TIDAK dari `subtotal`, karena
    # modul sumber memakai dua konvensi subtotal (bruto: AR manual & maklon; neto: Sales Direct).
    # Dr AR total + Dr Diskon = Cr Pendapatan bruto (total − PPN + diskon) + Cr PPN → selalu seimbang.
    net_revenue = total - tax
    gross_revenue = net_revenue + discount
    if net_revenue < 0:
        result = {"ok": False, "error": f"Nilai invoice tidak konsisten: total {total} < PPN {tax}."}
        await _save_source_posting_result(db, "rahaza_ar_invoices", inv_id, result)
        return result
    
    try:
        je_date = date.fromisoformat((invoice.get("issue_date") or str(today_wib()))[:10])
    except Exception:
        je_date = today_wib()

    memo = f"AR Invoice {invoice.get('invoice_number')} · {invoice.get('customer_name') or ''}".strip()
    desc = f"Invoice {invoice.get('invoice_number')}"
    
    lines = []
    
    # Phase 9C: If discount > 0, split entry
    if discount > 0:
        # Dr. AR (net after discount) + Dr. Sales Discount / Cr. Revenue (gross) / Cr. Tax
        discount_code = mapping.get("debit_sales_discount")
        if not discount_code:
            result = {"ok": False, "error": "Mapping 'ar_invoice.debit_sales_discount' belum diisi."}
            await _save_source_posting_result(db, "rahaza_ar_invoices", inv_id, result)
            return result
        lines.append({"account_code": ar_code, "debit": total, "credit": 0, "description": desc})
        lines.append({"account_code": discount_code, "debit": discount, "credit": 0, "description": f"{desc} - Discount"})
        lines.append({"account_code": rev_code, "debit": 0, "credit": gross_revenue, "description": desc})
    else:
        # Original logic: Dr. AR / Cr. Revenue
        lines.append({"account_code": ar_code, "debit": total, "credit": 0, "description": desc})
        lines.append({"account_code": rev_code, "debit": 0, "credit": net_revenue, "description": desc})
    
    if tax > 0 and tax_code:
        lines.append({"account_code": tax_code, "debit": 0, "credit": tax, "description": f"{desc} - PPN"})

    result = await _create_posted_je(db, je_date, memo, "ar_invoice", source_ref, lines, user,
                                     entity=entity_of_doc(invoice))   # Tahap 8: CV faktur
    await _save_source_posting_result(db, "rahaza_ar_invoices", inv_id, result)
    if result.get("ok"):
        await db.rahaza_ar_invoices.update_one({"id": inv_id}, {"$set": {"gl_ar_account_code": ar_code}})
    return result


async def post_ar_payment(db, invoice: dict, amount: float, cash_account_id: Optional[str], payment_date: str, user: dict, movement_id: Optional[str] = None, labels: Optional[dict] = None) -> dict:
    """Post AR receipt (1 payment). Dr Cash / Cr AR. idempotent via source_ref = movement_id or fallback."""
    inv_id = invoice.get("id")
    if not movement_id:
        # Iter 119 (B-02): lihat post_ap_payment — ref unik per pembayaran, bukan per (invoice, tanggal, nilai).
        movement_id = f"nopay-{_uid()}"
        log.warning("post_ar_payment tanpa movement_id/payment_id untuk AR %s — memakai ref unik %s", inv_id, movement_id)
    source_ref = f"arpay:{movement_id}:{int(round(amount))}"
    existing = await _find_existing_je(db, "ar_payment", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}

    mapping = await get_mapping(db, "ar_payment")
    ar_code = await _ar_account_for_invoice(db, invoice, mapping.get("credit_ar"))
    cash_default = mapping.get("debit_cash_default")
    cash_code = cash_default
    # override from cash account if it has gl_account_code
    if cash_account_id:
        cash_acc = await db.rahaza_cash_accounts.find_one({"id": cash_account_id}, {"_id": 0})
        if cash_acc and cash_acc.get("gl_account_code"):
            cash_code = cash_acc["gl_account_code"]
    if not ar_code or not cash_code:
        result = {"ok": False, "error": "Mapping 'ar_payment' belum lengkap (credit_ar/debit_cash)."}
        # store on movement if available, else on invoice
        if movement_id:
            await _save_source_posting_result(db, "rahaza_cash_movements", movement_id, result)
        return result

    try:
        je_date = date.fromisoformat((payment_date or str(today_wib()))[:10])
    except Exception:
        je_date = today_wib()
    memo = f"Pembayaran AR {invoice.get('invoice_number')} · {invoice.get('customer_name') or ''}".strip()
    desc = f"Payment {invoice.get('invoice_number')}"
    lines = [
        {"account_code": cash_code, "debit": amount, "credit": 0, "description": desc},
        {"account_code": ar_code, "debit": 0, "credit": amount, "description": desc},
    ]
    result = await _create_posted_je(db, je_date, memo, "ar_payment", source_ref, lines, user,
                                     entity=await entity_for_posting(db, invoice, cash_account_id=cash_account_id),
                                     labels=labels)   # Tahap 8 fase 2: label antar CV
    if movement_id:
        await _save_source_posting_result(db, "rahaza_cash_movements", movement_id, result)
    return result



# ───────────────────────── CASH ACCOUNT: SALDO AWAL → GL (Iter 121, B-06) ─────
async def post_cash_opening_balance(db, acc: dict, user: dict) -> dict:
    """Saldo awal rekening kas/bank dijurnal Dr Bank / Cr Modal supaya saldo kartu kas
    (yang kini dibaca dari GL) memuat saldo awal. Idempoten per rekening."""
    acc_id = acc.get("id")
    opening = float(acc.get("opening_balance") or 0)
    if opening <= 0:
        return {"ok": True, "skipped": True, "reason": "opening_balance 0"}
    cash_code = acc.get("gl_account_code")
    if not cash_code:
        return {"ok": False, "error": "Rekening belum punya akun GL (gl_account_code)."}
    source_ref = f"cashopen:{acc_id}"
    existing = await _find_existing_je(db, "cash_opening_balance", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}
    # Saldo awal rekening ini sudah lewat jurnal pembuka Go-Live (walau kemudian dibalik) → jangan dobel.
    ob = await db.rahaza_journal_entries.find_one(
        {"source_module": "opening_balance", "status": {"$ne": "voided"}, "lines.account_code": cash_code},
        {"_id": 0, "je_number": 1})
    if ob:
        return {"ok": True, "skipped": True, "reason": f"saldo awal sudah via jurnal pembuka {ob['je_number']}"}
    mapping = await get_mapping(db, "cash_opening_balance")
    equity_code = mapping.get("credit_opening_equity")
    if not equity_code:
        return {"ok": False, "error": "Mapping 'cash_opening_balance' belum lengkap (credit_opening_equity)."}
    created = acc.get("created_at")
    je_date = date.fromisoformat(wib_date_of(created) or wib_date_str())
    desc = f"Saldo awal {acc.get('code')} · {acc.get('name')}"
    lines = [
        {"account_code": cash_code, "debit": opening, "credit": 0, "description": desc},
        {"account_code": equity_code, "debit": 0, "credit": opening, "description": desc},
    ]
    result = await _create_posted_je(db, je_date, desc, "cash_opening_balance", source_ref, lines, user,
                                     entity=ent_mod.entity_of_value(acc.get("entity")),
                                     allow_closed_period=True)
    await db.rahaza_cash_accounts.update_one({"id": acc_id}, {"$set": {
        "opening_je_id": result.get("je_id"), "opening_je_number": result.get("je_number"),
        "opening_post_error": result.get("error")}})
    return result


async def gl_balances_by_code(db, codes: list) -> dict:
    """Saldo GL (Σ debit − Σ kredit) per account_code dari cermin rahaza_journal_lines."""
    codes = [c for c in set(codes or []) if c]
    if not codes:
        return {}
    rows = await db.rahaza_journal_lines.aggregate([
        {"$match": {"account_code": {"$in": codes}}},
        {"$group": {"_id": "$account_code", "debit": {"$sum": "$debit"}, "credit": {"$sum": "$credit"}}},
    ]).to_list(len(codes) + 5)
    return {r["_id"]: round(float(r.get("debit") or 0) - float(r.get("credit") or 0)) for r in rows}


async def cash_accounts_with_gl(db, q: dict) -> list:
    """SATU sumber saldo kas: Buku Besar. `balance` = saldo GL akun rekening.

    2026-11-02 (K19, keputusan owner): kolom "Mutasi" (`balance_mutasi`) dan daftar mutasi
    DITURUNKAN DARI GL (baris `rahaza_journal_lines` akun rekening) — dulu Σ `rahaza_cash_movements`
    yang tidak ditulis ±14 jalur (transfer, kasbon, payroll, jurnal manual, impor jurnal, …) sehingga
    mutasi ≠ GL. Kini `balance_mutasi` = Σ mutasi GL = `gl_balance`; `rahaza_cash_movements` hanya
    metadata (kategori/keterangan) untuk baris GL yang punya dokumen sumber.
    Rekening tanpa akun GL tetap memakai saldo awal + mutasi tercatat (`balance_source=movements`).
    Field `balance` di dokumen tidak lagi di-$inc oleh modul manapun (Iter 122)."""
    rows = await db.rahaza_cash_accounts.find(q, {"_id": 0}).sort("code", 1).to_list(500)
    if not rows:
        return rows
    codes = [r.get("gl_account_code") for r in rows if r.get("gl_account_code")]
    gl = await gl_balances_by_code(db, codes)
    counts = {c["_id"]: int(c.get("n") or 0) for c in await db.rahaza_journal_lines.aggregate([
        {"$match": {"account_code": {"$in": codes}}},
        {"$group": {"_id": "$account_code", "n": {"$sum": 1}}},
    ]).to_list(len(codes) + 5)} if codes else {}
    no_gl_ids = [r["id"] for r in rows if not r.get("gl_account_code")]
    mv = {m["_id"]: m for m in await db.rahaza_cash_movements.aggregate([
        {"$match": {"account_id": {"$in": no_gl_ids}}},
        {"$group": {"_id": "$account_id",
                    "inflow": {"$sum": {"$cond": [{"$eq": ["$direction", "in"]}, "$amount", 0]}},
                    "outflow": {"$sum": {"$cond": [{"$eq": ["$direction", "out"]}, "$amount", 0]}}}},
    ]).to_list(len(no_gl_ids) + 5)} if no_gl_ids else {}
    for r in rows:
        code = r.get("gl_account_code")
        if code:
            r["gl_balance"] = gl.get(code, 0)
            r["balance"] = r["gl_balance"]
            r["balance_mutasi"] = r["gl_balance"]   # K19: Σ mutasi GL rekening ini (lihat cash_mutations_from_gl)
            r["mutation_count"] = counts.get(code, 0)
            r["balance_source"] = "gl"
            r["mutation_source"] = "gl"
            r["balance_diff"] = 0
        else:
            m = mv.get(r["id"]) or {}
            r["balance_mutasi"] = round(float(r.get("opening_balance") or 0) + float(m.get("inflow") or 0) - float(m.get("outflow") or 0))
            r["gl_balance"] = None
            r["balance"] = r["balance_mutasi"]
            r["balance_source"] = "movements"
            r["mutation_source"] = "movements"
            r["balance_diff"] = 0
    return rows


# ── K19 (2026-11-02): kategori mutasi kas dari `source_module` jurnal ────────────
# Satu peta untuk daftar mutasi Kas & Bank DAN Laporan Arus Kas "Per Kategori". Modul baru yang
# belum terdaftar tetap muncul (kategori = nama source_module), jadi tidak ada jalur yang bisa hilang.
CASH_CATEGORY_BY_SOURCE = {
    "ar_payment": "ar_payment", "direct_sale": "ar_payment",
    "ap_payment": "ap_payment", "expense": "expense", "expense_claim": "expense_claim",
    "bank_transfer": "transfer",
    "employee_loan_disbursement": "kasbon", "employee_loan_repayment_manual": "kasbon",
    "employee_loan_repayment_payroll": "kasbon",
    "payroll_payment": "payroll", "payroll_finalize": "payroll", "bpjs_payment": "payroll", "pph21_payment": "payroll",
    "manual": "manual_journal", "manual_journal": "manual_journal",
    "journal_import": "journal_import", "excel_import": "journal_import", "excel_import_mapped": "journal_import",
    "opening_balance": "opening_balance", "cash_opening_balance": "opening_balance",
    "asset_acquisition": "asset_purchase", "asset_disposal": "asset_sale",
    "platform_withdrawal": "marketplace_withdrawal", "marketplace_settlement": "marketplace_withdrawal",
    "petty_cash_replenish": "petty_cash", "travel_advance": "travel", "travel_settlement": "travel",
    "bank_recon_adjustment": "bank_recon", "bank_recon": "bank_recon",
    "sales_refund": "sales_refund", "credit_note": "sales_refund",
    "maklon_advance_payment": "maklon", "maklon_ar_invoice": "maklon", "cmt_ap_invoice": "cmt_payment",
    # 2026-11-06 (Tahap 2, paket maklon): penerimaan klien maklon terhadap piutang terjadwal
    "maklon_payment": "maklon",
}
CASH_CATEGORY_LABELS = {
    "ar_payment": "Penerimaan pelanggan", "ap_payment": "Pembayaran pemasok", "expense": "Pengeluaran / biaya",
    "expense_claim": "Klaim biaya karyawan", "transfer": "Transfer antar rekening", "kasbon": "Kasbon & pinjaman karyawan",
    "payroll": "Gaji, BPJS & PPh 21", "manual_journal": "Jurnal manual", "journal_import": "Impor jurnal (Excel)",
    "opening_balance": "Saldo awal", "asset_purchase": "Pembelian aset tetap", "asset_sale": "Penjualan aset tetap",
    "marketplace_withdrawal": "Penarikan saldo marketplace", "petty_cash": "Kas kecil", "travel": "Perjalanan dinas",
    "bank_recon": "Penyesuaian rekonsiliasi bank", "sales_refund": "Refund penjualan", "maklon": "Maklon",
    "cmt_payment": "Pembayaran CMT", "other": "Lain-lain",
}


def cash_category(source_module: Optional[str]) -> str:
    sm = (source_module or "").strip().lower()
    return CASH_CATEGORY_BY_SOURCE.get(sm) or sm or "other"


def cash_category_label(cat: str) -> str:
    return CASH_CATEGORY_LABELS.get(cat) or (cat or "other").replace("_", " ").title()


async def _movement_meta_index(db, account_id: Optional[str], je_ids: list) -> dict:
    """Metadata dari rahaza_cash_movements (kategori/keterangan dokumen) per je_id / token source_ref."""
    if not account_id and not je_ids:
        return {}
    flt = {"$or": [{"gl_je_id": {"$in": je_ids}}] + ([{"account_id": account_id}] if account_id else [])}
    idx = {}
    async for mv in db.rahaza_cash_movements.find(flt, {"_id": 0}):
        for key in (mv.get("gl_je_id"), mv.get("id"), mv.get("ref_id")):
            if key and key not in idx:
                idx[key] = mv
    return idx


async def cash_mutations_from_gl(db, gl_code: str, from_date: Optional[str] = None, to_date: Optional[str] = None,
                                 account_id: Optional[str] = None, page: int = 1, page_size: int = 50) -> dict:
    """K19: daftar mutasi rekening = baris buku besar akun `gl_code` (jurnal POSTED; void menghapus cermin).

    Return {opening, rows (terbaru dulu, dengan saldo berjalan), total_in, total_out, closing, count, page...}.
    Kategori dari `source_module` jurnal; `rahaza_cash_movements` hanya menambah keterangan.

    2026-11-04 (audit Keuangan): dulu 2000 baris TERTUA diambil lalu dibalik — rekening ramai kehilangan
    mutasi TERBARU, dan total masuk/keluar/saldo hanya dari baris yang terbaca. Sekarang total dihitung
    di database atas seluruh rentang, baris diambil per halaman dari yang terbaru, dan saldo berjalan
    dihitung mundur dari saldo akhir."""
    rng = {}
    if from_date:
        rng["$gte"] = from_date
    if to_date:
        rng["$lte"] = to_date
    q = {"account_code": gl_code}
    if rng:
        q["date"] = rng
    page = max(int(page or 1), 1)
    page_size = min(max(int(page_size or 50), 1), 500)
    skip = (page - 1) * page_size
    newest_first = [("date", -1), ("created_at", -1), ("id", -1)]

    async def _sum(match: dict, extra: Optional[list] = None) -> tuple:
        pipe = [{"$match": match}] + (extra or []) + [
            {"$group": {"_id": None, "d": {"$sum": "$debit"}, "c": {"$sum": "$credit"}, "n": {"$sum": 1}}}]
        async for r in db.rahaza_journal_lines.aggregate(pipe):
            return float(r.get("d") or 0), float(r.get("c") or 0), int(r.get("n") or 0)
        return 0.0, 0.0, 0

    opening = 0.0
    if from_date:
        d0, c0, _ = await _sum({"account_code": gl_code, "date": {"$lt": from_date}})
        opening = round(d0 - c0, 2)
    t_in, t_out, count = await _sum(q)
    closing = round(opening + t_in - t_out, 2)
    # saldo sesudah baris terbaru di halaman ini = saldo akhir − Σ(baris yang lebih baru, di halaman sebelumnya)
    newer_d, newer_c = 0.0, 0.0
    if skip:
        newer_d, newer_c, _ = await _sum(q, [{"$sort": dict(newest_first)}, {"$limit": skip}])
    lines = await db.rahaza_journal_lines.find(q, {"_id": 0}).sort(newest_first).skip(skip).to_list(page_size)
    je_ids = sorted({ln.get("je_id") for ln in lines if ln.get("je_id")})
    heads = {h["id"]: h async for h in db.rahaza_journal_entries.find(
        {"id": {"$in": je_ids}}, {"_id": 0, "id": 1, "memo": 1, "je_number": 1, "source_ref": 1})} if je_ids else {}
    meta = await _movement_meta_index(db, account_id, je_ids)
    running = round(closing - (newer_d - newer_c), 2)
    rows = []
    for ln in lines:
        d, c = float(ln.get("debit") or 0), float(ln.get("credit") or 0)
        head = heads.get(ln.get("je_id")) or {}
        src_ref = ln.get("source_ref") or head.get("source_ref") or ""
        mv = meta.get(ln.get("je_id")) or next((meta[t] for t in str(src_ref).split(":") if t and t in meta), None) or {}
        cat = cash_category(ln.get("source_module"))
        rows.append({
            "id": ln.get("id") or ln.get("line_id"), "je_id": ln.get("je_id"),
            "je_number": ln.get("je_number") or head.get("je_number"), "date": ln.get("date"),
            "source_module": ln.get("source_module"), "source_ref": src_ref,
            "category": cat, "category_label": cash_category_label(cat),
            "direction": "in" if d > 0 else "out", "amount": round(d if d > 0 else c, 2),
            "description": ln.get("description") or "", "memo": head.get("memo") or "",
            "ref_label": mv.get("ref_label") or head.get("memo") or src_ref,
            "notes": mv.get("notes") or "", "movement_id": mv.get("id"),
            "running_balance": running,
        })
        running = round(running - d + c, 2)
    return {"gl_account_code": gl_code, "from": from_date, "to": to_date, "opening": round(opening, 2),
            "total_in": round(t_in, 2), "total_out": round(t_out, 2), "closing": closing,
            "count": count, "page": page, "page_size": page_size, "truncated": False, "rows": rows}


# ───────────────────────── HPP RETUR PER KOMPONEN (2026-11-09, audit gudang G14) ─────────
# Scan keluar (K15) menjurnal HPP terpecah 5-1000/5-2000/5-3500 (profil `cogs_marketplace_scan`).
# Jurnal balik retur dulu selalu ke SATU akun (`credit_cogs` = 5-1000) ⇒ total benar tetapi rincian HPP
# per komponen bergeser (upah 5-2000 tidak pernah dikoreksi). Sekarang dibalik per komponen dengan akun
# yang SAMA dengan jurnal keluarnya; tanpa komponen/akun → satu baris akun cadangan seperti dulu.
RETURN_COGS_EVENT = "cogs_marketplace_scan"
_RETURN_COGS_ROLES = (("material", "debit_cogs_material"), ("labor", "debit_cogs_labor"),
                      ("overhead", "debit_cogs_overhead"))


def split_by_components(total: float, components: Optional[dict]) -> dict:
    """Bagi `total` sebanding komponen per pcs (fungsi murni). Σ hasil = total (selisih pembulatan ke
    komponen terbesar). Komponen kosong/0 → {}."""
    comps = {k: max(0.0, float((components or {}).get(k) or 0)) for k, _ in _RETURN_COGS_ROLES}
    s = sum(comps.values())
    total = round(float(total or 0), 2)
    if s <= 0 or total <= 0:
        return {}
    out = {k: round(total * v / s, 2) for k, v in comps.items() if v > 0}
    resid = round(total - sum(out.values()), 2)
    if resid:
        big = max(out, key=lambda k: out[k])
        out[big] = round(out[big] + resid, 2)
    return out


async def return_cogs_lines(db, total: float, components: Optional[dict], fallback_code: str,
                            desc: str, *, side: str = "credit") -> list:
    """Baris HPP retur (sisi `side`) per komponen; cadangan satu baris `fallback_code`."""
    parts = split_by_components(total, components)
    if parts:
        m = await get_mapping(db, RETURN_COGS_EVENT)
        codes = {k: m.get(r) for k, r in _RETURN_COGS_ROLES}
        if all(codes.get(k) for k in parts):
            label = {"material": "bahan", "labor": "upah", "overhead": "overhead"}
            return [{"account_code": codes[k], "debit": amt if side == "debit" else 0,
                     "credit": amt if side == "credit" else 0, "description": f"{desc} · {label[k]}"}
                    for k, amt in parts.items() if amt > 0]
    total = round(float(total or 0), 2)
    return [{"account_code": fallback_code, "debit": total if side == "debit" else 0,
             "credit": total if side == "credit" else 0, "description": desc}]


# ───────────────────────── RETUR RUSAK → KERUGIAN (Iter 122) ──────────────────
async def post_return_damaged_loss(db, wh_ret: dict, qty: int, unit_cost: float, user: dict,
                                   disposed: bool = False, components: Optional[dict] = None) -> dict:
    """Retur kondisi rusak masuk karantina: nilai HPP direklas Dr Kerugian Retur Rusak / Cr HPP.
    Persediaan karantina bernilai 0 (tidak dijual). Idempoten per retur gudang.

    2026-11-02 (K40): `disposed=True` = keputusan "Dibuang" — jurnal SAMA (Dr 6-1300 /
    Cr 5-1000 senilai WAC), barang tidak masuk stok; kunci idempoten & memo sendiri."""
    total = round(float(unit_cost or 0) * int(qty or 0), 2)
    if total <= 0:
        return {"ok": False, "error": "HPP retur 0 — tidak ada nilai kerugian yang bisa dijurnal.", "zero_cost": True}
    source_ref = f"{'whret_disposed' if disposed else 'whret_damaged'}:{wh_ret.get('id')}"
    existing = await _find_existing_je(db, "return_damaged_loss", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}
    mapping = await get_mapping(db, "return_damaged_loss")
    loss_code, cogs_code = mapping.get("debit_return_loss"), mapping.get("credit_cogs")
    if not loss_code or not cogs_code:
        return {"ok": False, "error": "Mapping 'return_damaged_loss' belum lengkap."}
    code = wh_ret.get("return_code") or wh_ret.get("id")
    where = "dibuang (tidak masuk stok)" if disposed else "rusak → karantina"
    desc = f"Retur {code} {where} ({qty} × {round(unit_cost)})"
    lines = [{"account_code": loss_code, "debit": total, "credit": 0, "description": desc}]
    lines += await return_cogs_lines(db, total, components, cogs_code, f"Retur {code} reklas HPP → kerugian")
    memo = f"Kerugian retur {'dibuang' if disposed else 'rusak'} {code}"
    return await _create_posted_je(db, today_wib(), memo, "return_damaged_loss", source_ref, lines, user)


# ───────────────────────── WAC FG — SELISIH NILAI (2026-11-02, owner No.26a) ───────
async def post_fg_wac_adjustment(db, *, material_id: str, amount: float, source_ref: str,
                                 detail: Optional[dict] = None, ref: Optional[dict] = None,
                                 user: Optional[dict] = None) -> dict:
    """Selisih nilai WAC barang jadi → 1-1404 lawan 5-1950 Selisih Persediaan.

    Lahir dari `core.fg_cost_layers` saat barang masuk ke stok MINUS (biaya masuk menjadi
    WAC baru; pcs yang keluar saat minus dinilai ulang) atau saat penerimaan dibatalkan
    ketika stok sudah habis. `amount` > 0 ⇒ Dr 1-1404 / Cr 5-1950; < 0 ⇒ Dr 5-1950 / Cr 1-1404.
    Akun dari profil yang sudah ada (`cogs_shipment.credit_fg_inventory`,
    `inventory_adjust.adjustment_expense`) — tidak ada kode akun tertanam. Idempoten."""
    amount = round(float(amount or 0), 2)
    if abs(amount) < 0.01:
        return {"ok": False, "skipped": True, "error": "Selisih WAC 0 — tidak ada jurnal."}
    existing = await _find_existing_je(db, "fg_wac_adjust", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}
    fg_code = (await get_mapping(db, "cogs_shipment")).get("credit_fg_inventory")
    adj_code = (await get_mapping(db, "inventory_adjust")).get("adjustment_expense")
    if not fg_code or not adj_code:
        return {"ok": False, "error": "Mapping 'cogs_shipment.credit_fg_inventory' / "
                                      "'inventory_adjust.adjustment_expense' belum lengkap."}
    d = detail or {}
    mat = await db.rahaza_materials.find_one({"id": material_id}, {"_id": 0, "code": 1}) or {}
    code = mat.get("code") or material_id
    if d.get("rule") == "reverse_receipt":
        memo = (f"Selisih WAC FG {code} — penerimaan dibatalkan saat stok {float(d.get('qty_after') or 0):g} pcs")
    elif d.get("rule") == "zero_cost_at_wac":     # 2026-11-06 (Tahap 2): satu aturan stok tanpa biaya
        memo = (f"Koreksi nilai FG {code} — {float(d.get('qty_in') or 0):g} pcs masuk tanpa biaya dinilai "
                f"WAC {float(d.get('wac_before') or 0):,.2f}")
    elif d.get("rule") == "reset_unvalued":
        memo = (f"Koreksi nilai FG {code} — {float(d.get('qty_before') or 0):g} pcs stok tanpa biaya dinilai "
                f"biaya masuk {float(d.get('cost_in') or 0):,.2f}")
    else:
        memo = (f"Selisih WAC FG {code} — stok minus {float(d.get('qty_before') or 0):g} pcs × "
                f"(biaya masuk {float(d.get('cost_in') or 0):,.2f} − WAC lama {float(d.get('wac_before') or 0):,.2f})")
    src = (ref or {}).get("type") or (ref or {}).get("source") or ""
    desc = f"{memo}{' · ' + src if src else ''}"[:200]
    amt = abs(amount)
    if amount > 0:
        lines = [{"account_code": fg_code, "debit": amt, "credit": 0, "description": desc},
                 {"account_code": adj_code, "debit": 0, "credit": amt, "description": desc}]
    else:
        lines = [{"account_code": adj_code, "debit": amt, "credit": 0, "description": desc},
                 {"account_code": fg_code, "debit": 0, "credit": amt, "description": desc}]
    return await _create_posted_je(db, today_wib(), memo[:200], "fg_wac_adjust", source_ref, lines, user or {})


async def post_material_wac_adjustment(db, *, material: dict, amount: float, source_ref: str,
                                       detail: Optional[dict] = None, user: Optional[dict] = None) -> dict:
    """2026-11-06 (Tahap 2, paket gudang) — cermin `post_fg_wac_adjustment` untuk BAHAN/AKSESORIS.

    Lahir dari `core.accessory_valuation.apply_receipt_cost` saat barang masuk ke stok MINUS:
    qty yang keluar saat minus sudah dinilai HPP lama, padahal biaya nyatanya = harga masuk ini ⇒
    selisih = qty_lama × (harga_masuk − HPP_lama). `amount` > 0 ⇒ Dr persediaan / Cr selisih
    persediaan; < 0 ⇒ sebaliknya. Akun dari profil `inventory_adjust` (persediaan per jenis +
    `adjustment_expense`) — tanpa kode akun tertanam. Idempoten per `source_ref`."""
    amount = round(float(amount or 0), 2)
    if abs(amount) < 0.01:
        return {"ok": False, "skipped": True, "error": "Selisih rata-rata 0 — tidak ada jurnal."}
    existing = await _find_existing_je(db, "material_wac_adjust", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}
    mapping = await get_mapping(db, "inventory_adjust")
    inv_code, inv_err = inventory_account(mapping, "inventory_adjust", inventory_kind(material))
    adj_code = mapping.get("adjustment_expense")
    if not inv_code or not adj_code:
        return {"ok": False, "error": inv_err or "Mapping 'inventory_adjust.adjustment_expense' belum diisi."}
    d = detail or {}
    code = (material or {}).get("code") or (material or {}).get("id") or ""
    memo = (f"Selisih HPP rata-rata {code} — stok minus {float(d.get('qty_before') or 0):g} × "
            f"(harga masuk {float(d.get('cost_in') or 0):,.2f} − HPP lama {float(d.get('old_unit_cost') or 0):,.2f})")
    desc = f"{memo}{' · ' + str(d.get('notes')) if d.get('notes') else ''}"[:200]
    amt = abs(amount)
    if amount > 0:
        lines = [{"account_code": inv_code, "debit": amt, "credit": 0, "description": desc},
                 {"account_code": adj_code, "debit": 0, "credit": amt, "description": desc}]
    else:
        lines = [{"account_code": adj_code, "debit": amt, "credit": 0, "description": desc},
                 {"account_code": inv_code, "debit": 0, "credit": amt, "description": desc}]
    return await _create_posted_je(db, today_wib(), memo[:200], "material_wac_adjust", source_ref, lines, user or {})


# ───────────────────────── FG KELUAR NON-PENJUALAN (2026-11-02, owner No.26a) ───────
# Alasan "Keluarkan Stok FG" (routes/rahaza_inventory_fg.FG_ISSUE_REASONS) → akun debit,
# dicari berurutan (profil `fg_issue`, lalu profil yang sudah ada).
# Nilai keluar = qty × WAC (core.fg_cost_layers.issue_wac), kredit 1-1404. Tanpa kode akun
# tertanam: alasan tanpa pemetaan DITOLAK dengan pesan jelas.
# 2026-11-02 (K41 = a): profil `fg_issue` kini disemai — sampel/promosi → `debit_sample`
# (bawaan 6-1130 Biaya Pemasaran Lain-lain); keperluan internal / SJ internal / lainnya →
# `debit_internal` (bawaan 5-1000 HPP). Koreksi stok & retur/rusak tetap seperti sebelumnya.
FG_ISSUE_DEBIT = {
    "sample":               [("fg_issue", "debit_sample")],
    "retur":                [("fg_issue", "debit_damaged"), ("return_damaged_loss", "debit_return_loss")],
    "koreksi_stok":         [("fg_issue", "debit_adjust"), ("inventory_adjust", "adjustment_expense")],
    "lainnya":              [("fg_issue", "debit_internal"), ("inventory_adjust", "adjustment_expense")],
    "surat_jalan_internal": [("fg_issue", "debit_internal"),
                             ("cogs_shipment", "components")],   # cadangan: HPP 5-1000/5-2000/5-3500
}
_COGS_COMPONENT_ROLES = (("material", "debit_cogs_material"), ("labor", "debit_cogs_labor"),
                         ("overhead", "debit_cogs_overhead"))


async def _fg_issue_debit(db, reason: str) -> tuple:
    """(kode akun debit | 'components', label pemetaan) untuk satu alasan; ('', label) bila belum ada."""
    tried = []
    for profile, role in FG_ISSUE_DEBIT.get(reason, FG_ISSUE_DEBIT["lainnya"]):
        tried.append(f"{profile}.{role}")
        if role == "components":
            m = await get_mapping(db, profile)
            if all(m.get(k) for _, k in _COGS_COMPONENT_ROLES):
                return "components", tried[-1]
            continue
        code = (await get_mapping(db, profile)).get(role)
        if code:
            return code, tried[-1]
    return "", " / ".join(tried)


async def post_fg_issue_cogs(db, issue_doc: dict, user: dict) -> dict:
    """Jurnal "Keluarkan Stok FG" (sample/rusak/koreksi/lainnya/SJ internal) senilai WAC.

    Dipanggil SETELAH stok dikeluarkan. Pemetaan akun dicek DULU; baru dinilai lewat
    `fcl.issue_wac` (jejak batch ikut berkurang), lalu Dr akun alasan / Cr 1-1404.
    Idempoten per dokumen pengeluaran."""
    from core import fg_cost_layers as fcl
    source_ref = f"fg_issue:{issue_doc.get('id')}"
    existing = await _find_existing_je(db, "fg_issue", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}
    reason = issue_doc.get("reason") or "lainnya"
    m_cogs = await get_mapping(db, "cogs_shipment")
    fg_code = m_cogs.get("credit_fg_inventory")
    debit, mapped = await _fg_issue_debit(db, reason)
    if not fg_code or not debit:
        return {"ok": False, "reason": "mapping_missing",
                "error": (f"Akun untuk alasan '{reason}' belum dipetakan ({mapped}) — tambahkan di "
                          "Posting Profiles; stok sudah keluar tetapi HPP-nya belum dijurnal."
                          if fg_code else "Mapping 'cogs_shipment.credit_fg_inventory' belum lengkap.")}
    val = await fcl.issue_wac(db, material_id=issue_doc.get("material_id"), qty=issue_doc.get("qty"),
                              ref={"type": "fg_issue", "id": issue_doc.get("id"),
                                   "issue_number": issue_doc.get("issue_number"), "reason": reason},
                              actor=user)
    out = {"unit_cost": val["unit_cost"], "cogs": val["cogs"], "uncosted_qty": val["uncosted_qty"],
           "basis": "wac", "debit_mapping": mapped}
    if val["cogs"] <= 0:
        return {**out, "ok": False, "reason": "zero_cogs",
                "error": "WAC FG 0 — barang keluar tanpa nilai; lengkapi biaya FG (penerimaan/opname) dulu."}
    label = f"FG keluar {issue_doc.get('issue_number') or ''} · {issue_doc.get('reason_label') or reason}"
    if debit == "components":
        lines = [{"account_code": m_cogs[k], "debit": round(float(val["components"].get(c) or 0), 2),
                  "credit": 0, "description": label}
                 for c, k in _COGS_COMPONENT_ROLES if float(val["components"].get(c) or 0) > 0]
    else:
        lines = [{"account_code": debit, "debit": val["cogs"], "credit": 0, "description": label}]
    lines.append({"account_code": fg_code, "debit": 0, "credit": val["cogs"],
                  "description": f"{label} ({issue_doc.get('qty')} × WAC {val['unit_cost']:,.2f})"})
    res = await _create_posted_je(db, today_wib(), label[:200], "fg_issue", source_ref, lines, user)
    return {**out, **res}


# ───────────────────────── RETUR MARKETPLACE → FG BERNILAI (Iter 121, B-08) ────
async def post_marketplace_return_restock(db, wh_ret: dict, qty: int, unit_cost: float, user: dict,
                                          components: Optional[dict] = None) -> dict:
    """Barang retur kondisi baik masuk stok jual → Dr FG / Cr HPP sebesar HPP saat keluar.
    Idempoten per retur gudang. 2026-11-09 (G14): kredit HPP per komponen (`components` per pcs)."""
    total = round(float(unit_cost or 0) * int(qty or 0), 2)
    if total <= 0:
        return {"ok": False, "error": "HPP retur 0 — tidak ada nilai yang bisa dijurnal.", "zero_cost": True}
    source_ref = f"whret_restock:{wh_ret.get('id')}"
    existing = await _find_existing_je(db, "cogs_marketplace_return", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}
    mapping = await get_mapping(db, "cogs_marketplace_return")
    fg_code, cogs_code = mapping.get("debit_fg_inventory"), mapping.get("credit_cogs")
    if not fg_code or not cogs_code:
        return {"ok": False, "error": "Mapping 'cogs_marketplace_return' belum lengkap."}
    code = wh_ret.get("return_code") or wh_ret.get("id")
    desc = f"Retur {code} FG kembali ({qty} × {round(unit_cost)})"
    lines = [{"account_code": fg_code, "debit": total, "credit": 0, "description": desc}]
    lines += await return_cogs_lines(db, total, components, cogs_code, f"Retur {code} balik HPP")
    return await _create_posted_je(db, today_wib(), f"Balik HPP retur marketplace {code}",
                                   "cogs_marketplace_return", source_ref, lines, user)


# ───────────────────────── CREDIT NOTE POSTING (Phase 7B) ─────────────────────
async def post_credit_note(db, credit_note: dict, user: dict) -> dict:
    """
    Post Credit Note (reversal of AR invoice). Dr Revenue / Cr AR.
    This reverses the revenue recognized when the sale was made.
    Idempotent via source_ref = cn:{cn_id}.
    """
    cn_id = credit_note.get("id")
    source_ref = f"cn:{cn_id}"
    existing = await _find_existing_je(db, "credit_note", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}
    if credit_note.get("gl_mode") == "settlement":
        # Iter 121 (B-08): retur marketplace TIDAK dijurnal terpisah — nilai refund sudah
        # diakui lewat baris `refunds` (Dr 4-1200) pada jurnal pencairan marketplace.
        result = {"ok": True, "skipped": True, "gl_mode": "settlement",
                  "note": "Retur marketplace diakui lewat pencairan (baris refunds) — tidak dijurnal terpisah."}
        await db.rahaza_credit_notes.update_one({"id": cn_id}, {"$set": {
            "gl_je_id": None, "gl_je_number": None, "post_error": None, "gl_note": result["note"]}})
        return result

    # credit_note mapping (Dr Retur Penjualan / Cr AR); AR = akun pelanggan/channel yang sama dgn invoice
    mapping = await get_mapping(db, "credit_note")
    ar_mapping = await get_mapping(db, "ar_invoice")
    ar_code = mapping.get("credit_ar") or ar_mapping.get("debit_ar")
    rev_code = mapping.get("debit_revenue") or ar_mapping.get("credit_revenue")
    if ar_code:
        if credit_note.get("ar_invoice_id"):
            src_inv = await db.rahaza_ar_invoices.find_one({"id": credit_note["ar_invoice_id"]}, {"_id": 0}) or {"id": credit_note["ar_invoice_id"]}
            ar_code = await _ar_account_for_invoice(db, src_inv, ar_code)
        else:
            ar_code = await _resolve_ar_code(db, ar_code, credit_note.get("customer_id"),
                                             credit_note.get("sales_channel") or credit_note.get("platform"), user)
    
    if not ar_code or not rev_code:
        result = {"ok": False, "error": "Mapping 'credit_note' belum lengkap (debit_revenue/credit_ar)."}
        await _save_source_posting_result(db, "rahaza_credit_notes", cn_id, result, prefix="gl")
        return result

    total = float(credit_note.get("total") or 0)
    try:
        je_date = date.fromisoformat((credit_note.get("issue_date") or str(today_wib()))[:10])
    except Exception:
        je_date = today_wib()

    memo = f"Credit Note {credit_note.get('cn_number')} - {credit_note.get('platform', '')}".strip()
    desc = f"CN {credit_note.get('cn_number')}"
    
    # Reverse entry: Dr Revenue / Cr AR (opposite of AR invoice)
    # H-10: bila CN memuat PPN, PPN Keluaran ikut dibalik (Dr 2-1400) — 4-1200 hanya DPP
    tax = float(credit_note.get("tax_amount") or 0)
    tax_code = ar_mapping.get("credit_tax_output")
    if tax > 0 and not tax_code:
        result = {"ok": False, "error": "CN memuat PPN tetapi mapping 'ar_invoice.credit_tax_output' belum diisi."}
        await _save_source_posting_result(db, "rahaza_credit_notes", cn_id, result, prefix="gl")
        return result
    dpp = round(total - tax, 2) if tax > 0 else total
    lines = [
        {"account_code": rev_code, "debit": dpp, "credit": 0, "description": desc},
        {"account_code": ar_code, "debit": 0, "credit": total, "description": desc},
    ]
    if tax > 0:
        lines.append({"account_code": tax_code, "debit": tax, "credit": 0, "description": f"{desc} - PPN Keluaran dibalik"})

    result = await _create_posted_je(db, je_date, memo, "credit_note", source_ref, lines, user,
                                     entity=entity_of_doc(credit_note))
    await _save_source_posting_result(db, "rahaza_credit_notes", cn_id, result, prefix="gl")
    return result


# ───────────────────────── AP POSTING ─────────────────────────────────────────
async def post_ap_invoice(db, invoice: dict, user: dict) -> dict:
    """Post AP Invoice (issuance). Dr Expense (or Inventory) / Cr AP (+ Dr Tax Input if tax).
    MVP: default to expense account. Caller can tag invoice with `gl_debit_code` for override.
    Idempotent via source_ref."""
    inv_id = invoice.get("id")
    source_ref = f"ap:{inv_id}"
    if invoice.get("intercompany"):
        return _ic_doc_posting(invoice)   # Tahap 8 fase 2: dijurnal oleh core.intercompany
    existing = await _find_existing_je(db, "ap_invoice", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}

    mapping = await get_mapping(db, "ap_invoice")
    ap_code = mapping.get("credit_ap")
    # gl_debit_code override; 'grni' = tagihan supplier atas barang yang sudah diterima (C-02)
    exp_default = invoice.get("gl_debit_code") or mapping.get("debit_expense_default")
    if (invoice.get("source") == "gr" or invoice.get("gr_ids")) and not invoice.get("gl_debit_code"):
        exp_default = mapping.get("debit_grni") or exp_default
    tax_code = mapping.get("debit_tax_input")

    # ── Phase 6: per-supplier AP subledger override ──────────────────────────
    # Arahkan sisi Hutang (Cr AP) ke akun subledger milik supplier bila Auto-COA
    # aktif & supplier dikenal di master `rahaza_suppliers`.
    # 2026-11-06 (pola P2/P3): faktur dari GR menyimpan `supplier_id`/`supplier_code` (bukan
    # `vendor_id`) — dulu hanya `vendor_id` yang dicari, di koleksi `rahaza_vendors` yang tidak ada.
    # NON-FATAL + fallback ke akun kontrol (ap_code).
    try:
        from routes.coa_auto import resolve_subledger_account
        sub_ap = await resolve_subledger_account(
            db, "supplier",
            entity_id=invoice.get("supplier_id") or invoice.get("vendor_id"),
            entity_code=invoice.get("supplier_code") or invoice.get("vendor_code"),
            entity_name=invoice.get("vendor_name"),
            user=user,
        )
        if sub_ap:
            ap_code = sub_ap
    except Exception as _e:
        log.warning(f"[ap_invoice] resolve AP subledger gagal, pakai kontrol: {_e}")

    if not ap_code or not exp_default:
        result = {"ok": False, "error": "Mapping 'ap_invoice' belum lengkap (credit_ap/debit_expense)."}
        await _save_source_posting_result(db, "rahaza_ap_invoices", inv_id, result)
        return result

    total = float(invoice.get("total") or 0)
    subtotal = float(invoice.get("subtotal") or 0)
    tax = float(invoice.get("tax_amount") or invoice.get("tax") or 0)
    try:
        je_date = date.fromisoformat((invoice.get("issue_date") or str(today_wib()))[:10])
    except Exception:
        je_date = today_wib()

    memo = f"AP Invoice {invoice.get('invoice_number')} · {invoice.get('vendor_name') or ''}".strip()
    desc = f"AP {invoice.get('invoice_number')}"
    # 2026-11-06 (Tahap 2, keputusan owner): faktur dari GR → selisih harga, PPN non-PKP, ongkir/potongan
    # MASUK HPP bahan (bagian yang barangnya masih ada); hanya sisanya ke 5-1900. Lihat core/purchase_costing.
    if invoice.get("source") == "gr" or invoice.get("gr_ids"):
        return await _post_ap_invoice_from_gr(db, invoice, user, mapping=mapping, ap_code=ap_code,
                                              grni_code=exp_default, tax_code=tax_code, total=total,
                                              subtotal=subtotal, tax=tax, je_date=je_date, memo=memo, desc=desc)
    lines = [
        {"account_code": exp_default, "debit": subtotal, "credit": 0, "description": desc},
        {"account_code": ap_code, "debit": 0, "credit": total, "description": desc},
    ]
    # B-10: AP dari GR dengan harga ≠ GR → GRNI hanya sebesar nilai GR, selisih ke PPV
    ppv = round(float(invoice.get("gl_price_variance") or 0), 2)
    if ppv != 0 and (invoice.get("source") == "gr" or invoice.get("gr_ids")):
        ppv_code = mapping.get("debit_price_variance")
        if not ppv_code:
            result = {"ok": False, "error": "Harga tagihan ≠ harga GR tetapi mapping 'ap_invoice.debit_price_variance' belum diisi."}
            await _save_source_posting_result(db, "rahaza_ap_invoices", inv_id, result)
            return result
        lines[0]["debit"] = round(subtotal - ppv, 2)
        lines.append({"account_code": ppv_code, "debit": ppv if ppv > 0 else 0, "credit": -ppv if ppv < 0 else 0,
                      "description": f"{desc} - Selisih harga beli vs GR"})
    if tax > 0:
        # 2026-11-03 (saklar PKP, core.tax_status): perlakuan PPN masukan dibekukan di faktur saat dibuat.
        #   kredit       (PKP)     → Dr 1-1501 PPN Masukan (dapat dikreditkan)
        #   kapitalisasi (non-PKP) → PPN tidak dapat dikreditkan = bagian harga beli: tagihan dari GR →
        #                            akun selisih harga beli (PPV, sama dengan selisih harga vs GR);
        #                            tagihan biaya → akun beban baris tagihan.
        # Faktur lama tanpa penanda mengikuti status perusahaan saat posting.
        from core.tax_status import TREAT_CAPITALIZE, get_tax_profile, input_tax_treatment
        treatment = invoice.get("input_tax_treatment") or input_tax_treatment(await get_tax_profile(db), invoice.get("issue_date"))
        if treatment == TREAT_CAPITALIZE:
            is_gr = invoice.get("source") == "gr" or bool(invoice.get("gr_ids"))
            cap_code = mapping.get("debit_price_variance") if is_gr else exp_default
            if not cap_code:
                result = {"ok": False, "error": "PPN supplier (non-PKP) perlu akun selisih harga beli: isi mapping 'ap_invoice.debit_price_variance'."}
                await _save_source_posting_result(db, "rahaza_ap_invoices", inv_id, result)
                return result
            lines.append({"account_code": cap_code, "debit": tax, "credit": 0,
                          "description": f"{desc} - PPN supplier (tidak dapat dikreditkan, non-PKP)"})
        else:
            if not tax_code:
                result = {"ok": False, "error": "Mapping 'ap_invoice.debit_tax_input' (PPN Masukan) belum diisi."}
                await _save_source_posting_result(db, "rahaza_ap_invoices", inv_id, result)
                return result
            lines.append({"account_code": tax_code, "debit": tax, "credit": 0, "description": f"{desc} - PPN Masukan"})

    result = await _create_posted_je(db, je_date, memo, "ap_invoice", source_ref, lines, user,
                                     entity=entity_of_doc(invoice))
    await _save_source_posting_result(db, "rahaza_ap_invoices", inv_id, result)
    if result.get("ok"):
        await db.rahaza_ap_invoices.update_one({"id": inv_id}, {"$set": {"gl_ap_account_code": ap_code}})
    return result


async def _post_ap_invoice_from_gr(db, invoice: dict, user: dict, *, mapping: dict, ap_code: str, grni_code: str,
                                   tax_code: Optional[str], total: float, subtotal: float, tax: float,
                                   je_date: date, memo: str, desc: str) -> dict:
    """2026-11-06 (Tahap 2): jurnal tagihan dari GR — selisih harga MASUK HPP bahan.

    Dr GRNI (nilai GR) + Dr/Cr persediaan per jenis (selisih yang barangnya masih ada; HPP rata-rata
    disesuaikan lewat `core.purchase_costing`) + Dr/Cr 5-1900 (selisih yang barangnya sudah terpakai,
    baris tanpa master, barang jadi) [+ Dr PPN Masukan bila PKP] / Cr Hutang. Non-PKP: PPN pemasok ikut
    menjadi bagian harga beli (dibagi per baris menurut nilai, seperti ongkir & potongan).
    Revaluasi diterapkan DULU dan jurnal memakai perubahan nilai stok yang nyata; jurnal gagal ⇒
    revaluasi dikembalikan. Klaim atomik di faktur mencegah posting ganda menggandakan revaluasi."""
    from core import purchase_costing as pc
    from core.tax_status import TREAT_CAPITALIZE, get_tax_profile, input_tax_treatment
    inv_id = invoice.get("id")
    source_ref = f"ap:{inv_id}"
    treatment = invoice.get("input_tax_treatment") or input_tax_treatment(await get_tax_profile(db), invoice.get("issue_date"))
    capitalize = treatment == TREAT_CAPITALIZE

    async def _fail(msg: str) -> dict:
        res = {"ok": False, "error": msg}
        await _save_source_posting_result(db, "rahaza_ap_invoices", inv_id, res)
        return res

    if tax > 0 and not capitalize and not tax_code:
        return await _fail("Mapping 'ap_invoice.debit_tax_input' (PPN Masukan) belum diisi.")
    grni = invoice.get("gl_grni_amount")
    grni = round(float(grni), 2) if grni is not None else round(subtotal - float(invoice.get("gl_price_variance") or 0), 2)
    diff_total = round(total - grni - (0.0 if capitalize else tax), 2)
    ppv_code = mapping.get("debit_price_variance")
    per, _rest = pc.invoice_material_diffs(invoice, capitalized_tax=tax if capitalize else 0.0)
    if (abs(diff_total) >= 0.005 or any(abs(s["diff"]) >= 0.005 for s in per.values())) and not ppv_code:
        return await _fail("PPN supplier (non-PKP) perlu akun selisih harga beli: isi mapping 'ap_invoice.debit_price_variance'."
                           if capitalize and tax > 0 else
                           "Harga tagihan ≠ harga GR tetapi mapping 'ap_invoice.debit_price_variance' belum diisi.")
    inv_map = await get_mapping(db, "inventory_receive")
    material_diffs = {m: s for m, s in per.items() if abs(s["diff"]) >= 0.005}
    for mid in material_diffs:   # akun persediaan dicek SEBELUM HPP disentuh
        mat = await db.rahaza_materials.find_one({"id": mid}, {"_id": 0}) or {}
        kind = inventory_kind(mat) if mat else "bahan"
        if mat and kind != "fg":
            code, err = inventory_account(inv_map, "inventory_receive", kind)
            if not code:
                return await _fail(err)

    applied = {"lines": [], "inventory_by_kind": {}, "to_ppv": diff_total}
    if material_diffs:
        if not await pc.claim_invoice_hpp(db, inv_id):
            return {"ok": False, "error": "Selisih harga faktur ini sedang/sudah diterapkan proses lain — muat ulang."}
        applied = await pc.apply_invoice_hpp(db, invoice, capitalized_tax=tax if capitalize else 0.0, actor=user)

    lines = [{"account_code": grni_code, "debit": grni, "credit": 0, "description": desc},
             {"account_code": ap_code, "debit": 0, "credit": total, "description": desc}]
    to_inv = 0.0
    for kind, amt in applied["inventory_by_kind"].items():
        code, _err = inventory_account(inv_map, "inventory_receive", kind)
        a = round(abs(amt), 2)
        to_inv = round(to_inv + amt, 2)
        lines.append({"account_code": code, "debit": a if amt > 0 else 0, "credit": a if amt < 0 else 0,
                      "description": f"{desc} - Selisih harga faktur masuk HPP ({INVENTORY_KIND_LABELS.get(kind, kind)})"})
    ppv = round(diff_total - to_inv, 2)
    # 13 Des 2026 (Pengadaan Fase 4): PPN non-PKP atas baris JASA = bagian biaya jasa itu (akun biayanya), bukan
    # selisih harga beli barang. Porsinya menurut nilai baris (cara yang sama dengan pembagian PPN ke barang).
    if capitalize and tax > 0 and subtotal > 0:
        porsi: dict = {}
        for it in invoice.get("items") or []:
            if it.get("item_type") == "service":
                kode = it.get("akun_biaya") or mapping.get("debit_expense_default")
                porsi[kode] = porsi.get(kode, 0.0) + float(it.get("amount") or 0) * tax / subtotal
        for kode, amt in porsi.items():
            amt = round(amt, 2)
            if kode and amt >= 0.005:
                lines.append({"account_code": kode, "debit": amt, "credit": 0,
                              "description": f"{desc} - PPN jasa (non-PKP, bagian biaya)"})
                ppv = round(ppv - amt, 2)
    if abs(ppv) >= 0.005:
        lines.append({"account_code": ppv_code, "debit": ppv if ppv > 0 else 0, "credit": -ppv if ppv < 0 else 0,
                      "description": f"{desc} - Selisih harga beli (barang sudah terpakai / tanpa master)"})
    if tax > 0 and not capitalize:
        lines.append({"account_code": tax_code, "debit": tax, "credit": 0, "description": f"{desc} - PPN Masukan"})

    result = await _create_posted_je(db, je_date, memo, "ap_invoice", source_ref, lines, user,
                                     entity=entity_of_doc(invoice))
    if material_diffs:
        if result.get("ok") and not result.get("already_posted"):
            await db.rahaza_ap_invoices.update_one({"id": inv_id}, {"$set": {"hpp_adjustment": {
                "status": "applied", "at": _now(), "je_id": result.get("je_id"), "je_number": result.get("je_number"),
                "lines": applied["lines"], "inventory_by_kind": applied["inventory_by_kind"],
                "to_inventory": to_inv, "to_ppv": ppv}}})
        else:
            # jurnal gagal (atau sudah dibuat proses lain) ⇒ revaluasi milik percobaan ini dikembalikan
            await pc.revert_invoice_hpp(db, applied["lines"], actor=user,
                                        notes=f"Posting faktur {invoice.get('invoice_number') or ''} gagal — revaluasi dibatalkan")
            await db.rahaza_ap_invoices.update_one({"id": inv_id}, {"$set": {"hpp_adjustment": {
                "status": "failed", "at": _now(), "error": result.get("error") or "jurnal sudah ada"}}})
    await _save_source_posting_result(db, "rahaza_ap_invoices", inv_id, result)
    if result.get("ok"):
        await db.rahaza_ap_invoices.update_one({"id": inv_id}, {"$set": {
            "gl_ap_account_code": ap_code, "gl_hpp_inventory": to_inv, "gl_ppv_posted": ppv}})
    return result


async def post_inventory_value_gap(db, *, material_id: str, amount: float, source_ref: str, memo: str,
                                   user: dict, counter: str = "adjustment", je_date: Optional[date] = None) -> dict:
    """2026-11-06 (Tahap 2): koreksi NILAI persediaan bahan/aksesoris tanpa mutasi qty (stok = buku besar).

    `amount` > 0 ⇒ Dr persediaan (per jenis, profil `inventory_adjust`) / Cr lawan; < 0 ⇒ sebaliknya.
    counter='adjustment' → `inventory_adjust.adjustment_expense` (5-1950): stok bernilai 0 / minus yang
    dinilai ulang harga beli (rumus sama dengan FG, `post_fg_wac_adjustment`).
    counter='ppv' → `ap_invoice.debit_price_variance` (5-1900): selisih harga faktur yang dibatalkan
    sementara barangnya sudah terpakai. Idempoten per `source_ref`."""
    amount = round(float(amount or 0), 2)
    if abs(amount) < 0.01:
        return {"ok": True, "skipped": True, "reason": "selisih nilai 0 — tidak ada jurnal"}
    existing = await _find_existing_je(db, "inventory_value_gap", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}
    mat = await db.rahaza_materials.find_one({"id": material_id}, {"_id": 0}) if material_id else None
    mapping = await get_mapping(db, "inventory_adjust")
    inv_code, inv_err = inventory_account(mapping, "inventory_adjust", inventory_kind(mat))
    if counter == "ppv":
        ctr = (await get_mapping(db, "ap_invoice")).get("debit_price_variance")
        ctr_err = "Mapping 'ap_invoice.debit_price_variance' belum diisi."
    else:
        ctr = mapping.get("adjustment_expense")
        ctr_err = "Mapping 'inventory_adjust.adjustment_expense' belum diisi."
    if not inv_code or not ctr:
        return {"ok": False, "error": inv_err or ctr_err}
    desc = memo[:200]
    a = abs(amount)
    if amount > 0:
        lines = [{"account_code": inv_code, "debit": a, "credit": 0, "description": desc},
                 {"account_code": ctr, "debit": 0, "credit": a, "description": desc}]
    else:
        lines = [{"account_code": ctr, "debit": a, "credit": 0, "description": desc},
                 {"account_code": inv_code, "debit": 0, "credit": a, "description": desc}]
    return await _create_posted_je(db, je_date or today_wib(), desc, "inventory_value_gap", source_ref, lines,
                                   user or {})


async def post_ap_payment(db, invoice: dict, amount: float, cash_account_id: Optional[str], payment_date: str, user: dict, movement_id: Optional[str] = None, discount_taken: float = 0, labels: Optional[dict] = None) -> dict:
    """
    Post AP disbursement. Dr AP / Cr Cash (+ Cr Purchase Discount if early payment).
    
    Phase 10B: Purchase Discount Support
    - If discount_taken > 0 (early payment discount):
      Dr. AP (full amount)
          Cr. Cash (net after discount)
          Cr. Purchase Discount (discount amount)
    """
    inv_id = invoice.get("id")
    if not movement_id:
        # Iter 119 (B-02): tanpa ID pembayaran, idempotensi per (invoice, tanggal, nilai) MEMAKAN pembayaran sah
        # kedua yang bernilai sama. Setiap pembayaran wajib membawa ID sendiri; bila tidak, pakai ID baru.
        movement_id = f"nopay-{_uid()}"
        log.warning("post_ap_payment tanpa movement_id/payment_id untuk AP %s — memakai ref unik %s", inv_id, movement_id)
    source_ref = f"appay:{movement_id}:{int(round(amount))}"
    existing = await _find_existing_je(db, "ap_payment", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}

    mapping = await get_mapping(db, "ap_payment")
    ap_code = await _ap_account_for_invoice(db, invoice, mapping.get("debit_ap"))
    cash_default = mapping.get("credit_cash_default")
    purchase_discount_code = mapping.get("credit_purchase_discount")  # Phase 10B
    if discount_taken > 0 and not purchase_discount_code:
        return {"ok": False, "error": "Mapping 'ap_payment.credit_purchase_discount' belum diisi."}
    
    cash_code = cash_default
    if cash_account_id:
        cash_acc = await db.rahaza_cash_accounts.find_one({"id": cash_account_id}, {"_id": 0})
        if cash_acc and cash_acc.get("gl_account_code"):
            cash_code = cash_acc["gl_account_code"]
    if not ap_code or not cash_code:
        result = {"ok": False, "error": "Mapping 'ap_payment' belum lengkap (debit_ap/credit_cash)."}
        if movement_id:
            await _save_source_posting_result(db, "rahaza_cash_movements", movement_id, result)
        return result

    try:
        je_date = date.fromisoformat((payment_date or str(today_wib()))[:10])
    except Exception:
        je_date = today_wib()
    
    memo = f"Pembayaran AP {invoice.get('invoice_number')} · {invoice.get('vendor_name') or ''}".strip()
    desc = f"AP Payment {invoice.get('invoice_number')}"
    
    lines = []
    
    # Phase 10B: Purchase Discount Logic
    if discount_taken > 0:
        # Dr. AP (full amount) / Cr. Cash (net) / Cr. Purchase Discount
        cash_paid = amount - discount_taken
        lines.append({"account_code": ap_code, "debit": amount, "credit": 0, "description": desc})
        lines.append({"account_code": cash_code, "debit": 0, "credit": cash_paid, "description": desc})
        lines.append({"account_code": purchase_discount_code, "debit": 0, "credit": discount_taken, "description": f"{desc} - Early Payment Discount"})
        memo += f" (Discount: Rp {discount_taken:,.0f})"
    else:
        # Original logic: Dr. AP / Cr. Cash
        lines.append({"account_code": ap_code, "debit": amount, "credit": 0, "description": desc})
        lines.append({"account_code": cash_code, "debit": 0, "credit": amount, "description": desc})
    
    result = await _create_posted_je(db, je_date, memo, "ap_payment", source_ref, lines, user,
                                     entity=await entity_for_posting(db, invoice, cash_account_id=cash_account_id),
                                     labels=labels)   # Tahap 8 fase 2: label antar CV
    if movement_id:
        await _save_source_posting_result(db, "rahaza_cash_movements", movement_id, result)
    return result


# ───────────────────────── EXPENSE POSTING ────────────────────────────────────
async def post_expense(db, expense: dict, user: dict) -> dict:
    """Post Expense. Dr Expense / Cr Cash (if cash account) OR Cr AP clearing (if no cash)."""
    exp_id = expense.get("id")
    source_ref = f"exp:{exp_id}"
    existing = await _find_existing_je(db, "expense", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}

    mapping = await get_mapping(db, "expense")
    exp_code = expense.get("gl_debit_code") or mapping.get("debit_expense_default")
    cash_default = mapping.get("credit_cash_default")
    cash_acc_id = expense.get("account_id")
    cash_code = cash_default
    if cash_acc_id:
        cash_acc = await db.rahaza_cash_accounts.find_one({"id": cash_acc_id}, {"_id": 0})
        if cash_acc and cash_acc.get("gl_account_code"):
            cash_code = cash_acc["gl_account_code"]
        elif cash_acc:
            # FIN-20f: rekening dipilih tapi "Tidak link" ke GL → jangan diam-diam mengkredit bank default
            result = {"ok": False, "error": f"Rekening '{cash_acc.get('name', cash_acc_id)}' belum ditautkan ke akun GL. Tautkan di Rekening Kas/Bank dahulu."}
            await _save_source_posting_result(db, "rahaza_expenses", exp_id, result)
            return result
    if not exp_code or not cash_code:
        result = {"ok": False, "error": "Mapping 'expense' belum lengkap (debit_expense/credit_cash)."}
        await _save_source_posting_result(db, "rahaza_expenses", exp_id, result)
        return result

    amount = float(expense.get("amount") or 0)
    if amount <= 0:
        return {"ok": False, "error": "amount expense <= 0"}
    try:
        je_date = date.fromisoformat((expense.get("date") or str(today_wib()))[:10])
    except Exception:
        je_date = today_wib()
    memo = f"Expense: {expense.get('description') or expense.get('category') or ''}".strip()
    lines = [
        {"account_code": exp_code, "debit": amount, "credit": 0, "description": memo, "cost_center_id": expense.get("cost_center_id")},
        {"account_code": cash_code, "debit": 0, "credit": amount, "description": memo},
    ]
    result = await _create_posted_je(db, je_date, memo, "expense", source_ref, lines, user,
                                     entity=await entity_for_posting(db, expense, cash_account_id=expense.get("account_id")))
    await _save_source_posting_result(db, "rahaza_expenses", exp_id, result)
    return result


# ───────────────────────── VOID HELPERS (for cancel/reverse) ─────────────────
async def void_ar_invoice_posting(db, invoice_id: str, user: dict, reason: str = ""):
    return await _void_je_by_source(db, "ar_invoice", f"ar:{invoice_id}", user, reason)


async def void_ap_invoice_posting(db, invoice_id: str, user: dict, reason: str = ""):
    res = await _void_je_by_source(db, "ap_invoice", f"ap:{invoice_id}", user, reason)
    # 2026-11-06 (Tahap 2): jurnal faktur dari GR yang di-void ikut menghapus selisih yang dulu masuk
    # persediaan ⇒ HPP stok dibalik (bagian yang barangnya sudah terpakai dijurnal ke 5-1900).
    if res.get("ok") and (res.get("voided") or res.get("reversed")):
        inv = await db.rahaza_ap_invoices.find_one({"id": invoice_id}, {"_id": 0}) or {}
        if (inv.get("hpp_adjustment") or {}).get("status") == "applied":
            from core import purchase_costing as pc
            res["hpp_reversal"] = await pc.reverse_invoice_hpp(db, inv, user)
    return res


# ───────────────────────── F3 STUBS ───────────────────────────────────────────
# 2026-11-02 (audit payroll): potongan PENYESUAIAN MANUAL (`payslip.manual_deduction`, tombol "Adj")
# disimpan TERPISAH dari array `deductions[]` tetapi ikut `deductions_total`. Agregator dulu hanya
# membaca `deductions[]` → Σ komponen ≠ total_deductions → jurnal ditolak ("Komponen potongan tidak
# konsisten") dan run ber-penyesuaian manual TIDAK BISA difinalisasi. Kini jadi komponen sendiri
# (`manual`), disimpan di `deductions_by_type[MANUAL_DEDUCTION_KEY]` saat finalize.
MANUAL_DEDUCTION_KEY = "manual_adjustment"
# Akun kredit potongan manual: peran opsional `payroll_finalize.credit_other_deduction`; bila belum
# diisi Finance, Pendapatan Lain-Lain 4-9000 (akun yang sudah dirujuk profil posting untuk pendapatan
# lain-lain: cmt_ap_invoice.debit_penalty_income, variance_overproduction.credit_variance_income).
PAYROLL_OTHER_DEDUCTION_DEFAULT = "4-9000"


def _slip_manual_deduction(slip: dict) -> float:
    """Nilai potongan manual satu slip — rumus SAMA dengan `_payslip_totals` (≥0, dibulatkan)."""
    try:
        return float(round(max(0.0, float(slip.get("manual_deduction") or 0))))
    except (TypeError, ValueError):
        return 0.0


def payroll_deduction_totals(payslips: list) -> dict:
    """H-02: agregasi `payslips[].deductions[]` per komponen (SATU definisi utk finalize, posting, bayar BPJS/PPh21).
    pph21 → type 'pph21'; bpjs → type 'bpjs_*'; kasbon → 'kasbon'; other → late/lwop/tak dikenal (mengurangi beban);
    manual → `payslip.manual_deduction` (penyesuaian manual, 2026-11-02)."""
    t = {"pph21": 0.0, "bpjs": 0.0, "kasbon": 0.0, "other": 0.0, "manual": 0.0, "by_type": {}}
    for s in payslips or []:
        for d in (s.get("deductions") or []):
            amt = float(d.get("amount") or 0)
            typ = (d.get("type") or "other").lower()
            t["by_type"][typ] = round(t["by_type"].get(typ, 0.0) + amt, 2)
            if typ == "pph21":
                t["pph21"] += amt
            elif typ.startswith("bpjs"):
                t["bpjs"] += amt
            elif typ == "kasbon":
                t["kasbon"] += amt
            else:
                t["other"] += amt
        t["manual"] += _slip_manual_deduction(s)
    for k in ("pph21", "bpjs", "kasbon", "other", "manual"):
        t[k] = round(t[k], 2)
    if t["manual"]:
        t["by_type"][MANUAL_DEDUCTION_KEY] = t["manual"]
    return t


def payroll_bpjs_breakdown(by_type: Optional[dict], employer_totals: Optional[dict], mapping: dict,
                           employer_journal: bool) -> dict:
    """2026-11-02 (K22): rincian hutang BPJS per LEMBAGA (murni, tanpa DB).

    kes = potongan type `bpjs_kesehatan`; tk = potongan `bpjs_*` lainnya (JHT, JP).
    Iuran perusahaan ({kes, tk} dari slip) hanya masuk bila `employer_journal` (saklar owner) menyala.
    Akun hutang: peran per lembaga, cadangan `credit_bpjs_payable` (perilaku lama 2-1500)."""
    by_type = by_type or {}
    kes_emp = sum(float(v or 0) for k, v in by_type.items() if k == "bpjs_kesehatan")
    tk_emp = sum(float(v or 0) for k, v in by_type.items() if str(k).startswith("bpjs") and k != "bpjs_kesehatan")
    er = employer_totals or {}
    legacy = mapping.get("credit_bpjs_payable")
    out = {"employer_journal": bool(employer_journal)}
    for agency, emp_amt, er_key, pay_role, exp_role in (
            ("kes", kes_emp, "kes", "credit_bpjs_kes_payable", "debit_bpjs_kes_employer_expense"),
            ("tk", tk_emp, "tk", "credit_bpjs_tk_payable", "debit_bpjs_tk_employer_expense")):
        out[agency] = {
            "employee": round(emp_amt, 2),
            "employer": round(float(er.get(er_key) or 0), 2) if employer_journal else 0.0,
            "payable_code": mapping.get(pay_role) or legacy,
            "expense_code": mapping.get(exp_role),
        }
    return out


async def post_payroll_run(db, run: dict, user: dict) -> dict:
    """Payroll finalize → JE (H-02: per komponen potongan).
    Dr Beban Gaji (gross − potongan late/LWOP) ; Cr Hutang Gaji (net + kasbon) ; Cr Hutang PPh21 ;
    Cr Hutang BPJS Kes / TK (per lembaga, 2026-11-02 K22) ;
    Cr Pendapatan Lain-Lain (potongan penyesuaian manual, 2026-11-02).
    Bila saklar owner "jurnal iuran perusahaan" menyala (run.bpjs_employer_journal):
      Dr 6-3200 Beban BPJS Kes perusahaan / Cr 2-1501 ; Dr 6-3300 Beban BPJS TK perusahaan / Cr 2-1502.
    Kasbon dikredit ke Hutang Gaji lalu dipindah ke piutang kasbon oleh modul kasbon (employee_loan_repayment_payroll).
    Idempotent via source_ref = payroll:{run_id}."""
    run_id = run.get("id")
    source_ref = f"payroll:{run_id}"
    existing = await _find_existing_je(db, "payroll_finalize", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}

    mapping = await get_mapping(db, "payroll_finalize")
    sal_expense = mapping.get("debit_salary_expense")
    sal_payable = mapping.get("credit_salary_payable")
    pph21_code = mapping.get("credit_tax_pph21")
    bpjs_code = mapping.get("credit_bpjs_payable")
    has_bpjs_roles = bool(bpjs_code or (mapping.get("credit_bpjs_kes_payable") and mapping.get("credit_bpjs_tk_payable")))
    if not sal_expense or not sal_payable or not pph21_code or not has_bpjs_roles:
        result = {"ok": False, "error": "Mapping 'payroll_finalize' belum lengkap (salary_expense/salary_payable/tax_pph21/bpjs_payable)."}
        await _save_source_posting_result(db, "rahaza_payroll_runs", run_id, result)
        return result

    total_gross = float(run.get("total_gross") or 0)
    total_net = float(run.get("total_net") or 0)
    total_deductions = float(run.get("total_deductions") or 0)
    by_type = run.get("deductions_by_type")
    if by_type is None:
        slips = await db.rahaza_payslips.find({"run_id": run_id}, {"_id": 0, "deductions": 1, "manual_deduction": 1}).to_list(2000)
        comp = payroll_deduction_totals(slips)
        by_type = comp["by_type"]
    else:
        comp = {"pph21": float(run.get("total_pph21") or 0), "bpjs": float(run.get("total_bpjs_employee") or 0),
                "kasbon": float(run.get("total_kasbon") or 0), "other": float(run.get("total_other_deductions") or 0)}
        if MANUAL_DEDUCTION_KEY in by_type:
            comp["manual"] = float(by_type.get(MANUAL_DEDUCTION_KEY) or 0)
        else:
            # 2026-11-02: header run lama (komponen disimpan sebelum potongan manual diagregasi) —
            # baca langsung dari slip agar run itu juga bisa diposting ulang.
            slips = await db.rahaza_payslips.find({"run_id": run_id}, {"_id": 0, "manual_deduction": 1}).to_list(2000)
            comp["manual"] = round(sum(_slip_manual_deduction(s) for s in slips), 2)
    pph21, bpjs, kasbon, other, manual = comp["pph21"], comp["bpjs"], comp["kasbon"], comp["other"], comp.get("manual", 0.0)
    if abs((pph21 + bpjs + kasbon + other + manual) - total_deductions) > 0.01 or abs((total_gross - total_deductions) - total_net) > 0.01:
        result = {"ok": False, "error": (f"Komponen potongan tidak konsisten: pph21 {pph21} + bpjs {bpjs} + kasbon {kasbon} + lain {other} "
                                         f"+ penyesuaian manual {manual} ≠ total_deductions {total_deductions}, "
                                         f"atau gross {total_gross} − potongan ≠ net {total_net}.")}
        await _save_source_posting_result(db, "rahaza_payroll_runs", run_id, result)
        return result
    other_ded_code = mapping.get("credit_other_deduction") or PAYROLL_OTHER_DEDUCTION_DEFAULT

    try:
        run_to = run.get("period_to") or str(today_wib())
        je_date = date.fromisoformat(str(run_to)[:10])
    except Exception:
        je_date = today_wib()
    memo = f"Payroll Run {run.get('run_number')} · {run.get('period_from')}–{run.get('period_to')}".strip()
    desc = f"Payroll {run.get('run_number')}"
    expense = round(total_gross - other, 2)
    lines = [{"account_code": sal_expense, "debit": expense, "credit": 0,
              "description": f"{desc} - Beban gaji (bruto − potongan keterlambatan/LWOP {other:,.0f})" if other else desc}]
    if total_net > 0:
        lines.append({"account_code": sal_payable, "debit": 0, "credit": total_net, "description": f"{desc} - Net"})
    if kasbon > 0:
        lines.append({"account_code": sal_payable, "debit": 0, "credit": kasbon, "description": f"{desc} - Potongan kasbon (dipindah ke piutang oleh modul kasbon)"})
    if pph21 > 0:
        lines.append({"account_code": pph21_code, "debit": 0, "credit": pph21, "description": f"{desc} - PPh21"})

    # 2026-11-02 (K22): BPJS karyawan dipisah per lembaga (2-1501 Kes / 2-1502 TK); bila rincian per tipe
    # tidak cocok dengan total (data lama), seluruh BPJS tetap ke akun cadangan lama.
    bk = payroll_bpjs_breakdown(by_type, run.get("bpjs_employer_totals"), mapping, bool(run.get("bpjs_employer_journal")))
    if bpjs > 0:
        split_ok = abs((bk["kes"]["employee"] + bk["tk"]["employee"]) - bpjs) <= 0.01
        if split_ok and bk["kes"]["payable_code"] and bk["tk"]["payable_code"]:
            for agency, label in (("kes", "BPJS Kesehatan karyawan"), ("tk", "BPJS Ketenagakerjaan karyawan")):
                if bk[agency]["employee"] > 0:
                    lines.append({"account_code": bk[agency]["payable_code"], "debit": 0,
                                  "credit": bk[agency]["employee"], "description": f"{desc} - {label}"})
        else:
            fallback = bpjs_code or bk["kes"]["payable_code"]
            lines.append({"account_code": fallback, "debit": 0, "credit": bpjs, "description": f"{desc} - BPJS karyawan"})
            bk["kes"].update(employee=bpjs, payable_code=fallback)
            bk["tk"]["employee"] = 0.0
    if manual > 0:
        # 2026-11-02: beban gaji tetap BRUTO; potongan manual = uang yang ditahan perusahaan dari
        # karyawan (denda/ganti rugi) → Cr Pendapatan Lain-Lain (atau peran credit_other_deduction).
        lines.append({"account_code": other_ded_code, "debit": 0, "credit": manual,
                      "description": f"{desc} - Potongan penyesuaian manual"})

    # 2026-11-02 (K22): iuran BPJS PERUSAHAAN — hanya bila saklar owner menyala saat finalisasi.
    if bk["employer_journal"]:
        for agency, label in (("kes", "Iuran BPJS Kesehatan perusahaan"), ("tk", "Iuran BPJS Ketenagakerjaan perusahaan")):
            amt = bk[agency]["employer"]
            if amt <= 0:
                continue
            if not bk[agency]["expense_code"] or not bk[agency]["payable_code"]:
                role = "debit_bpjs_kes_employer_expense" if agency == "kes" else "debit_bpjs_tk_employer_expense"
                result = {"ok": False, "error": (f"Jurnal iuran BPJS perusahaan menyala tetapi peran "
                                                 f"payroll_finalize.{role} belum diisi di Profil Posting.")}
                await _save_source_posting_result(db, "rahaza_payroll_runs", run_id, result)
                return result
            lines.append({"account_code": bk[agency]["expense_code"], "debit": amt, "credit": 0, "description": f"{desc} - {label}"})
            lines.append({"account_code": bk[agency]["payable_code"], "debit": 0, "credit": amt, "description": f"{desc} - {label}"})

    result = await _create_posted_je(db, je_date, memo, "payroll_finalize", source_ref, lines, user)
    await _save_source_posting_result(db, "rahaza_payroll_runs", run_id, result)
    if result.get("ok"):
        # Rincian per lembaga disimpan di run → dipakai tombol Bayar BPJS (akun & nilai yang SAMA dgn jurnal).
        await db.rahaza_payroll_runs.update_one({"id": run_id}, {"$set": {"bpjs_breakdown": bk}})
    return result


async def reverse_journal_entry(db, je: dict, user: dict, reason: str, *, source_module: str = "payroll_cancel") -> dict:
    """2026-11-02 (K34): JURNAL PEMBALIK (bukan void) untuk satu JE: debit ↔ kredit ditukar.

    Tanggal = tanggal JE asli bila periodenya masih terbuka (laporan periode itu bersih kembali,
    run pengganti bisa diposting di periode yang sama); bila periode asli sudah ditutup → hari ini (WIB).
    Idempoten per JE asli (source_ref `reverse:{je_id}`); JE asli diberi tanda `reversed_by_*`."""
    ref = f"reverse:{je['id']}"
    existing = await _find_existing_je(db, source_module, ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing.get("je_number"), "already_reversed": True,
                "original": je.get("je_number")}
    try:
        d = date.fromisoformat(str(je.get("date"))[:10])
    except ValueError:
        d = None
    je_entity = ent_mod.entity_of_value(je.get("entity"))   # Tahap 8: pembalik di buku CV yang sama
    if d is None or await _period_is_closed(db, d, je_entity):
        d = today_wib()
    lines = [{"account_code": ln.get("account_code"), "debit": float(ln.get("credit") or 0),
              "credit": float(ln.get("debit") or 0), "cost_center_id": ln.get("cost_center_id"),
              "description": f"Pembalik {je.get('je_number')}: {ln.get('description') or ''}".strip()}
             for ln in (je.get("lines") or [])]
    memo = f"PEMBALIK {je.get('je_number')} — {reason}".strip()
    res = await _create_posted_je(db, d, memo, source_module, ref, lines, user, entity=je_entity)
    if res.get("ok"):
        await db.rahaza_journal_entries.update_one({"id": je["id"]}, {"$set": {
            "reversed_by_je_id": res["je_id"], "reversed_by_je_number": res["je_number"],
            "reversed_at": _now(), "reverse_reason": reason, "updated_at": _now()}})
    return {**res, "original": je.get("je_number"), "date": d.isoformat()}


async def payroll_run_journals(db, run_id: str) -> list:
    """Semua JE aktif milik satu run: jurnal finalisasi + jurnal potongan kasbon run itu."""
    import re as _re
    return await db.rahaza_journal_entries.find({"status": {"$ne": "voided"}, "$or": [
        {"source_module": "payroll_finalize", "source_ref": f"payroll:{run_id}"},
        {"source_module": "employee_loan_repayment_payroll",
         "source_ref": {"$regex": f"^kasbon-payroll-.+-{_re.escape(run_id)}$"}},
    ]}, {"_id": 0}).to_list(500)


async def post_payroll_payment(db, run: dict, payment_date: str, bank_code: str, user: dict) -> dict:
    """
    Pembayaran gaji → JE.
    Dr 2-1200 Hutang Gaji & Upah [total_net]
    Cr [bank_code]               [total_net]
    Idempotent via source_ref = payrollpay:{run_id}.
    """
    run_id     = run.get("id")
    source_ref = f"payrollpay:{run_id}"
    existing   = await _find_existing_je(db, "payroll_payment", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}

    # CoA: hutang gaji (bisa override dari mapping)
    mapping      = await get_mapping(db, "payroll_payment")
    payable_code = mapping.get("debit_salary_payable")
    if not bank_code:
        bank_code = mapping.get("credit_bank_default")
    if not payable_code or not bank_code:
        return {"ok": False, "error": "Mapping 'payroll_payment' belum lengkap (debit_salary_payable/credit_bank_default)."}

    total_net = float(run.get("total_net") or 0)
    if total_net <= 0:
        return {"ok": False, "error": "Total net = 0, tidak ada yang perlu dibayar."}

    try:
        je_date = date.fromisoformat((payment_date or str(today_wib()))[:10])
    except Exception:
        je_date = today_wib()

    memo = (
        f"Pembayaran Gaji {run.get('run_number')} · "
        f"{run.get('period_from')}–{run.get('period_to')}"
    ).strip()
    desc = f"Bayar Gaji {run.get('run_number')}"
    lines = [
        {"account_code": payable_code, "debit": total_net, "credit": 0,         "description": desc},
        {"account_code": bank_code,    "debit": 0,         "credit": total_net,  "description": desc},
    ]
    result = await _create_posted_je(db, je_date, memo, "payroll_payment", source_ref, lines, user)
    # Simpan payment result pada run — pakai field berbeda agar tidak timpa gl_je dari finalize
    if result.get("ok"):
        await db.rahaza_payroll_runs.update_one(
            {"id": run_id},
            {"$set": {
                "payment_gl_je_id":     result["je_id"],
                "payment_gl_je_number": result["je_number"],
                "payment_error":        None,
                "updated_at":           _now(),
            }}
        )
    else:
        await db.rahaza_payroll_runs.update_one(
            {"id": run_id},
            {"$set": {"payment_error": result.get("error"), "updated_at": _now()}}
        )
    return result


async def void_payroll_payment(db, run_id: str, user: dict, reason: str = "") -> dict:
    """Void jurnal pembayaran gaji (untuk koreksi). Tidak membatalkan finalize JE."""
    source_ref = f"payrollpay:{run_id}"
    result = await _void_je_by_source(db, "payroll_payment", source_ref, user, reason)
    if result.get("ok"):
        await db.rahaza_payroll_runs.update_one(
            {"id": run_id},
            {"$set": {
                "payment_status":       "void",
                "payment_gl_je_id":     None,
                "payment_gl_je_number": None,
                "updated_at":           _now(),
            }}
        )
    return result


# ───────────────── AKUN PERSEDIAAN PER JENIS BARANG (2026-11-02, K13 + owner No.26a) ─────────────
# Dulu semua penerimaan/pemakaian/penyesuaian/scrap memakai SATU peran (1-1401) apa pun barangnya,
# sehingga aksesoris (K13 → 1-1402) dan barang jadi (WAC, 1-1404) bercampur di Persediaan Bahan Baku.
# Jenis barang dari taksonomi SSOT `core.material_fields.category_of` (bahan · aksesoris · fg); kode
# akunnya peran Profil Posting (bawaan: 1-1401 · 1-1402 · 1-1404). Lawan akun tidak berubah
# (5-1950 selisih / 6-4300 scrap / WIP / GRNI). Peran kosong ⇒ posting DITOLAK dengan pesan jelas
# (tidak ada kode akun cadangan di mesin posting). Jenis tanpa peran khusus memakai peran bahan.
INVENTORY_ROLE_BY_KIND = {
    "inventory_receive": {"bahan": "debit_inventory_rm", "aksesoris": "debit_inventory_accessory"},
    "inventory_issue":   {"bahan": "credit_inventory_rm", "aksesoris": "credit_inventory_accessory"},
    "inventory_adjust":  {"bahan": "inventory_rm", "aksesoris": "inventory_accessory", "fg": "inventory_fg"},
    "inventory_scrap":   {"bahan": "credit_inventory_rm", "aksesoris": "credit_inventory_accessory",
                          "fg": "credit_inventory_fg"},
    # 2026-11-02 (K11): Retur Pembelian & Nota Debit — persediaan bahan / aksesoris (debit atau kredit)
    "purchase_return":   {"bahan": "inventory_rm", "aksesoris": "inventory_accessory"},
}
# 2026-11-02 (K11): peran akun non-persediaan Retur Pembelian & Nota Debit (profil `purchase_return`).
# Kunci = peran logis di `core.purchase_returns.plan_*`; nilai = peran profil. Dibaca coa_bindings.
PURCHASE_RETURN_ROLES = {
    "purchase_return": {"klaim": "supplier_claim", "grni": "grni", "hutang": "ap",
                        "selisih_harga": "price_variance", "scrap": "scrap_expense"},
}
INVENTORY_KIND_LABELS = {"bahan": "bahan baku", "aksesoris": "aksesoris", "fg": "barang jadi"}


def inventory_kind(material: Optional[dict]) -> str:
    """'bahan' | 'aksesoris' | 'fg' dari master/baris material (`type` / `material_type`)."""
    from core.material_fields import category_of
    m = material or {}
    return category_of(m.get("type") or m.get("material_type"))


def inventory_role(event_type: str, kind: str) -> str:
    roles = INVENTORY_ROLE_BY_KIND[event_type]
    return roles.get(kind) or roles["bahan"]


def inventory_account(mapping: dict, event_type: str, kind: str) -> tuple:
    """(kode akun persediaan | '', pesan galat) untuk satu jenis barang dari peta profil `event_type`."""
    role = inventory_role(event_type, kind)
    code = (str(mapping.get(role) or "")).strip()
    if code:
        return code, ""
    return "", (f"Mapping '{event_type}.{role}' (akun persediaan "
                f"{INVENTORY_KIND_LABELS.get(kind, kind)}) belum diisi — lengkapi di Profil Posting.")


async def post_inventory_receive(db, movement: dict, user: dict) -> dict:
    """Material receive → Dr Inventory (per jenis: bahan 1-1401 · aksesoris 1-1402) / Cr AP clearing."""
    mv_id = movement.get("id")
    source_ref = f"mvrcv:{mv_id}"
    existing = await _find_existing_je(db, "inventory_receive", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}

    mapping = await get_mapping(db, "inventory_receive")
    mat_id = movement.get("material_id")
    mat = await db.rahaza_materials.find_one({"id": mat_id}, {"_id": 0}) if mat_id else None
    inv_code, inv_err = inventory_account(mapping, "inventory_receive",
                                          inventory_kind(mat or movement.get("material")))
    ap_code = mapping.get("credit_ap_clearing")
    if movement.get("lawan_jurnal") == "penyesuaian":
        # 13 Des 2026 (Pengadaan Fase 4): barang masuk tanpa penerimaan PO (Stok / Aksesoris) → lawan = penyesuaian
        # persediaan, BUKAN Hutang belum ditagih (tidak ada tagihan dari penerimaan yang membersihkannya).
        ap_code = (await get_mapping(db, "inventory_adjust")).get("adjustment_expense")
        if not ap_code:
            result = {"ok": False, "error": "Mapping 'inventory_adjust.adjustment_expense' (akun penyesuaian "
                                            "persediaan) belum diisi — lengkapi di Profil Posting."}
            await _save_source_posting_result(db, "rahaza_material_movements", mv_id, result)
            return result
    if not inv_code or not ap_code:
        result = {"ok": False, "error": inv_err or "Mapping 'inventory_receive' belum lengkap."}
        await _save_source_posting_result(db, "rahaza_material_movements", mv_id, result)
        return result

    qty = float(movement.get("qty") or 0)
    unit_cost = float(movement.get("unit_cost") or 0)
    if unit_cost <= 0:
        # try enrich from material master
        unit_cost = float((mat or {}).get("unit_cost") or 0)
    amount = qty * unit_cost
    if amount <= 0:
        result = {"ok": False, "error": f"Amount {amount} <= 0 (qty × unit_cost). Set unit_cost di material master."}
        await _save_source_posting_result(db, "rahaza_material_movements", mv_id, result)
        return result

    try:  # tanggal kalender WIB dari stempel UTC (buku = bulan kalender WIB), bukan hari UTC
        # 30 Nov 2026 (B6a): mutasi GR membawa tanggal terima asli (`tanggal_transaksi`) — itu yang dipakai
        je_date = date.fromisoformat(wib_date_of(movement.get("tanggal_transaksi") or movement.get("timestamp")
                                                 or movement.get("created_at")) or wib_date_str())
    except Exception:
        je_date = today_wib()
    memo = f"Material Receive · {movement.get('material_name') or movement.get('material_id')}"
    desc = memo
    lines = [
        {"account_code": inv_code, "debit": amount, "credit": 0, "description": desc},
        {"account_code": ap_code, "debit": 0, "credit": amount, "description": desc},
    ]
    result = await _create_posted_je(db, je_date, memo, "inventory_receive", source_ref, lines, user)
    await _save_source_posting_result(db, "rahaza_material_movements", mv_id, result)
    return result


async def post_jasa_diterima(db, gr: dict, user: dict) -> dict:
    """13 Des 2026 (Pengadaan Fase 4): jasa dari PO selesai → Dr akun biaya per baris / Cr Hutang belum ditagih
    (lawan yang sama dengan barang masuk). Tagihan dari penerimaan lalu Dr GRNI / Cr Hutang usaha."""
    source_ref = f"jasa:{gr.get('id')}"
    existing = await _find_existing_je(db, "inventory_receive", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}
    grni = (await get_mapping(db, "inventory_receive")).get("credit_ap_clearing")
    default = (await get_mapping(db, "ap_invoice")).get("debit_expense_default")
    nomor = gr.get("receipt_number") or ""
    lines, total = [], 0.0
    for li in gr.get("items") or []:
        amt = round(float(li.get("received_qty") or 0) * float(li.get("unit_cost") or 0), 2)
        if amt <= 0:
            continue
        code = li.get("akun_biaya") or default
        if not code:
            return {"ok": False, "error": "Akun biaya jasa belum dipilih dan 'ap_invoice.debit_expense_default' kosong."}
        lines.append({"account_code": code, "debit": amt, "credit": 0,
                      "description": f"Jasa {nomor} · {li.get('material_name') or ''}"})
        total = round(total + amt, 2)
    if not grni:
        return {"ok": False, "error": "Mapping 'inventory_receive.credit_ap_clearing' belum diisi."}
    if total <= 0:
        return {"ok": True, "skipped": True, "reason": "nilai 0"}
    lines.append({"account_code": grni, "debit": 0, "credit": total, "description": f"Jasa {nomor} · PO {gr.get('po_number') or ''}"})
    try:
        je_date = date.fromisoformat(wib_date_of(gr.get("tanggal_transaksi") or gr.get("received_at")) or wib_date_str())
    except Exception:
        je_date = today_wib()
    return await _create_posted_je(db, je_date, f"Jasa selesai {nomor} · {gr.get('supplier_name') or ''}",
                                   "inventory_receive", source_ref, lines, user)


async def _ic_mirror_missing(db, da_je: dict, source_ref: str) -> bool:
    """Tahap 8 fase 2: jurnal DA nota aksesoris antar CV sudah ada tetapi pasangannya di CV Sukma belum (mis. periode
    Sukma tertutup saat itu) → posting ulang hanya melengkapi pasangan (core.intercompany idempoten)."""
    if not (da_je or {}).get("intercompany"):
        return False
    from core.intercompany import SRC_ACCESSORY_AP
    return not await _find_existing_je(db, SRC_ACCESSORY_AP, f"icacc:{source_ref}", entity=ent_mod.SMU)


async def post_inventory_issue(db, mi: dict, user: dict) -> dict:
    """Material Issue confirmed → Dr WIP / Cr Persediaan per jenis (bahan 1-1401 · aksesoris 1-1402).

    2026-11-02 (K14/P-7): MI pesanan MAKLON (`mi.cost_target == 'maklon'`, hanya aksesoris milik DA)
    didebit ke biaya proyek maklon (`inventory_issue.debit_maklon_material`), bukan WIP — barang
    jadi maklon di luar neraca DA, jadi WIP-nya tidak akan pernah dipindah ke 1-1404."""
    mi_id = mi.get("id")
    source_ref = f"mi:{mi_id}"
    existing = await _find_existing_je(db, "inventory_issue", source_ref, entity=DA)
    if existing and not await _ic_mirror_missing(db, existing, source_ref):
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}

    mapping = await get_mapping(db, "inventory_issue")
    maklon = mi.get("cost_target") == "maklon"
    debit_role = "debit_maklon_material" if maklon else "debit_wip"
    wip_code = mapping.get(debit_role)
    if not wip_code or not mapping.get("credit_inventory_rm"):
        result = {"ok": False, "error": (f"Mapping 'inventory_issue.{debit_role}' belum diisi — lengkapi di "
                                         "Profil Posting." if not wip_code else
                                         "Mapping 'inventory_issue' belum lengkap.")}
        await _save_source_posting_result(db, "rahaza_material_issues", mi_id, result)
        return result

    # compute total amount from items × material unit_cost (batch fetch materials)
    items_mi = mi.get("items") or []
    mat_ids_posting = [it.get("material_id") for it in items_mi if it.get("material_id")]
    mat_cost_map, mat_kind = {}, {}
    aux_ids: set = set()
    from core import hpp_aktual  # Tahap 9 (keputusan No. 5): bahan pembantu → beban 5-3400, bukan WIP
    aux_keys = await hpp_aktual.aux_category_keys(db) if (mat_ids_posting and not maklon) else set()
    if mat_ids_posting:
        async for m in db.rahaza_materials.find(
            {"id": {"$in": mat_ids_posting}},
            {"_id": 0, "id": 1, "unit_cost": 1, "type": 1, "category": 1, "category_id": 1, "category_name": 1}
        ):
            mat_cost_map[m["id"]] = float(m.get("unit_cost") or 0)
            mat_kind[m["id"]] = inventory_kind(m)
            if hpp_aktual.material_is_aux(m, aux_keys):
                aux_ids.add(m["id"])
    aux_code = mapping.get("debit_production_supplies") if aux_ids else None
    if aux_ids and not aux_code:
        result = {"ok": False, "error": "Mapping 'inventory_issue.debit_production_supplies' (bahan pembantu "
                                        "produksi) belum diisi — lengkapi di Profil Posting."}
        await _save_source_posting_result(db, "rahaza_material_issues", mi_id, result)
        return result
    aux_total = 0.0
    total = 0.0
    applied = []
    credit_by_code: dict = {}
    for it in items_mi:
        qty = float(it.get("qty_issued") or it.get("qty_required") or 0)
        if qty <= 0:
            continue
        # B-12: nilai bahan = biaya saat transaksi; disimpan `unit_cost_applied` agar posting ulang tidak
        # memakai harga master yang sudah bergeser
        unit_cost = float(it.get("unit_cost_applied") or 0) or mat_cost_map.get(it.get("material_id"), 0.0)
        applied.append((it.get("material_id"), unit_cost))
        total += qty * unit_cost
        if it.get("material_id") in aux_ids:
            aux_total += qty * unit_cost
        inv_code, inv_err = inventory_account(mapping, "inventory_issue",
                                              mat_kind.get(it.get("material_id"), "bahan"))
        if not inv_code:
            result = {"ok": False, "error": inv_err}
            await _save_source_posting_result(db, "rahaza_material_issues", mi_id, result)
            return result
        credit_by_code[inv_code] = credit_by_code.get(inv_code, 0.0) + qty * unit_cost
    if total <= 0:
        result = {"ok": False, "error": "Total issue cost = 0 (materials tanpa unit_cost)."}
        await _save_source_posting_result(db, "rahaza_material_issues", mi_id, result)
        return result
    if any(not it.get("unit_cost_applied") for it in items_mi if it.get("material_id")):
        cost_by_mat = dict(applied)
        await db.rahaza_material_issues.update_one({"id": mi_id}, {"$set": {
            "items": [{**it, "unit_cost_applied": cost_by_mat.get(it.get("material_id"), it.get("unit_cost_applied"))} for it in items_mi]}})

    try:
        # 30 Nov 2026 (B6a): kiriman ke CMT membawa tanggal transaksi asli (tanggal kirim) — jurnal bahan ikut tanggal itu
        je_date = date.fromisoformat(wib_date_of(mi.get("tanggal_transaksi") or mi.get("issued_at")
                                                 or mi.get("created_at")) or wib_date_str())
    except Exception:
        je_date = today_wib()
    if maklon:
        memo = (f"Material Issue {mi.get('mi_number')} → aksesoris DA pesanan maklon "
                f"{mi.get('po_number_snapshot') or '-'}")
    else:
        memo = f"Material Issue {mi.get('mi_number')} → WO {mi.get('work_order_id') or '-'}"
    # Σ kredit per akun dibulatkan; selisih pembulatan ditempel ke baris kredit terbesar supaya D = K
    credits = {c: round(v, 2) for c, v in credit_by_code.items() if round(v, 2) > 0}
    total = round(total, 2)
    if credits:
        big = max(credits, key=credits.get)
        credits[big] = round(credits[big] + total - sum(credits.values()), 2)
    if maklon:
        # Tahap 8 fase 2 (keputusan owner K5): bahan/aksesoris DA untuk PO MAKLON = DA MENJUAL ke CV Sukma seharga
        # HPP (+ margin setelan, bawaan 0%). Buku DA: Dr piutang CV Sukma / Cr persediaan [/ Cr 4-9300 margin];
        # buku Sukma: Dr biaya bahan maklon / Cr hutang ke CV DA — plus nota di dua buku (core.intercompany).
        from core import intercompany as ic
        mats_desc = [{"material_id": it.get("material_id"), "qty": float(it.get("qty_issued") or it.get("qty_required") or 0),
                      "unit_cost": dict(applied).get(it.get("material_id"), 0.0)} for it in items_mi if it.get("material_id")]
        result = await ic.post_accessory_sale(
            db, source_ref=source_ref, je_date=je_date, credits=credits, memo=memo, user=user,
            po_id=mi.get("production_po_id"), po_number=mi.get("po_number_snapshot") or "", lines_desc=mats_desc,
            cost_debit_code=wip_code)
        await _save_source_posting_result(db, "rahaza_material_issues", mi_id, result)
        return result
    aux_total = round(aux_total, 2)
    lines = []
    if total - aux_total > 0:
        lines.append({"account_code": wip_code, "debit": round(total - aux_total, 2), "credit": 0, "description": memo})
    if aux_total > 0:
        lines.append({"account_code": aux_code, "debit": aux_total, "credit": 0,
                      "description": f"{memo} — bahan pembantu produksi (tidak masuk HPP)"})
    lines += [{"account_code": c, "debit": 0, "credit": v, "description": memo} for c, v in credits.items()]
    result = await _create_posted_je(db, je_date, memo, "inventory_issue", source_ref, lines, user, entity=DA)
    await _save_source_posting_result(db, "rahaza_material_issues", mi_id, result)
    return result


async def post_accessory_issue(db, mv: dict, user: dict) -> dict:
    """FASE 8 — Pengeluaran AKSESORIS bernilai → Dr WIP / Cr Persediaan.

    Kenapa fungsi terpisah dari `post_inventory_issue`: pengeluaran aksesoris tidak
    lewat dokumen Material Issue (`rahaza_material_issues`) — ia satu baris mutasi
    kartu stok (`rahaza_material_movements`). Mapping akun & pembuat JE-nya SAMA
    (`inventory_issue`) supaya beban pemakaian aksesoris masuk akun yang sama dgn
    pemakaian bahan. Idempoten lewat `source_ref = accmv:<movement_id>`.

    `mv` wajib memuat: id, material_id, qty (positif = jumlah keluar), material_name,
    unit_cost (opsional; bila kosong diambil dari master material).
    """
    mv_id = mv.get("id")
    source_ref = f"accmv:{mv_id}"
    existing = await _find_existing_je(db, "inventory_issue", source_ref, entity=DA)
    if existing and not await _ic_mirror_missing(db, existing, source_ref):
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"],
                "already_posted": True}

    mapping = await get_mapping(db, "inventory_issue")
    # 2026-11-06 (Tahap 2): akun debit mengikuti TUJUAN BIAYA baris kartu stok (divisi pemohon / jenis
    # PO / sampel R&D) lewat peran profil `inventory_issue` — tabel peran di core.accessory_issue.
    # Baris lama tanpa `cost_target` tetap WIP (perilaku sebelumnya).
    from core.accessory_issue import COST_TARGET_LABELS, COST_WIP, debit_role
    target = mv.get("cost_target") or COST_WIP
    role = debit_role(target)
    wip_code = mapping.get(role)
    mat = await db.rahaza_materials.find_one({"id": mv.get("material_id")}, {"_id": 0}) \
        if mv.get("material_id") else None
    # 2026-11-02 (K13): pemakaian aksesoris mengkredit Persediaan Aksesoris (1-1402), bukan 1-1401
    inv_code, inv_err = inventory_account(mapping, "inventory_issue",
                                          inventory_kind(mat or mv.get("material") or {"type": "accessory"}))
    if not wip_code or not inv_code:
        result = {"ok": False, "error": inv_err or (
            f"Mapping 'inventory_issue.{role}' ({COST_TARGET_LABELS.get(target, target)}) belum diisi — "
            "lengkapi di Profil Posting.")}
        await _save_source_posting_result(db, "rahaza_material_movements", mv_id, result)
        return result

    qty = abs(float(mv.get("qty") or 0))
    unit_cost = float(mv.get("unit_cost") or 0)
    if unit_cost <= 0:
        unit_cost = float((mat or {}).get("unit_cost") or 0)
    total = round(qty * unit_cost, 2)
    if total <= 0:
        result = {"ok": False,
                  "error": "Nilai pengeluaran = 0 (harga satuan aksesoris belum diisi di master)."}
        await _save_source_posting_result(db, "rahaza_material_movements", mv_id, result)
        return result

    try:
        je_date = date.fromisoformat(wib_date_of(mv.get("created_at")) or wib_date_str())
    except Exception:
        je_date = today_wib()
    memo = f"Pemakaian Aksesoris · {mv.get('material_name') or mv.get('material_id')} · {qty}"
    # 2026-11-06 (Tahap 2): jejak tujuan biaya di memo (PO / divisi)
    if mv.get("po_number"):
        memo += f" · PO {mv['po_number']}"
    elif mv.get("divisi"):
        memo += f" · {mv['divisi']}"
    if target == "maklon":
        # Tahap 8 fase 2 (K5): aksesoris DA untuk PO maklon = nota aksesoris antar CV (lihat post_inventory_issue).
        from core import intercompany as ic
        result = await ic.post_accessory_sale(
            db, source_ref=source_ref, je_date=je_date, credits={inv_code: total}, memo=memo, user=user,
            po_id=mv.get("po_id"), po_number=mv.get("po_number") or "",
            lines_desc=[{"material_id": mv.get("material_id"), "name": mv.get("material_name"), "qty": qty,
                         "unit_cost": unit_cost}], cost_debit_code=wip_code)
        if result.get("ok"):
            result["amount"] = total
        await _save_source_posting_result(db, "rahaza_material_movements", mv_id, result)
        return result
    lines = [
        {"account_code": wip_code, "debit": total, "credit": 0, "description": memo},
        {"account_code": inv_code, "debit": 0, "credit": total, "description": memo},
    ]
    result = await _create_posted_je(db, je_date, memo, "inventory_issue", source_ref, lines, user, entity=DA)
    result["amount"] = total
    await _save_source_posting_result(db, "rahaza_material_movements", mv_id, result)
    return result


async def post_inventory_adjust(db, movement: dict, user: dict) -> dict:
    """Material adjust (+ or -) → Dr/Cr Inventory vs Adjustment Expense.
    Phase 11C: If adjustment_reason='scrap', use Scrap Expense account instead.

    2026-11-02 (K13 + owner No.26a): akun persediaan mengikuti JENIS barang (bahan 1-1401 · aksesoris
    1-1402 · barang jadi 1-1404, peran profil `inventory_adjust` / `inventory_scrap`); lawannya tetap
    5-1950 (selisih) / 6-4300 (scrap). Barang jadi dinilai WAC saat itu (`fcl.wac_state`).
    """
    mv_id = movement.get("id")
    source_ref = f"mvadj:{mv_id}"
    existing = await _find_existing_je(db, "inventory_adjust", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}

    # Phase 11C: Check if this is scrap adjustment
    adjustment_reason = movement.get("adjustment_reason", "").lower()
    is_scrap = adjustment_reason in ["scrap", "waste", "reject", "rusak"]

    qty = float(movement.get("qty") or 0)
    mat_id = movement.get("material_id")
    mat = await db.rahaza_materials.find_one({"id": mat_id}, {"_id": 0}) if mat_id else None
    kind = inventory_kind(mat or movement.get("material"))
    event = "inventory_scrap" if is_scrap else "inventory_adjust"
    mapping = await get_mapping(db, event)
    inv_code, inv_err = inventory_account(mapping, event, kind)
    adj_code = mapping.get("debit_scrap_expense") if is_scrap else mapping.get("adjustment_expense")

    # 18 Nov 2026 — TAMBAH QTY "Stok lama belum tercatat": lawannya ekuitas saldo awal (sama dengan layar Saldo
    # Awal & opname stok awal, `core.opening_balance.retained_earnings_code`), bukan 5-1950.
    src = str(movement.get("adjust_source") or "")
    if src == "stok_lama" and not is_scrap:
        from core.opening_balance import retained_earnings_code
        adj_code = await retained_earnings_code(db)
        if not adj_code:
            inv_err = inv_err or ("Akun ekuitas saldo awal belum diisi — lengkapi di Profil Posting "
                                  "(subledger_opening_balance.credit_retained_earnings_balancing).")

    if not inv_code or not adj_code:
        result = {"ok": False, "error": inv_err or f"Mapping '{event}' belum lengkap."}
        await _save_source_posting_result(db, "rahaza_material_movements", mv_id, result)
        return result

    if float(movement.get("adjust_unit_cost") or 0) > 0:
        # nilai per pcs tambah qty (isian staf / HPP rata-rata SEBELUM barang masuk) — bukan WAC sesudahnya
        unit_cost = float(movement["adjust_unit_cost"])
    elif kind == "fg" and mat_id:
        # WAC FG (SSOT core.fg_cost_layers) — diinisialisasi dari lapisan bila belum pernah dinilai
        from core import fg_cost_layers as fcl
        unit_cost = float((await fcl.wac_state(db, mat_id, actor=user))["unit_cost"] or 0)
    else:
        unit_cost = float((mat or {}).get("unit_cost") or 0)
    amount = abs(qty) * unit_cost
    if amount <= 0:
        result = {"ok": False, "error": "Amount adjust = 0 (set unit_cost material)."}
        await _save_source_posting_result(db, "rahaza_material_movements", mv_id, result)
        return result

    try:
        je_date = date.fromisoformat(wib_date_of(movement.get("timestamp") or movement.get("created_at")) or wib_date_str())
    except Exception:
        je_date = today_wib()
    
    # Phase 11C: Enhanced memo for scrap
    if is_scrap:
        memo = f"Material Scrap · {movement.get('material_name') or mat_id} · {abs(qty)} (Reason: {adjustment_reason})"
    else:
        memo = f"Stock Adjust · {movement.get('material_name') or mat_id} · {qty}"
    if movement.get("adjust_source_label") and not is_scrap:
        memo = (f"Tambah qty ({movement['adjust_source_label']}) · "
                f"{movement.get('material_code') or movement.get('material_name') or mat_id} · {qty}")

    # If qty > 0 → increase stock (Dr Inventory / Cr Adjustment). If qty < 0 → decrease (Dr Adjustment / Cr Inventory).
    # For scrap: always qty < 0 (decrease), so Dr Scrap Expense / Cr Inventory
    if qty > 0:
        lines = [
            {"account_code": inv_code, "debit": amount, "credit": 0, "description": memo},
            {"account_code": adj_code, "debit": 0, "credit": amount, "description": memo},
        ]
    else:
        lines = [
            {"account_code": adj_code, "debit": amount, "credit": 0, "description": memo},
            {"account_code": inv_code, "debit": 0, "credit": amount, "description": memo},
        ]
    
    event_type = "inventory_scrap" if is_scrap else "inventory_adjust"
    result = await _create_posted_je(db, je_date, memo, event_type, source_ref, lines, user)
    await _save_source_posting_result(db, "rahaza_material_movements", mv_id, result)
    return result


def _je_date_of(value) -> date:
    """Tanggal jurnal = tanggal kalender WIB dari stempel tersimpan (UTC). 30 Nov 2026: dulu hari UTC — kejadian
    00:00–06:59 WIB tgl 1 masuk bulan LALU. Tanggal isian 'YYYY-MM-DD' tetap apa adanya (`wib_date_of`)."""
    try:
        return date.fromisoformat(wib_date_of(value) or wib_date_str())
    except Exception:
        return today_wib()


async def post_inventory_revaluation(db, reval: dict, user: dict) -> dict:
    """2026-11-02 (K12): Set HPP = REVALUASI persediaan bernilai audit.

    Selisih nilai stok = qty bernilai × (HPP baru − HPP lama). Naik ⇒ Dr Persediaan (per jenis:
    bahan 1-1401 · aksesoris 1-1402 · FG 1-1404) / Cr Selisih Persediaan (5-1950); turun ⇒ sebaliknya.
    Akun memakai profil `inventory_adjust` (peran yang sama dengan opname/penyesuaian — tidak ada
    profil kembar). Idempoten lewat `source_ref = reval:<id>`."""
    rid = reval.get("id")
    source_ref = f"reval:{rid}"
    existing = await _find_existing_je(db, "inventory_revaluation", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}
    mapping = await get_mapping(db, "inventory_adjust")
    inv_code, inv_err = inventory_account(mapping, "inventory_adjust", reval.get("kind") or "bahan")
    adj_code = mapping.get("adjustment_expense")
    if not inv_code or not adj_code:
        return {"ok": False, "error": inv_err or "Mapping 'inventory_adjust.adjustment_expense' belum diisi."}
    amount = round(float(reval.get("delta_value") or 0), 2)
    if abs(amount) < 0.005:
        return {"ok": True, "skipped": True, "reason": "selisih nilai 0 — tidak ada jurnal"}
    memo = (f"Revaluasi HPP {reval.get('material_code') or reval.get('material_id')} · "
            f"{reval.get('qty'):g} × ({reval.get('new_unit_cost'):g} − {reval.get('old_unit_cost'):g}) · "
            f"{reval.get('reason') or ''}").strip()
    a = abs(amount)
    if amount > 0:
        lines = [{"account_code": inv_code, "debit": a, "credit": 0, "description": memo},
                 {"account_code": adj_code, "debit": 0, "credit": a, "description": memo}]
    else:
        lines = [{"account_code": adj_code, "debit": a, "credit": 0, "description": memo},
                 {"account_code": inv_code, "debit": 0, "credit": a, "description": memo}]
    return await _create_posted_je(db, _je_date_of(reval.get("created_at")), memo, "inventory_revaluation",
                                   source_ref, lines, user)


async def post_material_return(db, ret: dict, lines_in: list, user: dict) -> dict:
    """2026-11-02 (K10): Retur Material dari produksi/CMT kembali ke gudang = BALIKAN Material Issue.

    Dr Persediaan per jenis (bahan 1-1401 · aksesoris 1-1402) / Cr WIP 1-1403 — atau Cr biaya proyek
    maklon bila MI-nya maklon (`cost_target='maklon'`) — sebesar qty × HPP SAAT KELUAR
    (`unit_cost_applied` baris MI), bukan HPP hari ini. Akun = profil `inventory_issue` (peran yang
    sama dengan jurnal keluarnya). `lines_in`: [{material_id, qty, unit_cost, kind, cost_target,
    credit_account?}] — 2026-11-06 (Tahap 1): `credit_account` = akun yang DIDEBIT jurnal MI asal;
    bila ada, itulah yang dikredit (bukan peran profil hari ini), supaya retur menutup akun yang sama."""
    rid = ret.get("id")
    source_ref = f"pmr:{rid}"
    existing = await _find_existing_je(db, "inventory_issue_return", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}
    mapping = await get_mapping(db, "inventory_issue")
    debit_by: dict = {}
    credit_by: dict = {}
    for ln in lines_in:
        amt = round(float(ln.get("qty") or 0) * float(ln.get("unit_cost") or 0), 2)
        if amt <= 0:
            continue
        inv_code, inv_err = inventory_account(mapping, "inventory_issue", ln.get("kind") or "bahan")
        cr_role = "debit_maklon_material" if ln.get("cost_target") == "maklon" else "debit_wip"
        cr_code = ln.get("credit_account") or mapping.get(cr_role)
        if not inv_code or not cr_code:
            return {"ok": False, "error": inv_err or f"Mapping 'inventory_issue.{cr_role}' belum diisi."}
        debit_by[inv_code] = debit_by.get(inv_code, 0.0) + amt
        credit_by[cr_code] = credit_by.get(cr_code, 0.0) + amt
    if not debit_by:
        return {"ok": True, "skipped": True, "reason": "nilai retur 0 (HPP keluar 0) — tidak ada jurnal"}
    memo = f"Retur Material {ret.get('ref_no') or rid} ← MI {ret.get('mi_number') or '-'}"
    # Tahap 8 fase 2: retur bahan yang dulu DIJUAL ke CV Sukma (nota aksesoris antar CV, MI maklon) = BALIKAN nota
    # di dua buku (DA: Dr persediaan [+ margin] / Cr piutang CV Sukma; Sukma: Dr hutang ke DA / Cr biaya bahan).
    mi_ref = f"mi:{ret.get('material_issue_id')}" if ret.get("material_issue_id") else None
    if mi_ref and any(ln.get("cost_target") == "maklon" for ln in lines_in):
        from core import intercompany as ic
        nota, _ap = await ic.find_accessory_docs(db, mi_ref)
        if nota:
            return await ic.reverse_accessory_sale(db, source_ref=source_ref, mi_ref=mi_ref,
                                                   je_date=_je_date_of(ret.get("received_at")), debits=debit_by,
                                                   memo=memo, user=user)
    lines = [{"account_code": c, "debit": round(v, 2), "credit": 0, "description": memo} for c, v in debit_by.items()]
    lines += [{"account_code": c, "debit": 0, "credit": round(v, 2), "description": memo} for c, v in credit_by.items()]
    return await _create_posted_je(db, _je_date_of(ret.get("received_at")), memo, "inventory_issue_return",
                                   source_ref, lines, user)


async def post_purchase_return(db, *, source_ref: str, memo: str, lines: list, user: dict,
                               je_date=None, ap_code: Optional[str] = None,
                               cash_code: Optional[str] = None) -> dict:
    """2026-11-02 (K11): jurnal Retur Pembelian / Nota Debit dari baris ber-PERAN.

    `lines`: [{role, debit, credit, kind?, description?}] — role ∈ inventory (per `kind`),
    supplier_claim, grni, ap, price_variance, scrap_expense, cash. Kode akun dari profil
    `purchase_return`; `ap` boleh diganti akun hutang faktur asal (`ap_code`, sub-ledger pemasok),
    `cash` = akun GL rekening kas yang dipilih. Peran kosong ⇒ DITOLAK (tanpa kode cadangan).
    Idempoten lewat `source_module=purchase_return` + `source_ref`."""
    existing = await _find_existing_je(db, "purchase_return", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}
    mapping = await get_mapping(db, "purchase_return")
    out = []
    for ln in lines:
        d, c = round(float(ln.get("debit") or 0), 2), round(float(ln.get("credit") or 0), 2)
        if d <= 0 and c <= 0:
            continue
        role = ln["role"]
        if role == "inventory":
            code, err = inventory_account(mapping, "purchase_return", ln.get("kind") or "bahan")
        elif role == "cash":
            code, err = (cash_code or ""), "Rekening kas/bank penerima refund belum dipilih."
        elif role == "ap" and ap_code:
            code, err = ap_code, ""
        elif role == "tax_input":   # 13 Des 2026 (Fase 4): PPN Nota Debit (PKP) — akun PPN Masukan profil faktur
            code = str(mapping.get("tax_input") or (await get_mapping(db, "ap_invoice")).get("debit_tax_input") or "").strip()
            err = "Akun PPN Masukan belum diisi (Profil Posting 'ap_invoice.debit_tax_input')."
        else:
            code = str(mapping.get(role) or "").strip()
            err = f"Mapping 'purchase_return.{role}' belum diisi — lengkapi di Profil Posting."
        if not code:
            return {"ok": False, "error": err}
        out.append({"account_code": code, "debit": d, "credit": c,
                    "description": ln.get("description") or memo})
    if not out:
        return {"ok": True, "skipped": True, "reason": "nilai 0 — tidak ada jurnal"}
    return await _create_posted_je(db, je_date or today_wib(), memo, "purchase_return", source_ref, out, user)


async def post_cogs_shipment(db, shipment: dict, user: dict) -> dict:
    """Shipment dispatched → COGS posting based on HPP snapshots per WO in shipment items.
    Dr COGS Material+Labor+Overhead / Cr FG Inventory.
    """
    shp_id = shipment.get("id")
    source_ref = f"cogs:{shp_id}"
    existing = await _find_existing_je(db, "cogs_shipment", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}

    mapping = await get_mapping(db, "cogs_shipment")
    dm = mapping.get("debit_cogs_material")
    dl = mapping.get("debit_cogs_labor")
    do = mapping.get("debit_cogs_overhead")
    cfg = mapping.get("credit_fg_inventory")
    if not all([dm, dl, do, cfg]):
        result = {"ok": False, "error": "Mapping 'cogs_shipment' belum lengkap."}
        await _save_source_posting_result(db, "rahaza_shipments", shp_id, result)
        return result

    # H-07 (sesi 110): dasar biaya JUJUR & berurutan seperti dispatch buyer —
    #   1. fifo_batch: lapisan HPP batch yang benar-benar dimakan saat barang keluar (fg_cogs di item)
    #   2. hpp_snapshot: snapshot HPP per WO (jalur lama), hanya bila tidak ada lapisan biaya.
    items = shipment.get("items") or []
    fifo_rows = [
        {"sku": it.get("sku_code") or it.get("sku"), "qty_shipped": it.get("qty"), "fg_cogs": it.get("fg_cogs"),
         "fg_cogs_layers": it.get("fg_cogs_layers"), "fg_cogs_uncosted_qty": it.get("fg_cogs_uncosted_qty")}
        for it in items]
    fifo = await _fifo_rows_to_components(db, fifo_rows)
    basis = (fifo.get("basis") or "fifo_batch") if fifo["total"] > 0 else "hpp_snapshot"  # No.26a: 'wac'
    if basis == "hpp_snapshot" and issued_via_wac(fifo_rows):
        basis = "wac"      # 2026-11-06 (Tahap 2): satu aturan stok tanpa biaya — tanpa perkiraan
    total_material = total_labor = total_overhead = 0.0
    if basis != "hpp_snapshot":
        total_material, total_labor, total_overhead = fifo["material"], fifo["labor"], fifo["overhead"]
    else:
        wo_ids = list({it.get("work_order_id") or it.get("wo_id") for it in items if it.get("work_order_id") or it.get("wo_id")})
        snapshots = await db.rahaza_hpp_snapshots.find({"work_order_id": {"$in": wo_ids}}, {"_id": 0}).to_list(500) if wo_ids else []
        snap_by_wo = {s["work_order_id"]: s for s in snapshots}
        for it in items:
            snap = snap_by_wo.get(it.get("work_order_id") or it.get("wo_id"))
            if not snap:
                continue
            qty = float(it.get("qty") or 0)
            qty_completed = float(snap.get("qty_completed") or snap.get("qty") or 1) or 1
            total_material += float(snap.get("material_cost") or 0) * (qty / qty_completed)
            total_labor += float(snap.get("labor_cost") or 0) * (qty / qty_completed)
            total_overhead += float(snap.get("overhead_cost") or 0) * (qty / qty_completed)

    total_cogs = total_material + total_labor + total_overhead
    if total_cogs <= 0:
        result = {"ok": False, "reason": "zero_cogs", "basis": basis, "uncosted_qty": fifo["uncosted_qty"],
                  "error": "COGS = 0: barang keluar dengan WAC FG 0 (belum pernah ada biaya nyata) DAN tanpa snapshot HPP — "
                           "isi biaya jahit SPK + BOM batch masuknya dulu supaya COGS bisa dibukukan."}
        await _save_source_posting_result(db, "rahaza_shipments", shp_id, result)
        return result

    try:
        je_date = date.fromisoformat(wib_date_of(shipment.get("dispatched_at") or shipment.get("shipment_date")) or wib_date_str())
    except Exception:
        je_date = today_wib()
    basis_label = cogs_basis_label(basis)
    memo = f"COGS Shipment {shipment.get('shipment_number')} ({basis_label})"
    lines = []
    if total_material > 0:
        lines.append({"account_code": dm, "debit": round(total_material, 2), "credit": 0, "description": f"{memo} - Material"})
    if total_labor > 0:
        lines.append({"account_code": dl, "debit": round(total_labor, 2), "credit": 0, "description": f"{memo} - Labor"})
    if total_overhead > 0:
        lines.append({"account_code": do, "debit": round(total_overhead, 2), "credit": 0, "description": f"{memo} - Overhead"})
    lines.append({"account_code": cfg, "debit": 0, "credit": round(total_cogs, 2), "description": f"{memo} - FG Inventory"})

    result = await _create_posted_je(db, je_date, memo, "cogs_shipment", source_ref, lines, user)
    result["basis"] = basis
    result["total_cogs"] = round(total_cogs, 2)
    result["uncosted_qty"] = fifo["uncosted_qty"]
    if fifo["gaps"]:
        result["gaps"] = fifo["gaps"]
    if fifo["uncosted_qty"]:
        result["note"] = (f"{fifo['uncosted_qty']} pcs keluar dengan WAC FG 0 (tanpa nilai) — COGS lebih rendah dari kenyataan.")
    await _save_source_posting_result(db, "rahaza_shipments", shp_id, result)
    return result



# ─── Phase 6A — WIP → Finished Goods on WO Completion ────────────────────────
# [WS-G6 CLEANUP] `post_wip_to_fg_on_wo_complete(db, wo, user)` DIHAPUS.
# Fungsi ini orphan/dead-code: satu-satunya pemanggil ada di
# routes/_archive/rahaza_multistage/rahaza_work_orders.py yang TIDAK di-import
# di server.py (FASE 4 E10 DELETE). Jalur WIP→FG yang AKTIF & benar adalah
# `post_wip_to_fg_on_job_complete(db, job, user)` (dipanggil oleh
# production_internal_adapter.on_job_completed_internal saat job Internal selesai).
# Profil posting `wip_to_fg_on_wo_complete` tetap ada di seed (harmless).


# ───────────────────────── PRODUCTION VARIANCE POSTING (Phase 7C) ─────────────
async def post_production_variance(db, variance: dict, user: dict) -> dict:
    """
    Post production variance to GL.
    
    OVERPRODUCTION: Dr Inventory FG / Cr Variance Income
    UNDERPRODUCTION: Dr Variance Loss / Cr WIP
    
    Idempotent via source_ref = variance:{variance_id}
    """
    var_id = variance.get("id")
    source_ref = f"variance:{var_id}"
    existing = await _find_existing_je(db, "production_variance", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}

    variance_type = variance.get("variance_type")
    variance_value = float(variance.get("variance_value", 0))
    
    if variance_value <= 0:
        result = {"ok": False, "error": "variance_value harus > 0 (hitung dulu dengan endpoint post-gl)."}
        await _save_source_posting_result(db, "production_variances", var_id, result, prefix="gl")
        return result
    
    # Get mapping based on variance type
    if variance_type == "OVERPRODUCTION":
        mapping = await get_mapping(db, "variance_overproduction")
        debit_code = mapping.get("debit_inventory_fg")
        credit_code = mapping.get("credit_variance_income")
    elif variance_type == "UNDERPRODUCTION":
        mapping = await get_mapping(db, "variance_underproduction")
        debit_code = mapping.get("debit_variance_loss")
        credit_code = mapping.get("credit_wip")
    else:
        result = {"ok": False, "error": f"variance_type tidak valid: {variance_type}"}
        await _save_source_posting_result(db, "production_variances", var_id, result, prefix="gl")
        return result
    
    if not debit_code or not credit_code:
        result = {"ok": False, "error": f"Mapping 'variance_{variance_type.lower()}' belum lengkap."}
        await _save_source_posting_result(db, "production_variances", var_id, result, prefix="gl")
        return result

    try:
        je_date = date.fromisoformat(wib_date_of(variance.get("created_at")) or wib_date_str())
    except Exception:
        je_date = today_wib()

    memo = f"Variance {variance_type} - Job {variance.get('job_number', '')} ({variance.get('total_variance_qty', 0)} pcs)".strip()
    desc = f"Variance {variance.get('job_number', '')}"
    
    lines = [
        {"account_code": debit_code, "debit": variance_value, "credit": 0, "description": desc},
        {"account_code": credit_code, "debit": 0, "credit": variance_value, "description": desc},
    ]

    result = await _create_posted_je(db, je_date, memo, "production_variance", source_ref, lines, user)
    await _save_source_posting_result(db, "production_variances", var_id, result, prefix="gl")
    return result


# ───────────────────────── ASSET ACQUISITION POSTING (Phase 8A) ───────────────
async def post_asset_acquisition(db, asset: dict, user: dict) -> dict:
    """
    Post asset acquisition from GRN. Dr. Fixed Asset / Cr. AP Clearing.
    Idempotent via source_ref = asset_acq:{asset_id}.
    """
    asset_id = asset.get("id")
    source_ref = f"asset_acq:{asset_id}"
    existing = await _find_existing_je(db, "asset_acquisition", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}

    mapping = await get_mapping(db, "asset_acquisition")
    # 2026-11-02 (K18): Dr akun aset MILIK aset (form/kategori, routes.rahaza_fixed_assets.resolve_asset_accounts)
    # → profil; Cr akun sumber dana yang dipilih (rekening kas/bank, Hutang Belum Ditagih, atau akun debit
    # faktur pemasok) → profil (GRNI). Dulu selalu Dr 1-2500 / Cr 2-1150 apa pun kategori & sumber dananya.
    debit_code = await _asset_own_account(db, asset, "account_id_asset") or mapping.get("debit_fixed_asset")
    credit_code = asset.get("acquisition_credit_code") or mapping.get("credit_ap_clearing")

    if not debit_code or not credit_code:
        result = {"ok": False, "error": "Mapping 'asset_acquisition' belum lengkap."}
        await _save_source_posting_result(db, "rahaza_fixed_assets", asset_id, result, prefix="gl")
        return result

    total_cost = float(asset.get("purchase_cost") or 0)
    if total_cost <= 0:
        result = {"ok": False, "error": "Asset purchase_cost harus > 0"}
        await _save_source_posting_result(db, "rahaza_fixed_assets", asset_id, result, prefix="gl")
        return result

    try:
        je_date = date.fromisoformat((asset.get("purchase_date") or str(today_wib()))[:10])
    except Exception:
        je_date = today_wib()

    via = (f"GR {asset.get('grn_number')}" if asset.get("grn_number")
           else f"faktur {asset.get('ap_invoice_number')}" if asset.get("ap_invoice_number")
           # 2026-11-07 (KU2): beli kredit faktur menyusul → nama pemasok master (dulu kata "payable")
           else f"hutang {asset.get('supplier')}" if asset.get("supplier_id") and asset.get("supplier")
           else asset.get("cash_account_name") or asset.get("funding_source") or "")
    memo = f"Asset Acquisition: {asset.get('code')} - {asset.get('name')} · {via}".strip(" ·")
    desc = f"Asset {asset.get('code')}"
    if debit_code == credit_code:
        # Faktur pemasok sudah mendebit akun aset itu sendiri → tidak perlu reklas.
        return {"ok": True, "je_id": None, "je_number": None, "skipped": True,
                "reason": f"Akun debit faktur sudah {debit_code} — tanpa jurnal reklas"}

    lines = [
        {"account_code": debit_code, "debit": total_cost, "credit": 0, "description": desc},
        {"account_code": credit_code, "debit": 0, "credit": total_cost, "description": desc},
    ]

    result = await _create_posted_je(db, je_date, memo, "asset_acquisition", source_ref, lines, user,
                                     entity=entity_of_doc(asset))
    await _save_source_posting_result(db, "rahaza_fixed_assets", asset_id, result, prefix="gl")
    return result


# ───────────────────────── DEPRECIATION POSTING (Phase 8B) ────────────────────
async def _asset_own_account(db, asset: dict, field: str) -> Optional[str]:
    """2026-11-02 (audit No.35): kode akun MILIK aset (`account_id_*`, berisi id COA) bila diisi,
    aktif, dan bukan akun induk. None ⇒ pemanggil memakai akun profil posting."""
    ref = (asset or {}).get(field)
    if not ref:
        return None
    acc = await db.rahaza_coa_accounts.find_one(
        {"$or": [{"id": ref}, {"code": ref}], "active": True}, {"_id": 0, "code": 1, "is_group": 1})
    if acc and acc.get("code") and not acc.get("is_group"):
        return acc["code"]
    return None


def split_accum_by_account(accumulated: float, credited: dict, fallback_code: str) -> list:
    """2026-11-02 (audit No.35): pecah akumulasi yang dihapus saat pelepasan menurut akun yang
    BENAR-BENAR dikredit jurnal penyusutan aset itu (`credited` = {kode: Σ kredit}); sisa yang
    tidak tertelusur ke jurnal → `fallback_code`. Hasil: [(kode, nominal)], total = accumulated."""
    remaining = round(float(accumulated or 0), 2)
    out = []
    for code, amt in sorted((credited or {}).items(), key=lambda kv: (-kv[1], kv[0])):
        if remaining <= 0.005:
            break
        take = round(min(remaining, float(amt or 0)), 2)
        if take > 0:
            out.append((code, take))
            remaining = round(remaining - take, 2)
    if remaining > 0.005:
        out.append((fallback_code, remaining))
    return out


async def post_depreciation(db, schedule: dict, asset: dict, user: dict) -> dict:
    """
    Post monthly depreciation. Dr. Depreciation Expense / Cr. Accumulated Depreciation.
    Idempotent via source_ref = depreciation:{asset_id}:{period}.
    """
    asset_id = schedule.get("asset_id")
    period = schedule.get("period")
    source_ref = f"depreciation:{asset_id}:{period}"
    existing = await _find_existing_je(db, "depreciation", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}

    mapping = await get_mapping(db, "depreciation")
    # 2026-11-02 (audit No.35): akun beban & akumulasi MILIK aset bila diisi di form aset;
    # profil `depreciation` hanya cadangan. Dulu akun per aset diabaikan seluruhnya.
    debit_code = await _asset_own_account(db, asset, "account_id_depr_expense") or mapping.get("debit_depr_expense")
    credit_code = await _asset_own_account(db, asset, "account_id_accum_depr") or mapping.get("credit_accum_depr")
    
    if not debit_code or not credit_code:
        result = {"ok": False, "error": "Mapping 'depreciation' belum lengkap."}
        return result

    depr_amount = float(schedule.get("depr_amount") or 0)
    if depr_amount <= 0:
        result = {"ok": False, "error": "Depreciation amount harus > 0"}
        return result

    # JE date = last day of period
    try:
        period_date = datetime.strptime(period, "%Y-%m").date()
        # Last day of month
        from calendar import monthrange
        last_day = monthrange(period_date.year, period_date.month)[1]
        je_date = date(period_date.year, period_date.month, last_day)
    except Exception:
        je_date = today_wib()

    asset_name = asset.get("name", schedule.get("asset_name", "Unknown Asset"))
    asset_code = asset.get("code", schedule.get("asset_code", "N/A"))
    memo = f"Depreciation {period}: {asset_code} - {asset_name}".strip()
    desc = f"Depr {asset_code}"
    
    lines = [
        {"account_code": debit_code, "debit": depr_amount, "credit": 0, "description": desc},
        {"account_code": credit_code, "debit": 0, "credit": depr_amount, "description": desc},
    ]

    result = await _create_posted_je(db, je_date, memo, "depreciation", source_ref, lines, user,
                                     entity=entity_of_doc(asset))
    return result


# ───────────────────────── ACCRUAL POSTING (Phase 8C) ─────────────────────────
async def post_accrual_expense(db, accrual: dict, user: dict) -> dict:
    """
    Post accrual expense. Dr. Expense / Cr. Accrued Expenses.
    Idempotent via source_ref = accrual:{accrual_id}.
    """
    accrual_id = accrual.get("id")
    source_ref = f"accrual:{accrual_id}"
    existing = await _find_existing_je(db, "accrual", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}

    # Get accounts from accrual or mapping
    expense_account = accrual.get("expense_account", "").strip()
    accrued_account = accrual.get("accrued_account", "").strip()
    
    if not expense_account or not accrued_account:
        # Use default mapping based on accrual_type
        accrual_type = accrual.get("accrual_type", "other")
        mapping = await get_mapping(db, f"accrual_{accrual_type}")
        
        if not mapping or not mapping.get("debit_expense") or not mapping.get("credit_accrued"):
            # Fallback to generic accrual mapping
            mapping = await get_mapping(db, "accrual")
        
        expense_account = expense_account or mapping.get("debit_expense")
        accrued_account = accrued_account or mapping.get("credit_accrued")
    
    amount = float(accrual.get("amount") or 0)
    if amount <= 0:
        result = {"ok": False, "error": "Accrual amount harus > 0"}
        return result

    # JE date = last day of period
    period = accrual.get("period")
    try:
        period_date = datetime.strptime(period, "%Y-%m").date()
        from calendar import monthrange
        last_day = monthrange(period_date.year, period_date.month)[1]
        je_date = date(period_date.year, period_date.month, last_day)
    except Exception:
        je_date = today_wib()

    accrual_type = accrual.get("accrual_type", "other").upper()
    description = accrual.get("description", "Accrual")
    memo = f"Accrual {period}: {accrual_type} - {description}".strip()
    desc = f"Accrual {accrual_type}"
    
    lines = [
        {"account_code": expense_account, "debit": amount, "credit": 0, "description": desc},
        {"account_code": accrued_account, "debit": 0, "credit": amount, "description": desc},
    ]

    result = await _create_posted_je(db, je_date, memo, "accrual", source_ref, lines, user,
                                     entity=entity_of_doc(accrual))
    return result


async def post_accrual_reversal(db, accrual: dict, user: dict) -> dict:
    """
    Post accrual reversal (next period). Dr. Accrued Expenses / Cr. Expense.
    Idempotent via source_ref = accrual_reversal:{accrual_id}.
    """
    accrual_id = accrual.get("id")
    source_ref = f"accrual_reversal:{accrual_id}"
    existing = await _find_existing_je(db, "accrual_reversal", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}

    # Get accounts (same as original accrual but reversed)
    expense_account = accrual.get("expense_account", "").strip()
    accrued_account = accrual.get("accrued_account", "").strip()
    
    if not expense_account or not accrued_account:
        accrual_type = accrual.get("accrual_type", "other")
        mapping = await get_mapping(db, f"accrual_{accrual_type}")
        
        if not mapping or not mapping.get("debit_expense") or not mapping.get("credit_accrued"):
            mapping = await get_mapping(db, "accrual")
        
        expense_account = expense_account or mapping.get("debit_expense")
        accrued_account = accrued_account or mapping.get("credit_accrued")
    
    amount = float(accrual.get("amount") or 0)
    if amount <= 0:
        result = {"ok": False, "error": "Accrual amount harus > 0"}
        return result

    # JE date = first day of reversal period
    reversal_period = accrual.get("reversal_period")
    if not reversal_period:
        # Calculate next period
        period = accrual.get("period")
        period_date = datetime.strptime(period, "%Y-%m").date()
        from dateutil.relativedelta import relativedelta
        next_period = period_date + relativedelta(months=1)
        reversal_period = next_period.strftime("%Y-%m")
    
    try:
        period_date = datetime.strptime(reversal_period, "%Y-%m").date()
        je_date = date(period_date.year, period_date.month, 1)  # First day of month
    except Exception:
        je_date = today_wib()

    accrual_type = accrual.get("accrual_type", "other").upper()
    description = accrual.get("description", "Accrual")
    original_period = accrual.get("period")
    memo = f"Accrual Reversal {reversal_period}: {accrual_type} - {description} (original {original_period})".strip()
    desc = f"Rev Accrual {accrual_type}"
    
    # Reversed entry: Dr. Accrued / Cr. Expense
    lines = [
        {"account_code": accrued_account, "debit": amount, "credit": 0, "description": desc},
        {"account_code": expense_account, "debit": 0, "credit": amount, "description": desc},
    ]

    result = await _create_posted_je(db, je_date, memo, "accrual_reversal", source_ref, lines, user,
                                     entity=entity_of_doc(accrual))
    return result


# ───────────────────────── BAD DEBT WRITE-OFF (Phase 9A) ──────────────────────
async def post_bad_debt_writeoff(db, ar_invoice: dict, user: dict) -> dict:
    """
    Post bad debt write-off. Dr. Bad Debt Expense / Cr. AR.
    Idempotent via source_ref = bad_debt:{invoice_id}.
    """
    invoice_id = ar_invoice.get("id")
    source_ref = f"bad_debt:{invoice_id}"
    existing = await _find_existing_je(db, "bad_debt_writeoff", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}

    mapping = await get_mapping(db, "bad_debt_writeoff")
    debit_code = mapping.get("debit_bad_debt_expense")
    credit_code = await _ar_account_for_invoice(db, ar_invoice, mapping.get("credit_ar"))
    
    if not debit_code or not credit_code:
        result = {"ok": False, "error": "Mapping 'bad_debt_writeoff' belum lengkap."}
        return result

    write_off_amount = float(ar_invoice.get("write_off_amount") or ar_invoice.get("balance") or 0)
    if write_off_amount <= 0:
        result = {"ok": False, "error": "Write-off amount harus > 0"}
        return result

    # JE date = write-off date
    write_off_date = ar_invoice.get("write_off_date") or today_wib().isoformat()
    try:
        je_date = date.fromisoformat(write_off_date[:10])
    except Exception:
        je_date = today_wib()

    invoice_number = ar_invoice.get("invoice_number", "N/A")
    reason = ar_invoice.get("write_off_reason", "Bad debt")
    memo = f"Bad Debt Write-off: {invoice_number} - {reason}".strip()
    desc = f"Bad Debt {invoice_number}"
    
    lines = [
        {"account_code": debit_code, "debit": write_off_amount, "credit": 0, "description": desc},
        {"account_code": credit_code, "debit": 0, "credit": write_off_amount, "description": desc},
    ]

    result = await _create_posted_je(db, je_date, memo, "bad_debt_writeoff", source_ref, lines, user,
                                     entity=entity_of_doc(ar_invoice))
    
    # Update AR invoice with GL info
    if result.get("ok"):
        await db.rahaza_ar_invoices.update_one(
            {"id": invoice_id},
            {"$set": {
                "gl_bad_debt_je_id": result.get("je_id"),
                "gl_bad_debt_je_number": result.get("je_number"),
                "gl_bad_debt_posted_at": datetime.now(timezone.utc),
            }}
        )
    
    return result


# ───────────────────────── BANK RECON ADJUSTMENT (Phase 9B) ───────────────────
async def post_bank_recon_adjustment(db, adjustment: dict, user: dict) -> dict:
    """
    Post bank reconciliation adjustment based on type.
    Idempotent via source_ref = bank_adj:{adjustment_id}.
    """
    adjustment_id = adjustment.get("id")
    source_ref = f"bank_adj:{adjustment_id}"
    existing = await _find_existing_je(db, "bank_recon_adjustment", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}

    adjustment_type = adjustment.get("adjustment_type")
    amount = float(adjustment.get("amount") or 0)
    
    if amount <= 0:
        result = {"ok": False, "error": "Adjustment amount harus > 0"}
        return result
    
    # Get accounts based on type or custom
    expense_account = adjustment.get("expense_account", "").strip()
    income_account = adjustment.get("income_account", "").strip()
    bank_account_code = (adjustment.get("bank_account_code") or "").strip() or None
    if not bank_account_code:
        _bm = await get_mapping(db, "bank_recon_charge")
        bank_account_code = _bm.get("credit_bank")
    
    # Determine accounts based on adjustment_type
    # H-06: akun bank SESI/rekening (bank_account_code) menang atas default profil (dulu selalu 1-1201).
    if adjustment_type == "bank_charge":
        mapping = await get_mapping(db, "bank_recon_charge")
        debit_code = mapping.get("debit_bank_charges")
        credit_code = bank_account_code or mapping.get("credit_bank")
    elif adjustment_type == "interest_income":
        mapping = await get_mapping(db, "bank_recon_interest")
        debit_code = bank_account_code or mapping.get("debit_bank")
        credit_code = mapping.get("credit_interest_income")
    elif adjustment_type == "service_fee":
        mapping = await get_mapping(db, "bank_recon_service_fee")
        debit_code = mapping.get("debit_service_fee")
        credit_code = bank_account_code or mapping.get("credit_bank")
    else:  # correction or other
        # Use custom accounts if provided
        if expense_account and not income_account:
            # Expense: Dr. Expense / Cr. Bank
            debit_code = expense_account
            credit_code = bank_account_code
        elif income_account and not expense_account:
            # Income: Dr. Bank / Cr. Income
            debit_code = bank_account_code
            credit_code = income_account
        elif expense_account and income_account:
            # Custom both
            debit_code = expense_account
            credit_code = income_account
        else:
            result = {"ok": False, "error": "adjustment_type 'correction/other' requires expense_account or income_account"}
            return result
    
    if not debit_code or not credit_code:
        result = {"ok": False, "error": f"Mapping untuk '{adjustment_type}' belum lengkap."}
        return result

    # JE date = adjustment date
    adjustment_date = adjustment.get("adjustment_date") or today_wib().isoformat()
    try:
        je_date = date.fromisoformat(adjustment_date[:10])
    except Exception:
        je_date = today_wib()

    bank_name = adjustment.get("bank_account_name", "Bank")
    description = adjustment.get("description", adjustment_type.replace("_", " ").title())
    ref_number = adjustment.get("reference_number", "")
    memo = f"Bank Recon Adjustment: {bank_name} - {description}"
    if ref_number:
        memo += f" (Ref: {ref_number})"
    
    desc = f"{adjustment_type.replace('_', ' ').title()}"
    
    lines = [
        {"account_code": debit_code, "debit": amount, "credit": 0, "description": desc},
        {"account_code": credit_code, "debit": 0, "credit": amount, "description": desc},
    ]

    result = await _create_posted_je(db, je_date, memo, "bank_recon_adjustment", source_ref, lines, user,
                                     entity=await entity_for_posting(db, adjustment, cash_gl_code=bank_account_code))
    return result


# ───────────────────────── ASSET DISPOSAL (Phase 10A) ─────────────────────────
async def post_asset_disposal(db, asset: dict, user: dict) -> dict:
    """
    Post asset disposal dengan complex 3-way entry.
    
    Entry:
    Dr. Accumulated Depreciation (clear accumulated)
    Dr. Cash/Bank (proceeds)
    Dr. Loss on Disposal (if NBV > proceeds) OR Cr. Gain on Disposal (if proceeds > NBV)
        Cr. Fixed Asset (original cost)
    
    Idempotent via source_ref = asset_disposal:{asset_id}.
    """
    asset_id = asset.get("id")
    source_ref = f"asset_disposal:{asset_id}"
    existing = await _find_existing_je(db, "asset_disposal", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}

    mapping = await get_mapping(db, "asset_disposal")
    
    # Get account codes
    credit_asset_code = mapping.get("credit_fixed_asset")
    # FIN-06(c): kredit akun aset MILIK aset itu (account_id_asset) bila ada, bukan akun bawaan profil
    if asset.get("account_id_asset"):
        _own = await db.rahaza_coa_accounts.find_one({"id": asset["account_id_asset"], "active": True}, {"_id": 0, "code": 1})
        if _own and _own.get("code"):
            credit_asset_code = _own["code"]
    # 2026-11-02 (audit No.35): akumulasi = akun yang sama dengan penyusutan (milik aset → profil
    # `depreciation`), bukan profil `asset_disposal` yang bisa berbeda → akumulasi yatim di neraca.
    _dep_map = await get_mapping(db, "depreciation")
    debit_accum_code = (await _asset_own_account(db, asset, "account_id_accum_depr")
                        or _dep_map.get("credit_accum_depr") or mapping.get("debit_accum_depr"))
    debit_cash_code = mapping.get("debit_cash")
    debit_loss_code = mapping.get("debit_loss_on_disposal")
    credit_gain_code = mapping.get("credit_gain_on_disposal")
    
    if not all([credit_asset_code, debit_accum_code, debit_cash_code, debit_loss_code, credit_gain_code]):
        result = {"ok": False, "error": "Mapping 'asset_disposal' belum lengkap."}
        return result

    # Get amounts
    original_cost = float(asset.get("purchase_cost") or 0)
    accumulated_depr = float(asset.get("accumulated_depr_at_disposal") or 0)
    proceeds = float(asset.get("disposal_proceeds") or asset.get("disposal_value") or 0)
    nbv = original_cost - accumulated_depr
    gain_loss_amount = proceeds - nbv
    gain_or_loss = asset.get("gain_or_loss") or ("gain" if gain_loss_amount > 0 else "loss" if gain_loss_amount < 0 else "none")
    
    if original_cost <= 0:
        result = {"ok": False, "error": "Asset purchase_cost harus > 0"}
        return result

    # JE date = disposal date
    disposal_date = asset.get("disposal_date") or today_wib().isoformat()
    try:
        je_date = date.fromisoformat(disposal_date[:10])
    except Exception:
        je_date = today_wib()

    asset_code = asset.get("code", "N/A")
    asset_name = asset.get("name", "Unknown Asset")
    memo = f"Asset Disposal: {asset_code} - {asset_name} ({gain_or_loss.upper()}: Rp {abs(gain_loss_amount):,.0f})".strip()
    desc = f"Disposal {asset_code}"
    
    lines = []
    
    # Dr. Accumulated Depreciation (always)
    # 2026-11-02: dipecah per akun yang benar-benar dikredit jurnal penyusutan aset ini
    # (jurnal lama bisa memakai akun profil, jurnal baru akun milik aset).
    if accumulated_depr > 0:
        import re  # lokal: header berkas ini dimiliki paket lain
        credited = {}
        async for r in db.rahaza_journal_lines.aggregate([
            {"$match": {"source_module": "depreciation",
                        "source_ref": {"$regex": f"^depreciation:{re.escape(str(asset_id))}:"},
                        "credit": {"$gt": 0}}},
            {"$group": {"_id": "$account_code", "amt": {"$sum": "$credit"}}},
        ]):
            if r.get("_id"):
                credited[r["_id"]] = round(float(r.get("amt") or 0), 2)
        for code, amt in split_accum_by_account(accumulated_depr, credited, debit_accum_code):
            lines.append({"account_code": code, "debit": amt, "credit": 0, "description": desc})
    
    # Dr. Cash/Bank (proceeds, can be 0 for scrap/donation)
    if proceeds > 0:
        lines.append({"account_code": debit_cash_code, "debit": proceeds, "credit": 0, "description": desc})
    
    # Dr. Loss OR Cr. Gain
    if gain_or_loss == "loss":
        lines.append({"account_code": debit_loss_code, "debit": abs(gain_loss_amount), "credit": 0, "description": f"{desc} - Loss"})
    elif gain_or_loss == "gain":
        lines.append({"account_code": credit_gain_code, "debit": 0, "credit": abs(gain_loss_amount), "description": f"{desc} - Gain"})
    
    # Cr. Fixed Asset (original cost, always)
    lines.append({"account_code": credit_asset_code, "debit": 0, "credit": original_cost, "description": desc})

    result = await _create_posted_je(db, je_date, memo, "asset_disposal", source_ref, lines, user,
                                     entity=entity_of_doc(asset))
    
    # Update asset with GL info
    if result.get("ok"):
        await db.rahaza_fixed_assets.update_one(
            {"id": asset_id},
            {"$set": {
                "gl_disposal_je_id": result.get("je_id"),
                "gl_disposal_je_number": result.get("je_number"),
                "gl_disposal_posted_at": datetime.now(timezone.utc),
            }}
        )
    
    return result


# ───────────────────────── EMPLOYEE LOAN (Phase 11A & 11B) ────────────────────
async def post_employee_loan_disbursement(db, loan: dict, user: dict) -> dict:
    """
    Post employee loan disbursement. Dr. Employee Loan Receivable / Cr. Cash.
    Idempotent via source_ref = emp_loan_disb:{loan_id}.
    """
    loan_id = loan.get("id")
    source_ref = f"emp_loan_disb:{loan_id}"
    existing = await _find_existing_je(db, "employee_loan_disbursement", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}

    mapping = await get_mapping(db, "employee_loan_disbursement")
    debit_code = mapping.get("debit_employee_loan_receivable")
    credit_code = mapping.get("credit_cash")
    
    if not debit_code or not credit_code:
        result = {"ok": False, "error": "Mapping 'employee_loan_disbursement' belum lengkap."}
        return result

    loan_amount = float(loan.get("loan_amount") or 0)
    if loan_amount <= 0:
        result = {"ok": False, "error": "Loan amount harus > 0"}
        return result

    disbursement_date = loan.get("disbursement_date") or today_wib().isoformat()
    try:
        je_date = date.fromisoformat(disbursement_date[:10])
    except Exception:
        je_date = today_wib()

    loan_number = loan.get("loan_number", "N/A")
    employee_name = loan.get("employee_name", "Unknown")
    memo = f"Employee Loan Disbursement: {loan_number} - {employee_name} (Rp {loan_amount:,.0f})".strip()
    desc = f"Loan {loan_number}"
    
    lines = [
        {"account_code": debit_code, "debit": loan_amount, "credit": 0, "description": desc},
        {"account_code": credit_code, "debit": 0, "credit": loan_amount, "description": desc},
    ]

    result = await _create_posted_je(db, je_date, memo, "employee_loan_disbursement", source_ref, lines, user)
    return result


async def post_employee_loan_repayment_payroll(db, loan: dict, repayment_amount: float, period: str, user: dict) -> dict:
    """
    Post employee loan repayment via payroll deduction.
    Dr. Salary Payable / Cr. Employee Loan Receivable.
    Idempotent via source_ref = emp_loan_repay_payroll:{loan_id}:{period}.
    """
    loan_id = loan.get("id")
    source_ref = f"emp_loan_repay_payroll:{loan_id}:{period}"
    existing = await _find_existing_je(db, "employee_loan_repayment_payroll", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing["je_number"], "already_posted": True}

    mapping = await get_mapping(db, "employee_loan_repayment_payroll")
    debit_code = mapping.get("debit_salary_payable")
    credit_code = mapping.get("credit_employee_loan_receivable")
    
    if not debit_code or not credit_code:
        result = {"ok": False, "error": "Mapping 'employee_loan_repayment_payroll' belum lengkap."}
        return result

    if repayment_amount <= 0:
        result = {"ok": False, "error": "Repayment amount harus > 0"}
        return result

    # JE date = last day of period
    try:
        period_date = datetime.strptime(period, "%Y-%m").date()
        from calendar import monthrange
        last_day = monthrange(period_date.year, period_date.month)[1]
        je_date = date(period_date.year, period_date.month, last_day)
    except Exception:
        je_date = today_wib()

    loan_number = loan.get("loan_number", "N/A")
    employee_name = loan.get("employee_name", "Unknown")
    memo = f"Loan Repayment (Payroll): {loan_number} - {employee_name} - {period}".strip()
    desc = f"Loan Repay {loan_number}"
    
    lines = [
        {"account_code": debit_code, "debit": repayment_amount, "credit": 0, "description": desc},
        {"account_code": credit_code, "debit": 0, "credit": repayment_amount, "description": desc},
    ]

    result = await _create_posted_je(db, je_date, memo, "employee_loan_repayment_payroll", source_ref, lines, user)
    return result

# ═══════════════════════════════════════════════════════════════════════════════
# FASE 3 (E10/FIN-1=A): posting ter-anchor production_jobs (engine SOMMERVILLE).
# Reuse mapping existing — TIDAK menambah profile/engine baru.
# ═══════════════════════════════════════════════════════════════════════════════

async def job_sewing_rate(db, job: dict) -> float:
    """Upah jahit per pcs untuk satu job (2026-11-08).

    SSOT tarif jahit = `po_items.cmt_price_snapshot` (per item PO). Dulu fungsi ini membaca
    `production_jobs.cmt_price_snapshot` yang TIDAK ditulis jalur mana pun → upah jahit selalu 0 di
    cadangan "MI + jahit". Item job (`po_item_id` di job atau `production_job_items`) dipetakan ke
    item PO; banyak item = rata-rata tertimbang qty item. Nilai di job hanya cadangan (data lama)."""
    pairs = []
    if job.get("po_item_id"):
        pairs.append((job["po_item_id"], 1.0))
    elif job.get("id"):
        async for ji in db.production_job_items.find(
                {"job_id": job["id"]}, {"_id": 0, "po_item_id": 1, "available_qty": 1, "shipment_qty": 1,
                                         "ordered_qty": 1, "qty": 1}):
            if ji.get("po_item_id"):
                q = float(ji.get("available_qty") or ji.get("shipment_qty") or ji.get("ordered_qty")
                          or ji.get("qty") or 0) or 1.0
                pairs.append((ji["po_item_id"], q))
    if pairs:
        ids = sorted({pid for pid, _ in pairs})
        rates = {pi["id"]: float(pi.get("cmt_price_snapshot") or 0) async for pi in db.po_items.find(
            {"id": {"$in": ids}}, {"_id": 0, "id": 1, "cmt_price_snapshot": 1})}
        priced = [(rates[pid], q) for pid, q in pairs if rates.get(pid, 0) > 0]
        den = sum(q for _, q in priced)
        if den > 0:
            return round(sum(r * q for r, q in priced) / den, 4)
    return float(job.get("cmt_price_snapshot") or 0)


async def post_wip_to_fg_on_job_complete(db, job: dict, user: dict) -> dict:
    """AD-3: job internal Completed → Dr FG / Cr WIP.
    Nilai = Σ MI issued (job_id) yang sudah diposting; fallback HPP snapshot job.

    11 Nov 2026 (keputusan owner): job yang dijahit CMT DILEWATI — nilainya pindah WIP→FG saat Terima FG dari
    CMT selesai QC (`post_wip_to_fg_on_cmt_receipt`). Dulu cadangan HPP snapshot (upah × qty jadi) tetap
    membukukan jurnal di sini, lalu penerimaan membukukannya lagi: persediaan dua kali, WIP minus."""
    from core.production_job_lifecycle import sewn_by_cmt
    if sewn_by_cmt(job):
        result = {"ok": True, "skipped": "job_cmt",
                  "detail": "Job CMT: nilai WIP→FG dibukukan saat Terima FG dari CMT selesai QC, bukan saat job selesai."}
        await db.production_jobs.update_one({"id": job["id"]}, {"$set": {
            "wip_posted": False, "wip_skipped": "job_cmt", "wip_error": None}})
        return result
    mapping = await get_mapping(db, "wip_to_fg_on_wo_complete")
    if not mapping:
        result = {"ok": False, "reason": "mapping_disabled"}
        await _save_source_posting_result(db, "production_jobs", job["id"], result, prefix="wip")
        return result

    source_ref = f"wip_fg_job:{job['id']}"
    existing = await _find_existing_je(db, "production_job", source_ref)
    if existing:
        result = {"ok": True, "je_id": existing["id"], "je_number": existing.get("je_number"),
                  "already_posted": True}
        await _save_source_posting_result(db, "production_jobs", job["id"], result, prefix="wip")
        return result

    # C-03 absorption: nilai FG = Σ lapisan biaya FG batch PO ini (bahan + jahit
    # cmt_price_snapshot + permak + internal + overhead) — angka yang SAMA dgn yang
    # dipakai COGS dispatch (FIFO lapisan), sehingga FG tidak bersaldo negatif &
    # upah jahit tidak dibukukan dua kali (AP CMT internal sudah Dr WIP 1-1403).
    total_wip = 0.0
    basis = "fg_cost_layers"
    layer_ids = []
    if job.get("po_id"):
        async for ly in db.fg_cost_layers.find(
                {"batch.po_id": job["po_id"], "gl_job_id": {"$in": [None, job["id"]]},
                 "gl_je_id": {"$in": [None]}}, {"_id": 0}):
            # iter 115: lapisan yang sudah dibukukan saat Terima FG dari CMT (gl_je_id terisi) TIDAK diulang
            total_wip += float(ly.get("total_cost") or 0)
            layer_ids.append(ly["id"])
    if total_wip <= 0:
        # 1) Fallback: JE material issue utk MI job ini + upah jahit (cmt_price_snapshot × qty baik)
        basis = "material_issues"
        mis = await db.rahaza_material_issues.find(
            {"job_id": job["id"], "status": "issued"}, {"_id": 0}).to_list(200)
        for mi in mis:
            je = await _find_existing_je(db, "inventory_issue", f"mi:{mi['id']}")
            if je:
                total_wip += float(je.get("total_debit") or 0)
        qty_good = float(job.get("qty_good") or job.get("qty_accepted") or job.get("qty_completed") or 0)
        rate = await job_sewing_rate(db, job)
        if total_wip > 0 and qty_good > 0 and rate > 0:
            total_wip += qty_good * rate
            basis = "material_issues+sewing"

    # 2) Fallback: HPP snapshot job (material + labor + overhead)
    if total_wip <= 0:
        snap = await db.rahaza_hpp_snapshots.find_one({"job_id": job["id"]}, {"_id": 0})
        if snap:
            total_wip = float(snap.get("total_cost") or snap.get("total_hpp") or 0)
            basis = "hpp_snapshot"

    if total_wip <= 0:
        # 2026-11-02: alasan yang BENAR. Job yang dijahit vendor CMT tidak punya MI ber-job_id
        # (MI lahir di Kirim Material CMT, sebelum job ada); nilainya pindah WIP→FG saat
        # Terima FG dari CMT selesai QC (`post_wip_to_fg_on_cmt_receipt`).
        if job.get("vendor_id") or job.get("vendor_shipment_id"):
            detail = ("Job CMT: nilai WIP→FG dibukukan saat Terima FG dari CMT selesai QC, "
                      "bukan saat job selesai — belum ada lapisan HPP batch PO ini yang belum berjurnal.")
        else:
            detail = "Tidak ada MI terposting maupun HPP snapshot utk job ini"
        result = {"ok": False, "reason": "zero_wip_value", "detail": detail}
        await _save_source_posting_result(db, "production_jobs", job["id"], result, prefix="wip")
        return result

    fg_code = mapping.get("debit_fg_inventory")
    wip_code = mapping.get("credit_wip")
    if not fg_code or not wip_code:
        result = {"ok": False, "reason": "mapping_incomplete",
                  "detail": "Mapping 'wip_to_fg_on_wo_complete' belum lengkap (debit_fg_inventory/credit_wip)."}
        await _save_source_posting_result(db, "production_jobs", job["id"], result, prefix="wip")
        return result

    je_date = today_wib()
    if job.get("completed_at"):
        try:
            je_date = date.fromisoformat(wib_date_of(job["completed_at"]))
        except Exception:
            logging.getLogger(__name__).debug("suppressed exception", exc_info=True)

    memo = f"WIP→FG Job {job.get('job_number', '')} (internal)"
    lines = [
        {"account_code": fg_code, "debit": round(total_wip, 2), "credit": 0,
         "description": f"FG masuk gudang — Job {job.get('job_number', '')}"},
        {"account_code": wip_code, "debit": 0, "credit": round(total_wip, 2),
         "description": f"WIP keluar — Job {job.get('job_number', '')} ({basis})"},
    ]
    result = await _create_posted_je(db, je_date, memo, "production_job", source_ref, lines, user)
    if result.get("ok") and layer_ids:
        await db.fg_cost_layers.update_many({"id": {"$in": layer_ids}},
                                            {"$set": {"gl_job_id": job["id"], "gl_je_id": result["je_id"]}})
    result["basis"] = basis
    result["amount"] = total_wip
    await _save_source_posting_result(db, "production_jobs", job["id"], result, prefix="wip")
    return result


async def post_wip_to_fg_on_cmt_receipt(db, receipt: dict, layer_ids: list, user: dict,
                                        suffix: str = "") -> dict:
    """Iter 115: PO INTERNAL dijahit vendor → saat Terima FG dari CMT di-approve, nilai WIP
    (bahan + upah jahit + overhead = Σ lapisan HPP batch yang lahir dari receipt ini) pindah ke
    Persediaan Barang Jadi: Dr 1-1404 / Cr 1-1403. Idempoten per receipt; lapisan ditandai
    gl_je_id supaya JE job-complete tidak mengulanginya. Maklon TIDAK lewat sini (barang klien).

    2026-11-02: `suffix` (mis. `koreksi:<layer_id>`) = JE tambahan untuk lapisan yang lahir
    SESUDAH penerimaan (koreksi hasil QC naik) — idempoten per suffix, tidak menimpa
    `wip_fg_je_id` utama. Kegagalan (termasuk lapisan bernilai 0) kini selalu disimpan di
    `wip_fg_post_error` supaya terlihat di dokumen penerimaan."""
    async def _fail(result: dict) -> dict:
        await db.cmt_receipts.update_one({"id": receipt["id"]}, {"$set": {
            "wip_fg_post_error": posting_error_message(result), "wip_fg_post_error_at": _now()}})
        return result

    mapping = await get_mapping(db, "wip_to_fg_on_wo_complete")
    fg_code, wip_code = mapping.get("debit_fg_inventory"), mapping.get("credit_wip")
    if not fg_code or not wip_code:
        return await _fail({"ok": False, "reason": "mapping_incomplete",
                            "detail": "Mapping 'wip_to_fg_on_wo_complete' belum lengkap (debit_fg_inventory/credit_wip)."})
    source_ref = f"wip_fg_receipt:{receipt['id']}" + (f":{suffix}" if suffix else "")
    existing = await _find_existing_je(db, "cmt_receipt", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing.get("je_number"), "already_posted": True}
    layers = await db.fg_cost_layers.find({"id": {"$in": layer_ids or []}, "gl_je_id": None}, {"_id": 0}).to_list(500)
    total = round(sum(float(ly.get("total_cost") or 0) for ly in layers), 2)
    if total <= 0:
        gaps = sorted({g for ly in layers for g in (ly.get("gaps") or [])})
        return await _fail({"ok": False, "reason": "zero_layer_value",
                            "detail": ("Lapisan HPP batch receipt ini bernilai 0"
                                       + (f": {'; '.join(gaps)}" if gaps else
                                          " (harga bahan/upah PO belum terisi).")),
                            "layer_count": len(layers)})
    je_date = today_wib()
    # koreksi (suffix) dibukukan pada hari koreksinya, bukan tanggal QC lama (periode bisa sudah tutup).
    # Stempel QC/setuju/terima = UTC → tanggal kalender WIB; `receipt_date` isian 'YYYY-MM-DD' tetap apa adanya.
    # 30 Nov 2026 (B6a): `tanggal_transaksi` penerimaan didahulukan — tagihan CMT memakai tanggal yang SAMA
    # (`production_maklon_bridge.tanggal_tagihan_cmt`), jadi WIP→FG dan hutang jahit tidak terbelah dua bulan.
    for k in (() if suffix else ("tanggal_transaksi", "qc_completed_at", "approved_at", "received_at", "receipt_date")):
        if receipt.get(k):
            try:
                je_date = date.fromisoformat(wib_date_of(receipt[k]))
                break
            except Exception:
                continue
    code = receipt.get("receipt_code") or receipt["id"]
    lines = [
        {"account_code": fg_code, "debit": total, "credit": 0,
         "description": f"FG masuk gudang — Terima dari CMT {receipt.get('cmt_name') or ''} ({code})"},
        {"account_code": wip_code, "debit": 0, "credit": total,
         "description": f"WIP keluar — PO {receipt.get('po_number') or ''} ({code}, fg_cost_layers)"},
    ]
    memo = (f"WIP→FG Terima FG dari CMT {code} · PO {receipt.get('po_number') or ''} (internal)"
            + (" — koreksi hasil QC" if suffix else ""))
    result = await _create_posted_je(db, je_date, memo, "cmt_receipt", source_ref, lines, user)
    if result.get("ok"):
        await db.fg_cost_layers.update_many({"id": {"$in": [ly["id"] for ly in layers]}},
                                            {"$set": {"gl_je_id": result["je_id"], "gl_receipt_id": receipt["id"]}})
        if suffix:
            await db.cmt_receipts.update_one({"id": receipt["id"]}, {"$push": {"wip_fg_extra_jes": {
                "je_id": result["je_id"], "je_number": result.get("je_number"), "value": total,
                "suffix": suffix}}})
        else:
            await db.cmt_receipts.update_one({"id": receipt["id"]}, {"$set": {
                "wip_fg_je_id": result["je_id"], "wip_fg_je_number": result.get("je_number"),
                "wip_fg_value": total, "wip_fg_post_error": None}})
    else:
        await _fail(result)
    return result


PERMAK_PROFILE = "production_permak_cost"
PERMAK_SOURCE = "permak_cost"


async def post_permak_cost(db, permak: dict, user: dict) -> dict:
    """2026-11-07 (Tahap 9 lanjutan, keputusan owner): ongkos permak DITANGGUNG DA dan masuk HPP PO.

    Permak PO INTERNAL yang selesai (berhasil / dibuang) dengan ongkos > 0 → Dr WIP (1-1403) / Cr hutang biaya
    permak (profil `production_permak_cost`, bawaan 2-1600). Lapisan barang jadi menyerap ongkos ini
    (`fg_cost_layers.permak_to_absorb`), jadi WIP yang didebit di sini adalah pasangan kredit WIP saat barang
    masuk stok; yang tidak terserap ditutup bersama sisa WIP saat Tutup PO (`core.po_wip`).
    PO maklon dilewati: barang jadi maklon milik klien (tanpa WIP DA); HPP maklon membaca dokumen permak langsung.
    Idempoten per permak (`permak:<id>`). Permak terkunci begitu selesai, jadi ongkosnya tidak berubah lagi."""
    amount = round(float((permak or {}).get("total_cost") or 0), 2)
    if amount <= 0:
        return {"ok": True, "skipped": "tanpa_ongkos"}
    po = await db.production_pos.find_one({"id": permak.get("po_id")},
                                          {"_id": 0, "id": 1, "po_number": 1, "business_type": 1})
    if not po:
        return {"ok": False, "reason": "po_tidak_ada"}
    if (po.get("business_type") or "internal") != "internal":
        return {"ok": True, "skipped": "po_maklon"}
    source_ref = f"permak:{permak['id']}"
    existing = await _find_existing_je(db, PERMAK_SOURCE, source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing.get("je_number"), "already_posted": True}
    mapping = await get_mapping(db, PERMAK_PROFILE)
    wip_code, payable_code = mapping.get("debit_wip"), mapping.get("credit_accrued")
    if not wip_code or not payable_code:
        result = {"ok": False, "reason": "mapping_incomplete",
                  "detail": "Profil posting 'Ongkos permak PO internal' belum lengkap — lengkapi di Profil Posting."}
    else:
        num = permak.get("permak_number") or permak["id"][:8]
        who = permak.get("vendor_permak_name") or permak.get("vendor_permak") or "-"
        memo = f"Ongkos permak {num} · PO {po.get('po_number') or ''} · {who}"
        lines = [
            {"account_code": wip_code, "debit": amount, "credit": 0,
             "description": f"Ongkos permak {num} masuk biaya PO {po.get('po_number') or ''}"},
            {"account_code": payable_code, "debit": 0, "credit": amount,
             "description": f"Hutang biaya permak {num} ({who})"},
        ]
        result = await _create_posted_je(db, today_wib(), memo, PERMAK_SOURCE, source_ref, lines, user)
    upd = ({"gl_je_id": result["je_id"], "gl_je_number": result.get("je_number"), "gl_post_error": None}
           if result.get("ok") else {"gl_post_error": result.get("detail") or result.get("error") or result.get("reason")})
    await db.dewi_cmt_permak.update_one({"id": permak["id"]}, {"$set": upd})
    return result


async def post_fg_to_wip_on_cmt_koreksi(db, receipt: dict, amount: float, user: dict,
                                        suffix: str) -> dict:
    """2026-11-02 — kebalikan persis WIP→FG untuk KOREKSI hasil QC TURUN (PO internal).

    Barang yang ternyata tidak ada sudah dibukukan Dr 1-1404 / Cr 1-1403 saat penerimaan;
    lapisannya dimakan `issue_fg` tanpa jurnal sehingga GL 1-1404 > lapisan. Nilainya
    dikembalikan ke WIP (Dr 1-1403 / Cr 1-1404) — tujuan akhir selisihnya (vendor /
    Selisih Persediaan / HPP) menunggu keputusan owner dan TIDAK diputuskan di sini.
    Idempoten per `suffix`."""
    amount = round(float(amount or 0), 2)
    if amount <= 0:
        return {"ok": False, "reason": "zero_value", "detail": "Nilai lapisan yang keluar 0 — tidak ada jurnal."}
    mapping = await get_mapping(db, "wip_to_fg_on_wo_complete")
    fg_code, wip_code = mapping.get("debit_fg_inventory"), mapping.get("credit_wip")
    if not fg_code or not wip_code:
        return {"ok": False, "reason": "mapping_incomplete",
                "detail": "Mapping 'wip_to_fg_on_wo_complete' belum lengkap (debit_fg_inventory/credit_wip)."}
    source_ref = f"wip_fg_receipt:{receipt['id']}:{suffix}"
    existing = await _find_existing_je(db, "cmt_receipt", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing.get("je_number"), "already_posted": True}
    code = receipt.get("receipt_code") or receipt["id"]
    lines = [
        {"account_code": wip_code, "debit": amount, "credit": 0,
         "description": f"WIP kembali — koreksi hasil QC turun {code} · PO {receipt.get('po_number') or ''}"},
        {"account_code": fg_code, "debit": 0, "credit": amount,
         "description": f"FG keluar — koreksi hasil QC turun {code}"},
    ]
    memo = f"Koreksi QC turun {code} · PO {receipt.get('po_number') or ''} — balik WIP→FG (internal)"
    result = await _create_posted_je(db, today_wib(), memo, "cmt_receipt", source_ref, lines, user)
    if result.get("ok"):
        await db.cmt_receipts.update_one({"id": receipt["id"]}, {"$push": {"wip_fg_extra_jes": {
            "je_id": result["je_id"], "je_number": result.get("je_number"), "value": -amount,
            "suffix": suffix}}})
    return result



COGS_BASIS_LABEL = {
    "wac": "rata-rata bergerak (WAC)",          # 2026-11-02, owner No.26a
    "fifo_batch": "biaya batch FIFO",           # baris yang keluar sebelum WAC
    "mixed": "WAC + biaya batch FIFO lama",
    "hpp_snapshot": "perkiraan HPP SPK",
    "hpp_master": "perkiraan HPP master",
}


def cogs_basis_label(basis: str) -> str:
    return COGS_BASIS_LABEL.get(basis or "", basis or "-")


async def _fifo_cogs_for_dispatch(db, dispatch_items: list) -> dict:
    """Biaya batch FIFO yang BENAR-BENAR keluar bersama barangnya (sesi #38).

    `core.production_qty_ledger.issue_fg` sudah memakan lapisan biaya tertua dan
    menyimpan hasilnya di baris pengiriman (`fg_cogs`, `fg_cogs_layers`,
    `fg_cogs_uncosted_qty`). Sebelum ini jurnal COGS mengabaikan angka itu dan
    memakai snapshot HPP per SPK — akibatnya laba per pengiriman memakai biaya
    PERKIRAAN sementara gudang mencatat biaya NYATA. Fungsi ini menerjemahkan
    lapisan yang terpakai menjadi tiga komponen akun (bahan · upah · overhead).

    Komponen diambil dari `breakdown` lapisan; upah = jahit + permak + upah
    internal. Bila rincian lapisan tidak diketahui, seluruh nilainya masuk BAHAN
    dan disebut di `gaps` — tidak pernah ditebak diam-diam.
    """
    ids = [i.get("id") for i in dispatch_items if i.get("id")]
    if not ids:
        return {"material": 0.0, "labor": 0.0, "overhead": 0.0, "total": 0.0,
                "detail": [], "uncosted_qty": 0, "gaps": []}
    rows = await db.buyer_shipment_items.find(
        {"id": {"$in": ids}},
        {"_id": 0, "id": 1, "sku": 1, "qty_shipped": 1, "fg_cogs": 1,
         "fg_cogs_layers": 1, "fg_cogs_uncosted_qty": 1}).to_list(1000)
    return await _fifo_rows_to_components(db, rows)


async def _fifo_rows_to_components(db, rows: list) -> dict:
    """Baris {sku, qty_shipped, fg_cogs, fg_cogs_layers, fg_cogs_uncosted_qty} → komponen bahan/upah/overhead.
    Dipakai dispatch buyer (PO internal B2B), fulfillment pesanan online (H-07) DAN penjualan
    langsung — satu rumus.

    2026-11-02 (owner No.26a, WAC): baris keluaran `fcl.issue_wac` membawa `components`
    (nilai WAC per komponen) dan `basis='wac'` → dipakai apa adanya. Baris lama (FIFO,
    tanpa `components`) tetap dipecah dari `breakdown` lapisannya. `basis` hasil:
    'wac' | 'fifo_batch' (data lama) | 'mixed'."""
    out = {"material": 0.0, "labor": 0.0, "overhead": 0.0, "total": 0.0,
           "detail": [], "uncosted_qty": 0, "gaps": [], "basis": ""}
    seen = set()
    layer_ids = [ly.get("layer_id") for r in rows for ly in (r.get("fg_cogs_layers") or [])
                 if ly.get("layer_id") and not isinstance(ly.get("components"), dict)]
    layers = {}
    if layer_ids:
        async for ly in db.fg_cost_layers.find({"id": {"$in": layer_ids}},
                                               {"_id": 0, "id": 1, "unit_cost": 1,
                                                "breakdown": 1}):
            layers[ly["id"]] = ly
    for r in rows:
        used = r.get("fg_cogs_layers") or []
        row_total = float(r.get("fg_cogs") or 0)
        # Kekurangan dihitung LEBIH DULU: baris yang keluar SEPENUHNYA tanpa
        # lapisan biaya (fg_cogs 0, layers kosong) dulu dilewati sebelum angka
        # ini dijumlahkan, sehingga pada satu SJ CAMPURAN (1 baris berbiaya +
        # 1 baris tanpa biaya sama sekali) jurnalnya tampak lengkap padahal ada
        # pcs yang keluar gratis. Ditemukan penguji sesi #38.
        uncosted_row = int(r.get("fg_cogs_uncosted_qty") or 0)
        out["uncosted_qty"] += uncosted_row
        if row_total <= 0 and not used:
            if uncosted_row:
                out["gaps"].append(
                    f"{r.get('sku') or 'SKU tak dikenal'}: {uncosted_row} pcs keluar TANPA "
                    "satu pun lapisan biaya batch — tidak ada rupiah yang bisa dibukukan "
                    "untuk baris ini")
            continue
        m = lab = ovh = 0.0
        for u in used:
            qty = float(u.get("qty") or 0)
            amount = float(u.get("total") or (float(u.get("unit_cost") or 0) * qty))
            if isinstance(u.get("components"), dict):          # WAC (No.26a): komponen sudah dinilai
                seen.add("wac")
                cmp_ = u["components"]
                m += float(cmp_.get("material") or 0)
                lab += float(cmp_.get("labor") or 0)
                ovh += float(cmp_.get("overhead") or 0)
                continue
            seen.add("fifo_batch")
            bd = (layers.get(u.get("layer_id")) or {}).get("breakdown") or {}
            c_mat = float(bd.get("material_cost") or 0)
            c_lab = (float(bd.get("sewing_cost") or 0) + float(bd.get("permak_cost") or 0)
                     + float(bd.get("internal_labor_cost") or 0))
            c_ovh = float(bd.get("overhead_cost") or 0)
            unit_sum = c_mat + c_lab + c_ovh
            if unit_sum <= 0:
                m += amount
                out["gaps"].append(
                    f"Lapisan {u.get('layer_id')} tidak menyimpan rincian biaya — "
                    f"Rp {amount:,.0f} dibukukan sebagai BAHAN")
                continue
            # skala ke nilai yang benar-benar keluar supaya Σ komponen = fg_cogs
            k = amount / (unit_sum * qty) if qty else 0.0
            m += c_mat * qty * k
            lab += c_lab * qty * k
            ovh += c_ovh * qty * k
        out["material"] += m
        out["labor"] += lab
        out["overhead"] += ovh
        out["total"] += m + lab + ovh
        out["detail"].append({
            "sku": r.get("sku"), "qty": int(r.get("qty_shipped") or 0),
            "amount": round(m + lab + ovh),
            "layers": len(used),
            "uncosted_qty": int(r.get("fg_cogs_uncosted_qty") or 0)})
    for k in ("material", "labor", "overhead"):
        out[k] = round(out[k], 2)
    # Σ debit komponen = kredit 1-1404 (dulu dibulatkan terpisah → bisa beda 1 sen)
    out["total"] = round(out["material"] + out["labor"] + out["overhead"], 2)
    out["basis"] = "mixed" if len(seen) > 1 else (next(iter(seen)) if seen else "")
    out["issued_via_wac"] = issued_via_wac(rows)
    return out


def issued_via_wac(rows: list) -> bool:
    """2026-11-06 (Tahap 2) — SATU aturan stok FG tanpa biaya untuk semua jalur jual.

    Barang yang keluar lewat `fcl.issue_wac` (baris membawa jejak `fg_cogs_layers` atau
    `fg_cogs_uncosted_qty`) SUDAH dinilai WAC — termasuk "WAC 0 ⇒ tanpa nilai". Untuk baris itu
    jurnal HPP tidak boleh jatuh ke perkiraan snapshot HPP SPK: mengkredit 1-1404 dengan perkiraan
    sementara stok keluar Rp 0 membuat GL ≠ Σ stok × WAC (nota langsung & fulfillment sudah begitu;
    dispatch buyer & pengiriman lama dulu tidak). Snapshot hanya untuk baris lama tanpa jejak WAC."""
    return any((r.get("fg_cogs_layers") or int(r.get("fg_cogs_uncosted_qty") or 0) > 0) for r in (rows or []))


async def post_cogs_on_buyer_dispatch(db, shipment: dict, dispatch_items: list,
                                      dispatch_seq: int, user: dict) -> dict:
    """FIN-1: COGS saat fulfillment PO internal (dispatch buyer shipment).

    SESI #38 — dasar biaya berurutan JUJUR:
      1. **`fifo_batch`** — biaya lapisan batch yang benar-benar keluar dari
         gudang (`fg_cogs` di baris pengiriman). Inilah kebenaran gudang.
      2. **`hpp_snapshot`** — snapshot HPP per SPK (jalur lama), dipakai hanya
         bila barangnya keluar tanpa lapisan biaya sama sekali.
    Dasar yang dipakai selalu disebut di hasil (`basis`) dan di memo jurnal,
    supaya orang yang membaca laba tahu angkanya nyata atau perkiraan.
    Idempoten per dispatch."""
    mapping = await get_mapping(db, "cogs_shipment")
    dm = mapping.get("debit_cogs_material")
    dl = mapping.get("debit_cogs_labor")
    do = mapping.get("debit_cogs_overhead")
    cfg = mapping.get("credit_fg_inventory")
    if not all([dm, dl, do, cfg]):
        return {"ok": False, "reason": "mapping_disabled",
                "error": "Mapping 'cogs_shipment' belum lengkap/aktif."}

    source_ref = f"cogs_job:{shipment['id']}:seq{dispatch_seq}"
    existing = await _find_existing_je(db, "buyer_dispatch", source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing.get("je_number"),
                "already_posted": True}

    job_ids = list({i.get("job_id") for i in dispatch_items if i.get("job_id")})
    if not job_ids:
        ji_ids = [i.get("job_item_id") for i in dispatch_items if i.get("job_item_id")]
        if ji_ids:
            jis = await db.production_job_items.find({"id": {"$in": ji_ids}}, {"_id": 0}).to_list(200)
            ji_map = {j["id"]: j.get("job_id") for j in jis}
            for i in dispatch_items:
                if not i.get("job_id"):
                    i["job_id"] = ji_map.get(i.get("job_item_id"))
            job_ids = list({i.get("job_id") for i in dispatch_items if i.get("job_id")})
    snaps = {}
    if job_ids:
        async for s_ in db.rahaza_hpp_snapshots.find({"job_id": {"$in": job_ids}}, {"_id": 0}):
            snaps[s_["job_id"]] = s_

    fifo = await _fifo_cogs_for_dispatch(db, dispatch_items)
    # 2026-11-02 (No.26a): nilai keluar kini WAC (`basis='wac'`); 'fifo_batch' = baris lama
    basis = (fifo.get("basis") or "fifo_batch") if fifo["total"] > 0 else "hpp_snapshot"
    if basis == "hpp_snapshot" and fifo.get("issued_via_wac"):
        basis = "wac"      # 2026-11-06 (Tahap 2): satu aturan stok tanpa biaya — tanpa perkiraan
    total_material = 0.0
    total_labor = 0.0
    total_overhead = 0.0
    detail = []
    if basis != "hpp_snapshot":
        total_material, total_labor, total_overhead = (
            fifo["material"], fifo["labor"], fifo["overhead"])
        detail = fifo["detail"]
    else:
        for it in dispatch_items:
            snap = snaps.get(it.get("job_id"))
            if not snap:
                continue
            qty = int(it.get("qty_shipped") or 0)
            qty_completed = float(snap.get("qty_completed") or snap.get("qty") or 1) or 1
            m = float(snap.get("material_cost") or 0) * (qty / qty_completed)
            l = float(snap.get("labor_cost") or 0) * (qty / qty_completed)
            o = float(snap.get("overhead_cost") or 0) * (qty / qty_completed)
            total_material += m
            total_labor += l
            total_overhead += o
            detail.append({"sku": it.get("sku"), "qty": qty,
                           "hpp_unit": float(snap.get("hpp_unit") or 0),
                           "amount": round(m + l + o)})

    total_material = round(total_material, 2)
    total_labor = round(total_labor, 2)
    total_overhead = round(total_overhead, 2)
    total_cogs = total_material + total_labor + total_overhead

    if total_cogs <= 0:
        return {"ok": False, "reason": "zero_cogs",
                "basis": basis,
                "uncosted_qty": fifo["uncosted_qty"],
                "detail": ("Barang keluar dengan WAC FG 0 (belum pernah ada biaya nyata) DAN tanpa snapshot HPP SPK — "
                           "isi biaya jahit SPK + BOM-nya dulu supaya COGS bisa dibukukan.")}

    try:
        je_date = date.fromisoformat(wib_date_of(shipment.get("dispatched_at") or shipment.get("shipment_date")) or wib_date_str())
    except Exception:
        je_date = today_wib()

    basis_label = cogs_basis_label(basis)
    memo = (f"COGS fulfillment {shipment.get('shipment_number', '')} "
            f"dispatch #{dispatch_seq} ({basis_label})")
    lines = []
    if total_material > 0:
        lines.append({"account_code": dm, "debit": total_material, "credit": 0,
                      "description": f"{memo} - Material"})
    if total_labor > 0:
        lines.append({"account_code": dl, "debit": total_labor, "credit": 0,
                      "description": f"{memo} - Labor"})
    if total_overhead > 0:
        lines.append({"account_code": do, "debit": total_overhead, "credit": 0,
                      "description": f"{memo} - Overhead"})
    lines.append({"account_code": cfg, "debit": 0, "credit": total_cogs,
                  "description": f"FG keluar — {shipment.get('shipment_number', '')}"})
    result = await _create_posted_je(db, je_date, memo, "buyer_dispatch", source_ref, lines, user)
    result["amount"] = total_cogs
    result["detail"] = detail
    result["basis"] = basis
    # Kekurangan TIDAK ditutup: qty yang keluar tanpa lapisan biaya membuat COGS
    # lebih rendah dari kenyataan, dan pembaca laba wajib tahu itu.
    result["uncosted_qty"] = fifo["uncosted_qty"]
    if fifo["gaps"]:
        result["gaps"] = fifo["gaps"][:5]
    if fifo["uncosted_qty"]:
        result["note"] = (f"{fifo['uncosted_qty']} pcs keluar dengan WAC FG 0 (tanpa nilai) — "
                          "COGS ini lebih rendah dari kenyataan sampai biaya jahit & BOM "
                          "batch masuknya dilengkapi.")
    await _save_source_posting_result(db, "buyer_shipments", shipment["id"], result, prefix=f"cogs_seq{dispatch_seq}")
    return result


# ───────────────────────── SISA WIP PER PO → SELISIH PRODUKSI (2026-11-06, Tahap 2) ───────
async def post_po_wip_variance(db, *, po: dict, residual: float, seq: int, user: dict,
                               reason: str = "") -> dict:
    """Tutup sisa WIP satu PO produksi (aktual keluar − standar dikredit) ke akun selisih produksi.

    Sisa dihitung `core.po_wip.po_wip_position` dari buku besar. Akun dari profil posting
    `production_po_wip_variance` (`debit_variance` bawaan 5-1960 Selisih Produksi, `credit_wip`
    bawaan 1-1403) — tanpa kode akun tertanam. Sisa > 0 ⇒ Dr selisih / Cr WIP; sisa < 0 ⇒
    kebalikannya. Idempoten per `po_wip_var:<po_id>:<seq>`."""
    from core.po_wip import PROFILE, SOURCE_MODULE, variance_lines
    source_ref = f"po_wip_var:{po.get('id')}:{int(seq)}"
    existing = await _find_existing_je(db, SOURCE_MODULE, source_ref)
    if existing:
        return {"ok": True, "je_id": existing["id"], "je_number": existing.get("je_number"),
                "already_posted": True}
    mapping = await get_mapping(db, PROFILE)
    var_code, wip_code = mapping.get("debit_variance"), mapping.get("credit_wip")
    if not var_code or not wip_code:
        return {"ok": False, "reason": "mapping_incomplete",
                "error": f"Pemetaan akun '{PROFILE}' belum lengkap (akun selisih produksi / WIP)."}
    # Tahap 9: lapisan barang jadi memakai bahan AKTUAL — sisa WIP = biaya PO yang tidak menjadi barang jadi
    # (bahan pcs hilang/reject/sisa di CMT, permak) atau barang jadi yang dinilai melebihi biayanya.
    memo = (f"Selisih biaya PO {po.get('po_number') or po.get('id')} — "
            f"{'biaya PO yang tidak menjadi barang jadi' if residual > 0 else 'nilai barang jadi melebihi biaya PO'}"
            + (f" ({reason})" if reason else ""))[:200]
    lines = variance_lines(residual, var_code, wip_code, memo)
    if not lines:
        return {"ok": False, "skipped": True, "error": "Sisa WIP 0 — tidak ada jurnal."}
    res = await _create_posted_je(db, today_wib(), memo, SOURCE_MODULE, source_ref, lines, user or {})
    res["amount"] = round(float(residual), 2)
    return res

