/**
 * Periode anggaran Marketing (keputusan pemilik 10 Des 2026): rentang tanggal bebas per bulan Marketing, diatur di
 * Marketing › Periode Marketing oleh yang diberi centang, berlaku untuk semua toko. Bulan yang belum diatur memakai
 * 1–7, 8–14, 15–21, 22–akhir bulan; bulan sebelum Desember 2026 tetap minggu Senin–Minggu.
 * Aturannya hanya di server (`backend/core/periode_anggaran.py`); berkas ini hanya memuat dan menyimpan hasilnya.
 */
import { useEffect, useState } from 'react';
import { apiFetch } from '@/lib/apiFetch';

export const PERISTIWA_PERIODE_ANGGARAN = 'periode-anggaran-diperbarui';

let sekitarHariIni = null;   // { ini, sebelum, sesudah } untuk hari ini (dimuat sekali per sesi)
let sedangMemuat = null;

/** Periode hari ini + sebelum/sesudahnya yang sudah dimuat, atau null. */
export const periodeSekitar = () => sekitarHariIni;

/** Pasang dari luar (mis. sesudah setelan disimpan, atau uji). */
export function aturPeriodeSekitar(nilai) {
  sekitarHariIni = nilai && nilai.ini ? nilai : null;
  if (typeof window !== 'undefined') window.dispatchEvent(new Event(PERISTIWA_PERIODE_ANGGARAN));
}

/** Muat periode hari ini dari server. Gagal → tetap null (layar memakai cadangan minggu Senin). */
export function muatPeriodeSekitar() {
  if (!sedangMemuat) {
    sedangMemuat = apiFetch('/marketing/settings/periode/sekitar', { skipOnUnauthorized: true })
      .then((d) => { aturPeriodeSekitar(d); return sekitarHariIni; })
      .catch(() => null)
      .finally(() => { sedangMemuat = null; });
  }
  return sedangMemuat;
}

/** Hook: periode sekitar hari ini (null sampai termuat). */
export function usePeriodeSekitar() {
  const [nilai, setNilai] = useState(sekitarHariIni);
  useEffect(() => {
    const segarkan = () => setNilai(sekitarHariIni);
    window.addEventListener(PERISTIWA_PERIODE_ANGGARAN, segarkan);
    if (!sekitarHariIni) muatPeriodeSekitar();
    return () => window.removeEventListener(PERISTIWA_PERIODE_ANGGARAN, segarkan);
  }, []);
  return nilai;
}

/** Periode satu bulan Marketing 'YYYY-MM' (isi `GET /api/marketing/settings/periode`). */
export const muatPeriodeBulan = (bulan) => apiFetch(`/marketing/settings/periode?bulan=${encodeURIComponent(bulan)}`);

/** Kalimat sumber periode bulan itu untuk staf. */
export function kalimatSumber(isi) {
  if (!isi) return '';
  if (isi.sumber === 'lama') return 'Minggu Senin–Minggu (aturan sebelum Desember 2026, tidak diubah).';
  if (isi.sumber === 'bawaan') return 'Belum diatur: memakai pembagian bawaan 1–7, 8–14, 15–21, dan 22 sampai akhir bulan.';
  const akhir = (isi.riwayat || [])[(isi.riwayat || []).length - 1];
  return akhir ? `Diatur oleh ${akhir.oleh_nama || 'pengguna'}.` : 'Diatur di Periode Marketing.';
}

/** "Minggu ke-2 · 8 Des – 14 Des 2026". */
export const labelPilihan = (p) => (p ? `Minggu ke-${p.ke} · ${p.label}` : '');
