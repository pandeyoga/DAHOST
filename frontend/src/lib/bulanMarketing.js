/**
 * Memuat aturan bulan Marketing dari server (`GET /api/marketing/settings/bulan`) ke `lib/waktu.js`.
 * Keputusan pengguna 7 Des 2026: bulan Marketing mulai tanggal 1 dan tanggal mulainya bisa diatur
 * (Target & Anggaran › Atur bulan Marketing). Gagal memuat → tetap bulan kalender (bawaan).
 */
import { apiFetch } from '@/lib/apiFetch';
import { aturVersiBulanMarketing } from '@/lib/waktu';

export const PERISTIWA_BULAN_MARKETING = 'bulan-marketing-diperbarui';

/** Muat + pasang aturan; mengembalikan isi respons (versi, sekarang, riwayat) atau null bila gagal. */
export async function muatBulanMarketing() {
  try {
    const data = await apiFetch('/marketing/settings/bulan', { skipOnUnauthorized: true });
    aturVersiBulanMarketing(data?.versi);
    window.dispatchEvent(new Event(PERISTIWA_BULAN_MARKETING));
    return data;
  } catch {
    return null;
  }
}
