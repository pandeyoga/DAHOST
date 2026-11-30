/**
 * Daftar periksa tutup buku — keputusan owner B9a (30 Nov 2026), di layar Akrual & Tutup Buku › Tutup buku.
 *
 * Aturan owner: buku ikut bulan kalender; tanggal 1 tiap divisi menyerahkan laporan + bukti ke Accounting, tanggal 2–5
 * Accounting mencocokkan rekening koran dan menyelesaikan laporan bulanan. Panel ini menampilkan, per CV per bulan:
 *   • 10 pemeriksaan otomatis (dihitung server saat dibaca — `core/tutup_buku.py`): Beres / Belum beres / Tidak ada data
 *     (modul yang belum pernah dipakai tidak menahan), dengan tautan ke menu tempat memperbaikinya;
 *   • tanda per divisi: "laporan + bukti diterima" atau "tidak berlaku" (mis. Marketing di CV Sukma) — keduanya dihitung
 *     beres; dicatat Accounting (siapa & kapan);
 *   • riwayat periode (ditutup / dibuka lagi / dikunci, termasuk alasan bila ditutup dengan daftar belum lengkap).
 * Menutup bulan yang daftarnya belum lengkap tetap boleh, tetapi wajib alasan (`mintaTutup`).
 * Kedua daftar memakai TabelData: tabel di layar lebar, kartu di HP (tanpa geser samping).
 */
import { useCallback, useEffect, useState } from 'react';
import { ArrowRight, ClipboardCheck } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import TabelData from '@/components/ui/tabel-data';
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
const SERAH = {
  diterima: { label: 'Diterima', tone: 'success' },
  tidak_berlaku: { label: 'Tidak berlaku', tone: 'muted' },
  belum: { label: 'Belum diterima', tone: 'warning' },
};
const statusSerah = (d) => (SERAH[d?.status] ? d.status : (d?.diterima ? 'diterima' : 'belum'));
const BULAN = ['Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni', 'Juli', 'Agustus', 'September', 'Oktober', 'November', 'Desember'];
const labelBulan = (kode) => { const [y, m] = String(kode || '').split('-'); return `${BULAN[Number(m) - 1] || m} ${y}`; };

const pesanGalat = (e, cadangan) => (e instanceof ApiError && typeof e.detail === 'string' ? e.detail : cadangan);

export const muatDaftarPeriksa = (kode) => apiFetch(`/rahaza/periods/${encodeURIComponent(kode)}/daftar-periksa`);

/** "7 dari 10 pemeriksaan beres · 3 tidak ada data · 5 dari 6 divisi beres (4 diterima, 1 tidak berlaku)". */
export function ringkasDaftar(dp) {
  const r = dp?.ringkas || {};
  const beres = r.divisi_beres ?? r.divisi_diterima ?? 0;
  const tb = r.divisi_tidak_berlaku || 0;
  return [
    `${r.periksa_beres || 0} dari ${r.periksa_total || 0} pemeriksaan beres`,
    r.periksa_kosong ? `${r.periksa_kosong} tidak ada data` : null,
    tb ? `${beres} dari ${r.divisi_total || 0} divisi beres (${r.divisi_diterima || 0} diterima, ${tb} tidak berlaku)`
      : `${beres} dari ${r.divisi_total || 0} divisi menyerahkan bukti`,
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

// Teks panjang dibatasi lebarnya supaya tabel (TabelData: lebar = isi) tidak melebar di layar sedang; di HP baris = kartu.
const TEKS = 'block whitespace-normal max-w-[26rem] lg:max-w-[44rem]';

function TabelPemeriksaan({ items, onNavigate }) {
  const lencana = (i) => {
    const h = HASIL[i.status] || HASIL.kosong;
    return <StatusBadge status={i.status} tone={h.tone} label={h.label} testId={`dp-hasil-${i.kode}`} />;
  };
  const kolom = [
    { kunci: 'no', label: 'No', lebar: 'w-8', hp: false,
      isi: (i) => <span className="tabular-nums text-muted-foreground">{i.no}</span> },
    { kunci: 'pemeriksaan', label: 'Pemeriksaan', hp: 'judul', isi: (i) => {
      const tautan = onNavigate ? (i.tautan || []) : [];
      return (
        <span className={TEKS}>
          <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <span className="font-medium text-foreground">{i.judul}</span>
            <span className="md:hidden">{lencana(i)}</span>
          </span>
          <span className="block text-xs font-normal text-muted-foreground">{i.keterangan}</span>
          {i.petunjuk && <span className="block text-xs font-normal text-muted-foreground">{i.petunjuk}</span>}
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
        </span>
      );
    } },
    { kunci: 'hasil', label: 'Hasil', hp: false, isi: lencana },
  ];
  return <TabelData kolom={kolom} baris={items} kunci={(i) => i.kode} testId="dp-pemeriksaan" />;
}

function TabelDivisi({ divisi, terkunci, onCatat, onBatal }) {
  const lencana = (d) => {
    const st = SERAH[statusSerah(d)];
    return <StatusBadge status={statusSerah(d)} tone={st.tone} label={st.label} />;
  };
  const kosongLebar = <span className="hidden md:inline">—</span>;
  const kolom = [
    { kunci: 'divisi', label: 'Divisi', hp: 'judul', isi: (d) => (
      <span className="flex flex-wrap items-center gap-2">
        <span className="whitespace-nowrap font-medium">{d.label}</span>
        <span className="md:hidden">{lencana(d)}</span>
      </span>
    ) },
    { kunci: 'status', label: 'Laporan + bukti', hp: false, isi: lencana },
    { kunci: 'dicatat', label: 'Dicatat', hp: 'keterangan', isi: (d) => (d.dicatat_pada
      ? <span className="whitespace-nowrap text-muted-foreground">{formatDateTimeID(d.dicatat_pada)} · {d.dicatat_oleh_nama || '-'}</span>
      : kosongLebar) },
    { kunci: 'catatan', label: 'Catatan', hp: 'keterangan', isi: (d) => (d.catatan
      ? <span className="block max-w-[20rem] whitespace-normal text-muted-foreground">{d.catatan}</span> : kosongLebar) },
    { kunci: 'aksi', label: <span className="sr-only">Aksi</span>, hp: 'aksi', rata: 'kanan', isi: (d) => (terkunci ? null
      : statusSerah(d) === 'belum' ? (
        <span className="inline-flex flex-wrap justify-end gap-2">
          <Button size="sm" variant="outline" onClick={() => onCatat(d, 'diterima')} data-testid={`dp-catat-${d.kode}`}>Catat diterima</Button>
          <Button size="sm" variant="outline" onClick={() => onCatat(d, 'tidak_berlaku')} data-testid={`dp-tb-${d.kode}`}>Tidak berlaku</Button>
        </span>
      ) : (
        <Button size="sm" variant="outline" onClick={() => onBatal(d)} data-testid={`dp-batal-${d.kode}`}>Batalkan tanda</Button>
      )) },
  ];
  return <TabelData kolom={kolom} baris={divisi} kunci={(d) => d.kode} testId="dp-divisi" />;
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

  const simpanTanda = async (d, status, isi = '') => {
    await apiFetch(`/rahaza/periods/${encodeURIComponent(periodCode)}/daftar-periksa/divisi/${encodeURIComponent(d.kode)}`,
      { method: 'PUT', body: { status, catatan: isi } });
    await muat();
  };
  const catat = async () => {
    setMenyimpan(true);
    setGalatTanda('');
    try {
      await simpanTanda(tanda.divisi, tanda.status, catatan.trim());
      toast.success(tanda.status === 'diterima' ? `Laporan + bukti ${tanda.divisi.label} tercatat diterima`
        : `${tanda.divisi.label} tercatat tidak berlaku bulan ini`);
      setTanda(null);
    } catch (e) {
      setGalatTanda(pesanGalat(e, 'Gagal menyimpan tanda.'));
    } finally {
      setMenyimpan(false);
    }
  };
  const batal = async (d) => {
    if (!(await confirmDialog({ title: `Batalkan tanda ${d.label}?`, confirmLabel: 'Batalkan tanda', danger: true,
      body: 'Divisi ini kembali tercatat belum beres. Perubahannya tetap tercatat di riwayat.' }))) return;
    try {
      await simpanTanda(d, 'belum');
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
                : `Target serah bukti divisi ${formatDateID(t.serah_divisi)} sudah lewat; ${dp.ringkas.divisi_total - (dp.ringkas.divisi_beres ?? dp.ringkas.divisi_diterima)} divisi belum menyerahkan.`}
            </Notice>
          )}
          <p className="text-sm font-semibold text-foreground">Pemeriksaan otomatis</p>
          <TabelPemeriksaan items={dp.items || []} onNavigate={onNavigate} />
          <p className="text-sm font-semibold text-foreground">Laporan & bukti divisi</p>
          <TabelDivisi divisi={dp.divisi || []} terkunci={dp.status_periode === 'locked'}
            onCatat={(d, status) => { setCatatan(''); setGalatTanda(''); setTanda({ divisi: d, status }); }} onBatal={batal} />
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
      <FormPopup open={!!tanda} onClose={() => setTanda(null)} testId="dp-tanda-popup"
        judul={tanda?.status === 'tidak_berlaku' ? `${tanda?.divisi?.label || ''} tidak berlaku bulan ini`
          : `Laporan + bukti ${tanda?.divisi?.label || ''} diterima`}
        keterangan={tanda?.status === 'tidak_berlaku'
          ? 'Divisi ini tidak punya laporan untuk CV ini bulan ini. Dicatat atas nama Anda beserta tanggal dan jamnya.'
          : 'Dicatat atas nama Anda beserta tanggal dan jamnya.'}
        onSimpan={catat} labelSimpan={tanda?.status === 'tidak_berlaku' ? 'Catat tidak berlaku' : 'Catat diterima'}
        menyimpan={menyimpan} galat={galatTanda}>
        <Isian label="Catatan" htmlFor="dp-catatan"
          petunjuk={tanda?.status === 'tidak_berlaku' ? 'Boleh kosong — mis. alasannya.' : 'Boleh kosong — mis. apa saja yang diterima.'}>
          <Textarea id="dp-catatan" rows={3} value={catatan} onChange={(e) => setCatatan(e.target.value)}
            placeholder={tanda?.status === 'tidak_berlaku' ? 'mis. toko marketplace milik CV Dewi Aditya' : 'mis. laporan stok + foto opname'}
            data-testid="dp-catatan" />
        </Isian>
      </FormPopup>
    </DetailPanel>
  );
}
