# Rancangan: Aturan Kehadiran & Potongan, Komponen Gaji, Rincian Gaji per Staf, Periode 26–25

Tanggal: 30 Nov 2026 · Status: draf, menunggu persetujuan pemilik · Portal: SDM / Penggajian

## 1. Maksud dan alasan

Pemilik menetapkan aturan baru mulai gaji November 2026:
- Cut-off absen tanggal 26 sampai 25. Contoh: gaji November = absen 26 Okt–25 Nov.
- Tanggal 26–28 HRD merekap; tanggal 29–30 Accounting mengecek dan pemilik menyetujui; tanggal 1 gajian.
- Gaji menjadi beban bulan ketika staf bekerja.

Saat ini ERP sudah bisa menghitung gaji, tetapi ada empat masalah:
1. **Aturan potongan tidak bisa diatur HR.**
   - Potongan tidak masuk ditulis mati di program.
   - Potongan telat hanya mendukung Rp tetap per menit, dan di server belum diisi sama sekali.
   - Hari tanpa catatan absen tidak memotong apa pun.
2. **HR tidak bisa melihat asal angka gaji seseorang.** Detail proses gaji hanya menampilkan total per staf, dan rinciannya baru terlihat di PDF.
3. **Nominal tunjangan per orang tidak bisa diatur langsung.** Akibatnya ada 8 template "Tunjangan Transport" yang hanya beda nominal.
4. **Alur gaji baru dua langkah, Draf → Final.** Belum ada langkah "dicek Accounting" dan "disetujui pemilik".

Pemilik ingin:
- semua aturan potongan **bisa diatur dan mudah diubah**, karena aturannya belum final;
- **gaji tiap staf bisa dicek rinci** saat proses gaji, lengkap dengan **linimasa harian 26–25** yang menunjukkan tanggal penyebab setiap potongan.

## 2. Sasaran, bukan sasaran, anti-sasaran

**Sasaran**
- HR (dan peran yang diberi centang) bisa mengatur aturan kehadiran & potongan dari satu halaman. Halaman itu punya contoh hitung yang langsung berubah dan pratinjau dampak ke periode berjalan.
- Aturan bisa **berbeda per kelompok staf** dan **berversi**: berlaku mulai periode gaji tertentu, sehingga gaji yang sudah final tidak berubah.
- Komponen gaji (gaji pokok + tunjangan apa pun) bisa ditambah dan nominalnya bisa diatur **per staf**.
- Saat proses gaji, setiap staf punya rincian (gaji → tunjangan → tambahan → potongan → bersih) dan linimasa harian.
- Periode gaji bawaan 26–25 dengan label "Gaji November 2026 (26 Okt – 25 Nov)".
- Alur: Draf → Diajukan HR → Dicek Accounting → Disetujui pemilik (= final + jurnal beban gaji) → Dibayar.

**Bukan sasaran**
- Linimasa untuk staf. Pemilik: staf tidak perlu melihat linimasa; slip di Portal Saya tetap rincian komponen saja.
- Laporan pajak per masa dan THR otomatis.
- Sinkron langsung mesin sidik jari. Jalurnya tetap unggah file ekspor.

**Anti-sasaran (gagal walau secara teknis jalan)**
- Ada dua tempat mengatur hal yang sama. Contoh: toleransi telat di aturan *dan* di shift, atau aturan telat lama dan baru sama-sama hidup.
- Mengubah aturan diam-diam mengubah gaji yang sudah final.
- Angka di rincian/linimasa berbeda dari angka slip. Keduanya harus dari satu mesin hitung yang sama.
- Halaman pengaturan kembali menjadi deretan popup berisi puluhan isian tanpa contoh.

## 3. Batasan

- Aturan repo (`AGENTS.md`, `docs/design/PANDUAN_UI.md`):
  - setiap layar memakai `PageLayout`;
  - popup hanya untuk formulir pendek dan konfirmasi; detail dan daftar dibuka di halaman (`DetailPanel` / `RowDetail`);
  - komponen standar; teks bahasa Indonesia tanpa istilah program; warna hanya dari token;
  - gerbang `scripts/ui_audit/scan_ui.py --gate` dijalankan dan galeri layar dilihat.
- Repo publik: dokumen, uji, dan contoh tidak memuat nama atau gaji staf sungguhan.
- Mesin hitung satu-satunya: `routes/rahaza_payroll_shared._compute_payslip_for_employee`. Semua fitur baru memperluas mesin ini, tidak membuat mesin kedua.
- Data di server diubah hanya lewat skrip repo: pratinjau → backup → `--apply`.
- Centang akses adalah penentu (keputusan 13–14 Nov). Gaji per orang hanya untuk pemegang izin penggajian (keputusan Q8, 9 Nov). Keuangan melihat total dan nilai transfer.
- Keputusan 6 Nov tetap berlaku:
  - pembagi = hari kerja aktif dalam periode (Senin–Sabtu dikurangi hari libur);
  - lembur tanpa pengajuan tidak dibayar;
  - prorata untuk staf yang masuk atau keluar di tengah periode.

## 4. Pendekatan yang dipertimbangkan

| Pendekatan | Untung | Rugi |
|---|---|---|
| **A. Satu halaman aturan per kelompok** (tabel kejadian + pilihan cara potong + contoh hitung + pratinjau dampak), berversi | Mudah dibaca HR, dampaknya terlihat sebelum disimpan, tidak ada dua tempat | Pilihan terbatas pada yang disediakan (diperluas bila perlu) |
| B. Aturan per orang di Profil Gaji | Paling fleksibel per orang | 18+ staf × banyak aturan, sulit dirawat dan diaudit |
| C. Rumus bebas (ekspresi) | Fleksibel tanpa batas | Rawan salah, tidak dipahami HR, sulit diuji |

**Dipilih: A.** Pemilik menyerahkan UI/UX dan setuju bahwa aturan bisa berbeda per kelompok. Rancangan halaman dan rincian staf sudah ditunjukkan ke pemilik (mockup, 30 Nov).

## 5. Keputusan pemilik (30 Nov)

1. **Komponen gaji.** Gaji pokok + tunjangan (transport, makan, dll.). Komponen baru bisa ditambahkan. Data yang sudah ada dibiarkan.
   **Gaji per hari** = dibagi hari kerja aktif periode, dan dipakai sebagai nilai potongan tidak masuk.
2. **Jam kerja efektif** 7 jam per hari: shift 8 jam dikurangi istirahat 1 jam.
3. **Aturan boleh berbeda per kelompok.**
4. **Nilai awal** disetujui:
   - alpa, izin tanpa bukti, sakit tanpa surat: potong 1 hari, uang makan hilang, bonus hangus;
   - izin dengan bukti, sakit dengan surat: tidak dipotong;
   - setengah hari: potong ½ hari;
   - hari tanpa catatan: HR wajib memilih statusnya sebelum gaji diajukan.
5. **Yang boleh mengubah aturan:** HR dan siapa pun yang diberi izin. Izinnya harus ada sebagai centang dan bisa diatur.
6. **Linimasa tidak dilihat staf.**
7. Belum ada rekap gaji Excel sebagai pembanding.
8. **File ekspor mesin sidik jari akan diunggah HR** (file belum ada). Hasil impor harus tetap bisa dikoreksi.

Keputusan sebelumnya yang ikut: B7 alur persetujuan, B8 aturan cut-off, P2/P3/P5/P6 (rekomendasi), serta perbaikan C2–C8 dari laporan kesesuaian 30 Nov.

## 6. Rancangan

### 6.1 Komponen gaji
- **Katalog komponen** = koleksi tunjangan yang sudah ada (`da_payroll_allowances`). Tidak ada katalog kedua.
  Setiap komponen punya:
  - nama;
  - cara hitung: tetap per bulan / per hari hadir / per jam kerja / % bruto (sudah ada);
  - "upah tetap" untuk dasar BPJS dan lembur (sudah ada: `is_fixed_wage`);
  - **"ikut dihitung dalam gaji per hari"** (baru, bawaan mati);
  - **"bonus kehadiran"** (baru di komponen, menggantikan daftar `allowance_ids` di pengaturan bonus);
  - aktif atau tidak.
- **Nominal per staf**: komponen bisa punya nominal khusus per staf. Kalau tidak ada nominal khusus, nominal komponen yang dipakai.
- Template lama yang sudah ada, termasuk 8 "Tunjangan Transport", **tidak diubah**. Penyatuan ke satu komponen bisa dilakukan HR belakangan.
- Layar **Profil Gaji per staf** memuat bagian "Komponen gaji": daftar semua komponen yang berlaku untuk staf itu beserta nominalnya, ditambah tombol "Tambah komponen" (pilih dari katalog atau buat baru, lalu isi nominal untuk staf ini).
- Mesin hitung memakai nominal per staf bila ada.

### 6.2 Aturan kehadiran & potongan
- **Satu dokumen aturan per (kelompok, versi).**
  - Kelompok bawaan: "Umum".
  - HR bisa membuat kelompok baru (mis. "Produksi", "Kantor", "Online shop"). Kelompok baru disalin dari Umum.
  - Staf diberi kelompok di Profil Gaji; staf tanpa kelompok masuk Umum.
- **Versi.** Setiap simpan membuat versi baru dengan "berlaku mulai periode gaji" (bulan gaji `YYYY-MM` = bulan `period_to`).
  - Mesin memakai versi terbaru yang berlaku ≤ bulan gaji, untuk kelompok staf.
  - Slip mencatat versi yang dipakai.
  - Proses gaji final tidak dihitung ulang. Draf memakai aturan terbaru saat "Hitung ulang".
- **Gaji per hari** = (gaji pokok + komponen bertanda "ikut dihitung dalam gaji per hari") ÷ hari kerja aktif periode.
  - **Upah per menit** = gaji per hari ÷ (jam kerja per hari × 60).
  - Jam kerja per hari diatur per kelompok (bawaan 7).
- **Terlambat**
  - Menit telat tetap dihitung dari jam masuk shift dikurangi toleransi shift. Toleransi **hanya** di master shift (sudah ada, bawaan 5); halaman aturan menampilkannya sebagai info dengan tautan ke Shift.
  - Cara potong:
    - prorata per menit;
    - prorata dibulatkan per blok menit (15/30/60, untuk "per jam");
    - flat per kejadian;
    - bertingkat: baris dari–sampai menit → tindakan (Rp tetap / prorata / ½ hari / 1 hari).
  - Potongan telat per hari paling besar 1 gaji per hari.
- **Pulang cepat** — pilihan: hanya dicatat (bawaan) / dipotong dengan cara yang sama dengan telat.
- **Tabel kejadian.** Baris:
  - alpa;
  - izin tanpa bukti, izin dengan bukti;
  - sakit tanpa surat, sakit dengan surat;
  - cuti dibayar, cuti tanpa gaji;
  - izin setengah hari;
  - hari tanpa catatan.

  Kolom:
  - potong gaji: tidak / ½ hari / 1 hari / Rp tetap;
  - uang harian (komponen per hari hadir): dibayar / hilang;
  - bonus kehadiran: tetap / hangus, dengan "hangus bila lebih dari N kali" (0 = sekali langsung hangus).

  Khusus baris "hari tanpa catatan": pilihannya **HR wajib memilih** (bawaan) / anggap alpa.
- **Keputusan HR per pengajuan cuti/izin tetap ada.** Usulan "dibayar/tidak" diambil dari tabel kejadian. Kalau HR memilih berbeda dari aturan, HR wajib mengisi alasan, dan alasan itu tampil di linimasa.
- **Pindah data lama.** Isi `late_penalty` dan `attendance_bonus` dipindah ke versi pertama kelompok Umum. Setelah itu mesin hanya membaca aturan baru; endpoint lama dihapus atau dialihkan.
- **Halaman "Aturan kehadiran & potongan"** di Pengaturan penggajian:
  - kiri: aturan kelompok terpilih (pemilih kelompok + pemilih versi/riwayat);
  - kanan: panel "Contoh hitung" (gaji pokok, komponen harian, menit telat → hasil per kejadian) yang berubah tanpa simpan;
  - tombol "Lihat dampak ke periode berjalan": menghitung semua staf di kelompok itu dengan aturan draf untuk periode berjalan tanpa menyimpan, lalu menampilkan selisih gaji bersih per staf;
  - tombol simpan menanyakan "berlaku mulai periode gaji …".

### 6.3 Izin akses
- **Centang baru** "Aturan Kehadiran & Potongan Gaji" (Portal SDM): Lihat / Ubah.
  - Endpoint aturan dijaga centang ini, bukan peran tetap.
  - Migrasi memberikan centang ini ke peran yang sekarang memegang Ubah "Penggajian & Struktur Gaji" (HR).
  - Pemilik bisa mengubahnya di Kontrol Akses.
- **Alur persetujuan memakai centang.**
  - Ajukan = Penggajian › Ubah.
  - Cek Accounting = aksi baru "Cek gaji" (untuk peran Keuangan).
  - Setujui = aksi baru "Setujui gaji (final)" (pemilik).
  - Bayar = Keuangan › Pembayaran & Pencairan Uang (lihat 6.8 no. 1).

### 6.4 Proses gaji
- **Periode bawaan.** Isian baru "tanggal cut-off absen" (bawaan 25) di pengaturan kalender kerja yang sudah ada.
  - Buat proses gaji mengisi tanggal 26 bulan lalu – 25 bulan ini, dengan label "Gaji November 2026 (26 Okt – 25 Nov)".
  - "Salin bulan lalu" ikut aturan yang sama.
- **Rincian per staf** (halaman, bukan popup):
  - daftar staf: hari hadir, telat, tidak masuk, lembur, bruto, potongan, bersih, tanda "sudah dicek" (HR), tanda "ada hari tanpa catatan";
  - klik staf → `DetailPanel` berisi:
    - (a) rincian berurut gaji pokok → tiap komponen (dengan alasan bila hangus) → tambahan (lembur per hari, koreksi) → bruto → potongan (telat/tidak masuk dengan tanggalnya, BPJS, PPh 21, kasbon) → bersih;
    - (b) linimasa periode: kalender 7 kolom, tiap hari berwarna menurut status dengan menit telat atau jam lembur; klik hari menampilkan jam masuk/pulang, shift, pengajuan, keputusan HR, versi aturan, dan potongan/tambahan hari itu.
- **Rincian harian disimpan di slip** (`harian`), ditulis oleh mesin yang sama. Setiap baris potongan punya daftar tanggal asalnya. Jumlah rincian harian harus sama dengan total slip (diuji).
- **Hari tanpa catatan.** Daftar di proses gaji dengan aksi massal "tandai alpa / hadir (lupa absen) / izin / sakit" lewat endpoint absen yang sudah ada.
  - Ajukan ke Accounting ditolak selama masih ada hari tanpa catatan, bila aturan kelompok "HR wajib memilih".
- **Alur status:**
  - Draf → Diajukan (HR, tanggal 26–28) → Dicek (Accounting) → Final (pemilik; jurnal beban gaji bertanggal akhir periode) → Dibayar (tanggal 1).
  - Setiap langkah bisa dikembalikan ke langkah sebelumnya dengan alasan.
  - Pemisahan tugas yang sudah ada (pembuat ≠ yang memfinalkan) tetap berlaku.
  - Tampil di Pusat Persetujuan dan bisa dibatalkan lewat mekanisme "batalkan persetujuan" yang sudah ada.
- Yang dilihat Accounting mengikuti Q8: total per komponen, per staf gaji bersih + kasbon + nilai transfer, dan peringatan; tanpa rincian komponen per orang.

### 6.5 Aturan cut-off (B8)
- **Kasbon** yang dicairkan setelah `period_to` tidak dipotong pada proses gaji itu; masuk proses berikutnya.
- **Cuti/izin/sakit untuk tanggal yang gajinya sudah final** boleh dicatat. Dampaknya masuk proses gaji berikutnya sebagai baris koreksi (memperluas mekanisme koreksi absen yang sudah ada).
- **Kenaikan gaji tanpa tanggal berlaku** dianggap berlaku mulai awal periode gaji berikutnya (tanggal 26).

### 6.6 Absen impor bisa dikoreksi
- Jalur yang sudah ada dipertahankan dan diuji:
  - impor file mesin: pratinjau → impor, idempoten, status HR tidak ditimpa;
  - koreksi di grid absen HR sebelum final;
  - koreksi lewat pengajuan koreksi sesudah final.
- Grid absen menandai sumber jam ("mesin") dan mencatat siapa yang mengubah. Perubahan HR atas jam mesin tidak ditimpa unggahan ulang (perlu dipastikan, lalu diperbaiki bila belum).

### 6.7 Perbaikan ikut (dari laporan kesesuaian)
- Slip Portal Saya menamai bulan dari tanggal akhir periode.
- Dashboard payroll (slip bulan ini, total setahun) dan laporan ringkasan payroll memakai bulan gaji.
- Rekap absen/lembur HR memakai periode gaji sebagai bawaan dan ikut memuat staf yang keluar di tengah periode.
- Pengingat: "belum ada proses gaji" muncul mulai tanggal 26; "draf lebih dari 3 hari" diganti pengingat sesuai jadwal 26–28 / 29–30 / 1.
- PPh 21: staf yang resign tanggal 26–31 ikut dihitung ulang tahunannya.
- Jurnal potongan kasbon tidak boleh bertanggal sebelum kasbon dicairkan.
- "Hadir bulan ini" di Portal Saya menjadi "Hadir periode gaji ini".

### 6.8 Keputusan perancang (bisa dikoreksi pemilik)
Pertanyaan dari pemeriksaan pembangun, diputuskan dari aturan pemilik dan data server:
1. **Setujui dan Bayar dipisah.**
   - Aksi baru "Setujui gaji (final)" di modul Penggajian; migrasi memberikannya hanya ke peran owner/superadmin.
   - Bayar gaji, BPJS, dan PPh 21 pindah ke centang Keuangan › Pembayaran & Pencairan Uang. Ini sesuai keputusan K25: uang keluar diurus Keuangan.
   - Centang Setujui Penggajian lama milik peran HR tidak lagi bisa memfinalkan atau membayar. Pratinjau migrasi menampilkan peran mana yang berubah sebelum `--apply`.
2. **Aturan versi pertama berlaku untuk semua bulan**, tanpa jalur lama.
   - Di server belum pernah ada proses gaji (0 run, 0 slip), jadi tidak ada gaji final yang terpengaruh.
   - Gaji November dicatat lewat jurnal umum (keputusan B1), bukan lewat proses gaji ERP.
   - Proses gaji ERP pertama: Desember (26 Nov–25 Des).
3. **Terlambat**
   - Ada pilihan cara potong "Tidak dipotong".
   - Versi pertama = keadaan sekarang: telat tidak memotong gaji, bonus kehadiran hangus bila telat lebih dari 0 kali.
   - Tabel kejadian mendapat baris **"Terlambat"** (kolom potong gaji mengikuti pengaturan telat; kolom bonus: hangus bila lebih dari N kali / lebih dari N menit total).
   - Besar potongan telat diisi HR di halaman baru. Pemilik belum memberi angka.
4. **Skema gaji non-bulanan** (mingguan, borongan, per jam — saat ini 0 staf): kolom "potong gaji" tidak berlaku karena upahnya sudah per hasil atau per jam. Kolom uang harian dan bonus tetap berlaku. Halaman aturan menuliskannya.
5. **Keputusan HR per pengajuan menentukan baris tabel yang dipakai.**
   - "Dibayar" → baris "dengan bukti/surat"; "tidak dibayar" → baris "tanpa bukti/surat" untuk jenis yang sama.
   - Ketiga kolom (potong gaji, uang harian, bonus) mengikuti baris itu.
6. **Membatalkan.**
   - "Kembalikan dengan alasan" hanya untuk langkah sebelum final: Diajukan → Draf, Dicek → Diajukan.
   - Sesudah final, satu-satunya jalan tetap pembatalan K34 yang sudah ada (HR mengajukan, Keuangan menyetujui, jurnal dibalik, kasbon dipulihkan). Tidak ada jalur kedua.
7. **Perubahan nominal komponen per staf tanpa tanggal** berlaku mulai awal periode gaji berikutnya (tanggal 26), sama dengan kenaikan gaji pokok.
8. **Koreksi untuk periode yang sudah final** dihitung dengan versi aturan periode itu, bukan versi terbaru.

## 7. Yang diserahkan ke pembangun
- Bentuk koleksi atau dokumen aturan berversi dan indeksnya.
- Rincian endpoint, kecuali yang disebut di atas.
- Pembagian PR. Usulan: (1) mesin + aturan + komponen + centang; (2) proses gaji rincian/linimasa + alur persetujuan + periode; (3) aturan cut-off + perbaikan ikut. Semuanya dari satu branch induk atau berurutan.
- Detail tampilan dalam batas `PANDUAN_UI.md`.
- Rangkaian uji: hermetik untuk mesin (setiap baris tabel kejadian, setiap cara telat, kelompok, versi, jumlah harian = total slip), API, dan frontend.

## 8. Data di server (sesudah deploy, lewat skrip)
1. Pindahkan `late_penalty` dan `attendance_bonus` ke aturan kelompok Umum versi pertama, berlaku untuk semua bulan (lihat 6.8 no. 2).
2. Tanggal cut-off = 25.
3. Centang baru ke peran HR.
4. Penanda bonus kehadiran di komponen "Bonus Kehadiran".
