/**
 * Aturan kehadiran & potongan gaji — label dan hitung contoh di layar (30 Nov 2026, keputusan owner).
 * Rumus SAMA dengan backend `core/aturan_kehadiran.py` (contoh hitung harus langsung berubah tanpa simpan);
 * angka resmi tetap dihitung mesin gaji di server.
 */

export const BARIS = ['alpa', 'izin_tanpa_bukti', 'izin_dengan_bukti', 'sakit_tanpa_surat', 'sakit_dengan_surat',
  'cuti_dibayar', 'cuti_tanpa_gaji', 'setengah_hari'];

export const LABEL_BARIS = {
  alpa: 'Alpa (tidak masuk tanpa keterangan)',
  izin_tanpa_bukti: 'Izin tanpa bukti',
  izin_dengan_bukti: 'Izin dengan bukti',
  sakit_tanpa_surat: 'Sakit tanpa surat dokter',
  sakit_dengan_surat: 'Sakit dengan surat dokter',
  cuti_dibayar: 'Cuti dibayar',
  cuti_tanpa_gaji: 'Cuti tanpa gaji',
  setengah_hari: 'Izin setengah hari (tidak dibayar)',
};

/** Label pendek untuk daftar contoh hitung. */
export const LABEL_PENDEK = {
  alpa: 'Alpa', izin_tanpa_bukti: 'Izin tanpa bukti', izin_dengan_bukti: 'Izin dengan bukti',
  sakit_tanpa_surat: 'Sakit tanpa surat', sakit_dengan_surat: 'Sakit dengan surat', cuti_dibayar: 'Cuti dibayar',
  cuti_tanpa_gaji: 'Cuti tanpa gaji', setengah_hari: 'Setengah hari tidak dibayar',
};

export const PILIHAN_POTONG = [['0', 'Tidak'], ['0.5', '½ hari'], ['1', '1 hari'], ['rp', 'Rp tetap']];
export const PILIHAN_TELAT = [
  ['tidak', 'Tidak dipotong'],
  ['prorata_menit', 'Prorata per menit (dari gaji per hari)'],
  ['prorata_blok', 'Prorata dibulatkan per blok menit'],
  ['flat', 'Flat per kejadian'],
  ['bertingkat', 'Bertingkat menurut lama terlambat'],
  ['rp_per_menit', 'Rp tetap per menit'],
];
export const PILIHAN_TINDAKAN = [['rp', 'Rp tetap'], ['prorata', 'Prorata per menit'], ['setengah_hari', '½ hari'],
  ['satu_hari', '1 hari']];

export const rupiah = (v) => `Rp ${Math.round(Number(v || 0)).toLocaleString('id-ID')}`;

export function gajiHarian(dasarBulanan, hariKerja) {
  const n = Number(hariKerja || 0);
  return n > 0 ? Number(dasarBulanan || 0) / n : 0;
}

export function upahMenit(gajiHari, jamKerja) {
  const j = Number(jamKerja || 0);
  return j > 0 ? Number(gajiHari || 0) / (j * 60) : 0;
}

/** Potongan terlambat satu hari; dibatasi satu gaji harian bila gaji harian diketahui. */
export function potongTelat(menit, aturan, gajiHari) {
  const m = Number(menit || 0);
  if (m <= 0) return 0;
  const t = (aturan && aturan.telat) || {};
  const perMenit = upahMenit(gajiHari, (aturan && aturan.jam_kerja_per_hari) || 7);
  let amt = 0;
  if (t.cara === 'rp_per_menit') amt = m * Number(t.rp_per_menit || 0);
  else if (t.cara === 'prorata_menit') amt = m * perMenit;
  else if (t.cara === 'prorata_blok') {
    const blok = Number(t.blok_menit || 60);
    amt = Math.ceil(m / blok) * blok * perMenit;
  } else if (t.cara === 'flat') amt = Number(t.flat || 0);
  else if (t.cara === 'bertingkat') {
    const r = (t.tingkat || []).find((x) => m >= Number(x.dari || 0) && (x.sampai === null || x.sampai === undefined
      || x.sampai === '' || m <= Number(x.sampai)));
    if (r) {
      amt = { rp: Number(r.rp || 0), prorata: m * perMenit, setengah_hari: gajiHari / 2, satu_hari: gajiHari }[r.tindakan] || 0;
    }
  }
  if (gajiHari > 0) amt = Math.min(amt, gajiHari);
  return Math.round(amt);
}

/** Potongan satu hari kejadian menurut baris tabel. */
export function potongKejadian(baris, aturan, gajiHari, setengah = false) {
  if (baris === 'tanpa_catatan') {
    return aturan && aturan.tanpa_catatan === 'anggap_alpa' ? potongKejadian('alpa', aturan, gajiHari, setengah) : 0;
  }
  const r = ((aturan && aturan.kejadian) || {})[baris] || {};
  const faktor = setengah && baris !== 'setengah_hari' ? 0.5 : 1;
  if (r.potong === 'rp') return Math.round(Number(r.rp || 0) * faktor);
  return Math.round(Number(r.potong || 0) * faktor * gajiHari);
}

/** Daftar bulan gaji (mulai bulan berjalan) untuk pilihan "berlaku mulai". */
export function daftarBulanGaji(bulanSekarang, jumlah = 12, hariCutoff = 25) {
  const NAMA = ['Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni', 'Juli', 'Agustus', 'September', 'Oktober',
    'November', 'Desember'];
  const PENDEK = ['Jan', 'Feb', 'Mar', 'Apr', 'Mei', 'Jun', 'Jul', 'Agu', 'Sep', 'Okt', 'Nov', 'Des'];
  let y = Number(String(bulanSekarang).slice(0, 4));
  let m = Number(String(bulanSekarang).slice(5, 7));
  const out = [];
  for (let i = 0; i < jumlah; i += 1) {
    const pm = m === 1 ? 12 : m - 1;
    const kode = `${y}-${String(m).padStart(2, '0')}`;
    out.push({ kode, label: `Gaji ${NAMA[m - 1]} ${y} (${hariCutoff + 1} ${PENDEK[pm - 1]} – ${hariCutoff} ${PENDEK[m - 1]})` });
    m += 1;
    if (m > 12) { m = 1; y += 1; }
  }
  return out;
}

/** Rentang absen bulan gaji 'YYYY-MM' → { dari, sampai } (cut-off 25: 2026-11 → 2026-10-26 … 2026-11-25). */
export function periodeGaji(bulan, hariCutoff = 25) {
  const y = Number(String(bulan).slice(0, 4));
  const m = Number(String(bulan).slice(5, 7));
  const py = m === 1 ? y - 1 : y;
  const pm = m === 1 ? 12 : m - 1;
  const akhirBulan = (yy, mm) => new Date(Date.UTC(yy, mm, 0)).getUTCDate();
  const p2 = (n) => String(n).padStart(2, '0');
  const mulai = Math.min(hariCutoff + 1, akhirBulan(py, pm));
  const akhir = Math.min(hariCutoff, akhirBulan(y, m));
  return { dari: `${py}-${p2(pm)}-${p2(mulai)}`, sampai: `${y}-${p2(m)}-${p2(akhir)}` };
}

/** 'YYYY-MM' bulan gaji → "Gaji Desember 2026"; kosong → "semua periode". */
export function labelBulanGaji(kode) {
  if (!kode) return 'semua periode';
  const NAMA = ['Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni', 'Juli', 'Agustus', 'September', 'Oktober',
    'November', 'Desember'];
  const m = Number(String(kode).slice(5, 7));
  return m >= 1 && m <= 12 ? `gaji ${NAMA[m - 1]} ${String(kode).slice(0, 4)}` : String(kode);
}

/** Keterangan di samping pilihan kelompok: jumlah versi + versi yang berlaku sekarang. */
export function teksVersi(versi = []) {
  if (!versi.length) return '';
  const awal = `${versi.length} versi tersimpan`;
  const kini = versi.find((v) => v.berlaku_sekarang);
  if (!kini) return awal;
  return kini.berlaku_mulai
    ? `${awal} · yang berlaku sekarang mulai ${labelBulanGaji(kini.berlaku_mulai)}`
    : `${awal} · berlaku untuk semua periode`;
}
