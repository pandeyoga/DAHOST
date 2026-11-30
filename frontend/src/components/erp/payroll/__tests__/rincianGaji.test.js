// 30 Nov 2026 (owner): rincian gaji per staf (gaji → tunjangan → lembur → potongan → bersih) + linimasa 26–25.
import { barisRincian, totalRincian, selLinimasa, rincianHari } from '../rincianGaji';

const SLIP = {
  period_from: '2026-10-26', period_to: '2026-11-25',
  earnings: [{ type: 'monthly', label: 'Gaji pokok (bulanan)', amount: 3_000_000 }],
  overtime_amount: 150_000, overtime_hours: 5,
  overtime_entries: [{ date: '2026-11-03', paid_hours: 2 }, { date: '2026-11-04', paid_hours: 3 }],
  allowances: [
    { name: 'Transport', label: 'Transport', amount: 200_000, calc_type: 'fixed' },
    { name: 'Bonus kehadiran', label: 'Bonus kehadiran — hangus: 1 hari izin tanpa bukti', amount: 0,
      forfeited: true, forfeit_reasons: ['1 hari izin tanpa bukti'] },
  ],
  manual_addition: 50_000,
  gross_pay: 3_400_000,
  deductions: [
    { type: 'absence', label: 'Potongan tidak masuk (1 hari: izin/sakit/cuti tidak dibayar 1)', amount: 115_385,
      dates: ['2026-11-12'] },
    { type: 'bpjs_kesehatan', label: 'BPJS Kesehatan (1%)', amount: 30_000 },
  ],
  manual_deduction: 10_000,
  net_pay: 3_244_615,
  harian: [
    { tanggal: '2026-11-03', status: 'hadir', jam_masuk: '07:58', jam_pulang: '18:02', jam_lembur: 2, potong: [] },
    { tanggal: '2026-11-05', status: 'telat', menit_telat: 12, jam_masuk: '08:12', potong: [{ jenis: 'telat', rp: 0 }] },
    { tanggal: '2026-11-12', status: 'izin', baris: 'izin_tanpa_bukti', keputusan_hr: 'tidak dibayar',
      potong: [{ jenis: 'tidak_masuk', rp: 115_385 }], bonus_hangus: true },
    { tanggal: '2026-11-15', status: 'libur', potong: [] },
    { tanggal: '2026-11-17', status: 'tanpa_catatan', potong: [] },
  ],
};

test('rincian berurutan dan menjumlah ke gaji bersih slip', () => {
  const rows = barisRincian(SLIP);
  expect(rows.map(r => r.label)).toEqual([
    'Gaji pokok (bulanan)', 'Lembur (5 jam)', 'Transport', 'Bonus kehadiran', 'Penyesuaian pendapatan',
    'Bruto',
    'Potongan tidak masuk (1 hari: izin/sakit/cuti tidak dibayar 1)', 'BPJS Kesehatan (1%)', 'Potongan penyesuaian',
    'Gaji bersih',
  ]);
  const bonus = rows.find(r => r.label === 'Bonus kehadiran');
  expect(bonus.catatan).toBe('Hangus: 1 hari izin tanpa bukti');
  expect(rows.find(r => r.label.startsWith('Potongan tidak masuk')).tanggal).toEqual(['2026-11-12']);
  const t = totalRincian(rows);
  expect(t).toEqual({ bruto: 3_400_000, potongan: 155_385, bersih: 3_244_615, cocok: true });
});

test('linimasa 26 Okt–25 Nov: 31 sel, mulai Senin, 12 Nov berlabel Izin', () => {
  const { kosongAwal, sel } = selLinimasa(SLIP);
  expect(sel).toHaveLength(31);
  expect(kosongAwal).toBe(0);                       // 26 Okt 2026 = Senin
  const izin = sel.find(s => s.tanggal === '2026-11-12');
  expect(izin.label).toBe('Izin');
  expect(izin.nada).toBe('merah');                  // izin tidak dibayar
  expect(sel.find(s => s.tanggal === '2026-11-05').nada).toBe('telat');
  expect(sel.find(s => s.tanggal === '2026-11-03').nada).toBe('lembur');
  expect(sel.find(s => s.tanggal === '2026-11-17').nada).toBe('kosong');
  expect(sel.find(s => s.tanggal === '2026-11-20').label).toBe('—');   // tanpa rincian harian
});

test('klik hari menampilkan potongan dan keputusan HR', () => {
  const izin = selLinimasa(SLIP).sel.find(s => s.tanggal === '2026-11-12');
  const d = Object.fromEntries(rincianHari(izin).map(r => [r.label, r.nilai]));
  expect(d['Potongan tidak masuk']).toBe('Rp 115.385');
  expect(d['Keputusan HR']).toBe('Tidak dibayar');
  expect(d['Bonus kehadiran']).toBe('Hangus');
  const lembur = selLinimasa(SLIP).sel.find(s => s.tanggal === '2026-11-03');
  expect(Object.fromEntries(rincianHari(lembur).map(r => [r.label, r.nilai]))['Jam masuk – pulang']).toBe('07:58 – 18:02');
});

test('alasan keputusan HR tampil di rincian hari', () => {
  const h = { tanggal: '2026-11-12', status: 'izin', keputusan_hr: 'dibayar', alasan_keputusan: 'Disuruh atasan', potong: [], ada: true, label: 'Izin' };
  const d = Object.fromEntries(rincianHari(h).map(r => [r.label, r.nilai]));
  expect(d['Keputusan HR']).toBe('Dibayar');
  expect(d['Alasan keputusan HR']).toBe('Disuruh atasan');
});

test('peringatan run: per orang untuk HR, per jenis tanpa nama untuk Finance/Accounting', () => {
  // eslint-disable-next-line global-require
  const { teksPeringatan, jumlahPeringatan } = require('../rincianGaji');
  expect(teksPeringatan({ employee_name: 'Ani', message: 'Lembur tanpa tarif' })).toEqual({ siapa: 'Ani', pesan: 'Lembur tanpa tarif' });
  expect(teksPeringatan({ type: 'overtime_rate_zero', jumlah: 3, message: 'Lembur tanpa tarif' }))
    .toEqual({ siapa: '3 staf', pesan: 'Lembur tanpa tarif' });
  expect(jumlahPeringatan([{ employee_name: 'Ani' }, { employee_name: 'Budi' }])).toBe(2);
  expect(jumlahPeringatan([{ jumlah: 3 }, { jumlah: 2 }])).toBe(5);
  expect(jumlahPeringatan(undefined)).toBe(0);
});
