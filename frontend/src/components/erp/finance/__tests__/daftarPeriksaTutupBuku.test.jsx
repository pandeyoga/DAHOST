// 30 Nov 2026 (owner B9a) — Akrual & Tutup Buku › Tutup buku: daftar periksa per CV per bulan (10 pemeriksaan otomatis
// + tanda "laporan + bukti diterima" per divisi); tutup dengan daftar belum lengkap wajib alasan.
// Data di bawah ini contoh buatan, bukan data klien.
import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { apiFetch } from '@/lib/apiFetch';
import { confirmDialog } from '@/components/ui/confirm-dialog';
import DaftarPeriksaPanel, { mintaTutup, ringkasDaftar, teksRiwayat } from '../DaftarPeriksaTutupBuku';
import { periodeBawaan } from '../../RahazaPeriodsModule';

jest.mock('@/lib/apiFetch', () => {
  class ApiError extends Error {
    constructor(status, detail) { super(detail); this.status = status; this.detail = detail; }
  }
  return { apiFetch: jest.fn(), ApiError };
});
jest.mock('@/components/ui/confirm-dialog', () => ({ confirmDialog: jest.fn() }));
jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn(), info: jest.fn() } }));
jest.mock('axios', () => ({ __esModule: true, default: { interceptors: { request: { use: jest.fn(), eject: jest.fn() } } } }));

globalThis.IS_REACT_ACT_ENVIRONMENT = true;
let root;
let container;
const q = (id) => document.querySelector(`[data-testid="${id}"]`);
const tunggu = async (fn) => {
  for (let i = 0; i < 50; i += 1) {
    if (fn()) return;
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
  }
  throw new Error('waktu habis');
};

const DAFTAR = {
  period_code: '2026-10', label: 'Oktober 2026', entity: 'DA', entity_label: 'CV Dewi Aditya', status_periode: 'open',
  target: { serah_divisi: '2026-11-01', tutup: '2026-11-05', serah_lewat: true, tutup_lewat: false },
  items: [
    { no: 1, kode: 'jurnal', judul: 'Semua dokumen masuk jurnal', status: 'belum', jumlah: 2,
      keterangan: '2 dokumen bulan ini belum masuk jurnal: Faktur pemasok 2.',
      tautan: [{ label: 'Belum masuk jurnal', modul: 'fin-journal-hub', tab: 'tertunda' }], petunjuk: null },
    { no: 3, kode: 'bank', judul: 'Rekonsiliasi bank', status: 'kosong', jumlah: null,
      keterangan: 'Rekonsiliasi bank belum pernah dipakai — belum ada data untuk diperiksa.', tautan: [], petunjuk: null },
  ],
  divisi: [
    { kode: 'marketing', label: 'Marketing', diterima: true, catatan: 'Rekap toko', dicatat_oleh_nama: 'Staf Akuntansi',
      dicatat_pada: '2026-11-01T02:00:00Z' },
    { kode: 'hrd', label: 'HRD', status: 'tidak_berlaku', diterima: false, tidak_berlaku: true, beres: true,
      catatan: 'HR di CV Dewi Aditya', dicatat_oleh_nama: 'Staf Akuntansi', dicatat_pada: '2026-11-01T03:00:00Z' },
    { kode: 'kas', label: 'Kas', status: 'belum', diterima: false, beres: false, catatan: '', dicatat_oleh_nama: '',
      dicatat_pada: null },
  ],
  ringkas: { periksa_total: 10, periksa_beres: 1, periksa_belum: 1, periksa_kosong: 8, divisi_total: 6, divisi_diterima: 1,
    divisi_tidak_berlaku: 1, divisi_beres: 2 },
  lengkap: false, kurang: ['Semua dokumen masuk jurnal', 'Bukti divisi Kas'],
  riwayat: [{ aksi: 'tutup', pada: '2026-11-03T03:00:00Z', oleh_nama: 'Staf Akuntansi', lengkap: false,
    belum: ['Bukti divisi Kas'], alasan: 'Bukti Kas menyusul' },
  { aksi: 'buka', pada: '2026-11-04T03:00:00Z', oleh_nama: 'Pemilik' }],
};

beforeEach(() => {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  apiFetch.mockReset();
  confirmDialog.mockReset();
  sessionStorage.clear();
});
afterEach(() => { act(() => root.unmount()); document.body.innerHTML = ''; });

test('ringkasan dan riwayat terbaca kalimat staf', () => {
  expect(ringkasDaftar(DAFTAR)).toBe('1 dari 10 pemeriksaan beres · 8 tidak ada data · 2 dari 6 divisi beres (1 diterima, 1 tidak berlaku)');
  const t = teksRiwayat(DAFTAR.riwayat[0]);
  expect(t).toContain('Ditutup');
  expect(t).toContain('daftar periksa belum lengkap (Bukti divisi Kas). Alasan: Bukti Kas menyusul');
  expect(teksRiwayat(DAFTAR.riwayat[1])).toContain('Dibuka lagi');
  expect(teksRiwayat({ aksi: 'tutup', lengkap: true, oleh_nama: 'A', pada: '2026-11-03T03:00:00Z' })).toContain('daftar periksa lengkap');
});

test('periode bawaan = bulan terakhir yang sudah berakhir dan masih terbuka', () => {
  const p = [{ period_code: '2026-09', status: 'closed' }, { period_code: '2026-10', status: 'open' },
    { period_code: '2026-11', status: 'open' }, { period_code: '2026-12', status: 'open' }];
  expect(periodeBawaan(p, '2026-11')).toBe('2026-10');
  expect(periodeBawaan(p.map((x) => ({ ...x, status: x.period_code < '2026-11' ? 'closed' : 'open' })), '2026-11')).toBe('2026-10');
  expect(periodeBawaan([{ period_code: '2027-01', status: 'open' }], '2026-11')).toBe('');
});

test('tutup: lengkap = konfirmasi biasa, belum lengkap = wajib alasan', async () => {
  apiFetch.mockResolvedValueOnce({ ...DAFTAR, lengkap: true, kurang: [] });
  confirmDialog.mockResolvedValueOnce(true);
  await expect(mintaTutup('2026-10')).resolves.toEqual({});
  expect(confirmDialog.mock.calls[0][0].input).toBeUndefined();

  apiFetch.mockResolvedValueOnce(DAFTAR);
  confirmDialog.mockResolvedValueOnce('Bukti Kas menyusul');
  await expect(mintaTutup('2026-10')).resolves.toEqual({ alasan: 'Bukti Kas menyusul' });
  const opsi = confirmDialog.mock.calls[1][0];
  expect(opsi.input.minLength).toBe(5);
  expect(opsi.body).toContain('Bukti divisi Kas');

  apiFetch.mockResolvedValueOnce(DAFTAR);
  confirmDialog.mockResolvedValueOnce(false);
  await expect(mintaTutup('2026-10')).resolves.toBeNull();
});

test('panel menampilkan pemeriksaan, tanda divisi, riwayat; Catat diterima menyimpan tanda', async () => {
  apiFetch.mockImplementation(async (url, opts) => (opts?.method === 'PUT' ? { ok: true } : DAFTAR));
  const onNavigate = jest.fn();
  await act(async () => { root.render(<DaftarPeriksaPanel periodCode="2026-10" onNavigate={onNavigate} />); });
  await tunggu(() => q('dp-pemeriksaan'));
  expect(apiFetch).toHaveBeenCalledWith('/rahaza/periods/2026-10/daftar-periksa');
  expect(q('daftar-periksa').textContent).toContain('Daftar periksa Oktober 2026 · CV Dewi Aditya');
  expect(q('dp-status').textContent).toBe('Belum lengkap');
  expect(q('dp-hasil-jurnal').textContent).toBe('Belum beres');
  expect(q('dp-hasil-bank').textContent).toBe('Tidak ada data');
  expect(q('dp-terlambat').textContent).toContain('4 divisi belum menyerahkan');
  // HP: baris menjadi kartu (TabelData) — tanpa geser samping
  expect(q('dp-pemeriksaan-kartu')).not.toBeNull();
  expect(q('dp-divisi-kartu')).not.toBeNull();
  expect(q('dp-divisi').textContent).toContain('Tidak berlaku');
  expect(q('dp-riwayat').textContent).toContain('Alasan: Bukti Kas menyusul');

  const tautan = [...q('dp-pemeriksaan').querySelectorAll('button')].find((b) => b.textContent.includes('Belum masuk jurnal'));
  await act(async () => { tautan.click(); });
  expect(onNavigate).toHaveBeenCalledWith('fin-journal-hub');
  expect(sessionStorage.getItem('hub_tab_fin-journal-hub')).toBe('tertunda');

  expect(q('dp-batal-marketing')).not.toBeNull();
  expect(q('dp-batal-hrd')).not.toBeNull();
  expect(q('dp-tb-marketing')).toBeNull();
  await act(async () => { q('dp-catat-kas').click(); });
  await tunggu(() => q('dp-catatan'));
  const isian = q('dp-catatan');
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
    setter.call(isian, 'Rekap kas harian + nota');
    isian.dispatchEvent(new Event('input', { bubbles: true }));
  });
  await act(async () => { q('dp-tanda-popup-simpan').click(); });
  await tunggu(() => apiFetch.mock.calls.some(([, o]) => o?.method === 'PUT'));
  const [url, opts] = apiFetch.mock.calls.find(([, o]) => o?.method === 'PUT');
  expect(url).toBe('/rahaza/periods/2026-10/daftar-periksa/divisi/kas');
  expect(opts.body).toEqual({ status: 'diterima', catatan: 'Rekap kas harian + nota' });
});

test('Tidak berlaku dicatat dengan status ketiga', async () => {
  apiFetch.mockImplementation(async (url, opts) => (opts?.method === 'PUT' ? { ok: true } : DAFTAR));
  await act(async () => { root.render(<DaftarPeriksaPanel periodCode="2026-10" />); });
  await tunggu(() => q('dp-tb-kas'));
  await act(async () => { q('dp-tb-kas').click(); });
  await tunggu(() => q('dp-tanda-popup'));
  expect(q('dp-tanda-popup').textContent).toContain('Kas tidak berlaku bulan ini');
  await act(async () => { q('dp-tanda-popup-simpan').click(); });
  await tunggu(() => apiFetch.mock.calls.some(([, o]) => o?.method === 'PUT'));
  const [url, opts] = apiFetch.mock.calls.find(([, o]) => o?.method === 'PUT');
  expect(url).toBe('/rahaza/periods/2026-10/daftar-periksa/divisi/kas');
  expect(opts.body).toEqual({ status: 'tidak_berlaku', catatan: '' });
});
