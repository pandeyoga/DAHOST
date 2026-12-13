/**
 * Tindak lanjut pembelian (13 Des 2026, Pengadaan Fase 4 — keputusan owner): daftar kerja Keuangan setelah barang
 * diterima — cocokkan nota pemasok, potongan harga dari Pengadaan yang menunggu Nota Debit, retur belum selesai,
 * koreksi tagihan menunggu persetujuan, uang muka belum terpakai, tagihan lewat jatuh tempo.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { Button } from '@/components/ui/button';
import FilterChips from '@/components/ui/filter-chips';
import TombolUnduh from '@/components/ui/tombol-unduh';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import PageLayout from '../layout/PageLayout';
import { EmptyState, StatTile } from '../moduleAtoms';

const rp = (v) => `Rp ${Number(v || 0).toLocaleString('id-ID', { maximumFractionDigits: 0 })}`;
const MENU = { cocokkan_nota: 'fin-ap-hub', jatuh_tempo: 'fin-ap-hub', potongan_harga: 'fin-debit-notes',
  retur: 'proc-purchase-returns', koreksi: 'fin-approval', uang_muka: 'proc-purchase-orders' };
const ARAHAN = { cocokkan_nota: 'Buka di Hutang', jatuh_tempo: 'Bayar di Hutang', potongan_harga: 'Terbitkan Nota Debit',
  retur: 'Buka Retur Pembelian', koreksi: 'Buka Persetujuan', uang_muka: 'Lihat PO' };

export default function TindakLanjutPembelianModule({ token, onNavigate }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [jenis, setJenis] = useState('semua');
  const pindah = (id) => (onNavigate ? onNavigate(id) : (window.location.hash = id));

  const muat = useCallback(async () => {
    setLoading(true);
    try {
      const r = await fetch('/api/rahaza/ap-aging/tindak-lanjut', { headers: { Authorization: `Bearer ${token}` } });
      if (r.ok) setData(await r.json());
    } finally { setLoading(false); }
  }, [token]);
  useEffect(() => { muat(); }, [muat]);

  const label = data?.jenis_label || {};
  const ringkas = data?.ringkas || {};
  const rows = useMemo(() => (data?.items || []).filter((r) => jenis === 'semua' || r.jenis === jenis), [data, jenis]);
  const chips = [{ value: 'semua', label: 'Semua', count: (data?.items || []).length },
    ...Object.keys(label).map((k) => ({ value: k, label: label[k], count: ringkas[k] || 0 }))];

  return (
    <PageLayout
      testId="fin-tindak-lanjut-page"
      title="Tindak lanjut pembelian"
      subtitle="Pekerjaan Keuangan setelah barang atau jasa dari PO diterima."
      filters={<FilterChips options={chips} value={jenis} onChange={setJenis} testId="tl-jenis" />}
      tools={<>
        <Button size="icon" variant="outline" onClick={muat} title="Muat ulang" aria-label="Muat ulang"><RefreshCw className="w-4 h-4" /></Button>
        <TombolUnduh namaBerkas="tindak-lanjut-pembelian" namaLembar="Tindak lanjut" baris={rows}
          kolom={[{ label: 'Jenis', nilai: (r) => r.jenis_label }, { label: 'Nomor', nilai: (r) => r.nomor },
            { label: 'Pemasok', nilai: (r) => r.pemasok }, { label: 'PO', nilai: (r) => r.po },
            { label: 'Tanggal', nilai: (r) => r.tanggal }, { label: 'Nilai', nilai: (r) => r.nilai },
            { label: 'Keterangan', nilai: (r) => r.keterangan }]} />
      </>}
      summary={<div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <StatTile label="Nota belum dicocokkan" value={ringkas.cocokkan_nota || 0} />
        <StatTile label="Menunggu Nota Debit" value={ringkas.potongan_harga || 0} />
        <StatTile label="Lewat jatuh tempo" value={ringkas.jatuh_tempo || 0} />
        <StatTile label="Uang muka belum terpakai" value={ringkas.uang_muka || 0} />
      </div>}
    >
      <div className="overflow-x-auto">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Perlu dilakukan</TableHead>
              <TableHead>Dokumen</TableHead>
              <TableHead className="text-right">Nilai</TableHead>
              <TableHead>Keterangan</TableHead>
              <TableHead />
            </TableRow>
          </TableHeader>
          <TableBody>
            {!loading && rows.length === 0 && (
              <TableRow><TableCell colSpan={5}><EmptyState title="Tidak ada yang perlu ditindaklanjuti" /></TableCell></TableRow>
            )}
            {rows.map((r, i) => (
              <TableRow key={`${r.jenis}-${r.ref_id || r.nomor}-${i}`}>
                <TableCell className="whitespace-nowrap font-medium">{r.jenis_label}</TableCell>
                <TableCell className="min-w-[10rem]">
                  <p>{r.nomor || '—'}</p>
                  <p className="text-xs text-muted-foreground">{[r.pemasok, r.po && `PO ${r.po}`, r.tanggal].filter(Boolean).join(' · ')}</p>
                </TableCell>
                <TableCell className="text-right tabular-nums whitespace-nowrap">{rp(r.nilai)}</TableCell>
                <TableCell className="min-w-[16rem] text-sm text-muted-foreground">{r.keterangan}</TableCell>
                <TableCell>
                  {MENU[r.jenis] && (
                    <Button size="sm" variant="link" className="h-auto p-0" onClick={() => pindah(MENU[r.jenis])}>
                      {ARAHAN[r.jenis]}
                    </Button>
                  )}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </PageLayout>
  );
}
