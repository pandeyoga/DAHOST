// Insentif & bonus Marketing (keputusan pengguna 7 Des 2026) — pembantu layar: ringkasan per penerima, pemeriksaan
// isian skema (pesan sama dengan server), kalimat ringkas skema.
import {
  LABEL_STATUS_PENERIMA, bolehCair, jumlahDitahan, periksaSkema, ringkasPerPenerima, ringkasSkema, skemaKosong,
  teksPencairanSkema,
} from '../insentifMarketing';

describe('ringkasan per penerima', () => {
  it('menjumlah baris toko + koreksi per orang, terbesar dulu', () => {
    const r = ringkasPerPenerima([
      { id: '1', jenis: 'toko', penerima_id: 'u-a', penerima_nama: 'Staf A', penerima_jenis: 'staf', nominal: 2_100_000 },
      { id: '2', jenis: 'koreksi', penerima_id: 'u-a', penerima_nama: 'Staf A', penerima_jenis: 'staf', nominal: -100_000 },
      { id: '3', jenis: 'kreator', penerima_id: 'k1', penerima_nama: 'Kreator Uji', penerima_jenis: 'kreator', nominal: 10_000 },
    ]);
    expect(r.map((p) => [p.penerima_id, p.total, p.baris.length])).toEqual([['u-a', 2_000_000, 2], ['k1', 10_000, 1]]);
    expect(r[1].jenis).toBe('kreator');
  });
  it('kosong → []', () => { expect(ringkasPerPenerima(undefined)).toEqual([]); });
});

describe('periksa skema', () => {
  const dasar = () => ({ ...skemaKosong('2027-01'), nama: 'Bonus toko' });
  it('skema kosong belum punya dasar insentif', () => {
    expect(periksaSkema(dasar())).toBe('Pilih paling sedikit satu dasar insentif: bonus target, persen omzet, atau per pcs.');
  });
  it('nama wajib', () => {
    const s = dasar(); s.nama = ' '; s.komponen.per_pcs = { aktif: true, rp_per_pcs: 1000 };
    expect(periksaSkema(s)).toBe('Nama skema wajib diisi.');
  });
  it('pembagian harus 100%', () => {
    const s = dasar(); s.komponen.per_pcs = { aktif: true, rp_per_pcs: 1000 };
    s.penerima = { cara: 'bagi', bagi: [{ user_id: 'u1', persen: 60 }, { user_id: 'u2', persen: 30 }] };
    expect(periksaSkema(s)).toBe('Jumlah persen pembagian harus 100%.');
    s.penerima.bagi[1].persen = 40;
    expect(periksaSkema(s)).toBeNull();
  });
  it('tingkat bonus harus bernominal', () => {
    const s = dasar();
    s.komponen.bonus_target = { aktif: true, dasar: 'omzet', nominal: 0, tingkat: [{ capaian_min_pct: 100, nominal: '' }] };
    expect(periksaSkema(s)).toBe('Nominal tiap tingkat bonus harus di atas 0.');
    s.komponen.bonus_target.tingkat = [];
    expect(periksaSkema(s)).toBe('Isi nominal bonus target atau tingkat bonusnya.');
  });
  it('bawaan skema baru', () => {
    const s = skemaKosong('2027-01');
    expect(s.berlaku_mulai).toBe('2027-01');
    expect(s.pph21).toBe('masuk_gaji');
    expect(s.penerima.cara).toBe('pic');
  });
});

describe('ringkas skema', () => {
  it('kalimat komponen aktif', () => {
    const s = skemaKosong('2027-01');
    s.komponen.bonus_target = { aktif: true, dasar: 'omzet', nominal: 0,
      tingkat: [{ capaian_min_pct: 100, nominal: 1_000_000 }, { capaian_min_pct: 120, nominal: 1_500_000 }] };
    s.komponen.persen_omzet = { aktif: true, persen: 1, capaian_min_pct: 0 };
    s.komponen.per_pcs = { aktif: true, rp_per_pcs: 1000 };
    expect(ringkasSkema(s)).toBe('Bonus target bertingkat (100% → Rp1.000.000, 120% → Rp1.500.000) · 1% omzet setelah retur · Rp1.000 per pcs');
  });
});

describe('pencairan', () => {
  it('hanya penerima siap yang bisa dicairkan', () => {
    expect(bolehCair({ status: 'siap', bruto: 1 })).toBe(true);
    ['minus', 'di_bawah_minimum', 'ditahan', 'belum_jatuh_tempo'].forEach((st) => expect(bolehCair({ status: st })).toBe(false));
    expect(bolehCair(null)).toBe(false);
  });
  it('label status penerima lengkap', () => {
    expect(Object.keys(LABEL_STATUS_PENERIMA).sort()).toEqual(['belum_jatuh_tempo', 'di_bawah_minimum', 'ditahan', 'minus', 'siap']);
    expect(LABEL_STATUS_PENERIMA.minus.label).toBe('Minus — dibawa ke bulan berikutnya');
  });
  it('jumlah baris ditahan di batch', () => {
    expect(jumlahDitahan({ baris: [{ status_cair: 'ditahan' }, { status_cair: 'menunggu' }, { status_cair: 'ditahan' }] })).toBe(2);
    expect(jumlahDitahan(null)).toBe(0);
  });
});

describe('pencairan khusus skema', () => {
  it('kosong = ikut setelan umum', () => {
    expect(teksPencairanSkema({})).toBe('');
    expect(teksPencairanSkema({ tanggal_cair: null, minimum: null, tahan_sampai_dilepas: null })).toBe('');
  });
  it('kalimat setelan yang terisi', () => {
    expect(teksPencairanSkema({ tanggal_cair: 10, minimum: 500000, tahan_sampai_dilepas: true }))
      .toBe('Cair tanggal 10 · minimum Rp500.000 · ditahan sampai dilepas');
    expect(teksPencairanSkema({ frekuensi: 'tiap_n_bulan', n_bulan: 3, tahan_sampai_dilepas: false }))
      .toBe('Tiap 3 bulan · tidak ditahan');
  });
});
