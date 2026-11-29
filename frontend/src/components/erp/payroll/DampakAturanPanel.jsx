/**
 * Dampak aturan draf ke gaji periode berjalan (30 Nov 2026) — panel di halaman (bukan popup), sebelum disimpan.
 * Data dari POST /api/rahaza/payroll-attendance-rules/{kelompok}/impact-preview (dihitung mesin gaji, tanpa menulis).
 */
import { X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import TabelData from '@/components/ui/tabel-data';
import { DetailPanel } from '../layout/PageLayout';
import { EmptyState, StatTile } from '../moduleAtoms';
import { rupiah } from './aturanKehadiran';

const selisihTeks = (v) => (v === 0 ? 'Sama' : `${v > 0 ? '+' : '−'} ${rupiah(Math.abs(v))}`);

export default function DampakAturanPanel({ data, labelPeriode, onClose }) {
  const staf = data?.staf || [];
  return (
    // Tinjauan 30 Nov: tanpa `onClose` DetailPanel tampil DI HALAMAN (dengan onClose ia menjadi popup) — tombol tutup
    // diletakkan di `actions` (AGENTS.md aturan 2: tabel/detail dibuka di halaman).
    <DetailPanel title="Dampak ke gaji periode berjalan" testId="dampak-aturan"
      actions={onClose && (
        <Button variant="outline" size="icon" onClick={onClose} title="Tutup dampak" aria-label="Tutup dampak"
          data-testid="dampak-aturan-tutup"><X /></Button>)}
      description={`${labelPeriode} · dihitung dari absensi yang sudah tercatat; belum disimpan.`}>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <StatTile label="Total bersih sekarang" value={rupiah(data?.total_sekarang)} />
        <StatTile label="Total bersih dengan aturan ini" value={rupiah(data?.total_baru)} />
        <StatTile label="Selisih" value={selisihTeks(data?.total_selisih || 0)}
          accent={(data?.total_selisih || 0) < 0 ? 'danger' : 'default'} />
      </div>
      <TabelData baris={staf} kunci={(r) => r.employee_id} testId="dampak-staf"
        kolom={[
          { kunci: 'nama', label: 'Staf', hp: 'judul', isi: (r) => (
            <div className="min-w-0"><p className="font-medium">{r.nama}</p><p className="text-xs text-muted-foreground">{r.kode}</p></div>) },
          { kunci: 'sekarang', label: 'Bersih sekarang', rata: 'kanan', isi: (r) => <span className="tabular-nums">{rupiah(r.bersih_sekarang)}</span> },
          { kunci: 'baru', label: 'Bersih dengan aturan ini', rata: 'kanan', isi: (r) => <span className="tabular-nums">{rupiah(r.bersih_baru)}</span> },
          { kunci: 'selisih', label: 'Selisih', rata: 'kanan', isi: (r) => (
            <span className={`tabular-nums ${r.selisih < 0 ? 'text-[hsl(var(--danger-text))]' : ''}`}>{selisihTeks(r.selisih)}</span>) },
        ]}
        kosong={<EmptyState title="Belum ada staf di kelompok ini" description="Atur kelompok aturan staf di Profil gaji." />} />
    </DetailPanel>
  );
}
