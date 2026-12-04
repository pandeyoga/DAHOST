# Aturan Kehadiran & Potongan, Komponen Gaji, Rincian per Staf, Periode 26–25 — Rencana Kerja

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** HR (dan pemegang centang) mengatur aturan potongan kehadiran per kelompok staf secara berversi, menambah komponen gaji per staf, dan saat proses gaji melihat rincian + linimasa harian 26–25 tiap staf. Alur gaji: Draf → Diajukan → Dicek Accounting → Disetujui pemilik → Dibayar.

**Architecture:**
- Aturan disimpan di dua koleksi baru:
  - `rahaza_payroll_rule_groups` (kelompok);
  - `rahaza_payroll_rule_sets` (versi per kelompok, berlaku mulai bulan gaji).
- Fungsi murni di `core/aturan_kehadiran.py` menghitung gaji harian, potongan telat, efek tiap kejadian, dan bonus hangus.
- Mesin satu-satunya `routes/rahaza_payroll_shared._compute_payslip_for_employee` memakai aturan itu, lalu menulis rincian harian `harian` ke slip.
- Layar memakai `PageLayout` + `DetailPanel` sesuai `docs/design/PANDUAN_UI.md`.

**Tech Stack:** FastAPI + Motor (MongoDB), pytest hermetik (`tests/unit/_fake_mongo.FakeDB`), React (CRA/craco), komponen `components/erp/layout`.

**Spec:** `docs/superpowers/specs/2026-11-30-payroll-aturan-kehadiran-design.md`

## Global Constraints

- **Teks layar:** bahasa Indonesia, huruf besar hanya di awal kalimat, tanpa istilah program.
- **Komponen layar:**
  - setiap layar memakai `PageLayout`;
  - popup hanya untuk formulir pendek/konfirmasi; detail dibuka di halaman (`DetailPanel`/`RowDetail`);
  - komponen standar: `Button`, `SmartNativeSelect`, `StatTile`, `StatusBadge`, `EmptyState`, `TabelData`/`DataTable`;
  - warna hanya token.
- **Repo publik:** uji dan contoh tanpa nama atau gaji staf sungguhan (pakai "Uji", Rp2.700.000, dll.).
- **Satu mesin hitung** (`_compute_payslip_for_employee`); tidak ada mesin atau pengaturan kedua untuk hal yang sama.
- **Gaji per hari** = (gaji pokok + komponen bertanda `ikut_gaji_harian`) ÷ hari kerja aktif periode.
- **Upah per menit** = gaji per hari ÷ (jam kerja per hari × 60). Jam kerja bawaan **7**.
- **Toleransi telat hanya di master shift** (bawaan 5 menit); aturan tidak punya isian toleransi.
- **Versi aturan** dipilih per (kelompok staf, bulan gaji = bulan `period_to`). Versi pertama `berlaku_mulai = None` = semua bulan.
- **Linimasa tidak tampil di Portal Saya.**
- **Gaji per orang** hanya untuk pemegang izin penggajian (Q8). Keuangan hanya melihat total + nilai transfer.
- **Data server** hanya diubah lewat skrip `scripts/migrations/…` (pratinjau → backup → `--apply`).
- **Sebelum layar dinyatakan selesai:** `python3 scripts/ui_audit/scan_ui.py --portal hr --gate`, lalu galeri layar dilihat (`docs/design/CARA_AUDIT_UI.md`).
- **Uji:** CI menjalankan `tests/unit`. Uji lokal memakai `…/scratchpad/venv/Scripts/python.exe -m pytest -q <berkas>` dari `backend/`.

## Review Focus

1. **Staf masuk atau keluar di tengah periode.** Gaji per hari tetap ÷ hari kerja **periode** (bukan hari kerja dia). Potongan hanya untuk hari ketika dia sudah bekerja. Uji di Task 4: `test_masuk_tengah_periode_potongan_hanya_hari_bekerja`.
2. **Telat di hari setengah-hari cuti, hari libur, atau saat tugas luar** tidak memotong (`timing_counts` yang ada). Potongan telat per hari tidak melebihi 1 gaji harian. Uji di Task 1 + Task 4.
3. **Versi aturan berubah di tengah daftar run.** Run final tidak berubah. Koreksi sesudah final memakai versi periode asalnya. Uji di Task 4: `test_koreksi_memakai_versi_periode_asal`.
4. **Jumlah linimasa = baris potongan slip.** Σ `harian[].potong` per jenis harus sama dengan baris `late` dan `absence`, termasuk pembulatan. Uji di Task 4: `test_harian_sama_dengan_total_potongan`.
5. **Staf tanpa kelompok, kelompok terhapus, atau kelompok tanpa versi** jatuh ke Umum, lalu ke aturan bawaan, tanpa galat. Uji di Task 2.

---

# PR 1 — Mesin & aturan (branch `claude/payroll-aturan-kehadiran`)

### Task 1: Fungsi murni aturan kehadiran

**Files:**
- Create: `backend/core/aturan_kehadiran.py`
- Test: `backend/tests/unit/test_aturan_kehadiran.py`

**Interfaces — Produces:**
- `DEFAULT_ATURAN: dict` dengan isi persis:
  - `jam_kerja_per_hari: 7`
  - `telat: {"cara": "tidak", "rp_per_menit": 0, "flat": 0, "blok_menit": 60, "tingkat": []}`
    - `cara` ∈ `tidak | rp_per_menit | prorata_menit | prorata_blok | flat | bertingkat`
    - `tingkat` = `[{"dari": int, "sampai": int|None, "tindakan": "rp|prorata|setengah_hari|satu_hari", "rp": int}]`
  - `pulang_cepat: "catat"` (`catat | seperti_telat`)
  - `kejadian`, baris `{potong, rp, uang_harian, bonus, bonus_toleransi}`:

    | Baris | potong | uang_harian | bonus |
    |---|---|---|---|
    | `alpa` | `"1"` | `"hilang"` | `"hangus"` |
    | `izin_tanpa_bukti` | `"1"` | `"hilang"` | `"hangus"` |
    | `izin_dengan_bukti` | `"0"` | `"hilang"` | `"tetap"` |
    | `sakit_tanpa_surat` | `"1"` | `"hilang"` | `"hangus"` |
    | `sakit_dengan_surat` | `"0"` | `"hilang"` | `"tetap"` |
    | `cuti_dibayar` | `"0"` | `"hilang"` | `"tetap"` |
    | `cuti_tanpa_gaji` | `"1"` | `"hilang"` | `"tetap"` |
    | `setengah_hari` | `"0.5"` | `"dibayar"` | `"hangus"` |

    Semua `bonus_toleransi: 0`, `rp: 0`. Nilai `potong` ∈ `"0" | "0.5" | "1" | "rp"`.
  - `terlambat_bonus: {"bonus": "hangus", "toleransi_kali": 0, "batas_menit": 0}`
  - `tanpa_catatan: "hr_wajib_pilih"` (`hr_wajib_pilih | anggap_alpa`)
  - `min_hari_hadir_bonus: 0`
  - `bonus_aktif: True`
- `normalisasi(data: dict) -> dict` — gabung dengan default, validasi; nilai tidak sah → `ValueError` dengan kalimat staf.
- `dari_pengaturan_lama(late: dict | None, bonus: dict | None) -> dict` — konversi `late_penalty`/`attendance_bonus` lama tanpa kehilangan arti:
  - `per_minute` → `rp_per_menit`; `per_occurrence` → `flat`; `tiered` → `bertingkat` dengan `tindakan: "rp"`; `enabled: False` → `"tidak"`;
  - `forfeit_if_alpa`/`max_alpa_days` → `alpa.bonus`/`bonus_toleransi`;
  - izin tanpa surat → `izin_tanpa_bukti` + `sakit_tanpa_surat`;
  - `forfeit_if_late`/`max_late_days_allowed`/`late_minutes_limit` → `terlambat_bonus`;
  - `min_days_present` → `min_hari_hadir_bonus`; `enabled: False` → `bonus_aktif: False`.
- `gaji_harian(dasar_bulanan: float, hari_kerja_periode: int) -> float` (0 bila pembagi 0).
- `upah_menit(gaji_hari: float, jam_kerja: float) -> float`.
- `potong_telat(menit: int, aturan: dict, gaji_hari: float) -> int` — dibatasi ≤ `round(gaji_hari)`; menit ≤ 0 → 0.
- `baris_kejadian(hari: dict) -> str | None` — `hari` = satu nilai dari `rahaza_payroll_rules.classify_days`:
  - `alpa` → `"alpa"`; `tanpa_catatan` → `"tanpa_catatan"`; `hadir`/`libur` → `None`;
  - status `izin`/`sakit`/`cuti` + `kind` `cuti_dibayar`/`tidak_dibayar` → baris dengan/tanpa (`izin_dengan_bukti`, `izin_tanpa_bukti`, `sakit_dengan_surat`, `sakit_tanpa_surat`, `cuti_dibayar`, `cuti_tanpa_gaji`);
  - setengah hari + tidak dibayar → `"setengah_hari"`.
- `efek_kejadian(baris: str, aturan: dict, gaji_hari: float) -> dict` → `{"potong_rp": int, "bobot": float, "uang_harian": bool, "bonus_hangus": bool}`. `bobot` = 1 / 0,5 / 0; untuk `"rp"` bobot = rp ÷ gaji_hari.
- `alasan_bonus_hangus(aturan: dict, hitung: dict) -> list[str]` — `hitung` = `{"baris": {nama: jumlah}, "hari_telat": int, "menit_telat": int, "hari_hadir": int}`. Kalimat staf seperti `rules.bonus_forfeit_reasons`.

- [ ] **Step 1: Write failing tests**
  - `test_gaji_harian_dibagi_hari_kerja_periode`: `gaji_harian(2_700_000, 27) == 100_000`.
  - `test_potong_telat_prorata_menit`: aturan `prorata_menit`, 20 menit, gaji_hari 100_000, jam 7 → `round(20*100_000/420) == 4762`.
  - `test_potong_telat_blok_jam`: `prorata_blok` blok 60, 20 menit → `round(60*100_000/420) == 14286`.
  - `test_potong_telat_bertingkat`: 6–15 rp 10_000 / 16–60 prorata / 61+ setengah_hari → 10 mnt 10_000; 30 mnt 7143; 90 mnt 50_000.
  - `test_potong_telat_dibatasi_satu_hari`: `flat` 500_000 → 100_000.
  - `test_cara_tidak_tidak_memotong`.
  - `test_baris_kejadian_ikut_keputusan_hr`: izin `cuti_dibayar` → `izin_dengan_bukti`; izin `tidak_dibayar` → `izin_tanpa_bukti`; sakit setengah hari `tidak_dibayar` → `setengah_hari`.
  - `test_efek_default`: alpa → potong_rp 100_000, uang_harian False, bonus_hangus True; `sakit_dengan_surat` → 0, False, False.
  - `test_dari_pengaturan_lama_tanpa_kehilangan_arti`: lama `{enabled: True, mode: "per_minute", amount_per_minute: 1000}` → `{"cara": "rp_per_menit", "rp_per_menit": 1000}`; bonus `{max_alpa_days: 5, forfeit_if_late: False}` → `alpa.bonus_toleransi == 5`, `terlambat_bonus.bonus == "tetap"`.
  - `test_normalisasi_menolak_nilai_salah`: `potong: "2"` → `ValueError`.
- [ ] **Step 2:** `pytest tests/unit/test_aturan_kehadiran.py` → FAIL (modul belum ada).
- [ ] **Step 3:** Implement the functions above.
- [ ] **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `Aturan kehadiran: fungsi hitung murni + konversi pengaturan lama`.

### Task 2: Penyimpanan aturan berversi dan kelompok

**Files:**
- Create: `backend/core/aturan_kehadiran_simpan.py`
- Modify: `backend/core/collection_registry.py` (daftarkan `rahaza_payroll_rule_groups`, `rahaza_payroll_rule_sets` sebagai `"hr"` dan di `_KONFIGURASI`)
- Test: `backend/tests/unit/test_aturan_kehadiran_simpan.py`

**Interfaces — Produces:**
- `KELOMPOK_UMUM = "umum"`
- `async def kelompok_staf(db, employee_id: str) -> str` — `rule_group_id` profil gaji aktif. Kosong atau kelompok tidak ada → `"umum"`.
- `async def aturan_berlaku(db, group_id: str, bulan_gaji: str) -> dict` → `{"aturan": dict, "versi_id": str|None, "group_id": str}`:
  - versi dengan `berlaku_mulai` (None atau `YYYY-MM` ≤ bulan_gaji) terbaru pada kelompok;
  - kelompok tanpa versi → versi Umum;
  - Umum kosong → `dari_pengaturan_lama(late_penalty, attendance_bonus)` dari `rahaza_payroll_settings`, atau `DEFAULT_ATURAN`.
- `async def simpan_versi(db, group_id: str, aturan: dict, berlaku_mulai: str | None, user: dict) -> dict` — `normalisasi` dulu. Dokumen `{id, group_id, berlaku_mulai, aturan, created_at, created_by, created_by_name}`. Versi dengan `berlaku_mulai` sama diganti; riwayat lama disimpan di `diganti`.
- `async def daftar_kelompok(db) -> list[dict]` (selalu memuat Umum).
- `async def buat_kelompok(db, nama: str, user: dict) -> dict` — salin versi Umum yang berlaku sekarang sebagai versi pertama (`berlaku_mulai=None`).
- `async def daftar_versi(db, group_id) -> list[dict]`.

- [ ] **Step 1: Failing tests**
  - `test_tanpa_data_memakai_pengaturan_lama_lalu_default`
  - `test_versi_terbaru_yang_berlaku`: versi `None` + `2026-12` → bulan `2026-11` dapat versi None; `2027-01` dapat `2026-12`.
  - `test_kelompok_tanpa_versi_jatuh_ke_umum`
  - `test_staf_tanpa_kelompok_umum`
  - `test_buat_kelompok_menyalin_umum`
- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3:** implement.
- [ ] **Step 4:** run → PASS.
- [ ] **Step 5:** Commit `Aturan kehadiran: kelompok dan versi`.

### Task 3: Komponen gaji per staf

**Files:**
- Modify: `backend/routes/rahaza_payroll_shared.py` (`_get_applicable_allowances`)
- Modify: `backend/routes/rahaza_payroll_profiles.py` (simpan `komponen`, `rule_group_id`)
- Modify: `backend/routes/rahaza_payroll_allowances.py` (bendera `ikut_gaji_harian`, `bonus_kehadiran`)
- Test: `backend/tests/unit/test_komponen_gaji_per_staf.py`

**Interfaces — Produces:**
- Profil gaji: `komponen: [{"allowance_id": str, "amount": float, "berlaku_mulai": "YYYY-MM-DD"}]` dan `rule_group_id: str|None`.
- Template tunjangan: `ikut_gaji_harian: bool = False`, `bonus_kehadiran: bool = False`.
- `async def _get_applicable_allowances(db, employee: dict, profile: dict | None = None, on: date | None = None) -> list`:
  - template berlaku seperti sekarang, **ditambah** template yang ada di `profile.komponen`;
  - `amount` diganti entri `komponen` terbaru dengan `berlaku_mulai ≤ on`;
  - entri dengan `berlaku_mulai > on` diabaikan.
- `def awal_periode_berikut(hari: date, hari_cutoff: int = 25) -> date` di `backend/core/workdays.py` (dibuat di task ini). Contoh: 30 Nov → 26 Des; 20 Nov → 26 Nov.
- Simpan komponen tanpa `berlaku_mulai` → isi otomatis `awal_periode_berikut(today_wib())`. Task 9 kemudian meneruskan `hari_cutoff` dari pengaturan.

- [ ] **Step 1: Failing tests**
  - `test_nominal_per_staf_menimpa_template`
  - `test_komponen_masa_depan_belum_berlaku`
  - `test_template_lama_tetap_berlaku` (8 transport lama tidak berubah)
  - `test_simpan_komponen_tanpa_tanggal_mulai_tanggal_26`
- [ ] **Step 2–4:** fail → implement → pass.
- [ ] **Step 5:** Commit `Komponen gaji: nominal per staf + bendera gaji harian & bonus kehadiran`.

### Task 4: Mesin hitung memakai aturan + rincian harian

**Files:**
- Modify: `backend/routes/rahaza_payroll_shared.py` (`_compute_payslip_for_employee`, `_attendance_corrections`)
- Modify: `backend/routes/rahaza_payroll_rules.py` (`snapshot_of`/`snapshot_delta` menyimpan `potong_rp`)
- Modify: `backend/core/leave_engine.py` (`suggest_pay_decision` membaca aturan: baris "tanpa bukti/surat" dengan potong > 0 dan tanpa lampiran → usulan `unpaid`; sakit tanpa lampiran ikut, sesuai P3)
- Test: `backend/tests/unit/test_mesin_aturan_kehadiran.py`; sesuaikan `tests/unit/test_hr_inti_regresi_angka.py`, `test_hr_inti_perbaikan.py`, `test_tahap1_payroll_absen.py`, `test_tahap2_payroll.py`, `test_tahap5_sdm.py` **hanya** bila pemanggil berubah. Angka beku tidak boleh berubah karena fallback `dari_pengaturan_lama` setara.

**Interfaces:**
- Consumes: Task 1–3.
- Produces:
  - Signature baru `_compute_payslip_for_employee(db, profile, period_from, period_to, emp, *, run_id=None, aturan_override: dict | None = None)`.
  - Field slip baru:
    - `aturan: {"group_id", "versi_id"}`;
    - `gaji_harian: int`, `upah_menit: float`;
    - `harian: [{"tanggal", "status", "baris", "jam_masuk", "jam_pulang", "shift", "menit_telat", "jam_lembur", "potong": [{"jenis": "telat"|"tidak_masuk", "rp": int}], "uang_harian": bool, "pengajuan_id", "keputusan_hr", "catatan"}]`;
    - `tanpa_catatan: [iso, …]`.
  - Baris potongan `late`/`absence` tetap dengan `type` yang sama dan menambah `dates`.
- Aturan perhitungan:
  - telat dihitung per hari dengan `potong_telat`;
  - tidak masuk dihitung per hari dengan `efek_kejadian` (skema `monthly` saja);
  - komponen `per_day_attendance`: qty = hari hadir + hari dengan `uang_harian == True`;
  - bonus kehadiran: komponen dengan `bonus_kehadiran` (atau nama memuat "kehadiran" bila belum ada yang ditandai) memakai `alasan_bonus_hangus`;
  - `tanpa_catatan == "anggap_alpa"` → hari tanpa catatan memakai baris `alpa`;
  - skema non-bulanan: kolom potong tidak dipakai; uang harian dan bonus tetap.
- Koreksi: `_attendance_corrections` memakai versi aturan dari slip asal (`aturan.versi_id`; ambil dokumennya). Selisih memakai `potong_rp` per hari bila ada, `bobot × tarif` bila slip lama.

- [ ] **Step 1: Failing tests** (FakeDB, periode `2026-10-26..2026-11-25`, 27 hari kerja, gaji 2_700_000)
  - `test_aturan_bawaan_alpa_dua_hari` → baris `absence` 200_000, `dates` 2 tanggal.
  - `test_izin_tanpa_bukti_dan_setengah_hari` → 100_000 + 50_000; uang makan setengah hari dibayar.
  - `test_telat_prorata_menit_per_hari` → aturan `prorata_menit`, 20 menit di 2 hari → 2 × 4762.
  - `test_gaji_harian_ikut_komponen_bertanda` → transport 300_000 bertanda → gaji_harian (2_700_000+300_000)/27.
  - `test_kelompok_beda_aturan` → staf kelompok "produksi" (telat flat 10_000) vs Umum (tidak).
  - `test_harian_sama_dengan_total_potongan` → Σ harian `tidak_masuk` == amount `absence`; Σ `telat` == amount `late`.
  - `test_masuk_tengah_periode_potongan_hanya_hari_bekerja`
  - `test_koreksi_memakai_versi_periode_asal`
  - `test_tanpa_catatan_anggap_alpa`
  - `test_telat_hari_libur_dan_setengah_hari_cuti` → menit telat di hari Minggu tanpa jadwal tidak memotong; di hari setengah hari cuti memotong.
  - `test_usulan_sakit_tanpa_surat_tidak_dibayar`
  - `test_aturan_override_tidak_menulis_db`
- [ ] **Step 2:** fail.
- [ ] **Step 3:** implement.
- [ ] **Step 4:** run the new file + `test_hr_inti_regresi_angka.py test_hr_inti_perbaikan.py test_tahap1_payroll_absen.py test_tahap2_payroll.py test_tahap5_sdm.py` → PASS, angka beku sama.
- [ ] **Step 5:** Commit `Mesin gaji memakai aturan kehadiran per kelompok + rincian harian`.

### Task 5: API aturan, pratinjau, dampak, dan centang baru

**Files:**
- Create: `backend/routes/rahaza_payroll_aturan.py` (prefix `/api/rahaza/payroll-attendance-rules`)
- Modify: `backend/server.py` (daftarkan router)
- Modify: `backend/routes/rahaza_payroll_settings.py`: hapus endpoint `late-penalty` dan `attendance-bonus` (GET/PUT) beserta konstanta default yang tidak terpakai. `list_settings` tetap.
- Modify: `backend/data/module_catalog.py`:
  - modul baru `_m("hr", "hr_payroll_rules", "Aturan Kehadiran & Potongan Gaji", [], ["/api/rahaza/payroll-attendance-rules"], ("view", "manage"), {"view": ["hr.payroll_rules.view"], "manage": ["hr.payroll_rules.manage"]})`;
  - masukkan ke `MODUL_TANPA_IKUT_OTOMATIS` dengan alasan "Aturan potongan gaji dicentang sendiri (keputusan owner 30 Nov)".
- Regenerate: `python3 scripts/akses/peta_menu_layanan.py` (setelah Task 7) dan `python3 scripts/asisten_katalog/…` bila uji katalog Asisten menuntut.
- Test: `backend/tests/unit/test_api_aturan_kehadiran.py`

**Interfaces — Produces (endpoint):**
- `GET ""` → `{"kelompok": [{id, nama, jumlah_staf, versi_berlaku}], "shift": [{kode, nama, toleransi_menit}]}`
- `POST "/groups"` `{nama}` → kelompok (manage)
- `GET "/{group_id}/versions"` → daftar versi
- `PUT "/{group_id}"` `{aturan, berlaku_mulai}` → versi baru (manage; `log_activity`)
- `POST "/preview"` `{aturan, gaji_pokok, komponen_harian_rp, hari_kerja, menit_telat}` → `{gaji_harian, upah_menit, potong_telat, per_baris: {baris: potong_rp}}`. Murni, tanpa DB.
- `POST "/{group_id}/impact"` `{aturan, period_from, period_to}` → per staf kelompok itu: `[{employee_id, nama, bersih_sekarang, bersih_baru, selisih}]` lewat `_compute_payslip_for_employee(..., aturan_override=…)`. Tanpa menulis.
- Profil gaji: `PUT /payroll-profiles/{pid}` menerima `rule_group_id` (Task 3).
- Penjaga: `require_auth` + gerbang modul (centang). Rincian dampak per staf (gaji per orang) tambah `can_view_payroll_detail`.

- [ ] **Step 1: Failing tests**
  - `test_preview_tidak_butuh_db`
  - `test_put_membuat_versi_dan_log`
  - `test_endpoint_lama_late_penalty_hilang` (404)
  - `test_modul_hr_payroll_rules_tidak_ikut_otomatis`
  - `test_impact_tidak_menulis_slip`
- [ ] **Step 2–4:** fail → implement → pass.
- [ ] **Step 5:** Commit `API aturan kehadiran + centang Aturan Kehadiran & Potongan Gaji`.

### Task 6: Skrip migrasi data server

**Files:**
- Create: `backend/scripts/migrations/2026_12_01_aturan_kehadiran.py` (pola `2026_11_14_centang_tahap2.py`: tanpa argumen = pratinjau, `--apply` menulis, idempoten)
- Test: `backend/tests/unit/test_migrasi_aturan_kehadiran.py` (fungsi rencana murni)

**Langkah skrip:**
1. Kelompok Umum + versi pertama `berlaku_mulai=None` dari `dari_pengaturan_lama(late_penalty, attendance_bonus)`.
2. Tandai `bonus_kehadiran=True` pada template yang ada di `attendance_bonus.allowance_ids`; bila kosong, template yang namanya memuat "kehadiran".
3. Centang `mod.hr_payroll_rules.view` + `manage` ke peran yang punya `mod.hr_payroll.manage`.

Pratinjau mencetak setiap perubahan per peran/dokumen. Centang alur gaji ada di skrip Task 10. Tanggal cut-off tidak perlu migrasi, karena bawaan kode = 25 (Task 9).

- [ ] **Step 1:** test `test_rencana_migrasi_idempoten` (jalan dua kali = 0 perubahan kedua), `test_rencana_centang_hanya_peran_penggajian`.
- [ ] **Step 2–4:** fail → implement → pass.
- [ ] **Step 5:** Commit `Migrasi: aturan kehadiran Umum, centang, cut-off 25`.

### Task 7: Layar "Aturan kehadiran"

**Files:**
- Create: `frontend/src/components/erp/payroll/AturanKehadiranModule.jsx` (halaman)
- Create: `frontend/src/components/erp/payroll/ContohHitungPanel.jsx`
- Create: `frontend/src/components/erp/payroll/DampakAturanPanel.jsx`
- Create: `frontend/src/components/erp/payroll/aturanKehadiran.js` (label staf per baris/pilihan, hitung contoh di klien yang sama persis dengan `/preview` untuk respons instan, lalu dicocokkan ke server saat simpan)
- Modify: `frontend/src/components/erp/hubs/HRPayrollHub.jsx` (tab `aturan` "Aturan kehadiran" setelah "Proses gaji")
- Modify: `frontend/src/components/erp/RahazaPayrollSettingsModule.jsx` (hapus kartu & popup Terlambat dan Bonus kehadiran; tambah info "Aturan telat & bonus pindah ke tab Aturan kehadiran")
- Test: `frontend/src/components/erp/payroll/__tests__/aturanKehadiran.test.js`, `…/AturanKehadiranModule.test.jsx`

**Tata letak:**
- `PageLayout`:
  - `title` "Aturan kehadiran & potongan";
  - `filters` = pemilih kelompok + pemilih versi (riwayat);
  - `actions` = "Simpan aturan" (utama) + "Kelompok baru" (outline).
- Isi dua kolom (≥1024 px; satu kolom di HP):
  - **kiri:** kartu "Gaji per hari" (rumus tertulis + jam kerja), kartu "Terlambat" (cara + isian sesuai cara + tabel tingkat), tabel kejadian (`SmartNativeSelect` per sel), kartu "Bonus kehadiran" (terlambat, min hari hadir), kartu "Hari tanpa catatan";
  - **kanan:** `ContohHitungPanel` (sticky) dan tombol "Lihat dampak ke periode berjalan" → `DampakAturanPanel` sebagai `detail` (`DetailPanel`) berisi tabel staf dengan selisih.
- Info toleransi shift dibaca dari `GET ""` (tautan ke Shift).
- Simpan → `FormPopup` pendek "Berlaku mulai periode gaji" (pilihan: semua periode / bulan gaji tertentu via `PeriodPicker` bulan).
- Tombol ubah hanya tampil bagi pemegang `mod.hr_payroll_rules.manage` (`ModuleActionGuard`).

- [ ] **Step 1:** tests:
  - `hitungContoh` sama dengan angka Task 1;
  - render menampilkan baris "Izin tanpa bukti";
  - simpan memanggil `PUT /api/rahaza/payroll-attendance-rules/umum` dengan `berlaku_mulai`.
- [ ] **Step 2–4:** fail → implement → pass (`yarn test --watchAll=false src/components/erp/payroll`).
- [ ] **Step 5:** `python3 scripts/akses/peta_menu_layanan.py`, then `python3 scripts/ui_audit/scan_ui.py --portal hr --gate` → tidak memburuk.
- [ ] **Step 6:** Commit `Layar Aturan kehadiran & potongan dengan contoh hitung dan dampak`.

### Task 8: Layar komponen gaji per staf dan kelompok aturan

**Files:**
- Modify: `frontend/src/components/erp/RahazaPayrollProfilesModule.jsx`:
  - detail profil berisi bagian "Komponen gaji": tabel komponen berlaku + nominal + berlaku mulai, tombol "Tambah komponen" (`FormPopup` pendek: pilih komponen dari katalog atau buat baru, nominal, berlaku mulai bawaan tanggal 26 berikutnya);
  - isian "Kelompok aturan".
- Modify: `frontend/src/components/erp/RahazaPayrollAllowancesModule.jsx`: centang "Ikut dihitung dalam gaji per hari" dan "Bonus kehadiran".
- Test: `frontend/src/components/erp/payroll/__tests__/komponenGaji.test.jsx`

- [ ] **Step 1–4:** test tambah komponen memanggil `PUT /payroll-profiles/{pid}` dengan `komponen` → fail → implement → pass.
- [ ] **Step 5:** scan gate.
- [ ] **Step 6:** Commit `Profil gaji: komponen per staf dan kelompok aturan`.

**Akhir PR 1:**
- push, buka PR "Aturan kehadiran & potongan + komponen gaji per staf";
- tunggu CI backend + frontend hijau;
- buat galeri layar portal HR dan lihat hasilnya.

---

# PR 2 — Proses gaji: periode, alur, rincian, linimasa (lanjut dari PR 1)

### Task 9: Periode gaji 26–25

**Files:**
- Modify: `backend/core/workdays.py`:
  - `hari_cutoff` di dokumen `work_calendar` (bawaan 25);
  - `def periode_gaji(bulan_gaji: str, hari_cutoff: int) -> tuple[str, str]` (`"2026-11"`, 25 → `("2026-10-26", "2026-11-25")`);
  - `async def hari_cutoff(db) -> int`, dipakai juga oleh pemanggil `awal_periode_berikut` (Task 3, Task 12).
- Modify: `backend/routes/rahaza_payroll_settings.py` (`work-calendar` PUT menerima `hari_cutoff` 1–28).
- Modify: `frontend/src/lib/waktu.js`:
  - `periodeGajiWIB(now, hariCutoff=25) -> {dari, sampai, bulan}`;
  - `labelPeriodeGaji(dari, sampai) -> "Gaji November 2026 (26 Okt – 25 Nov)"`.
- Modify: `frontend/src/components/erp/RahazaPayrollRunModule.jsx` (`CreateRunModal` bawaan + "Salin bulan lalu" memakai helper; daftar run menampilkan label).
- Modify: `frontend/src/components/erp/RahazaPayrollSettingsModule.jsx` (isian "Tanggal cut-off absen" di kartu kalender kerja).
- Test: `backend/tests/unit/test_periode_gaji.py`, `frontend/src/lib/__tests__/money_waktu.test.js` (tambah kasus).

- [ ] **Steps:** tests:
  - `periode_gaji("2026-01", 25) == ("2025-12-26", "2026-01-25")`;
  - `labelPeriodeGaji` untuk lintas tahun;
  - bawaan modal pada 30 Nov = 26 Nov–25 Des.

  Fail → implement → pass → commit `Periode gaji 26–25 dan label bulan gaji`.

### Task 10: Alur Diajukan → Dicek → Final → Dibayar

**Files:**
- Modify: `backend/routes/rahaza_payroll_runs.py`:
  - status `draft | submitted | checked | finalized | cancelled`;
  - `POST /payroll-runs/{id}/submit` (dari draft; tolak bila ada slip dengan `tanpa_catatan` dan aturan kelompoknya `hr_wajib_pilih` — pesan menyebut jumlah staf/hari);
  - `POST /{id}/check` (dari submitted);
  - `POST /{id}/return` `{alasan}` (submitted→draft, checked→submitted);
  - `finalize` hanya dari `checked`;
  - hitung ulang hanya saat draft.
- Modify: `backend/routes/rahaza_payroll_shared.py` (`VALID_RUN_STATUS`, `RUN_STATUS` label).
- Modify: `backend/data/module_catalog.py`:
  - extras `hr_payroll`: `("hr.payroll.check", "check", "Cek gaji (Accounting)")`, `("hr.payroll.final", "final", "Setujui gaji (final)")`;
  - `ENDPOINT_RULES`:
    - `/submit` → hr_payroll manage;
    - `/check` → hr_payroll check;
    - `/return` → hr_payroll check;
    - `/finalize` → hr_payroll final;
    - `/pay`, `/pay-bpjs`, `/pay-pph21` → `fin_pencairan` approve (ganti baris lama 549).
- Modify: `backend/utils/notif_unified.py` SOURCE_RULES:
  - `payroll_check` (`status: submitted`);
  - `payroll_final` (`status: checked`).
- Modify: `backend/routes/approval_badge.py`:
  - grup "Gaji menunggu dicek" untuk pemegang check;
  - grup "Gaji menunggu persetujuan pemilik" untuk pemegang final.
- Create: `backend/scripts/migrations/2026_12_02_alur_gaji.py` (pratinjau/`--apply`, idempoten):
  - centang `final` ke `owner` + `superadmin`;
  - centang `check` ke peran yang punya `mod.fin_pencairan.approve`;
  - cabut `mod.hr_payroll.approve` dari peran selain `owner`/`superadmin`.

  Pratinjau menampilkan peran yang berubah.
- Test: `backend/tests/unit/test_alur_persetujuan_gaji.py`; sesuaikan uji yang memanggil finalize dari draft (`test_tahap1_payroll_absen.py`, `test_tahap2_payroll.py`, `test_w2e_sdm_payroll_config.py`) agar lewat submit → check dulu.

- [ ] **Steps:** tests:
  - `test_finalize_dari_draft_ditolak`;
  - `test_submit_ditolak_bila_tanpa_catatan`;
  - `test_return_dengan_alasan`;
  - `test_pemisahan_tugas_tetap` (pembuat tidak boleh final);
  - `test_pay_butuh_centang_pencairan`;
  - `test_badge_payroll_check`.

  Fail → implement → pass → commit `Alur gaji: diajukan, dicek Accounting, disetujui pemilik`.

### Task 11: Rincian gaji per staf + linimasa (halaman)

**Files:**
- Create: `frontend/src/components/erp/payroll/RincianGajiStaf.jsx`:
  - urutan baris gaji pokok → komponen (dengan alasan hangus) → lembur → koreksi → bruto → potongan (dengan tanggal) → bersih;
  - dibangun dari field slip (Task 4).
- Create: `frontend/src/components/erp/payroll/LinimasaGaji.jsx`:
  - grid 7 kolom Senin–Minggu dari `period_from` s/d `period_to`;
  - warna token per status: hadir = `muted`, telat = `warning`, alpa/izin tanpa bukti = `destructive`, sakit/izin dibayar = `primary`, lembur = `success`, libur = abu, tanpa catatan = garis putus;
  - klik hari → `RowDetail`/panel kecil dengan jam masuk/pulang, shift, pengajuan, keputusan HR, versi aturan, potongan.
- Create: `frontend/src/components/erp/payroll/HariTanpaCatatanPanel.jsx`:
  - daftar (staf, tanggal) dari `slip.tanpa_catatan`;
  - aksi massal "Tandai alpa / hadir (lupa absen) / izin / sakit" lewat `POST /api/rahaza/attendance/bulk`;
  - lalu "Hitung ulang".
- Modify: `frontend/src/components/erp/RahazaPayrollRunModule.jsx`:
  - ganti `RunDetailModal` (popup) dengan tampilan halaman: `PageLayout` `detail` = `DetailPanel` staf terpilih;
  - daftar staf memuat kolom hadir/telat/tidak masuk/lembur/bruto/potongan/bersih + tanda "sudah dicek" + tanda tanpa catatan;
  - tombol status sesuai Task 10 (Ajukan, Cek, Kembalikan, Setujui, Bayar), masing-masing dijaga centang;
  - peran tanpa izin rincian gaji (`detail_hidden`, Q8, misalnya Accounting saat Cek) tetap melihat total + nilai transfer saja, tanpa panel rincian dan linimasa.
- Backend: `POST /payroll-runs/{id}/payslips/{sid}/checked` `{dicek: bool}` (hanya draft/submitted; HR), menyimpan `dicek_oleh`, `dicek_pada`.
- Test: `frontend/src/components/erp/payroll/__tests__/RincianGajiStaf.test.jsx`, `LinimasaGaji.test.jsx`; backend `test_tandai_slip_dicek`.

- [ ] **Steps:** tests:
  - rincian menjumlah ke `net_pay`;
  - linimasa periode 26 Okt–25 Nov punya 31 sel dan sel 12 Nov berlabel "Izin";
  - klik hari menampilkan potongan.

  Fail → implement → pass → scan gate → commit `Proses gaji: rincian per staf, linimasa 26–25, hari tanpa catatan`.

**Akhir PR 2:** push, PR, CI hijau, galeri layar.

---

# PR 3 — Aturan cut-off dan perbaikan ikut

### Task 12: Kasbon, cuti sesudah final, kenaikan gaji

**Files:**
- Modify: `backend/routes/rahaza_payroll_shared.py` (kasbon: tambah syarat tanggal cair WIB ≤ `period_to`)
- Modify: `backend/routes/rahaza_payroll_runs.py` (`_apply_run_kasbon`: jurnal potongan bertanggal `max(period_to, tanggal cair)`)
- Modify: `backend/routes/rahaza_leave.py:533-537`, `backend/core/leave_engine.py`, `backend/routes/rahaza_attendance_corrections.py:128-129`:
  - cuti/izin/sakit pada tanggal terkunci dicatat sebagai koreksi `penyesuaian_payroll` (mekanisme yang ada), bukan ditolak.
- Modify: `backend/routes/rahaza_payroll_profiles.py:74-92`:
  - kenaikan tanpa tanggal → `awal_periode_berikut`.
- Test: `backend/tests/unit/test_aturan_cutoff_gaji.py`:
  - `test_kasbon_cair_sesudah_cutoff_masuk_proses_berikut`
  - `test_jurnal_potongan_kasbon_tidak_sebelum_cair`
  - `test_sakit_tanggal_final_jadi_koreksi`
  - `test_kenaikan_tanpa_tanggal_mulai_26`
- [ ] **Steps:** fail → implement → pass → commit `Aturan cut-off: kasbon, cuti sesudah final, kenaikan gaji`.

### Task 13: Perbaikan ikut (C2–C8) + absen impor bisa dikoreksi

**Files dan perubahan:**
- `frontend/src/components/erp/PortalSayaPayslip.jsx:23-27`: bulan dari `period_to`.
- `backend/routes/payroll_automation.py:63-73`: slip bulan ini memakai `payroll_month`; YTD memakai `period_to`.
- `backend/routes/payroll_automation.py:99-118`: pengingat "belum ada proses gaji" mulai tanggal `hari_cutoff + 1`; hapus "draf > 3 hari"; tambah pengingat jadwal (draf tanggal 28, submitted tanggal 30, checked/finalized belum dibayar tanggal 1).
- `backend/routes/rahaza_hr_reports.py`:
  - `:165-172` dan `:310-317`: bawaan periode gaji berjalan; ikut staf yang `resign_date`/`end_date` jatuh di periode;
  - `:465`: cari berdasarkan `payroll_month`.
- `frontend/src/components/erp/RahazaHRReportsModule.jsx:69`: bawaan periode gaji.
- `backend/routes/rahaza_payroll_shared.py:408`: bulan terakhir bekerja memakai bulan gaji yang memuat tanggal resign.
- `backend/routes/dewi_portal_saya_hr.py:139,178-190` + `frontend/src/components/erp/PortalSayaDashboard.jsx:79`: "Hadir periode gaji ini".
- Absen impor:
  - `backend/routes/rahaza_attendance.py` upsert grid HR menulis `clock_in_source`/`clock_out_source = "hr"` saat jam diubah;
  - `backend/core/fingerprint_import.py` tidak menimpa jam bersumber `"hr"`.
- Tests: `backend/tests/unit/test_perbaikan_ikut_payroll.py`
  - `test_slip_bulan_dari_period_to`
  - `test_pengingat_mulai_26`
  - `test_rekap_absen_ikut_staf_resign`
  - `test_pph21_resign_tanggal_28`
  - `test_impor_ulang_tidak_menimpa_koreksi_hr`
- [ ] **Steps:** fail → implement → pass → scan gate (portal `hr` dan `portal_saya`) → commit `Perbaikan payroll ikut aturan 26–25`.

**Akhir PR 3:**
- push, PR, CI hijau;
- minta OK pemilik untuk merge PR 1–3 berurutan;
- backup MongoDB → deploy → jalankan pratinjau migrasi Task 6 dan Task 10 → tunjukkan pratinjau ke pemilik → `--apply`;
- lihat layar di server (perlu login pemilik di panel browser).
