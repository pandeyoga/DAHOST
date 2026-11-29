/**
 * Linimasa periode gaji satu staf (owner 30 Nov 2026; hanya HR — staf tidak melihatnya): kalender Senin–Minggu dari
 * awal sampai akhir periode (mis. 26 Okt – 25 Nov). Warna menurut status hari; klik satu hari untuk jam masuk/pulang,
 * shift, pengajuan, keputusan HR, dan potongan hari itu.
 */
import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { formatTanggalID } from '@/components/ui/date-picker';
import { BarisDetail } from '@/components/ui/detail-popup';
import { cn } from '@/lib/utils';
import { NADA, rincianHari, selLinimasa } from './rincianGaji';

const HARI = ['Sen', 'Sel', 'Rab', 'Kam', 'Jum', 'Sab', 'Min'];
// Warna hanya token (PANDUAN_UI): hadir = muted, telat = warning, lembur = success, dibayar = primary,
// alpa/tidak dibayar = destructive, tanpa catatan = garis putus, libur = tanpa latar.
const KELAS = {
  hadir: 'border-transparent bg-muted',
  telat: 'border-transparent bg-[hsl(var(--warning)/0.18)]',
  lembur: 'border-transparent bg-[hsl(var(--success)/0.18)]',
  biru: 'border-transparent bg-[hsl(var(--primary)/0.14)]',
  merah: 'border-transparent bg-[hsl(var(--destructive)/0.16)]',
  kosong: 'border-dashed border-[hsl(var(--warning))] bg-transparent',
  libur: 'border-transparent bg-transparent text-muted-foreground',
};
const ribu = (rp) => `${Math.round(Number(rp || 0) / 1000).toLocaleString('id-ID')} rb`;

export default function LinimasaGaji({ slip, testId = 'linimasa-gaji' }) {
  const { kosongAwal, sel } = selLinimasa(slip);
  const [pilih, setPilih] = useState(null);
  const hari = sel.find((s) => s.tanggal === pilih);
  if (!sel.length) return null;
  return (
    <div className="min-w-0 space-y-2" data-testid={testId}>
      <p className="text-sm font-medium text-foreground">
        Linimasa {formatTanggalID(slip.period_from)} – {formatTanggalID(slip.period_to)}
      </p>
      {!(slip.harian || []).length && (
        <p className="text-xs text-muted-foreground">Slip ini dihitung sebelum ada rincian harian — hitung ulang untuk melihat linimasanya.</p>
      )}
      <div className="grid grid-cols-7 gap-1" role="grid" aria-label="Linimasa periode gaji">
        {HARI.map((h) => <span key={h} className="text-center text-xs text-muted-foreground">{h}</span>)}
        {Array.from({ length: kosongAwal }).map((_, i) => <span key={`kosong-${i}`} aria-hidden="true" />)}
        {sel.map((s) => (
          <Button key={s.tanggal} type="button" variant="outline" size="sm" aria-pressed={pilih === s.tanggal}
            onClick={() => setPilih((p) => (p === s.tanggal ? null : s.tanggal))}
            title={`${formatTanggalID(s.tanggal)} · ${s.label}`} data-testid={`${testId}-${s.tanggal}`}
            className={cn('h-auto min-h-[3.25rem] min-w-0 flex-col items-start justify-start gap-0 px-1.5 py-1 text-left font-normal',
              KELAS[s.nada], pilih === s.tanggal && 'ring-2 ring-[hsl(var(--primary))]')}>
            <span className="text-xs font-semibold">{s.tgl}</span>
            <span className="w-full truncate text-xs leading-tight">{s.ada && s.nada !== 'libur' ? s.pendek : ''}</span>
            {s.menit_telat > 0 && <span className="text-xs leading-tight">{s.menit_telat} mnt</span>}
            {Number(s.jam_lembur || 0) > 0 && <span className="text-xs leading-tight">+{s.jam_lembur} jam</span>}
            {s.potongRp > 0 && <span className="text-xs leading-tight text-[hsl(var(--danger-text))]">−{ribu(s.potongRp)}</span>}
          </Button>
        ))}
      </div>
      <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground" data-testid={`${testId}-legenda`}>
        {NADA.map(([k, l]) => (
          <span key={k} className="inline-flex items-center gap-1">
            <span className={cn('inline-block h-3 w-3 rounded-sm border', KELAS[k])} aria-hidden="true" />{l}
          </span>
        ))}
      </div>
      {hari && (
        <dl className="divide-y divide-[var(--glass-border)]" data-testid={`${testId}-hari`}>
          <BarisDetail label="Tanggal">{formatTanggalID(hari.tanggal)}</BarisDetail>
          {rincianHari(hari).map((r) => <BarisDetail key={r.label} label={r.label}>{r.nilai}</BarisDetail>)}
        </dl>
      )}
    </div>
  );
}
