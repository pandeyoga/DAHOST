/**
 * Portal Aksesoris › Laporan › tab "Mutasi harian" dan "Cek silang" (owner 14 Des 2026: "butuh mutasi harian
 * pengeluaran aksesoris … untuk melihat pergerakan mutasi dan crosscheck").
 *
 *  • Mutasi harian — setiap stok aksesoris masuk/keluar per hari dari buku stok, dengan dokumen asal, tujuan
 *    (PO / divisi / permintaan), nilai, dan nomor jurnalnya.
 *  • Cek silang — per item: stok awal + masuk − keluar = stok akhir; bila periode sampai hari ini dibandingkan
 *    dengan stok sistem sekarang (selisih = perubahan stok yang tidak tercatat).
 * Server: GET /api/acc/mutasi-harian (backend/core/mutasi_aksesoris.py). Hanya membaca.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { AlertTriangle, ArrowDownLeft, ArrowUpRight, ClipboardCheck, History, RefreshCw, Scale, Search } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/skeleton';
import SmartNativeSelect from '@/components/ui/smart-native-select';
import TabelData from '@/components/ui/tabel-data';
import TombolUnduh from '@/components/ui/tombol-unduh';
import PaginationLite, { useClientPagination } from '@/components/ui/pagination-lite';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { formatDateID } from '@/lib/format';
import PageLayout from '../layout/PageLayout';
import PeriodPicker, { PERIOD_PRESETS } from '../finance/PeriodPicker';
import { EmptyState, Notice, StatTile, StatusBadge } from '../moduleAtoms';
import { apiGet } from '../../../lib/api';

const fmtNum = (n) => Number(n || 0).toLocaleString('id-ID', { maximumFractionDigits: 4 });
const fmtRp = (n) => `Rp ${Math.round(Number(n || 0)).toLocaleString('id-ID')}`;
const JENIS = {
  keluar: { label: 'Keluar', tone: 'warning', icon: ArrowUpRight },
  masuk: { label: 'Masuk', tone: 'success', icon: ArrowDownLeft },
  opname: { label: 'Opname', tone: 'info', icon: ClipboardCheck },
};
const SUBJUDUL = {
  mutasi: 'Mutasi harian aksesoris: setiap stok masuk dan keluar beserta dokumen asal, tujuan, nilai, dan jurnalnya.',
  cek: 'Cek silang per item: stok awal + masuk − keluar = stok akhir, dibandingkan dengan stok sistem.',
};

/** Muat mutasi untuk periode & saringan (dipakai dua tab). */
function useMutasi(periode, arah, cari) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    const qs = new URLSearchParams();
    if (periode?.from) qs.set('dari', periode.from);
    if (periode?.to) qs.set('sampai', periode.to);
    if (arah) qs.set('arah', arah);
    if (cari) qs.set('cari', cari);
    try {
      setData(await apiGet(`/acc/mutasi-harian?${qs}`));
    } catch (e) {
      setError(e.message || 'Mutasi aksesoris gagal dimuat.');
      setData(null);
    } finally {
      setLoading(false);
    }
  }, [periode, arah, cari]);
  useEffect(() => {
    const t = setTimeout(load, cari ? 350 : 0);
    return () => clearTimeout(t);
  }, [load, cari]);
  return { data, error, loading, load };
}

function KotakCari({ value, onChange, testId }) {
  return (
    <div className="relative w-full sm:w-64">
      <Search className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
      <Input placeholder="Cari item, dokumen, atau tujuan" value={value} onChange={(e) => onChange(e.target.value)}
        className="pl-8" data-testid={testId} aria-label="Cari mutasi" />
    </div>
  );
}

function Memuat() {
  return <div className="space-y-2">{[0, 1, 2, 3, 4].map((i) => <Skeleton key={i} className="h-10 rounded-lg" />)}</div>;
}

// ── Tab Mutasi harian ─────────────────────────────────────────────────────────
export function MutasiHarianTab({ tabs, periode, onPeriode }) {
  const [arah, setArah] = useState('');
  const [cari, setCari] = useState('');
  const { data, error, loading, load } = useMutasi(periode, arah, cari);
  const rows = useMemo(() => data?.rows || [], [data]);
  const perHari = useMemo(() => Object.fromEntries((data?.per_hari || []).map((d) => [d.tanggal, d])), [data]);
  const { page, setPage, totalPages, total, paged, pageSize } = useClientPagination(rows, 50);
  const keluar = rows.filter((r) => r.keluar > 0);
  const masuk = rows.filter((r) => r.masuk > 0);
  const nilai = (xs) => xs.reduce((t, r) => t + Number(r.nilai || 0), 0);
  const adaPerkiraan = rows.some((r) => r.nilai_perkiraan);
  const kelompok = [];
  paged.forEach((r) => {
    const last = kelompok[kelompok.length - 1];
    if (last && last.tanggal === r.tanggal) last.rows.push(r);
    else kelompok.push({ tanggal: r.tanggal, rows: [r] });
  });

  return (
    <PageLayout testId="acc-reports-mutasi" title="Laporan" subtitle={SUBJUDUL.mutasi}
      filters={<>
        {tabs}
        <PeriodPicker value={periode} onChange={onPeriode} presets={PERIOD_PRESETS} testId="acc-mutasi-periode" />
        <SmartNativeSelect value={arah} onChange={(e) => setArah(e.target.value)} searchable={false}
          className="h-9 w-44" wrapperClassName="w-44" aria-label="Jenis mutasi" data-testid="acc-mutasi-arah">
          <option value="">Semua mutasi</option>
          <option value="keluar">Keluar saja</option>
          <option value="masuk">Masuk saja</option>
          <option value="opname">Opname saja</option>
        </SmartNativeSelect>
        <KotakCari value={cari} onChange={setCari} testId="acc-mutasi-cari" />
      </>}
      tools={<>
        <TombolUnduh namaBerkas={`mutasi-aksesoris_${data?.dari || ''}_${data?.sampai || ''}`} namaLembar="Mutasi harian"
          baris={rows} testId="acc-mutasi-unduh" kolom={[
            { label: 'Tanggal', nilai: (r) => r.tanggal }, { label: 'Jam', nilai: (r) => r.jam },
            { label: 'Kode', nilai: (r) => r.kode }, { label: 'Nama item', nilai: (r) => r.nama },
            { label: 'Jenis', nilai: (r) => (JENIS[r.jenis] || {}).label || '' },
            { label: 'Masuk', nilai: (r) => Number(r.masuk || 0) }, { label: 'Keluar', nilai: (r) => Number(r.keluar || 0) },
            { label: 'Satuan', nilai: (r) => r.satuan }, { label: 'Dokumen', nilai: (r) => r.dokumen },
            { label: 'Tujuan', nilai: (r) => r.tujuan }, { label: 'Nilai (Rp)', nilai: (r) => (r.nilai === null ? '' : Number(r.nilai)) },
            { label: 'Nilai perkiraan', nilai: (r) => (r.nilai_perkiraan ? 'Ya' : '') },
            { label: 'Jurnal', nilai: (r) => r.jurnal }, { label: 'Oleh', nilai: (r) => r.oleh },
          ]} />
        <Button variant="outline" size="icon" onClick={load} disabled={loading} title="Muat ulang" aria-label="Muat ulang">
          <RefreshCw className={loading ? 'animate-spin' : ''} />
        </Button>
      </>}
      summary={<>
        {error && <Notice tone="danger" icon={AlertTriangle}>{error}</Notice>}
        {data?.terpotong && (
          <Notice tone="warning" icon={AlertTriangle}>Mutasi pada periode ini terlalu banyak; persempit periode agar semua baris tampil.</Notice>
        )}
        {data && (
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <StatTile label="Transaksi keluar" value={fmtNum(keluar.length)} sub={fmtRp(nilai(keluar))} testId="acc-mutasi-keluar" />
            <StatTile label="Transaksi masuk" value={fmtNum(masuk.length)} sub={fmtRp(nilai(masuk))} testId="acc-mutasi-masuk" />
            <StatTile label="Item bergerak" value={fmtNum(new Set(rows.map((r) => r.material_id)).size)} testId="acc-mutasi-item" />
            <StatTile label="Hari bermutasi" value={fmtNum((data.per_hari || []).length)} testId="acc-mutasi-hari" />
          </div>
        )}
        {adaPerkiraan && (
          <p className="text-xs text-muted-foreground">
            Nilai bertanda ≈ memakai harga satuan (HPP) aksesoris sekarang karena dokumen asalnya tidak menyimpan nilai.
          </p>
        )}
      </>}
      footer={rows.length > pageSize && (
        <PaginationLite page={page} totalPages={totalPages} total={total} pageSize={pageSize} onPageChange={setPage} />
      )}>
      {loading && !data ? <Memuat /> : (
        <div className="overflow-x-auto">
          <Table data-testid="acc-mutasi-tabel">
            <TableHeader><TableRow>
              <TableHead>Jam</TableHead><TableHead>Item</TableHead><TableHead>Jenis</TableHead>
              <TableHead>Dokumen / tujuan</TableHead><TableHead className="text-right">Masuk</TableHead>
              <TableHead className="text-right">Keluar</TableHead><TableHead className="text-right">Nilai</TableHead>
              <TableHead>Jurnal</TableHead><TableHead>Oleh</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {!rows.length && (
                <TableRow className="hover:bg-transparent">
                  <TableCell colSpan={9} className="p-0 [&>div]:py-6">
                    <EmptyState icon={History} title="Tidak ada mutasi aksesoris pada periode ini"
                      description="Mutasi muncul setiap stok aksesoris masuk, keluar, atau dihitung ulang lewat opname." />
                  </TableCell>
                </TableRow>
              )}
              {kelompok.map((g) => {
                const d = perHari[g.tanggal] || {};
                return [
                  <TableRow key={`h-${g.tanggal}`} className="bg-muted/40 hover:bg-muted/40" data-testid={`acc-mutasi-hari-${g.tanggal}`}>
                    <TableCell colSpan={9} className="py-2 text-sm">
                      <span className="font-semibold">{formatDateID(g.tanggal)}</span>
                      <span className="ml-2 text-xs text-muted-foreground">
                        {fmtNum(d.baris_keluar)} keluar {fmtRp(d.nilai_keluar)} · {fmtNum(d.baris_masuk)} masuk {fmtRp(d.nilai_masuk)}
                      </span>
                    </TableCell>
                  </TableRow>,
                  ...g.rows.map((r) => {
                    const j = JENIS[r.jenis] || JENIS.keluar;
                    return (
                      <TableRow key={r.id} data-testid={`acc-mutasi-row-${r.id}`}>
                        <TableCell className="tabular-nums text-sm whitespace-nowrap">{r.jam}</TableCell>
                        <TableCell className="text-sm">
                          <span className="block font-medium">{r.nama}</span>
                          <span className="text-xs text-muted-foreground tabular-nums">{r.kode}</span>
                        </TableCell>
                        <TableCell><StatusBadge status={r.jenis} label={j.label} tone={j.tone} /></TableCell>
                        <TableCell className="text-sm">
                          <span className="block">{r.dokumen}</span>
                          {r.tujuan && <span className="text-xs text-muted-foreground">{r.tujuan}</span>}
                        </TableCell>
                        <TableCell className="text-right tabular-nums whitespace-nowrap">
                          {r.masuk > 0 ? <>{fmtNum(r.masuk)} <span className="text-xs text-muted-foreground">{r.satuan}</span></> : '—'}
                        </TableCell>
                        <TableCell className="text-right tabular-nums whitespace-nowrap">
                          {r.keluar > 0 ? <>{fmtNum(r.keluar)} <span className="text-xs text-muted-foreground">{r.satuan}</span></> : '—'}
                        </TableCell>
                        <TableCell className="text-right tabular-nums whitespace-nowrap"
                          title={r.nilai_perkiraan ? 'Perkiraan dari HPP aksesoris sekarang' : undefined}>
                          {r.nilai === null || r.nilai === undefined ? '—' : `${r.nilai_perkiraan ? '≈ ' : ''}${fmtRp(r.nilai)}`}
                        </TableCell>
                        <TableCell className="text-sm whitespace-nowrap">{r.jurnal || <span className="text-muted-foreground">—</span>}</TableCell>
                        <TableCell className="text-sm text-muted-foreground">{r.oleh || '—'}</TableCell>
                      </TableRow>
                    );
                  }),
                ];
              })}
            </TableBody>
          </Table>
        </div>
      )}
    </PageLayout>
  );
}

// ── Tab Cek silang ────────────────────────────────────────────────────────────
export function CekSilangTab({ tabs, periode, onPeriode }) {
  const [cari, setCari] = useState('');
  const [hanyaSelisih, setHanyaSelisih] = useState('');
  const { data, error, loading, load } = useMutasi(periode, '', cari);
  const semua = useMemo(() => data?.cek || [], [data]);
  const berselisih = semua.filter((x) => x.selisih !== null && Math.abs(Number(x.selisih)) > 1e-6);
  const tampil = hanyaSelisih ? berselisih : semua;
  const { page, setPage, totalPages, total, paged, pageSize } = useClientPagination(tampil, 50);
  const angka = (v, satuan) => <span className="tabular-nums whitespace-nowrap">{fmtNum(v)} <span className="text-xs text-muted-foreground">{satuan}</span></span>;
  const kolom = [
    { kunci: 'item', label: 'Item', hp: 'judul', isi: (x) => (
      <><span className="block font-medium">{x.nama}</span><span className="text-xs text-muted-foreground tabular-nums">{x.kode}</span></>) },
    { kunci: 'awal', label: 'Stok awal', rata: 'kanan', isi: (x) => angka(x.awal, x.satuan) },
    { kunci: 'masuk', label: 'Masuk', rata: 'kanan', isi: (x) => angka(x.masuk, x.satuan) },
    { kunci: 'keluar', label: 'Keluar', rata: 'kanan', isi: (x) => angka(x.keluar, x.satuan) },
    { kunci: 'akhir', label: 'Stok akhir', rata: 'kanan', isi: (x) => <b>{angka(x.akhir, x.satuan)}</b> },
    { kunci: 'sistem', label: 'Stok sistem', rata: 'kanan', isi: (x) => (x.stok_sistem === null ? '—' : angka(x.stok_sistem, x.satuan)) },
    { kunci: 'selisih', label: 'Hasil', isi: (x) => {
      if (x.selisih === null) return <span className="text-xs text-muted-foreground">tidak dibandingkan</span>;
      if (Math.abs(Number(x.selisih)) <= 1e-6) return <StatusBadge status="cocok" label="Cocok" tone="success" />;
      return <StatusBadge status="selisih" label={`Selisih ${Number(x.selisih) > 0 ? '+' : ''}${fmtNum(x.selisih)}`} tone="danger" />;
    } },
  ];

  return (
    <PageLayout testId="acc-reports-cek" title="Laporan" subtitle={SUBJUDUL.cek}
      filters={<>
        {tabs}
        <PeriodPicker value={periode} onChange={onPeriode} presets={PERIOD_PRESETS} testId="acc-cek-periode" />
        <SmartNativeSelect value={hanyaSelisih} onChange={(e) => setHanyaSelisih(e.target.value)} searchable={false}
          className="h-9 w-44" wrapperClassName="w-44" aria-label="Hasil cek" data-testid="acc-cek-hasil">
          <option value="">Semua item</option>
          <option value="1">Hanya yang berselisih</option>
        </SmartNativeSelect>
        <KotakCari value={cari} onChange={setCari} testId="acc-cek-cari" />
      </>}
      tools={<>
        <TombolUnduh namaBerkas={`cek-silang-aksesoris_${data?.dari || ''}_${data?.sampai || ''}`} namaLembar="Cek silang"
          baris={tampil} testId="acc-cek-unduh" kolom={[
            { label: 'Kode', nilai: (x) => x.kode }, { label: 'Nama item', nilai: (x) => x.nama },
            { label: 'Satuan', nilai: (x) => x.satuan }, { label: 'Stok awal', nilai: (x) => Number(x.awal) },
            { label: 'Masuk', nilai: (x) => Number(x.masuk) }, { label: 'Keluar', nilai: (x) => Number(x.keluar) },
            { label: 'Stok akhir', nilai: (x) => Number(x.akhir) },
            { label: 'Stok sistem', nilai: (x) => (x.stok_sistem === null ? '' : Number(x.stok_sistem)) },
            { label: 'Selisih', nilai: (x) => (x.selisih === null ? '' : Number(x.selisih)) },
          ]} />
        <Button variant="outline" size="icon" onClick={load} disabled={loading} title="Muat ulang" aria-label="Muat ulang">
          <RefreshCw className={loading ? 'animate-spin' : ''} />
        </Button>
      </>}
      summary={<>
        {error && <Notice tone="danger" icon={AlertTriangle}>{error}</Notice>}
        {data && (
          <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
            <StatTile label="Item diperiksa" value={fmtNum(semua.length)} testId="acc-cek-item" />
            <StatTile label="Item berselisih" value={fmtNum(berselisih.length)} accent={berselisih.length ? 'danger' : 'default'}
              testId="acc-cek-selisih" />
            <StatTile label="Item cocok" value={data.cek_dengan_stok_sistem ? fmtNum(semua.length - berselisih.length) : '—'}
              testId="acc-cek-cocok" />
          </div>
        )}
        {data && !data.cek_dengan_stok_sistem && (
          <Notice tone="info" icon={Scale}>
            Periode tidak sampai hari ini, jadi stok akhir tidak dibandingkan dengan stok sistem. Pilih periode yang berakhir hari ini untuk cek silang.
          </Notice>
        )}
      </>}
      footer={tampil.length > pageSize && (
        <PaginationLite page={page} totalPages={totalPages} total={total} pageSize={pageSize} onPageChange={setPage} />
      )}>
      {loading && !data ? <Memuat /> : (
        <TabelData kolom={kolom} baris={paged} kunci={(x) => x.material_id} testId="acc-cek-tabel"
          kosong={<EmptyState icon={Scale} title={hanyaSelisih ? 'Tidak ada item berselisih' : 'Tidak ada item yang bergerak pada periode ini'}
            description="Item muncul bila stoknya bergerak pada periode ini atau stok sistem berbeda dengan buku stok." />} />
      )}
    </PageLayout>
  );
}
