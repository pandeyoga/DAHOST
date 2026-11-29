// 30 Nov 2026 (owner): cut-off absen tgl 26 s/d 25 — gaji November = absen 26 Okt–25 Nov.
import { labelPeriodeGaji, periodeGajiTerakhirWIB } from '../waktu';

const wib = (iso, jam = '10:00') => new Date(`${iso}T${jam}:00+07:00`);

test('periode gaji terakhir yang sudah berakhir', () => {
  expect(periodeGajiTerakhirWIB(wib('2026-11-30'))).toEqual({ from: '2026-10-26', to: '2026-11-25', bulan: '2026-11' });
  expect(periodeGajiTerakhirWIB(wib('2026-12-10'))).toEqual({ from: '2026-10-26', to: '2026-11-25', bulan: '2026-11' });
  expect(periodeGajiTerakhirWIB(wib('2026-12-26'))).toEqual({ from: '2026-11-26', to: '2026-12-25', bulan: '2026-12' });
  expect(periodeGajiTerakhirWIB(wib('2027-01-05'))).toEqual({ from: '2026-11-26', to: '2026-12-25', bulan: '2026-12' });
  // 00:30 WIB tgl 26 sudah tanggal 26 di WIB (bukan 25 di UTC)
  expect(periodeGajiTerakhirWIB(wib('2026-11-26', '00:30')).bulan).toBe('2026-11');
  expect(periodeGajiTerakhirWIB(wib('2026-11-30'), 20)).toEqual({ from: '2026-10-21', to: '2026-11-20', bulan: '2026-11' });
});

test('label bulan gaji', () => {
  expect(labelPeriodeGaji('2026-10-26', '2026-11-25')).toBe('Gaji November 2026 (26 Okt – 25 Nov)');
  expect(labelPeriodeGaji('2026-12-26', '2027-01-25')).toBe('Gaji Januari 2027 (26 Des – 25 Jan)');
  expect(labelPeriodeGaji('', '')).toBe('');
});

test('periode gaji berjalan (memuat hari ini) untuk rekap absen', () => {
  const { periodeGajiBerjalanWIB } = require('../waktu');
  expect(periodeGajiBerjalanWIB(wib('2026-11-20'))).toEqual({ from: '2026-10-26', to: '2026-11-25', bulan: '2026-11' });
  expect(periodeGajiBerjalanWIB(wib('2026-11-26'))).toEqual({ from: '2026-11-26', to: '2026-12-25', bulan: '2026-12' });
  expect(periodeGajiBerjalanWIB(wib('2026-12-30'))).toEqual({ from: '2026-12-26', to: '2027-01-25', bulan: '2027-01' });
});
