/**
 * PPN masukan (13 Des 2026, Pengadaan Fase 4): PPN dari tagihan pemasok per bulan — nomor nota & faktur pajak, DPP,
 * PPN, perlakuan (dikreditkan bila PKP; masuk harga beli bila non-PKP). Faktur pajak diisi lewat Hutang › Cocokkan nota.
 */
import { useCallback, useEffect, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { Button } from '@/components/ui/button';
import SmartNativeSelect from '@/components/ui/smart-native-select';
import TombolUnduh from '@/components/ui/tombol-unduh';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import PageLayout from '../layout/PageLayout';
import { EmptyState, StatTile, StatusBadge } from '../moduleAtoms';
import { monthOptions } from './PeriodPicker';
import { thisMonthWIB } from '@/lib/waktu';

const BULAN = monthOptions(24);
const rp = (v) => `Rp ${Number(v || 0).toLocaleString('id-ID', { maximumFractionDigits: 0 })}`;

export default function PpnMasukanModule({ token }) {
  const [bulan, setBulan] = useState(thisMonthWIB());
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);

  const muat = useCallback(async () => {
    setLoading(true);
    try {
      const r = await fetch(`/api/rahaza/finance/reports/ppn-masukan?bulan=${bulan}`, { headers: { Authorization: `Bearer ${token}` } });
      if (r.ok) setData(await r.json());
    } finally { setLoading(false); }
  }, [token, bulan]);
  useEffect(() => { muat(); }, [muat]);

  const rows = data?.items || [];
  const t = data?.totals || {};
  return (
    <PageLayout
      testId="fin-ppn-masukan-page"
      title="PPN masukan"
      subtitle="PPN dari tagihan pemasok per bulan. Nomor faktur pajak diisi lewat Hutang › Cocokkan nota."
      filters={<div className="w-48">
        <SmartNativeSelect searchable={false} value={bulan} onChange={(e) => setBulan(e.target.value)} aria-label="Bulan" data-testid="ppn-bulan">
          {BULAN.map((b) => <option key={b.value} value={b.value}>{b.label}</option>)}
        </SmartNativeSelect>
      </div>}
      tools={<>
        <Button size="icon" variant="outline" onClick={muat} title="Muat ulang" aria-label="Muat ulang"><RefreshCw className="w-4 h-4" /></Button>
        <TombolUnduh namaBerkas={`ppn-masukan-${bulan}`} namaLembar="PPN masukan" baris={rows}
          kolom={[{ label: 'Tanggal', nilai: (r) => r.tanggal }, { label: 'Tagihan', nilai: (r) => r.nomor },
            { label: 'Pemasok', nilai: (r) => r.pemasok }, { label: 'Nota pemasok', nilai: (r) => r.nota_pemasok },
            { label: 'Faktur pajak', nilai: (r) => r.faktur_pajak }, { label: 'Tanggal faktur', nilai: (r) => r.tanggal_faktur },
            { label: 'DPP', nilai: (r) => r.dpp }, { label: 'PPN', nilai: (r) => r.ppn }, { label: 'Perlakuan', nilai: (r) => r.perlakuan }]} />
      </>}
      summary={<div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <StatTile label="DPP" value={rp(t.dpp)} />
        <StatTile label="PPN" value={rp(t.ppn)} />
        <StatTile label="Dikreditkan" value={rp(t.dikreditkan)} />
        <StatTile label="Tanpa nomor faktur" value={t.tanpa_faktur || 0} />
      </div>}
    >
      <div className="overflow-x-auto">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Tanggal</TableHead>
              <TableHead>Tagihan</TableHead>
              <TableHead>Faktur pajak</TableHead>
              <TableHead className="text-right">DPP</TableHead>
              <TableHead className="text-right">PPN</TableHead>
              <TableHead>Perlakuan</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {!loading && rows.length === 0 && (
              <TableRow><TableCell colSpan={6}><EmptyState title="Tidak ada tagihan ber-PPN di bulan ini" /></TableCell></TableRow>
            )}
            {rows.map((r) => (
              <TableRow key={r.id}>
                <TableCell className="whitespace-nowrap">{r.tanggal}</TableCell>
                <TableCell className="min-w-[10rem]">
                  <p>{r.nomor}</p>
                  <p className="text-xs text-muted-foreground">{r.pemasok}{r.nota_pemasok ? ` · nota ${r.nota_pemasok}` : ''}</p>
                </TableCell>
                <TableCell className="whitespace-nowrap">
                  {r.faktur_lengkap
                    ? <>{r.faktur_pajak}<span className="block text-xs text-muted-foreground">{r.tanggal_faktur}</span></>
                    : <StatusBadge status="kosong" label="Belum diisi" tone="warning" />}
                </TableCell>
                <TableCell className="text-right tabular-nums whitespace-nowrap">{rp(r.dpp)}</TableCell>
                <TableCell className="text-right tabular-nums whitespace-nowrap">{rp(r.ppn)}</TableCell>
                <TableCell className="text-sm">{r.perlakuan}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </PageLayout>
  );
}
