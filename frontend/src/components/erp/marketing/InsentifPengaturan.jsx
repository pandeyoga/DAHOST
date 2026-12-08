/**
 * Insentif & bonus › Pengaturan — setelan pencairan umum (keputusan pengguna 7 Des 2026: pencairan bisa diatur
 * "semuanya"): tanggal cair, frekuensi (bulanan / tiap N bulan mulai Januari), minimum per penerima, tahan sampai
 * dilepas. Skema boleh menimpa setelan ini. Ubah = centang Insentif · Ubah (formulir pendek di popup).
 */
import { useCallback, useEffect, useState } from 'react';
import { RefreshCw, Settings2 } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { MoneyInput } from '@/components/ui/money-input';
import { Switch } from '@/components/ui/switch';
import SmartNativeSelect from '@/components/ui/smart-native-select';
import TabelData from '@/components/ui/tabel-data';
import FormPopup, { Isian } from '@/components/ui/form-popup';
import { apiFetch } from '@/lib/apiFetch';
import { punyaCentang } from '@/lib/rbac';
import PageLayout from '../layout/PageLayout';
import { rupiah } from './insentifMarketing';

const frekuensiTeks = (s) => (s.frekuensi === 'tiap_n_bulan' ? `Tiap ${s.n_bulan} bulan, mulai Januari` : 'Tiap bulan');

export default function InsentifPengaturan() {
  const [setelan, setSetelan] = useState(null);
  const [form, setForm] = useState(null);
  const [menyimpan, setMenyimpan] = useState(false);
  const bolehUbah = punyaCentang(null, 'mod.mkt_incentive.edit');

  const muat = useCallback(async () => {
    try { setSetelan(await apiFetch('/marketing/incentive/setelan-pencairan')); }
    catch (e) { toast.error(e.message); }
  }, []);
  useEffect(() => { muat(); }, [muat]);

  const simpan = async () => {
    setMenyimpan(true);
    try {
      const s = await apiFetch('/marketing/incentive/setelan-pencairan', { method: 'PUT', body: { nilai: form } });
      setSetelan(s);
      setForm(null);
      toast.success('Setelan pencairan disimpan.');
    } catch (e) { toast.error(e.message); }
    finally { setMenyimpan(false); }
  };

  const s = setelan || {};
  const baris = setelan ? [
    { id: 'tanggal', nama: 'Tanggal cair', nilai: `Tanggal ${s.tanggal_cair} bulan berikutnya (Beranda Keuangan mengingatkan mulai tanggal ini)` },
    { id: 'frekuensi', nama: 'Frekuensi', nilai: frekuensiTeks(s) },
    { id: 'minimum', nama: 'Minimum per penerima', nilai: s.minimum ? `${rupiah(s.minimum)} — di bawahnya dibawa ke pencairan berikutnya` : 'Tanpa minimum' },
    { id: 'tahan', nama: 'Tahan sampai dilepas', nilai: s.tahan_sampai_dilepas ? 'Ya — insentif yang disetujui ditahan sampai dilepas' : 'Tidak' },
  ] : [];

  return (
    <PageLayout
      testId="insentif-pengaturan"
      title="Pengaturan pencairan"
      subtitle="Berlaku untuk semua skema, kecuali skema yang punya setelan sendiri. Insentif minus tidak pernah dipotong dari gaji."
      tools={<Button variant="outline" size="icon" onClick={muat} title="Muat ulang" aria-label="Muat ulang"><RefreshCw /></Button>}
      actions={bolehUbah && setelan ? (
        <Button variant="outline" onClick={() => setForm({ ...setelan })} data-testid="ubah-setelan-pencairan">
          <Settings2 /> Ubah setelan
        </Button>
      ) : null}
    >
      <TabelData testId="setelan-pencairan" baris={baris}
        kolom={[{ kunci: 'nama', label: 'Setelan', hp: 'judul' }, { kunci: 'nilai', label: 'Nilai', hp: 'keterangan' }]} />
      {form && (
        <FormPopup open onClose={() => setForm(null)} judul="Ubah setelan pencairan" onSimpan={simpan} menyimpan={menyimpan}
          testId="form-setelan-pencairan">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Isian label="Tanggal cair" petunjuk="1–28, di bulan sesudah bulan Marketing.">
              <SmartNativeSelect value={String(form.tanggal_cair)} searchable={false}
                onChange={(e) => setForm((f) => ({ ...f, tanggal_cair: Number(e.target.value) }))}>
                {Array.from({ length: 28 }, (_, i) => i + 1).map((t) => <option key={t} value={String(t)}>{t}</option>)}
              </SmartNativeSelect>
            </Isian>
            <Isian label="Frekuensi">
              <SmartNativeSelect value={form.frekuensi} searchable={false}
                onChange={(e) => setForm((f) => ({ ...f, frekuensi: e.target.value }))}>
                <option value="bulanan">Tiap bulan</option>
                <option value="tiap_n_bulan">Tiap beberapa bulan</option>
              </SmartNativeSelect>
            </Isian>
          </div>
          {form.frekuensi === 'tiap_n_bulan' && (
            <Isian label="Tiap berapa bulan" petunjuk="Dimulai Januari, mis. 3 = Jan, Apr, Jul, Okt.">
              <Input type="number" min={2} max={12} value={form.n_bulan}
                onChange={(e) => setForm((f) => ({ ...f, n_bulan: e.target.value }))} />
            </Isian>
          )}
          <Isian label="Minimum per penerima (Rp)" petunjuk="0 = tanpa minimum.">
            <MoneyInput value={form.minimum} onChange={(e) => setForm((f) => ({ ...f, minimum: e.target.value }))} />
          </Isian>
          <label className="flex items-center justify-between gap-3">
            <span className="text-sm font-medium">Tahan sampai dilepas</span>
            <Switch checked={!!form.tahan_sampai_dilepas} aria-label="Tahan sampai dilepas"
              onCheckedChange={(v) => setForm((f) => ({ ...f, tahan_sampai_dilepas: v }))} />
          </label>
        </FormPopup>
      )}
    </PageLayout>
  );
}
