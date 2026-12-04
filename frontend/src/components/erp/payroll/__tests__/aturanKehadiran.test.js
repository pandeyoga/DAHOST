import {
  daftarBulanGaji, gajiHarian, periodeGaji, potongKejadian, potongTelat, upahMenit,
} from '../aturanKehadiran';

const BAWAAN = {
  jam_kerja_per_hari: 7,
  telat: { cara: 'tidak', rp_per_menit: 0, flat: 0, blok_menit: 60, tingkat: [] },
  kejadian: {
    alpa: { potong: '1', rp: 0 }, izin_tanpa_bukti: { potong: '1', rp: 0 }, sakit_dengan_surat: { potong: '0', rp: 0 },
    setengah_hari: { potong: '0.5', rp: 0 },
  },
  tanpa_catatan: 'hr_wajib_pilih',
};
const telat = (t) => ({ ...BAWAAN, telat: { ...BAWAAN.telat, ...t } });

describe('aturan kehadiran — sama dengan core/aturan_kehadiran.py', () => {
  it('gaji harian dan upah per menit', () => {
    expect(gajiHarian(2700000, 27)).toBe(100000);
    expect(gajiHarian(2700000, 0)).toBe(0);
    expect(upahMenit(100000, 7)).toBeCloseTo(100000 / 420);
  });

  it('potongan terlambat per cara', () => {
    expect(potongTelat(20, telat({ cara: 'prorata_menit' }), 100000)).toBe(4762);
    expect(potongTelat(20, telat({ cara: 'prorata_blok', blok_menit: 60 }), 100000)).toBe(14286);
    expect(potongTelat(20, telat({ cara: 'rp_per_menit', rp_per_menit: 1000 }), 100000)).toBe(20000);
    expect(potongTelat(20, telat({ cara: 'flat', flat: 500000 }), 100000)).toBe(100000);
    expect(potongTelat(45, telat({ cara: 'tidak' }), 100000)).toBe(0);
    const t = telat({ cara: 'bertingkat', tingkat: [
      { dari: 6, sampai: 15, tindakan: 'rp', rp: 10000 }, { dari: 16, sampai: 60, tindakan: 'prorata', rp: 0 },
      { dari: 61, sampai: null, tindakan: 'setengah_hari', rp: 0 }] });
    expect([potongTelat(10, t, 100000), potongTelat(30, t, 100000), potongTelat(90, t, 100000), potongTelat(3, t, 100000)])
      .toEqual([10000, 7143, 50000, 0]);
  });

  it('potongan kejadian', () => {
    expect(potongKejadian('alpa', BAWAAN, 100000)).toBe(100000);
    expect(potongKejadian('alpa', BAWAAN, 100000, true)).toBe(50000);
    expect(potongKejadian('setengah_hari', BAWAAN, 100000, true)).toBe(50000);
    expect(potongKejadian('sakit_dengan_surat', BAWAAN, 100000)).toBe(0);
    expect(potongKejadian('tanpa_catatan', BAWAAN, 100000)).toBe(0);
    expect(potongKejadian('tanpa_catatan', { ...BAWAAN, tanpa_catatan: 'anggap_alpa' }, 100000)).toBe(100000);
    const rp = { ...BAWAAN, kejadian: { ...BAWAAN.kejadian, izin_tanpa_bukti: { potong: 'rp', rp: 25000 } } };
    expect(potongKejadian('izin_tanpa_bukti', rp, 100000)).toBe(25000);
  });

  it('bulan gaji dan periode 26–25', () => {
    expect(periodeGaji('2026-11')).toEqual({ dari: '2026-10-26', sampai: '2026-11-25' });
    expect(periodeGaji('2027-01')).toEqual({ dari: '2026-12-26', sampai: '2027-01-25' });
    const b = daftarBulanGaji('2026-12', 2);
    expect(b.map((x) => x.kode)).toEqual(['2026-12', '2027-01']);
    expect(b[0].label).toBe('Gaji Desember 2026 (26 Nov – 25 Des)');
  });
});

it('label bulan gaji untuk versi', () => {
  // eslint-disable-next-line global-require
  const { labelBulanGaji } = require('../aturanKehadiran');
  expect(labelBulanGaji(null)).toBe('semua periode');
  expect(labelBulanGaji('2026-12')).toBe('gaji Desember 2026');
});

it('teks versi tersimpan mudah dibaca (tinjauan layar produksi 30 Nov)', () => {
  // eslint-disable-next-line global-require
  const { teksVersi } = require('../aturanKehadiran');
  expect(teksVersi([{ berlaku_mulai: null, berlaku_sekarang: true }]))
    .toBe('1 versi tersimpan · berlaku untuk semua periode');
  expect(teksVersi([{ berlaku_mulai: null }, { berlaku_mulai: '2026-12', berlaku_sekarang: true }]))
    .toBe('2 versi tersimpan · yang berlaku sekarang mulai gaji Desember 2026');
  expect(teksVersi([{ berlaku_mulai: '2027-01' }])).toBe('1 versi tersimpan');
  expect(teksVersi([])).toBe('');
});
