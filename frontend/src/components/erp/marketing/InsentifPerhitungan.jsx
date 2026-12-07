/**
 * Insentif & bonus › Perhitungan — satu bulan Marketing: hitung draf (centang Tambah), setujui (centang Setujui;
 * jurnal akrual bertanggal akhir bulan), batalkan persetujuan. Tabel per penerima; rincian baris (toko, kreator,
 * koreksi bulan lalu) dibuka di bawah barisnya (RowDetail). Rumus di server (`core/insentif_marketing`).
 */
import { useCallback, useEffect, useState } from 'react';
import { ChevronLeft, ChevronRight, Calculator, CheckCircle2, RefreshCw, Undo2, Unlock } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import TabelData from '@/components/ui/tabel-data';
import TombolUnduh from '@/components/ui/tombol-unduh';
import { confirmDialog } from '@/components/ui/confirm-dialog';
import { apiFetch } from '@/lib/apiFetch';
import { formatDateID } from '@/lib/format';
import { addMonthsYM, bulanMarketingWIB, labelRentangBulanMarketing, namaBulanPanjang } from '@/lib/waktu';
import { punyaCentang } from '@/lib/rbac';
import { batalkanPersetujuan, useBolehBatal } from '@/lib/batalSetuju';
import PageLayout from '../layout/PageLayout';
import { EmptyState, Notice, StatTile } from '../moduleAtoms';
import { LABEL_JENIS_BARIS, LABEL_STATUS_BATCH, jumlahDitahan, ringkasPerPenerima, rupiah } from './insentifMarketing';

const pct = (v) => (v == null ? '—' : `${String(v).replace('.', ',')}%`);

function DasarBaris({ b }) {
  const d = b.dasar || {};
  if (b.jenis === 'kreator') {
    return <span>{`${d.pcs ?? 0} pcs${d.target_pcs ? ` dari target ${d.target_pcs}` : ''}`}</span>;
  }
  return (
    <span>
      {`Omzet setelah retur ${rupiah(d.omzet_setelah_retur)}`}
      {d.target_omzet ? ` · target ${rupiah(d.target_omzet)} (${pct(d.capaian_omzet_pct)})` : ' · tanpa target'}
    </span>
  );
}

function RincianPenerima({ baris }) {
  return (
    <ul className="divide-y text-sm" data-testid="insentif-rincian">
      {baris.map((b) => (
        <li key={b.id} className="space-y-0.5 py-2">
          <div className="flex items-start justify-between gap-3">
            <span>
              <span className="font-medium">{b.toko_nama || b.penerima_nama}</span>
              <span className="text-muted-foreground">
                {` · ${LABEL_JENIS_BARIS[b.jenis]}`}{b.skema_nama ? ` · ${b.skema_nama}` : ''}
                {b.koreksi_dari ? ` · koreksi ${namaBulanPanjang(b.koreksi_dari)}` : ''}
                {b.jendela ? ` · periode ${b.jendela.start} s/d sebelum ${b.jendela.end}` : ''}
              </span>
            </span>
            <span className="shrink-0 font-medium tabular-nums">{rupiah(b.nominal)}</span>
          </div>
          <div className="text-muted-foreground"><DasarBaris b={b} /></div>
          <div className="text-muted-foreground">
            {(b.komponen || []).map((k) => `${k.label} ${rupiah(k.nominal)}`).join(' · ') || '—'}
            {b.persen_bagi != null && b.persen_bagi !== 100 ? ` · bagian ${b.persen_bagi}%` : ''}
          </div>
        </li>
      ))}
    </ul>
  );
}

export default function InsentifPerhitungan() {
  const [periode, setPeriode] = useState(() => addMonthsYM(bulanMarketingWIB(), -1));
  const [batch, setBatch] = useState(null);
  const [memuat, setMemuat] = useState(true);
  const [proses, setProses] = useState(false);
  const [buka, setBuka] = useState(null);
  const bolehBatal = useBolehBatal('marketing-insentif');
  const bolehHitung = punyaCentang(null, 'mod.mkt_incentive.create');
  const bolehSetujui = punyaCentang(null, 'mod.mkt_incentive.approve');

  const muat = useCallback(async () => {
    setMemuat(true);
    try {
      setBatch(await apiFetch(`/marketing/incentive/batch/${periode}`));
    } catch (e) { toast.error(e.message); setBatch(null); }
    finally { setMemuat(false); }
  }, [periode]);
  useEffect(() => { muat(); }, [muat]);

  const hitung = async () => {
    setProses(true);
    try {
      const b = await apiFetch(`/marketing/incentive/batch/${periode}/hitung`, { method: 'POST' });
      setBatch(b);
      toast.success(`Insentif ${namaBulanPanjang(periode)} dihitung: ${rupiah(b.total)}.`);
    } catch (e) { toast.error(e.message); }
    finally { setProses(false); }
  };

  const setujui = async () => {
    const ok = await confirmDialog({
      title: `Setujui insentif ${namaBulanPanjang(periode)}?`,
      body: `Total ${rupiah(batch?.total)} dijurnal bertanggal ${formatDateID(batch?.sampai)} dan menunggu dicairkan Keuangan.`,
      confirmLabel: 'Setujui',
    });
    if (!ok) return;
    setProses(true);
    try {
      const b = await apiFetch(`/marketing/incentive/batch/${periode}/setujui`, {
        method: 'POST', body: { versi_hitung: batch?.versi_hitung || null },
      });
      setBatch(b);
      toast.success(`Insentif ${namaBulanPanjang(periode)} disetujui${b.je_number ? ` · jurnal ${b.je_number}` : ''}.`);
    } catch (e) { toast.error(e.message); muat(); }
    finally { setProses(false); }
  };

  const lepas = async () => {
    setProses(true);
    try {
      const r = await apiFetch(`/marketing/incentive/batch/${periode}/lepas`, { method: 'POST', body: { baris_ids: [] } });
      toast.success(`${r.dilepas} baris dilepas — siap dicairkan Keuangan pada tanggal cair.`);
      muat();
    } catch (e) { toast.error(e.message); }
    finally { setProses(false); }
  };

  const status = batch?.status || 'belum';
  const penerima = ringkasPerPenerima(batch?.baris);
  const [y, m] = periode.split('-').map(Number);
  const st = LABEL_STATUS_BATCH[status] || LABEL_STATUS_BATCH.belum;

  return (
    <PageLayout
      testId="insentif-perhitungan"
      title="Perhitungan insentif"
      subtitle="Satu bulan Marketing: hitung sesudah bulannya selesai, lalu setujui."
      filters={(
        <div className="flex items-center gap-1">
          <Button variant="outline" size="icon" onClick={() => setPeriode((p) => addMonthsYM(p, -1))}
            title="Bulan sebelumnya" aria-label="Bulan sebelumnya" data-testid="insentif-bulan-sebelum"><ChevronLeft /></Button>
          <span className="min-w-[128px] text-center leading-tight" data-testid="insentif-periode">
            <span className="block text-sm font-semibold">{namaBulanPanjang(periode)}</span>
            <span className="block text-xs text-muted-foreground">{labelRentangBulanMarketing(y, m)}</span>
          </span>
          <Button variant="outline" size="icon" onClick={() => setPeriode((p) => addMonthsYM(p, 1))}
            title="Bulan berikutnya" aria-label="Bulan berikutnya" data-testid="insentif-bulan-sesudah"><ChevronRight /></Button>
        </div>
      )}
      tools={(
        <>
          <TombolUnduh namaBerkas={`insentif-marketing-${periode}`} namaLembar="Insentif" baris={batch?.baris || []}
            testId="insentif-unduh"
            kolom={[
              { label: 'Penerima', nilai: (r) => r.penerima_nama },
              { label: 'Jenis', nilai: (r) => LABEL_JENIS_BARIS[r.jenis] },
              { label: 'Toko / kreator', nilai: (r) => r.toko_nama || r.penerima_nama },
              { label: 'Skema', nilai: (r) => r.skema_nama },
              { label: 'Koreksi bulan', nilai: (r) => (r.koreksi_dari ? namaBulanPanjang(r.koreksi_dari) : '') },
              { label: 'Omzet setelah retur', nilai: (r) => r.dasar?.omzet_setelah_retur ?? '' },
              { label: 'Target omzet', nilai: (r) => r.dasar?.target_omzet ?? '' },
              { label: 'Capaian %', nilai: (r) => r.dasar?.capaian_omzet_pct ?? '' },
              { label: 'Nominal', nilai: (r) => r.nominal },
            ]} />
          <Button variant="outline" size="icon" onClick={muat} title="Muat ulang" aria-label="Muat ulang"
            data-testid="insentif-muat-ulang"><RefreshCw /></Button>
        </>
      )}
      actions={(
        <>
          {bolehHitung && status !== 'disetujui' && (
            <Button variant={status === 'draf' ? 'outline' : 'default'} onClick={hitung} disabled={proses}
              data-testid="insentif-hitung">
              <Calculator /> {status === 'draf' ? 'Hitung ulang' : 'Hitung'}
            </Button>
          )}
          {bolehSetujui && status === 'draf' && (
            <Button onClick={setujui} disabled={proses} data-testid="insentif-setujui">
              <CheckCircle2 /> Setujui
            </Button>
          )}
          {bolehSetujui && status === 'disetujui' && jumlahDitahan(batch) > 0 && (
            <Button variant="outline" onClick={lepas} disabled={proses} data-testid="insentif-lepas">
              <Unlock /> Lepas tahan ({jumlahDitahan(batch)})
            </Button>
          )}
          {bolehBatal && status === 'disetujui' && (
            <Button variant="outline" disabled={proses} data-testid="insentif-batal-setuju"
              onClick={() => batalkanPersetujuan({ jenis: 'marketing-insentif', id: batch.id }).then((r) => { if (r) muat(); })}>
              <Undo2 /> Batalkan persetujuan
            </Button>
          )}
        </>
      )}
      summary={(
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4" data-konten-utama="">
            <StatTile label="Total insentif" value={rupiah(batch?.total)} sub={`${namaBulanPanjang(periode)}`} />
            <StatTile label="Penerima" value={String(penerima.length)} sub={`${(batch?.baris || []).length} baris`} />
            <StatTile label="Status" value={st.pendek} accent={st.tone === 'success' ? 'success' : st.tone === 'warning' ? 'warning' : 'default'}
              sub={batch?.disetujui_oleh_nama ? `disetujui ${batch.disetujui_oleh_nama}`
                : batch?.dihitung_oleh_nama ? `menunggu persetujuan · dihitung ${batch.dihitung_oleh_nama}` : 'tekan Hitung sesudah bulan selesai'} />
            <StatTile label="Jurnal" value={batch?.je_number ? 'Sudah dijurnal' : '—'}
              sub={batch?.je_number ? `${batch.je_number} · ${formatDateID(batch.sampai)}` : 'dibuat saat disetujui'} />
          </div>
          {(batch?.peringatan || []).length > 0 && (
            <Notice tone="warning" title="Perlu diperiksa sebelum disetujui" testId="insentif-peringatan">
              <ul className="list-disc space-y-1 pl-5">
                {batch.peringatan.map((p) => <li key={p}>{p}</li>)}
              </ul>
            </Notice>
          )}
        </div>
      )}
    >
      <TabelData
        testId="insentif-penerima"
        baris={memuat ? [] : penerima}
        kunci={(p) => p.penerima_id}
        onKlikBaris={(p) => setBuka((b) => (b === p.penerima_id ? null : p.penerima_id))}
        rincian={(p) => (buka === p.penerima_id ? <RincianPenerima baris={p.baris} /> : null)}
        kosong={(
          <EmptyState title={memuat ? 'Memuat…' : status === 'belum' ? 'Belum dihitung' : 'Tidak ada insentif bulan ini'}
            description={status === 'belum' ? 'Tekan Hitung sesudah bulan Marketing ini selesai.' : 'Tidak ada skema yang menghasilkan insentif.'} />
        )}
        kolom={[
          { kunci: 'nama', label: 'Penerima', hp: 'judul' },
          { kunci: 'jenis', label: 'Jenis', hp: 'keterangan', isi: (p) => (p.jenis === 'kreator' ? 'Kreator' : 'Staf') },
          { kunci: 'rincian', label: 'Rincian', isi: (p) => p.baris.map((b) => b.toko_nama || LABEL_JENIS_BARIS[b.jenis]).join(', ') },
          { kunci: 'total', label: 'Total', rata: 'kanan', isi: (p) => <span className="tabular-nums">{rupiah(p.total)}</span> },
        ]}
      />
    </PageLayout>
  );
}
