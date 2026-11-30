/**
 * Rincian gaji per staf + linimasa periode (keputusan owner 30 Nov 2026) — fungsi murni, tanpa React.
 *
 * Sumber: field slip yang ditulis mesin gaji (`routes/rahaza_payroll_shared._compute_payslip_for_employee`):
 * earnings, overtime_amount/overtime_entries, allowances (forfeited + forfeit_reasons), manual_addition, gross_pay,
 * deductions (dates), manual_deduction, net_pay, dan `harian` (satu baris per tanggal: status, jam, potong).
 */
import { rupiah } from './aturanKehadiran';

const angka = (v) => Math.round(Number(v || 0));
const jam = (v) => `${Number(v || 0).toLocaleString('id-ID', { maximumFractionDigits: 2 })} jam`;

/** Baris rincian berurutan: gaji pokok → komponen → lembur → penyesuaian → Bruto → potongan → Gaji bersih. */
export function barisRincian(slip = {}) {
  const out = [];
  (slip.earnings || []).forEach((e, i) => {
    out.push({ kunci: `e${i}`, kelompok: 'pendapatan', label: e.label || 'Upah', rp: angka(e.amount),
      catatan: e.prorated ? `prorata ${e.work_days} dari ${e.work_days_period} hari kerja` : '' });
  });
  if (angka(slip.overtime_amount)) {
    out.push({ kunci: 'lembur', kelompok: 'pendapatan', label: `Lembur (${jam(slip.overtime_hours)})`,
      rp: angka(slip.overtime_amount), catatan: '',
      tanggal: (slip.overtime_entries || []).filter(o => Number(o.paid_hours || 0) > 0).map(o => o.date) });
  }
  (slip.allowances || []).forEach((a, i) => {
    out.push({ kunci: `a${i}`, kelompok: 'pendapatan', label: a.name || a.label || 'Tunjangan', rp: angka(a.amount),
      catatan: a.forfeited ? `Hangus: ${(a.forfeit_reasons || []).join(', ')}` : (a.warning || '') });
  });
  if (angka(slip.manual_addition)) {
    out.push({ kunci: 'tambah', kelompok: 'pendapatan', label: 'Penyesuaian pendapatan', rp: angka(slip.manual_addition),
      catatan: slip.adjustment_notes || '' });
  }
  out.push({ kunci: 'bruto', kelompok: 'jumlah', label: 'Bruto', rp: angka(slip.gross_pay) });
  (slip.deductions || []).forEach((d, i) => {
    out.push({ kunci: `d${i}`, kelompok: 'potongan', label: d.label || 'Potongan', rp: angka(d.amount),
      catatan: d.adjusted ? 'dikurangi HR' : '', tanggal: d.dates || [] });
  });
  if (angka(slip.manual_deduction)) {
    out.push({ kunci: 'kurang', kelompok: 'potongan', label: 'Potongan penyesuaian', rp: angka(slip.manual_deduction),
      catatan: slip.adjustment_notes || '' });
  }
  out.push({ kunci: 'bersih', kelompok: 'jumlah', label: 'Gaji bersih', rp: angka(slip.net_pay) });
  return out;
}

/** Jumlah dari baris rincian; `cocok` = pendapatan − potongan sama dengan gaji bersih slip. */
export function totalRincian(baris) {
  const jumlah = (k) => baris.filter(b => b.kelompok === k).reduce((s, b) => s + b.rp, 0);
  const bruto = jumlah('pendapatan');
  const potongan = jumlah('potongan');
  const bersih = bruto - potongan;
  const slipBersih = (baris.find(b => b.kunci === 'bersih') || {}).rp;
  return { bruto, potongan, bersih, cocok: slipBersih === undefined || slipBersih === bersih };
}

export const LABEL_STATUS_HARI = {
  hadir: 'Hadir', telat: 'Telat', alpa: 'Alpa', izin: 'Izin', sakit: 'Sakit', cuti: 'Cuti',
  tanpa_catatan: 'Tanpa catatan', libur: 'Libur', tidak_bekerja: 'Tidak bekerja',
};
export const LABEL_POTONG = { telat: 'Potongan terlambat', pulang_cepat: 'Potongan pulang cepat', tidak_masuk: 'Potongan tidak masuk' };
/** Keterangan warna (urutan legenda). */
export const NADA = [
  ['hadir', 'Hadir'], ['telat', 'Telat'], ['lembur', 'Lembur'], ['biru', 'Izin/sakit/cuti dibayar'],
  ['merah', 'Alpa / tidak dibayar'], ['kosong', 'Tanpa catatan'], ['libur', 'Libur'],
];

const potongRp = (h) => (h.potong || []).reduce((s, p) => s + angka(p.rp), 0);

/** Nada warna satu hari (token warna dipetakan di komponen). */
export function nadaHari(h) {
  if (!h || !h.status) return 'libur';
  const s = h.status;
  if (s === 'alpa') return 'merah';
  if (s === 'izin' || s === 'sakit' || s === 'cuti') {
    return h.keputusan_hr === 'tidak dibayar' || (h.potong || []).some(p => p.jenis === 'tidak_masuk' && angka(p.rp)) ? 'merah' : 'biru';
  }
  if (s === 'telat') return 'telat';
  if (s === 'tanpa_catatan') return 'kosong';
  if (s === 'libur' || s === 'tidak_bekerja') return 'libur';
  return Number(h.jam_lembur || 0) > 0 ? 'lembur' : 'hadir';
}

const tgl = (iso) => new Date(`${iso}T00:00:00Z`);
const isoDari = (d) => d.toISOString().slice(0, 10);

/** Sel kalender 7 kolom (Senin–Minggu) dari period_from s/d period_to; `kosongAwal` = sel kosong sebelum hari pertama. */
export function selLinimasa(slip = {}) {
  const { period_from: dari, period_to: sampai } = slip;
  if (!dari || !sampai) return { kosongAwal: 0, sel: [] };
  const per = Object.fromEntries((slip.harian || []).map(h => [h.tanggal, h]));
  const sel = [];
  for (let d = tgl(dari); d <= tgl(sampai); d = new Date(d.getTime() + 86_400_000)) {
    const iso = isoDari(d);
    const h = per[iso];
    sel.push({
      ...(h || {}), tanggal: iso, tgl: d.getUTCDate(),
      label: h ? (LABEL_STATUS_HARI[h.status] || h.status || '—') : '—',
      // label sel kalender (sempit): "Tanpa catatan" disingkat; panel hari tetap memakai label lengkap
      pendek: h ? (h.status === 'tanpa_catatan' ? 'Kosong' : (LABEL_STATUS_HARI[h.status] || h.status || '')) : '',
      nada: h ? nadaHari(h) : 'libur', potongRp: h ? potongRp(h) : 0, ada: Boolean(h),
    });
  }
  return { kosongAwal: (tgl(dari).getUTCDay() + 6) % 7, sel };
}

/** Isi panel satu hari: jam, shift, menit telat, lembur, pengajuan & keputusan HR, potongan per jenis. */
export function rincianHari(h = {}) {
  if (!h.ada && !h.status) return [{ label: 'Rincian', nilai: 'Tidak ada rincian harian untuk tanggal ini.' }];
  const out = [{ label: 'Status', nilai: h.label || LABEL_STATUS_HARI[h.status] || h.status }];
  if (h.setengah) out.push({ label: 'Lama', nilai: 'Setengah hari' });
  if (h.jam_masuk || h.jam_pulang) out.push({ label: 'Jam masuk – pulang', nilai: `${h.jam_masuk || '—'} – ${h.jam_pulang || '—'}` });
  if (h.shift) out.push({ label: 'Shift', nilai: h.shift });
  if (h.menit_telat) out.push({ label: 'Terlambat', nilai: `${h.menit_telat} menit` });
  if (h.menit_pulang_cepat) out.push({ label: 'Pulang cepat', nilai: `${h.menit_pulang_cepat} menit` });
  if (Number(h.jam_lembur || 0) > 0) out.push({ label: 'Lembur dibayar', nilai: jam(h.jam_lembur) });
  if (h.pengajuan_id) out.push({ label: 'Pengajuan', nilai: 'Ada (cuti/izin/sakit)' });
  if (h.keputusan_hr) out.push({ label: 'Keputusan HR', nilai: h.keputusan_hr === 'dibayar' ? 'Dibayar' : 'Tidak dibayar' });
  if (h.alasan_keputusan) out.push({ label: 'Alasan keputusan HR', nilai: h.alasan_keputusan });
  (h.potong || []).filter(p => angka(p.rp)).forEach(p => out.push({ label: LABEL_POTONG[p.jenis] || 'Potongan', nilai: rupiah(p.rp) }));
  if (h.bonus_hangus) out.push({ label: 'Bonus kehadiran', nilai: 'Hangus' });
  if (h.status === 'tanpa_catatan') out.push({ label: 'Perlu tindakan', nilai: 'HR memilih statusnya (alpa, hadir, izin, sakit)' });
  return out;
}

/** Peringatan run (30 Nov 2026): HR penggajian menerima satu baris per staf; Finance/Accounting menerima per jenis
 *  dengan jumlah staf tanpa nama (hanya total). */
export function teksPeringatan(w = {}) {
  return { siapa: w.employee_name || `${Number(w.jumlah || 0)} staf`, pesan: w.message || '' };
}

export function jumlahPeringatan(daftar) {
  return (daftar || []).reduce((n, w) => n + (w.employee_name || w.jumlah == null ? 1 : Number(w.jumlah || 0)), 0);
}
