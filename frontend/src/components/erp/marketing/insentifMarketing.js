/**
 * Insentif & bonus Marketing — pembantu layar (keputusan pengguna 7 Des 2026). Rumus ada di server
 * (`backend/core/insentif_marketing/`); di sini hanya label, ringkasan, dan pemeriksaan isian sebelum dikirim
 * (pesan sama dengan `hitung.normalisasi_skema`).
 */
export const LABEL_STATUS_BATCH = {
  belum: { label: 'Belum dihitung', pendek: 'Belum dihitung', tone: 'muted' },
  draf: { label: 'Draf — menunggu persetujuan', pendek: 'Draf', tone: 'warning' },
  disetujui: { label: 'Disetujui', pendek: 'Disetujui', tone: 'success' },
};
export const LABEL_JENIS_BARIS = { toko: 'Toko', kreator: 'Kreator', koreksi: 'Koreksi' };
export const LABEL_PPH = {
  masuk_gaji: 'Masuk PPh 21 gaji bulan dibayar',
  potong_saat_cair: 'Dipotong saat cair',
  luar_erp: 'Di luar ERP (diurus Accounting)',
};
const LABEL_KOMPONEN = { bonus_target: 'Bonus target', persen_omzet: 'Persen omzet', per_pcs: 'Per pcs terjual' };
export const labelKomponen = (kode) => LABEL_KOMPONEN[kode] || kode;

export const rupiah = (n) => `${Number(n || 0) < 0 ? '−' : ''}Rp${Math.abs(Math.round(Number(n || 0))).toLocaleString('id-ID')}`;

/** Baris batch → per penerima: { penerima_id, nama, jenis, total, baris[] }, total terbesar dulu. */
export function ringkasPerPenerima(baris) {
  const peta = new Map();
  for (const b of baris || []) {
    const k = b.penerima_id || '-';
    if (!peta.has(k)) peta.set(k, { penerima_id: k, nama: b.penerima_nama || k, jenis: b.penerima_jenis, total: 0, baris: [] });
    const p = peta.get(k);
    p.total += Number(b.nominal || 0);
    p.baris.push(b);
  }
  return [...peta.values()].sort((a, b) => b.total - a.total);
}

/** Isian skema baru. */
export function skemaKosong(berlakuMulai) {
  return {
    nama: '', aktif: true, berlaku_mulai: berlakuMulai || '', berlaku_sampai: null, toko_ids: [],
    penerima: { cara: 'pic', bagi: [] }, periode_bulan: 1, pph21: 'masuk_gaji', pencairan: {},
    komponen: {
      bonus_target: { aktif: false, dasar: 'omzet', nominal: 0, tingkat: [] },
      persen_omzet: { aktif: false, persen: 0, capaian_min_pct: 0 },
      per_pcs: { aktif: false, rp_per_pcs: 0 },
    },
  };
}

/** Pesan kesalahan isian (sama dengan server) atau null bila boleh dikirim. */
export function periksaSkema(s) {
  if (!String(s?.nama || '').trim()) return 'Nama skema wajib diisi.';
  const k = s.komponen || {};
  if (!(k.bonus_target?.aktif || k.persen_omzet?.aktif || k.per_pcs?.aktif)) {
    return 'Pilih paling sedikit satu dasar insentif: bonus target, persen omzet, atau per pcs.';
  }
  if (k.bonus_target?.aktif) {
    const t = k.bonus_target.tingkat || [];
    if (t.some((x) => !(Number(x.nominal) > 0))) return 'Nominal tiap tingkat bonus harus di atas 0.';
    if (!t.length && !(Number(k.bonus_target.nominal) > 0)) return 'Isi nominal bonus target atau tingkat bonusnya.';
  }
  if (k.persen_omzet?.aktif && !(Number(k.persen_omzet.persen) > 0 && Number(k.persen_omzet.persen) <= 100)) {
    return 'Persen omzet harus di atas 0 dan paling besar 100.';
  }
  if (k.per_pcs?.aktif && !(Number(k.per_pcs.rp_per_pcs) > 0)) return 'Rp per pcs harus di atas 0.';
  if (s.penerima?.cara === 'bagi') {
    const jumlah = (s.penerima.bagi || []).reduce((t, b) => t + Number(b.persen || 0), 0);
    if (Math.abs(jumlah - 100) > 0.001) return 'Jumlah persen pembagian harus 100%.';
  }
  return null;
}

/** Kalimat ringkas komponen aktif sebuah skema. */
export function ringkasSkema(s) {
  const k = s?.komponen || {};
  const out = [];
  if (k.bonus_target?.aktif) {
    const t = k.bonus_target.tingkat || [];
    const dasar = k.bonus_target.dasar === 'pesanan' ? ' (target pesanan)' : '';
    out.push(t.length
      ? `Bonus target bertingkat (${t.map((x) => `${x.capaian_min_pct}% → ${rupiah(x.nominal)}`).join(', ')})${dasar}`
      : `Bonus ${rupiah(k.bonus_target.nominal)} bila target tercapai${dasar}`);
  }
  if (k.persen_omzet?.aktif) {
    const syarat = Number(k.persen_omzet.capaian_min_pct) > 0 ? ` bila capaian ≥ ${k.persen_omzet.capaian_min_pct}%` : '';
    out.push(`${k.persen_omzet.persen}% omzet setelah retur${syarat}`);
  }
  if (k.per_pcs?.aktif) out.push(`${rupiah(k.per_pcs.rp_per_pcs)} per pcs`);
  return out.join(' · ');
}

/** Status penerima di tab Pencairan (sama dengan `core/insentif_marketing/pencairan.LABEL_STATUS`). */
export const LABEL_STATUS_PENERIMA = {
  siap: { label: 'Siap dicairkan', tone: 'success' },
  di_bawah_minimum: { label: 'Di bawah minimum — dibawa', tone: 'muted' },
  minus: { label: 'Minus — dibawa ke bulan berikutnya', tone: 'warning' },
  ditahan: { label: 'Ditahan sampai dilepas', tone: 'warning' },
  belum_jatuh_tempo: { label: 'Belum jatuh tempo', tone: 'muted' },
};

/** Penerima ini boleh dicairkan sekarang? (centang Pencairan diperiksa terpisah di layar) */
export const bolehCair = (p) => p?.status === 'siap';

/** Jumlah baris berstatus ditahan di satu batch. */
export const jumlahDitahan = (batch) => (batch?.baris || []).filter((b) => b.status_cair === 'ditahan').length;

/** Setelan pencairan khusus satu skema (nilai kosong = ikut setelan umum) → kalimat ringkas, '' bila ikut umum. */
export function teksPencairanSkema(p) {
  const x = p || {};
  const out = [];
  if (x.tanggal_cair != null && x.tanggal_cair !== '') out.push(`Cair tanggal ${x.tanggal_cair}`);
  if (x.frekuensi === 'tiap_n_bulan' && x.n_bulan) out.push(`Tiap ${x.n_bulan} bulan`);
  else if (x.frekuensi === 'bulanan') out.push('Tiap bulan');
  if (x.minimum != null && x.minimum !== '') out.push(`minimum ${rupiah(x.minimum)}`);
  if (x.tahan_sampai_dilepas === true) out.push('ditahan sampai dilepas');
  else if (x.tahan_sampai_dilepas === false) out.push('tidak ditahan');
  return out.join(' · ');
}
