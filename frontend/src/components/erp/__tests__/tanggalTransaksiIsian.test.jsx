// 30 Nov 2026 (owner, opsi B6a): dokumen yang dicatat terlambat punya isian "Tanggal transaksi" yang sama di semua layar.
// Bawaan = hari ini WIB, tidak bisa memilih hari setelah hari ini; bulan yang ditutup ditolak server.
import { act, useState } from 'react';
import { createRoot } from 'react-dom/client';
import TanggalTransaksiIsian, { LABEL_TANGGAL_TRANSAKSI, PETUNJUK_TANGGAL_TRANSAKSI, tanggalAwal } from '../TanggalTransaksiIsian';

jest.mock('../../../lib/waktu', () => ({ todayWIB: () => '2026-11-15' }));

globalThis.IS_REACT_ACT_ENVIRONMENT = true;

let root;
let container;
const q = (id) => document.querySelector(`[data-testid="${id}"]`);
const klik = (el) => act(() => { el.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true })); });
const tunggu = async (fn) => {
  for (let i = 0; i < 50; i += 1) {
    if (fn()) return;
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
  }
  throw new Error('waktu habis');
};

function Induk({ awal, onUbah = () => {} }) {
  const [v, setV] = useState(awal);
  return <TanggalTransaksiIsian value={v} onChange={(x) => { setV(x); onUbah(x); }} testId="tgl-trx" />;
}

beforeEach(() => {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
});
afterEach(() => { act(() => root.unmount()); document.body.innerHTML = ''; });

test('nilai awal: tanggal tersimpan, selain itu hari ini WIB', () => {
  expect(tanggalAwal()).toBe('2026-11-15');
  expect(tanggalAwal('')).toBe('2026-11-15');
  expect(tanggalAwal('2026-11-03')).toBe('2026-11-03');
  expect(tanggalAwal('2026-11-03T00:00:00')).toBe('2026-11-03');
});

test('label, petunjuk, dan tanggal setelah hari ini tidak bisa dipilih', async () => {
  const dipilih = [];
  act(() => root.render(<Induk awal="2026-11-15" onUbah={(x) => dipilih.push(x)} />));
  expect(container.textContent).toContain(LABEL_TANGGAL_TRANSAKSI);
  expect(container.textContent).toContain(PETUNJUK_TANGGAL_TRANSAKSI);
  expect(q('tgl-trx').textContent).toContain('15 Nov 2026');
  expect(q('tgl-trx-kosongkan')).toBeNull();               // wajib: tidak bisa dikosongkan
  klik(q('tgl-trx'));
  await tunggu(() => q('tgl-trx-kalender'));
  expect(q('tgl-trx-hari-2026-11-16').disabled).toBe(true);  // besok (masa depan) dikunci
  expect(q('tgl-trx-hari-2026-11-03').disabled).toBe(false);
  klik(q('tgl-trx-hari-2026-11-03'));                       // nota lama (mundur) boleh
  expect(dipilih).toEqual(['2026-11-03']);
  expect(q('tgl-trx').textContent).toContain('3 Nov 2026');
});
