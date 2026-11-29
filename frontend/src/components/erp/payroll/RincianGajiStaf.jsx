/**
 * Rincian gaji satu staf (owner 30 Nov 2026): gaji pokok → tiap komponen (dengan alasan bila hangus) → lembur →
 * penyesuaian → Bruto → potongan (dengan tanggal asalnya) → Gaji bersih. Angka dari slip (mesin gaji yang sama).
 */
import { Table, TableBody, TableCell, TableRow } from '@/components/ui/table';
import { formatTanggalID } from '@/components/ui/date-picker';
import { cn } from '@/lib/utils';
import { Notice } from '../moduleAtoms';
import { rupiah } from './aturanKehadiran';
import { barisRincian, totalRincian } from './rincianGaji';

const tglPendek = (iso) => (formatTanggalID(iso) || iso).replace(/\s\d{4}$/, '');

export default function RincianGajiStaf({ slip, testId = 'rincian-gaji-staf' }) {
  const baris = barisRincian(slip);
  const t = totalRincian(baris);
  return (
    <div className="min-w-0 space-y-2" data-testid={testId}>
      <p className="text-sm font-medium text-foreground">Rincian gaji</p>
      {/* Label potongan bisa panjang: tabel tidak dipaksa selebar isinya (min-w-0) supaya teks membungkus */}
      <Table className="min-w-0">
        <TableBody>
          {baris.map((b) => (
            <TableRow key={b.kunci} className={cn('hover:bg-transparent', b.kelompok === 'jumlah' && 'font-semibold')}
              data-testid={`${testId}-${b.kunci}`}>
              <TableCell className="py-1.5 align-top">
                <span className={b.kelompok === 'jumlah' ? '' : 'text-foreground/90'}>{b.label}</span>
                {b.catatan && <span className="block text-xs text-muted-foreground">{b.catatan}</span>}
                {(b.tanggal || []).length > 0 && (
                  <span className="block text-xs text-muted-foreground">Tanggal {b.tanggal.map(tglPendek).join(', ')}</span>
                )}
              </TableCell>
              <TableCell className={cn('py-1.5 text-right align-top tabular-nums whitespace-nowrap',
                b.kelompok === 'potongan' && b.rp > 0 && 'text-[hsl(var(--danger-text))]',
                b.rp === 0 && b.kelompok !== 'jumlah' && 'text-muted-foreground')}>
                {b.kelompok === 'potongan' && b.rp > 0 ? `− ${rupiah(b.rp)}` : rupiah(b.rp)}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {!t.cocok && (
        <Notice tone="warning" title="Jumlah rincian tidak sama dengan gaji bersih slip">
          Hitung ulang proses gaji ini supaya rincian dan totalnya sama.
        </Notice>
      )}
    </div>
  );
}
