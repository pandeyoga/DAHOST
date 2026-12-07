/**
 * Insentif & bonus › Pencairan — keputusan pengguna 7 Des 2026: insentif dibayar TERPISAH dari gaji oleh Keuangan.
 * Tabel per penerima (siap · di bawah minimum · minus dibawa · ditahan · belum jatuh tempo) dengan rincian baris di
 * bawah barisnya; "Cairkan" hanya untuk pemegang centang Pembayaran & Pencairan Uang (formulir pendek: tanggal cair +
 * rekening). Riwayat pencairan + "Batalkan pencairan" (jurnal pembalik, baris kembali menunggu).
 * Dibuka juga dari Portal Keuangan (menu yang sama).
 */
import { useCallback, useEffect, useState } from 'react';
import { RefreshCw, Undo2, Wallet } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import TabelData from '@/components/ui/tabel-data';
import TombolUnduh from '@/components/ui/tombol-unduh';
import FormPopup, { Isian } from '@/components/ui/form-popup';
import { confirmDialog } from '@/components/ui/confirm-dialog';
import { apiFetch } from '@/lib/apiFetch';
import { formatDateID } from '@/lib/format';
import { namaBulanPanjang, todayWIB } from '@/lib/waktu';
import { punyaCentang } from '@/lib/rbac';
import TanggalTransaksiIsian from '../TanggalTransaksiIsian';
import CashAccountSelect, { usePaymentCashAccounts } from '../SdmCashAccountSelect';
import PageLayout from '../layout/PageLayout';
import { EmptyState, Notice, StatTile, StatusBadge } from '../moduleAtoms';
import { LABEL_JENIS_BARIS, LABEL_PPH, LABEL_STATUS_PENERIMA, bolehCair, rupiah } from './insentifMarketing';

function RincianBaris({ p }) {
  if (!p.baris?.length) {
    return (
      <p className="py-2 text-sm text-muted-foreground">
        {p.status === 'ditahan' ? `${p.ditahan} baris ditahan — lepas di tab Perhitungan (centang Setujui).`
          : p.jatuh_tempo ? `Jatuh tempo ${formatDateID(p.jatuh_tempo)}.` : 'Tidak ada baris jatuh tempo.'}
      </p>
    );
  }
  return (
    <ul className="divide-y text-sm">
      {p.baris.map((b) => (
        <li key={b.id} className="flex items-start justify-between gap-3 py-2">
          <span>
            <span className="font-medium">{namaBulanPanjang(b.periode)}</span>
            <span className="text-muted-foreground">
              {` · ${b.toko_nama || LABEL_JENIS_BARIS[b.jenis]}`}{b.koreksi_dari ? ` · koreksi ${namaBulanPanjang(b.koreksi_dari)}` : ''}
              {` · PPh 21: ${LABEL_PPH[b.pph21_mode] || b.pph21_mode}`}
            </span>
          </span>
          <span className="shrink-0 tabular-nums">{rupiah(b.nominal)}</span>
        </li>
      ))}
    </ul>
  );
}

function FormCair({ penerima, onClose, onDone }) {
  const [tanggal, setTanggal] = useState(todayWIB());
  const [rekening, setRekening] = useState('');
  const [menyimpan, setMenyimpan] = useState(false);
  const { accounts, loaded } = usePaymentCashAccounts(null, 'DA');
  const potong = (penerima.baris || []).some((b) => b.pph21_mode === 'potong_saat_cair');

  const simpan = async () => {
    if (!rekening) { toast.error('Pilih rekening pembayar.'); return; }
    setMenyimpan(true);
    try {
      const r = await apiFetch('/marketing/incentive/pencairan', {
        method: 'POST', body: {
          penerima_id: penerima.penerima_id, tanggal, cash_account_id: rekening,
          harap_bruto: penerima.bruto, harap_baris_ids: (penerima.baris || []).map((b) => b.id),
        },
      });
      toast.success(`${r.nomor}: ${penerima.nama} dibayar ${rupiah(r.neto)}${r.pph21 ? ` (PPh 21 ${rupiah(r.pph21)})` : ''}.`);
      onDone();
    } catch (e) { toast.error(e.message); if (e.status === 409) onDone(); }
    finally { setMenyimpan(false); }
  };

  return (
    <FormPopup open onClose={onClose} judul={`Cairkan insentif ${penerima.nama}`}
      keterangan={`Bruto ${rupiah(penerima.bruto)} dari ${penerima.baris.length} baris · PPh 21 ${rupiah(penerima.pph21_perkiraan)}`
        + ` · ditransfer ${rupiah(penerima.neto_perkiraan ?? penerima.bruto)}. ${potong
          ? 'PPh 21 dipotong saat cair (perkiraan; gaji bulan pajaknya menghitung akhir).' : 'Tanpa potongan saat cair.'}`}
      onSimpan={simpan} menyimpan={menyimpan} labelSimpan="Cairkan" testId="form-cair-insentif">
      <TanggalTransaksiIsian value={tanggal} onChange={setTanggal} testId="cair-tanggal" />
      <Isian label="Rekening pembayar" wajib>
        <CashAccountSelect accounts={accounts} loaded={loaded} value={rekening} onChange={setRekening} entity="DA"
          testId="cair-rekening" />
      </Isian>
    </FormPopup>
  );
}

export default function InsentifPencairan() {
  const [data, setData] = useState({ penerima: [], riwayat: [], setelan: {} });
  const [memuat, setMemuat] = useState(true);
  const [buka, setBuka] = useState(null);
  const [cair, setCair] = useState(null);
  const bolehBayar = punyaCentang(null, 'mod.fin_pencairan.approve');

  const muat = useCallback(async () => {
    setMemuat(true);
    try { setData(await apiFetch('/marketing/incentive/pencairan')); }
    catch (e) { toast.error(e.message); }
    finally { setMemuat(false); }
  }, []);
  useEffect(() => { muat(); }, [muat]);

  const batal = async (p) => {
    const alasan = await confirmDialog({
      title: `Batalkan pencairan ${p.nomor}?`,
      body: 'Jurnal pencairan dibatalkan dan baris insentif kembali menunggu dicairkan.',
      confirmLabel: 'Batalkan pencairan', danger: true,
      input: { label: 'Alasan (wajib, minimal 10 huruf)', placeholder: 'Mis. salah rekening tujuan', minLength: 10 },
    });
    if (!alasan) return;
    try {
      await apiFetch(`/marketing/incentive/pencairan/${p.id}/batal`, { method: 'POST', body: { alasan } });
      toast.success(`Pencairan ${p.nomor} dibatalkan.`);
      muat();
    } catch (e) { toast.error(e.message); }
  };

  const penerima = data.penerima || [];
  const siap = penerima.filter(bolehCair);
  const dibawa = penerima.filter((p) => p.status === 'minus' || p.status === 'di_bawah_minimum');
  const s = data.setelan || {};

  return (
    <PageLayout
      testId="insentif-pencairan"
      title="Pencairan insentif"
      subtitle={`Jatuh tempo tanggal ${s.tanggal_cair || 5}${s.frekuensi === 'tiap_n_bulan' ? `, tiap ${s.n_bulan} bulan` : ' tiap bulan'}${s.minimum ? ` · minimum ${rupiah(s.minimum)}` : ''}. Dibayar terpisah dari gaji.`}
      tools={(
        <>
          <TombolUnduh namaBerkas="pencairan-insentif-marketing" namaLembar="Pencairan" baris={data.riwayat || []}
            testId="pencairan-unduh"
            kolom={[
              { label: 'Nomor', nilai: (r) => r.nomor }, { label: 'Penerima', nilai: (r) => r.penerima_nama },
              { label: 'Tanggal', nilai: (r) => r.tanggal }, { label: 'Bruto', nilai: (r) => r.bruto },
              { label: 'PPh 21', nilai: (r) => r.pph21 }, { label: 'Neto', nilai: (r) => r.neto },
              { label: 'Jurnal', nilai: (r) => r.je_number }, { label: 'Status', nilai: (r) => r.status },
            ]} />
          <Button variant="outline" size="icon" onClick={muat} title="Muat ulang" aria-label="Muat ulang"><RefreshCw /></Button>
        </>
      )}
      summary={(
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4" data-konten-utama="">
            <StatTile label="Siap dicairkan" value={rupiah(siap.reduce((t, p) => t + p.bruto, 0))} sub={`${siap.length} penerima`} accent="success" />
            <StatTile label="Dibawa" value={String(dibawa.length)} sub="minus atau di bawah minimum" />
            <StatTile label="Ditahan" value={String(penerima.filter((p) => p.status === 'ditahan').length)} sub="menunggu dilepas" />
            <StatTile label="Belum jatuh tempo" value={String(penerima.filter((p) => p.status === 'belum_jatuh_tempo').length)} sub="penerima" />
          </div>
          {!bolehBayar && siap.length > 0 && (
            <Notice tone="info" title="Dicairkan oleh Keuangan">
              Hanya pemegang centang Pembayaran &amp; Pencairan Uang yang bisa mencairkan.
            </Notice>
          )}
        </div>
      )}
    >
      <TabelData
        testId="pencairan-penerima"
        baris={memuat ? [] : penerima}
        kunci={(p) => p.penerima_id}
        onKlikBaris={(p) => setBuka((b) => (b === p.penerima_id ? null : p.penerima_id))}
        rincian={(p) => (buka === p.penerima_id ? <RincianBaris p={p} /> : null)}
        kosong={<EmptyState title={memuat ? 'Memuat…' : 'Tidak ada insentif yang menunggu'}
          description="Insentif muncul di sini sesudah bulannya disetujui." />}
        kolom={[
          { kunci: 'nama', label: 'Penerima', hp: 'judul' },
          { kunci: 'jenis', label: 'Jenis', hp: 'keterangan', isi: (p) => (p.jenis === 'kreator' ? 'Kreator' : 'Staf') },
          { kunci: 'status', label: 'Status', isi: (p) => {
            const st = LABEL_STATUS_PENERIMA[p.status] || {};
            return <StatusBadge tone={st.tone} label={st.label} />;
          } },
          { kunci: 'bruto', label: 'Nominal', rata: 'kanan', isi: (p) => <span className="tabular-nums">{rupiah(p.bruto)}</span> },
          { kunci: 'pph', label: 'PPh 21', rata: 'kanan', isi: (p) => <span className="tabular-nums">{p.pph21_perkiraan ? rupiah(p.pph21_perkiraan) : '—'}</span> },
          { kunci: 'neto', label: 'Ditransfer', rata: 'kanan', isi: (p) => (
            <span className="tabular-nums">{p.status === 'belum_jatuh_tempo' ? `${p.jatuh_tempo ? formatDateID(p.jatuh_tempo) : '—'}` : rupiah(p.neto_perkiraan ?? p.bruto)}</span>
          ) },
          ...(bolehBayar ? [{ kunci: 'aksi', label: '', hp: 'aksi', rata: 'kanan', isi: (p) => (bolehCair(p) ? (
            <Button size="sm" onClick={(e) => { e.stopPropagation(); setCair(p); }} data-testid="cairkan-insentif">
              <Wallet /> Cairkan
            </Button>
          ) : null) }] : []),
        ]}
      />
      <p className="text-sm font-semibold">Riwayat pencairan</p>
      <TabelData
        testId="pencairan-riwayat"
        baris={memuat ? [] : (data.riwayat || [])}
        kosong={<EmptyState title={memuat ? 'Memuat…' : 'Belum ada pencairan'} />}
        kolom={[
          { kunci: 'nomor', label: 'Pencairan', hp: 'judul', isi: (r) => (
            <span>{r.nomor}<span className="block text-xs text-muted-foreground">{r.je_number || ''}</span></span>
          ) },
          { kunci: 'penerima_nama', label: 'Penerima', hp: 'keterangan' },
          { kunci: 'tanggal', label: 'Tanggal', isi: (r) => formatDateID(r.tanggal) },
          { kunci: 'neto', label: 'Dibayar', rata: 'kanan', isi: (r) => (
            <span className="tabular-nums">{rupiah(r.neto)}{r.pph21 ? <span className="block text-xs text-muted-foreground">PPh 21 {rupiah(r.pph21)}</span> : null}</span>
          ) },
          { kunci: 'status', label: 'Status', isi: (r) => (
            <StatusBadge tone={r.status === 'cair' ? 'success' : 'muted'} label={r.status === 'cair' ? 'Dicairkan' : 'Dibatalkan'} />
          ) },
          ...(bolehBayar ? [{ kunci: 'aksi', label: '', hp: 'aksi', rata: 'kanan', isi: (r) => (r.status === 'cair' ? (
            <Button variant="outline" size="sm" onClick={() => batal(r)} data-testid="batal-cair-insentif"><Undo2 /> Batalkan</Button>
          ) : null) }] : []),
        ]}
      />
      {cair && <FormCair penerima={cair} onClose={() => setCair(null)} onDone={() => { setCair(null); muat(); }} />}
    </PageLayout>
  );
}
