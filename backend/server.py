"""
End-to-End Fashion ERP - Main Server
All route logic has been modularized into routes/ directory.
This file handles app initialization, middleware, and router registration.
"""
# ruff: noqa: E402
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.middleware.cors import CORSMiddleware
from database import get_db, client
from auth import seed_initial_data
import os
import logging
from datetime import datetime, timezone
import time
from utils.waktu import today_wib

app = FastAPI(
    title="CV. Dewi Aditya — ERP API",
    version="2.0.0",
    description="""
## CV. Dewi Aditya — End-to-End Garment ERP

Full-stack ERP for garment manufacturing (CV. Dewi Aditya).

### Portals
| Portal | Prefix | Description |
|--------|--------|-------------|
| **SDM / HRIS** | `/api/rahaza/` | HR, payroll, attendance, KPI |
| **Produksi** | `/api/rahaza/` | Work orders, WIP, line assignments |
| **Keuangan** | `/api/rahaza/`, `/api/finance/` | AR/AP, journals, bank recon |
| **Gudang** | `/api/rahaza/`, `/api/wms/` | Inventory, movements, materials |
| **Maklon** | `/api/rahaza/maklon-*` | CMT orders, client portal |
| **Marketing** | `/api/marketing/`, `/api/dewi/` | KOL, products, content |
| **Manajemen** | `/api/dewi/` | Dashboard, analytics, OKR |
| **Portal Saya** | `/api/dewi/portal/`, `/api/rahaza/` | Self-service HR |

### API Versioning (v1)
All endpoints are accessible under `/api/v1/*` as a unified namespace:
- `/api/v1/employees` → `/api/rahaza/employees`
- `/api/v1/payroll/runs` → `/api/rahaza/payroll-runs`
- `/api/v1/kpi/periods` → `/api/dewi/kpi/periods`
- `/api/v1/journals` → `/api/rahaza/journals`
- See `middleware/api_v1.py` for full mapping.

### Authentication
All endpoints require `Authorization: Bearer <jwt_token>`.
Obtain token via `POST /api/auth/login`.
    """,
    contact={
        "name": "CV. Dewi Aditya — IT Team",
        "email": "it@dewiaditya.co.id",
    },
    license_info={
        "name": "Proprietary",
        "url": "https://dewiaditya.co.id",
    },
    openapi_tags=[
        {"name": "auth", "description": "Authentication & session management"},
        {"name": "rahaza-master", "description": "Master data: employees, departments, shifts, lines"},
        {"name": "rahaza-payroll", "description": "Payroll profiles, runs, payslips, allowances"},
        {"name": "rahaza-salary", "description": "Salary adjustments & raise approval workflow"},
        {"name": "rahaza-attendance", "description": "Attendance events & overtime requests"},
        {"name": "rahaza-production", "description": "Production: models, BOM, work orders, WIP"},
        {"name": "rahaza-inventory", "description": "Materials, stock, movements, material issues"},
        {"name": "rahaza-journals", "description": "General Ledger journal entries"},
        {"name": "rahaza-accounting", "description": "COA, periods, cost centers, bank recon"},
        {"name": "rahaza-ar", "description": "Accounts Receivable: invoices, payments"},
        {"name": "rahaza-ap", "description": "Accounts Payable: invoices, disbursements"},
        {"name": "dewi-kpi", "description": "KPI periods, questions, submissions, results"},
        {"name": "dewi-okr", "description": "OKR tracker: objectives, key results"},
        {"name": "dewi-hr", "description": "HR AI features, training, peer feedback"},
        {"name": "marketing", "description": "KOL management, products, content calendar"},
        {"name": "maklon", "description": "CMT/Maklon orders, client portal"},
        {"name": "admin", "description": "Admin: users, roles, permissions, audit log"},
        {"name": "ai-monitor", "description": "AI usage cost tracking & monitoring"},
        {"name": "health", "description": "Health check & status"},
    ],
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
)

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# ─── GLOBAL ERROR HANDLER ────────────────────────────────────────────────────
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
import uuid as _uuid_module
import traceback as _traceback

@app.middleware("http")
async def _request_id_middleware(request: Request, call_next):
    """Attach a unique request_id to every incoming request for log correlation."""
    req_id = request.headers.get('x-request-id') or _uuid_module.uuid4().hex[:12]
    request.state.request_id = req_id
    start = time.time()
    try:
        response = await call_next(request)
    except Exception as exc:
        # Catch escaping exceptions (should rarely happen since handlers exist)
        logger.error(
            f"[{req_id}] uncaught {request.method} {request.url.path} {type(exc).__name__}: {exc}",
            exc_info=True
        )
        response = JSONResponse(
            {"detail": "Internal server error", "request_id": req_id},
            status_code=500,
        )
    duration_ms = round((time.time() - start) * 1000, 1)
    response.headers['x-request-id'] = req_id
    response.headers['x-response-time-ms'] = str(duration_ms)
    # Log slow requests (>1s) for perf monitoring
    if duration_ms > 1000:
        logger.warning(f"[{req_id}] SLOW {request.method} {request.url.path} {duration_ms}ms status={response.status_code}")
    return response

@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    req_id = getattr(request.state, 'request_id', '-')
    # FASE 19: `str(exc.detail)` DULU mengubah detail terstruktur menjadi repr Python
    # (`\"{'error': ..., 'code': ...}\"`) sehingga klien tak bisa membaca kode error
    # secara mesin — mis. webhook HMAC perlu membedakan SIGNATURE_INVALID dari
    # SECRET_NOT_CONFIGURED. Detail dict/list sekarang dipertahankan apa adanya,
    # dan `code` diangkat ke level atas agar mudah dicek klien.
    detail = exc.detail
    body = {"status": exc.status_code, "request_id": req_id}
    if isinstance(detail, (dict, list)):
        body["detail"] = detail
        if isinstance(detail, dict) and isinstance(detail.get("code"), str):
            body["code"] = detail["code"]
    else:
        body["detail"] = str(detail)
    return JSONResponse(body, status_code=exc.status_code)

def _jsonable_validation_errors(errors: list) -> list:
    """Buat daftar error Pydantic AMAN untuk `json.dumps`.

    ┌─ BUG NYATA (FASE 14) ──────────────────────────────────────────────────────┐
    │ Pydantic v2 menaruh **objek exception aslinya** di `ctx["error"]` ketika    │
    │ sebuah `@field_validator` melempar `ValueError`. `exc.errors()` karena itu  │
    │ mengandung `ValueError(...)` yang TIDAK BISA di-JSON-kan, sehingga          │
    │ `JSONResponse(...)` di handler ini melempar                                │
    │     TypeError: Object of type ValueError is not JSON serializable          │
    │ → FastAPI jatuh ke handler generik → klien menerima **HTTP 500 "Internal   │
    │ server error"** padahal yang terjadi cuma input tidak valid (HTTP 422).    │
    │                                                                            │
    │ Dampaknya SISTEMIK, bukan satu endpoint: SETIAP model dengan validator      │
    │ custom terkena. Reproduksi:                                                │
    │   PUT /api/dewi/maklon/orders/<id>/status                                   │
    │   {"status":"produksi","stage_qty_update":{"cutting":-5}}   → dulu 500      │
    │ Validasinya sendiri BENAR (menolak qty negatif); yang rusak cara            │
    │ MELAPORKANNYA — dan 500 menyembunyikan alasan sebenarnya dari user.         │
    │                                                                            │
    │ Kenapa gate `adversarial_5xx` tidak menangkapnya: probe-nya mengirim tipe   │
    │ data yang salah (string di kolom angka, dll.) yang ditolak oleh validator   │
    │ BAWAAN Pydantic (ctx-nya JSON-safe), tidak pernah menyentuh validator       │
    │ CUSTOM yang melempar ValueError.                                           │
    └────────────────────────────────────────────────────────────────────────────┘

    Nilai yang tidak bisa di-JSON-kan diubah jadi `str(...)` — pesan validator
    (mis. "stage_qty_update['cutting'] tidak boleh negatif") TETAP sampai ke user
    lewat field `msg`, jadi tidak ada informasi yang hilang.
    """
    def safe(v):
        if isinstance(v, (str, int, float, bool)) or v is None:
            return v
        if isinstance(v, dict):
            return {str(k): safe(x) for k, x in v.items()}
        if isinstance(v, (list, tuple, set)):
            return [safe(x) for x in v]
        return str(v)

    return [safe(e) for e in (errors or [])]


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    req_id = getattr(request.state, 'request_id', '-')
    errors = _jsonable_validation_errors(exc.errors())
    logger.warning(f"[{req_id}] Validation error on {request.method} {request.url.path}: {errors}")
    return JSONResponse(
        {"detail": "Invalid request data", "errors": errors, "request_id": req_id},
        status_code=422,
    )

@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception):
    req_id = getattr(request.state, 'request_id', '-')
    tb = _traceback.format_exc()
    logger.error(
        f"[{req_id}] Unhandled {request.method} {request.url.path}: {type(exc).__name__}: {exc}\n{tb}"
    )
    return JSONResponse(
        {"detail": "Internal server error. Please try again later.", "request_id": req_id},
        status_code=500,
    )

# ─── STARTUP ─────────────────────────────────────────────────────────────────
# 7 Des 2026 (pengguna: "cutoff bisa di adjust tanggalnya di pengaturan") — aturan bulan Marketing berversi di-cache per
# proses (core.bulan_marketing); dimuat saat start dan disegarkan paling lama tiap 5 menit, supaya perubahan setelan di
# proses lain ikut terbaca. Gagal membaca setelan tidak pernah menggagalkan permintaan.
@app.middleware("http")
async def _bulan_marketing_segar(request: Request, call_next):
    try:
        from core import bulan_marketing as _bulan_mkt
        await _bulan_mkt.segarkan(get_db())
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[bulan_marketing] setelan tidak bisa dimuat: {e}")
    return await call_next(request)


@app.on_event("startup")
async def startup():
    await seed_initial_data()
    try:   # 7 Des 2026: aturan bulan Marketing berversi (setelan Marketing)
        from core import bulan_marketing as _bulan_mkt
        await _bulan_mkt.muat(get_db())
    except Exception as e:
        logger.warning(f"[bulan_marketing] setelan tidak bisa dimuat saat start: {e}")
    # FASE 4 (T-24): indeks dipasang oleh migrations/ensure_indexes.py; di produksi jalankan
    # sekali per deploy (deploy/update.sh) dan set ENSURE_INDEXES=0 agar boot cepat.
    if os.environ.get("ENSURE_INDEXES", "1") != "0":
        await ensure_all_indexes()
    else:
        logger.info("[index] ENSURE_INDEXES=0 — pemasangan indeks saat boot dilewati")
    # Vendor Portal indexes
    try:
        await create_vendor_portal_indexes()
    except Exception as e:
        logger.warning(f"vendor_portal indexes: {e}")
    # PT Rahaza master data seed (idempotent)
    try:
        from routes.rahaza_master import seed_rahaza_master_data
        await seed_rahaza_master_data()
        from routes.rahaza_production import seed_rahaza_production_data
        await seed_rahaza_production_data()
        # F2 — master kategori produk (K-2, 14 kategori). Idempoten: dropdown
        # kategori tidak boleh pernah kosong di container segar, sebab
        # `category_id` sekarang WAJIB valid saat membuat produk.
        from core.product_master import seed_default_categories
        await seed_default_categories(get_db())
    except Exception as e:
        logger.warning(f"Rahaza master seed: {e}")
    # Init persistent storage
    try:
        from storage import init_storage
        init_storage()
    except Exception as e:
        logger.warning(f"Storage init: {e}")
    # Start Alert Rule Engine background task (Phase 18A)
    try:
        start_alerts_bg()
        logger.info("Alert rule engine started")
    except Exception as e:
        logger.warning(f"Alert engine start failed: {e}")
    # Phase 5b: BOM data migration (idempotent — fix string versions + missing is_active)
    try:
        from routes.rahaza_bom import migrate_bom_data
        from database import get_db as _get_db
        await migrate_bom_data(_get_db())
        logger.info("BOM migration complete (string versions + is_active fixed)")
    except Exception as e:
        logger.warning(f"BOM migration: {e}")
    # Master Product cleanup: drop legacy/duplicate product collections IF EMPTY (safe)
    try:
        from database import get_db as _get_db_cleanup
        _dbc = _get_db_cleanup()
        _existing = await _dbc.list_collection_names()
        for _legacy in ("products", "product_variants", "rahaza_styles"):
            if _legacy in _existing:
                _cnt = await _dbc[_legacy].count_documents({})
                if _cnt == 0:
                    await _dbc.drop_collection(_legacy)
                    logger.info(f"🧹 Legacy product collection dropped (empty): {_legacy}")
                else:
                    logger.warning(f"Legacy collection '{_legacy}' NOT dropped — has {_cnt} docs (kept for safety)")
    except Exception as e:
        logger.warning(f"Legacy product cleanup: {e}")
    # Phase 7D: Auto-seed COA & Posting Profiles (out-of-the-box deployment)
    try:
        from database import get_db as _get_db_seed
        _db = _get_db_seed()
        
        # Auto-seed COA if empty
        coa_count = await _db.rahaza_coa_accounts.count_documents({})
        if coa_count == 0:
            logger.info("COA empty, auto-seeding...")
            from routes.rahaza_coa import seed_coa_accounts
            await seed_coa_accounts(_db)
            logger.info(f"✅ COA auto-seeded on startup ({coa_count} → {await _db.rahaza_coa_accounts.count_documents({})} accounts)")
        
        # Auto-seed Posting Profiles if empty
        pp_count = await _db.rahaza_posting_profiles.count_documents({})
        if pp_count == 0:
            logger.info("Posting Profiles empty, auto-seeding...")
            from routes.rahaza_posting_profiles import seed_posting_profiles
            await seed_posting_profiles(_db)
            logger.info(f"✅ Posting Profiles auto-seeded on startup ({pp_count} → {await _db.rahaza_posting_profiles.count_documents({})} profiles)")
        # Audit finance 2026-09-04: skema akun kanonik 4-digit (idempoten, aman diulang):
        # seed akun 4-digit yang belum ada (GRNI 2-1150, dsb), normalisasi tipe, nonaktifkan
        # legacy 3-digit tak terpakai, remap posting profile & channel mapping.
        from routes.rahaza_coa import seed_coa_accounts as _seed_coa_canon, migrate_coa_canonical
        from routes.rahaza_posting_profiles import upgrade_posting_profiles
        await _seed_coa_canon(_db)
        _rep = await migrate_coa_canonical(_db)
        _prof = await upgrade_posting_profiles(_db)
        from routes.rahaza_ar_canonical import migrate_ar_canonical
        _arc = await migrate_ar_canonical(_db)
        from core.finance_sync import sync_finance_masters
        _fs = await sync_finance_masters(_db)
        logger.info(f"Sinkron master keuangan: {_fs}")
        from core.master_sync import sync_product_masters
        _ms = await sync_product_masters(_db)
        logger.info(f"Sinkron master produk: {_ms}")
        from core.fin_statements import ensure_cash_flow_groups
        _cfg = await ensure_cash_flow_groups(_db)
        if _cfg:
            logger.info(f"Kelompok arus kas (OPR/INV/PND) diisi bawaan untuk {_cfg} akun")
        logger.info(f"COA kanonik: deactivated={len(_rep['deactivated'])} type_fixed={len(_rep['type_fixed'])} "
                    f"parent_fixed={len(_rep['parent_fixed'])} legacy_used={_rep['legacy_still_used']} "
                    f"profiles_updated={_prof['updated']} ar_canonical_updated={_arc['updated']}")
    except Exception as e:
        logger.warning(f"Phase 7D auto-seed: {e}")
    
    # Phase 4 P1: APScheduler (auto-scan-overdue daily 08:00)
    try:
        from utils.scheduler import start_scheduler
        start_scheduler()
        logger.info("APScheduler started (jobs: scan_overdue_invoices @ 08:00 Asia/Jakarta)")

        # F0.6 (2026-08-12) — job `retry_queued_imports` DIHAPUS bersama mesin impor AI
        # lama (`routes/universal_import.py`). Jalur impor resmi satu-satunya sekarang
        # `routes/marketing_data_import.py` (tanpa AI, tanpa antrean yang bisa macet),
        # jadi tidak ada sesi "queued" yang perlu di-retry berkala.
    except Exception as e:
        logger.warning(f"Scheduler start failed: {e}")
    # ── PENJAGA LIMIT FILE DESCRIPTOR MONGOD (temuan 2026-07-31) ─────────────
    # supervisord menjalankan mongod dengan soft limit nofile 1024. Saat backup/
    # restore database besar (186 koleksi), WiredTiger kena "Too many open files"
    # → WT_PANIC → mongod ABORT → restore putus separuh jalan & portal balas 500.
    # Config supervisor READ-ONLY, jadi limit dinaikkan RUNTIME saat startup dan
    # dijaga periodik (mongod bisa restart kapan saja). Detail: utils/mongod_fdlimit.py
    try:
        from utils.mongod_fdlimit import ensure_and_log as ensure_mongod_fd
        ensure_mongod_fd("startup")
        try:
            from utils.scheduler import get_scheduler as _get_sched_fd
            _sched_fd = _get_sched_fd()
            if _sched_fd is not None:
                _sched_fd.add_job(ensure_mongod_fd, "interval", minutes=5,
                                  id="mongod_fd_guard", replace_existing=True,
                                  kwargs={"context": "guard"})
                logger.info("APScheduler: mongod_fd_guard registered (interval 5m)")
        except Exception as e:
            logger.warning(f"mongod_fd_guard job registration failed: {e}")
    except Exception as e:
        logger.warning(f"mongod fd-limit guard failed: {e}")
    logger.info("CV. Dewi Aditya API started")


# FASE 4 (T-24): semua create_index pindah ke migrations/ensure_indexes.py
from migrations.ensure_indexes import ensure_all_indexes  # noqa: E402


@app.on_event("shutdown")
async def shutdown():
    try:
        stop_alerts_bg()
    except Exception:
        logging.getLogger(__name__).debug("suppressed exception", exc_info=True)
    try:
        from utils.scheduler import stop_scheduler
        stop_scheduler()
    except Exception:
        logging.getLogger(__name__).debug("suppressed exception", exc_info=True)
    client.close()

# ─── HEALTH & METRICS ────────────────────────────────────────────────────────
@app.get("/api/health", tags=["ops"])
async def health_check():
    """Health check: DB ping + uptime. Used by load balancers & monitoring."""
    db = get_db()
    db_ok = False
    db_latency_ms = None
    try:
        t0 = time.time()
        await db.command("ping")
        db_latency_ms = round((time.time() - t0) * 1000, 1)
        db_ok = True
    except Exception as e:
        logger.error(f"Health check DB ping failed: {e}")
    status = "ok" if db_ok else "degraded"
    return JSONResponse(
        {
            "status": status,
            "db": "connected" if db_ok else "unavailable",
            "db_latency_ms": db_latency_ms,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "service": "CV. Dewi Aditya API",
        },
        status_code=200 if db_ok else 503,
    )

@app.get("/api/metrics", tags=["ops"])
async def metrics():
    """Snapshot metrik untuk dashboard monitoring — PUBLIK by-design.

    Didaftarkan di `scripts/lib/public_endpoints.py` (keputusan user 2026-07-26):
    scraper Prometheus/Grafana tidak bisa membawa JWT user. Aman karena isinya
    **hanya agregat** — jumlah dokumen per koleksi + timestamp; tidak ada PII,
    tidak ada dokumen mentah, tidak ada nilai uang. Sifat itu DIBUKTIKAN ulang
    tiap run oleh `assert_no_sensitive_payload()` di `scripts/verify_fase19_audit.py`,
    jadi kalau suatu hari ada yang menambahkan field sensitif di sini, gate merah.
    """
    db = get_db()
    try:
        counts = {}
        for col in ["production_pos", "production_jobs", "rahaza_employees", "rahaza_material_issues",
                    "rahaza_payroll_runs", "rahaza_attendance_events", "rahaza_purchase_orders"]:
            counts[col] = await db[col].estimated_document_count()
        return {"status": "ok", "collections": counts, "timestamp": datetime.now(timezone.utc).isoformat()}
    except Exception as e:
        # Endpoint PUBLIK: JANGAN membocorkan `str(e)` (nama host DB / query internal).
        logger.error(f"/api/metrics gagal: {e}")
        return JSONResponse({"status": "error"}, status_code=503)

# ─── REQUEST TIMING & LOGGING MIDDLEWARE ─────────────────────────────────────
@app.middleware("http")
async def request_logging_middleware(request: Request, call_next):
    t0 = time.time()
    response = await call_next(request)
    dur_ms = round((time.time() - t0) * 1000, 1)
    # Log slow requests (> 2s) and all errors
    if dur_ms > 2000 or response.status_code >= 500:
        logger.warning(
            f"[{response.status_code}] {request.method} {request.url.path} "
            f"— {dur_ms}ms client={getattr(request.client, 'host', 'unknown')}"
        )
    return response

# ─── RATE LIMITING MIDDLEWARE ────────────────────────────────────────────────
# MongoDB-backed rate limiter — multi-worker/multi-pod safe
# Collection: rate_limit_buckets, TTL index on expire_at auto-cleans records
# Tiered: auth=10/min, AI=20/min, general=300/min

_RL_TIERS = [
    # 2026-08-07 — dinaikkan 10 → 30. Batas 10/menit per IP membuat satu kantor
    # (banyak staf di belakang satu IP publik) saling memblokir saat jam masuk,
    # dan membuat skrip seed/uji internal gagal 429. Perlindungan sesungguhnya
    # ada di `routes/auth_routes._check_brute_force` (5 gagal/15 menit per
    # IP+email, 20 gagal/60 menit per email) yang menghitung KEGAGALAN, bukan
    # semua percobaan.
    ("/api/auth/login",              30,  60),   # brute-force guard (lapis 1)
    ("/api/rahaza/ai",               20,  60),   # AI cost guard
    ("/api/rahaza/hr/reports",       60,  60),   # report generation
    ("/api/marketing/import/upload", 10,  60),   # file upload guard
    ("/api/marketing/import",        20,  60),   # AI analyze + preview guard
    (None,                          300,  60),   # default
]

async def _get_rl_count(db, key: str, window: int, now: float) -> int:
    """Return request count for key in the past `window` seconds."""
    cutoff = datetime.fromtimestamp(now - window, tz=timezone.utc)
    return await db.rate_limit_buckets.count_documents({"key": key, "ts": {"$gte": cutoff}})

async def _record_rl_hit(db, key: str, window: int, now: float):
    """Record a new request hit and set TTL for auto-cleanup."""
    ts = datetime.fromtimestamp(now, tz=timezone.utc)
    expire_at = datetime.fromtimestamp(now + window + 5, tz=timezone.utc)
    await db.rate_limit_buckets.insert_one({"key": key, "ts": ts, "expire_at": expire_at})

@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    # In K8s/proxy environments, real client IP is in X-Forwarded-For header
    forwarded_for = request.headers.get("X-Forwarded-For")
    if forwarded_for:
        client_ip = forwarded_for.split(",")[0].strip()
    else:
        client_ip = getattr(request.client, "host", "unknown")
    path = request.url.path
    now = time.time()

    # Panggilan internal (skrip seed/maintenance/health-check) datang dari
    # loopback TANPA X-Forwarded-For; trafik pengguna selalu lewat ingress dan
    # PASTI membawa X-Forwarded-For. Jadi loopback-tanpa-XFF aman dibebaskan
    # supaya seeding/uji tidak terkena 429.
    if not forwarded_for and client_ip in ("127.0.0.1", "::1", "localhost"):
        return await call_next(request)

    # Pick tier
    max_req, window = 300, 60
    for prefix, limit, win in _RL_TIERS:
        if prefix is None or path.startswith(prefix):
            max_req, window = limit, win
            break

    key = f"{client_ip}:{path[:30]}"
    try:
        db = get_db()
        count = await _get_rl_count(db, key, window, now)
        if count >= max_req:
            return JSONResponse(
                {"error": f"Rate limit exceeded. Max {max_req} req/{window}s per IP."},
                status_code=429,
            )
        await _record_rl_hit(db, key, window, now)
    except Exception as e:
        # Fail open — if MongoDB is unavailable, don't block requests
        logger.warning(f"Rate limiter error (fail-open): {e}")
    return await call_next(request)

# ─── SLOW REQUEST LOGGING ────────────────────────────────────────────────────
# Logs any request that takes > SLOW_THRESHOLD_MS milliseconds
SLOW_THRESHOLD_MS = 500  # warn if endpoint takes > 500ms

@app.middleware("http")
async def slow_request_logger(request: Request, call_next):
    t0 = time.time()
    response = await call_next(request)
    elapsed_ms = (time.time() - t0) * 1000
    if elapsed_ms > SLOW_THRESHOLD_MS:
        logger.warning(
            f"[SLOW] {request.method} {request.url.path} "
            f"— {elapsed_ms:.0f}ms (threshold: {SLOW_THRESHOLD_MS}ms)"
        )
    return response
# Domain routers (active after PT Rahaza cleanup — Stage A Phase 1)
from routes.auth_routes import router as auth_router
from routes.master_data import router as master_data_router
# ── Fase 2 Adopsi SOMMERVILLE: engine produksi/maklon (port dari sommerville-adopt) ──
from routes.production_pos import router as production_pos_router
from routes.production_po_detail import router as production_po_detail_router  # Tahap 9 (po)
from routes.vendor_shipment import router as vendor_shipment_router
from routes.cmt_override_routes import router as cmt_override_router
from routes.production_execution import router as production_execution_router
from routes.exceptions import router as production_exceptions_router
from routes.buyer_shipment import router as buyer_shipment_router
from routes.production_maklon_bridge import router as maklon_bridge_router
from routes.production_stage_tracking import router as production_stage_tracking_router
from routes.production_internal_adapter import router as production_internal_adapter_router
from routes.maklon_client_tracking import router as maklon_client_tracking_router
from routes.maklon_seed import router as maklon_seed_router
# Session #11.16 Phase D — routes.finance entirely DELETED (was stub-only after Phase B).
# All endpoints (`/api/invoices`, `/api/payments`, `/api/invoice-adjustments`,
# `/api/invoice-edit-requests`, `/api/accounts-payable`, `/api/accounts-receivable`,
# `/api/financial-recap`) now return 404 router-level. SSOTs: /api/rahaza/ar/*,
# /api/rahaza/ap/*, /api/dewi/maklon/billing/*.
from routes.admin import router as admin_router
from routes.dashboard_routes import router as dashboard_router
# Restores backend for live Finance module `fin-approval` (ApprovalModule.jsx).
# Fixes BUG-FE-CONTRACT-3: `/api/invoice-edit-requests[/{id}/approve|reject]` was 404.
from routes.invoice_edit_requests import router as invoice_edit_requests_router
# P2 Refactor (Session #12): operations.py RETIRED — split into focused sub-modules (deprecated accessories REMOVED)
# Sprint A.0: Re-enable operations.py for deprecated accessory NOOP endpoints
from routes.operations import router as operations_router
from routes.operations_reminders import router as operations_reminders_router
from routes.operations_serials import router as operations_serials_router
from routes.operations_reports import router as operations_reports_router
from routes.operations_import import router as operations_import_router
from routes.operations_excel import router as operations_excel_router
from routes.operations_pdf import router as operations_pdf_router
from routes.operations_pdf_configs import router as operations_pdf_configs_router
from routes.pdf_document_settings import router as pdf_document_settings_router
from routes.pdf_templates import router as pdf_templates_router
from routes.document_number_configs import router as document_number_configs_router
from routes.file_storage import router as file_router
from routes.websocket import router as ws_router
# Session 25 — Hard Unification: warehouse legacy router REMOVED from includes.
# Frontend already uses /api/wms/legacy/* (bridge router) since Session 21.
# Collections (warehouse_locations, warehouse_stock, etc.) still used via bridge.
# File routes/warehouse.py kept for reference — do NOT re-include without migration plan.
from routes.warehouse import router as warehouse_router  # Phase 8A: Re-enabled for asset capitalization
# FASE 4: finishing & qc (engine template lama, dead code D5) → routes/_archive/rahaza_multistage/
from routes.rahaza_master import router as rahaza_master_router
from routes.rahaza_production import router as rahaza_production_router
from routes.rahaza_orders import router as rahaza_orders_router
from routes.rahaza_bom import router as rahaza_bom_router
from routes.rahaza_variants import router as rahaza_variants_router  # Fase 2: Colors + Model Variants + SKU
from routes.rahaza_sku_prices import router as rahaza_sku_prices_router  # 2026-11-09: harga jual resmi per SKU
from routes.rahaza_product_categories import router as rahaza_product_categories_router  # F2: Master Kategori Produk
from routes.rahaza_material_requirements import router as rahaza_material_requirements_router  # Fase 5: MRP-lite agregasi kebutuhan material
from routes.product_costing import router as product_costing_router  # 2026-08-23: HPP per potong & per model
from routes.production_sewing_cost import router as production_sewing_cost_router  # sesi #34: biaya jahit SPK + HPP batch FIFO
from routes.marketing_kol_incentive import router as marketing_kol_incentive_router  # sesi #34: insentif & tipe kreator
from routes.marketing_settings import router as marketing_settings_router  # 7 Des 2026: setelan bulan Marketing
from routes.marketing_incentive import router as marketing_incentive_router  # 7 Des 2026: insentif & bonus Marketing
from routes.rnd_product_viewer import router as rnd_product_viewer_router  # sesi #34: viewer produk final RnD + status SSOT
from routes.marketing_creator_weekly_report import router as marketing_creator_weekly_report_router  # sesi #35: rapor kreator mingguan
# FASE 4 (E10 DELETE): rahaza_work_orders & rahaza_execution → routes/_archive/rahaza_multistage/
from routes.rahaza_inventory import router as rahaza_inventory_router
from routes.rahaza_attendance import router as rahaza_attendance_router
from routes.rahaza_attendance_sessions import router as rahaza_attendance_sessions_router
from routes.rahaza_attendance_permits import router as rahaza_attendance_permits_router
from routes.rahaza_payroll_allowances import router as rahaza_payroll_allowances_router
from routes.rahaza_payroll_settings import router as rahaza_payroll_settings_router
from routes.rahaza_payroll_aturan import router as rahaza_payroll_aturan_router  # 30 Nov 2026: aturan kehadiran & potongan
from routes.rahaza_payroll_profiles import router as rahaza_payroll_profiles_router
from routes.rahaza_payroll_runs import router as rahaza_payroll_runs_router
from routes.rahaza_payroll_payslips import router as rahaza_payroll_payslips_router
from routes.rahaza_finance import router as rahaza_finance_router
from routes.rahaza_hpp import router as rahaza_hpp_router
from routes.rahaza_reports import router as rahaza_reports_router
from routes.rahaza_notifications import router as rahaza_notifications_router
from routes.notifications_unified import router as notifications_unified_router  # P3 TD-010
from routes.rahaza_audit import router as rahaza_audit_router
from routes.rahaza_shipments import router as rahaza_shipments_router
from routes.rahaza_next_actions import router as rahaza_next_actions_router
from routes.rahaza_setup import router as rahaza_setup_router
# FASE 4 (E10 DELETE): rahaza_bundles* → routes/_archive/rahaza_multistage/
from routes.rahaza_alerts import (
    router as rahaza_alerts_router,
    start_background_task as start_alerts_bg,
    stop_background_task as stop_alerts_bg,
)
# FASE 4 (E10 DELETE): andon, tv, aps, aps_scheduler, oee, rework → routes/_archive/rahaza_multistage/
from routes.rahaza_sop import router as rahaza_sop_router
# Phase F1 — Accounting Core
from routes.rahaza_coa import router as rahaza_coa_router
from routes.coa_auto import router as coa_auto_router  # Phase 5 — Auto-COA subledger
from routes.rahaza_journals import router as rahaza_journals_router
from routes.rahaza_fin_reports import router as rahaza_fin_reports_router
from routes.rahaza_opening_balance import router as rahaza_opening_balance_router
from routes.rahaza_journal_import import router as rahaza_journal_import_router  # 2026-09-24: impor jurnal Excel
from routes.master_sync import router as master_sync_router
from routes.master_fill import router as master_fill_router
from routes.rahaza_periods import router as rahaza_periods_router
# Phase F2 — Auto-posting profiles
from routes.rahaza_posting_profiles import router as rahaza_posting_profiles_router
# Admin / Demo Data utilities
from routes.rahaza_admin import router as rahaza_admin_router
# Phase 21 — Decision Support & Quality Metrics
# FASE 4 (E10 DELETE): rahaza_qc_v2 (qc_events+defect_codes), rahaza_backlog,
# rahaza_line_monitoring → routes/_archive/rahaza_multistage/
from routes.rahaza_downtime import router as rahaza_downtime_router
# Staff Self-Service Portal
from routes.rahaza_self import router as rahaza_self_router
# Phase 20C — AI Layer
from routes.rahaza_ai import router as rahaza_ai_router
from routes.portal_assistant_routes import router as portal_assistant_router
from routes.doc_numbering import router as doc_numbering_router
from routes.doc_numbering import policy_router as doc_number_policy_router  # FASE G
from routes.production_dashboard import router as production_dashboard_router
# Phase 22A — Supervisor & PPIC Power Tools
# FASE 4 (E10 DELETE): rahaza_material_reservation (per-WO), rahaza_lkp → _archive/rahaza_multistage/
from routes.rahaza_shift_handover import router as rahaza_shift_handover_router
# Sprint 2.1 — Purchase Orders
from routes.rahaza_po import router as rahaza_po_router
# Sprint 2.3 — Leave Management
from routes.rahaza_leave import router as rahaza_leave_router
# Sprint 3.1 — HR Reports
from routes.rahaza_sprint22 import router as rahaza_sprint22_router
# Sprint 42 — Smart Auto-Attendance (Selfie+AI, WebAuthn, ZKTeco, Approval Queue)
from routes.rahaza_auto_attendance import router as rahaza_auto_attendance_router

# NOTE: legacy routers removed for PT Rahaza rebuild:
#   buyer_portal, retail, distribution, shipments, rnd, cutting
# These flows are not relevant for in-house knit manufacturer.

# ── FASE 2.2 (T-01): gerbang peran level router ──────────────────────────────
# Peran EKSTERNAL (vendor/cmt_vendor/buyer/klien_maklon) ditolak di SEMUA router
# internal; router yang memang sadar-vendor/klien (punya scope vendor_id / portal
# klien) dan router umum (notifikasi, berkas, ws) dibiarkan menjaga dirinya sendiri.
# Peran portal marketing (pic_toko/marketing_kol/cs_staff) tambahan ditolak pada
# domain keuangan, produksi, gudang, R&D, dan admin. Inventaris: scripts/audit_authz.py.
from fastapi import Depends as _Depends
from core.authz import deny_roles as _deny_roles, EXTERNAL_ROLES as _EXT_ROLES, MARKETING_PORTAL_ROLES as _MKT_ROLES
_DENY_EXTERNAL = [_Depends(_deny_roles(*_EXT_ROLES))]
_DENY_EXTERNAL_AND_MKT = [_Depends(_deny_roles(*_EXT_ROLES, *_MKT_ROLES))]
# Router yang sudah sadar-vendor/klien (menjaga peran eksternal sendiri) tetapi tidak untuk peran marketing.
_DENY_MKT = [_Depends(_deny_roles(*_MKT_ROLES))]

# ── 2026-11-02 (audit No.57) — gerbang portal pemilik data + penjaga per-path ──
# Data HR AI / AI Business / Dashboard Eksekutif dulu terbuka untuk SEMUA peran
# internal (hanya `require_auth`). Gerbangnya memakai SSOT `require_portal`
# (PORTAL_ACCESS + roles.portals + izin; superadmin/admin/owner selalu lolos).
from routes.shared import require_portal_dep as _require_portal_dep


def _on_paths(dep, only=(), skip=()):
    """Jalankan `dep` hanya untuk route tertentu pada router campuran.

    Dipakai bila satu router memuat endpoint dengan pemilik berbeda (mis.
    dashboard_router memuat /api/vendor/dashboard milik portal vendor CMT).
    `only`/`skip` = path template route (persis seperti di dekorator).
    """
    only_set, skip_set = set(only), set(skip)

    async def _dep(request: Request):
        route = request.scope.get("route")
        path = getattr(route, "path", None) or request.url.path
        if path in skip_set or (only_set and path not in only_set):
            return
        await dep(request)
    _dep.__name__ = f"on_paths[{getattr(dep, '__name__', 'dep')}]"
    return _dep


# dashboard_router: /api/vendor/dashboard SAH dipakai portal vendor CMT
# (VendorDashboard.jsx) → dikecualikan dari tolak-eksternal; /api/dashboard
# (Dashboard Eksekutif: revenue, AR, AP) khusus pemegang Portal Manajemen.
_DASHBOARD_GUARD = [
    _Depends(_on_paths(_deny_roles(*_EXT_ROLES), skip=("/api/vendor/dashboard",))),
    _Depends(_on_paths(_require_portal_dep("management"), only=("/api/dashboard",))),
]
# rahaza_reports_router: ringkasan payroll (total bruto/potongan/neto run terakhir)
# khusus pemegang portal Manajemen/SDM/Keuangan; endpoint lain cukup tolak-eksternal.
_REPORTS_GUARD = _DENY_EXTERNAL + [
    _Depends(_on_paths(_require_portal_dep("management", "hr", "finance"),
                       only=("/api/rahaza/management/payroll-summary",))),
]
# rahaza_payroll_payslips_router: peran marketing (pic_toko/marketing_kol/cs_staff) tetap
# ditolak untuk daftar/detail/bundel slip, KECUALI unduh PDF slip miliknya sendiri
# (swalayan Portal Saya; handler memeriksa kepemilikan lewat employee_identity).
_PAYSLIPS_GUARD = _DENY_EXTERNAL + [
    _Depends(_on_paths(_deny_roles(*_MKT_ROLES), skip=("/api/rahaza/payslips/{pid}/pdf",))),
]
# dewi_kasbon_router: 2026-11-07 (Tahap 7, keputusan owner) — peran marketing juga karyawan: boleh mengajukan,
# melihat, dan membatalkan kasbon MILIKNYA di Portal Saya (handler hanya mengembalikan/menerima milik sendiri
# untuk peran non-HR/Keuangan). Review HR, pencairan, angsuran, statistik tetap ditolak untuk peran marketing.
_KASBON_GUARD = _DENY_EXTERNAL + [
    _Depends(_on_paths(_deny_roles(*_MKT_ROLES), skip=(
        "/api/dewi/kasbon/requests", "/api/dewi/kasbon/my-requests", "/api/dewi/kasbon/requests/{req_id}",
        "/api/dewi/kasbon/requests/{req_id}/cancel"))),
]

# Register all active routers
app.include_router(auth_router)
app.include_router(master_data_router, dependencies=_DENY_MKT)
app.include_router(production_pos_router, dependencies=_DENY_MKT)
app.include_router(production_po_detail_router, dependencies=_DENY_MKT)  # Tahap 9 (po)
app.include_router(vendor_shipment_router, dependencies=_DENY_MKT)
app.include_router(cmt_override_router, dependencies=_DENY_MKT)
app.include_router(production_execution_router, dependencies=_DENY_MKT)
app.include_router(production_exceptions_router, dependencies=_DENY_MKT)
app.include_router(buyer_shipment_router, dependencies=_DENY_MKT)
app.include_router(maklon_bridge_router, dependencies=_DENY_MKT)
app.include_router(production_stage_tracking_router, dependencies=_DENY_MKT)
app.include_router(production_internal_adapter_router, dependencies=_DENY_MKT)
app.include_router(maklon_client_tracking_router, dependencies=_DENY_MKT)
app.include_router(maklon_seed_router, dependencies=_DENY_MKT)
# Session #11.16 Phase D — finance_router REMOVED (file deleted, was stub-only after Phase B).
app.include_router(admin_router, dependencies=_DENY_EXTERNAL_AND_MKT)
from routes.access_sync import router as access_sync_router
app.include_router(access_sync_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(invoice_edit_requests_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(dashboard_router, dependencies=_DASHBOARD_GUARD)  # 2026-11-02 audit No.57
# P2 Refactor: operations.py split — include all sub-routers (deprecated accessories omitted)
# Sprint A.0: Re-enable operations_router for deprecated accessory NOOP endpoints
app.include_router(operations_router, dependencies=_DENY_EXTERNAL)
app.include_router(operations_reminders_router)
app.include_router(operations_serials_router)
app.include_router(operations_reports_router)
app.include_router(operations_import_router)
app.include_router(operations_excel_router, dependencies=_DENY_EXTERNAL)
app.include_router(operations_pdf_router)
app.include_router(operations_pdf_configs_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(pdf_document_settings_router, dependencies=_DENY_EXTERNAL_AND_MKT)
# SESI #19 — layar SATU PINTU "PDF & Kop Surat" (menggantikan dua layar di atas)
app.include_router(pdf_templates_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(document_number_configs_router, dependencies=_DENY_EXTERNAL)  # T-01 2.5
app.include_router(file_router)
app.include_router(ws_router)
# warehouse_router REMOVED — Session 25 Hard Unification (use /api/wms/legacy/* via wms_legacy_router)
# FASE 4: finishing_router & qc_router diarsip (dead code D5)
app.include_router(rahaza_master_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(rahaza_production_router, dependencies=_DENY_MKT)
app.include_router(rahaza_orders_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(rahaza_bom_router, dependencies=_DENY_MKT)
app.include_router(rahaza_variants_router)  # Fase 2: Colors + Model Variants + SKU
app.include_router(rahaza_sku_prices_router, dependencies=_DENY_EXTERNAL_AND_MKT)  # 2026-11-09: harga jual resmi per SKU (B2)
app.include_router(rahaza_product_categories_router)  # F2: Master Kategori Produk (K-2)
app.include_router(rahaza_material_requirements_router, dependencies=_DENY_EXTERNAL_AND_MKT)  # Fase 5: MRP-lite agregasi kebutuhan material
app.include_router(product_costing_router, dependencies=_DENY_MKT)  # 2026-08-23: HPP per potong & per model (/api/costing)
app.include_router(production_sewing_cost_router, dependencies=_DENY_EXTERNAL_AND_MKT)  # sesi #34: biaya jahit SPK per SKU/pcs + HPP batch FIFO
app.include_router(marketing_kol_incentive_router, dependencies=_DENY_EXTERNAL)  # sesi #34: insentif kreator per pcs + periode 3 bulan
app.include_router(marketing_settings_router, dependencies=_DENY_EXTERNAL)  # 7 Des 2026: bulan Marketing mulai tanggal berapa (berversi)
app.include_router(marketing_incentive_router, dependencies=_DENY_EXTERNAL)  # 7 Des 2026: insentif & bonus Marketing (skema, hitung, setujui)
app.include_router(rnd_product_viewer_router, dependencies=_DENY_EXTERNAL_AND_MKT)  # sesi #34: katalog produk final RnD + status sync marketing/produksi
app.include_router(marketing_creator_weekly_report_router, dependencies=_DENY_EXTERNAL)  # sesi #35: rapor kreator mingguan (7 hari bergulir)
# FASE 4: rahaza_work_orders_router & rahaza_execution_router diarsip (E10 DELETE)
app.include_router(rahaza_inventory_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(rahaza_attendance_router, dependencies=_DENY_EXTERNAL)
app.include_router(rahaza_attendance_sessions_router, dependencies=_DENY_EXTERNAL)  # FASE 15: istirahat & izin keluar/masuk
app.include_router(rahaza_attendance_permits_router, dependencies=_DENY_EXTERNAL)  # FASE 16: persetujuan izin + export rekap
app.include_router(rahaza_payroll_allowances_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(rahaza_payroll_settings_router, dependencies=_DENY_EXTERNAL_AND_MKT)  # FASE 15: aturan potongan terlambat & bonus kehadiran
app.include_router(rahaza_payroll_aturan_router, dependencies=_DENY_EXTERNAL_AND_MKT)  # 30 Nov 2026: aturan kehadiran & potongan per kelompok
app.include_router(rahaza_payroll_profiles_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(rahaza_payroll_runs_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(rahaza_payroll_payslips_router, dependencies=_PAYSLIPS_GUARD)  # 2026-11-02: PDF slip sendiri utk peran marketing
app.include_router(rahaza_finance_router, dependencies=_DENY_EXTERNAL_AND_MKT)
from routes.rahaza_payment_receipt import router as rahaza_payment_receipt_router  # noqa: E402
app.include_router(rahaza_payment_receipt_router, dependencies=_DENY_MKT)
# Tahap 8 fase 2: Transaksi & Saldo antar CV (Portal Keuangan)
from routes.rahaza_intercompany import router as rahaza_intercompany_router  # noqa: E402
app.include_router(rahaza_intercompany_router, dependencies=_DENY_MKT)
app.include_router(rahaza_hpp_router, dependencies=_DENY_MKT)
app.include_router(rahaza_reports_router, dependencies=_REPORTS_GUARD)  # 2026-11-02 audit No.57: vendor CMT baca AR/payroll
app.include_router(notifications_unified_router)  # Must come before rahaza_notifications to win path race
app.include_router(rahaza_notifications_router)
app.include_router(rahaza_audit_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(rahaza_shipments_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(rahaza_next_actions_router, dependencies=_DENY_EXTERNAL)
app.include_router(rahaza_setup_router, dependencies=_DENY_EXTERNAL_AND_MKT)
# FASE 4: bundles, andon, tv, aps, aps_scheduler, oee, rework diarsip (E10 DELETE)
app.include_router(rahaza_alerts_router, dependencies=_DENY_EXTERNAL)
app.include_router(rahaza_sop_router, dependencies=_DENY_EXTERNAL)
# Phase F1 — Accounting Core
app.include_router(rahaza_coa_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(coa_auto_router, dependencies=_DENY_MKT)  # Phase 5 — Auto-COA subledger + posting integration
app.include_router(rahaza_journals_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(rahaza_fin_reports_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(rahaza_opening_balance_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(rahaza_journal_import_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(master_sync_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(master_fill_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(rahaza_periods_router, dependencies=_DENY_EXTERNAL_AND_MKT)
# Phase F2 — Auto-posting profiles
app.include_router(rahaza_posting_profiles_router, dependencies=_DENY_EXTERNAL_AND_MKT)
# Admin / Demo Data utilities
app.include_router(rahaza_admin_router, dependencies=_DENY_EXTERNAL_AND_MKT)
# Phase 21 — Decision Support & Quality Metrics
# FASE 4: qc_v2, backlog, line_monitoring diarsip (E10 DELETE)
app.include_router(rahaza_downtime_router, dependencies=_DENY_EXTERNAL_AND_MKT)
# Staff Self-Service Portal
app.include_router(rahaza_self_router, dependencies=_DENY_EXTERNAL)
# Phase 20C — AI Layer
app.include_router(rahaza_ai_router, dependencies=_DENY_EXTERNAL)
app.include_router(portal_assistant_router)
app.include_router(doc_numbering_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(doc_number_policy_router, dependencies=_DENY_EXTERNAL_AND_MKT)  # FASE G: form dokumen baca mode nomor
app.include_router(production_dashboard_router, dependencies=_DENY_MKT)
# Phase 22A — Supervisor & PPIC Power Tools
# FASE 4: material_reservation (per-WO) & lkp diarsip (E10 DELETE)
app.include_router(rahaza_shift_handover_router, dependencies=_DENY_EXTERNAL_AND_MKT)
# Sprint 2.1 — Purchase Orders
app.include_router(rahaza_po_router, dependencies=_DENY_EXTERNAL)
# Sprint 2.3 — Leave Management
app.include_router(rahaza_leave_router, dependencies=_DENY_EXTERNAL)
# Sprint 3.1 — HR Reports
from routes.rahaza_hr_reports import router as rahaza_hr_reports_router
app.include_router(rahaza_hr_reports_router, dependencies=_DENY_EXTERNAL)
# Sprint 22 — Supervisor Power Tools
app.include_router(rahaza_sprint22_router, dependencies=_DENY_EXTERNAL_AND_MKT)
# Sprint 42 — Smart Auto-Attendance
app.include_router(rahaza_auto_attendance_router, dependencies=_DENY_EXTERNAL)
# Production Calendar (Phase 22B)
from routes.rahaza_production_calendar import router as rahaza_production_calendar_router
app.include_router(rahaza_production_calendar_router, dependencies=_DENY_EXTERNAL_AND_MKT)
# Demo Seed
# FASE 5 (AD-4): rahaza_demo_seed diarsip — seeder final: POST /api/seed/maklon-full
from routes.rahaza_styles import router as rahaza_styles_router
app.include_router(rahaza_styles_router, dependencies=_DENY_MKT)

# Sprint 27 — AQL Sampling Calculator
from routes.rahaza_aql import router as rahaza_aql_router
app.include_router(rahaza_aql_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# Integration Settings (API Key management)
from routes.rahaza_integrations import router as rahaza_integrations_router
app.include_router(rahaza_integrations_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# Production Wizard (Automation P0)
# FASE 4: rahaza_wizard diarsip (E10 DELETE — pembuat WO+bundles engine lama)

# ─── CV. Dewi Aditya — Fase 2 & 3 Routes ─────────────────────────────────────
# Fase 2: Cutting & CMT Management
# FASE 4: dewi_cutting diarsip (E10 DELETE — cutting requests/batches engine lama)

# BACKLOG-C: 4 router CMT LEGACY di-ARSIP (routes/_archive/) — FE sudah redirect
# (moduleRegistry O1.1/O1.2: prod-cmt→vendor-admin, cmt-progress→wms-cmt-dispatches,
# do-management→wms-cmt-dispatches). SSOT dispatch = wh_cmt_dispatches.
# Yang TETAP AKTIF: dewi_cmt_lifecycle (vendor portal), dewi_cmt_packing
# (ProductionDashboardOverview), dewi_cmt_component_requests.
# from routes.dewi_cmt import router as dewi_cmt_router                       # ARCHIVED
# from routes.dewi_cmt_progress import router as dewi_cmt_progress_router     # ARCHIVED
# from routes.dewi_cmt_seed import router as dewi_cmt_seed_router             # ARCHIVED
# from routes.dewi_cmt_delivery_orders import router as dewi_cmt_do_router    # ARCHIVED

# ── Production-Maklon Overhaul — New Routes ────────────────────────────────────

# Fase 3: Portal Maklon
from routes.dewi_maklon import router as dewi_maklon_router
app.include_router(dewi_maklon_router, dependencies=_DENY_MKT)

# Maklon PO (New — Production-Maklon Overhaul)
from routes.dewi_maklon_pos import router as dewi_maklon_pos_router
app.include_router(dewi_maklon_pos_router, dependencies=_DENY_MKT)

# Phase M1: Buyer Catalog (Master Artikel Buyer Maklon)
from routes.dewi_maklon_buyer_catalog import router as dewi_maklon_buyer_catalog_router
app.include_router(dewi_maklon_buyer_catalog_router, dependencies=_DENY_MKT)

# Phase M2.2: BOM Template per Buyer Catalog (versioned)
from routes.dewi_maklon_bom_templates import router as dewi_maklon_bom_templates_router
app.include_router(dewi_maklon_bom_templates_router, dependencies=_DENY_MKT)

# Maklon PO 360° View Aggregator (Phase 25 — P2 Workflow Consolidation #1)
from routes.dewi_maklon_po_360 import router as dewi_maklon_po_360_router
app.include_router(dewi_maklon_po_360_router, dependencies=_DENY_MKT)

# CMT Permak / Rework (Maklon Revamp M1 — rework mengurangi FG, canonical progress)
from routes.dewi_cmt_permak import router as dewi_cmt_permak_router
app.include_router(dewi_cmt_permak_router, dependencies=_DENY_MKT)

# CMT KEJAR + Dashboard Owner (Maklon CMT Operasional — Fase 2, read-only aggregation)
from routes.cmt_kejar import router as cmt_kejar_router
app.include_router(cmt_kejar_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# Tahap 9 (pantau): Pantau Produksi + Laporan Selisih — satu layar dua portal, satu sumber angka (read-only)
from routes.pantau_produksi import router as pantau_produksi_router
app.include_router(pantau_produksi_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# Skill Merchandiser (12 Nov 2026, K-M1..K-M10): laju jual, stok perkiraan, WIP, minggu persediaan — read-only
from routes.merchandiser import router as merchandiser_router
app.include_router(merchandiser_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# CMT INTAKE — Potongan Masuk (batch) + Cek Seri dobel (Maklon CMT Operasional — Fase 3, read-only)
from routes.cmt_intake import router as cmt_intake_router
app.include_router(cmt_intake_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# CMT BELANJA — Rekap Aksesoris (po_accessories + BOM×qty) + Kapasitas CMT (Maklon CMT Operasional — Fase 4, read-only)
from routes.cmt_belanja import router as cmt_belanja_router
app.include_router(cmt_belanja_router, dependencies=_DENY_MKT)

# CMT RECON — Rekonsiliasi dispatch maklon(pcs) vs WMS(meter) + deteksi split-brain (Maklon CMT Operasional — Fase 5, read-only)
from routes.cmt_recon import router as cmt_recon_router
app.include_router(cmt_recon_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# SESI #33 — RIWAYAT HARGA BARANG (semua jenis material) + DAFTAR BELANJA MINGGUAN
# (usul beli dari ambang minimum → Permintaan Pengadaan). Prefix sendiri supaya
# tidak menabrak kontrak urutan route `/api/rahaza/materials/{id}` (gate INV-F24).
from routes.rahaza_material_costs import router as rahaza_material_costs_router
app.include_router(rahaza_material_costs_router, dependencies=_DENY_EXTERNAL_AND_MKT)
from routes.rahaza_shopping_list import router as rahaza_shopping_list_router
app.include_router(rahaza_shopping_list_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# HR Approval Inbox Aggregator (Phase 26 — P2 Workflow Consolidation #2)
from routes.hr_approval_inbox import router as hr_approval_inbox_router
app.include_router(hr_approval_inbox_router, dependencies=_DENY_EXTERNAL)
from routes.approval_badge import router as approval_badge_router
app.include_router(approval_badge_router, dependencies=_DENY_EXTERNAL)

# AP Invoice from GR + 3-way Match Dashboard (Phase 27 — P2P Flow Completion)
from routes.rahaza_ap_from_gr import router as rahaza_ap_from_gr_router
app.include_router(rahaza_ap_from_gr_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# Production Control Tower (Phase 28 — P2 Workflow Consolidation #3)
from routes.production_control_tower import router as production_control_tower_router
app.include_router(production_control_tower_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# Tagihan CMT (pintu "Invoice" Portal Produksi/Maklon) — FASE IA-1 2026-07-26.
# Endpoint BACA saja; posting GL tetap lewat /api/dewi/maklon/finance/cmt-payments/{id}/post-ap.
from routes.production_cmt_billing import router as production_cmt_billing_router
app.include_router(production_cmt_billing_router, dependencies=_DENY_MKT)

# CMT Lifecycle Dashboard (Phase 29 — Cross-Module Vendor View)
from routes.dewi_cmt_lifecycle import router as dewi_cmt_lifecycle_router
app.include_router(dewi_cmt_lifecycle_router, dependencies=_DENY_MKT)

# AR 360° — Aging Matrix + Customer Statement (Phase 30 — OTC Completion)
from routes.rahaza_ar_360 import router as rahaza_ar_360_router
app.include_router(rahaza_ar_360_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# Maklon Finance Integration (Phase 4 — Fix AR/AP GL gap)
from routes.dewi_maklon_finance import router as dewi_maklon_finance_router
app.include_router(dewi_maklon_finance_router, dependencies=_DENY_MKT)
# 16 Nov 2026: posisi per CMT / per klien, bayar & terima gabungan, tagihan klien gabungan (Keuangan › Hutang/Piutang)
from routes.keuangan_gabungan import router as keuangan_gabungan_router
app.include_router(keuangan_gabungan_router, dependencies=_DENY_MKT)

# Fase 3B: Sample Management + QC Tracking
from routes.dewi_maklon_samples import router as dewi_maklon_samples_router
app.include_router(dewi_maklon_samples_router, dependencies=_DENY_MKT)

from routes.dewi_maklon_qc import router as dewi_maklon_qc_router
app.include_router(dewi_maklon_qc_router, dependencies=_DENY_MKT)

# Fase 3C: Billing & Invoice + HPP
from routes.dewi_maklon_billing import router as dewi_maklon_billing_router
app.include_router(dewi_maklon_billing_router, dependencies=_DENY_MKT)

# GAP #6: Production Reports Export (CSV)
from routes.dewi_production_reports import router as dewi_production_reports_router
app.include_router(dewi_production_reports_router, dependencies=_DENY_MKT)

# System Config (used by Maklon & future integrations)
from routes.dewi_system_config import router as dewi_system_config_router
app.include_router(dewi_system_config_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# Fase 4: Maklon Client Portal (external login)
from routes.dewi_client_portal import router as dewi_client_portal_router
from routes.vendor_portal import router as vendor_portal_router, create_vendor_portal_indexes
from routes.dewi_client_admin import router as dewi_client_admin_router
from routes.dewi_client_uploads import router as dewi_client_uploads_router
from routes.dewi_notifications import router as dewi_notifications_router
from routes.dewi_scheduler import router as dewi_scheduler_router
from routes.dewi_toko import router as dewi_toko_router
from routes.dewi_push_notifications import router as dewi_push_router
app.include_router(dewi_client_portal_router)
app.include_router(vendor_portal_router)
app.include_router(dewi_client_admin_router, dependencies=_DENY_MKT)
app.include_router(dewi_client_uploads_router)
app.include_router(dewi_notifications_router)
app.include_router(dewi_scheduler_router, dependencies=_DENY_EXTERNAL)
app.include_router(dewi_toko_router, dependencies=_DENY_EXTERNAL)
app.include_router(dewi_push_router)

# Phase 5B — Portal Toko Online completion (Legacy - keeping for backward compatibility)
# Session #11.16 Phase D — routes.dewi_kol entirely DELETED (was stub-only after Phase C).
# All endpoints (`/api/dewi/kol/*`) now return 404 router-level. SSOT: /api/marketing/kol/*.
from routes.dewi_online_orders import router as dewi_online_orders_router

# NEW: Marketing Portal (Multi-Platform Management + KOL + Task Management + Smart Import)
from routes.marketing_accounts import router as marketing_accounts_router
from routes.marketing_sales import router as marketing_sales_router
from routes.marketing_dashboard import router as marketing_dashboard_router
from routes.marketing_tasks import router as marketing_tasks_router
from routes.marketing_task_templates import router as marketing_task_templates_router
from routes.marketing_kol import router as marketing_kol_router
from routes.marketing_livehost_hosts import router as marketing_livehost_hosts_router
from routes.marketing_livehost_shifts import router as marketing_livehost_shifts_router
from routes.marketing_livehost_scripts import router as marketing_livehost_scripts_router
from routes.marketing_livehost_training import router as marketing_livehost_training_router
from routes.marketing_livehost_analytics import router as marketing_livehost_analytics_router
from routes.marketing_livehost_portal import router as marketing_livehost_portal_router
from routes.marketing_catalog import router as marketing_catalog_router
from routes.marketing_targets import router as marketing_targets_router
from routes.marketing_budget import router as marketing_budget_router
# F5 — siklus (target+anggaran+omzet dalam 1 permintaan) & kunci periode.
# Sengaja tinggal di berkas marketing_budget.py: anggaran berhenti jadi pulau.
from routes.marketing_budget import cycle_router as marketing_cycle_router
from routes.marketing_budget import periods_router as marketing_periods_router
# F6.5 (sesi #9) — layar "siapa mengubah apa": jejak perubahan marketing yang
# bisa dicari & dihalaman (jejaknya sudah lahir di F5, pembacanya belum ada).
from routes.marketing_change_log import router as marketing_change_log_router
from routes.marketing_reports import router as marketing_reports_router
from routes.marketing_reports_weekly import router as marketing_reports_weekly_router
from routes.marketing_orders_routes import router as marketing_orders_router
from routes.marketing_complaints_routes import router as marketing_complaints_router
# Phase B.1 Toko Cutover — marketing-namespace replacements for legacy /api/dewi/toko/*
from routes.marketing_toko_dashboard_routes import router as marketing_toko_dashboard_router
from routes.marketing_toko_sync_routes import router as marketing_toko_sync_router
from routes.marketing_account_health_routes import router as marketing_health_router
from routes.marketing_sales_performance_routes import router as marketing_performance_router
from routes.marketing_ads_routes import router as marketing_ads_router
from routes.marketing_live_sessions_routes import router as marketing_live_router
# F17/F0.6 — Impor Data Marketing: SATU pintu, TANPA AI (SSOT jenis data + lingkup toko).
# Mesin lama `universal_import` (AI menebak jenis data) dan `marketing_import` (khusus
# rekap sales) DIHAPUS TOTAL pada F0.6 2026-08-12 — keduanya menulis ke koleksi tujuan
# yang salah, tanpa `account_id`, tanpa dedupe, dan berbagi ruang URL `/api/marketing/import/*`
# sehingga kebenaran aplikasi bergantung pada urutan `include_router`.
from routes.marketing_data_import import router as marketing_data_import_router
# Phase 6 — Fulfillment (Online Order Bridge)
from routes.fulfillment import router as fulfillment_router
app.include_router(marketing_data_import_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_accounts_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_sales_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_dashboard_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_tasks_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_task_templates_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_kol_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_livehost_hosts_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_livehost_shifts_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_livehost_scripts_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_livehost_training_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_livehost_analytics_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_livehost_portal_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_catalog_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_targets_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_budget_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_cycle_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_periods_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_change_log_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_reports_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_reports_weekly_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_orders_router, dependencies=_DENY_EXTERNAL)  # T-01 2.5
app.include_router(marketing_complaints_router, dependencies=_DENY_EXTERNAL)
# Phase B.1 Toko Cutover routers
app.include_router(marketing_toko_dashboard_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_toko_sync_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_health_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_performance_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_ads_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_live_router, dependencies=_DENY_EXTERNAL)
app.include_router(fulfillment_router, dependencies=_DENY_EXTERNAL)  # Phase 6
# ── Sesi #20 — SINKRONISASI MARKETING ⇄ GUDANG ────────────────────────────────
# Keluhan pemilik: "list barang dari marketing untuk dikirimkan tim gudang tidak
# ada yang sama, id-nya tidak sinkron". Terukur (tests/poc_sync_forensic.py):
# 0 dari 601 baris pesanan menunjuk master gudang, 83 SKU platform tak dikenal.
# `sku_bridge`  = master pemetaan platform_sku_id ⇄ item katalog/varian/FG.
# `sync_audit`  = forensik yang dulu hanya ada di skrip agent, kini bisa dibuka pemilik.
from routes.sku_bridge import router as sku_bridge_router
from routes.sync_audit import router as sync_audit_router
# 24 Nov 2026 (owner): "Batalkan persetujuan" untuk semua persetujuan — core.batal_setuju + core.batal_setuju_jenis.
# Marketing tidak ditolak di tingkat router: tugas, retur, dan KOL marketing juga punya persetujuan; izin per jenis
# diperiksa di dalam (sama dengan tombol Setujui jenis itu).
from routes.batal_setuju_routes import router as batal_setuju_router
app.include_router(batal_setuju_router, dependencies=_DENY_EXTERNAL)
# 27 Nov 2026 (owner: "bagaimana jika pembayarannya CBD?"): uang muka ke pemasok di PO (core.uang_muka_pemasok).
from routes.uang_muka_pemasok_routes import router as uang_muka_pemasok_router
app.include_router(uang_muka_pemasok_router, dependencies=_DENY_EXTERNAL_AND_MKT)
# 25 Nov 2026 (audit keuangan, Paket 1): "Belum masuk jurnal" — satu daftar dokumen yang jurnalnya gagal + posting ulang
# lewat fungsi posting resmi (core.jurnal_tertunda). Marketing & pihak luar tidak perlu.
from routes.jurnal_tertunda_routes import router as jurnal_tertunda_router
app.include_router(jurnal_tertunda_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(sku_bridge_router, dependencies=_DENY_EXTERNAL)
app.include_router(sync_audit_router, dependencies=_DENY_EXTERNAL_AND_MKT)
# ── Sesi #28 — ONBOARDING PRODUK PLATFORM → MASTER (identitas varian 3 dimensi)
# Jembatan #20 terbukti benar tapi 0 dari 601 baris pesanan pernah tertaut: 83 SKU
# dari 8 produk nyata tidak punya master, dan mesin lama menabrakkan 65 dari 83 SKU
# itu ke identitas yang sama (POLKA BLACK…PAKAI KARET = hitam/XL = BLACK…TANPA KARET).
# `variant_onboarding` = pintu per PRODUK (8 keputusan, bukan 83) + master Opsi.
from routes.variant_onboarding import router as variant_onboarding_router
app.include_router(variant_onboarding_router, dependencies=_DENY_EXTERNAL_AND_MKT)
# Phase 2 Enhancement — Unified Inventory Viewer (WIP/FG/Material unified + stock adjustment)
from routes.unified_inventory import router as unified_inventory_router
app.include_router(unified_inventory_router, dependencies=_DENY_MKT)
# Phase 7 — Reporting & Dashboard (Daily/Monthly/Per-PO/Actual-vs-Target)
from routes.dewi_phase7_reports import router as dewi_phase7_reports_router
app.include_router(dewi_phase7_reports_router, dependencies=_DENY_EXTERNAL)  # 2026-11-02 audit No.57

# Phase 3 Week 8-10: Content Calendar, Discounts, Product Launches
from routes.marketing_content_calendar_routes import router as marketing_content_calendar_router
from routes.marketing_discounts_routes import router as marketing_discounts_router
from routes.marketing_product_launches_routes import router as marketing_product_launches_router
# F9 (sesi #12) — Pencairan/Settlement marketplace, INPUT MANUAL.
# Blokir data BD-2 melarang MENEBAK kolom laporan pencairan; input manual
# menghapus blokirnya karena tidak ada kolom yang perlu ditebak siapa pun.
from routes.marketing_settlements import router as marketing_settlements_router
from routes.marketing_withdrawals import router as marketing_withdrawals_router
app.include_router(marketing_content_calendar_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_discounts_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_product_launches_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_settlements_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_withdrawals_router, dependencies=_DENY_EXTERNAL)

# F7.2/F6.4 (2026-08-13) — KPI platform hasil impor Seller Center + Assign Toko (SPV).
# Keduanya memakai ruang URL sendiri (`/api/marketing/platform-kpi`,
# `/api/marketing/account-assign`) supaya TIDAK bertabrakan dengan rute berparameter
# `/api/marketing/accounts/{account_id}` — tabrakan seperti itu membuat endpoint baru
# menjawab 404 "Akun toko tidak ditemukan" dan sangat sulit ditelusuri.
from routes.marketing_platform_kpi_routes import router as marketing_platform_kpi_router
from routes.marketing_account_assign import router as marketing_account_assign_router
app.include_router(marketing_platform_kpi_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_account_assign_router, dependencies=_DENY_EXTERNAL)

# Phase 3 Week 11-12: Alert Engine + Integration Settings
from routes.marketing_alerts import router as marketing_alerts_router
from routes.marketing_integration_settings_routes import router as marketing_integration_settings_router
app.include_router(marketing_alerts_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_integration_settings_router, dependencies=_DENY_EXTERNAL)

# Phase 3 Week 13: Fitur Internal (Rating/Review, Returns, Sample Delivery)
from routes.marketing_reviews_routes import router as marketing_reviews_router
from routes.marketing_returns_routes import router as marketing_returns_router
from routes.marketing_samples_routes import router as marketing_samples_router
from routes.marketing_ai_insights_routes import router as marketing_ai_insights_router
from routes.marketing_advanced_ai_routes import router as marketing_advanced_ai_router
app.include_router(marketing_reviews_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_returns_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_samples_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_ai_insights_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_advanced_ai_router, dependencies=_DENY_EXTERNAL)
# ── Asisten AI (data) ── analitik Marketing baca-saja (satu definisi omzet) ──
from routes.marketing_analitik import router as marketing_analitik_router  # noqa: E402
app.include_router(marketing_analitik_router, dependencies=_DENY_EXTERNAL)
# 2026-11-09 (agen MKT-AI) — impor banyak berkas satu langkah + AI pemeta + analisis impor,
# dan Laporan Marketing mode AI (paket fakta + penjaga angka).
from routes.marketing_impor_paket import router as marketing_impor_paket_router  # noqa: E402
app.include_router(marketing_impor_paket_router, dependencies=_DENY_EXTERNAL)
from routes.marketing_laporan_ai import router as marketing_laporan_ai_router  # noqa: E402
app.include_router(marketing_laporan_ai_router, dependencies=_DENY_EXTERNAL)
# ── akhir Asisten AI (data) ──

# WMS Phase 1 — Units, Structure, Receiving
from routes.wms_units import router as wms_units_router
from routes.wms_structure import router as wms_structure_router
from routes.wms_receiving import router as wms_receiving_router
# Fase 5 cleanup: routes.wms_opname (GEN2, /api/wms/opname*) DIHAPUS — digantikan wms_opname3 (scan-driven).
from routes.wms_labels import router as wms_labels_router
from routes.wms_audit import router as wms_audit_router
# WMS Phase 2 — P0 Garment-specific features
from routes.wms_fabric_rolls import router as wms_fabric_rolls_router
from routes.cutting import router as cutting_router
from routes.notification_categories import router as notif_category_router  # notifikasi berkategori per portal  # FASE IA-4 — Portal Cutting (roll kain ➜ potongan)
from routes.rbac_audit import router as rbac_audit_router  # audit approval & notifikasi (2026-08-07)
from routes.wms_delivery_notes import router as wms_delivery_notes_router
from routes.wms_cmt_dispatches import router as wms_cmt_dispatches_router
# Fase 5 cleanup: routes.wms_opname2 (GEN3, /api/wms/opname2) DIHAPUS — digantikan wms_opname3 (scan-driven + finance).
from routes.wms_putaway import router as wms_putaway_router  # Fase 3A: put-away kanonik sadar-lokasi
from routes.wms_opname3 import router as wms_opname3_router  # Fase 4: opname scan-driven sadar-lokasi
from routes.wms_quarantine import router as wms_quarantine_router  # FASE 6 (INV-8): karantina QC barang reject
from routes.wms_stock_schema import router as wms_stock_schema_router  # FASE 6.6-A: kesehatan & rekonsiliasi skema baris stok
# WMS Label Printing — Session #11.21
from routes.wms_material_labels import router as wms_material_labels_router
from routes.wms_fg_labels import router as wms_fg_labels_router
from routes.wms_barcode import router as wms_barcode_router  # FASE H-3: menu Buat Barcode
# WMS AI Insights — Powered by GPT-4o
from routes.wms_ai_insights import router as wms_ai_router
# Tahap 9 (7 Nov 2026): routes.analytics_ai ("Estimasi AI Produksi" = analisis akar masalah yang membaca
# rahaza_wip_events yang tidak pernah ditulis) DIHAPUS bersama layarnya (prod-ai-insights).
app.include_router(wms_units_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(wms_structure_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(wms_receiving_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(warehouse_router, dependencies=_DENY_EXTERNAL_AND_MKT)  # Phase 8A: Asset Capitalization requires /api/warehouse/receiving

app.include_router(wms_labels_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(wms_audit_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(wms_fabric_rolls_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(cutting_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(notif_category_router)
app.include_router(rbac_audit_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(wms_delivery_notes_router, dependencies=_DENY_MKT)
app.include_router(wms_cmt_dispatches_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(wms_putaway_router, dependencies=_DENY_EXTERNAL_AND_MKT)  # Fase 3A: /api/wms/putaway (kanonik, sadar-lokasi)
app.include_router(wms_opname3_router, dependencies=_DENY_EXTERNAL_AND_MKT)  # Fase 4: /api/wms/opname3 (scan-driven, sadar-lokasi)
app.include_router(wms_quarantine_router, dependencies=_DENY_EXTERNAL_AND_MKT)  # FASE 6: /api/wms/quarantine (karantina QC + disposisi)
app.include_router(wms_stock_schema_router, dependencies=_DENY_EXTERNAL_AND_MKT)  # FASE 6.6-A: /api/wms/stock-schema (health + reconcile + rollback)
app.include_router(wms_material_labels_router, dependencies=_DENY_EXTERNAL_AND_MKT)  # Session #11.21
app.include_router(wms_fg_labels_router, dependencies=_DENY_EXTERNAL_AND_MKT)  # Session #11.21
app.include_router(wms_barcode_router, dependencies=_DENY_EXTERNAL_AND_MKT)  # FASE H-3 (2026-08-16): Buat Barcode
app.include_router(wms_ai_router, dependencies=_DENY_EXTERNAL_AND_MKT)
from routes.dewi_returns import router as dewi_returns_router
from routes.dewi_demo_seed import router as dewi_demo_seed_router
from routes.dewi_hris_performance import router as dewi_hris_performance_router
# Session #11.16 Phase D — dewi_kol_router REMOVED (file deleted, was stub-only after Phase C).
app.include_router(dewi_online_orders_router, dependencies=_DENY_EXTERNAL)
app.include_router(dewi_returns_router, dependencies=_DENY_EXTERNAL)
app.include_router(dewi_demo_seed_router)
app.include_router(dewi_hris_performance_router, dependencies=_DENY_EXTERNAL)

# Phase 6 — HRIS Modules
from routes.dewi_lms import router as dewi_lms_router
from routes.dewi_onboarding import router as dewi_onboarding_router
from routes.dewi_recruitment import router as dewi_recruitment_router
from routes.dewi_kasbon import router as dewi_kasbon_router
from routes.rahaza_channel_gl_mapping import router as rahaza_channel_gl_router
from routes.dewi_org import router as dewi_org_router
app.include_router(dewi_lms_router, dependencies=_DENY_EXTERNAL)
app.include_router(dewi_onboarding_router, dependencies=_DENY_EXTERNAL)
app.include_router(dewi_recruitment_router, dependencies=_DENY_EXTERNAL)
app.include_router(dewi_kasbon_router, dependencies=_KASBON_GUARD)  # Tahap 7: kasbon sendiri untuk peran marketing
app.include_router(rahaza_channel_gl_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(dewi_org_router, dependencies=_DENY_EXTERNAL)

# Phase 8 — DA KPI System (Refactored Session #11.19 Final)
from routes.dewi_kpi_periods import router as dewi_kpi_periods_router
from routes.dewi_kpi_questions import router as dewi_kpi_questions_router
from routes.dewi_kpi_perform import router as dewi_kpi_perform_router
from routes.dewi_kpi_results import router as dewi_kpi_results_router
from routes.dewi_kpi_leaderboard import router as dewi_kpi_leaderboard_router
from routes.dewi_kpi_gamification import router as dewi_kpi_gamification_router
from routes.dewi_kpi_reports import router as dewi_kpi_reports_router
app.include_router(dewi_kpi_periods_router, dependencies=_DENY_EXTERNAL)
app.include_router(dewi_kpi_questions_router, dependencies=_DENY_EXTERNAL)
app.include_router(dewi_kpi_perform_router, dependencies=_DENY_EXTERNAL)
app.include_router(dewi_kpi_results_router, dependencies=_DENY_EXTERNAL)
app.include_router(dewi_kpi_leaderboard_router, dependencies=_DENY_EXTERNAL)
app.include_router(dewi_kpi_gamification_router, dependencies=_DENY_EXTERNAL)
app.include_router(dewi_kpi_reports_router, dependencies=_DENY_EXTERNAL)


# Phase 8.5 — DA Assets & Employee Management
from routes.dewi_assets import router as dewi_assets_router
app.include_router(dewi_assets_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# Phase 8.6 — AI Action Items
from routes.dewi_ai_actions import router as dewi_ai_actions_router
app.include_router(dewi_ai_actions_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# Phase 7.9 — WMS Pick-List Generator
from routes.wms_picklist import router as wms_picklist_router
app.include_router(wms_picklist_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# Phase 3 — Dual API Conflict Resolution
# Bridge router that exposes warehouse.py legacy endpoints under /api/wms/legacy/*
# so all WMS-related URLs live under a single /api/wms namespace.
from routes.wms_legacy import router as wms_legacy_router
app.include_router(wms_legacy_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# Phase 4 (Session 22) — P1-WH-3 FG Size/Color Matrix
# Aggregation endpoints for Finished Goods inventory pivoted by model × color × size
# with allocation/reservation support.
from routes.rahaza_fg_matrix import router as rahaza_fg_matrix_router
app.include_router(rahaza_fg_matrix_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# Phase 4 (Session 22) — P1 GRN Quality Check & Supplier Scorecard
# Inspection workflow, partial receive, reject categories, AQL sampling, and supplier
# performance scorecards based on aggregated inspection data.
from routes.rahaza_grn_qc import router as rahaza_grn_qc_router
app.include_router(rahaza_grn_qc_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# Phase 8.9 — Leave Balance Tracking (P0.3)
from routes.rahaza_leave_balances import router as rahaza_leave_balances_router
app.include_router(rahaza_leave_balances_router, dependencies=_DENY_EXTERNAL)

# Phase 9.1 — Overtime Request Workflow (P1.1)
from routes.rahaza_overtime import router as rahaza_overtime_router
app.include_router(rahaza_overtime_router, dependencies=_DENY_EXTERNAL)

# Phase 9.2-9.6 — P2 HRIS Features (Salary Grades, Resignation, Delegation, LMS Quiz, 360, HR Seed)
from routes.rahaza_salary_grades import router as rahaza_salary_grades_router
from routes.rahaza_resignation import router as rahaza_resignation_router
from routes.rahaza_approval_delegation import router as rahaza_approval_delegation_router
from routes.dewi_lms_quiz import router as dewi_lms_quiz_router
from routes.rahaza_360_feedback import router as rahaza_360_feedback_router
from routes.rahaza_hr_seed import router as rahaza_hr_seed_router
# Sprint 42 — P0: Salary Adjustment (Raise) Workflow with Dual Approval (Manager + HR)
from routes.rahaza_salary_adjustments import router as rahaza_salary_adjustments_router
app.include_router(rahaza_salary_grades_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(rahaza_resignation_router, dependencies=_DENY_EXTERNAL)
app.include_router(rahaza_approval_delegation_router, dependencies=_DENY_EXTERNAL)
app.include_router(dewi_lms_quiz_router, dependencies=_DENY_EXTERNAL)
app.include_router(rahaza_360_feedback_router, dependencies=_DENY_EXTERNAL)
app.include_router(rahaza_hr_seed_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(rahaza_salary_adjustments_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# Phase 7 — RnD & Style Master
from routes.dewi_rnd import router as dewi_rnd_router
app.include_router(dewi_rnd_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# Session 27 — GAP P0 SOP RnD/Produksi: Accessory Requests, Kreator Requests, CMT Shortage
from routes.dewi_accessory_requests import router as dewi_accessory_requests_router
from routes.dewi_kreator_requests import router as dewi_kreator_requests_router
from routes.dewi_cmt_component_requests import router as dewi_cmt_component_requests_router
app.include_router(dewi_accessory_requests_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(dewi_kreator_requests_router, dependencies=_DENY_EXTERNAL)
app.include_router(dewi_cmt_component_requests_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# Blueprint §3.3 — Aksesoris Management Full
from routes.dewi_accessories_full import router as dewi_accessories_full_router
app.include_router(dewi_accessories_full_router, dependencies=_DENY_EXTERNAL_AND_MKT)

from routes.dewi_portal_saya import router as dewi_portal_saya_router
app.include_router(dewi_portal_saya_router, dependencies=_DENY_EXTERNAL)

from routes.dewi_bank_reconciliation import router as dewi_bank_recon_router
app.include_router(dewi_bank_recon_router, dependencies=_DENY_EXTERNAL_AND_MKT)
from routes.rahaza_year_end import router as rahaza_year_end_router  # noqa: E402
app.include_router(rahaza_year_end_router, dependencies=_DENY_EXTERNAL_AND_MKT)

from routes.dewi_cashflow_ai import router as cashflow_ai_router
app.include_router(cashflow_ai_router, dependencies=_DENY_EXTERNAL)
# 2026-11-04 (owner, audit Keuangan tahap 4) — Beranda Keuangan (menggantikan Dashboard + Rekap)
from routes.finance_home import router as finance_home_router  # noqa: E402
app.include_router(finance_home_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# Blueprint §3.7 — Return & Refund Portal Gudang
from routes.dewi_wh_returns import router as dewi_wh_returns_router
app.include_router(dewi_wh_returns_router, dependencies=_DENY_EXTERNAL)
# 2026-11-02 (K15) — Gudang → OUTBOUND → Scan Keluar Penjualan (scan harian, HPP WAC per lembar)
from routes.wh_scan_out import router as wh_scan_out_router
app.include_router(wh_scan_out_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# Blueprint §2.7 — CMT Packing & Stok Opname
from routes.dewi_cmt_packing import router as dewi_cmt_packing_router
app.include_router(dewi_cmt_packing_router, dependencies=_DENY_MKT)
# 2026-09 — Portal Penjualan, cron platform (overdue + rekonsiliasi FG), cek harga PO internal
from routes.sales_direct import router as sales_direct_router
from routes.cron_jobs import router as cron_jobs_router
from routes.production_po_cost_check import router as po_cost_check_router
app.include_router(sales_direct_router, dependencies=_DENY_EXTERNAL)
app.include_router(cron_jobs_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(po_cost_check_router, dependencies=_DENY_MKT)

# Session 11 — Budget Module + Fixed Asset & Depreciation
from routes.rahaza_budget import router as rahaza_budget_router
from routes.rahaza_fixed_assets import router as rahaza_fixed_assets_router
from routes.marketing_ai_content_tools import router as marketing_ai_content_router
# FASE 14 — `marketing_task_templates_router` SUDAH di-include di baris ~1459.
# Import + include kedua di sini membuat 7 route (`/api/marketing/task-templates*`,
# `/api/marketing/tasks-stats`, `/api/marketing/auto-create-tasks/trigger`)
# TERDAFTAR DUA KALI di tabel route FastAPI. Handler-nya sama sehingga perilaku
# tidak berubah, tetapi tabel route menggelembung dan pemeriksaan duplikat jadi
# berisik. Scan dekorator TIDAK BISA melihat cacat ini (tiap route hanya ditulis
# sekali di file-nya) — ketemu lewat tabel route runtime. Jangan tambahkan lagi.
from routes.marketing_kol_leaderboard import router as marketing_kol_leaderboard_router
app.include_router(rahaza_budget_router, dependencies=_DENY_EXTERNAL_AND_MKT)
from routes.rahaza_bank_recon import router as rahaza_bank_recon_router
app.include_router(rahaza_bank_recon_router, dependencies=_DENY_EXTERNAL_AND_MKT)

app.include_router(rahaza_fixed_assets_router, dependencies=_DENY_EXTERNAL_AND_MKT)
from routes.rahaza_accruals import router as rahaza_accruals_router
app.include_router(rahaza_accruals_router, dependencies=_DENY_EXTERNAL_AND_MKT)

from routes.rahaza_employee_loans import router as rahaza_employee_loans_router
app.include_router(rahaza_employee_loans_router, dependencies=_DENY_EXTERNAL_AND_MKT)


# Session 12 — AI Content Tools + Task Templates + KOL Leaderboard
# (task_templates_router sengaja TIDAK di-include lagi di sini — sudah di ~1459)
app.include_router(marketing_ai_content_router, dependencies=_DENY_EXTERNAL)
app.include_router(marketing_kol_leaderboard_router, dependencies=_DENY_EXTERNAL)

# Session 13 — SLA Dashboard, Management Tools, Smart Warehouse
from routes.dewi_maklon_sla import router as dewi_maklon_sla_router
from routes.dewi_management_tools import router as dewi_management_tools_router
from routes.dewi_warehouse_smart import router as dewi_warehouse_smart_router
app.include_router(dewi_maklon_sla_router, dependencies=_DENY_MKT)
app.include_router(dewi_management_tools_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(dewi_warehouse_smart_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# Session 14 — AI Business Intelligence
from routes.dewi_ai_business import router as dewi_ai_business_router
# 2026-11-02 (audit No.57) — AI Business (ringkasan/prediksi omzet, fraud) milik Portal Manajemen.
app.include_router(dewi_ai_business_router,
                   dependencies=_DENY_EXTERNAL_AND_MKT + [_Depends(_require_portal_dep("management"))])

# Session 15 — HR AI & Portal Saya Extensions
from routes.dewi_hr_ai import router as dewi_hr_ai_router
from routes.dewi_portal_saya_ext import router as dewi_portal_saya_ext_router
# 2026-11-02 (audit No.57) — HR AI (daftar karyawan, risiko resign, coaching) milik portal SDM.
app.include_router(dewi_hr_ai_router, dependencies=_DENY_EXTERNAL + [_Depends(_require_portal_dep("hr"))])
app.include_router(dewi_portal_saya_ext_router, dependencies=_DENY_EXTERNAL)
# RC-29: mount ganda dewi_portal_saya_hr_router (tanpa prefix /api) DIHAPUS —
# mount kanonik sudah via routes/dewi_portal_saya.py (nested /api/portal/*).
# 12 path bare (/dashboard, /leave, /payslips, dst.) tak terjangkau ingress = noise openapi.

# Session 16 — Unified Search
from routes.unified_search import router as unified_search_router
app.include_router(unified_search_router)

# Session 17 Batch 1 — HR/SDM Features (P2-11, P2-12, P2-16, P2-20)
from routes.dewi_shift_scheduler import router as shift_scheduler_router
from routes.dewi_job_board import router as job_board_router
from routes.dewi_career_coach import router as career_coach_router
from routes.dewi_skill_gap import router as skill_gap_router
app.include_router(shift_scheduler_router, dependencies=_DENY_EXTERNAL)
app.include_router(job_board_router, dependencies=_DENY_EXTERNAL)
app.include_router(career_coach_router, dependencies=_DENY_EXTERNAL)
app.include_router(skill_gap_router, dependencies=_DENY_EXTERNAL)

# Session 18 — P2-3 OKR Tracker, P2-19 Maklon AI Quote
# Tahap 9 (7 Nov 2026): P2-7 Perawatan Mesin (routes.dewi_predictive_maintenance — hanya data mesin
# contoh, membaca rahaza_downtime_events yang tidak pernah ditulis) DIHAPUS bersama layarnya.
from routes.dewi_okr import router as okr_router
from routes.dewi_maklon_quote import router as maklon_quote_router
app.include_router(okr_router, dependencies=_DENY_EXTERNAL)
app.include_router(maklon_quote_router, dependencies=_DENY_MKT)

# Session 19 — E-3 AI Cost Monitoring
from routes.ai_usage_monitor import router as ai_usage_router
app.include_router(ai_usage_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# ── Asisten AI (inti) — chat analis Portal Manajemen (Tahap A, 2026-11-07) ──────────────
# Router sendiri menegakkan akses Portal Manajemen (require_portal_dep("management")).
# Modul alat di core/asisten_ai/alat/ dimuat sekali saat impor (modul rusak dilewati + dicatat).
from routes.asisten_ai_routes import router as asisten_ai_router
from core.asisten_ai.alat_base import muat_semua_alat as _muat_alat_asisten_ai
app.include_router(asisten_ai_router, dependencies=_DENY_EXTERNAL_AND_MKT)
_muat_alat_asisten_ai()
# ── akhir Asisten AI (inti) ──────────────────────────────────────────────────────────────

# ── Monitoring Staf ERP (Portal Manajemen, 10 Nov 2026) ─────────────────────────────────
# Layar Monitoring/Aturan: owner/admin/superadmin (dicek di route). `/saya` swalayan untuk semua staf internal
# (termasuk PIC toko), jadi router ini TIDAK memakai _DENY_MKT.
from routes.pantau_staf import router as pantau_staf_router
app.include_router(pantau_staf_router, dependencies=_DENY_EXTERNAL)
# ── akhir Monitoring Staf ──

# New Portals — Communication Hub + Asset Management + Procurement + Workspace + LMS Student
from routes.dewi_communication import router as comm_router
from routes.dewi_asset_management import router as asset_router
from routes.dewi_procurement import router as procurement_router
from routes.procurement_suppliers import router as procurement_suppliers_router
from routes.procurement_dashboard import router as procurement_dashboard_router
from routes.workspace import router as workspace_router
from routes.lms_student import router as lms_student_router
from routes.notifications import router as notifications_router
from routes.search import router as search_router
from routes.activity_feed import router as activity_feed_router
from routes.study_groups import router as study_groups_router
app.include_router(comm_router, dependencies=_DENY_EXTERNAL)  # T-01 2.5: chat internal karyawan
app.include_router(asset_router, dependencies=_DENY_EXTERNAL)
app.include_router(procurement_router, dependencies=_DENY_EXTERNAL)
app.include_router(procurement_suppliers_router, dependencies=_DENY_EXTERNAL_AND_MKT)
app.include_router(procurement_dashboard_router, dependencies=_DENY_EXTERNAL_AND_MKT)

from routes.universal_scan import router as universal_scan_router
app.include_router(universal_scan_router, dependencies=_DENY_EXTERNAL)  # T-01 2.5
app.include_router(workspace_router, dependencies=_DENY_EXTERNAL)
app.include_router(lms_student_router, dependencies=_DENY_EXTERNAL)
app.include_router(notifications_router)
app.include_router(search_router)
app.include_router(activity_feed_router, dependencies=_DENY_EXTERNAL)
app.include_router(study_groups_router, dependencies=_DENY_EXTERNAL)

# Berkas unggahan: GET /api/uploads/{path}. Berkas data pribadi (selfie absen, lampiran cuti, foto profil,
# lampiran HR) wajib token — daftar SSOT di core/sensitive_files.py (2026-11-07).
from routes.uploads_serve import router as uploads_serve_router
app.include_router(uploads_serve_router)

# Phase 1/2 — Marketing Webhooks (Tokopedia, Shopee, TikTok)
from routes.marketing_webhooks import router as marketing_webhooks_router
app.include_router(marketing_webhooks_router)

# Phase 2 — Capacity Planning Lite (rule-based factory capacity check)
from routes.wms_capacity_planning import router as capacity_planning_router
app.include_router(capacity_planning_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# Phase 3 — Live Session Analytics
from routes.marketing_live_analytics import router as live_analytics_router
app.include_router(live_analytics_router, dependencies=_DENY_EXTERNAL)

# Phase 3 — Payroll Automation Layer
from routes.payroll_automation import router as payroll_automation_router
app.include_router(payroll_automation_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# Phase 3 — Executive Report Hub
from routes.dewi_executive_report import router as executive_report_router
app.include_router(executive_report_router, dependencies=_DENY_EXTERNAL)

# ─── Task 1.2: HR Shift Management ───────────────────────────────────────────
from routes.hr_shifts import router as hr_shifts_router
app.include_router(hr_shifts_router, dependencies=_DENY_EXTERNAL)
# Tahap C audit HR (9 Nov 2026): Portal Saya › Jadwal Shift (ganti/tukar shift, persetujuan atasan → SDM)
from routes.hr_shift_portal import router as hr_shift_portal_router
app.include_router(hr_shift_portal_router, dependencies=_DENY_EXTERNAL)
# Tahap D audit HR: rekap absensi & pengecualian (dibaca Asisten AI ruang SDM)
from routes.hr_absensi_pengecualian import router as hr_absensi_pengecualian_router
app.include_router(hr_absensi_pengecualian_router, dependencies=_DENY_EXTERNAL)

# ─── Task 2.4: Multi-Level Approval Workflow ─────────────────────────────────
from routes.approval_multilevel import router as approval_multilevel_router
app.include_router(approval_multilevel_router, dependencies=_DENY_EXTERNAL)

# ─── Task 2.5: Production Material Returns ───────────────────────────────────
from routes.production_material_returns import router as prod_material_returns_router
app.include_router(prod_material_returns_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# ─── Employee Expense Management (EEM) — Reimbursement & Perjalanan Dinas ────
from routes.employee_expense_claims import router as emp_expense_claims_router
from routes.employee_travel_requests import router as emp_travel_requests_router
from routes.employee_per_diem import router as emp_per_diem_router
from routes.employee_expense_summary import router as emp_expense_summary_router
from routes.employee_travel_settlements import router as emp_travel_settlements_router
from routes.employee_expense_gl_mapping import router as emp_expense_gl_mapping_router
app.include_router(emp_expense_claims_router, dependencies=_DENY_EXTERNAL)
app.include_router(emp_travel_requests_router, dependencies=_DENY_EXTERNAL)
app.include_router(emp_per_diem_router, dependencies=_DENY_EXTERNAL)
app.include_router(emp_expense_summary_router, dependencies=_DENY_EXTERNAL)
app.include_router(emp_travel_settlements_router, dependencies=_DENY_EXTERNAL)
app.include_router(emp_expense_gl_mapping_router, dependencies=_DENY_EXTERNAL)

# ─── EEM Category Master (Phase 5A) ─────────────────────────────────────────
from routes.employee_expense_category_master import router as emp_expense_category_master_router
app.include_router(emp_expense_category_master_router, dependencies=_DENY_EXTERNAL)

# ─── Phase 6B: Kas Kecil / Petty Cash ────────────────────────────────────────
from routes.rahaza_petty_cash import router as petty_cash_router
app.include_router(petty_cash_router, dependencies=_DENY_EXTERNAL)

# ─── Phase 6C: Bank Transfer Antar Rekening ──────────────────────────────────
from routes.rahaza_bank_transfers import router as bank_transfers_router
app.include_router(bank_transfers_router, dependencies=_DENY_EXTERNAL)

# ─── Admin Backup & Restore Management ───────────────────────────────────────
from routes.admin_backup import router as admin_backup_router
from routes.announcements import router as announcements_router
app.include_router(announcements_router)
app.include_router(admin_backup_router, dependencies=_DENY_EXTERNAL_AND_MKT)

# ─── Universal Export / Import (registry-driven data transfer) ───────────────
from routes.data_transfer import router as data_transfer_router
app.include_router(data_transfer_router, dependencies=_DENY_MKT)

# ── Asisten AI (laporan) — unduh laporan PDF/Excel buatan Asisten AI (Tahap A, 7 Nov 2026) ──
# Gerbang sama dengan Asisten AI: tolak peran eksternal + akses Portal Management; pemilik dicek di rute.
from routes.asisten_ai_laporan_routes import router as asisten_ai_laporan_router  # noqa: E402
app.include_router(asisten_ai_laporan_router,
                   dependencies=_DENY_EXTERNAL + [_Depends(_require_portal_dep("management"))])
# ── akhir Asisten AI (laporan) ──

# ── Asisten AI (berkas kode) — unduh berkas keluaran "hitung dengan kode" (Tahap E, 9 Nov 2026) ──
# Gerbang sama dengan unduh laporan: tolak peran eksternal + akses Portal Management; pembuat dicek di rute.
from routes.asisten_ai_berkas_routes import router as asisten_ai_berkas_router  # noqa: E402
app.include_router(asisten_ai_berkas_router,
                   dependencies=_DENY_EXTERNAL + [_Depends(_require_portal_dep("management"))])
# ── akhir Asisten AI (berkas kode) ──

# ─── Production Seed ─────────────────────────────────────────────────────────
# FASE 5 (AD-4): production_seed_full diarsip (menulis koleksi engine lama yang
# sudah di-drop). Seeder final: POST /api/seed/maklon-full (maklon + internal).


# ─── Financial Recap Endpoint ────────────────────────────────────────────────
# Re-implements the deleted /api/financial-recap for FinancialRecapModule.jsx

@app.get("/api/financial-recap", tags=["financial-recap"])
async def financial_recap(
    request: Request,
    date_from: str = "",
    date_to: str = "",
):
    """
    Aggregated financial snapshot used by FinancialRecapModule.jsx.
    Sources: rahaza_ar_invoices, rahaza_ap_invoices, rahaza_ar_payments, rahaza_ap_payments
    """
    from routes.shared import require_portal
    await require_portal(request, "finance")  # RBAC: data keuangan wajib portal finance (BUG-RBAC-1)
    db = get_db()
    today = today_wib()

    # FIN-01 (temuan 2026-09-23): baca kolom yang BENAR-BENAR ditulis penulisnya.
    #   pembayaran → `date` (fallback payment_date) · AP → `total` (fallback total_amount)
    #   beredar → status kanonik OPEN_STATUSES, kolom `balance`/`amount_due` · penjualan tanpa draft/void/written_off
    #   tanpa tanggal ("Semua") → seluruh periode, bukan 30 hari terakhir.
    # 2026-11-02 (K20): isi dipindah ke core.recap_finance.compute_financial_recap (bisa diuji tanpa server):
    #   label AR−AP "bukan laba", kartu laba kotor buku besar, kas masuk + Penjualan Langsung.
    from routes.rahaza_ar_canonical import OPEN_STATUSES
    from core.recap_finance import compute_financial_recap
    return await compute_financial_recap(db, date_from, date_to, today, OPEN_STATUSES)

# ─── API v1 PATH REWRITER MIDDLEWARE ────────────────────────────────────────
# E-6/E-7: Provides /api/v1/* aliases for the legacy per-module paths.
# ─── IZIN GRANULAR PER MODUL (Lihat/Tambah/Ubah/Hapus/Approve/Export) ───────
# Dipasang SEBELUM rewriter v1 supaya melihat path yang sudah dinormalisasi.
from middleware.module_permission_gate import ModulePermissionGateMiddleware
app.add_middleware(ModulePermissionGateMiddleware)
from middleware.api_v1 import APIv1PathRewriteMiddleware
app.add_middleware(APIv1PathRewriteMiddleware)

# ─── JARING PENGAMAN LINGKUP TOKO MARKETING (F6.6, sesi #9) ─────────────────
# Tidak ada endpoint `/api/marketing/*` yang boleh melayani permintaan yang
# MENYEBUT toko di luar lingkup pemakai (path / query / body). Ini jaring
# pengaman untuk kelas masalah IDOR — BUKAN pengganti `scope_filter` pada
# endpoint daftar. Lihat middleware/marketing_scope_guard.py.
from middleware.marketing_scope_guard import MarketingScopeGuardMiddleware
app.add_middleware(MarketingScopeGuardMiddleware)

# ─── TAHAP 8 (dua CV): mode Gabungan Portal Keuangan hanya untuk dilihat ─────
# Permintaan tulis berheader `X-CV: ALL` ke rute keuangan ditolak 400 (middleware/cv_readonly_guard.py).
from middleware.cv_readonly_guard import CvReadOnlyGuardMiddleware
app.add_middleware(CvReadOnlyGuardMiddleware)

# ─── CORS MIDDLEWARE ────────────────────────────────────────────────────────
# FASE 4 (T-23): tanpa default '*'. Di produksi (ENV=production) CORS_ORIGINS wajib terisi
# dan tidak boleh '*' (allow_credentials=True + '*' = celah lintas-situs).
_cors_raw = os.environ.get('CORS_ORIGINS', '')
_cors_origins = [o.strip() for o in _cors_raw.split(',') if o.strip()]
if os.environ.get('ENV', '').lower() == 'production' and (not _cors_origins or '*' in _cors_origins):
    raise RuntimeError("CORS_ORIGINS wajib berisi daftar origin eksplisit (bukan '*') saat ENV=production")
if not _cors_origins:
    logger.warning("[cors] CORS_ORIGINS kosong — memakai '*' hanya untuk lingkungan dev/preview")
    _cors_origins = ['*']
app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=_cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)
