/**
 * Insentif & bonus Marketing — keputusan pengguna 7 Des 2026: insentif penjualan staf Marketing dan kreator dihitung per
 * bulan Marketing dari skema yang dikonfigurasi (bonus target, persen omzet setelah retur, per pcs), disetujui pemilik,
 * dijurnal, lalu dicairkan Keuangan terpisah dari gaji. Hub bertab (PANDUAN_UI G4): tiap tab = satu layar PageLayout.
 * Centang: "Insentif & Bonus Marketing" (Lihat / Tambah = hitung / Ubah = skema / Setujui).
 */
import HubTabs from '../hubs/HubTabs';
import InsentifPerhitungan from './InsentifPerhitungan';
import InsentifSkema from './InsentifSkema';
import InsentifPencairan from './InsentifPencairan';
import InsentifPengaturan from './InsentifPengaturan';

export const INSENTIF_HUB_ID = 'marketing-incentive';

export default function MarketingIncentiveHub(props) {
  return (
    <HubTabs
      hubId={INSENTIF_HUB_ID}
      title="Insentif & bonus Marketing"
      subtitle="Hitung insentif penjualan per bulan Marketing, setujui, lalu Keuangan mencairkannya terpisah dari gaji."
      compactHeaders
      tabs={[
        { key: 'perhitungan', label: 'Perhitungan', Component: InsentifPerhitungan },
        { key: 'skema', label: 'Skema', Component: InsentifSkema },
        { key: 'pencairan', label: 'Pencairan', Component: InsentifPencairan },
        { key: 'pengaturan', label: 'Pengaturan', Component: InsentifPengaturan },
      ]}
      {...props}
    />
  );
}
