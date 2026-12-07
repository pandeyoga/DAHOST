// Bulan Marketing berversi (keputusan pengguna 7 Des 2026: periode Marketing mulai tanggal 1, tanggal bisa diatur di
// pengaturan). Rumus sama dengan backend `core/bulan_marketing.py`.
import {
  aturVersiBulanMarketing, versiBulanMarketing, akhirBulanMarketing, bulanMarketingDari, bulanMarketingWIB,
  rentangBulanMarketing, labelRentangBulanMarketing,
} from '../waktu';

const BAWAAN = [{ berlaku_mulai: '2000-01', hari_mulai: 1 }];
afterEach(() => aturVersiBulanMarketing(BAWAAN));

describe('bulan Marketing bawaan = bulan kalender', () => {
  it('rentang, nama bulan, dan label', () => {
    expect(versiBulanMarketing()).toEqual(BAWAAN);
    expect(rentangBulanMarketing('2026-11')).toEqual({ dari: '2026-11-01', sampai: '2026-11-30' });
    expect(rentangBulanMarketing('2026-02')).toEqual({ dari: '2026-02-01', sampai: '2026-02-28' });
    expect(akhirBulanMarketing('2026-12')).toBe('2026-12-31');
    expect(bulanMarketingDari('2026-11-27')).toBe('2026-11');
    expect(labelRentangBulanMarketing(2026, 12)).toBe('1 Des – 31 Des 2026');
    expect(bulanMarketingWIB(new Date('2026-11-30T16:30:00Z'))).toBe('2026-11');   // 30 Nov 23.30 WIB
  });
});

describe('aturan lama 26–25 dan transisi', () => {
  it('tanggal mulai 26', () => {
    aturVersiBulanMarketing([{ berlaku_mulai: '2000-01', hari_mulai: 26 }]);
    expect(rentangBulanMarketing('2026-11')).toEqual({ dari: '2026-10-26', sampai: '2026-11-25' });
    expect(bulanMarketingDari('2026-11-26')).toBe('2026-12');
    expect(labelRentangBulanMarketing(2027, 1)).toBe('26 Des 2026 – 25 Jan 2027');
  });
  it('26 → 1 mulai Desember 2026: tidak ada tanggal hilang', () => {
    aturVersiBulanMarketing([{ berlaku_mulai: '2000-01', hari_mulai: 26 }, { berlaku_mulai: '2026-12', hari_mulai: 1 }]);
    expect(rentangBulanMarketing('2026-11')).toEqual({ dari: '2026-10-26', sampai: '2026-11-25' });
    expect(rentangBulanMarketing('2026-12')).toEqual({ dari: '2026-11-26', sampai: '2026-12-31' });
    expect(bulanMarketingDari('2026-11-27')).toBe('2026-12');
    expect(rentangBulanMarketing('2027-01')).toEqual({ dari: '2027-01-01', sampai: '2027-01-31' });
  });
  it('tanggal mulai 5: dinamai bulan tempat periodenya berakhir', () => {
    aturVersiBulanMarketing([{ berlaku_mulai: '2000-01', hari_mulai: 5 }]);
    expect(rentangBulanMarketing('2026-12')).toEqual({ dari: '2026-11-05', sampai: '2026-12-04' });
  });
  it('versi rusak diabaikan → tetap bulan kalender', () => {
    aturVersiBulanMarketing([{ berlaku_mulai: 'x', hari_mulai: 40 }]);
    expect(versiBulanMarketing()).toEqual(BAWAAN);
  });
});
