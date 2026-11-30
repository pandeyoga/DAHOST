/**
 * TanggalTransaksiIsian — isian "Tanggal transaksi" yang SAMA di semua dokumen yang bisa dicatat terlambat
 * (keputusan owner 30 Nov 2026, opsi B6a): penerimaan barang, stock opname, penyelesaian dinas, klaim biaya,
 * pertanggungjawaban uang muka, kirim bahan ke CMT, Terima & QC dari CMT.
 *
 * Buku mengikuti bulan kalender; tiap tanggal 1 divisi menyerahkan nota bulan lalu. Jurnal dokumen mengikuti tanggal ini
 * (bukan hari dicatat). Bawaan = hari ini WIB; tidak bisa memilih hari setelah hari ini. Bulan yang sudah ditutup ditolak
 * server (`backend/core/tanggal_transaksi.py`) dengan pesan yang menyebut bulannya.
 *
 *   <TanggalTransaksiIsian value={tgl} onChange={setTgl} testId="gr-tanggal-transaksi" />
 */
import { Isian } from '@/components/ui/form-popup';
import DatePicker from '@/components/ui/date-picker';
import { todayWIB } from '../../lib/waktu';

export const LABEL_TANGGAL_TRANSAKSI = 'Tanggal transaksi';
export const PETUNJUK_TANGGAL_TRANSAKSI = 'Isi tanggal nota/terima bila dicatat setelah hari itu. Bulan yang sudah ditutup tidak bisa dipilih.';

/** Nilai awal isian: tanggal yang tersimpan di dokumen (bila ada), selain itu hari ini WIB. */
export const tanggalAwal = (tersimpan) => (tersimpan ? String(tersimpan).slice(0, 10) : todayWIB());

export default function TanggalTransaksiIsian({
  value, onChange, petunjuk = PETUNJUK_TANGGAL_TRANSAKSI, testId = 'tanggal-transaksi', disabled = false, className,
}) {
  return (
    <Isian label={LABEL_TANGGAL_TRANSAKSI} wajib petunjuk={petunjuk} htmlFor={testId} className={className}>
      <DatePicker id={testId} testId={testId} value={value} onChange={(v) => onChange(v || todayWIB())}
        max={todayWIB()} bolehKosong={false} disabled={disabled} />
    </Isian>
  );
}
