/**
 * Daftar periksa tutup buku — keputusan owner B9a (30 Nov 2026), di layar Akrual & Tutup Buku › Tutup buku.
 *
 * Aturan owner: buku ikut bulan kalender; tanggal 1 tiap divisi menyerahkan laporan + bukti ke Accounting, tanggal 2–5
 * Accounting mencocokkan rekening koran dan menyelesaikan laporan bulanan. Panel ini menampilkan, per CV per bulan:
 *   • 10 pemeriksaan otomatis (dihitung server saat dibaca — `core/tutup_buku.py`): Beres / Belum beres / Tidak ada data
 *     (modul yang belum pernah dipakai tidak menahan), dengan tautan ke menu tempat memperbaikinya;
 *   • tanda "laporan + bukti diterima" per divisi (dicatat Accounting: siapa & kapan);
 *   • riwayat periode (ditutup / dibuka lagi / dikunci, termasuk alasan bila ditutup dengan daftar belum lengkap).
 * Menutup bulan yang daftarnya belum lengkap tetap boleh, tetapi wajib alasan (`mintaTutup`).
 */
import { useCallback, useEffect, useState } from 'react';
import { ArrowRight, ClipboardCheck } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Textarea } from '@/components/ui/textarea';
import { Skeleton } from '@/components/ui/skeleton';
import FormPopup, { Isian } from '@/components/ui/form-popup';
import { confirmDialog } from '@/components/ui/confirm-dialog';
import { apiFetch, ApiError } from '@/lib/apiFetch';
import { formatDateID, formatDateTimeID } from '@/lib/format';
import { useCv } from '@/lib/entitas';
import { DetailPanel } from '../layout/PageLayout';
import { Notice, StatusBadge } from '../moduleAtoms';

const HASIL = {
  ok: { label: 'Beres', tone: 'success' },
  belum: { label: 'Belum beres', tone: 'warning' },
  kosong: { label: 'Tidak ada data', tone: 'muted' },
};
const AKSI_RIWAYAT = { tutup: 'Ditutup', buka: 'Dibuka lagi', kunci: 'Dikunci final' };
const BULAN = ['Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni', 'Juli', 'Agustus', 'September', 'Oktober', 'November', 'Desember'];
const labelBulan = (kode) => { const [y, m] = String(kode || '').split('-'); return `${BULAN[Number(m) - 1] || m} ${y}`; };

const pesanGalat = (e, cadangan) => (e instanceof ApiError && typeof e.detail === 'string' ? e.detail : cadangan);

export const muatDaftarPeriksa = (kode) => apiFetch(`/rahaza/periods/${encodeURIComponent(kode)}/daftar-periksa`);

/** "7 dari 10 pemeriksaan beres · 3 tidak ada data · 4 dari 6 divisi menyerahkan bukti". */
export function ringkasDaftar(dp) {
  const r = dp?.ringkas || {};
  return [
    `${r.periksa_beres || 0} dari ${r.periksa_total || 0} pemeriksaan beres`,
    r.periksa_kosong ? `${r.periksa_kosong} tidak ada data` : null,
    `${r.divisi_diterima || 0} dari ${r.divisi_total || 0} divisi menyerahkan bukti`,
  ].filter(Boolean).join(' · ');
}

/** Satu baris riwayat periode untuk dibaca staf. */
export function teksRiwayat(h) {
  const dasar = `${AKSI_RIWAYAT[h?.aksi] || h?.aksi || ''} ${formatDateTimeID(h?.pada)} · ${h?.oleh_nama || '-'}`;
  if (h?.aksi !== 'tutup') return dasar;
  if (h.lengkap) return `${dasar} — daftar periksa lengkap`;
  const belum = (h.belum || []).join(', ');
  return `${dasar} — daftar periksa belum lengkap${belum ? ` (${belum})` : ''}. Alasan: ${h.alasan || '-'}`;
}

/**
 * Konfirmasi sebelum menutup periode. Lengkap → konfirmasi biasa; belum lengkap → wajib alasan (≥ 5 huruf).
 * Hasil: `null` (batal) atau isi permintaan untuk POST /close (`{}` atau `{ alasan }`). Server memeriksa ulang.
 */
export async function mintaTutup(kode) {
  const label = labelBulan(kode);
  let dp = null;
  try { dp = await muatDaftarPeriksa(kode); } catch { dp = null; }
  if (dp?.lengkap) {
    const ok = await confirmDialog({ title: `Tutup periode ${label}?`, confirmLabel: 'Tutup',
      body: 'Daftar periksa lengkap. Setelah ditutup, jurnal bertanggal bulan ini ditolak.' });
    return ok ? {} : null;
  }
  const kurang = dp?.kurang || [];
  const alasan = await confirmDialog({
    title: `Tutup ${label} dengan daftar periksa belum lengkap?`,
    body: (kurang.length ? `Belum beres: ${kurang.join(', ')}. ` : 'Daftar periksa tidak bisa dimuat. ')
      + 'Periode tetap bisa ditutup; alasan Anda disimpan di riwayat periode.',
    input: { label: 'Alasan menutup sekarang', minLength: 5,
      placeholder: 'mis. bukti Kas menyusul, laporan bulanan harus dikirim hari ini' },
    confirmLabel: 'Tutup dengan alasan',
  });
  return alasan ? { alasan } : null;
}

function buka(onNavigate, modul, tab) {
  if (tab) {
    try { sessionStorage.setItem(`hub_tab_${modul}`, tab); } catch { /* penyimpanan diblokir */ }
  }
  onNavigate?.(modul);
}

function TabelPemeriksaan({ items, onNavigate }) {
  return (
    <Table className="min-w-0" data-testid="dp-pemeriksaan">
      <TableHeader>
        <TableRow>
          <TableHead className="hidden w-8 sm:table-cell">No</TableHead>
          <TableHead>Pemeriksaan</TableHead>
          <TableHead>Hasil</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {items.map((i) => {
          const h = HASIL[i.status] || HASIL.kosong;
          const tautan = onNavigate ? (i.tautan || []) : [];
          return (
            <TableRow key={i.kode} data-testid={`dp-item-${i.kode}`}>
              <TableCell className="hidden tabular-nums text-muted-foreground sm:table-cell">{i.no}</TableCell>
              <TableCell className="min-w-[12rem]">
                <span className="font-medium text-foreground">{i.judul}</span>
                <span className="block text-xs text-muted-foreground">{i.keterangan}</span>
                {i.petunjuk && <span className="block text-xs text-muted-foreground">{i.petunjuk}</span>}
                {tautan.length > 0 && (
                  <span className="flex flex-wrap gap-x-3">
                    {tautan.map((t) => (
                      <Button key={`${t.modul}-${t.tab || ''}`} variant="link" size="sm" className="h-auto p-0"
                        onClick={() => buka(onNavigate, t.modul, t.tab)}>
                        {t.label}<ArrowRight />
                      </Button>
                    ))}
                  </span>
                )}
              </TableCell>
              <TableCell className="whitespace-nowrap align-top">
                <StatusBadge status={i.status} tone={h.tone} label={h.label} testId={`dp-hasil-${i.kode}`} />
              </TableCell>
            </TableRow>
          );
        })}
      </TableBody>
    </Table>
  );
}

function TabelDivisi({ divisi, terkunci, onCatat, onBatal }) {
  return (
    <Table className="min-w-0" data-testid="dp-divisi">
      <TableHeader>
        <TableRow>
          <TableHead>Divisi</TableHead>
          <TableHead>Laporan + bukti</TableHead>
          <TableHead className="hidden sm:table-cell">Dicatat</TableHead>
          <TableHead className="hidden md:table-cell">Catatan</TableHead>
          <TableHead className="text-right"><span className="sr-only">Aksi</span></TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {divisi.map((d) => (
          <TableRow key={d.kode} data-testid={`dp-divisi-${d.kode}`}>
            <TableCell className="font-medium whitespace-nowrap">{d.label}</TableCell>
            <TableCell className="whitespace-nowrap">
              <StatusBadge status={d.diterima ? 'completed' : 'pending'} tone={d.diterima ? 'success' : 'muted'}
                label={d.diterima ? 'Diterima' : 'Belum diterima'} />
            </TableCell>
            <TableCell className="hidden sm:table-cell text-sm text-muted-foreground whitespace-nowrap">
              {d.dicatat_pada ? `${formatDateTimeID(d.dicatat_pada)} · ${d.dicatat_oleh_nama || '-'}` : '—'}
            </TableCell>
            <TableCell className="hidden md:table-cell text-sm text-muted-foreground">{d.catatan || '—'}</TableCell>
            <TableCell className="whitespace-nowrap text-right">
              {!terkunci && (d.diterima ? (
                <Button size="sm" variant="outline" onClick={() => onBatal(d)} data-testid={`dp-batal-${d.kode}`}>Batalkan tanda</Button>
              ) : (
                <Button size="sm" variant="outline" onClick={() => onCatat(d)} data-testid={`dp-catat-${d.kode}`}>Catat diterima</Button>
              ))}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

export default function DaftarPeriksaPanel({ periodCode, onNavigate, versi = 0 }) {
  const cvCtx = useCv();
  const cv = cvCtx?.cv || '';
  const gabungan = cv === 'ALL';
  const [dp, setDp] = useState(null);
  const [memuat, setMemuat] = useState(false);
  const [galat, setGalat] = useState('');
  const [tanda, setTanda] = useState(null);
  const [catatan, setCatatan] = useState('');
  const [menyimpan, setMenyimpan] = useState(false);
  const [galatTanda, setGalatTanda] = useState('');

  // `cv` ikut kunci: ganti CV di Portal Keuangan → daftar CV itu dimuat ulang (header X-CV dikirim otomatis).
  const muat = useCallback(async () => {
    if (!periodCode || cv === 'ALL') return;
    setMemuat(true);
    setGalat('');
    try {
      setDp(await muatDaftarPeriksa(periodCode));
    } catch (e) {
      setDp(null);
      if (!(e instanceof ApiError) || e.status !== 401) setGalat(pesanGalat(e, 'Daftar periksa gagal dimuat.'));
    } finally {
      setMemuat(false);
    }
  }, [periodCode, cv]);
  useEffect(() => { muat(); }, [muat, versi]);

  const simpanTanda = async (d, diterima, isi = '') => {
    await apiFetch(`/rahaza/periods/${encodeURIComponent(periodCode)}/daftar-periksa/divisi/${encodeURIComponent(d.kode)}`,
      { method: 'PUT', body: { diterima, catatan: isi } });
    await muat();
  };
  const catat = async () => {
    setMenyimpan(true);
    setGalatTanda('');
    try {
      await simpanTanda(tanda, true, catatan.trim());
      toast.success(`Laporan + bukti ${tanda.label} tercatat diterima`);
      setTanda(null);
    } catch (e) {
      setGalatTanda(pesanGalat(e, 'Gagal menyimpan tanda.'));
    } finally {
      setMenyimpan(false);
    }
  };
  const batal = async (d) => {
    if (!(await confirmDialog({ title: `Batalkan tanda ${d.label}?`, confirmLabel: 'Batalkan tanda', danger: true,
      body: 'Divisi ini kembali tercatat belum menyerahkan bukti. Perubahannya tetap tercatat di riwayat.' }))) return;
    try {
      await simpanTanda(d, false);
      toast.success(`Tanda ${d.label} dibatalkan`);
    } catch (e) {
      toast.error(pesanGalat(e, 'Gagal membatalkan tanda.'));
    }
  };

  if (!periodCode) return null;
  if (gabungan) {
    return (
      <Notice tone="info" icon={ClipboardCheck} title="Daftar periksa tutup buku dibuat per CV" testId="dp-gabungan">
        Pilih CV Dewi Aditya atau CV Sukma untuk melihat dan mengisi daftar periksanya.
      </Notice>
    );
  }
  const t = dp?.target;
  const riwayat = [...(dp?.riwayat || [])].reverse().slice(0, 10);
  return (
    <DetailPanel testId="daftar-periksa"
      title={`Daftar periksa ${dp?.label || labelBulan(periodCode)}${dp?.entity_label ? ` · ${dp.entity_label}` : ''}`}
      description={t ? `Bukti divisi paling lambat ${formatDateID(t.serah_divisi)} · tutup paling lambat ${formatDateID(t.tutup)}` : undefined}
      actions={dp && (
        <StatusBadge status={dp.lengkap ? 'completed' : 'pending'} tone={dp.lengkap ? 'success' : 'warning'}
          label={dp.lengkap ? 'Lengkap' : 'Belum lengkap'} testId="dp-status" />
      )}>
      {memuat && !dp ? <Skeleton className="h-40" /> : galat ? (
        <Notice tone="danger" testId="dp-galat">{galat}</Notice>
      ) : dp && (
        <>
          <p className="text-sm text-muted-foreground" data-testid="dp-ringkas">{ringkasDaftar(dp)}</p>
          {t && (t.tutup_lewat || t.serah_lewat) && (
            <Notice tone={t.tutup_lewat ? 'danger' : 'warning'} testId="dp-terlambat">
              {t.tutup_lewat
                ? `Target tutup ${formatDateID(t.tutup)} sudah lewat dan periode ini belum ditutup.`
                : `Target serah bukti divisi ${formatDateID(t.serah_divisi)} sudah lewat; ${dp.ringkas.divisi_total - dp.ringkas.divisi_diterima} divisi belum menyerahkan.`}
            </Notice>
          )}
          <p className="text-sm font-semibold text-foreground">Pemeriksaan otomatis</p>
          <TabelPemeriksaan items={dp.items || []} onNavigate={onNavigate} />
          <p className="text-sm font-semibold text-foreground">Laporan & bukti divisi</p>
          <TabelDivisi divisi={dp.divisi || []} terkunci={dp.status_periode === 'locked'}
            onCatat={(d) => { setCatatan(''); setGalatTanda(''); setTanda(d); }} onBatal={batal} />
          {riwayat.length > 0 && (
            <div data-testid="dp-riwayat">
              <p className="text-sm font-semibold text-foreground">Riwayat periode</p>
              <ul className="mt-1 space-y-1 text-sm text-muted-foreground">
                {riwayat.map((h, k) => <li key={`${h.aksi}-${k}`}>{teksRiwayat(h)}</li>)}
              </ul>
            </div>
          )}
        </>
      )}
      <FormPopup open={!!tanda} onClose={() => setTanda(null)} judul={`Laporan + bukti ${tanda?.label || ''} diterima`}
        keterangan="Dicatat atas nama Anda beserta tanggal dan jamnya." onSimpan={catat} labelSimpan="Catat diterima"
        menyimpan={menyimpan} galat={galatTanda} testId="dp-tanda-popup">
        <Isian label="Catatan" htmlFor="dp-catatan" petunjuk="Boleh kosong — mis. apa saja yang diterima.">
          <Textarea id="dp-catatan" rows={3} value={catatan} onChange={(e) => setCatatan(e.target.value)}
            placeholder="mis. laporan stok + foto opname" data-testid="dp-catatan" />
        </Isian>
      </FormPopup>
    </DetailPanel>
  );
}
