// Formulir "Atur bulan Marketing" (keputusan pengguna 7 Des 2026) — kalimat aturan dan pilihan bulan berlaku.
import { kalimatTanggalMulai, namaBulanPanjang, pilihanBerlakuMulai } from '../AturBulanMarketing';

describe('atur bulan Marketing', () => {
  it('kalimat tanggal mulai', () => {
    expect(kalimatTanggalMulai(1)).toBe('tanggal 1 sampai akhir bulan (ikut bulan kalender)');
    expect(kalimatTanggalMulai('26')).toBe('tanggal 26 bulan lalu sampai tanggal 25');
  });
  it('pilihan berlaku mulai = 12 bulan sesudah bulan berjalan', () => {
    const p = pilihanBerlakuMulai('2026-12');
    expect(p).toHaveLength(12);
    expect(p[0]).toBe('2027-01');
    expect(p[11]).toBe('2027-12');
    expect(p).not.toContain('2026-12');
  });
  it('nama bulan panjang', () => {
    expect(namaBulanPanjang('2027-01')).toBe('Januari 2027');
  });
});
