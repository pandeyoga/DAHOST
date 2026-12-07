# Bulan Marketing kalender + insentif penjualan Marketing — rancangan (7 Des 2026)

## Maksud
Pengguna (7 Des 2026): *"marketing cutoff setiap tanggal 1 juga, dan sekarang cutoff bisa di adjust tanggalnya di
pengaturan, lalu bagaimana insentif penjualan marketing. kapan dibayarkan dan mekanismenya gimana?"*
Jawaban pengguna atas pertanyaan rancangan:
- periode Marketing **mulai tiap tanggal 1** setiap bulan (ikut bulan kalender, sama dengan pembukuan);
- insentif/bonus dibayar **terpisah dari gaji**, dengan **pencairan yang bisa dikonfigurasi** (tanggal, frekuensi,
  minimum/tahan — "semuanya");
- dasar insentif **bisa dikonfigurasi**: bonus bila target toko tercapai, persen omzet toko, Rp per pcs terjual;
- penerima **bisa dikonfigurasi** (PIC toko atau dibagi beberapa staf);
- PPh 21 **bisa dikonfigurasi** (masuk PPh 21 gaji bulan dibayar / dipotong saat cair / di luar ERP).

Ini membatalkan keputusan B3 (30 Nov: target/bonus tetap 26–25).

## Keadaan sekarang (main b15ec99)
- `backend/core/bulan_marketing.py` = satu-satunya aturan bulan Marketing; `HARI_TUTUP = 25` tetap di kode. Dipakai
  target toko & kreator (`routes/marketing_targets.py`), dashboard/analitik, laporan bulanan + PDF, anggaran mode
  bulanan, kunci periode (`core/marketing_cycle.py`), rapor mingguan, Asisten AI, dan frontend `lib/waktu.js`
  (+ `PeriodSelector`, `AccountTargetsModule`, `MonthlyReportModule`, `dashboardGrafikData`, `KOLCreatorModule`, …).
- Anggaran **mingguan** (Senin–Minggu) tidak bergantung bulan Marketing.
- Server 7 Des: target toko Nov 7 / Des 3, anggaran mingguan 13, kunci periode Marketing 0.
- **Insentif staf Marketing: tidak ada** (tidak ada hitung, persetujuan, pembayaran, jurnal). Komponen gaji hanya
  tunjangan (Jabatan, Insentif Makan, Kesehatan, Bonus Kehadiran, Transport).
- **Insentif kreator** ada (`routes/marketing_kol_incentive.py`): per kreator `per_pcs` / `target_bonus`, periode
  3 bulan, pcs diinput staf; tanpa pembayaran/jurnal. Server: 27 kreator, semua mode `none`, 0 entri.
- COA punya **6-1530 Biaya Bonus Target Karyawan Online Shop**; hutang jangka pendek lain 2-1600 (dipakai B6).
- Toko marketplace punya satu PIC (`marketing_platform_accounts.pic_user_id`); target per toko per bulan
  (`marketing_account_targets`: `revenue_target`, `orders_target`); realisasi omzet satu definisi
  (`core.ukuran_penjualan.ringkas_omzet`).
- Aturan bayar: hanya Keuangan yang membayar (`mod.fin_pencairan.approve`, PR #122).

## Tujuan
1. Bulan Marketing = bulan kalender; tanggal mulai disimpan di **Pengaturan Marketing** dan bisa diubah, berlaku
   **mulai bulan tertentu** (bulan lama tidak berubah angkanya).
2. Satu modul **Insentif & bonus Marketing** (staf dan kreator) dengan skema yang dikonfigurasi, dihitung per
   periode, disetujui pemilik, dicairkan Keuangan terpisah dari gaji, berjurnal, dengan PPh 21 sesuai setelan.

## Bukan tujuan
- Tidak mengubah anggaran mingguan, periode gaji (26–25), atau pembukuan.
- Tidak membuat formula bebas (ekspresi). Bentuk insentif terbatas pada tiga komponen + tingkat (tier).
- Tidak mengurus PPh pihak ketiga (kreator bukan pegawai) di ERP — kreator memakai mode "di luar ERP".

## Pendekatan yang ditimbang
- **A (dipilih): perluas yang ada.** Bulan Marketing tetap satu modul (`bulan_marketing`), aturannya dibaca dari
  setelan berversi. Insentif kreator yang sudah ada dijadikan satu sumber hitung "kreator" di modul insentif baru;
  pencairan satu alur untuk staf dan kreator. Sesuai AGENTS.md "jangan membuat fitur kedua".
- B: modul insentif staf terpisah dari insentif kreator — dua alur bayar, dua layar; ditolak.
- C: insentif masuk gaji sebagai penyesuaian pendapatan — ditolak pengguna (bayar terpisah).

## Rancangan

### 1. Setelan bulan Marketing
- Dokumen setelan `marketing_settings` (id `bulan`), field `versi: [{berlaku_mulai: 'YYYY-MM', hari_mulai: 1..28}]`.
  `hari_mulai = 1` → bulan kalender (1 s/d akhir bulan). `hari_mulai = 26` → 26 bulan lalu s/d 25 (aturan lama).
- Versi pertama (migrasi): `{berlaku_mulai: '2000-01', hari_mulai: 1}` → **semua bulan menjadi kalender**, termasuk
  November 2026 (1–30 Nov). Akibat: 7 target November dibaca atas 1–30 Nov; 26–30 Nov masuk November.
- `bulan_marketing` membaca versi yang berlaku untuk bulan yang diminta. Pemanggil sinkron dilayani dari cache proses
  (dimuat saat start, disegarkan saat setelan disimpan dan tiap 5 menit). Bulan transisi saat `hari_mulai` berubah:
  bulan pertama versi baru dimulai sehari sesudah akhir bulan sebelumnya (tidak ada tanggal yang hilang/ganda).
- API `GET /api/marketing/settings/bulan` (semua pengguna Marketing) + `PUT` (centang baru, lihat §6).
  Frontend `lib/waktu.js` berhenti menulis angka 25; memakai aturan dari API (dengan bawaan kalender).
- Layar: Portal Marketing › Pengaturan (yang sudah ada bila ada; kalau belum, satu kartu di layar pengaturan
  Marketing yang ada) — "Bulan Marketing mulai tanggal [1]" + "berlaku mulai [bulan]" + riwayat versi.

### 2. Skema insentif
Koleksi `marketing_incentive_schemes`:
- `nama`, `aktif`, `berlaku_mulai` / `berlaku_sampai` (bulan), `berlaku_untuk`: `toko` (daftar toko atau semua)
  atau `kreator` (daftar kreator).
- `penerima` (toko): `pic` (PIC toko saat periode ditutup) **atau** `bagi` — daftar `{user_id, persen}` per toko
  (jumlah 100%).
- Komponen (boleh lebih dari satu, dijumlah):
  - `bonus_target`: nominal bila capaian omzet ≥ target; opsional **tingkat**: `[{capaian_min_pct, nominal}]`
    (mis. 100% → 1 jt, 120% → 1,5 jt; diambil tingkat tertinggi yang tercapai). Dasar target = `revenue_target`
    (pilihan: omzet atau jumlah pesanan).
  - `persen_omzet`: persen × **omzet setelah retur** toko periode itu (definisi = `ukuran_penjualan`,
    `omzet_setelah_retur`); opsional hanya bila capaian ≥ X%. Capaian target juga memakai omzet setelah retur
    (keputusan pengguna 7 Des).
  - **Koreksi sesudah disetujui** (keputusan pengguna 7 Des): retur atau data terlambat yang mengubah angka bulan yang
    sudah disetujui menjadi **baris koreksi** (plus atau minus) di batch bulan berikutnya, dengan keterangan bulan
    asalnya. Koreksi minus dikurangkan dari pencairan penerima berikutnya (dibawa terus bila belum habis); **tidak
    pernah dipotong dari gaji**.
  - `per_pcs`: Rp × pcs terjual toko periode itu (staf) / pcs entri kreator (kreator).
- `periode_hitung`: bulanan (bawaan) atau tiap N bulan (dihitung atas gabungan bulan; kreator memakai jendela
  periodenya yang sudah ada).
- Insentif kreator yang ada (`incentive` per kreator) dimigrasikan menjadi skema `kreator` per kreator; layar kreator
  menampilkan skemanya; rumus kreator memakai `_summary` yang ada (satu sumber).

### 3. Perhitungan per periode
- Koleksi `marketing_incentive_batches` (satu per periode bulan Marketing + jenis): status `draf` → `disetujui` →
  (`sebagian_cair` / `cair`) ; baris per penerima per toko/kreator: dasar (omzet, target, capaian %, pcs), komponen,
  nominal, skema.
- "Hitung insentif" (staf Marketing ber-centang) membuat/menghitung ulang **draf** untuk bulan yang sudah berakhir.
  Hitung ulang hanya saat draf. Bulan Marketing yang dikunci (`marketing_cycle`) tetap boleh dihitung (baca saja).
- **Setujui** (pemilik / centang setujui) mengunci batch dan memposting jurnal akrual bertanggal **akhir bulan
  Marketing**: Dr 6-1530 Biaya Bonus Target Karyawan Online Shop / Cr **2-1610 Hutang Insentif Marketing** (akun baru
  di bawah 2-1600 bila belum ada; bila COA tidak bisa ditambah otomatis → 2-1600) per CV toko. Kreator: akun beban
  pemasaran kreator yang sudah dipakai KOL (cari di COA; bila tidak ada → 6-1530). Pemisahan tugas: penghitung ≠
  penyetuju (kecuali peran super).
- Batal setuju mengikuti pola `core.batal_setuju` (jurnal pembalik) selama belum ada pencairan.

### 4. Pencairan (semua bisa diatur — `marketing_settings` id `pencairan`)
- `tanggal_cair` (1–28; bawaan 5): Beranda Keuangan mengingatkan mulai tanggal itu untuk batch disetujui yang belum
  cair.
- `frekuensi`: `bulanan` atau `tiap_n_bulan` (N) — baris penerima yang belum cair diakumulasi sampai jatuh tempo.
- `minimum`: nominal minimum per penerima; di bawahnya dibawa ke pencairan berikutnya.
- `tahan_sampai_dilepas`: bila aktif, baris baru berstatus "ditahan" sampai pemilik melepas.
- Setelan bisa ditimpa per skema (nilai kosong = ikut setelan umum).
- **Cairkan** di Keuangan › Pembayaran & Pencairan Uang (centang `mod.fin_pencairan.approve`): pilih baris/penerima,
  tanggal cair (aturan B6: bulan buka, tidak ke depan), rekening kas/bank → jurnal Dr 2-1610 / Cr bank (± PPh 21,
  §5). Status per baris: `menunggu` / `ditahan` / `dibawa` / `cair`; jejak siapa/kapan; batal cair = jurnal pembalik.

### 5. PPh 21 (diatur per skema; bawaan staf = "masuk PPh 21 gaji", kreator = "di luar ERP")
- `masuk_gaji`: nominal dicairkan penuh; proses gaji untuk **bulan gaji tempat tanggal cair jatuh** menambahkan
  insentif yang cair ke dasar PPh 21 karyawan itu (baris "Insentif dibayar terpisah", tidak menambah gaji bersih) dan
  memotong selisih PPh 21-nya di slip. Penerima harus terhubung ke data karyawan (`users.employee_id`).
- `potong_saat_cair`: PPh 21 dihitung saat cair dengan TER atas (gaji bruto bulan gaji itu + insentif) dikurangi PPh 21
  yang sudah/akan dipotong atas gaji itu; staf menerima neto; jurnal Cr Hutang PPh 21 (akun yang dipakai payroll).
- `luar_erp`: dicairkan bruto, tanpa hitung pajak (Accounting mengurus manual).

### 6. Hak akses (katalog centang `data/module_catalog.py`)
- Modul baru Portal Marketing **"Insentif & Bonus Marketing"**: Lihat (layar), Tambah/Ubah (skema, hitung),
  Setujui (setujui batch, lepas tahan). Setelan bulan & pencairan = Ubah modul pengaturan Marketing yang ada (cari),
  atau Ubah modul insentif bila tidak ada.
- Cairkan = Keuangan › Pembayaran & Pencairan Uang › Setujui (sudah ada).
- Data per orang (nominal insentif) hanya untuk pemegang centang modul insentif dan Keuangan pencair; Accounting tanpa
  centang itu melihat total (konsisten dengan aturan gaji 30 Nov).

### 7. Layar (PANDUAN_UI, `PageLayout`)
- Portal Marketing › **Insentif & bonus**: tab *Skema* (daftar + formulir pendek di popup), *Perhitungan* (pilih bulan
  Marketing → tabel penerima + rincian baris di `RowDetail` → Hitung / Setujui), *Pencairan* (status per penerima).
- Keuangan › Pembayaran & Pencairan Uang: daftar insentif siap cair + tombol Cairkan (formulir pendek).
- Pengaturan Marketing: kartu "Bulan Marketing" dan "Pencairan insentif".

### 8. Migrasi (skrip, pratinjau → backup → --apply)
- `marketing_settings.bulan` versi kalender untuk semua bulan.
- Konfigurasi `incentive` kreator yang ada → skema `kreator` (semua masih `none` di server → 0 skema aktif).
- Akun 2-1610 bila belum ada (per CV).

## Diputuskan pembangun (dicatat sebagai keputusan, bisa dikoreksi pemilik)
- Semua bulan (termasuk November) menjadi kalender; tidak ada bulan transisi panjang.
- Capaian target dihitung dari omzet; target pesanan opsional per skema.
- Penerima `pic` = PIC toko saat batch dihitung (bukan riwayat PIC per hari).
- Akun hutang insentif 2-1610 baru (bila COA mengizinkan) agar saldo insentif terpisah dari 2-1600.
- **Penamaan periode bila `hari_mulai` ≠ 1:** periode dinamai bulan tempat ia **berakhir** (sama dengan aturan lama:
  `hari_mulai = 26` → "Desember" = 26 Nov – 25 Des; `hari_mulai = 5` → "Desember" = 5 Nov – 4 Des). Target per
  (tahun, bulan) tetap dibaca dengan cara ini.
- **Kreator** mengikuti keputusan pemilik 23 Agu 2026: insentif (per pcs + bonus target) dibayar **per jendela
  periode kreator** (bawaan 3 bulan) — kreator masuk batch bulan Marketing tempat jendelanya **berakhir**. `_summary`
  diubah agar bisa menghitung jendela yang sudah lewat (satu sumber rumus). Entri pcs pada jendela yang sudah masuk
  batch disetujui tidak bisa dihapus/diubah.
- **PPh 21 mode `potong_saat_cair`:** saat cair dipotong **perkiraan** (TER atas gaji pokok profil + insentif, dikurangi
  TER atas gaji pokok); proses gaji untuk bulan gaji tempat tanggal cair jatuh menghitung PPh 21 akhir (gaji +
  insentif) dan memotong/mengembalikan selisihnya. Bila bulan gaji itu sudah final, masuk bulan gaji berikutnya. Mode
  `masuk_gaji` memakai jalur proses gaji yang sama (tanpa potongan saat cair).
- **CV:** semua toko marketplace milik CV Dewi Aditya (aturan `core.entities`; marketplace tidak berlaku untuk
  Sukma) dan gaji di DA → jurnal insentif staf di DA. Kreator: CV toko kreator (DA).
- **Persetujuan sesudah tutup buku:** jurnal akrual bertanggal akhir bulan Marketing; bila bulan itu sudah ditutup,
  Setujui ditolak dengan pesan jelas (aturan B6). Daftar periksa tutup buku (B9) mendapat butir "Insentif Marketing
  bulan ini sudah disetujui" agar Accounting tidak menutup lebih dulu.

## Diserahkan ke pembangun
Nama field/endpoint, letak kartu setelan, bentuk tabel, pembagian tugas PR, uji.
