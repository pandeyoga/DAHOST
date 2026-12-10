/**
 * Periode Marketing — keputusan pemilik 10 Des 2026 (staf Marketing: "setting anggaran untuk tanggalnya apakah tidak
 * bisa by custom saja … minggu ke-4 dr tgl 28 kita tambahkan sekaligus sampai tgl 30/31"):
 *   • periode anggaran = rentang tanggal BEBAS per bulan Marketing, berlaku untuk SEMUA toko;
 *   • diatur di sini oleh yang diberi centang "Periode Marketing · Ubah" (melihat: centang Lihat);
 *   • bulan yang belum diatur memakai 1–7, 8–14, 15–21, 22–akhir bulan; mulai Desember 2026 (bulan sebelumnya tetap
 *     minggu Senin–Minggu).
 * Dipakai tab Anggaran (Target & anggaran), Dashboard Marketing ("Minggu ini/lalu"), Laporan Rapat Mingguan, dan
 * Laporan AI. Aturan & pemeriksaan di server (`core/periode_anggaran.py`); isian di popup (formulir pendek).
 */
import { useCallback, useEffect, useState } from 'react';
import { ChevronLeft, ChevronRight, Pencil, Plus, RefreshCw, Trash2, AlertTriangle, Info } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import DatePicker, { formatTanggalID } from '@/components/ui/date-picker';
import TabelData from '@/components/ui/tabel-data';
import FormPopup, { Isian } from '@/components/ui/form-popup';
import { apiFetch } from '@/lib/apiFetch';
import { punyaCentang } from '@/lib/rbac';
import { addDaysISO, addMonthsYM, bulanMarketingWIB } from '@/lib/waktu';
import { formatDateID } from '@/lib/format';
import { aturPeriodeSekitar, kalimatSumber, muatPeriodeBulan, muatPeriodeSekitar } from '@/lib/periodeAnggaran';
import PageLayout from '../layout/PageLayout';
import { Notice, StatusBadge } from '../moduleAtoms';

/** Baris baru sesudah baris terakhir: mulai sehari sesudahnya, sampai akhir bulan. */
export function barisBerikut(form, rentang) {
  const akhir = form.length ? form[form.length - 1].sampai : '';
  const dari = akhir ? addDaysISO(akhir, 1) : rentang.dari;
  return dari > rentang.sampai ? { dari: '', sampai: '' } : { dari, sampai: rentang.sampai };
}

export default function PeriodeMarketingModule() {
  const [bulan, setBulan] = useState(() => bulanMarketingWIB());
  const [isi, setIsi] = useState(null);
  const [memuat, setMemuat] = useState(true);
  const [form, setForm] = useState(null);
  const [menyimpan, setMenyimpan] = useState(false);
  const [galatForm, setGalatForm] = useState('');
  const bolehUbah = punyaCentang(null, 'mod.mkt_periode.edit');

  const muat = useCallback(async () => {
    setMemuat(true);
    try { setIsi(await muatPeriodeBulan(bulan)); }
    catch (e) { toast.error(e.message); setIsi(null); }
    finally { setMemuat(false); }
  }, [bulan]);
  useEffect(() => { muat(); }, [muat]);

  const rentang = isi?.rentang_bulan || { dari: '', sampai: '' };
  const ubahBaris = (i, kunci, nilai) => setForm((f) => f.map((r, n) => (n === i ? { ...r, [kunci]: nilai } : r)));

  const bukaForm = () => { setGalatForm(''); setForm(isi.periode.map((p) => ({ dari: p.dari, sampai: p.sampai }))); };
  const simpan = async () => {
    setMenyimpan(true);
    setGalatForm('');
    try {
      const d = await apiFetch('/marketing/settings/periode', { method: 'PUT', body: { bulan, periode: form } });
      setIsi(d);
      setForm(null);
      aturPeriodeSekitar(null);
      muatPeriodeSekitar();
      toast.success(`Periode anggaran ${d.nama_bulan} disimpan: ${d.periode.length} periode.`);
    } catch (e) { setGalatForm(e.message); }
    finally { setMenyimpan(false); }
  };

  const baris = (isi?.periode || []).map((p) => ({ ...p, id: p.dari }));
  const riwayat = [...(isi?.riwayat || [])].reverse().slice(0, 5).map((r, i) => ({ ...r, id: `${r.pada}-${i}` }));
  const isianLengkap = (form || []).every((r) => r.dari && r.sampai);
  // Tutup tanpa pertanyaan bila isian masih sama dengan yang tersimpan (tanya "Buang isian?" hanya bila diubah).
  const sudahDiubah = !!form && JSON.stringify(form)
    !== JSON.stringify((isi?.periode || []).map((p) => ({ dari: p.dari, sampai: p.sampai })));

  return (
    <PageLayout
      testId="periode-marketing"
      title="Periode Marketing"
      subtitle="Periode anggaran per bulan untuk semua toko, dipakai Anggaran, Dashboard Marketing, Laporan Rapat Mingguan, dan Laporan AI."
      actions={bolehUbah && isi?.boleh_diatur ? (
        <Button onClick={bukaForm} data-testid="ubah-periode">
          <Pencil /> Ubah periode
        </Button>
      ) : null}
      filters={(
        <div className="flex items-center gap-1">
          <Button variant="outline" size="icon" onClick={() => setBulan((b) => addMonthsYM(b, -1))} data-testid="periode-bulan-sebelum"
            title="Bulan sebelumnya" aria-label="Bulan sebelumnya"><ChevronLeft /></Button>
          <span className="min-w-[120px] text-center leading-tight" data-testid="periode-bulan-label">
            <span className="block text-sm font-semibold">{isi?.nama_bulan || bulan}</span>
            <span className="block text-xs text-muted-foreground">{isi?.rentang_bulan?.label || ''}</span>
          </span>
          <Button variant="outline" size="icon" onClick={() => setBulan((b) => addMonthsYM(b, 1))} data-testid="periode-bulan-sesudah"
            title="Bulan berikutnya" aria-label="Bulan berikutnya"><ChevronRight /></Button>
        </div>
      )}
      tools={(
        <Button variant="outline" size="icon" onClick={muat} disabled={memuat} title="Muat ulang" aria-label="Muat ulang" data-testid="periode-muat-ulang">
          <RefreshCw className={memuat ? 'animate-spin' : ''} />
        </Button>
      )}
      summary={isi ? (
        <p className="text-sm text-muted-foreground" data-testid="periode-ringkasan">
          {isi.periode.length} periode · {kalimatSumber(isi)}
        </p>
      ) : null}
    >
      {isi?.celah?.length > 0 && (
        <Notice tone="warning" icon={AlertTriangle} testId="periode-celah">
          Tanggal {isi.celah.map((c) => c.label).join(', ')} belum masuk periode mana pun. Biayanya tetap terhitung di
          Siklus bulan ini, tetapi tidak tampil di anggaran mingguan.
        </Notice>
      )}
      {isi?.lama?.length > 0 && (
        <Notice tone="info" icon={Info} testId="periode-lama">
          Masih ada rencana atau catatan belanja di periode lama: {isi.lama.map((c) => c.label).join(', ')}. Periode itu
          tetap bisa dibuka di tab Anggaran dengan tanda “periode lama”.
        </Notice>
      )}

      <TabelData testId="periode-tabel" baris={baris}
        kolom={[
          { kunci: 'ke', label: 'Periode', hp: 'judul', isi: (p) => (
            <span className="inline-flex items-center gap-2">
              Minggu ke-{p.ke}
              {isi?.berjalan?.dari === p.dari && <StatusBadge tone="success" label="Berjalan" />}
            </span>
          ) },
          { kunci: 'dari', label: 'Mulai', isi: (p) => formatTanggalID(p.dari) },
          { kunci: 'sampai', label: 'Sampai', isi: (p) => formatTanggalID(p.sampai) },
          { kunci: 'hari', label: 'Jumlah hari', rata: 'kanan', isi: (p) => <span className="tabular-nums">{p.hari}</span> },
        ]} />

      {riwayat.length > 0 && (
        <div className="space-y-2" data-testid="periode-riwayat">
          <p className="text-base font-semibold text-foreground">Perubahan terakhir</p>
          <TabelData testId="periode-riwayat-tabel" baris={riwayat}
            kolom={[
              { kunci: 'pada', label: 'Waktu', hp: 'keterangan', isi: (r) => formatDateID(r.pada) },
              { kunci: 'oleh_nama', label: 'Oleh', hp: 'judul' },
              { kunci: 'periode', label: 'Periode', isi: (r) => (r.periode || [])
                .map((p) => `${formatTanggalID(p.dari)} – ${formatTanggalID(p.sampai)}`).join('; ') },
            ]} />
        </div>
      )}

      {form && (
        <FormPopup open onClose={() => setForm(null)} judul={`Ubah periode ${isi?.nama_bulan || ''}`}
          keterangan={`Bulan Marketing ${rentang.label || ''}. Satu tanggal hanya boleh masuk satu periode; berlaku untuk semua toko.`}
          ukuran="panjang" onSimpan={simpan} menyimpan={menyimpan} galat={galatForm} adaIsian={sudahDiubah}
          bisaSimpan={isianLengkap && form.length > 0} testId="form-periode-marketing">
          <div className="space-y-3">
            {form.map((r, i) => (
              <div key={i} className="grid grid-cols-[1fr_1fr_auto] items-end gap-2" data-testid={`periode-baris-${i}`}>
                <Isian label={`Minggu ke-${i + 1} mulai`}>
                  <DatePicker value={r.dari} min={rentang.dari} max={rentang.sampai} bolehKosong={false}
                    onChange={(v) => ubahBaris(i, 'dari', v)} testId={`periode-dari-${i}`} />
                </Isian>
                <Isian label="Sampai">
                  <DatePicker value={r.sampai} min={r.dari || rentang.dari} max={rentang.sampai} bolehKosong={false}
                    onChange={(v) => ubahBaris(i, 'sampai', v)} testId={`periode-sampai-${i}`} />
                </Isian>
                <Button variant="outline" size="icon" disabled={form.length <= 1} title="Hapus periode" aria-label="Hapus periode"
                  onClick={() => setForm((f) => f.filter((_, n) => n !== i))} data-testid={`periode-hapus-${i}`}>
                  <Trash2 />
                </Button>
              </div>
            ))}
          </div>
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => setForm((f) => [...f, barisBerikut(f, rentang)])} data-testid="periode-tambah">
              <Plus /> Tambah periode
            </Button>
            <Button variant="link" onClick={() => setForm((isi?.bawaan || []).map((p) => ({ ...p })))} data-testid="periode-isi-bawaan">
              Isi pembagian bawaan (1–7, 8–14, 15–21, 22–akhir bulan)
            </Button>
          </div>
        </FormPopup>
      )}
    </PageLayout>
  );
}
