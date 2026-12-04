/**
 * Panel "Contoh hitung" (30 Nov 2026) — berubah langsung saat aturan atau angka contoh diubah, tanpa simpan.
 * Rumus sama dengan backend (lihat aturanKehadiran.js); angka resmi tetap dihitung mesin gaji.
 */
import { useState } from 'react';
import { GlassCard } from '@/components/ui/glass';
import { Input } from '@/components/ui/input';
import { MoneyInput } from '@/components/ui/money-input';
import { Isian } from '@/components/ui/form-popup';
import { BARIS, LABEL_BARIS, LABEL_PENDEK, gajiHarian, potongKejadian, potongTelat, rupiah, upahMenit } from './aturanKehadiran';

function Baris({ label, nilai, potong = false, testId }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-1 text-sm" data-testid={testId}>
      <span className="min-w-0 text-muted-foreground">{label}</span>
      <span className={`shrink-0 whitespace-nowrap tabular-nums ${potong && nilai > 0 ? 'text-[hsl(var(--danger-text))]' : 'text-foreground'}`}>
        {potong && nilai > 0 ? `− ${rupiah(nilai)}` : rupiah(nilai)}
      </span>
    </div>
  );
}

export default function ContohHitungPanel({ aturan, hariKerja }) {
  const [gaji, setGaji] = useState(2700000);
  const [harian, setHarian] = useState(0);
  const [hari, setHari] = useState(hariKerja || 26);
  const [menit, setMenit] = useState(20);
  const gh = gajiHarian(Number(gaji || 0) + Number(harian || 0), hari);
  const perMenit = upahMenit(gh, aturan.jam_kerja_per_hari);
  return (
    <GlassCard className="space-y-3 p-4" data-testid="contoh-hitung">
      <div>
        <p className="text-base font-semibold text-foreground">Contoh hitung</p>
        <p className="text-sm text-muted-foreground">Ubah angka contoh atau aturan di kiri; hasilnya langsung berubah.</p>
      </div>
      <div className="grid grid-cols-2 gap-3">
        <Isian label="Gaji pokok"><MoneyInput value={gaji} onChange={(e) => setGaji(Number(e.target.value || 0))} aria-label="Gaji pokok contoh" /></Isian>
        <Isian label="Komponen ikut gaji harian"><MoneyInput value={harian} onChange={(e) => setHarian(Number(e.target.value || 0))} aria-label="Komponen ikut gaji harian" /></Isian>
        <Isian label="Hari kerja periode"><Input type="number" min="1" value={hari} onChange={(e) => setHari(Number(e.target.value || 0))} aria-label="Hari kerja periode" /></Isian>
        <Isian label="Menit terlambat"><Input type="number" min="0" value={menit} onChange={(e) => setMenit(Number(e.target.value || 0))} aria-label="Menit terlambat" /></Isian>
      </div>
      <div className="divide-y divide-[var(--glass-border)] border-t border-[var(--glass-border)] pt-1">
        <Baris label="Gaji per hari" nilai={gh} testId="contoh-gaji-harian" />
        <Baris label="Upah per menit" nilai={perMenit} />
        <Baris label={`Terlambat ${menit} menit`} nilai={potongTelat(menit, aturan, gh)} potong testId="contoh-telat" />
        {BARIS.map((b) => (
          <Baris key={b} label={LABEL_PENDEK[b] || LABEL_BARIS[b]} nilai={potongKejadian(b, aturan, gh)} potong testId={`contoh-${b}`} />
        ))}
        <Baris label="Hari tanpa catatan absen" nilai={potongKejadian('tanpa_catatan', aturan, gh)} potong />
      </div>
    </GlassCard>
  );
}
