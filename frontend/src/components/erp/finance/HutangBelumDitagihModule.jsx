/**
 * Hutang belum ditagih (13 Des 2026, Pengadaan Fase 4): saldo buku besar akun "Hutang belum ditagih" dibandingkan
 * nilai penerimaan (barang/jasa dari PO) yang belum ditagih. Selisihnya dirinci per sumber jurnal supaya terlihat
 * barang yang masuk di luar penerimaan PO.
 */
import { useCallback, useEffect, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { Button } from '@/components/ui/button';
import DatePicker from '@/components/ui/date-picker';
import TombolUnduh from '@/components/ui/tombol-unduh';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import PageLayout from '../layout/PageLayout';
import { EmptyState, StatTile, StatusBadge } from '../moduleAtoms';
import { todayWIB } from '@/lib/waktu';

const rp = (v) => `Rp ${Number(v || 0).toLocaleString('id-ID', { maximumFractionDigits: 0 })}`;

export default function HutangBelumDitagihModule({ token }) {
  const [per, setPer] = useState(todayWIB());
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);

  const muat = useCallback(async () => {
    setLoading(true);
    try {
      const r = await fetch(`/api/rahaza/finance/reports/rekonsiliasi-grni?per=${per}`, { headers: { Authorization: `Bearer ${token}` } });
      if (r.ok) setData(await r.json());
    } finally { setLoading(false); }
  }, [token, per]);
  useEffect(() => { muat(); }, [muat]);

  const rows = data?.penerimaan || [];
  return (
    <PageLayout
      testId="fin-hutang-belum-ditagih-page"
      title="Hutang belum ditagih"
      subtitle="Saldo buku besar dibandingkan penerimaan barang dan jasa yang belum ditagih pemasok."
      filters={<>
        <span className="text-sm text-muted-foreground">Per tanggal</span>
        <div className="w-44"><DatePicker value={per} onChange={(v) => setPer(v || todayWIB())} bolehKosong={false} testId="grni-per" /></div>
        {data && <StatusBadge status={data.cocok ? 'cocok' : 'selisih'} tone={data.cocok ? 'success' : 'warning'}
          label={data.cocok ? 'Cocok dengan buku besar' : 'Ada selisih'} testId="grni-status" />}
      </>}
      tools={<>
        <Button size="icon" variant="outline" onClick={muat} title="Muat ulang" aria-label="Muat ulang"><RefreshCw className="w-4 h-4" /></Button>
        <TombolUnduh namaBerkas={`hutang-belum-ditagih-${per}`} namaLembar="Belum ditagih" baris={rows}
          kolom={[{ label: 'Penerimaan', nilai: (r) => r.nomor }, { label: 'PO', nilai: (r) => r.po },
            { label: 'Pemasok', nilai: (r) => r.pemasok }, { label: 'Tanggal', nilai: (r) => r.tanggal },
            { label: 'Nilai belum ditagih', nilai: (r) => r.nilai }]} />
      </>}
      summary={<div className="space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <StatTile label="Saldo buku besar" value={rp(data?.saldo_buku)} />
          <StatTile label="Penerimaan belum ditagih" value={rp(data?.nilai_belum_ditagih)} />
          <StatTile label="Selisih" value={rp(data?.selisih)} />
        </div>
        {(data?.per_sumber || []).length > 0 && (
          <p className="text-sm text-muted-foreground" data-testid="grni-sumber">
            Saldo menurut asal jurnal: {(data.per_sumber).map((s) => `${s.label} ${rp(s.saldo)}`).join(' · ')}
          </p>
        )}
      </div>}
    >
      <div className="overflow-x-auto">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Penerimaan</TableHead>
              <TableHead>Pemasok</TableHead>
              <TableHead>Tanggal</TableHead>
              <TableHead className="text-right">Belum ditagih</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {!loading && rows.length === 0 && (
              <TableRow><TableCell colSpan={4}><EmptyState title="Semua penerimaan sudah ditagih" /></TableCell></TableRow>
            )}
            {rows.map((r) => (
              <TableRow key={r.id}>
                <TableCell className="min-w-[9rem]">
                  <p>{r.nomor}</p>
                  <p className="text-xs text-muted-foreground">{r.po ? `PO ${r.po}` : 'Tanpa PO'}</p>
                </TableCell>
                <TableCell>{r.pemasok || '—'}</TableCell>
                <TableCell className="whitespace-nowrap">{r.tanggal}</TableCell>
                <TableCell className="text-right tabular-nums whitespace-nowrap">{rp(r.nilai)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </PageLayout>
  );
}
