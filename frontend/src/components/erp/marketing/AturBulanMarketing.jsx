/**
 * Atur bulan Marketing — keputusan pengguna 7 Des 2026: "marketing cutoff setiap tanggal 1 juga, dan sekarang cutoff
 * bisa di adjust tanggalnya di pengaturan". Tombol di layar Target & Anggaran (centang Target & Anggaran · Ubah).
 *
 * Tanggal mulai berlaku mulai bulan yang dipilih — hanya bulan SESUDAH bulan Marketing berjalan, supaya angka bulan
 * berjalan dan bulan lama tidak berubah (server menolak bulan lain). Aturan dipakai semua layar lewat `lib/waktu.js`.
 */
import { useState } from 'react';
import { CalendarCog } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import SmartNativeSelect from '@/components/ui/smart-native-select';
import FormPopup, { Isian } from '@/components/ui/form-popup';
import { apiFetch } from '@/lib/apiFetch';
import { addMonthsYM, aturVersiBulanMarketing } from '@/lib/waktu';
import { formatDateID } from '@/lib/format';
import { PERISTIWA_BULAN_MARKETING } from '@/lib/bulanMarketing';

const BULAN = ['Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni', 'Juli', 'Agustus', 'September', 'Oktober',
  'November', 'Desember'];
export const namaBulanPanjang = (ym) => `${BULAN[Number(String(ym).slice(5, 7)) - 1]} ${String(ym).slice(0, 4)}`;

/** Kalimat aturan satu tanggal mulai. */
export function kalimatTanggalMulai(hari) {
  const h = Number(hari);
  return h === 1 ? 'tanggal 1 sampai akhir bulan (ikut bulan kalender)' : `tanggal ${h} bulan lalu sampai tanggal ${h - 1}`;
}

/** 12 bulan sesudah bulan Marketing berjalan (pilihan "Berlaku mulai"). */
export function pilihanBerlakuMulai(periodeBerjalan) {
  return Array.from({ length: 12 }, (_, i) => addMonthsYM(periodeBerjalan, i + 1));
}

export default function AturBulanMarketing({ onSaved }) {
  const [buka, setBuka] = useState(false);
  const [data, setData] = useState(null);
  const [form, setForm] = useState({ hari_mulai: '1', berlaku_mulai: '' });
  const [menyimpan, setMenyimpan] = useState(false);

  const bukaForm = async () => {
    setBuka(true);
    try {
      const d = await apiFetch('/marketing/settings/bulan');
      setData(d);
      const versi = d?.versi || [];
      const akhir = versi[versi.length - 1];
      setForm({ hari_mulai: String(akhir?.hari_mulai || 1), berlaku_mulai: addMonthsYM(d.sekarang.periode, 1) });
    } catch (e) { toast.error(e.message); }
  };

  const simpan = async () => {
    setMenyimpan(true);
    try {
      const d = await apiFetch('/marketing/settings/bulan', {
        method: 'PUT', body: { hari_mulai: Number(form.hari_mulai), berlaku_mulai: form.berlaku_mulai },
      });
      aturVersiBulanMarketing(d.versi);
      window.dispatchEvent(new Event(PERISTIWA_BULAN_MARKETING));
      toast.success(`Bulan Marketing mulai ${namaBulanPanjang(form.berlaku_mulai)}: ${kalimatTanggalMulai(form.hari_mulai)}.`);
      setBuka(false);
      onSaved?.();
    } catch (e) { toast.error(e.message); }
    finally { setMenyimpan(false); }
  };

  const riwayat = [...(data?.riwayat || [])].reverse().slice(0, 5);
  return (
    <>
      <Button variant="outline" onClick={bukaForm} data-testid="atur-bulan-marketing">
        <CalendarCog /> Atur bulan Marketing
      </Button>
      <FormPopup open={buka} onClose={() => setBuka(false)} judul="Atur bulan Marketing"
        keterangan={data ? `Bulan berjalan: ${namaBulanPanjang(data.sekarang.periode)} (${data.sekarang.label})` : 'Memuat…'}
        onSimpan={simpan} menyimpan={menyimpan} labelSimpan="Simpan" testId="form-bulan-marketing">
        <Isian label="Bulan Marketing mulai tanggal"
          petunjuk="Bulan dinamai menurut bulan tempat periodenya berakhir.">
          <SmartNativeSelect value={form.hari_mulai} searchable={false} data-testid="bulan-hari-mulai"
            onChange={(e) => setForm((f) => ({ ...f, hari_mulai: e.target.value }))}>
            {Array.from({ length: 28 }, (_, i) => i + 1).map((h) => (
              <option key={h} value={String(h)}>{h === 1 ? '1 (ikut bulan kalender)' : String(h)}</option>
            ))}
          </SmartNativeSelect>
        </Isian>
        <Isian label="Berlaku mulai" petunjuk="Bulan berjalan dan bulan lama tidak berubah angkanya.">
          <SmartNativeSelect value={form.berlaku_mulai} searchable={false} data-testid="bulan-berlaku-mulai"
            onChange={(e) => setForm((f) => ({ ...f, berlaku_mulai: e.target.value }))}>
            {data && pilihanBerlakuMulai(data.sekarang.periode).map((ym) => (
              <option key={ym} value={ym}>{namaBulanPanjang(ym)}</option>
            ))}
          </SmartNativeSelect>
        </Isian>
        <p className="text-sm text-muted-foreground">
          {form.berlaku_mulai ? `Mulai ${namaBulanPanjang(form.berlaku_mulai)}: ${kalimatTanggalMulai(form.hari_mulai)}.` : ''}
        </p>
        {riwayat.length > 0 && (
          <div className="space-y-1 text-sm" data-testid="riwayat-bulan-marketing">
            <p className="font-medium">Perubahan terakhir</p>
            {riwayat.map((r, i) => (
              <p key={i} className="text-muted-foreground">
                {formatDateID(r.pada)} · {r.oleh_nama}: mulai tanggal {r.hari_mulai}, berlaku mulai {namaBulanPanjang(r.berlaku_mulai)}
              </p>
            ))}
          </div>
        )}
      </FormPopup>
    </>
  );
}
