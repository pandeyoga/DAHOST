# Bulan Marketing kalender + Insentif & Bonus Marketing — Rencana Kerja

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Bulan Marketing ikut bulan kalender (tanggal mulai bisa diatur, berlaku mulai bulan tertentu), dan satu modul
Insentif & Bonus Marketing (staf + kreator) yang menghitung per bulan Marketing, disetujui pemilik, berjurnal, lalu
dicairkan Keuangan terpisah dari gaji dengan PPh 21 sesuai setelan.

**Architecture:**
- `core/bulan_marketing.py` tetap satu-satunya aturan bulan Marketing; aturannya kini dibaca dari setelan berversi
  (`marketing_settings` id `bulan`) yang di-cache per proses. Frontend `lib/waktu.js` sama, dimuat dari API.
- Paket baru `core/insentif_marketing/` (hitung murni · batch · jurnal · pencairan · pajak) + satu router
  `routes/marketing_incentive.py` + satu layar `MarketingIncentiveModule.jsx`.
- Kreator tetap diatur di layar KOL (`routes/marketing_kol_incentive.py` `_summary` = satu rumus); modul insentif
  membacanya.
- Tiga PR: (1) bulan Marketing, (2) skema + hitung + setujui + jurnal + layar, (3) pencairan + PPh 21 + layar
  pencairan.

**Tech Stack:** FastAPI + Motor (MongoDB), pytest hermetik (`tests/unit/_fake_mongo.FakeDB`), React (CRA/craco),
`components/erp/layout/PageLayout`, jest lewat image Docker `uji-tajam-fe-dev`.

**Spec:** `docs/superpowers/specs/2026-12-07-bulan-marketing-insentif-design.md` (disetujui pengguna 7 Des 2026:
"Ya, setujui").

## Global Constraints

- **Teks layar:** bahasa Indonesia, huruf besar hanya di awal; tanpa istilah program (`snake_case`, nama koleksi).
- **Layar:** setiap layar memakai `PageLayout`; popup hanya untuk formulir pendek/konfirmasi; komponen standar
  (`Button`, `SmartNativeSelect`, `PeriodPicker`, `StatusBadge`, `EmptyState`, `TabelData`, `FormPopup`/`Isian`,
  `confirmDialog`, `DetailPanel`/`RowDetail`); tanpa `p-6`/`mt-8`/`max-w-* mx-auto`; warna hanya token.
- **Repo publik:** uji dan contoh tanpa nama staf/kreator/toko sungguhan ("Toko Uji", "Staf Uji", angka bulat).
- **Uang:** Rupiah bulat (`int`), pembulatan `round()`.
- **CV:** semua jurnal insentif di CV Dewi Aditya (`core.entities.DA`).
- **Satu sumber:** jangan menulis aturan bulan Marketing di luar `core/bulan_marketing.py` / `lib/waktu.js`; jangan
  membuat konfigurasi insentif kreator kedua.
- **Hanya Keuangan yang membayar:** endpoint cair/batal cair = `fin_pencairan` · `approve` (ENDPOINT_RULES).
- **Uji backend:** `MONGO_URL=mongodb://127.0.0.1:1`, `JWT_SECRET` lewat `os.environ.setdefault(...)` bila modul
  mengimpor auth; venv `…/scratchpad/venv/Scripts/python.exe`; gate dengan `PYTHONIOENCODING=utf-8`.
- **Data VPS** hanya diubah lewat skrip `backend/scripts/migrations/` (pratinjau → backup → `--apply`).

## Keputusan pembangun saat menyusun rencana (menyimpang/melengkapi spec)

1. **Akun hutang staf = 2-1210 "Hutang Bonus Karyawan"** (sudah ada). 2-1610 di spec sudah dipakai "Hutang Angsuran
   Kendaraan". Kreator: beban 6-1120 Biaya Endorsement, hutang 2-1600. Semua lewat profil posting
   `marketing_incentive` (Accounting bisa mengganti di Profil Posting).
2. **Konfigurasi kreator tetap di data kreator** (layar KOL). Tidak ada skema kreator salinan (AGENTS.md: jangan
   konfigurasi kedua). Server: 0 kreator aktif ber-insentif → tidak ada data yang dipindah. PPh 21 kreator selalu
   "di luar ERP".
3. **Satu batch per bulan Marketing** (baris staf + kreator + koreksi).
4. **PR 1 tanpa migrasi:** setelan kosong = kalender untuk semua bulan (sama dengan isi migrasi spec). Dokumen setelan
   dibuat saat pertama disimpan.
5. **Kartu "Bulan Marketing" di layar Target & Anggaran** (centang Target & Anggaran · Ubah) — tidak ada layar
   pengaturan Marketing umum. Setelan pencairan = tab Pengaturan layar Insentif (centang Insentif · Ubah).
6. **Perubahan tanggal mulai hanya untuk bulan sesudah bulan Marketing berjalan.**
7. **Pembagian `bagi` berlaku untuk semua toko satu skema**; pembagian berbeda per toko = skema per toko.
8. **Koreksi** memeriksa 2 bulan Marketing sebelumnya, memakai penerima & skema yang tersimpan saat disetujui.
9. **Frekuensi tiap N bulan** jatuh di bulan Januari, lalu tiap N bulan (N=3 → Jan/Apr/Jul/Okt).
10. **Kelebihan potong PPh 21 (mode potong saat cair)** dikembalikan oleh perhitungan setahun yang sudah ada
    (`pph21_line` Desember/bulan terakhir), bukan per bulan.
11. **Keuangan membayar dari layar Insentif yang sama**, dibuka di Portal Keuangan (`ALSO_PORTALS`); perlu centang
    Insentif · Lihat + Pembayaran & Pencairan · Setujui.
12. **Bulan pajak insentif** = bulan gaji yang memuat tanggal cair (`core.workdays.bulan_gaji_dari`); bila run gaji
    bulan itu sudah lewat draf → bulan gaji berikutnya; bila masih draf → peringatan "hitung ulang" di run itu.

## Review Focus

1. **Toko tanpa target bulan itu** → capaian kosong: bonus target 0, persen omzet tanpa syarat capaian tetap dibayar
   (uji Task 5).
2. **PIC toko berganti sesudah disetujui** → koreksi tetap ke penerima lama yang tersimpan, bukan −X/+X ke dua orang
   (uji Task 7).
3. **Total penerima minus/di bawah minimum** → tidak bisa dicairkan, tampil "dibawa"; minus tidak pernah masuk gaji
   (uji Task 13).
4. **Tombol ditekan dua kali** (hitung/setujui/cairkan) → kedua kalinya 409, jurnal tidak ganda (uji Task 8, 14).
5. **Penerima belum terhubung ke data karyawan** pada mode PPh 21 gaji/potong saat cair → peringatan saat hitung,
   cair ditolak dengan kalimat jelas (uji Task 7, 14).

---

# PR 1 — Bulan Marketing berversi

### Task 1: Aturan bulan Marketing berversi (backend)

**Files:**
- Modify: `backend/core/bulan_marketing.py`
- Create: `backend/tests/unit/conftest.py`
- Create: `backend/tests/unit/test_bulan_marketing_versi.py`
- Modify: `backend/tests/unit/test_bulan_marketing_26_25.py` + uji lain yang terpaku 26–25 (daftar: `test_anggaran_minggu_senin`, `test_asisten_ai_c_harga`, `test_asisten_ai_data`, `test_mkt_inti_laporan` — periksa saat suite dijalankan)

**Interfaces:**
- Produces (`core.bulan_marketing`):
  - `KOLEKSI = "marketing_settings"`, `ID_SETELAN = "bulan"`
  - `VERSI_BAWAAN = ({"berlaku_mulai": "2000-01", "hari_mulai": 1},)`
  - `normalisasi_versi(versi: Iterable[dict]) -> list[dict]` — urut naik; `ValueError` (pesan Indonesia) bila kosong,
    `berlaku_mulai` bukan `YYYY-MM`, `hari_mulai` bukan 1..28, bulan ganda.
  - `atur_versi(versi) -> None`, `versi_aktif() -> list[dict]`, `hari_mulai(y, m) -> int`, `akhir(y, m) -> date`
  - `async muat(db) -> list[dict]` (dokumen kosong/rusak → bawaan, rusak dicatat log), `async segarkan(db, umur_maks=300.0)`
  - Fungsi lama tetap (tanda tangan sama): `rentang_date`, `rentang`, `rentang_periode`, `rentang_utc`, `bulan_dari`,
    `periode_dari`, `bulan_berjalan`, `jumlah_hari`, `hari_berlalu`, `label`. `HARI_TUTUP` dihapus.
- Aturan: `akhir(y,m)` = hari terakhir bulan bila `hari_mulai==1`, selain itu `date(y, m, hari_mulai-1)`;
  `rentang_date(y,m) = (akhir(bulan sebelumnya)+1 hari, akhir(y,m))` → bulan transisi tidak kehilangan/menggandakan
  tanggal; `bulan_dari(d) = (d.year, d.month)` bila `d <= akhir(d.year, d.month)`, selain itu bulan berikutnya.
- `tests/unit/conftest.py`: fixture autouse yang memanggil `atur_versi(VERSI_BAWAAN)` sebelum tiap uji, dan fixture
  opt-in `bulan_26_25` yang memanggil `atur_versi([{"berlaku_mulai": "2000-01", "hari_mulai": 26}])`.

- [ ] **Step 1: Tulis uji gagal** `test_bulan_marketing_versi.py`:

```python
def test_bawaan_kalender():
    assert bm.rentang(2026, 11) == ("2026-11-01", "2026-11-30")
    assert bm.rentang(2026, 2) == ("2026-02-01", "2026-02-28")
    assert bm.periode_dari("2026-11-27") == "2026-11"
    assert bm.label(2026, 12) == "1 Des – 31 Des 2026"

def test_aturan_lama_26(bulan_26_25):
    assert bm.rentang(2026, 11) == ("2026-10-26", "2026-11-25")
    assert bm.periode_dari("2026-11-26") == "2026-12"

def test_transisi_26_ke_1():
    bm.atur_versi([{"berlaku_mulai": "2000-01", "hari_mulai": 26}, {"berlaku_mulai": "2026-12", "hari_mulai": 1}])
    assert bm.rentang(2026, 11) == ("2026-10-26", "2026-11-25")
    assert bm.rentang(2026, 12) == ("2026-11-26", "2026-12-31")
    assert bm.jumlah_hari(2026, 12) == 36
    assert bm.periode_dari("2026-11-27") == "2026-12"
    assert bm.rentang(2027, 1) == ("2027-01-01", "2027-01-31")

def test_transisi_1_ke_26():
    bm.atur_versi([{"berlaku_mulai": "2000-01", "hari_mulai": 1}, {"berlaku_mulai": "2027-03", "hari_mulai": 26}])
    assert bm.rentang(2027, 3) == ("2027-03-01", "2027-03-25")
    assert bm.rentang(2027, 4) == ("2027-03-26", "2027-04-25")

def test_dinamai_bulan_akhir():
    bm.atur_versi([{"berlaku_mulai": "2000-01", "hari_mulai": 5}])
    assert bm.rentang(2026, 12) == ("2026-11-05", "2026-12-04")

@pytest.mark.parametrize("salah", [[], [{"berlaku_mulai": "2026-13", "hari_mulai": 1}],
    [{"berlaku_mulai": "2026-12", "hari_mulai": 29}],
    [{"berlaku_mulai": "2026-12", "hari_mulai": 1}, {"berlaku_mulai": "2026-12", "hari_mulai": 5}]])
def test_versi_salah_ditolak(salah):
    with pytest.raises(ValueError):
        bm.normalisasi_versi(salah)

def test_muat_dari_db():   # FakeDB berisi {"id": "bulan", "versi": [{"berlaku_mulai": "2000-01", "hari_mulai": 26}]}
    ...; asyncio.run(bm.muat(db)); assert bm.hari_mulai(2026, 11) == 26
def test_muat_tanpa_dokumen_kalender(): ...; assert bm.versi_aktif() == list(bm.VERSI_BAWAAN)
```

- [ ] **Step 2: Jalankan** `pytest tests/unit/test_bulan_marketing_versi.py -q` → Expected: FAIL (`atur_versi` belum ada).
- [ ] **Step 3: Implementasi** di `core/bulan_marketing.py` (docstring modul diganti: aturan berversi, keputusan
  pengguna 7 Des 2026). Cache: `_VERSI: list`, `_DIMUAT_PADA: float` (`time.monotonic()`).
- [ ] **Step 4: Jalankan** file uji itu → Expected: PASS.
- [ ] **Step 5: Jalankan seluruh** `pytest tests/unit -q -x -p no:cacheprovider > <workspace>/t1.txt`; untuk tiap uji
  yang gagal karena terpaku 26–25, tambahkan fixture `bulan_26_25` ke uji itu (jangan ubah angka harapannya).
  Expected: semua hijau.
- [ ] **Step 6: Commit** `git commit -m "Bulan Marketing berversi: aturan tanggal mulai dari setelan, bawaan bulan kalender"`

### Task 2: API setelan bulan + muat saat start + segarkan

**Files:**
- Create: `backend/routes/marketing_settings.py`
- Modify: `backend/server.py` (import + `include_router(..., dependencies=_DENY_EXTERNAL)`; `startup()` memanggil
  `await bulan_marketing.muat(get_db())` dalam try/except; satu `@app.middleware("http")` yang memanggil
  `await bulan_marketing.segarkan(get_db())` dalam try/except sebelum `call_next`)
- Modify: `backend/data/module_catalog.py` (path `/api/marketing/settings/bulan` ke modul `mkt_targets`;
  `SELF_SERVICE += ("GET", r"/api/marketing/settings/bulan")`; `ENDPOINT_RULES += ("PUT", r"/api/marketing/settings/bulan", "mkt_targets", "edit")`)
- Create: `backend/tests/unit/test_setelan_bulan_marketing.py`

**Interfaces:**
- Consumes: Task 1 (`normalisasi_versi`, `atur_versi`, `bulan_berjalan`, `rentang`, `label`).
- Produces: `GET /api/marketing/settings/bulan` → `{"versi": [...], "sekarang": {"periode", "dari", "sampai", "label"},
  "riwayat": [...]}`; `PUT /api/marketing/settings/bulan` body `{"hari_mulai": int, "berlaku_mulai": "YYYY-MM"}` →
  versi bulan itu diganti/ditambah, `riwayat` ditambah `{pada, oleh, oleh_nama, berlaku_mulai, hari_mulai}`,
  `log_activity`, `atur_versi`. Ditolak 409 bila `berlaku_mulai <= bulan Marketing berjalan`
  ("Bulan yang sedang berjalan atau sudah lewat tidak bisa diubah — pilih bulan berikutnya."), 422 bila nilai salah.

- [ ] **Step 1: Uji gagal:** `test_put_bulan_lewat_ditolak` (409), `test_put_bulan_depan_tersimpan` (dokumen berisi
  versi baru; `bm.rentang` bulan itu berubah), `test_get_bulan_bawaan_kalender`, `test_izin`:
  `module_catalog.is_self_service("GET", path)` True; `resolve("PUT", path)` = (`mkt_targets`, `edit`).
- [ ] **Step 2:** jalankan → FAIL. **Step 3:** implementasi. **Step 4:** jalankan → PASS.
- [ ] **Step 5:** jalankan uji katalog (`pytest tests/unit -q -k "catalog or katalog or akses or peta"`) → PASS.
- [ ] **Step 6: Commit** `"Setelan bulan Marketing: API baca/ubah, dimuat saat start dan disegarkan tiap 5 menit"`

### Task 3: Frontend bulan Marketing berversi + kartu di Target & Anggaran

**Files:**
- Modify: `frontend/src/lib/waktu.js` (hapus `HARI_TUTUP_BULAN_MARKETING`)
- Create: `frontend/src/lib/bulanMarketing.js` — `muatBulanMarketing()` (GET API → `aturVersiBulanMarketing`)
- Modify: `frontend/src/components/erp/PortalShell.jsx` (panggil `muatBulanMarketing()` sekali saat dipasang)
- Modify: `frontend/src/components/erp/marketing/AccountTargetsModule.jsx` (baris di slot `summary`:
  "Bulan Marketing: tanggal 1 – akhir bulan" + `Button` outline "Atur bulan Marketing" bila boleh Ubah → `FormPopup`
  berisi `SmartNativeSelect` tanggal 1–28 + `PeriodPicker` bulan "Berlaku mulai" + daftar riwayat singkat)
- Modify: `frontend/src/components/erp/marketing/dashboardGrafikData.js` (teks "(26–25)" dihapus) + komentar 26–25 di
  file yang tercantum oleh `grep -rn "26–25" frontend/src` (selain gaji)
- Create: `frontend/src/lib/__tests__/waktuBulanMarketing.test.js`; Modify: `dashboardMarketingGrafik.test.jsx` bila
  terpaku 26–25 (set versi 26 di `beforeEach`)

**Interfaces:**
- Produces (`lib/waktu.js`): `aturVersiBulanMarketing(versi)`, `versiBulanMarketing()`, `akhirBulanMarketing(ym)` →
  `'YYYY-MM-DD'`; `bulanMarketingDari`, `bulanMarketingWIB`, `rentangBulanMarketing`, `labelRentangBulanMarketing`
  tanda tangan sama, rumus sama dengan Task 1.

- [ ] **Step 1: Uji jest gagal** (angka sama dengan Task 1): bawaan `rentangBulanMarketing('2026-11')` →
  `{dari:'2026-11-01', sampai:'2026-11-30'}`; setelah atur 26 → `{dari:'2026-10-26', sampai:'2026-11-25'}`;
  transisi 26→1 di `2026-12` → `{dari:'2026-11-26', sampai:'2026-12-31'}`; `bulanMarketingDari('2026-11-27')` =
  `'2026-12'` (transisi) dan `'2026-11'` (bawaan); `labelRentangBulanMarketing(2026, 12)` = `'1 Des – 31 Des 2026'`.
- [ ] **Step 2:** jalankan jest (Docker `uji-tajam-fe-dev`, `MSYS_NO_PATHCONV=1`) → FAIL.
- [ ] **Step 3:** implementasi + kartu + loader. **Step 4:** jest file itu + `marketing/__tests__` → PASS.
- [ ] **Step 5:** `python scripts/ui_audit/scan_ui.py --portal toko --gate` → tidak menambah pelanggaran;
  `python scripts/akses/peta_menu_layanan.py` lalu `--check` → bersih.
- [ ] **Step 6: Commit** `"Layar: bulan Marketing dari setelan + kartu atur bulan di Target & Anggaran"`

### Task 4: Selesaikan PR 1

- [ ] Build frontend (`craco build` di Docker), lihat Target & Anggaran + Dashboard Marketing di lokal (lebar & HP).
- [ ] Push cabang `claude/bulan-marketing-kalender`, buka PR (badan berbahasa Indonesia, akhiri atribusi), tunggu CI
  backend+frontend hijau.
- [ ] Merge → cek ujung `origin/main` → backup Mongo VPS → `dahost-update` (latar) → buka Target & Anggaran di
  produksi: label bulan Desember "1 Des – 31 Des 2026", target November dibaca 1–30 Nov.

---

# PR 2 — Skema, hitung, setujui, jurnal, layar

### Task 5: Hitung murni + skema

**Files:**
- Create: `backend/core/insentif_marketing/__init__.py`, `backend/core/insentif_marketing/hitung.py`
- Create: `backend/tests/unit/test_insentif_hitung.py`

**Interfaces (Produces, `core.insentif_marketing.hitung`):**
- `MODE_PPH = ("masuk_gaji", "potong_saat_cair", "luar_erp")`
- Bentuk skema (koleksi `marketing_incentive_schemes`):
  `{id, nama, aktif, berlaku_mulai, berlaku_sampai|None, toko_ids: [] (kosong = semua toko aktif),
   penerima: {cara: "pic"|"bagi", bagi: [{user_id, persen}]}, periode_bulan: 1..12,
   komponen: {bonus_target: {aktif, dasar: "omzet"|"pesanan", nominal, tingkat: [{capaian_min_pct, nominal}]},
              persen_omzet: {aktif, persen, capaian_min_pct}, per_pcs: {aktif, rp_per_pcs}},
   pph21: MODE_PPH, pencairan: {tanggal_cair, frekuensi, n_bulan, minimum, tahan_sampai_dilepas} (nilai None = umum)}`
- `normalisasi_skema(raw: dict) -> dict` (ValueError Indonesia: nama wajib, ≥1 komponen aktif, persen 0<p≤100,
  bagi berjumlah 100, `berlaku_sampai >= berlaku_mulai`, mode PPh dikenal)
- `capaian_pct(aktual, target) -> float | None` (target ≤ 0 → None; 1 desimal)
- `nilai_bonus_target(komp, capaian) -> int`, `nilai_persen_omzet(komp, omzet, capaian) -> int` (omzet < 0 → 0),
  `nilai_per_pcs(komp, pcs) -> int`
- `hitung_toko(skema, data) -> {"dasar": {...data, "capaian_omzet_pct", "capaian_pesanan_pct"}, "komponen": [{"kode", "label", "nominal"}], "total": int}`;
  `data = {omzet_setelah_retur, pesanan, unit, target_omzet, target_pesanan}`; persen omzet memakai capaian omzet.
- `bagi_penerima(skema, total, pic_user_id) -> list[{"user_id", "persen", "nominal"}]` (sisa pembulatan ke orang
  pertama; `pic` tanpa PIC → `[]`)
- `skema_berlaku(skema, periode) -> bool`, `bulan_siklus(skema, periode) -> list[str]` (N bulan berakhir di periode)

- [ ] **Step 1: Uji gagal** (angka tepat):

```python
T = [{"capaian_min_pct": 100, "nominal": 1_000_000}, {"capaian_min_pct": 120, "nominal": 1_500_000}]
def test_tingkat(): assert [h.nilai_bonus_target({"aktif": True, "tingkat": T}, c) for c in (125, 110, 99)] == [1_500_000, 1_000_000, 0]
def test_tanpa_tingkat(): k = {"aktif": True, "nominal": 750_000, "tingkat": []}; assert (h.nilai_bonus_target(k, 100.0), h.nilai_bonus_target(k, 99.9)) == (750_000, 0)
def test_persen(): assert h.nilai_persen_omzet({"aktif": True, "persen": 2, "capaian_min_pct": 0}, 50_000_000, None) == 1_000_000
def test_persen_syarat(): assert h.nilai_persen_omzet({"aktif": True, "persen": 2, "capaian_min_pct": 90}, 50_000_000, 80.0) == 0
def test_per_pcs(): assert h.nilai_per_pcs({"aktif": True, "rp_per_pcs": 1_000}, 320) == 320_000
def test_tanpa_target():   # Review Focus 1
    r = h.hitung_toko(SKEMA_BONUS_DAN_PERSEN_1PCT, {"omzet_setelah_retur": 10_000_000, "pesanan": 50, "unit": 60, "target_omzet": 0, "target_pesanan": 0})
    assert r["dasar"]["capaian_omzet_pct"] is None and r["total"] == 100_000
def test_bagi(): assert [p["nominal"] for p in h.bagi_penerima(SKEMA_BAGI_60_40, 1_000_001, None)] == [600_001, 400_000]
def test_pic_kosong(): assert h.bagi_penerima(SKEMA_PIC, 500_000, None) == []
def test_siklus_3_bulan(): s = {..., "berlaku_mulai": "2026-12", "periode_bulan": 3}; assert (h.skema_berlaku(s, "2027-02"), h.skema_berlaku(s, "2027-01")) == (True, False)
def test_normalisasi_tolak(): bagi 60/30, tanpa komponen aktif, persen 0 → ValueError
```

- [ ] **Step 2:** jalankan → FAIL. **Step 3:** implementasi. **Step 4:** → PASS.
- [ ] **Step 5: Commit** `"Insentif Marketing: rumus murni (bonus target bertingkat, persen omzet, per pcs, pembagian)"`

### Task 6: Kreator — jendela yang sudah lewat + kunci entri

**Files:**
- Modify: `backend/routes/marketing_kol_incentive.py`
- Create: `backend/core/insentif_marketing/kunci.py` (`BATCH = "marketing_incentive_batches"`; Task 7 mengimpornya)
- Create: `backend/tests/unit/test_insentif_kreator_jendela.py`

**Interfaces:**
- Produces: `jendela_berakhir_dalam(cfg: dict, dari: date, sampai: date) -> list[dict]` (jendela
  `{start, end (eksklusif), period_months, period_index}` yang hari terakhirnya `end − 1 hari` ∈ [dari, sampai]);
  `_summary(db, creator, jendela: dict | None = None)` (None = perilaku lama).
  `kunci.jendela_terkunci(db, creator_id, tanggal: str) -> bool` — True bila baris kreator batch berstatus
  `disetujui` punya `jendela.start <= tanggal < jendela.end`; `add_entry`/`del_entry` menolak 409 "Periode insentif
  kreator ini sudah disetujui — entri tidak bisa diubah." (modul `core` terpisah agar tidak ada impor melingkar).

- [ ] **Step 1: Uji gagal:** `period_start 2026-09-01`, 3 bulan → `jendela_berakhir_dalam(cfg, 2026-11-01, 2026-11-30)`
  = satu jendela `start 2026-09-01, end 2026-12-01`; untuk Desember = `[]`; `_summary(..., jendela=…)` hanya
  menghitung entri dalam jendela (entri 2026-10-10 10 pcs + 2026-12-02 5 pcs → `pcs_sold == 10`); batch disetujui
  berisi baris kreator jendela itu → `add_entry` tanggal 2026-10-15 → 409.
- [ ] **Step 2:** → FAIL. **Step 3:** implementasi. **Step 4:** → PASS + uji kreator lama (`-k kol`) tetap hijau.
- [ ] **Step 5: Commit** `"Insentif kreator: hitung jendela yang sudah lewat, entri terkunci setelah disetujui"`

### Task 7: Mesin batch (data toko, baris, koreksi, draf)

**Files:**
- Create: `backend/core/insentif_marketing/batch.py`
- Create: `backend/tests/unit/test_insentif_batch.py`

**Interfaces (Produces, `core.insentif_marketing.batch`):**
- `SKEMA = "marketing_incentive_schemes"`, `BATCH` (diimpor dari `kunci`)
- Baris batch: `{id, jenis: "toko"|"kreator"|"koreksi", skema_id, skema_nama, toko_id, toko_nama, kreator_id,
  jendela, penerima_jenis: "staf"|"kreator", penerima_id, penerima_nama, employee_id, dasar, komponen, persen_bagi,
  nominal: int, pph21_mode, koreksi_dari, keterangan, status_cair}`
- Batch: `{id, nomor: "INS-YYYY-MM", periode, dari, sampai, status: "draf"|"disetujui", baris, total, peringatan: [str],
  skema_snap: {skema_id: skema}, dihitung_oleh, dihitung_oleh_nama, dihitung_pada, disetujui_oleh, disetujui_oleh_nama,
  disetujui_pada, je_id, je_number}`
- `async data_toko(db, toko_ids: list[str] | None, bulan: list[str]) -> dict[str, dict]` — `ringkas_omzet` atas rentang
  gabungan + jumlah target `marketing_account_targets` (revenue_target/orders_target) + `pic_user_id`, nama toko.
- `async susun_baris_toko(db, skema_list, periode) -> tuple[list, list[str]]`,
  `async susun_baris_kreator(db, periode) -> list`, `async susun_koreksi(db, periode) -> list`
- `async hitung_draf(db, periode: str, user: dict, hari_ini: date | None = None) -> dict` — 409 bila periode belum
  berakhir ("Bulan Marketing ini belum selesai…") atau batch sudah disetujui; upsert draf.
- Peringatan: toko tanpa PIC; penerima mode `masuk_gaji`/`potong_saat_cair` tanpa `users.employee_id`.

- [ ] **Step 1: Uji gagal** (FakeDB; bentuk dokumen rekap harian disalin dari uji `test_mkt_inti_laporan`):
  - toko target omzet 100.000.000, rekap omzet 120.000.000 retur 10.000.000, skema bonus bertingkat `T` + persen 1% +
    penerima PIC → satu baris `nominal == 1_000_000 + 1_100_000`, `dasar.capaian_omzet_pct == 110.0`;
  - `hitung_draf("2026-12", hari_ini=date(2026,12,7))` → 409;
  - koreksi: batch November disetujui (baris PIC A 2.100.000), PIC toko diganti B, retur November bertambah
    10.000.000 → draf Desember punya baris koreksi `penerima_id == A`, `koreksi_dari == "2026-11"`,
    `nominal == -100_000` (Review Focus 2);
  - kreator: konfigurasi per pcs Rp1.000, jendela berakhir di periode, 10 pcs → baris kreator 10.000;
  - penerima mode `masuk_gaji` tanpa `employee_id` → `peringatan` memuat nama staf uji (Review Focus 5).
- [ ] **Step 2:** → FAIL. **Step 3:** implementasi. **Step 4:** → PASS.
- [ ] **Step 5: Commit** `"Insentif Marketing: hitung draf per bulan Marketing, baris kreator, koreksi 2 bulan"`

### Task 8: Setujui + jurnal akrual + batal setujui

**Files:**
- Create: `backend/core/insentif_marketing/jurnal.py`
- Modify: `backend/core/insentif_marketing/batch.py` (`setujui`)
- Modify: `backend/routes/rahaza_posting_profiles.py` (profil `marketing_incentive` + label, pola `po_denda`)
- Modify: `backend/core/batal_setuju_jenis.py` (jenis `marketing-insentif`)
- Create: `backend/tests/unit/test_insentif_setujui.py`

**Interfaces:**
- `jurnal.PROFILE = "marketing_incentive"`; `DEFAULT_MAPPING = {"debit_expense_staf": "6-1530",
  "debit_expense_kreator": "6-1120", "credit_payable_staf": "2-1210", "credit_payable_kreator": "2-1600",
  "credit_tax_pph21": "2-1301"}`; `async mapping(db) -> dict`;
  `baris_jurnal(batch, m) -> list[dict]` (staf = baris toko + koreksi; kelompok negatif dibalik Dr/Cr; nol dibuang);
  `async posting_akrual(db, batch, user) -> dict` (tanggal = akhir periode, `_create_posted_je(...,
  "marketing_incentive", f"insentif:{id}", ..., entity=DA)`).
- `batch.setujui(db, batch_id, user) -> dict` — 409 bila bukan draf; 403 bila `user.id == dihitung_oleh` dan bukan
  `core.approval_route.is_super_approver(user)`; 409 bila `tanggal_transaksi.galat_tanggal_transaksi(db, akhir,
  entity=DA, sumber="Insentif Marketing")`; update bersyarat `{status: "draf"}`; `status_cair = "menunggu"` per baris.
- Jenis batal setuju: `kode="marketing-insentif"`, `koleksi=BATCH`, `status_setuju=("disetujui",)`,
  `kembali_ke="draf"`, `izin=("mod.mkt_incentive.approve",)`, `modul="marketing-incentive"`; hambatan: ada baris
  `status_cair == "cair"` / batch lain disetujui memuat `koreksi_dari == periode`; balikkan:
  `_void_je_by_source(db, "marketing_incentive", f"insentif:{id}", user, alasan, entity=DA)`.

- [ ] **Step 1: Uji gagal:** setujui batch (staf 2.100.000, kreator 10.000) → jurnal Dr 6-1530 2.100.000 /
  Cr 2-1210 2.100.000, Dr 6-1120 10.000 / Cr 2-1600 10.000, tanggal 2026-11-30; koreksi −100.000 saja → Dr 2-1210 /
  Cr 6-1530 100.000; penghitung = penyetuju → 403; periode buku November ditutup → 409, tanpa jurnal; setujui dua kali →
  409, tetap satu jurnal (Review Focus 4); batal setuju → jurnal void, status draf; batal ditolak bila ada baris cair.
- [ ] **Step 2:** → FAIL. **Step 3:** implementasi. **Step 4:** → PASS + `-k "coa_bindings or posting or batal_setuju"` hijau.
- [ ] **Step 5: Commit** `"Insentif Marketing: setujui pemilik, jurnal akrual 6-1530/2-1210, batal setujui"`

### Task 9: Router + katalog centang + daftar periksa tutup buku

**Files:**
- Create: `backend/routes/marketing_incentive.py`; Modify: `backend/server.py`
- Modify: `backend/data/module_catalog.py`; Modify: `backend/core/tutup_buku.py`, `backend/core/tutup_buku_fakta.py`
- Create: `backend/tests/unit/test_insentif_rute_akses.py`; Modify: uji daftar periksa B9 (jumlah butir 10 → 11)
- Create: `backend/scripts/migrations/2026_12_08_profil_posting_insentif.py` + uji (sisip profil bila belum ada lewat
  `seed_posting_profiles`; pratinjau bawaan, `--apply` menulis)

**Interfaces:**
- Rute (`/api/marketing/incentive`): `GET /skema`, `POST /skema`, `PUT /skema/{id}`, `DELETE /skema/{id}` (409 bila
  pernah dipakai batch), `GET /pilihan` (toko + PIC, staf Marketing + status terhubung karyawan), `GET /periode`
  (ringkasan batch), `GET /batch/{periode}`, `POST /batch/{periode}/hitung`, `POST /batch/{periode}/setujui`.
- Katalog: `_m("toko", "mkt_incentive", "Insentif & Bonus Marketing", ["marketing-incentive"],
  ["/api/marketing/incentive"], ("view", "create", "edit", "delete", "approve", "export"), {"view": ["toko.view"]})`;
  `MODUL_TANPA_IKUT_OTOMATIS["mkt_incentive"]`; `ENDPOINT_RULES`: `POST …/batch/[^/]+/hitung` → create,
  `POST …/batch/[^/]+/setujui` → approve.
- Tutup buku: `PEMERIKSAAN += ("insentif", "Insentif Marketing disetujui")`; fakta `_insentif(db, period, ent)` →
  `{"berlaku": ent == DA, "dipakai": ada skema aktif/batch/kreator ber-insentif, "status": status batch period}`;
  penilai: tidak dipakai → KOSONG, disetujui → OK, draf → BELUM "Insentif Marketing {bulan} masih draf", tidak ada →
  BELUM "belum dihitung"; tautan `_t("Insentif & bonus", "marketing-incentive")`.

- [ ] **Step 1: Uji gagal:** `resolve` untuk setiap rute (aksi sesuai di atas); daftar periksa dengan batch draf →
  butir `insentif` BELUM; tanpa pemakaian → KOSONG; CV Sukma → KOSONG; migrasi pratinjau tidak menulis, `--apply`
  menyisip satu profil, dijalankan ulang tidak menggandakan.
- [ ] **Step 2:** → FAIL. **Step 3:** implementasi. **Step 4:** → PASS + seluruh `tests/unit` hijau.
- [ ] **Step 5: Commit** `"Insentif Marketing: layanan, centang modul sendiri, butir daftar periksa tutup buku"`

### Task 10: Layar Insentif & bonus (Perhitungan + Skema)

**Files:**
- Create: `frontend/src/components/erp/marketing/MarketingIncentiveModule.jsx`,
  `frontend/src/components/erp/marketing/insentifMarketing.js`,
  `frontend/src/components/erp/marketing/__tests__/insentifMarketing.test.js`
- Modify: `frontend/src/components/erp/moduleRegistry.js`, `frontend/src/components/erp/portal-shell/portalNav.js`
  (`{ id: 'marketing-incentive', label: 'Insentif & Bonus', icon: Award }` di bagian "UANG TOKO: ANGGARAN"),
  teks jumlah pemeriksaan di `DaftarPeriksaTutupBuku.jsx` bila menyebut 10
- Modify: `backend/data/peta_menu_layanan.json` (dibuat ulang skrip)

**Interfaces:**
- `insentifMarketing.js`: `LABEL_STATUS_BATCH`, `LABEL_JENIS_BARIS`, `labelKomponen(kode)`,
  `ringkasPerPenerima(baris) -> [{penerima_id, nama, total, jumlah_baris}]`, `skemaKosong()`, `periksaSkema(skema) -> string|null`
  (pesan sama dengan backend untuk bagi ≠ 100 dan tanpa komponen).
- Layar: `PageLayout` judul "Insentif & bonus Marketing"; tab Perhitungan (filters: `PeriodPicker` bulan; summary:
  `StatTile` total/penerima/status; tabel penerima dengan `RowDetail` berisi baris toko/kreator/koreksi + dasar;
  actions: "Hitung" (create) / "Setujui" (approve) / `BatalkanPersetujuan`); tab Skema (`TabelData` + `FormPopup`
  ringkas: nama, berlaku, toko, penerima, komponen, PPh 21).

- [ ] **Step 1: Uji jest gagal** untuk `ringkasPerPenerima` (dua baris orang sama + koreksi −100.000 → total benar) dan
  `periksaSkema` (bagi 60/30 → pesan).
- [ ] **Step 2:** → FAIL. **Step 3:** implementasi layar + helper. **Step 4:** jest → PASS.
- [ ] **Step 5:** `scan_ui.py --portal toko --gate` + `peta_menu_layanan.py` lalu `--check` → bersih.
- [ ] **Step 6: Commit** `"Layar Insentif & bonus Marketing: perhitungan per bulan dan skema"`

### Task 11: Selesaikan PR 2

- [ ] Data uji lokal (skema + rekap) → lihat layar Perhitungan & Skema (lebar & HP), setujui dengan akun lain, cek
  jurnal di Buku Besar lokal.
- [ ] PR `claude/insentif-marketing-hitung` → CI hijau → merge → backup → deploy → migrasi profil posting (pratinjau,
  `--apply`) → lihat layar di produksi (tanpa membuat data).

---

# PR 3 — Pencairan, PPh 21, layar pencairan

### Task 12: Setelan pencairan + jatuh tempo + ringkasan penerima

**Files:**
- Create: `backend/core/insentif_marketing/pencairan.py`; Create: `backend/tests/unit/test_insentif_pencairan.py`
- Modify: `backend/core/insentif_marketing/batch.py` (`setujui`: `status_cair = "ditahan"` bila setelan efektif menahan)

**Interfaces:**
- `ID_PENCAIRAN = "pencairan"`; `PENCAIRAN_BAWAAN = {"tanggal_cair": 5, "frekuensi": "bulanan", "n_bulan": 1,
  "minimum": 0, "tahan_sampai_dilepas": False}`; `normalisasi_pencairan(raw) -> dict`;
  `async setelan_pencairan(db) -> dict`; `setelan_baris(umum, skema_snap|None) -> dict`;
  `jatuh_tempo(periode, setelan) -> date`;
  `ringkas_penerima(baris, umum, snaps, hari_ini) -> list[{penerima_id, nama, jenis, employee_id, baris, bruto,
  minimum, jatuh_tempo, status: "siap"|"di_bawah_minimum"|"minus"|"ditahan"|"belum_jatuh_tempo"}]`.

- [ ] **Step 1: Uji gagal:** `jatuh_tempo("2026-12", bawaan) == date(2027,1,5)`; tiap 3 bulan `"2027-01"` →
  `date(2027,4,5)`; ringkasan: baris 2.100.000 + koreksi −2.500.000 → status `minus`; 300.000 dengan minimum
  500.000 → `di_bawah_minimum`; sebelum tanggal 5 → `belum_jatuh_tempo`; setelan tahan → baris baru `ditahan`.
- [ ] **Step 2:** → FAIL. **Step 3:** implementasi. **Step 4:** → PASS.
- [ ] **Step 5: Commit** `"Pencairan insentif: setelan, jatuh tempo, minimum, tahan, ringkasan per penerima"`

### Task 13: Cairkan, PPh 21, batal cair, payroll

**Files:**
- Create: `backend/core/insentif_marketing/pajak.py`; Modify: `pencairan.py` (`cairkan`, `batal_cair`, `lepas_tahan`)
- Modify: `backend/routes/rahaza_payroll_shared.py` (dua tempat `figs = [...]` ditambah `figs_insentif`;
  `LABEL_PERINGATAN["insentif_baru"]`)
- Create: `backend/tests/unit/test_insentif_cair_pajak.py`

**Interfaces:**
- `pajak.perkiraan_pph21(db, employee_id, bruto, tanggal) -> {"pph21": int, "dasar": int, "tarif": float}` —
  TER(gaji pokok profil bulanan + bruto) − TER(gaji pokok) (`pph21_ter_month`, `get_pph21_settings`,
  `rahaza_payroll_profiles` `{"employee_id", "active": True, "pay_scheme": "monthly"}` `base_rate`, PTKP dari
  `rahaza_employees.tax_ptkp`).
- `pajak.bulan_pajak(db, tanggal) -> tuple[str, str | None]` (bulan, id run draf bila ada).
- `pajak.figs_insentif(db, employee_id, tahun) -> list[dict]` — bentuk sama dengan `_slip_tax_figures`
  (`bpjs_base`/kes/jht/jp/er = 0, `taxable = bruto`, `pph21 = dipotong saat cair`).
- Koleksi `marketing_incentive_payouts`: `{id, nomor: "CAIR-INS-YYYYMM-NNN", penerima_*, baris: [{batch_id, baris_id,
  nominal}], bruto, pph21, neto, tanggal, akun: {gl_code, nama, cash_account_id}, bulan_pajak, je_id, je_number,
  status: "cair"|"batal", dibuat_*}`.
- `pencairan.cairkan(db, penerima_id, *, tanggal, cash_account_id, user) -> dict` — tanggal lewat
  `periksa_tanggal_transaksi(..., entity=DA, sumber="Pencairan insentif Marketing")`; rekening lewat
  `resolve_payment_account`; 409 bila status penerima bukan `siap`; 409 "Penerima belum terhubung ke data karyawan —
  hubungkan di Portal SDM." untuk mode gaji/potong; jurnal `marketing_incentive_payment`/`insentifcair:{id}`:
  Dr 2-1210 (staf) / Dr 2-1600 (kreator) / Cr bank neto / Cr 2-1301 PPh; baris → `cair` dengan filter
  `status_cair: "menunggu"`; run draf bulan pajak mendapat peringatan `insentif_baru`.
- `pencairan.batal_cair(db, payout_id, user, alasan)` — 409 bila run bulan pajak sudah lewat draf (mode gaji/potong);
  `_void_je_by_source`; baris kembali `menunggu`. `lepas_tahan(db, batch_id, baris_ids, user)`.

- [ ] **Step 1: Uji gagal:** gaji pokok 5.000.000 TK/0 + insentif 1.000.000 potong saat cair → `pph21 == 45_000`
  (TER A: ≤5,4 jt 0%; ≤6,3 jt 0,75%); jurnal Dr 2-1210 1.000.000 / Cr 1-1201 955.000 / Cr 2-1301 45.000; cair dua
  kali → 409 (Review Focus 4); tanpa `employee_id` → 409 (Review Focus 5); tanggal di bulan buku tertutup → 409;
  `figs_insentif` → slip gaji bulan pajak itu dengan bruto 5.000.000 memotong PPh 21 45.000 untuk mode masuk gaji dan
  0 untuk mode potong saat cair; batal cair → jurnal void, baris menunggu.
- [ ] **Step 2:** → FAIL. **Step 3:** implementasi. **Step 4:** → PASS + `-k "payroll or pph or gaji"` hijau.
- [ ] **Step 5: Commit** `"Pencairan insentif: cairkan Keuangan, PPh 21 tiga mode, masuk perhitungan gaji, batal cair"`

### Task 14: Rute pencairan + katalog + Beranda Keuangan

**Files:**
- Modify: `backend/routes/marketing_incentive.py`, `backend/data/module_catalog.py`, `backend/routes/finance_home.py`
- Modify: `backend/tests/unit/test_insentif_rute_akses.py`; Create: `backend/tests/unit/test_insentif_beranda.py`

**Interfaces:**
- Rute: `GET /pencairan` (view: ringkasan penerima + riwayat), `GET/PUT /setelan-pencairan` (view/edit),
  `POST /pencairan` body `{penerima_id, tanggal, cash_account_id}`, `POST /pencairan/{id}/batal` body `{alasan}`,
  `POST /batch/{periode}/lepas` body `{baris_ids}`.
- Katalog: `ENDPOINT_RULES += ("POST", r"/api/marketing/incentive/pencairan", "fin_pencairan", "approve"),
  ("POST", r"/api/marketing/incentive/pencairan/[^/]+/batal", "fin_pencairan", "approve"),
  ("POST", r"/api/marketing/incentive/batch/[^/]+/lepas", "mkt_incentive", "approve")`;
  `ALSO_PORTALS["mkt_incentive"] = ["finance"]`.
- Beranda Keuangan `_todo`: entity DA/ALL, mulai `tanggal_cair` tiap bulan → `add("insentif_cair", n,
  "penerima insentif Marketing siap dicairkan", "marketing-incentive", "pencairan", level="warning")`.

- [ ] **Step 1: Uji gagal:** `resolve` cair/batal = `fin_pencairan`·`approve`; lepas = `mkt_incentive`·`approve`;
  Beranda tanggal 4 → tidak ada butir, tanggal 5 dengan 2 penerima siap → `count == 2`.
- [ ] **Step 2:** → FAIL. **Step 3:** implementasi. **Step 4:** → PASS + seluruh `tests/unit` hijau.
- [ ] **Step 5: Commit** `"Pencairan insentif: layanan, hanya Keuangan yang mencairkan, pengingat Beranda Keuangan"`

### Task 15: Layar Pencairan + Pengaturan + Portal Keuangan

**Files:**
- Modify: `MarketingIncentiveModule.jsx`, `insentifMarketing.js` (+ uji), `portalNav.js` (menu
  `marketing-incentive` di bagian pembayaran Portal Keuangan), `peta_menu_layanan.json`

**Interfaces:**
- `insentifMarketing.js`: `LABEL_STATUS_PENERIMA` (siap · di bawah minimum · minus dibawa · ditahan · belum jatuh
  tempo), `bolehCair(penerima) -> boolean`.
- Tab Pencairan: `TabelData` per penerima (status, bruto, perkiraan PPh, neto, jatuh tempo) + `RowDetail` baris;
  `Button` "Cairkan" hanya bila `bolehCair` dan centang Pencairan → `FormPopup` (tanggal `TanggalTransaksiIsian`,
  rekening `SdmCashAccountSelect`); riwayat pencairan + "Batalkan pencairan" (alasan). Tab Pengaturan: tanggal cair,
  frekuensi (+N), minimum, tahan sampai dilepas; tombol "Lepas tahan" di Perhitungan untuk baris ditahan.

- [ ] **Step 1: Uji jest gagal** `bolehCair` (siap → true; minus/di bawah minimum/ditahan → false).
- [ ] **Step 2:** → FAIL. **Step 3:** implementasi. **Step 4:** → PASS.
- [ ] **Step 5:** `scan_ui.py --portal toko --gate` dan `--portal finance --gate`; peta menu `--check` → bersih.
- [ ] **Step 6: Commit** `"Layar pencairan insentif Marketing + pengaturan pencairan, dibuka juga di Portal Keuangan"`

### Task 16: Selesaikan PR 3

- [ ] Lokal: cairkan dengan akun Keuangan uji (lebar & HP), cek jurnal, buka slip gaji draf bulan pajak (PPh 21 naik).
- [ ] PR `claude/insentif-marketing-cair` → CI hijau → merge → backup → deploy → lihat tab Pencairan & Pengaturan di
  produksi dan Beranda Keuangan.
- [ ] Perbarui memori proyek + catatan bersama.
