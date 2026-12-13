"""module_catalog.py — izin GRANULAR per modul (Lihat/Tambah/Ubah/Hapus/Setujui/Unduh).

SSOT lapisan izin per-modul untuk semua portal internal KECUALI Maklon, Administrasi
Sistem & Kolaborasi (yang tetap memakai katalog lama di `permission_catalog.py`).

Tiap modul:
  id      : dipakai di kunci izin `mod.<id>.<aksi>`
  portal  : portal pemilik (sesuai `routes/shared.PORTAL_ACCESS`)
  menus   : id pintu menu (`portalNav.js`) yang disembunyikan bila tidak punya `view`
  paths   : prefix API yang dijaga `middleware/module_permission_gate.py`
  actions : aksi yang tersedia untuk modul ini
  implies : aksi -> kunci izin lama yang ikut diberikan (supaya penjaga lama tetap lolos);
            'manage' berlaku untuk create/edit/delete
  extras  : izin khusus lama yang tetap ditampilkan di modul ini
  lookup  : True = GET boleh untuk semua staf internal (data acuan dropdown lintas portal)

MODEL PENEGAKAN (13 Nov 2026, owner: "bisa semuanya, jangan setengah-setengah"):
  centang = satu-satunya penentu. Setiap modul katalog wajib dicentang (tanpa aturan lama per portal); penjaga di
  kode menghormati centang lewat `routes.shared.lolos_centang`. Kunci tiap permintaan: `resolve`/`request_key`
  (ENDPOINT_RULES dulu, lalu prefix terpanjang + `detect_action`).
"""
from __future__ import annotations

import json
import logging
import os
import re
from functools import lru_cache

logger = logging.getLogger(__name__)

# 8 Nov 2026 (owner: satu layar = satu nama di menu, judul, Kontrol Akses, panduan & Asisten AI): label aksi =
# kata tombol di layar (Setujui, Unduh) dan label modul = nama menunya. Kunci izin `mod.<id>.<aksi>` TIDAK berubah.
ACTIONS = ("view", "create", "edit", "delete", "approve", "export")
ACTION_LABELS = {
    "view": "Lihat", "create": "Tambah", "edit": "Ubah",
    "delete": "Hapus", "approve": "Setujui", "export": "Unduh",
}
_VE = ("view", "export")
_VAE = ("view", "approve", "export")
_ALL = ACTIONS
_CRUD = ("view", "create", "edit", "delete", "export")

PORTAL_LABELS = {
    "management": "Manajemen", "production": "Produksi", "cutting": "Cutting",
    "procurement": "Pengadaan", "warehouse": "Gudang", "accessories": "Aksesoris",
    "finance": "Keuangan", "sales": "Penjualan", "hr": "SDM / HRIS", "toko": "Marketing / Toko",
    "rnd": "RnD & Desain", "assets": "Manajemen Aset", "maklon": "Maklon",
}
GRANULAR_PORTALS = tuple(PORTAL_LABELS)


def _m(portal, mid, label, menus, paths=(), actions=_ALL, implies=None, extras=(), lookup=False):
    return {"portal": portal, "id": mid, "label": label, "menus": list(menus), "paths": list(paths),
            "actions": list(actions), "implies": implies or {}, "extras": list(extras), "lookup": lookup}


_TOKO = {"view": ["toko.view"], "manage": ["toko.manage"], "approve": ["toko.approve"]}
_MAKLON = {"view": ["maklon.view"], "manage": ["maklon.manage"], "approve": ["maklon.approve"]}

MODULES: list[dict] = [
    # ── MANAJEMEN ───────────────────────────────────────────────────────────
    # 2026-11-02 (K33): `/api/reports/executive` dipindah ke modul sendiri `fin_exec_report` (Keuangan).
    _m("management", "mgmt_dashboard", "Dashboard & Ringkasan Eksekutif",
       ["management-dashboard", "mgmt-overview"],
       ["/api/rahaza/management", "/api/management", "/api/ai-business"], _VE,
       {"view": ["dashboard.view", "management.view"], "export": ["report.export"]}),
    _m("management", "mgmt_reports", "Pusat Laporan", ["reports-hub", "phase7-reports", "mgmt-reports", "rnd-dashboard"],
       ["/api/dewi/reports", "/api/rahaza/reports-hub", "/api/rahaza/reports"], _VE,
       {"view": ["report.view"], "export": ["report.export"]}),
    _m("management", "mgmt_approval", "Pusat Persetujuan & Persetujuan Bertingkat",
       ["unified-approval-hub", "approval-multilevel"], ["/api/approvals", "/api/approval-inbox"], _ALL,
       {"view": ["management.view"], "manage": ["management.manage"], "approve": ["hr.approve"]}),
    _m("management", "mgmt_okr", "OKR Tracker", ["mgmt-okr"], ["/api/management/okr"], _CRUD,
       {"manage": ["management.manage"]}),
    # Skill Merchandiser (12 Nov 2026, K-M8): Analisa Merchandiser di Portal Manajemen (baca & unduh saja).
    _m("management", "mgmt_merchandiser", "Analisa Merchandiser", ["mgmt-merchandiser"], ["/api/merchandiser"], _VE,
       {"view": ["management.view", "dashboard.view"], "export": ["report.export"]}),
    _m("management", "mgmt_marketing_cycle", "Target & Anggaran", ["mgmt-marketing-cycle"],
       ["/api/marketing/cycle"], ("view", "edit", "export")),
    _m("management", "mgmt_digest", "Digest Mingguan & Audit Manajemen", ["mgmt-tools"],
       ["/api/management/weekly-digest", "/api/management/audit"], _VE),
    _m("management", "mgmt_ai_usage", "Monitor AI", ["ai-usage-monitor"], ["/api/ai/usage"], _VE),
    # Asisten AI (inti) — 2026-11-07 Tahap A: chat analis menggantikan "AI Business Intelligence"
    # (menu lama `ai-business-dashboard` ikut di modul ini). Lihat/Ekspor saja: percakapan milik
    # pribadi, jadi kirim pesan/ubah judul/hapus percakapan = aksi Lihat (bukan Tambah/Ubah/Hapus data).
    # Tahap B (8 Nov): layar "Tindakan AI" (`asisten-ai-tindakan`) + `/api/asisten-ai/tindakan*` di modul
    # yang sama. Memutuskan/membalikkan kartu = aksi Lihat di modul ini; tulisan datanya sendiri lewat
    # endpoint layar asal dengan token pengguna, jadi izin modul tujuan tetap berlaku.
    # Asisten AI (proaktif) — Tahap D: layar "Ingatan AI" (`asisten-ai-ingatan`) + `/api/asisten-ai/ingatan*`
    # (ingatan MILIK SENDIRI, jadi tambah/ubah/hapus = aksi Lihat di modul ini) dan `/api/asisten-ai/proaktif*`
    # (jalankan sekarang: owner/superadmin diperiksa di route).
    _m("management", "mgmt_asisten_ai", "Asisten AI",
       ["asisten-ai", "ai-business-dashboard", "asisten-ai-tindakan", "asisten-ai-ingatan"],
       ["/api/asisten-ai", "/api/asisten-ai/tindakan", "/api/asisten-ai/ingatan", "/api/asisten-ai/proaktif"], _VE),
    # ── akhir Asisten AI (inti) ──
    # Monitoring Staf ERP (10 Nov 2026): Monitoring Staf + Aturan Kewajiban. Route mengizinkan HANYA owner/admin/
    # superadmin (keputusan K3); `/api/pantau-staf/saya` = swalayan Portal Saya (lihat SELF_SERVICE).
    _m("management", "mgmt_pantau_staf", "Pemantauan Staf & Aturan Kewajiban", ["pantau-staf", "aturan-kewajiban"],
       ["/api/pantau-staf"], ("view", "edit", "export")),

    # ── PRODUKSI ────────────────────────────────────────────────────────────
    _m("production", "prod_master_product", "Master Produk (Model & Varian)", ["prod-master-product-hub"],
       ["/api/rahaza/models", "/api/products", "/api/garments", "/api/product-variants",
        "/api/rahaza/variants", "/api/variant-onboarding"], _ALL,
       {"view": ["products.view"], "create": ["products.create"], "edit": ["products.edit"],
        "delete": ["products.delete"], "approve": ["production.approve"]}, lookup=True),
    _m("production", "prod_master_process", "Master Proses, Line & Mesin", ["prod-master-process-hub"],
       ["/api/rahaza/processes", "/api/rahaza/lines", "/api/rahaza/machines", "/api/rahaza/line-assignments",
        "/api/rahaza/sop", "/api/rahaza/downtime",
        "/api/rahaza/shift-handovers", "/api/rahaza/handover-templates"], _CRUD,
       {"view": ["prod.line.view"], "manage": ["prod.master.manage", "prod.line.manage"]},
       extras=[("prod.process.input", "input", "Catat output per proses"),
               ("operator.view", "view", "Buka Layar Operator"),
               ("operator.input", "input", "Input output line (operator)")], lookup=True),
    _m("production", "prod_vendor_cmt", "Vendor CMT", ["vendor-admin"],
       ["/api/vendor-portal/accounts", "/api/vendor-portal/partners"], _CRUD,
       {"view": ["cmt.view"], "manage": ["production.manage"]}),
    # 14 Nov 2026 (tahap 2): "Input atas nama CMT" berdampak langsung ke tagihan CMT; dulu dikunci kode peran
    # (core/cmt_override.OVERRIDE_ROLES) — kini kotak centang sendiri.
    _m("production", "prod_cmt_override", "Input atas nama Vendor CMT", ["cmt-override-portal"], ["/api/cmt-override"],
       _CRUD),
    _m("production", "prod_po", "PO Internal & Tutup PO", ["prod-pos-internal", "po-closure"],
       ["/api/production-pos-denda", "/api/production-pos", "/api/po-items", "/api/po-accessories", "/api/po-items-produced",
        "/api/rahaza/orders", "/api/rahaza/orders-statuses"], _ALL,
       {"view": ["orders.view"], "manage": ["orders.manage"], "approve": ["production.approve"]}),
    _m("production", "prod_vendor_shipment", "Kirim ke CMT", ["prod-shipments-vendor"],
       ["/api/kirim-cmt", "/api/vendor-shipments", "/api/vendor-material-inspections", "/api/material-requests",
        "/api/material-defect-reports"], _ALL,
       {"view": ["shipment.view"], "create": ["vendor_shipment.create", "shipment.create"],
        "edit": ["vendor_shipment.update", "shipment.update"],
        "delete": ["vendor_shipment.delete", "shipment.delete"], "approve": ["shipment.dispatch"]}),
    _m("production", "prod_cmt_receive", "Terima & QC", ["da-cmt-receive"],
       ["/api/rahaza/aql", "/api/prod/cmt-receipts", "/api/prod/cmt-reject-queue", "/api/prod/short-shipments",
        "/api/dewi/cmt-intake", "/api/dewi/cmt/lifecycle"], _ALL,
       {"view": ["cmt.view"], "manage": ["cmt.intake.manage"], "approve": ["cmt.approve"]}),
    _m("production", "prod_cmt_permak", "Perbaikan", ["cmt-permak"], ["/api/dewi/cmt-permak"], _ALL,
       {"view": ["cmt.view"], "manage": ["cmt.permak.manage"], "approve": ["cmt.approve"]}),
    _m("production", "prod_cmt_monitor", "Monitoring CMT & Komponen Kurang",
       ["cmt-monitor", "cmt-component-requests"],
       ["/api/dewi/cmt-component-requests", "/api/dewi/cmt-kejar", "/api/dewi/cmt-recon"], _ALL,
       {"view": ["cmt.view"], "manage": ["cmt.kejar.manage"], "approve": ["cmt.approve"]}),
    _m("production", "prod_buyer_shipment", "Kirim hasil", ["prod-shipments-buyer"],
       ["/api/buyer-shipments", "/api/buyer-shipment-items", "/api/buyer-shipment-dispatches",
        "/api/buyer-dispatch-capacity", "/api/buyer-dispatch-outstanding", "/api/buyer-receipt-variance",
        "/api/buyer-shorts", "/api/rahaza/shipments"], _ALL,
       {"view": ["shipment.view"], "create": ["shipment.create"], "edit": ["shipment.update", "shipment.manage"],
        "delete": ["shipment.delete"], "approve": ["shipment.dispatch"]}),
    _m("production", "prod_dashboard", "Dashboard & Pusat Kendali Produksi",
       ["production-dashboard", "prod-control-tower"],
       ["/api/prod/dashboard", "/api/prod/control-tower", "/api/rahaza/wip", "/api/rahaza/line-board",
        "/api/capacity", "/api/rahaza/supervisor", "/api/prod/display-rak", "/api/prod/material-summary-by-location"],
       _VE, {"view": ["prod.dashboard.view", "prod.wip.view", "prod.line.view"]}),
    # Tahap 9 (pantau): Pantau Produksi (`pantau-produksi`, /api/pantau) menggantikan Production Jobs & Tracking
    _m("production", "prod_jobs", "Pantau Produksi", ["prod-work-orders", "prod-monitoring", "pantau-produksi"],
       ["/api/distribusi-kerja", "/api/production-jobs", "/api/production-job-items", "/api/production-progress", "/api/production-tracking",
        "/api/work-orders", "/api/recalculate-jobs", "/api/production-returns", "/api/pantau"], _ALL,
       {"view": ["wo.view", "orders.view"], "manage": ["wo.manage"], "approve": ["production.approve"]}),
    # Tahap 9 (pantau): Laporan Selisih (`laporan-selisih`, /api/pantau/selisih) menggantikan dua laporan variance
    _m("production", "prod_variance", "Laporan Selisih", ["prod-variance", "prod-variance-report", "laporan-selisih"],
       ["/api/production-variances", "/api/pantau/selisih"], ("view", "edit", "approve", "export"),
       {"view": ["orders.view"], "approve": ["production.approve"]}),
    _m("production", "prod_cmt_billing", "Tagihan CMT", ["prod-cmt-billing"],
       ["/api/production/cmt-billing", "/api/dewi/cmt-belanja"], _ALL,
       {"view": ["cmt.view", "fin.ap.view"], "manage": ["cmt.belanja.manage"], "approve": ["cmt.approve"]}),
    _m("production", "prod_sewing_cost", "Biaya Jahit", ["prod-sewing-cost"], ["/api/production/sewing-cost"], _CRUD,
       {"view": ["hpp.view"], "manage": ["hpp.manage"]}),
    # 2026-11-02 (K10): + menu "Retur Material" (`prod-material-returns`, dipasang lagi).
    # 2026-11-07 (Tahap 9): menu baru "Bahan" (`bahan-produksi`, tab Kebutuhan · Retur) menggantikan
    # dua menu lama; id lama tetap di sini selama masih bisa dibuka dari tautan lama / Portal Gudang.
    _m("production", "prod_material_req", "Bahan & Retur Material",
       ["bahan-produksi", "prod-material-requirements", "prod-material-returns"],
       ["/api/rahaza/material-requirements", "/api/production/material-returns"], _ALL,
       {"view": ["bom.view"], "approve": ["inventory.approve"]}),
    # Tahap 9 (7 Nov 2026): Estimasi AI Produksi (`prod-ai-insights`, /api/analytics/ai) dan Perawatan Mesin
    # (`prod-predictive-maintenance`, /api/production/predictive-maintenance) DIHAPUS — layar & rute dilepas.
    _m("production", "prod_analytics", "Analitik Produksi", ["prod-analytics-hub"],
       ["/api/rahaza/ai"], ("view", "create", "export"), {"view": ["prod.dashboard.view"]}),

    # ── CUTTING ─────────────────────────────────────────────────────────────
    _m("cutting", "cut_dashboard", "Dashboard Cutting", ["cutting-dashboard"], ["/api/cutting/dashboard"], _VE,
       {"view": ["cutting.view"]}),
    _m("cutting", "cut_orders", "Order Cutting", ["cutting-orders"], ["/api/cutting"], _ALL,
       {"view": ["cutting.view"], "manage": ["cutting.manage"], "approve": ["cutting.approve"]},
       extras=[("cutting.input", "input", "Catat hasil / bundling cutting")]),
    _m("cutting", "cut_panels", "Master Potongan", ["cutting-panels"], ["/api/cutting/panels"], _CRUD,
       {"view": ["cutting.view"], "manage": ["cutting.manage"]}),

    # ── PENGADAAN ───────────────────────────────────────────────────────────
    _m("procurement", "proc_dashboard", "Dashboard, Penilaian & Analisis Belanja",
       ["proc-dashboard", "proc-scorecard", "proc-analytics"],
       ["/api/procurement/dashboard", "/api/procurement/overview", "/api/procurement/pipeline",
        "/api/procurement/spend-analysis", "/api/procurement/supplier-scorecard"], _VE,
       {"view": ["purchasing.view"]}),
    _m("procurement", "proc_suppliers", "Master Supplier & Daftar Harga", ["proc-suppliers"],
       ["/api/procurement/suppliers", "/api/procurement/price-lookup"], _ALL,
       {"view": ["proc.supplier.view"], "manage": ["proc.supplier.manage"]}, lookup=True),
    _m("procurement", "proc_requests", "Permintaan Pengadaan (PR)", ["proc-requests"],
       ["/api/procurement/requests", "/api/procurement/inbox", "/api/procurement/request-types"], _ALL,
       {"view": ["proc.pr.view"], "manage": ["proc.pr.manage"], "approve": ["proc.pr.approve"]},
       extras=[("proc.pr.final_approve", "approve", "Persetujuan FINAL PR bernilai besar (direksi)")]),
    _m("procurement", "proc_po", "Purchase Order", ["proc-purchase-orders"], ["/api/rahaza/purchase-orders"], _ALL,
       {"view": ["proc.po.view", "po.view"], "create": ["proc.po.manage", "po.create"],
        "edit": ["proc.po.manage", "po.edit", "purchasing.manage"], "delete": ["proc.po.manage", "po.delete"],
        "approve": ["proc.po.approve", "purchasing.approve"]}),
    _m("procurement", "proc_accessory_pr", "Request Aksesoris", ["proc-accessory-pr"],
       ["/api/acc/purchase-requests"], _ALL,
       {"view": ["accessories.view"], "manage": ["wh.accessory.manage"], "approve": ["accessories.approve"]}),
    _m("procurement", "proc_match", "Rekonsiliasi PO & Faktur Supplier", ["proc-3way-match", "proc-ap-invoices"],
       ["/api/rahaza/3way-match", "/api/rahaza/ap-invoices"], _ALL,
       {"view": ["proc.match.view", "fin.ap.view"], "manage": ["proc.match.manage", "fin.ap.manage"],
        "approve": ["proc.match.approve"]}),
    _m("procurement", "proc_shopping_list", "Belanja Mingguan", ["wh-shopping-list"], ["/api/rahaza/shopping-list"],
       ("view", "create", "export"), {"view": ["inv.stock.view"], "create": ["proc.pr.manage"]}),
    # 2026-11-02 (K11): Retur Pembelian (RTP) — dokumen milik Pengadaan. Ditulis juga dari Karantina QC
    #   (Gudang: "Buat Retur Pembelian") dan di-refund dari layar Nota Debit (Keuangan) → ALSO_PORTALS.
    _m("procurement", "proc_purchase_returns", "Retur Pembelian", ["proc-purchase-returns"],
       ["/api/rahaza/purchase-returns"], _ALL,
       {"view": ["proc.po.view"], "manage": ["proc.po.manage"], "approve": ["proc.po.approve"]}),

    # ── GUDANG ──────────────────────────────────────────────────────────────
    _m("warehouse", "wh_dashboard", "Dashboard, Alert & Reorder", ["warehouse-dashboard", "warehouse-smart"],
       ["/api/warehouse/dashboard", "/api/warehouse/dashboard-kpi", "/api/warehouse/alerts",
        "/api/warehouse/smart-reorder", "/api/wms/alerts", "/api/wms/rack-alerts", "/api/wms/ai"], _VE,
       {"view": ["warehouse.view", "inv.stock.view"]}),
    _m("warehouse", "wh_master", "Master Item & Riwayat Harga", ["wh-master", "wh-cost-history"],
       ["/api/rahaza/fg-pick", "/api/rahaza/materials", "/api/rahaza/material-categories", "/api/rahaza/material-costs",
        "/api/wms/materials", "/api/rahaza/stock-thresholds"], _CRUD,
       {"view": ["inv.material.view"], "manage": ["inv.material.manage"]}, lookup=True),
    _m("warehouse", "wh_stock", "Stok, Opname & Akurasi", ["wms-stock-hub"],
       ["/api/wms/stock", "/api/warehouse/stock", "/api/warehouse/movements", "/api/warehouse/stock-adjustments",
        "/api/rahaza/material-stock", "/api/rahaza/material-movements", "/api/rahaza/material-adjust",
        "/api/rahaza/material-transfer", "/api/rahaza/fg-matrix", "/api/rahaza/fg-movements",
        "/api/wms/fg", "/api/wms/stock-schema", "/api/wms/legacy", "/api/wms/search"], _ALL,
       {"view": ["inv.stock.view"], "manage": ["inv.stock.manage"], "approve": ["warehouse.approve"]}),
    # 13 Nov 2026 (owner: persetujuan opname barang jadi Koordinator Packing "nanti dulu") — opname gudang (termasuk
    # barang jadi) punya kotak centang sendiri; dulu ikut "Setujui" Stok & izin lama warehouse.approve.
    _m("warehouse", "wh_opname", "Opname Stok Gudang (hitung, setujui hasil)", [], ["/api/wms/opname3"], _ALL,
       {"view": ["inv.stock.view"], "manage": ["wh.opname.manage"], "approve": ["wh.opname.approve"]}),
    _m("warehouse", "wh_receiving", "Penerimaan Barang & QC Masuk", ["wh-receiving"],
       ["/api/warehouse/receiving", "/api/rahaza/material-receive", "/api/rahaza/grn-qc", "/api/rahaza/grs",
        "/api/wms/pending"], _ALL,
       {"view": ["wh.receiving.view"], "manage": ["wh.receiving.manage"], "approve": ["warehouse.approve"]}),
    _m("warehouse", "wh_fabric_rolls", "Roll Kain", ["wms-fabric-rolls"], ["/api/wms/fabric-rolls"], _CRUD,
       {"view": ["inv.stock.view"], "manage": ["inv.stock.manage"]}),
    _m("warehouse", "wh_putaway", "Penyimpanan", ["wh-putaway"], ["/api/wms/putaway", "/api/wms/positions"],
       _CRUD, {"view": ["inv.stock.view"], "manage": ["wh.putaway.manage"]}),
    _m("warehouse", "wh_quarantine", "Karantina QC", ["wh-quarantine"], ["/api/wms/quarantine"], _ALL,
       {"view": ["wh.receiving.view"], "manage": ["wh.receiving.manage"], "approve": ["warehouse.approve"]}),
    _m("warehouse", "wh_material_issue", "Pengeluaran Material (MI)", ["wh-material-issue"],
       ["/api/rahaza/material-issues", "/api/rahaza/fg-issue", "/api/rahaza/fg-issues"], _ALL,
       {"view": ["inv.stock.view"], "manage": ["inv.material_issue.manage", "inventory.manage"],
        "approve": ["inventory.approve"]}),
    _m("warehouse", "wh_fulfillment", "Pemenuhan Pesanan & Daftar Ambil", ["fulfillment", "wh-picklist"],
       ["/api/fulfillment", "/api/wms/picklist"], _ALL,
       {"view": ["warehouse.view"], "manage": ["warehouse.manage"], "approve": ["warehouse.approve"]}),
    _m("warehouse", "wh_delivery_notes", "Surat Jalan", ["wms-delivery-notes"],
       ["/api/wms/delivery-notes", "/api/wms/cmt-dispatches"], _ALL,
       {"view": ["shipment.view"], "manage": ["shipment.manage"], "approve": ["shipment.dispatch"]}),
    _m("warehouse", "wh_returns", "Retur Fisik", ["wh-returns"], ["/api/wh/returns"], _ALL,
       {"view": ["warehouse.view"], "manage": ["warehouse.manage"], "approve": ["warehouse.approve"]}),
    # 2026-11-02 (K15): Scan Keluar Penjualan marketplace (lembar harian, stok + HPP per scan).
    _m("warehouse", "wh_scan_out", "Scan Keluar Penjualan", ["wh-scan-out"], ["/api/wh/scan-out"], _ALL,
       {"view": ["warehouse.view"], "manage": ["warehouse.manage"], "approve": ["warehouse.approve"]}),
    _m("warehouse", "wh_sku_bridge", "Jembatan SKU", ["sku-bridge"], ["/api/sku-bridge"], _CRUD),
    _m("warehouse", "wh_tools", "Barcode, Struktur Gudang & Satuan", ["wh-barcode", "wh-structure", "wh-units"],
       ["/api/wms/barcode", "/api/wms/labels", "/api/wms/buildings", "/api/wms/zones", "/api/wms/racks",
        "/api/wms/structure", "/api/wms/map", "/api/wms/units", "/api/wms/unit-conversions",
        "/api/warehouse/locations", "/api/rahaza/locations", "/api/rahaza/storage-locations"], _CRUD,
       {"manage": ["wh.bin.manage"]}, lookup=True),
    _m("warehouse", "wh_audit", "Audit Trail", ["wh-audit"], ["/api/wms/audit"], _VE),

    # ── AKSESORIS ───────────────────────────────────────────────────────────
    _m("accessories", "acc_dashboard", "Dashboard, Valuasi & Laporan Aksesoris",
       ["accessories-dashboard", "accessories-reports"], ["/api/acc/dashboard", "/api/acc/valuation"],
       ("view", "edit", "export"), {"view": ["accessories.view"], "edit": ["inv.stock.manage"]}),
    _m("accessories", "acc_master", "Master & Stok Aksesoris", ["accessories-master-stock"],
       ["/api/acc/items", "/api/acc/stock", "/api/accessories"], _ALL,
       {"view": ["accessories.view"], "manage": ["wh.accessory.manage"], "approve": ["accessories.approve"]}),
    _m("accessories", "acc_opname", "Stok Opname Aksesoris", ["accessories-opname"], ["/api/acc/opname"], _ALL,
       {"view": ["accessories.view"], "manage": ["wh.accessory.manage"], "approve": ["accessories.approve"]}),
    _m("accessories", "acc_requests", "Request Internal & Inbox Persetujuan",
       ["accessories-internal-request", "accessories-inbox", "rnd-accessory-requests"],
       ["/api/acc/internal-requests", "/api/acc/loans", "/api/dewi/accessory-requests", "/api/accessory-requests"],
       _ALL, {"view": ["accessories.view"], "manage": ["wh.accessory.manage"], "approve": ["accessories.approve"]}),

    # ── KEUANGAN ────────────────────────────────────────────────────────────
    # 2026-11-04: Beranda (menggantikan Dashboard + Rekap) dan 5 menu laporan (dulu 1 hub 10 tab)
    _m("finance", "fin_dashboard", "Beranda & Laporan Keuangan",
       ["finance-dashboard", "fin-recap", "fin-reports-hub", "fin-pnl", "fin-bs", "fin-cashflow", "fin-gl",
        "fin-fg-valuation", "fin-hutang-belum-ditagih", "fin-ppn-masukan"],   # 13 Des 2026 (Fase 4): + 2 laporan
       ["/api/rahaza/finance-summary", "/api/financial-recap", "/api/rahaza/finance/reports", "/api/finance/home"], _VE,
       {"view": ["finance.view", "fin.recap.view"], "export": ["report.export"]}),
    # 2026-11-02 (K33): Laporan Eksekutif (memuat total gaji) DIPISAH dari fin_dashboard supaya owner
    # bisa mencentang/melepasnya sendiri di Manajemen Role. Penjaga handler (bawaan Manajemen+Keuangan):
    # routes/dewi_executive_report.exec_report_access.
    # 2026-11-04 (owner): menu Laporan Eksekutif dipindah ke Portal Manajemen (ALSO_PORTALS)
    _m("finance", "fin_exec_report", "Laporan Eksekutif", ["fin-executive-report"],
       ["/api/reports/executive"], _VE, {"export": ["report.export"]}),
    _m("finance", "fin_marketplace", "Marketplace (saldo, dana dilepas, penarikan)", ["fin-marketplace-settlement"],
       ["/api/marketing/settlements", "/api/marketing/withdrawals"], _ALL,
       {"view": ["fin.ar.view"], "manage": ["fin.ar.manage"], "approve": ["finance.approve"]}),
    _m("finance", "fin_ar", "Piutang (reseller, maklon, marketplace; umur, hapus buku)", ["fin-ar-hub", "fin-ar-360", "fin-ar-invoices"],
       ["/api/rahaza/ar-360", "/api/rahaza/ar-aging", "/api/rahaza/ar-invoices", "/api/rahaza/customer-statement"],
       _ALL, {"view": ["fin.ar.view", "fin.invoice.view"], "manage": ["fin.ar.manage", "fin.invoice.manage"],
              "approve": ["finance.approve"]}),
    _m("finance", "fin_channel_gl", "Peta Akun Channel", ["fin-channel-gl"], ["/api/rahaza/channel-gl-mapping"], _CRUD,
       {"view": ["finance.view"], "manage": ["finance.manage"]}),
    # 13 Des 2026 (Pengadaan Fase 4): Tindak lanjut pembelian = bagian pekerjaan Hutang (pemegang centang yang sama).
    _m("finance", "fin_ap", "Hutang (pemasok & CMT, terjadwal, umur hutang)",
       ["fin-ap-hub", "fin-ap-aging", "fin-tindak-lanjut-beli"],
       ["/api/rahaza/ap-aging"], _VE,
       {"view": ["fin.ap.view"]}),
    # 2026-11-02 (K11): Nota Debit pemasok (atas Retur Pembelian) diterbitkan Keuangan.
    _m("finance", "fin_debit_notes", "Nota Debit (Retur)", ["fin-debit-notes"], ["/api/rahaza/debit-notes"],
       ("view", "create", "export"), {"view": ["fin.ap.view"], "create": ["fin.ap.manage"]}),
    _m("finance", "fin_cash", "Rekening & Mutasi, Prediksi Kas", ["fin-cash", "fin-ai-cashflow"],
       ["/api/rahaza/cash-accounts", "/api/rahaza/cash-movements", "/api/finance/ai-cashflow"], _ALL,
       {"view": ["fin.cash.view", "fin.payment.view"], "manage": ["fin.cash.manage", "fin.payment.manage"],
        "approve": ["finance.approve"]}, lookup=True),
    # 2026-11-04 (owner): Kas Kecil = rekening biasa di Rekening & Mutasi; modul ini hanya untuk data dana lama
    _m("finance", "fin_petty_cash", "Kas Kecil (dana lama)", ["fin-petty-cash"], ["/api/finance/petty-cash"], _ALL,
       {"view": ["fin.cash.view"], "manage": ["fin.cash.manage"], "approve": ["finance.approve"]}),
    _m("finance", "fin_bank_transfer", "Transfer Antar Rekening", ["fin-bank-transfer"], ["/api/finance/bank-transfers"], _ALL,
       {"view": ["fin.cash.view"], "manage": ["fin.cash.manage"], "approve": ["finance.approve"]}),
    # Tahap 8 fase 2: transaksi antar CV (talangan, pinjaman, uang nyasar, pelunasan) + Laporan Saldo antar CV
    _m("finance", "fin_intercompany", "Transaksi & Saldo antar CV", ["fin-antar-cv", "fin-saldo-antar-cv"],
       ["/api/rahaza/intercompany"], _ALL,
       {"view": ["fin.cash.view", "finance.view"], "manage": ["fin.cash.manage", "finance.manage"],
        "approve": ["finance.approve"]}),
    _m("finance", "fin_bank_recon", "Rekonsiliasi Bank", ["fin-bank-recon"],
       ["/api/finance/bank-recon", "/api/rahaza/finance/bank-recon-adjustments"], _ALL,
       {"view": ["fin.cash.view"], "manage": ["fin.cash.manage"], "approve": ["finance.approve"]}),
    _m("finance", "fin_expenses", "Pengeluaran & Klaim", ["fin-expenses"], ["/api/rahaza/expenses"], _ALL,
       {"view": ["fin.expense.view"], "manage": ["fin.expense.manage"], "approve": ["finance.approve"]}),
    # 2026-11-04 (owner): uang muka karyawan (dulu di Kas Kecil) satu menu dengan kasbon
    _m("finance", "fin_kasbon", "Kasbon & Uang Muka Karyawan", ["fin-kasbon"],
       ["/api/dewi/kasbon", "/api/rahaza/hr/employee-loans", "/api/finance/petty-cash/advances"], _ALL,
       {"view": ["fin.expense.view"], "manage": ["fin.expense.manage"], "approve": ["finance.approve", "hr.approve"]}),
    _m("finance", "fin_journal", "Jurnal, Akrual & Tutup Buku", ["fin-journal-hub", "fin-acctg-adjust-hub"],
       ["/api/rahaza/journals", "/api/rahaza/periods", "/api/rahaza/year-end", "/api/rahaza/finance"], _ALL,
       {"view": ["finance.view", "fin.recap.view"], "manage": ["finance.manage"], "approve": ["finance.approve"]}),
    _m("finance", "fin_invoice_approval", "Persetujuan Perubahan Faktur", ["fin-approval"],
       ["/api/invoice-edit-requests"], ("view", "create", "approve", "export"),
       {"view": ["fin.invoice.view"], "approve": ["fin.approval.manage", "finance.approve"]}),
    _m("finance", "fin_master", "Pengaturan Keuangan (COA, saldo awal, pemetaan akun)",
       ["fin-settings-hub", "fin-accounting-master-hub"],
       ["/api/rahaza/coa", "/api/rahaza/coa-auto", "/api/rahaza/posting-profiles", "/api/rahaza/integration-settings"],
       _CRUD, {"view": ["finance.view"], "manage": ["finance.manage"]}, lookup=True),
    _m("finance", "fin_budget", "Anggaran & Pusat Biaya", ["fin-budget", "fin-cost-centers"],
       ["/api/rahaza/cost-centers", "/api/rahaza/finance/budgets", "/api/rahaza/finance/budget-summary"], _ALL,
       {"view": ["finance.view"], "manage": ["fin.costcenter.manage", "finance.manage"],
        "approve": ["finance.approve"]}, lookup=True),
    _m("finance", "fin_hpp", "HPP & Costing", ["fin-hpp", "fin-hpp-produk"],
       ["/api/rahaza/hpp", "/api/costing", "/api/rahaza/costing-settings"], _ALL,
       {"view": ["hpp.view"], "manage": ["hpp.manage"], "approve": ["finance.approve"]}),
    _m("finance", "fin_fixed_assets", "Aset Tetap & Penyusutan", ["fin-fixed-assets"],
       ["/api/rahaza/finance/fixed-assets", "/api/rahaza/finance/fixed-assets-summary"], _ALL,
       {"view": ["finance.view"], "manage": ["finance.manage"], "approve": ["finance.approve"]}),

    # ── PENJUALAN ───────────────────────────────────────────────────────────
    _m("sales", "sales_dashboard", "Dashboard & Laporan Penjualan", ["sales-dashboard", "sales-report"],
       ["/api/sales/dashboard", "/api/sales/report", "/api/sales/fg-stock"], _VE),
    _m("sales", "sales_direct", "Nota Penjualan & Retur", ["sales-direct"],
       ["/api/sales/direct-sales", "/api/sales/returns", "/api/sales/cash-accounts"], _ALL),
    _m("sales", "sales_customers", "Master Pelanggan & Buyer", ["sales-customers"],
       ["/api/sales/customers", "/api/rahaza/customers", "/api/buyers"], _CRUD,
       {"view": ["customers.view"], "manage": ["customers.manage"]}, lookup=True),

    # ── SDM / HRIS ──────────────────────────────────────────────────────────
    # 10 Nov 2026 (owner): "Lokasi Kerja" (lokasi kantor karyawan, master rahaza_locations) bagian Data Karyawan.
    _m("hr", "hr_employees", "Data Karyawan & Resign", ["hr-employees", "hr-work-locations"],
       ["/api/rahaza/employees", "/api/rahaza/expiring-contracts", "/api/rahaza/resignation", "/api/rahaza/hr"], _ALL,
       {"view": ["hr.employee.view"], "manage": ["hr.employee.manage"], "approve": ["hr.approve"]}, lookup=True),
    _m("hr", "hr_attendance", "Absensi, Istirahat & Izin", ["hr-attendance-hub", "hr-attendance-sessions"],
       ["/api/hr/absensi", "/api/rahaza/attendance", "/api/rahaza/devices"], _ALL,
       {"view": ["hr.employee.view"], "manage": ["hr.attendance.manage"], "approve": ["hr.approve"]}),
    _m("hr", "hr_leave", "Cuti & Lembur", ["hr-leave-hub"],
       ["/api/rahaza/leaves", "/api/rahaza/leave-types", "/api/rahaza/leave-balances", "/api/rahaza/overtime"], _ALL,
       {"view": ["hr.employee.view"], "manage": ["hr.attendance.manage"], "approve": ["hr.approve"]}),
    _m("hr", "hr_payroll", "Penggajian & Struktur Gaji", ["hr-payroll-hub"],
       ["/api/rahaza/payroll-runs", "/api/rahaza/payroll-profiles", "/api/rahaza/payroll-settings",
        "/api/rahaza/payroll-allowances", "/api/rahaza/payslips", "/api/rahaza/salary-grades",
        "/api/rahaza/salary-adjustments", "/api/payroll/automation"], _ALL,
       {"view": ["hr.payroll.view"], "manage": ["payroll.manage", "salary.manage"], "approve": ["hr.approve"]},
       extras=[("hr.payroll.run", "run", "Jalankan payroll (borongan/mingguan/bulanan)")]),
    # 30 Nov 2026 (owner: "yang boleh HR dan izin … pastikan izinnya ada dan bisa dikonfigurasi") — aturan potongan
    # kehadiran (terlambat, izin, sakit, alpa, setengah hari) per kelompok staf: kotak centang sendiri.
    _m("hr", "hr_payroll_rules", "Aturan Kehadiran & Potongan Gaji", [],
       ["/api/rahaza/payroll-attendance-rules"], ("view", "edit"),
       {"view": ["hr.payroll_rules.view"], "manage": ["hr.payroll_rules.manage"]}),
    # 30 Nov 2026 (owner: gaji diajukan HR, dicek Accounting, disetujui pemilik, lalu dibayar Keuangan). Dua langkah
    # persetujuan gaji = dua kotak centang sendiri. Katalog hanya mengenal enam aksi (Lihat…Unduh), jadi tiap langkah
    # menjadi modul satu-aksi "Setujui" tanpa menu; layanannya hanya lewat ENDPOINT_RULES (tidak ikut terbuka otomatis).
    _m("finance", "hr_payroll_check", "Pemeriksaan Gaji oleh Accounting", [], (), ("approve",)),
    _m("hr", "hr_payroll_final", "Persetujuan Final Gaji (Pemilik)", [], (), ("approve",)),
    # Pintu menu lintas-portal: modul tanpa path API (API-nya dijaga modul pemilik di portal lain).
    _m("finance", "fin_settlement", "Penyelesaian Perjalanan Dinas (menu Keuangan)", ["fin-settlement-queue"], (),
       _VAE, {"view": ["fin.expense.view"], "approve": ["finance.approve"]}),
    _m("hr", "hr_kasbon", "Kasbon Karyawan (menu SDM)", ["hr-kasbon"], (), _VAE,
       {"view": ["fin.expense.view"], "approve": ["hr.approve"]}),
    _m("hr", "hr_expense", "Klaim Dinas & Perjalanan", ["hr-expense-hub"],
       ["/api/hr/expenses"], _ALL,
       {"view": ["fin.expense.view"], "manage": ["fin.expense.manage"], "approve": ["hr.approve"]}),
    _m("hr", "hr_assets", "Aset Karyawan", ["hr-assets"], ["/api/dewi/assets"], _ALL,
       {"view": ["hr.employee.view"], "manage": ["hr.employee.manage"], "approve": ["hr.approve"]}),
    _m("hr", "hr_org", "Struktur Organisasi & Delegasi", ["hr-org-chart"], ["/api/dewi/org", "/api/rahaza/delegations"],
       _CRUD, {"view": ["hr.view"], "manage": ["hr.manage"]}),
    _m("hr", "hr_shift", "Shift & Penjadwalan", ["hr-shift-hub"],
       ["/api/hr/shifts", "/api/hr/shift-scheduler", "/api/rahaza/shifts"], _ALL,
       {"manage": ["hr.attendance.manage"], "approve": ["hr.approve"]}, lookup=True),
    _m("hr", "hr_recruitment", "Rekrutmen, Screening CV & Job Board",
       ["hr-recruitment", "hr-resume-screening", "hr-job-board"], ["/api/dewi/recruitment", "/api/hr/job-board"],
       _ALL, {"manage": ["hr.manage"], "approve": ["hr.approve"]}),
    _m("hr", "hr_onboarding", "Onboarding", ["hr-onboarding"], ["/api/dewi/onboarding"], _ALL,
       {"manage": ["hr.manage"], "approve": ["hr.approve"]}),
    _m("hr", "hr_announcements", "Papan Pengumuman", ["hr-announcements"], ["/api/announcements"], _CRUD,
       {"manage": ["hr.manage"]}, lookup=True),
    _m("hr", "hr_settings", "Pengaturan SDM", ["hr-admin"], ["/api/rahaza/hr-seed"], ("view", "edit"),
       {"view": ["hr.view"], "manage": ["hr.manage"]}),
    _m("hr", "hr_dashboard", "Dashboard, Laporan & Inbox SDM", ["hr-dashboard", "hr-reports", "hr-inbox"],
       ["/api/rahaza/hr/dashboard", "/api/rahaza/hr/reports", "/api/hr/inbox"], _VAE,
       {"view": ["hr.dashboard.view"], "approve": ["hr.approve"], "export": ["report.export"]}),
    _m("hr", "hr_performance", "Manajemen Kinerja (KPI & 360)", ["hr-performance-hub"],
       ["/api/dewi/kpi", "/api/dewi/hris/performance", "/api/rahaza/360-feedback"], _ALL,
       {"manage": ["hr.manage"], "approve": ["hr.approve"]}),
    _m("hr", "hr_lms", "Pembelajaran (LMS)", ["hr-lms"], ["/api/dewi/lms"], _CRUD, {"manage": ["hr.manage"]}),
    _m("hr", "hr_ai", "AI SDM & Skill Gap", ["hr-ai-hub"], ["/api/hr/ai", "/api/hr/skill-gap"],
       ("view", "create", "export")),
    # Tahap 9 (7 Nov 2026, keputusan owner): kalender libur PINDAH dari Master Proses (Produksi) ke SDM.
    # Satu sumber hari libur untuk cuti, payroll, dan absensi (core.workdays.holidays_between).
    _m("hr", "hr_holiday_calendar", "Kalender Libur", ["hr-holiday-calendar"],
       ["/api/rahaza/production-calendar"], _CRUD,
       {"view": ["hr.view"], "manage": ["hr.attendance.manage"]}, lookup=True),

    # ── MARKETING / TOKO ────────────────────────────────────────────────────
    _m("toko", "mkt_dashboard", "Dashboard & Laporan Marketing", ["toko-dashboard", "marketing-reports"],
       ["/api/marketing/dashboard", "/api/marketing/reports", "/api/dewi/toko", "/api/marketing/performance",
        "/api/marketing/platform-kpi"], _VE, _TOKO),
    _m("toko", "mkt_accounts", "Kelola Akun, Koreksi Data Toko & Kesehatan Akun",
       ["marketing-accounts", "marketing-account-review", "marketing-health"],
       ["/api/marketing/accounts", "/api/marketing/account-assign", "/api/marketing/health", "/api/marketing/alerts"],
       _ALL, _TOKO),
    _m("toko", "mkt_sales", "Input Sales & Impor Data", ["marketing-sales", "marketing-import"],
       ["/api/marketing/sales", "/api/marketing/sales-data", "/api/marketing/data-import", "/api/marketing/periods"],
       _ALL, _TOKO),
    _m("toko", "mkt_orders", "Order Terpadu & Monitoring Kirim", ["marketing-orders", "marketing-fulfillment"],
       ["/api/marketing/orders"], _ALL, _TOKO),
    _m("toko", "mkt_catalog", "Manajemen Katalog", ["marketing-catalog"],
       ["/api/marketing/catalog-tools", "/api/marketing/catalogs", "/api/marketing/catalog-items"], _ALL, _TOKO),
    # 7 Des 2026: + setelan bulan Marketing (tanggal mulai berversi) — diatur dari layar Target & Anggaran.
    _m("toko", "mkt_targets", "Target & Anggaran", ["marketing-targets"],
       ["/api/marketing/targets", "/api/marketing/budget", "/api/marketing/settings/bulan"], _ALL, _TOKO),
    # 7 Des 2026 (keputusan pengguna): insentif & bonus penjualan Marketing (staf + kreator) — nominal per orang, jadi
    # kotak centang sendiri (MODUL_TANPA_IKUT_OTOMATIS). Mencairkan = Pembayaran & Pencairan Uang (Keuangan).
    _m("toko", "mkt_incentive", "Insentif & Bonus Marketing", ["marketing-incentive"], ["/api/marketing/incentive"],
       ("view", "create", "edit", "delete", "approve", "export"), {"view": ["toko.view"]}),
    # 10 Des 2026 (keputusan pemilik): periode anggaran Marketing — tanggal bebas per bulan, "diatur oleh yang diberikan
    # akses untuk semua toko". Membaca periode terbuka untuk semua (SELF_SERVICE); mengubah = centang ini.
    _m("toko", "mkt_periode", "Periode Marketing", ["marketing-periode"], ["/api/marketing/settings/periode"],
       ("view", "edit"), {"view": ["toko.view"]}),
    _m("toko", "mkt_content", "Kalender Konten, Diskon, Iklan & Peluncuran",
       ["marketing-content-calendar", "marketing-discounts", "marketing-product-launches"],
       ["/api/marketing/content-calendar", "/api/marketing/discounts", "/api/marketing/product-launches",
        "/api/marketing/ads"], _ALL, _TOKO),
    _m("toko", "mkt_kol", "KOL & Kreator", ["marketing-kol-hub"], ["/api/marketing/kol", "/api/marketing/kol-leaderboard"],
       _ALL, _TOKO),
    _m("toko", "mkt_live", "Live Selling & Host", ["marketing-live-hub"], ["/api/marketing/live", "/api/marketing/livehost"],
       _ALL, _TOKO),
    _m("toko", "mkt_ai", "AI Marketing & Penjadwal Otomasi", ["marketing-ai-hub", "marketing-scheduler"],
       ["/api/marketing/advanced-ai", "/api/marketing/ai-content", "/api/marketing/ai-insights",
        "/api/dewi/scheduler", "/api/marketing/auto-create-tasks"], ("view", "create", "edit", "export"), _TOKO),
    _m("toko", "mkt_changelog", "Jejak Marketing", ["marketing-change-log", "mgmt-marketing-change-log"],
       ["/api/marketing/change-log"], _VE, _TOKO),
    _m("toko", "mkt_aftersales", "Komplain & Retur, Rating & Ulasan", ["marketing-after-sales", "marketing-reviews"],
       ["/api/marketing/complaints", "/api/marketing/returns", "/api/marketing/reviews"], _ALL, _TOKO),
    _m("toko", "mkt_samples", "Kirim Sample", ["marketing-samples"], ["/api/marketing/samples"], _ALL, _TOKO),
    _m("toko", "mkt_tasks", "Manajemen Tugas Marketing", ["marketing-task-hub"],
       ["/api/marketing/tasks", "/api/marketing/task-templates", "/api/marketing/tasks-stats"], _ALL, _TOKO),
    # 8 Nov 2026: + menu "Notifikasi" (`maklon-notifications`, outbox WhatsApp/email & penyedia) — satu-satunya menu
    #   yang belum dimiliki modul mana pun. Hanya pintu menu; API-nya (/api/dewi/notifications) tetap dijaga handler.
    _m("toko", "mkt_integrations", "Integrasi API, Monitor Webhook & Notifikasi",
       ["marketing-integration-settings", "marketing-webhooks", "maklon-notifications"],
       ["/api/marketing/integration-settings", "/api/marketing/webhooks"], _CRUD, _TOKO),

    # ── RnD ─────────────────────────────────────────────────────────────────
    _m("rnd", "rnd_dashboard", "Dashboard & Analitik RnD", ["rnd-dashboard", "rnd-analytics"],
       ["/api/dewi/rnd/dashboard", "/api/dewi/rnd/analytics", "/api/dewi/rnd/reports", "/api/dewi/rnd/completeness",
        "/api/dewi/rnd/lifecycle"], _VE, {"view": ["rnd.view"]}),
    _m("rnd", "rnd_design", "Style & Desain", ["rnd-design-hub"],
       ["/api/dewi/rnd/styles", "/api/dewi/rnd/patterns", "/api/dewi/rnd/tech-packs", "/api/dewi/rnd/techpack",
        "/api/dewi/rnd/revisions", "/api/rahaza/styles"], _ALL,
       {"view": ["rnd.view"], "manage": ["rnd.manage"], "approve": ["rnd.approve"]}),
    _m("rnd", "rnd_master_product", "Master Produk RnD (Kategori, Varian, BOM, Ukuran, Warna)",
       ["rnd-master-product-hub"],
       ["/api/rahaza/product-categories", "/api/rahaza/boms", "/api/rahaza/bom-material-units",
        "/api/rahaza/bom-uom-audit", "/api/rahaza/bom-uom-backfill", "/api/rahaza/master", "/api/rahaza/sizes",
        "/api/rahaza/colors", "/api/dewi/rnd/variants", "/api/dewi/rnd/size-mapping", "/api/dewi/rnd/color-options"],
       _ALL, {"view": ["bom.view", "rnd.view"], "manage": ["bom.manage", "rnd.manage"], "approve": ["rnd.approve"]},
       lookup=True),
    _m("rnd", "rnd_product_viewer", "Produk Final", ["rnd-product-viewer"], ["/api/rnd/product-viewer"], _VE,
       {"view": ["rnd.view"]}),
    _m("rnd", "rnd_samples", "Sample Request & Persetujuan Sample", ["rnd-samples"],
       ["/api/dewi/rnd/sample-requests", "/api/dewi/rnd/approvals"], _ALL,
       {"view": ["rnd.view"], "manage": ["rnd.manage"], "approve": ["rnd.approve"]}),
    _m("rnd", "rnd_materials", "Riset Material", ["rnd-materials"],
       ["/api/dewi/rnd/materials", "/api/dewi/rnd/material-options", "/api/dewi/rnd/uom-options"], _CRUD,
       {"view": ["rnd.view"], "manage": ["rnd.manage"]}),
    _m("rnd", "rnd_costing", "Costing & HPP Sample", ["rnd-costing-hub"],
       ["/api/dewi/rnd/hpp", "/api/dewi/rnd/hpp-calculator", "/api/dewi/rnd/sample-costing"], _ALL,
       {"view": ["rnd.view", "hpp.view"], "manage": ["rnd.manage", "hpp.manage"], "approve": ["rnd.approve"]}),
    _m("rnd", "rnd_kreator", "Persetujuan Kreator", ["rnd-kreator-requests"], ["/api/dewi/kreator-requests"], _VAE,
       {"view": ["rnd.view"], "approve": ["rnd.approve"]}),

    # ── ASET ────────────────────────────────────────────────────────────────
    _m("assets", "assets_main", "Manajemen Aset, Peminjaman & Pelepasan", ["asset-management"], ["/api/assets"], _ALL,
       {"view": ["assets.view"], "manage": ["assets.manage"], "approve": ["assets.manage"]}),

    # ── MAKLON (menu pintasan Produksi di portal ini mengikuti modul Produksi-nya) ──
    # Tahap 9: Klien, Katalog Buyer, dan Estimasi harga = tab satu menu `maklon-klien-katalog`.
    _m("maklon", "mak_clients", "Data Klien Maklon", ["maklon-clients", "maklon-klien-katalog"],
       ["/api/dewi/maklon/clients"], _CRUD,
       _MAKLON, lookup=True),
    _m("maklon", "mak_buyer_catalog", "Katalog Buyer & Template BOM", ["maklon-buyer-catalog", "maklon-klien-katalog"],
       ["/api/dewi/maklon/buyer-catalog", "/api/dewi/maklon/bom-templates"], _CRUD, _MAKLON, lookup=True),
    _m("maklon", "mak_po", "PO Maklon & Detail PO", ["maklon-pos-engine", "maklon-po-360"],
       ["/api/dewi/maklon/pos", "/api/dewi/maklon/pos-summary", "/api/dewi/maklon/orders", "/api/dewi/maklon/bom",
        "/api/dewi/maklon/material-receive", "/api/dewi/maklon/dispatches"], _ALL, _MAKLON),
    _m("maklon", "mak_samples", "Sampel & QC Maklon", ["maklon-samples"],
       ["/api/dewi/maklon/samples", "/api/dewi/maklon/qc"], _ALL, _MAKLON),
    _m("maklon", "mak_dashboard", "Dashboard, Alur Produksi & Tracking Maklon",
       ["maklon-dashboard", "maklon-alur-produksi", "maklon-tracking"],
       ["/api/dewi/maklon/summary", "/api/maklon/sla", "/api/maklon-client"], _VE,
       {"view": ["maklon.view"], "export": ["maklon.view"]}),
    _m("maklon", "mak_billing", "Piutang Klien", ["maklon-billing"],
       ["/api/dewi/maklon/invoices", "/api/dewi/maklon/payments", "/api/dewi/maklon/reports",
        "/api/dewi/maklon/finance"], _ALL, _MAKLON),
    _m("maklon", "mak_hpp", "HPP Jahit", ["maklon-hpp"], ["/api/dewi/maklon/hpp"], _CRUD, _MAKLON),
    _m("maklon", "mak_ai_quote", "Estimasi Harga Maklon", ["maklon-ai-quote", "maklon-klien-katalog"],
       ["/api/maklon/ai-quote"],
       ("view", "create", "approve", "export"), _MAKLON),
    # 13 Nov 2026 — UANG KELUAR punya kotak centang sendiri (pemisahan tugas K25: centang modul SDM/Pengadaan/Maklon
    # tidak pernah membuka pembayaran). Endpoint dipetakan lewat ENDPOINT_RULES; "Setujui" = boleh membayar/mencairkan.
    _m("finance", "fin_pencairan", "Pembayaran & Pencairan Uang", [], [], ("approve",),
       {"approve": ["fin.payment.manage"]}),
]

MODULE_BY_ID = {m["id"]: m for m in MODULES}

# 13 Nov 2026 — aturan PER ENDPOINT, dicek SEBELUM pencocokan prefix: aksi yang path-nya milik modul lain tetapi
# perlu kotak centang sendiri. (METHOD, regex path penuh, modul, aksi). Satu-satunya tempat memetakan pengecualian.
ENDPOINT_RULES: list[tuple[str, str, str, str]] = [
    # 30 Nov 2026 — aturan kehadiran: contoh hitung & dampak = baca (POST tanpa menulis); kelompok baru = Ubah.
    ("POST", r"/api/rahaza/payroll-attendance-rules/preview", "hr_payroll_rules", "view"),
    ("POST", r"/api/rahaza/payroll-attendance-rules/[^/]+/impact-preview", "hr_payroll_rules", "view"),
    ("POST", r"/api/rahaza/payroll-attendance-rules/groups", "hr_payroll_rules", "edit"),
    # Pemeriksaan QC penerimaan = keputusan (lulus/tolak barang), bukan sekadar "Tambah".
    ("POST", r"/api/rahaza/grn-qc/inspect/[^/]+", "wh_receiving", "approve"),
    # 7 Des 2026: setelan bulan Marketing = Target & Anggaran · Ubah (bacanya swalayan, lihat SELF_SERVICE).
    ("PUT", r"/api/marketing/settings/bulan", "mkt_targets", "edit"),
    # 10 Des 2026: periode anggaran Marketing per bulan = Periode Marketing · Ubah.
    ("PUT", r"/api/marketing/settings/periode", "mkt_periode", "edit"),
    # 7 Des 2026: insentif Marketing — hitung draf = Tambah, setujui batch = Setujui.
    ("POST", r"/api/marketing/incentive/batch/[^/]+/hitung", "mkt_incentive", "create"),
    ("POST", r"/api/marketing/incentive/batch/[^/]+/setujui", "mkt_incentive", "approve"),
    ("POST", r"/api/marketing/incentive/batch/[^/]+/lepas", "mkt_incentive", "approve"),
    # Mencairkan insentif = uang keluar → Pembayaran & Pencairan Uang (hanya Keuangan yang membayar, PR #122).
    ("POST", r"/api/marketing/incentive/pencairan", "fin_pencairan", "approve"),
    ("POST", r"/api/marketing/incentive/pencairan/[^/]+/batal", "fin_pencairan", "approve"),
    # Uang keluar → Keuangan › Pembayaran & Pencairan Uang (K25).
    ("PATCH", r"/api/dewi/kasbon/requests/[^/]+/disburse", "fin_pencairan", "approve"),
    ("POST", r"/api/hr/expenses/claims/[^/]+/disburse", "fin_pencairan", "approve"),
    ("POST", r"/api/rahaza/hr/employee-loans/disburse", "fin_pencairan", "approve"),
    ("POST", r"/api/finance/petty-cash/advances/[^/]+/settle", "fin_pencairan", "approve"),
    ("POST", r"/api/rahaza/ap-invoices/[^/]+/payment", "fin_pencairan", "approve"),
    ("POST", r"/api/dewi/maklon/finance/cmt-payments/[^/]+/pay", "fin_pencairan", "approve"),
    # 16 Nov 2026: bayar SATU CMT untuk beberapa tagihan sekaligus (satu bukti) = kotak centang yang sama dengan Bayar.
    ("POST", r"/api/dewi/maklon/finance/cmt-bayar-gabungan", "fin_pencairan", "approve"),
    ("POST", r"/api/dewi/maklon/finance/cmt-payments/[^/]+/disbursements/[^/]+/void", "fin_pencairan", "approve"),
    # 14 Nov 2026 (riset buku panduan): keputusan selisih tagihan CMT (Potong dari tagihan / Bayar penuh) dulu
    # terbaca "Lihat" karena kata "resolve" — cukup centang Lihat untuk memutus uang. Sama dengan jurnal tagihan CMT.
    ("POST", r"/api/dewi/maklon/finance/cmt-payments/[^/]+/resolve-variance", "mak_billing", "approve"),
    ("POST", r"/api/finance/bank-transfers/[^/]+/void", "fin_pencairan", "approve"),
    # 30 Nov 2026 (owner): alur gaji Draf → Diajukan (HR, Penggajian › Ubah) → Dicek (Accounting) → Final (pemilik)
    # → Dibayar. "check" adalah kata baca (Lihat) — tanpa aturan ini Cek gaji lolos dengan centang Lihat saja.
    ("POST", r"/api/rahaza/payroll-runs/[^/]+/submit", "hr_payroll", "edit"),
    ("POST", r"/api/rahaza/payroll-runs/[^/]+/payslips/[^/]+/checked", "hr_payroll", "edit"),
    ("POST", r"/api/rahaza/payroll-runs/[^/]+/check", "hr_payroll_check", "approve"),
    ("POST", r"/api/rahaza/payroll-runs/[^/]+/return", "hr_payroll_check", "approve"),
    ("POST", r"/api/rahaza/payroll-runs/[^/]+/finalize", "hr_payroll_final", "approve"),
    # Bayar gaji/BPJS/PPh21 (dan batal bayarnya) = uang keluar → Keuangan › Pembayaran & Pencairan Uang (K25;
    # keputusan 30 Nov: dulu centang Setujui Penggajian milik HR).
    ("POST", r"/api/rahaza/payroll-runs/[^/]+/pay(-bpjs|-pph21)?", "fin_pencairan", "approve"),
    ("POST", r"/api/rahaza/payroll-runs/[^/]+/void-(payment|obligation-payment)", "fin_pencairan", "approve"),
    # Batal jurnal = keputusan pembukuan; perbaikan massal kopling BOM = operasi perbaikan data.
    ("POST", r"/api/rahaza/journals/[^/]+/void", "fin_journal", "approve"),
    # 25 Nov 2026 (Paket 1 audit keuangan): posting ulang dokumen yang belum masuk jurnal = pembukuan.
    ("POST", r"/api/rahaza/finance/jurnal-tertunda/[^/]+/[^/]+/ulang", "fin_journal", "approve"),
    # Batalkan pembayaran pelanggan / pemasok = keputusan pembukuan (Paket 1). Tanpa aturan ini jalur AP jatuh ke
    # prefix `/api/rahaza/ap-invoices` milik modul pencocokan pengadaan.
    ("POST", r"/api/rahaza/ar-invoices/[^/]+/payments/[^/]+/void", "fin_ar", "approve"),
    ("POST", r"/api/rahaza/ap-invoices/[^/]+/payments/[^/]+/void", "fin_pencairan", "approve"),
    # 27 Nov 2026: uang muka ke pemasok (CBD/DP) = uang keluar/masuk → keputusan pembayaran Keuangan.
    ("POST", r"/api/rahaza/purchase-orders/[^/]+/uang-muka", "fin_pencairan", "approve"),
    ("POST", r"/api/rahaza/purchase-orders/[^/]+/uang-muka/[^/]+/(kembalikan|batal)", "fin_pencairan", "approve"),
    ("POST", r"/api/rahaza/boms/relink-materials", "prod_master_product", "approve"),
    # 14 Nov 2026 (tahap 2): Kirim CMT — nota aksesoris yang berlaku dipakai kotak masuk permintaan aksesoris;
    # potong nota = mengurangi tagihan CMT; batal nota = keputusan; posting ulang jurnal = pembukuan.
    ("GET", r"/api/kirim-cmt/nota-aksesoris-berlaku", "acc_requests", "view"),
    ("POST", r"/api/kirim-cmt/nota-aksesoris/[^/]+/potong", "prod_cmt_billing", "approve"),
    ("POST", r"/api/kirim-cmt/nota-aksesoris/[^/]+/batal", "prod_vendor_shipment", "approve"),
    ("POST", r"/api/kirim-cmt/shipments/[^/]+/repost-journal", "fin_journal", "approve"),
    # Rencana aksesoris PO dipakai layar PO Internal; uang muka perjalanan dibayar = uang keluar (K25).
    ("GET", r"/api/kirim-cmt/po/[^/]+/accessory-plan", "prod_po", "view"),
    ("PUT", r"/api/kirim-cmt/po/[^/]+/accessory-plan", "prod_po", "edit"),
    ("POST", r"/api/kirim-cmt/accessory-plan/preview", "prod_po", "view"),
    ("POST", r"/api/hr/expenses/travel/[^/]+/advance-paid", "fin_pencairan", "approve"),
]

# Portal lain yang menampilkan menu modul ini (pintasan lintas-portal di portalNav.js).
# Dipakai gerbang akses-portal agar layar pintasan tetap jalan. Perbarui bila menu dipindah.
# 2026-10-26: + layar di portal lain yang MENULIS ke API modul ini (dulu 403 untuk peran ber-portal terbatas):
#   Keuangan → klaim/penyelesaian dinas, master kategori & GL klaim (hr_expense), HPP job (prod_jobs),
#   ekspor laporan klien maklon dari HPP (mgmt_reports), backfill valuasi FG (prod_cmt_receive),
#   lengkapi master (rnd_master_product); SDM → review kasbon (fin_kasbon), HR AI Insights (prod_analytics);
#   Produksi/RnD → Master Produk, BOM & material baru (prod_master_product, rnd_master_product, wh_master).
ALSO_PORTALS = {
    "mgmt_reports": ["rnd", "finance", "production"], "mgmt_approval": ["hr"], "prod_vendor_cmt": ["maklon"],
    "prod_po": ["maklon"], "prod_vendor_shipment": ["maklon"], "prod_cmt_receive": ["maklon", "finance"],
    "prod_cmt_permak": ["maklon"], "prod_cmt_monitor": ["maklon"], "prod_buyer_shipment": ["maklon"],
    "prod_jobs": ["maklon", "finance"], "prod_variance": ["maklon"], "prod_cmt_billing": ["finance", "maklon"],
    "proc_match": ["finance"], "proc_shopping_list": ["warehouse"], "wh_material_issue": ["production"],
    "wh_sku_bridge": ["toko"], "acc_requests": ["rnd"], "fin_hpp": ["production"], "mkt_changelog": ["management"],
    "rnd_dashboard": ["management"], "hr_expense": ["finance"], "fin_kasbon": ["hr"], "prod_analytics": ["hr"],
    "fin_exec_report": ["management"],
    # 7 Des 2026: Keuangan mencairkan insentif Marketing dari layar yang sama (Insentif · Lihat + Pencairan · Setujui).
    "mkt_incentive": ["finance"],
    # 2026-11-09 (audit HR Tahap D): Asisten AI juga dibuka di Portal SDM (ruang `sdm`, tab AI SDM).
    "mgmt_asisten_ai": ["hr"],
    "prod_master_product": ["rnd"], "rnd_master_product": ["production", "finance"],
    "prod_cmt_override": ["maklon"],
    "wh_master": ["production", "rnd"],
    # 2026-11-02: tagihan CMT (posting/bayar) juga ditulis dari Portal Maklon (layar Tagihan CMT maklon) —
    #   `prod_cmt_billing` + "maklon" supaya aksi tulisnya tidak ditolak gerbang.
    # 2026-11-02 (K34/K25): Keuangan menyetujui pembatalan run gaji & membayar gaji/BPJS.
    "hr_payroll": ["finance"],
    # 2026-11-02 (K11): Retur Pembelian dibuat dari Karantina QC (Gudang) dan refund-nya dicatat dari
    #   layar Nota Debit (Keuangan).
    "proc_purchase_returns": ["warehouse", "finance"],
    # 2026-11-02 (K10): gudang menerima Retur Material (menu pintasan di Portal Gudang).
    "prod_material_req": ["warehouse"],
}
for _mod in MODULES:
    _mod["also_portals"] = ALSO_PORTALS.get(_mod["id"], [])

# ── Asisten AI (data) ── analitik Marketing baca-saja → modul BACA Marketing yang sudah ada.
# Endpoint `/api/marketing/analitik/*` (routes/marketing_analitik.py) hanya GET dan menyalin
# angka layar yang sudah ada, jadi izinnya mengikuti modul layar asalnya — tidak ada modul baru.
_ANALITIK_PATHS = {
    "mkt_dashboard": ("/api/marketing/analitik/penjualan", "/api/marketing/analitik/produk"),
    "mkt_targets": ("/api/marketing/analitik/target",),
    "mkt_content": ("/api/marketing/analitik/iklan",),
    "mkt_live": ("/api/marketing/analitik/live",),
    "fin_marketplace": ("/api/marketing/analitik/setoran",),
}
for _mod in MODULES:
    for _p in _ANALITIK_PATHS.get(_mod["id"], ()):
        if _p not in _mod["paths"]:
            _mod["paths"].append(_p)
# ── akhir Asisten AI (data) ──

# ── MKT-AI (9 Nov 2026) — layar baru Portal Marketing ikut modul yang sudah ada (tidak ada modul baru):
# impor banyak berkas = bagian "Input Sales & Impor Data"; Laporan AI = bagian "Dashboard & Laporan".
_MKT_AI = {
    "mkt_sales": (("marketing-impor-paket",), ("/api/marketing/impor-paket",)),
    "mkt_dashboard": (("marketing-laporan-ai",), ("/api/marketing/laporan-ai",)),
}
for _mod in MODULES:
    _menus, _paths = _MKT_AI.get(_mod["id"], ((), ()))
    for _m_id in _menus:
        if _m_id not in _mod["menus"]:
            _mod["menus"].append(_m_id)
    for _p in _paths:
        if _p not in _mod["paths"]:
            _mod["paths"].append(_p)
# ── akhir MKT-AI ──

# prefix API -> modul, urut dari prefix terpanjang (longest-prefix-match)
_PATH_INDEX = sorted(((p.rstrip("/"), m) for m in MODULES for p in m["paths"]), key=lambda x: -len(x[0]))

_APPROVE_TOKENS = {"approve", "approval", "reject", "verify", "confirm", "post", "unpost", "close", "reopen",
                   "finalize", "lock", "unlock", "decide", "decision", "release", "sign", "dispatch"}
_EXPORT_TOKENS = {"export", "pdf", "excel", "xlsx", "csv", "download", "print", "label", "labels"}
_READ_TOKENS = {"preview", "simulate", "search", "calculate", "lookup", "suggest", "estimate", "check",
                "compute", "query", "filter", "resolve"}

# Endpoint swalayan Portal Saya (karyawan bertindak untuk DIRINYA SENDIRI) — dilewati gerbang modul karena
# Portal Saya terbuka untuk semua karyawan, sedangkan path-nya milik modul SDM/Keuangan. Kepemilikan dijaga
# handler masing-masing (`resolve_employee_for` / cek pemilik; atas nama orang lain hanya HR).
SELF_SERVICE = (
    # 7 Des 2026: aturan bulan Marketing (tanggal mulai) dibaca semua layar yang menampilkan bulan Marketing — baca saja.
    ("GET", r"/api/marketing/settings/bulan"),
    # 10 Des 2026: periode anggaran Marketing dibaca Anggaran, Dashboard, Laporan Rapat Mingguan & Laporan AI — baca saja.
    ("GET", r"/api/marketing/settings/periode(/sekitar|/selesai)?"),
    ("POST", r"/api/rahaza/attendance/selfie/clock-(in|out)"),
    ("POST", r"/api/rahaza/attendance/sessions/(start|end)"),
    ("POST", r"/api/rahaza/attendance/permits/[^/]+/cancel"),
    # 2026-11-07 (Tahap 7): "Ajukan koreksi absen" di Portal Saya › Absen Saya dulu ditolak gerbang ("tidak
    # diberi akses Portal SDM") untuk 9 peran staf. Handler: resolve_employee_for / pemohon-atau-HR.
    ("POST", r"/api/rahaza/attendance/corrections"),
    ("POST", r"/api/rahaza/attendance/corrections/[^/]+/cancel"),
    # Tahap 7 (keputusan owner): tombol Batalkan lembur & kasbon yang masih menunggu, jadwal shift sendiri.
    # Handler: milik sendiri saja (HR/Keuangan boleh semua) + klaim atomik status menunggu (409 bila sudah diputus).
    ("DELETE", r"/api/rahaza/overtime/[^/]+"),
    ("POST", r"/api/dewi/kasbon/requests/[^/]+/cancel"),
    ("GET", r"/api/rahaza/attendance/my-schedule"),
    ("POST", r"/api/rahaza/leaves/(request|upload-document)"),
    ("POST", r"/api/rahaza/leaves/[^/]+/cancel"),
    ("POST", r"/api/rahaza/overtime"),
    ("GET", r"/api/rahaza/payslips/[^/]+/pdf"),
    ("POST", r"/api/dewi/kasbon/requests"),
    # Monitoring Staf (10 Nov 2026): Portal Saya › Dashboard "Kewajiban saya" — milik sendiri (handler: user login).
    ("GET", r"/api/pantau-staf/saya"),
    # 16 Nov 2026 (layar owner: Portal Saya › Cuti & Lembur, "Jenis izin/cuti" kosong untuk Host Live): 11 panggilan
    # Portal Saya / Absen ditolak gerbang untuk 16 dari 19 peran non-SDM. Handler: data referensi (jenis cuti, hari
    # kerja, lokasi kantor) atau milik sendiri — lembur (is_ot_approver = centang), koreksi saya, status absen dan
    # biometrik HP (resolve_employee_for: karyawan lain hanya dengan centang SDM).
    ("GET", r"/api/rahaza/leave-types"),
    ("GET", r"/api/rahaza/leaves/working-days"),
    ("GET", r"/api/rahaza/overtime"),
    ("GET", r"/api/rahaza/attendance/corrections/my"),
    ("GET", r"/api/rahaza/attendance/my-status"),
    ("GET", r"/api/rahaza/attendance/office-location"),
    ("POST", r"/api/rahaza/attendance/webauthn/(auth/options|clock-in|clock-out|register/options|register/verify)"),
)
_SELF_SERVICE_RX = [(m, re.compile(p + r"/?")) for m, p in SELF_SERVICE]


def perm_key(module_id: str, action: str) -> str:
    return f"mod.{module_id}.{action}"


def match_module(path: str):
    p = (path or "").rstrip("/")
    for prefix, mod in _PATH_INDEX:
        if p == prefix or p.startswith(prefix + "/"):
            return mod
    return None


def is_self_service(method: str, path: str) -> bool:
    """True bila request = aksi swalayan Portal Saya (lihat SELF_SERVICE)."""
    method = (method or "GET").upper()
    return any(m == method and rx.fullmatch(path or "") for m, rx in _SELF_SERVICE_RX)


def detect_action(method: str, path: str, module: dict) -> str:
    """Tentukan aksi dari method + kata kunci path (mis. /approve, /export, /pdf)."""
    method = (method or "GET").upper()
    tokens = set(re.split(r"[/\-_.]+", (path or "").lower()))
    acts = module["actions"]
    if tokens & _EXPORT_TOKENS and "export" in acts:
        return "export"
    if method in ("GET", "HEAD", "OPTIONS"):
        return "view"
    if tokens & _APPROVE_TOKENS and "approve" in acts:
        return "approve"
    if method == "POST" and tokens & _READ_TOKENS:
        return "view"
    action = {"POST": "create", "PUT": "edit", "PATCH": "edit", "DELETE": "delete"}.get(method, "edit")
    if action not in acts:
        action = "edit" if "edit" in acts else ("create" if "create" in acts else "view")
    return action


_ENDPOINT_RULES_RX = [(m.upper(), re.compile(p + r"/?"), MODULE_BY_ID[mid], act) for m, p, mid, act in ENDPOINT_RULES]
assert all(act in MODULE_BY_ID[mid]["actions"] for _, _, mid, act in ENDPOINT_RULES), "ENDPOINT_RULES: aksi tidak ada"


@lru_cache(maxsize=8192)
def resolve(method: str, path: str):
    """(modul, aksi) yang mengatur satu permintaan — SATU aturan untuk gerbang modul dan penjaga di kode.

    Urutan: ENDPOINT_RULES (pengecualian per endpoint) → prefix terpanjang + `detect_action`. (None, None) bila
    endpoint tidak tercatat di katalog.
    """
    method = (method or "GET").upper()
    for m, rx, mod, act in _ENDPOINT_RULES_RX:
        if m == method and rx.fullmatch(path or ""):
            return mod, act
    mod = match_module(path)
    return (mod, detect_action(method, path, mod)) if mod else (None, None)


def request_key(method: str, path: str) -> str | None:
    """Kunci centang `mod.<modul>.<aksi>` yang boleh meloloskan PENJAGA DI KODE untuk permintaan ini.

    None = di luar katalog, ATAU aksi tulis (POST/PUT/PATCH/DELETE) yang hanya jatuh ke "Lihat" karena modulnya tidak
    punya aksi tulis — centang Lihat tidak pernah meloloskan perubahan data (POST baca seperti /preview tetap Lihat).
    """
    mod, act = resolve(method, path)
    if not mod:
        return None
    if act == "view" and (method or "GET").upper() not in ("GET", "HEAD", "OPTIONS"):
        tokens = set(re.split(r"[/\-_.]+", (path or "").lower()))
        if not tokens & _READ_TOKENS:
            return None
    return perm_key(mod["id"], act)


# 14 Nov 2026 (owner: R&D ditolak "Buat varian" walau "Master Produk RnD (Kategori, Varian, BOM, Ukuran, Warna)"
# sudah dicentang penuh). Satu master produk dibuka dari dua portal: tab Varian / SKU di Master Produk RnD memanggil
# layanan varian yang tercatat di modul Produksi `prod_master_product`. Untuk layanan di bawah ini, centang aksi YANG
# SAMA pada modul setara juga meloloskan permintaan. Ubah/hapus MODEL tetap hanya mengikuti modul Produksi.
MODUL_SETARA: tuple[tuple[str, str], ...] = (
    (r"/api/rahaza/variants(/.*)?", "rnd_master_product"),
    (r"/api/rahaza/models/[^/]+/variants(/.*)?", "rnd_master_product"),
    (r"/api/rahaza/boms/relink-materials", "rnd_master_product"),
    # Portal Aksesoris › Stok Opname memakai layar & layanan opname yang sama dengan Gudang (`/api/wms/opname3`).
    # Centang "Stok Opname Aksesoris" juga meloloskan buat/hitung/ajukan; PERSETUJUAN tetap dipisah per asal sesi
    # di routes/wms_opname3 (sesi aksesoris = centang aksesoris, sesi gudang = centang Opname Stok Gudang).
    (r"/api/wms/opname3(/.*)?", "acc_opname"),
    # 14 Nov 2026 (owner: akun PIC toko — Dashboard Marketing "Angka siklus … tidak bisa dimuat: tidak punya izin
    # 'Lihat' pada modul 'Target & Anggaran' (Portal Manajemen)"). Layar Target & Anggaran (dan bagian siklus
    # Dashboard Marketing) dipakai dua portal: Marketing (`mkt_targets`) dan Manajemen (`mgmt_marketing_cycle`).
    # Centang modul mana pun berlaku untuk layanan keduanya.
    (r"/api/marketing/cycle(/.*)?", "mkt_targets"),
    # 7 Des 2026: + setelan bulan Marketing (tombol "Atur bulan Marketing" di layar yang sama).
    (r"/api/marketing/(targets|budget|settings/bulan)(/.*)?", "mgmt_marketing_cycle"),
    # 30 Nov 2026: "Kembalikan dengan alasan" dipakai Accounting (Diajukan → Draf) dan pemilik (Dicek → Diajukan).
    (r"/api/rahaza/payroll-runs/[^/]+/return", "hr_payroll_final"),
)
_MODUL_SETARA_RX = [(re.compile(p + r"/?"), MODULE_BY_ID[mid]) for p, mid in MODUL_SETARA]


# ── 14 Nov 2026 — LAYANAN IKUT TERBUKA OTOMATIS (owner: "saya tidak ingin ada seperti ini dimanapun di setiap role …
# apa yang harus di ceklis di portal lain ikut juga"). Kasus: Kelola Akun › kolom Saldo platform memanggil layanan
# Keuangan `fin_marketplace`; Master Produk RnD › Buat varian memanggil `prod_master_product`; Dashboard Marketing
# memanggil siklus `mgmt_marketing_cycle`. Peta menu → layanan dibaca STATIS dari kode layar
# (`scripts/akses/peta_menu_layanan.py` → `peta_menu_layanan.json`, dijaga `--check` di CI). Untuk tiap menu milik
# modul M yang layarnya memanggil layanan E milik modul N (N bukan pemilik menu itu), centang aksi YANG SAMA di M
# (aksi = `resolve(E)`, harus ada di M.actions) juga meloloskan E. `MODUL_SETARA` manual di atas tetap berlaku.
#
# Tidak ikut terbuka otomatis (kotak centang sendiri, keputusan owner): layanan ENDPOINT_RULES (mis. uang keluar K25,
# keputusan QC), modul tanpa menu (Pembayaran & Pencairan, Opname Stok Gudang), dan daftar `TANPA_IKUT_OTOMATIS`.
_PETA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "peta_menu_layanan.json")

# (metode, regex path penuh, modul pemilik menu atau None = semua, alasan untuk layar Kontrol Akses)
TANPA_IKUT_OTOMATIS: tuple[tuple[str, str, str | None, str], ...] = (
    # 14 Nov 2026 (owner, kasus R&D): "Ubah/hapus MODEL tetap hanya mengikuti modul Produksi" — layar Master Produk
    # RnD (dan Order Cutting) memakai layanan model yang sama, tetapi menulis data model tetap butuh centang
    # Master Produk (Produksi).
    ("POST|PUT|PATCH|DELETE", r"/api/rahaza/models(/[^/]+)?", None,
     "Tambah, ubah, atau hapus model tetap mengikuti centang modul Produksi (keputusan owner)."),
)
_TANPA_OTOMATIS_RX = [(set(m.split("|")), re.compile(p + r"/?"), mid, alasan) for m, p, mid, alasan in TANPA_IKUT_OTOMATIS]
# Modul yang layanannya TIDAK PERNAH ikut terbuka dari centang modul lain (data rahasia / berdampak uang).
MODUL_TANPA_IKUT_OTOMATIS: dict[str, str] = {
    # Gaji & struktur gaji: sama alasannya dengan K33 (Laporan Eksekutif dipisah karena memuat total gaji).
    "hr_payroll": "Data gaji hanya terbuka lewat centang 'Penggajian & Struktur Gaji' sendiri.",
    "hr_payroll_rules": "Aturan potongan gaji dicentang sendiri (keputusan owner 30 Nov).",
    "fin_exec_report": "Laporan Eksekutif memuat total gaji, jadi dicentang sendiri (keputusan owner K33).",
    # 14 Nov 2026 (tahap 2): "Input atas nama CMT" berdampak langsung ke tagihan CMT — kotak centang sendiri.
    "prod_cmt_override": "Input atas nama Vendor CMT berdampak ke tagihan CMT, jadi dicentang sendiri.",
    # 7 Des 2026: nominal insentif per orang (setara data gaji) — dicentang sendiri.
    "mkt_incentive": "Insentif Marketing memuat nominal per orang, jadi dicentang sendiri.",
}
assert all(m in MODULE_BY_ID for m in MODUL_TANPA_IKUT_OTOMATIS), "MODUL_TANPA_IKUT_OTOMATIS: modul tidak ada"

MENU_PEMILIK: dict[str, list[dict]] = {}
for _mod in MODULES:
    for _menu in _mod["menus"]:
        MENU_PEMILIK.setdefault(_menu, []).append(_mod)

_PETA: dict[str, list[tuple[str, str]]] = {}
_OTOMATIS_INDEKS: dict[tuple, list[tuple[tuple, str]]] = {}     # (metode, n segmen, modul N, aksi) → [(pola, M)]
PASANGAN_OTOMATIS: list[tuple[str, str, str, str, str, str]] = []  # (menu, metode, path, modul N, aksi, modul M)
_LAYANAN_MENU: dict[str, list[tuple[str, tuple[str, ...]]]] = {}  # menu → [(aksi, kunci yang meloloskan)]


def _aturan_endpoint(method: str, path: str):
    method = (method or "GET").upper()
    for m, rx, mod, act in _ENDPOINT_RULES_RX:
        if m == method and rx.fullmatch(path or ""):
            return mod, act
    return None


def sebab_terpisah(method: str, path: str, pemilik_menu: str | None = None) -> str | None:
    """Alasan layanan ini TIDAK ikut terbuka otomatis dari centang modul pemilik menu (None = boleh ikut)."""
    method = (method or "GET").upper()
    if _aturan_endpoint(method, path):
        return "Layanan ini punya kotak centang sendiri (aturan khusus per layanan)."
    mod, _ = resolve(method, path)
    if mod and mod["id"] in MODUL_TANPA_IKUT_OTOMATIS:
        return MODUL_TANPA_IKUT_OTOMATIS[mod["id"]]
    if mod and not mod["menus"]:
        return f"Modul '{mod['label']}' sengaja dipisah dan wajib dicentang sendiri."
    for metode, rx, mid, alasan in _TANPA_OTOMATIS_RX:
        if method in metode and (mid is None or mid == pemilik_menu) and rx.fullmatch(path or ""):
            return alasan
    return None


def _segmen(path: str) -> tuple[str, ...]:
    return tuple(s for s in (path or "").split("/") if s)


def _muat_peta() -> dict:
    """Baca `peta_menu_layanan.json` dengan aman: berkas hilang/rusak → tanpa layanan ikut otomatis (dicatat di log)."""
    try:
        with open(_PETA_PATH, encoding="utf-8") as fh:
            raw = json.load(fh)
    except FileNotFoundError:
        logger.warning("[module-catalog] %s tidak ada — layanan tidak ikut terbuka otomatis", _PETA_PATH)
        return {}
    except Exception:  # noqa: BLE001 — berkas rusak tidak boleh menjatuhkan server
        logger.exception("[module-catalog] %s rusak — layanan tidak ikut terbuka otomatis", _PETA_PATH)
        return {}
    if not isinstance(raw, dict):
        logger.error("[module-catalog] %s bukan objek — diabaikan", _PETA_PATH)
        return {}
    peta = {}
    for menu, daftar in raw.items():
        if isinstance(menu, str) and isinstance(daftar, list):
            peta[menu] = [(str(x[0]).upper(), str(x[1])) for x in daftar
                          if isinstance(x, (list, tuple)) and len(x) == 2 and str(x[1]).startswith("/api/")]
    return peta


def pasang_peta(peta: dict | None) -> None:
    """Bangun indeks layanan ikut-otomatis (sekali saat impor; uji boleh memasang peta tiruan)."""
    global _PETA
    _PETA = {m: [(str(a).upper(), str(b)) for a, b in v] for m, v in (peta or {}).items()}
    _OTOMATIS_INDEKS.clear()
    PASANGAN_OTOMATIS.clear()
    _LAYANAN_MENU.clear()
    for menu, layanan in sorted(_PETA.items()):
        pemilik = MENU_PEMILIK.get(menu) or []
        pemilik_id = {m["id"] for m in pemilik}
        for method, path in layanan:
            n, act = resolve(method, path)
            if not n or n["id"] in pemilik_id or is_self_service(method, path):
                continue
            if act == "view" and n["lookup"]:
                continue
            for m in pemilik:
                if act not in m["actions"] or sebab_terpisah(method, path, m["id"]):
                    continue
                kunci = (method, len(_segmen(path)), n["id"], act)
                _OTOMATIS_INDEKS.setdefault(kunci, []).append((_segmen(path), m["id"]))
                PASANGAN_OTOMATIS.append((menu, method, path, n["id"], act, m["id"]))
    # Arah balik (menu_access): aksi layanan yang dipanggil layar menu → kunci centang yang meloloskannya.
    for menu, layanan in _PETA.items():
        out = set()
        for method, path in layanan:
            if is_self_service(method, path):
                continue
            mod, act, kunci = kunci_lolos(method, path)
            if mod:
                out.add((act, tuple(kunci)))
        if out:
            _LAYANAN_MENU[menu] = sorted(out)


def layanan_menu(menu: str) -> list[tuple[str, str]]:
    """[(METODE, path)] yang dipanggil layar menu ini menurut peta (path generik: segmen `x`)."""
    return list(_PETA.get(menu) or [])


def _modul_otomatis(method: str, path: str, mod: dict, act: str) -> list[str]:
    segs = _segmen(path)
    out = []
    for pola, mid in _OTOMATIS_INDEKS.get((method, len(segs), mod["id"], act), ()):
        if mid not in out and all(p == "x" or p == q for p, q in zip(pola, segs)):
            out.append(mid)
    return out


def modul_setara(method: str, path: str, otomatis: bool = True) -> list[dict]:
    """Modul lain yang centang aksinya (aksi sama dengan `resolve`) juga meloloskan permintaan ini.

    = `MODUL_SETARA` manual + (bila `otomatis`) modul pemilik menu yang layarnya memanggil layanan ini (peta).
    """
    mod, act = resolve(method, path)
    if not mod:
        return []
    out = [alt for rx, alt in _MODUL_SETARA_RX
           if alt["id"] != mod["id"] and act in alt["actions"] and rx.fullmatch(path or "")]
    if otomatis and not _aturan_endpoint(method, path):
        for mid in _modul_otomatis((method or "GET").upper(), (path or "").rstrip("/"), mod, act):
            alt = MODULE_BY_ID[mid]
            if alt["id"] != mod["id"] and alt not in out and act in alt["actions"]:
                out.append(alt)
    return out


def kunci_lolos(method: str, path: str, otomatis: bool = True) -> tuple[dict | None, str | None, list[str]]:
    """(modul, aksi, kunci centang yang meloloskan permintaan ini): kunci modulnya + kunci modul setara/otomatis."""
    mod, act = resolve(method, path)
    if not mod:
        return None, None, []
    return mod, act, [perm_key(mod["id"], act)] + [perm_key(alt["id"], act)
                                                   for alt in modul_setara(method, path, otomatis)]


def putuskan(method: str, path: str, perms, portal_diizinkan=None, otomatis: bool = True):
    """SATU fungsi inti keputusan gerbang modul, tanpa DB (middleware `module_permission_gate.evaluate` dan
    pemeriksa akses `core.cek_akses`). None = lolos; selain itu (modul, aksi, 'portal'|'perm').

    `perms` = kunci centang peran + orang (sudah termasuk izin tersirat); `portal_diizinkan` = portal efektif peran
    (`routes.shared.effective_portals`) atau None bila portal peran belum diatur (tanpa cek portal). Peran super,
    peran eksternal, dan token kosong ditangani pemanggil.
    """
    mod, action = resolve(method, path)
    if not mod or is_self_service(method, path):
        return None
    perms = perms if isinstance(perms, (set, frozenset)) else set(perms or ())
    if "*" in perms:
        return None
    if action == "view" and mod["lookup"]:
        return None
    setara = modul_setara(method, path, otomatis)
    # 1) Akses PORTAL (khusus aksi tulis/approve/export; baca lintas-portal tetap untuk layar pintasan):
    #    10 Nov 2026: portal dicentang = FINAL (bawaan kode tidak lagi ditambahkan) — routes.shared.effective_portals.
    if portal_diizinkan is not None and action != "view":
        allowed = set(portal_diizinkan) | granular_portals(perms)
        portal_modul = {mod["portal"], *mod["also_portals"]}
        manual = modul_setara(method, path, otomatis=False) if otomatis else setara
        for alt in setara:
            # modul ikut-otomatis: hanya portal modul itu sendiri (layar menunya), bukan pintasan lintas-portalnya
            portal_modul |= {alt["portal"], *alt["also_portals"]} if alt in manual else {alt["portal"]}
        if not (portal_modul & allowed):
            return mod, action, "portal"
    # 2) Izin per modul: wajib dicentang (tanpa aturan lama per portal sejak 13 Nov 2026).
    if perm_key(mod["id"], action) in perms or any(perm_key(alt["id"], action) in perms for alt in setara):
        return None
    return mod, action, "perm"


def request_keys_setara(method: str, path: str) -> list[str]:
    """Kunci centang setara untuk PENJAGA DI KODE (lihat `MODUL_SETARA`); kosong bila `request_key` kosong."""
    if not request_key(method, path):
        return []
    _, act = resolve(method, path)
    return [perm_key(alt["id"], act) for alt in modul_setara(method, path)]


def _parse(key: str):
    parts = key.split(".")
    if len(parts) == 3 and parts[0] == "mod" and parts[1] in MODULE_BY_ID:
        return MODULE_BY_ID[parts[1]], parts[2]
    return None, None


def granular_portals(keys) -> set:
    """Portal yang sudah diatur owner secara granular untuk kumpulan izin ini."""
    out = set()
    for k in keys or ():
        mod, _ = _parse(k)
        if mod:
            out.add(mod["portal"])
    return out


def view_portals(keys) -> set:
    """Portal pemilik modul yang diberi izin `view` — portal ini ikut terbuka di pemilih portal."""
    out = set()
    for k in keys or ():
        mod, act = _parse(k)
        if mod and act == "view":
            out.add(mod["portal"])
    return out


def expand_permissions(keys) -> list:
    """Tambahkan izin lama yang tersirat dari izin granular (agar penjaga lama tetap konsisten)."""
    out = set(k for k in (keys or ()) if k)
    for k in list(out):
        mod, act = _parse(k)
        if not mod:
            continue
        imp = mod["implies"]
        out.update(imp.get(act, []))
        if act in ("create", "edit", "delete"):
            out.update(imp.get("manage", []))
    return sorted(out)


def menu_access(keys, is_super: bool = False) -> tuple[list, dict]:
    """(menu tersembunyi, {menu_id: [aksi]}) untuk SEMUA portal katalog.

    13 Nov 2026: tidak ada lagi portal "belum granular" — menu modul tanpa centang Lihat disembunyikan di mana pun
    (dulu hanya di portal yang sudah punya satu centang `mod.*`).
    """
    if is_super or "*" in (keys or ()):
        return [], {}
    keys = set(keys or ())
    gportals = set(GRANULAR_PORTALS)
    access: dict = {}
    for mod in MODULES:
        if mod["portal"] not in gportals:
            continue
        acts = [a for a in mod["actions"] if perm_key(mod["id"], a) in keys]
        for menu in mod["menus"]:
            prev = set(access.get(menu, []))
            access[menu] = sorted(prev | set(acts))
    # 14 Nov 2026 (owner: tombol "Input biaya iklan" hilang di Laporan Marketing): aksi yang TIDAK DIMILIKI modul
    # pemilik menu (mis. "Dashboard & Laporan Marketing" hanya Lihat/Unduh) memang tidak bisa dicentang di modul itu —
    # tombolnya milik modul lain (Input biaya iklan → modul iklan). Layar tidak menyembunyikannya; gerbang server dan
    # centang modul pemilik layanan yang memutuskan.
    dimiliki: dict = {}
    for mod in MODULES:
        for menu in mod["menus"]:
            dimiliki.setdefault(menu, set()).update(mod["actions"])
    # Diperketat 14 Nov (owner: "saya tidak ingin ada seperti ini dimanapun"): aksi tak-dimiliki yang layanannya
    # TERPETA (peta menu → layanan) hanya muncul lewat arah balik di bawah — yaitu bila peran memang memegang kunci
    # yang meloloskan layanan itu. Dulu semua aksi tak-dimiliki selalu tampil, sehingga mis. Host Live melihat tombol
    # Input biaya iklan lalu ditolak. Aksi yang layanannya tidak terpeta tetap tampil seperti PR #78.
    for menu, acts in list(access.items()):
        if "view" in acts:
            terpeta = {a for a, _ in _LAYANAN_MENU.get(menu, ())}
            access[menu] = sorted(set(acts) | (set(ACTIONS) - dimiliki.get(menu, set()) - terpeta))
    hidden = sorted(m for m, acts in access.items() if "view" not in acts)
    # 14 Nov 2026 (arah balik, owner: tombol "Input biaya iklan" di Laporan Marketing tidak tampil walau server
    # meloloskannya): aksi efektif menu = centang modul pemilik menu DITAMBAH aksi layanan yang dipanggil layar menu
    # itu (peta menu → layanan) bila peran memegang kunci yang meloloskannya di gerbang (`kunci_lolos`). Hanya untuk
    # menu yang sudah terlihat — terlihat/tersembunyi tetap mengikuti centang Lihat modul pemiliknya.
    for menu, acts in access.items():
        if "view" not in acts:
            continue
        tambah = {a for a, kunci in _LAYANAN_MENU.get(menu, ()) if any(k in keys for k in kunci)}
        if tambah - set(acts):
            access[menu] = sorted(set(acts) | tambah)
    # Menu pintasan modul portal lain (ALSO_PORTALS) di portal yang sudah granular: tanpa izin Lihat
    # modul pemiliknya → disembunyikan HANYA di portal pintasan itu (format "<portal>::<menu>").
    for mod in MODULES:
        if mod["portal"] in gportals or perm_key(mod["id"], "view") in keys:
            continue
        for p in set(mod["also_portals"]) & gportals:
            hidden += [f"{p}::{menu}" for menu in mod["menus"]]
    return hidden, access


def grouped_modules(portal: str) -> list[dict]:
    """Modul granular sebuah portal dalam bentuk katalog (dipakai permission_catalog)."""
    out = []
    for mod in MODULES:
        if mod["portal"] != portal:
            continue
        perms = [{
            "key": perm_key(mod["id"], a), "action": a,
            "description": f"{ACTION_LABELS[a]} — {mod['label']}",
        } for a in mod["actions"]]
        perms += [{"key": k, "action": act, "description": desc} for (k, act, desc) in mod["extras"]]
        out.append({"id": mod["id"], "label": mod["label"], "granular": True,
                    "menus": mod["menus"], "lookup": mod["lookup"], "perms": perms})
    return out


def all_granular_keys() -> set:
    return {perm_key(m["id"], a) for m in MODULES for a in m["actions"]}


# Awalan izin lama tingkat portal (`<awalan>.view/manage/approve`) bila berbeda dengan id portal.
_PORTAL_LEGACY_PREFIX = {"procurement": "purchasing"}


def suggest_from_legacy(keys, portal: str, has_portal_access: bool, strict: bool = False) -> list:
    """Usulan izin `mod.*` untuk satu portal yang setara dengan izin lama + akses portal.

    Aksi dengan pemetaan `implies` diberikan bila SEMUA izin lama itu dimiliki; aksi tanpa
    pemetaan diberikan bila peran sudah bisa membuka portalnya (aturan lama = penjaga router).
    Aksi apa pun otomatis ikut memberi `view`.

    `strict` (migrasi 13 Nov 2026): bila peran MEMEGANG izin lama tingkat portal (`<portal>.view/manage/approve`),
    aksi tanpa pemetaan hanya diberikan sesuai izin itu — Lihat/Unduh butuh view atau manage, Tambah/Ubah/Hapus
    butuh manage, Setujui butuh approve — supaya konversi tidak memberi lebih dari yang dipegang sekarang.
    """
    keys = set(keys or ())
    pre = _PORTAL_LEGACY_PREFIX.get(portal, portal)
    portal_keys = {a for a in ("view", "manage", "approve") if f"{pre}.{a}" in keys} if strict else set()

    def _tanpa_pemetaan(act):
        if not portal_keys:
            return has_portal_access
        if act in ("view", "export"):
            return bool(portal_keys & {"view", "manage"})
        if act in ("create", "edit", "delete"):
            return "manage" in portal_keys
        return act in portal_keys
    out = []
    for mod in MODULES:
        if mod["portal"] != portal:
            continue
        imp = mod["implies"]
        granted = []
        for act in mod["actions"]:
            need = imp.get(act) or (imp.get("manage") if act in ("create", "edit", "delete") else None)
            ok = all(k in keys for k in need) if need else _tanpa_pemetaan(act)
            if ok:
                granted.append(act)
        if granted and "view" in mod["actions"] and "view" not in granted:
            granted.append("view")
        if not granted and has_portal_access and "view" in mod["actions"]:
            granted.append("view")
        out += [perm_key(mod["id"], a) for a in granted]
    return out


# Indeks layanan ikut-otomatis dibangun sekali saat impor (lihat `pasang_peta`).
pasang_peta(_muat_peta())
