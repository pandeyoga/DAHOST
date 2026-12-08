/**
 * Insentif & bonus › Skema — keputusan pengguna 7 Des 2026: dasar insentif bisa dikonfigurasi (bonus bila target toko
 * tercapai — boleh bertingkat, persen omzet setelah retur, Rp per pcs), penerima PIC toko atau dibagi beberapa staf,
 * PPh 21 per skema. Insentif KREATOR tetap diatur di layar KOL & Kreator (satu tempat).
 * Formulir di popup (isian), daftar di tabel. Tambah = centang Tambah, ubah/nonaktifkan = Ubah, hapus = Hapus.
 */
import { useCallback, useEffect, useState } from 'react';
import { Plus, RefreshCw, Trash2, X } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { MoneyInput } from '@/components/ui/money-input';
import { Switch } from '@/components/ui/switch';
import { Checkbox } from '@/components/ui/checkbox';
import SmartNativeSelect from '@/components/ui/smart-native-select';
import TabelData from '@/components/ui/tabel-data';
import FormPopup, { Isian } from '@/components/ui/form-popup';
import { confirmDialog } from '@/components/ui/confirm-dialog';
import { apiFetch } from '@/lib/apiFetch';
import { addMonthsYM, bulanMarketingWIB, namaBulanPanjang } from '@/lib/waktu';
import { punyaCentang } from '@/lib/rbac';
import PageLayout from '../layout/PageLayout';
import { EmptyState, StatusBadge } from '../moduleAtoms';
import { LABEL_PPH, periksaSkema, ringkasSkema, skemaKosong, teksPencairanSkema } from './insentifMarketing';

const salin = (o) => JSON.parse(JSON.stringify(o));

function BarisSaklar({ label, petunjuk, aktif, onAktif, children, testId }) {
  return (
    <div className="space-y-3 border-t pt-4" data-testid={testId}>
      <label className="flex items-center justify-between gap-3">
        <span>
          <span className="block text-sm font-medium">{label}</span>
          {petunjuk && <span className="block text-xs text-muted-foreground">{petunjuk}</span>}
        </span>
        <Switch checked={!!aktif} onCheckedChange={onAktif} aria-label={label} />
      </label>
      {aktif && children}
    </div>
  );
}

function FormSkema({ awal, pilihan, onClose, onSaved }) {
  const [s, setS] = useState(() => salin(awal));
  const [menyimpan, setMenyimpan] = useState(false);
  const ubah = (fn) => setS((x) => { const y = salin(x); fn(y); return y; });
  const bulanPilihan = Array.from({ length: 25 }, (_, i) => addMonthsYM(bulanMarketingWIB(), i - 12));
  const galat = periksaSkema(s);
  const k = s.komponen;

  const simpan = async () => {
    if (galat) { toast.error(galat); return; }
    setMenyimpan(true);
    try {
      const data = { ...s };
      delete data.id;
      await apiFetch(awal.id ? `/marketing/incentive/skema/${awal.id}` : '/marketing/incentive/skema',
        { method: awal.id ? 'PUT' : 'POST', body: { data } });
      toast.success(`Skema "${s.nama}" disimpan.`);
      onSaved();
    } catch (e) { toast.error(e.message); }
    finally { setMenyimpan(false); }
  };

  return (
    <FormPopup open onClose={onClose} judul={awal.id ? 'Ubah skema insentif' : 'Skema insentif baru'} ukuran="panjang"
      keterangan="Dihitung per bulan Marketing dari omzet setelah retur. Koreksi sesudah disetujui masuk bulan berikutnya."
      onSimpan={simpan} menyimpan={menyimpan} testId="form-skema-insentif">
      <Isian label="Nama skema" wajib>
        <Input value={s.nama} onChange={(e) => ubah((y) => { y.nama = e.target.value; })} placeholder="Bonus target toko Shopee"
          data-testid="skema-nama" />
      </Isian>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <Isian label="Berlaku mulai">
          <SmartNativeSelect value={s.berlaku_mulai} searchable={false} onChange={(e) => ubah((y) => { y.berlaku_mulai = e.target.value; })}>
            {bulanPilihan.map((b) => <option key={b} value={b}>{namaBulanPanjang(b)}</option>)}
          </SmartNativeSelect>
        </Isian>
        <Isian label="Berlaku sampai">
          <SmartNativeSelect value={s.berlaku_sampai || ''} searchable={false}
            onChange={(e) => ubah((y) => { y.berlaku_sampai = e.target.value || null; })}>
            <option value="">Tanpa batas</option>
            {bulanPilihan.filter((b) => b >= s.berlaku_mulai).map((b) => <option key={b} value={b}>{namaBulanPanjang(b)}</option>)}
          </SmartNativeSelect>
        </Isian>
        <Isian label="Dihitung tiap" petunjuk="Angka beberapa bulan dijumlah.">
          <SmartNativeSelect value={String(s.periode_bulan)} searchable={false}
            onChange={(e) => ubah((y) => { y.periode_bulan = Number(e.target.value); })}>
            {[1, 2, 3, 4, 6, 12].map((n) => <option key={n} value={String(n)}>{n === 1 ? '1 bulan' : `${n} bulan`}</option>)}
          </SmartNativeSelect>
        </Isian>
      </div>
      <Isian label="Toko" petunjuk="Kosongkan = semua toko aktif.">
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2" data-testid="skema-toko">
          {(pilihan.toko || []).map((t) => (
            <label key={t.id} className="flex items-center gap-2 text-sm">
              <Checkbox checked={s.toko_ids.includes(t.id)} onCheckedChange={(v) => ubah((y) => {
                y.toko_ids = v ? [...y.toko_ids, t.id] : y.toko_ids.filter((x) => x !== t.id);
              })} />
              {t.nama}{t.pic_nama ? ` · PIC ${t.pic_nama}` : ' · belum ada PIC'}
            </label>
          ))}
        </div>
      </Isian>

      <Isian label="Penerima">
        <SmartNativeSelect value={s.penerima.cara} searchable={false} data-testid="skema-penerima"
          onChange={(e) => ubah((y) => { y.penerima.cara = e.target.value; if (e.target.value === 'pic') y.penerima.bagi = []; })}>
          <option value="pic">PIC toko (saat dihitung)</option>
          <option value="bagi">Dibagi beberapa staf</option>
        </SmartNativeSelect>
      </Isian>
      {s.penerima.cara === 'bagi' && (
        <div className="space-y-2" data-testid="skema-bagi">
          {s.penerima.bagi.map((b, i) => (
            <div key={i} className="flex items-center gap-2">
              <SmartNativeSelect value={b.user_id} className="flex-1" aria-label="Staf penerima"
                onChange={(e) => ubah((y) => { y.penerima.bagi[i].user_id = e.target.value; })}>
                <option value="">Pilih staf…</option>
                {(pilihan.staf || []).map((u) => <option key={u.id} value={u.id}>{u.nama}</option>)}
              </SmartNativeSelect>
              <Input type="number" min={0} max={100} className="w-24" value={b.persen} aria-label="Persen bagian"
                onChange={(e) => ubah((y) => { y.penerima.bagi[i].persen = e.target.value; })} />
              <span className="text-sm text-muted-foreground">%</span>
              <Button variant="ghost" size="icon" aria-label="Hapus penerima" title="Hapus penerima"
                onClick={() => ubah((y) => { y.penerima.bagi.splice(i, 1); })}><X /></Button>
            </div>
          ))}
          <Button variant="outline" size="sm" onClick={() => ubah((y) => { y.penerima.bagi.push({ user_id: '', persen: '' }); })}>
            <Plus /> Tambah staf
          </Button>
        </div>
      )}

      <BarisSaklar label="Bonus bila target toko tercapai" petunjuk="Tanpa tingkat: dibayar bila capaian ≥ 100%."
        aktif={k.bonus_target.aktif} onAktif={(v) => ubah((y) => { y.komponen.bonus_target.aktif = v; })} testId="skema-bonus">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Isian label="Dasar target">
            <SmartNativeSelect value={k.bonus_target.dasar} searchable={false}
              onChange={(e) => ubah((y) => { y.komponen.bonus_target.dasar = e.target.value; })}>
              <option value="omzet">Target omzet</option>
              <option value="pesanan">Target jumlah pesanan</option>
            </SmartNativeSelect>
          </Isian>
          {!k.bonus_target.tingkat.length && (
            <Isian label="Nominal bonus (Rp)">
              <MoneyInput value={k.bonus_target.nominal} onChange={(e) => ubah((y) => { y.komponen.bonus_target.nominal = e.target.value; })} />
            </Isian>
          )}
        </div>
        {k.bonus_target.tingkat.map((t, i) => (
          <div key={i} className="flex items-center gap-2">
            <span className="text-sm text-muted-foreground">Capaian ≥</span>
            <Input type="number" min={1} className="w-24" value={t.capaian_min_pct} aria-label="Capaian minimal (%)"
              onChange={(e) => ubah((y) => { y.komponen.bonus_target.tingkat[i].capaian_min_pct = e.target.value; })} />
            <span className="text-sm text-muted-foreground">% → Rp</span>
            <MoneyInput className="flex-1" value={t.nominal} aria-label="Nominal tingkat"
              onChange={(e) => ubah((y) => { y.komponen.bonus_target.tingkat[i].nominal = e.target.value; })} />
            <Button variant="ghost" size="icon" aria-label="Hapus tingkat" title="Hapus tingkat"
              onClick={() => ubah((y) => { y.komponen.bonus_target.tingkat.splice(i, 1); })}><X /></Button>
          </div>
        ))}
        <Button variant="outline" size="sm" onClick={() => ubah((y) => {
          const t = y.komponen.bonus_target.tingkat;
          t.push({ capaian_min_pct: t.length ? Number(t[t.length - 1].capaian_min_pct || 100) + 10 : 100, nominal: '' });
        })}><Plus /> Tambah tingkat</Button>
      </BarisSaklar>

      <BarisSaklar label="Persen omzet setelah retur" aktif={k.persen_omzet.aktif} testId="skema-persen"
        onAktif={(v) => ubah((y) => { y.komponen.persen_omzet.aktif = v; })}>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Isian label="Persen (%)">
            <Input type="number" min={0} max={100} step="0.1" value={k.persen_omzet.persen}
              onChange={(e) => ubah((y) => { y.komponen.persen_omzet.persen = e.target.value; })} />
          </Isian>
          <Isian label="Hanya bila capaian ≥ (%)" petunjuk="0 = tanpa syarat.">
            <Input type="number" min={0} value={k.persen_omzet.capaian_min_pct}
              onChange={(e) => ubah((y) => { y.komponen.persen_omzet.capaian_min_pct = e.target.value; })} />
          </Isian>
        </div>
      </BarisSaklar>

      <BarisSaklar label="Rp per pcs terjual" aktif={k.per_pcs.aktif} testId="skema-pcs"
        onAktif={(v) => ubah((y) => { y.komponen.per_pcs.aktif = v; })}>
        <Isian label="Rp per pcs">
          <MoneyInput value={k.per_pcs.rp_per_pcs} onChange={(e) => ubah((y) => { y.komponen.per_pcs.rp_per_pcs = e.target.value; })} />
        </Isian>
      </BarisSaklar>

      <div className="grid grid-cols-1 gap-4 border-t pt-4 sm:grid-cols-2">
        <Isian label="PPh 21">
          <SmartNativeSelect value={s.pph21} searchable={false} onChange={(e) => ubah((y) => { y.pph21 = e.target.value; })}>
            {Object.entries(LABEL_PPH).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </SmartNativeSelect>
        </Isian>
        <Isian label="Skema aktif">
          <Switch checked={!!s.aktif} onCheckedChange={(v) => ubah((y) => { y.aktif = v; })} aria-label="Skema aktif" />
        </Isian>
      </div>
      <div className="space-y-3 border-t pt-4" data-testid="skema-pencairan">
        <span className="block text-sm font-medium">Pencairan khusus skema ini</span>
        <span className="block text-xs text-muted-foreground">Kosongkan / "Ikut setelan umum" = memakai tab Pengaturan.</span>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Isian label="Tanggal cair">
            <SmartNativeSelect value={s.pencairan?.tanggal_cair == null ? '' : String(s.pencairan.tanggal_cair)} searchable={false}
              onChange={(e) => ubah((y) => { y.pencairan = { ...(y.pencairan || {}), tanggal_cair: e.target.value ? Number(e.target.value) : null }; })}>
              <option value="">Ikut setelan umum</option>
              {Array.from({ length: 28 }, (_, i) => i + 1).map((t) => <option key={t} value={String(t)}>{t}</option>)}
            </SmartNativeSelect>
          </Isian>
          <Isian label="Frekuensi">
            <SmartNativeSelect value={s.pencairan?.frekuensi || ''} searchable={false}
              onChange={(e) => ubah((y) => { y.pencairan = { ...(y.pencairan || {}), frekuensi: e.target.value || null }; })}>
              <option value="">Ikut setelan umum</option>
              <option value="bulanan">Tiap bulan</option>
              <option value="tiap_n_bulan">Tiap beberapa bulan</option>
            </SmartNativeSelect>
          </Isian>
          {s.pencairan?.frekuensi === 'tiap_n_bulan' && (
            <Isian label="Tiap berapa bulan" petunjuk="Dimulai Januari.">
              <Input type="number" min={2} max={12} value={s.pencairan?.n_bulan ?? ''}
                onChange={(e) => ubah((y) => { y.pencairan = { ...(y.pencairan || {}), n_bulan: e.target.value ? Number(e.target.value) : null }; })} />
            </Isian>
          )}
          <Isian label="Minimum per penerima (Rp)" petunjuk="Kosong = ikut setelan umum.">
            <MoneyInput value={s.pencairan?.minimum ?? ''}
              onChange={(e) => ubah((y) => { y.pencairan = { ...(y.pencairan || {}), minimum: e.target.value === '' ? null : e.target.value }; })} />
          </Isian>
          <Isian label="Tahan sampai dilepas">
            <SmartNativeSelect value={s.pencairan?.tahan_sampai_dilepas == null ? '' : s.pencairan.tahan_sampai_dilepas ? 'ya' : 'tidak'} searchable={false}
              onChange={(e) => ubah((y) => { y.pencairan = { ...(y.pencairan || {}), tahan_sampai_dilepas: e.target.value === '' ? null : e.target.value === 'ya' }; })}>
              <option value="">Ikut setelan umum</option>
              <option value="ya">Ya, tahan</option>
              <option value="tidak">Tidak</option>
            </SmartNativeSelect>
          </Isian>
        </div>
      </div>
      {galat && <p className="text-sm text-[hsl(var(--warning-text))]" data-testid="skema-galat">{galat}</p>}
    </FormPopup>
  );
}

export default function InsentifSkema() {
  const [skema, setSkema] = useState([]);
  const [pilihan, setPilihan] = useState({ toko: [], staf: [] });
  const [memuat, setMemuat] = useState(true);
  const [form, setForm] = useState(null);
  const bolehTambah = punyaCentang(null, 'mod.mkt_incentive.create');
  const bolehUbah = punyaCentang(null, 'mod.mkt_incentive.edit');
  const bolehHapus = punyaCentang(null, 'mod.mkt_incentive.delete');

  const muat = useCallback(async () => {
    setMemuat(true);
    try {
      const [a, b] = await Promise.all([apiFetch('/marketing/incentive/skema'), apiFetch('/marketing/incentive/pilihan')]);
      setSkema(a.skema || []);
      setPilihan(b);
    } catch (e) { toast.error(e.message); }
    finally { setMemuat(false); }
  }, []);
  useEffect(() => { muat(); }, [muat]);

  const hapus = async (s) => {
    if (!(await confirmDialog({ title: `Hapus skema "${s.nama}"?`, body: 'Skema yang sudah dipakai perhitungan tidak bisa dihapus — nonaktifkan saja.', confirmLabel: 'Hapus', danger: true }))) return;
    try {
      await apiFetch(`/marketing/incentive/skema/${s.id}`, { method: 'DELETE' });
      toast.success('Skema dihapus.');
      muat();
    } catch (e) { toast.error(e.message); }
  };

  const namaToko = (ids) => (ids?.length ? ids.map((id) => pilihan.toko.find((t) => t.id === id)?.nama || id).join(', ') : 'Semua toko aktif');
  const namaStaf = (id) => pilihan.staf.find((u) => u.id === id)?.nama || id;

  return (
    <PageLayout
      testId="insentif-skema"
      title="Skema insentif"
      subtitle="Dasar insentif per toko. Insentif kreator diatur di KOL & Kreator."
      tools={(
        <Button variant="outline" size="icon" onClick={muat} title="Muat ulang" aria-label="Muat ulang"><RefreshCw /></Button>
      )}
      actions={bolehTambah ? (
        <Button onClick={() => setForm(skemaKosong(addMonthsYM(bulanMarketingWIB(), 0)))} data-testid="skema-baru">
          <Plus /> Skema baru
        </Button>
      ) : null}
    >
      <TabelData
        testId="tabel-skema"
        baris={memuat ? [] : skema}
        onKlikBaris={bolehUbah ? (s) => setForm(s) : undefined}
        kosong={<EmptyState title={memuat ? 'Memuat…' : 'Belum ada skema insentif'}
          description="Buat skema: bonus target, persen omzet, atau per pcs." />}
        kolom={[
          { kunci: 'nama', label: 'Skema', hp: 'judul' },
          { kunci: 'dasar', label: 'Dasar', hp: 'keterangan', isi: (s) => ringkasSkema(s) },
          { kunci: 'toko', label: 'Toko', isi: (s) => namaToko(s.toko_ids) },
          { kunci: 'penerima', label: 'Penerima', isi: (s) => (s.penerima?.cara === 'bagi'
            ? s.penerima.bagi.map((b) => `${namaStaf(b.user_id)} ${b.persen}%`).join(', ') : 'PIC toko') },
          { kunci: 'berlaku', label: 'Berlaku', isi: (s) => `${namaBulanPanjang(s.berlaku_mulai)}${s.berlaku_sampai ? ` – ${namaBulanPanjang(s.berlaku_sampai)}` : ' dst.'}${s.periode_bulan > 1 ? ` · tiap ${s.periode_bulan} bulan` : ''}` },
          { kunci: 'pph21', label: 'PPh 21', isi: (s) => LABEL_PPH[s.pph21] || s.pph21 },
          { kunci: 'pencairan', label: 'Pencairan', isi: (s) => teksPencairanSkema(s.pencairan) || 'Ikut setelan umum' },
          { kunci: 'aktif', label: 'Status', isi: (s) => <StatusBadge tone={s.aktif ? 'success' : 'muted'} label={s.aktif ? 'Aktif' : 'Nonaktif'} /> },
          ...(bolehHapus ? [{ kunci: 'aksi', label: '', hp: 'aksi', rata: 'kanan', isi: (s) => (
            <Button variant="ghost" size="icon" aria-label="Hapus skema" title="Hapus skema" onClick={(e) => { e.stopPropagation(); hapus(s); }}>
              <Trash2 />
            </Button>
          ) }] : []),
        ]}
      />
      {form && <FormSkema awal={form} pilihan={pilihan} onClose={() => setForm(null)} onSaved={() => { setForm(null); muat(); }} />}
    </PageLayout>
  );
}
