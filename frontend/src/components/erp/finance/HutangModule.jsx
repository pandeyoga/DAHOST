/**
 * Hutang — Portal Keuangan › Hutang (11 Nov 2026, owner).
 *
 * Owner: "tagihan tidak usah beda tab … jangan malah tab, lebih baik filter saja … nama menunya hutang piutang saja".
 * Dulu menu "Hutang Pemasok & CMT" punya 3 tab (Tagihan [+ pil Daftar tagihan / Penerimaan belum difakturkan],
 * Hutang CMT terjadwal, Umur hutang). Kini SATU daftar semua hutang dengan penyaring:
 *   • status  — Belum lunas (bawaan) · Terjadwal · Belum difakturkan · Belum dibayar · Dibayar sebagian ·
 *               Lewat jatuh tempo · Lunas · Semua;
 *   • jenis   — Pemasok / CMT;  • nama pemasok / CMT;  • cari;
 *   • CV      — pilihan CV Portal Keuangan di bagian atas (header X-CV, tidak dibuat dua kali); Gabungan → kolom CV.
 * Isi daftar:
 *   • faktur pemasok            (/api/rahaza/ap-invoices)
 *   • tagihan CMT               (/api/production/cmt-billing) — hutang nyata, lahir saat barang lolos QC;
 *   • terjadwal                 (/api/production/cmt-billing/schedules?perkiraan_internal=1) — upah jahit barang yang
 *                                masih di CMT: jadwal PO maklon (CV Sukma) + PERKIRAAN PO DA. Tanpa tombol Bayar;
 *   • penerimaan belum difakturkan (/api/rahaza/grs/available-for-invoice) — tombol Buat faktur.
 * Umur: baris terjadwal = hari sejak kirim ke CMT (hijau 0–7 · kuning 8–14 · merah > 14, seperti Excel owner);
 * tagihan = dari jatuh tempo. Ringkasan di slot `summary`; rincian dibuka sebagai popup (keputusan owner 8 Nov).
 *
 * 16 Nov 2026 (owner, "berapa pencairannya"): tampilan kedua "Posisi per CMT" (pilihan bentuk tampilan di kanan
 * toolbar, bukan tab — owner 11 Nov: tanpa tab) — nilai PO sebagai komitmen, setor lolos QC, boleh dibayar, dan
 * Bayar satu CMT untuk beberapa tagihan sekaligus (`./PosisiCmt`).
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { AlertTriangle, HandCoins, List, Receipt, RefreshCw, Search, Users } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { GlassCard } from '@/components/ui/glass';
import { Input } from '@/components/ui/input';
import SmartNativeSelect from '@/components/ui/smart-native-select';
import TombolUnduh from '@/components/ui/tombol-unduh';
import ViewToggle from '@/components/ui/view-toggle';
import { Skeleton } from '@/components/ui/skeleton';
import PaginationLite, { useClientPagination } from '@/components/ui/pagination-lite';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import PageLayout, { DetailPanel } from '../layout/PageLayout';
import { EmptyState, Notice, StatTile, StatusBadge } from '../moduleAtoms';
import {
  CMT_PAYABLE, CreateInvoicePanel, InvoiceDetail, PayInvoiceModal, canPay, cmtPayable, cmtToRow,
} from '../procurement/SupplierInvoiceModule';
import { JadwalBarisBarang, sisaJadwal } from '../engine/JadwalHutangCmtTabel';
import { apiGet, apiPost } from '../../../lib/api';
import { CENTANG_BAYAR, CENTANG_JURNAL_CMT } from '../../../lib/financeRoles';
import { punyaCentang } from '../../../lib/rbac';
import { CV_ALL, ownerLabel, useCvOr } from '@/lib/entitas';
import { formatDateID, formatRupiah, formatRupiahShort } from '@/lib/format';
import { todayWIB } from '@/lib/waktu';
import { ambilPetunjukTab } from '../hubs/petunjukTab';
import { RincianUmurKirim, UmurJatuhTempo, UmurKirim, hariTerlambat, jumlahPerKelompokKirim, teksJatuhTempo } from './umurTagihan';
import PosisiCmt, { BayarCmtGabungan } from './PosisiCmt';
import { confirmDialog } from '@/components/ui/confirm-dialog';

const fmt = formatRupiah;
/** Bentuk tampilan Hutang: daftar semua hutang · posisi per CMT (16 Nov 2026). */
export const TAMPILAN_HUTANG = [
  { key: 'daftar', label: 'Daftar semua hutang', pendek: 'Daftar hutang', icon: List },
  { key: 'cmt', label: 'Posisi per CMT (boleh dibayar)', pendek: 'Posisi per CMT', icon: Users },
];

export const STATUS_HUTANG = {
  terjadwal: { label: 'Masih di penjahit', tone: 'info' },
  belum_difakturkan: { label: 'Belum difakturkan', tone: 'muted' },
  draf: { label: 'Belum disetujui', tone: 'muted' },
  belum_dibayar: { label: 'Belum dibayar', tone: 'warning' },
  sebagian: { label: 'Dibayar sebagian', tone: 'warning' },
  lunas: { label: 'Lunas', tone: 'success' },
  batal: { label: 'Dibatalkan', tone: 'muted' },
};
const TERBUKA = new Set(['terjadwal', 'belum_difakturkan', 'draf', 'belum_dibayar', 'sebagian']);
const TAGIHAN_TERBUKA = new Set(['belum_dibayar', 'sebagian']);
const JENIS = { pemasok: 'Pemasok', cmt: 'CMT' };

// ─── Baris daftar (satu bentuk untuk empat sumber) ────────────────────────────
export function barisFakturPemasok(i, hariIni = todayWIB()) {
  const st = String(i.status || '').toLowerCase();
  const total = Number(i.total || 0);
  const dibayar = Number(i.paid_amount || 0);
  const sisa = Math.max(Number(i.balance ?? total - dibayar) || 0, 0);
  const status = st === 'draft' ? 'draf' : st === 'paid' ? 'lunas' : ['cancelled', 'void'].includes(st) ? 'batal'
    : sisa <= 0.5 ? 'lunas' : st === 'partial_paid' ? 'sebagian' : 'belum_dibayar';
  return {
    key: `ap-${i.id}`, src: 'ap', jenis: 'pemasok', status, nomor: i.invoice_number, pihak: i.vendor_name || '(tanpa nama)',
    ref: (i.po_numbers || []).join(', ') || (i.gr_numbers || []).join(', '), tanggal: i.issue_date, jatuhTempo: i.due_date,
    total, dibayar, sisa: TERBUKA.has(status) ? sisa : 0, entity: i.entity || 'DA', antarCv: !!i.intercompany,
    terlambat: TAGIHAN_TERBUKA.has(status) ? hariTerlambat(i.due_date, hariIni) : null,
    raw: { ...i, kind: 'ap' },
  };
}

export function barisTagihanCmt(p, hariIni = todayWIB()) {
  const r = cmtToRow(p);
  const st = r.status;
  const sisa = Math.max(Number(r.balance ?? 0) || 0, 0);
  const status = st === 'paid' ? 'lunas' : ['cancelled', 'void', 'voided'].includes(st) ? 'batal'
    : st === 'partial_paid' ? 'sebagian' : sisa <= 0.5 ? 'lunas' : 'belum_dibayar';
  const jatuhTempo = r.due_date || r.issue_date;   // sama dengan core.payables: tagihan CMT jatuh tempo saat terbit
  return {
    key: `cmt-${r.id}`, src: 'cmt', jenis: 'cmt', status, nomor: r.invoice_number, pihak: r.vendor_name || '(tanpa nama)',
    ref: (r.po_numbers || []).join(', '), tanggal: r.issue_date, jatuhTempo, total: Number(r.total || 0),
    dibayar: Number(r.paid_amount || 0), sisa: TERBUKA.has(status) ? sisa : 0, entity: r.entity, antarCv: r.intercompany,
    belumDijurnal: !r.gl_posted && TERBUKA.has(status),
    terlambat: TAGIHAN_TERBUKA.has(status) ? hariTerlambat(jatuhTempo, hariIni) : null,
    raw: r,
  };
}

/** Jadwal hutang CMT / perkiraan PO DA → baris "Terjadwal" (hanya yang masih punya sisa belum jatuh tempo). */
export function barisJadwalCmt(s) {
  return {
    key: `jadwal-${s.id}`, src: 'jadwal', jenis: 'cmt', status: 'terjadwal', nomor: s.po_number,
    pihak: s.vendor_name || 'Vendor belum ditentukan',
    ref: `${Number(s.remaining_qty ?? Math.max(0, Number(s.scheduled_qty || 0) - Number(s.matured_pcs || 0))).toLocaleString('id-ID')} pcs belum lolos QC`,
    tanggal: s.kirim_pertama, jatuhTempo: null,
    total: Number(s.scheduled_amount || 0), dibayar: 0, sisa: Number(sisaJadwal(s) || 0), entity: s.entity,
    perkiraan: s.jenis === 'perkiraan', umurKirim: { hari: s.umur_kirim_hari ?? null, kelompok: s.umur_kirim || null },
    terlambat: null, raw: s,
  };
}

export function barisPenerimaan(g) {
  const nilai = Number(g.receivable_amount || 0);
  return {
    key: `gr-${g.id}`, src: 'gr', jenis: 'pemasok', status: 'belum_difakturkan', nomor: g.receipt_number,
    pihak: g.supplier_name || '(tanpa nama)', ref: g.po_number || '', tanggal: g.received_at, jatuhTempo: null,
    total: nilai, dibayar: 0, sisa: nilai, entity: null, terlambat: null, raw: g,
  };
}

/**
 * 13 Des 2026 (owner: "membingungkan — PAY dan PO apa bedanya"): upah CMT jadi SATU baris per PO × penjahit.
 * Dulu satu PO tampil sebagai baris "Terjadwal" (nomor PO, tanpa Bayar) + satu baris PAY-CMT per QC (nomor tagihan,
 * "terlambat N hari"), dan tiap QC menambah baris baru. Kini angka dari posisi CMT (`core.posisi_cmt`, hitungan yang
 * SAMA dengan tampilan Posisi per CMT & Bayar gabungan): lolos QC, dibayar, bisa dibayar, masih di penjahit.
 * Tagihan per QC (PAY-CMT) hanya di Rincian.
 */
export function barisPoCmt(r, v, jadwalPer = {}, hariIni = todayWIB()) {
  const tagihan = (v.tagihan || []).filter((t) => (r.tagihan_ids || []).includes(t.id));
  const setorQc = Number(r.setor_qc || 0);
  const dibayar = Number(r.dibayar || 0);
  const tertagih = Math.max(setorQc - dibayar, 0);
  const masih = Math.max(Number(r.belum_setor || 0), 0);
  const status = tertagih > 0.5 ? (dibayar > 0.5 ? 'sebagian' : 'belum_dibayar') : masih > 0.5 ? 'terjadwal' : 'lunas';
  const pihak = v.vendor_name || r.vendor_name || '(tanpa nama)';
  const j = jadwalPer[`${r.po_id}|${r.vendor_id}`] || jadwalPer[`${r.po_number}|${pihak}`];
  const pcsSetor = Number(r.pcs_setor || 0);
  const pcsDiPenjahit = j ? Number(j.remaining_qty ?? 0) : Math.max(Number(r.qty_komitmen || 0) - pcsSetor, 0);
  const terbuka = tagihan.filter((t) => Number(t.sisa) > 0.5).map((t) => t.tanggal).filter(Boolean).sort();
  const ref = [setorQc > 0.5 && `Lolos QC ${pcsSetor.toLocaleString('id-ID')} pcs ${fmt(setorQc)}`,
    dibayar > 0.5 && `dibayar ${fmt(dibayar)}`,
    masih > 0.5 && `masih di penjahit ${pcsDiPenjahit ? `${pcsDiPenjahit.toLocaleString('id-ID')} pcs ` : ''}${fmt(masih)}`]
    .filter(Boolean).join(' · ');
  return {
    key: `pocmt-${r.po_id || r.po_number}-${r.vendor_id || pihak}`, src: 'pocmt', jenis: 'cmt', status,
    nomor: r.po_number || '—', pihak, ref, tanggal: j?.kirim_pertama || terbuka[0] || null, jatuhTempo: null,
    total: Math.max(Number(r.komitmen || 0), setorQc), dibayar, sisa: tertagih + masih, tertagih, terjadwalSisa: masih,
    boleh: Math.max(Number(r.boleh_dibayar || 0), 0), ditahan: Number(r.ditahan || 0), setorQc, pcsSetor, pcsDiPenjahit,
    komitmen: Number(r.komitmen || 0), pcsKomitmen: Number(r.qty_komitmen || 0), entity: r.entity,
    // 14 Des 2026 (owner): komponen pengurang upah — potongan nota aksesoris & denda, nota yang menunggu dipotong
    upahQc: Number(r.upah_qc ?? setorQc), potongNota: Number(r.potong_nota || 0), denda: Number(r.denda || 0),
    notaMenunggu: Number(r.nota_menunggu || 0), notaMenungguNomor: r.nota_menunggu_nomor || [],
    antarCv: tagihan.some((t) => t.antar_cv), perkiraan: r.jenis === 'perkiraan', vendorId: r.vendor_id || '',
    belumDijurnal: tagihan.some((t) => !t.terjurnal && Number(t.nilai) > 0.5),
    menungguBayar: terbuka[0] ? hariTerlambat(terbuka[0], hariIni) : null,
    umurKirim: masih > 0.5 && j ? { hari: j.umur_kirim_hari ?? null, kelompok: j.umur_kirim || null } : null,
    terlambat: null, raw: { ...r, vendor_name: pihak, tagihan },
  };
}

/** Tagihan CMT yang sudah lunas & PO-nya tidak lagi di posisi → satu baris riwayat per PO × penjahit (pil Lunas). */
export function barisPoCmtLunas(cmt = [], sudah = new Set()) {
  const g = {};
  cmt.forEach((p) => {
    const r = barisTagihanCmt(p);
    if (r.status !== 'lunas') return;
    const po = (r.raw.po_numbers || [])[0] || '';
    const k = `${po}|${r.pihak}`;
    if (sudah.has(k)) return;
    const x = g[k] || (g[k] = {
      key: `pocmt-lunas-${k}`, src: 'pocmt', jenis: 'cmt', status: 'lunas', nomor: po || r.nomor, pihak: r.pihak, ref: '',
      tanggal: r.tanggal, jatuhTempo: null, total: 0, dibayar: 0, sisa: 0, tertagih: 0, terjadwalSisa: 0, boleh: 0,
      ditahan: 0, setorQc: 0, pcsSetor: 0, pcsDiPenjahit: 0, komitmen: 0, entity: r.entity, terlambat: null,
      upahQc: 0, potongNota: 0, denda: 0, notaMenunggu: 0, notaMenungguNomor: [],
      raw: { po_number: po, vendor_name: r.pihak, tagihan: [] },
    });
    const nota = Number(r.raw.nota_aksesoris_dipotong || 0);
    const denda = Number(r.raw.denda_dipotong || 0);
    x.total += r.total; x.dibayar += r.dibayar; x.setorQc += r.total; x.pcsSetor += Number(r.raw.total_pcs || 0);
    x.upahQc += r.total + nota + denda; x.potongNota += nota; x.denda += denda;
    x.ref = `Lolos QC ${x.pcsSetor.toLocaleString('id-ID')} pcs ${fmt(x.setorQc)} · lunas`;
    x.raw.tagihan.push({ id: r.raw.id, nomor: r.nomor, tanggal: r.tanggal, nilai: r.total, dibayar: r.dibayar,
      boleh_dibayar: 0, sisa: 0, pcs: Number(r.raw.total_pcs || 0), terjurnal: !!r.raw.gl_posted,
      upah: r.total + nota + denda, potong_nota: nota, denda,
      nota_nomor: [...new Set((r.raw.potongan_nota_aksesoris || []).map((j) => j.nomor).filter(Boolean))],
      denda_nomor: [...new Set((r.raw.potongan_denda || []).map((j) => j.nomor).filter(Boolean))] });
  });
  return Object.values(g);
}

/** Semua baris Hutang. Dengan `posisi` (daftar CMT dari /cmt-posisi): upah CMT satu baris per PO × penjahit; tanpa
 *  `posisi` (gagal dimuat): cara lama — jadwal tanpa sisa tidak ikut (seluruhnya sudah jadi tagihan). */
export function susunHutang({ faktur = [], cmt = [], jadwal = [], penerimaan = [], posisi }, hariIni = todayWIB()) {
  let barisCmt;
  if (Array.isArray(posisi)) {
    const jadwalPer = {};
    jadwal.forEach((s) => {
      jadwalPer[`${s.po_id}|${s.vendor_id}`] = s;
      jadwalPer[`${s.po_number}|${s.vendor_name}`] = s;
    });
    const aktif = posisi.flatMap((v) => (v.pos || []).map((r) => barisPoCmt(r, v, jadwalPer, hariIni)));
    barisCmt = [...aktif, ...barisPoCmtLunas(cmt, new Set(aktif.map((r) => `${r.nomor}|${r.pihak}`)))];
  } else {
    barisCmt = [...cmt.map((p) => barisTagihanCmt(p, hariIni)),
      ...jadwal.filter((s) => Number(sisaJadwal(s) || 0) > 0.5).map(barisJadwalCmt)];
  }
  return [...faktur.map((i) => barisFakturPemasok(i, hariIni)), ...barisCmt, ...penerimaan.map(barisPenerimaan)];
}

/** Belum lunas di atas (yang paling lama menunggu dulu), lalu yang sudah selesai (terbaru dulu). */
export function urutkanHutang(rows) {
  const acuan = (r) => String(r.jatuhTempo || r.tanggal || '9999');
  return [...rows].sort((a, b) => {
    const ta = TERBUKA.has(a.status) ? 0 : 1;
    const tb = TERBUKA.has(b.status) ? 0 : 1;
    if (ta !== tb) return ta - tb;
    return ta === 0 ? acuan(a).localeCompare(acuan(b)) : String(b.tanggal || '').localeCompare(String(a.tanggal || ''));
  });
}

export function cocokStatus(r, status) {
  if (!status || status === 'terbuka') return TERBUKA.has(r.status);
  if (status === 'semua') return true;
  if (status === 'terjadwal') return r.status === 'terjadwal' || Number(r.terjadwalSisa || 0) > 0.5;
  if (status === 'lewat') return TAGIHAN_TERBUKA.has(r.status) && Number(r.terlambat) > 0;
  return r.status === status;
}

/** Ringkasan (mengikuti penyaring jenis / nama / cari, tidak mengikuti pil status). */
export function ringkasHutang(rows) {
  const jumlah = (f) => rows.filter(f).reduce((t, r) => t + Number(r.sisa || 0), 0);
  // baris PO × penjahit membawa dua bagian: tertagih (sudah lolos QC) & terjadwalSisa (masih di penjahit)
  const tertagih = (r) => (r.tertagih != null ? Number(r.tertagih) : TAGIHAN_TERBUKA.has(r.status) ? Number(r.sisa || 0) : 0);
  const dijadwal = (r) => (r.terjadwalSisa != null ? Number(r.terjadwalSisa) : r.status === 'terjadwal' ? Number(r.sisa || 0) : 0);
  return {
    belumDibayar: rows.reduce((t, r) => t + (TERBUKA.has(r.status) ? tertagih(r) : 0), 0),
    lewat: jumlah((r) => TAGIHAN_TERBUKA.has(r.status) && Number(r.terlambat) > 0),
    terjadwal: rows.reduce((t, r) => t + (TERBUKA.has(r.status) ? dijadwal(r) : 0), 0),
    belumDifakturkan: jumlah((r) => r.status === 'belum_difakturkan'),
    draf: jumlah((r) => r.status === 'draf'),
    totalTerbuka: jumlah((r) => TERBUKA.has(r.status)),
    perCv: {
      DA: jumlah((r) => TERBUKA.has(r.status) && r.entity === 'DA'),
      SMU: jumlah((r) => TERBUKA.has(r.status) && r.entity === 'SMU'),
    },
    kirim: jumlahPerKelompokKirim(rows.filter((r) => TERBUKA.has(r.status) && dijadwal(r) > 0.5), dijadwal),
    belumDijurnal: rows.filter((r) => r.belumDijurnal),
  };
}


/** Petunjuk dari tautan lama (makeRedirect `fin-ap-hub` + tab / Beranda Keuangan) → pil status awal. */
const PETUNJUK_TAB = {
  aging: 'belum_dibayar', bills: 'terbuka', 'cmt-terjadwal': 'terjadwal', lewat: 'lewat',
  belum_dibayar: 'belum_dibayar', terjadwal: 'terjadwal', belum_difakturkan: 'belum_difakturkan',
};

// ─── Rincian popup ─────────────────────────────────────────────────────────────
function RincianTerjadwal({ row, onClose }) {
  const s = row.raw;
  return (
    <DetailPanel testId="hutang-rincian-jadwal" onClose={onClose}
      title={`${row.perkiraan ? 'Perkiraan hutang jahit' : 'Jadwal hutang CMT'} ${s.po_number}`}
      description={`${row.pihak} · ${ownerLabel(s.entity)}`}>
      <p className="text-sm text-muted-foreground">
        Jadwal (qty × upah) <b className="text-foreground tabular-nums">{fmt(s.scheduled_amount)}</b> · sudah lolos QC
        (jadi tagihan) <b className="text-foreground tabular-nums">{fmt(s.matured_amount)}</b> · belum jatuh tempo
        {' '}<b className="text-foreground tabular-nums">{fmt(row.sisa)}</b>.
        {s.kirim_pertama && <> Dikirim ke CMT {formatDateID(s.kirim_pertama)}.</>}
      </p>
      <p className="text-sm text-muted-foreground">
        {row.perkiraan
          ? 'Perkiraan PO DA: dihitung dari pcs di penjahit × upah jahit, tidak disimpan dan tanpa jurnal.'
          : 'Belum bisa dibayar: hutang nyata lahir saat barang lolos QC dan tampil sebagai tagihan CMT di daftar ini.'}
      </p>
      <JadwalBarisBarang lines={s.lines} testId="hutang-rincian-jadwal-barang" />
    </DetailPanel>
  );
}

function RincianTagihanCmt({ row, bolehBayar, bolehJurnal, onClose, onPay, onPost, onPosisi }) {
  const r = row.raw;
  const bisaBayar = cmtPayable(r);
  return (
    <DetailPanel testId="hutang-rincian-cmt" onClose={onClose} title={`Tagihan CMT ${r.invoice_number}`}
      description={`${row.pihak} · ${ownerLabel(r.entity)}`}
      actions={<>
        <Button variant="link" onClick={() => onPosisi(row.pihak)} data-testid="hutang-rincian-cmt-posisi">Lihat posisi CMT ini</Button>
        {bolehJurnal && row.belumDijurnal && <Button variant="outline" onClick={() => onPost(row)} data-testid="hutang-rincian-cmt-jurnal">Jurnal</Button>}
        {bolehBayar && CMT_PAYABLE.includes(r.status) && row.sisa > 0 && (
          <Button variant="success" onClick={() => onPay(row)} data-testid="hutang-rincian-cmt-bayar"><HandCoins className="w-4 h-4" />Bayar</Button>
        )}
      </>}>
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-sm">
        <div><div className="text-xs text-muted-foreground">PO</div><div className="font-medium">{row.ref || '—'}</div></div>
        <div><div className="text-xs text-muted-foreground">Tanggal</div><div>{row.tanggal ? formatDateID(row.tanggal) : '—'}</div></div>
        <div><div className="text-xs text-muted-foreground">Pcs lolos QC</div><div className="tabular-nums">{Number(r.total_pcs || 0).toLocaleString('id-ID')}</div></div>
        <div><div className="text-xs text-muted-foreground">Jurnal</div><div>{r.gl_posted ? 'Sudah dijurnal' : 'Belum dijurnal'}</div></div>
        <div><div className="text-xs text-muted-foreground">Total</div><div className="tabular-nums">{fmt(r.total)}</div></div>
        <div><div className="text-xs text-muted-foreground">Dibayar</div><div className="tabular-nums">{fmt(r.paid_amount)}</div></div>
        <div><div className="text-xs text-muted-foreground">Tertahan selisih</div><div className="tabular-nums">{fmt(r.blocked_amount)}</div></div>
        <div><div className="text-xs text-muted-foreground">Bisa dibayar</div><div className="font-semibold tabular-nums">{fmt(bisaBayar)}</div></div>
      </div>
      {Number(r.blocked_amount || 0) > 0 && (
        <p className="text-xs text-muted-foreground">Bagian yang tertahan karena selisih tagihan diselesaikan di Portal Produksi/Maklon › Tagihan CMT.</p>
      )}
    </DetailPanel>
  );
}

/** Rincian satu PO × penjahit (13 Des 2026): angka ringkas + tagihan per QC (PAY-CMT) di bawahnya. */
function RincianPoCmt({ row, manual, bolehBayar, bolehJurnal, onClose, onPay, onPost, onPosisi }) {
  const tagihan = row.raw.tagihan || [];
  const adaPotongan = Number(row.potongNota || 0) > 0.5 || Number(row.denda || 0) > 0.5;
  const angka = [
    ['Upah PO', row.komitmen > 0 ? `${fmt(row.komitmen)}${row.pcsKomitmen ? ` · ${row.pcsKomitmen.toLocaleString('id-ID')} pcs` : ''}` : '—'],
    ...(adaPotongan ? [
      ['Upah lolos QC', `${fmt(row.upahQc)} · ${row.pcsSetor.toLocaleString('id-ID')} pcs`],
      ['Potongan nota aksesoris', row.potongNota > 0.5 ? `− ${fmt(row.potongNota)}` : '—'],
      ['Potongan denda', row.denda > 0.5 ? `− ${fmt(row.denda)}` : '—'],
      ['Tagihan bersih (jadi hutang)', fmt(row.setorQc)],
    ] : [['Lolos QC (jadi hutang)', `${fmt(row.setorQc)} · ${row.pcsSetor.toLocaleString('id-ID')} pcs`]]),
    ['Sudah dibayar', fmt(row.dibayar)],
    ['Bisa dibayar sekarang', fmt(row.boleh)],
    ['Masih di penjahit', row.terjadwalSisa > 0.5 ? `${fmt(row.terjadwalSisa)}${row.pcsDiPenjahit ? ` · ${row.pcsDiPenjahit.toLocaleString('id-ID')} pcs` : ''}` : '—'],
    ['Tertahan selisih', fmt(row.ditahan)],
  ];
  return (
    <DetailPanel testId="hutang-rincian-pocmt" onClose={onClose} title={`Upah jahit ${row.nomor}`}
      description={`${row.pihak}${row.entity ? ` · ${ownerLabel(row.entity)}` : ''}`}
      actions={<>
        <Button variant="link" onClick={() => onPosisi(row.pihak)} data-testid="hutang-rincian-pocmt-posisi">Lihat semua PO penjahit ini</Button>
        {bolehBayar && row.boleh > 0.005 && (
          <Button variant="success" onClick={() => onPay(row)} data-testid="hutang-rincian-pocmt-bayar"><HandCoins className="w-4 h-4" />Bayar</Button>
        )}
      </>}>
      {manual && (
        <Notice tone="warning" icon={AlertTriangle} testId="hutang-rincian-pocmt-manual">
          {row.pihak} pernah dibayar {fmt(manual.jumlah)} lewat jurnal manual yang belum ditautkan ke tagihan. Tagihan di bawah
          mungkin sudah dibayar — cocokkan dengan bukti transfer sebelum menekan Bayar.
        </Notice>
      )}
      <div className="grid grid-cols-2 gap-3 text-sm md:grid-cols-3">
        {angka.map(([l, v]) => (
          <div key={l}><div className="text-xs text-muted-foreground">{l}</div><div className="font-medium tabular-nums">{v}</div></div>
        ))}
      </div>
      {row.notaMenunggu > 0.5 && (
        <Notice tone="info" icon={Receipt} testId="hutang-rincian-pocmt-nota">
          Nota aksesoris {(row.notaMenungguNomor || []).join(', ')} sisa {fmt(row.notaMenunggu)} akan memotong tagihan PO ini
          saat barang berikutnya lolos QC. Bila PO ditutup dan masih bersisa, sisanya ditagih terpisah ke penjahit (Piutang).
        </Notice>
      )}
      <p className="text-xs text-muted-foreground">
        Upah jadi hutang saat barang dari penjahit lolos QC; setiap QC mencatat satu tagihan (nomor PAY-CMT) di bawah ini.
        Potongan nota aksesoris dan denda mengurangi tagihannya. Bagian yang masih di penjahit belum bisa dibayar.
      </p>
      <Table data-testid="hutang-rincian-pocmt-tagihan">
        <TableHeader>
          <TableRow>
            <TableHead>Tagihan per QC</TableHead>
            <TableHead>Tanggal QC</TableHead>
            <TableHead className="text-right">Pcs</TableHead>
            {adaPotongan && <TableHead className="text-right">Upah</TableHead>}
            {adaPotongan && <TableHead className="text-right">Potongan</TableHead>}
            <TableHead className="text-right">{adaPotongan ? 'Tagihan bersih' : 'Nilai'}</TableHead>
            <TableHead className="text-right">Dibayar</TableHead>
            <TableHead className="text-right">Bisa dibayar</TableHead>
            <TableHead />
          </TableRow>
        </TableHeader>
        <TableBody>
          {tagihan.length === 0 && (
            <TableRow className="hover:bg-transparent">
              <TableCell colSpan={adaPotongan ? 9 : 7} className="p-0 [&>div]:py-6">
                <EmptyState icon={Receipt} title="Belum ada barang yang lolos QC" description="Tagihan muncul saat barang dari penjahit lolos QC." />
              </TableCell>
            </TableRow>
          )}
          {tagihan.map((t) => (
            <TableRow key={t.id}>
              <TableCell className="whitespace-nowrap">{t.nomor}</TableCell>
              <TableCell className="whitespace-nowrap">{t.tanggal ? formatDateID(t.tanggal) : '—'}</TableCell>
              <TableCell className="text-right tabular-nums">{Number(t.pcs || 0).toLocaleString('id-ID')}</TableCell>
              {adaPotongan && <TableCell className="text-right tabular-nums whitespace-nowrap">{fmt(t.upah ?? t.nilai)}</TableCell>}
              {adaPotongan && (
                <TableCell className="text-right tabular-nums whitespace-nowrap">
                  {Number(t.potong_nota || 0) + Number(t.denda || 0) > 0.5 ? (
                    <>
                      <span className="block">− {fmt(Number(t.potong_nota || 0) + Number(t.denda || 0))}</span>
                      <span className="block text-xs text-muted-foreground">
                        {[Number(t.potong_nota || 0) > 0.5 && `nota ${(t.nota_nomor || []).join(', ') || 'aksesoris'}`,
                          Number(t.denda || 0) > 0.5 && `denda ${(t.denda_nomor || []).join(', ')}`.trim()].filter(Boolean).join(' · ')}
                      </span>
                    </>
                  ) : '—'}
                </TableCell>
              )}
              <TableCell className="text-right tabular-nums whitespace-nowrap">{fmt(t.nilai)}</TableCell>
              <TableCell className="text-right tabular-nums whitespace-nowrap">{fmt(t.dibayar)}</TableCell>
              <TableCell className="text-right tabular-nums whitespace-nowrap">{fmt(t.boleh_dibayar)}</TableCell>
              <TableCell className="text-right">
                {bolehJurnal && !t.terjurnal && Number(t.nilai) > 0.5 && (
                  <Button size="sm" variant="outline" onClick={() => onPost({ raw: { id: t.id }, nomor: t.nomor })}>Jurnal</Button>
                )}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </DetailPanel>
  );
}

// ─── Layar ─────────────────────────────────────────────────────────────────────
export default function HutangModule({ token, initialStatus, hasPerm }) {
  const cv = useCvOr();
  const gabungan = cv === CV_ALL;
  // 14 Nov 2026: Bayar / Jurnal mengikuti centang (server: gerbang modul), bukan kode peran keuangan.
  const bolehBayar = punyaCentang(hasPerm, CENTANG_BAYAR);
  const bolehJurnal = punyaCentang(hasPerm, CENTANG_JURNAL_CMT);
  const [data, setData] = useState({ faktur: [], cmt: [], jadwal: [], penerimaan: [], posisi: undefined, manual: null });
  const [bayarPo, setBayarPo] = useState(null);   // 13 Des 2026: Bayar satu PO × penjahit (bayar gabungan CMT)
  const [loading, setLoading] = useState(true);
  const [gagal, setGagal] = useState([]);
  const [status, setStatus] = useState(() => initialStatus || PETUNJUK_TAB[ambilPetunjukTab('fin-ap-hub')] || 'terbuka');
  const [jenis, setJenis] = useState('');
  const [pihak, setPihak] = useState('');
  const [cari, setCari] = useState('');
  const [rincian, setRincian] = useState(null);
  const [buatFaktur, setBuatFaktur] = useState(null);
  const [bayar, setBayar] = useState(null);
  const [menyetujui, setMenyetujui] = useState(false);
  const [tampilan, setTampilan] = useState('daftar');
  const [cariCmt, setCariCmt] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    const sumber = [
      ['faktur', 'faktur pemasok', '/api/rahaza/ap-invoices?limit=5000', (d) => (Array.isArray(d) ? d : d?.items || [])],
      ['cmt', 'tagihan CMT', '/api/production/cmt-billing?business_type=all', (d) => d?.items || []],
      ['jadwal', 'hutang CMT terjadwal', '/api/production/cmt-billing/schedules?perkiraan_internal=1', (d) => d?.items || []],
      ['penerimaan', 'penerimaan belum difakturkan', '/api/rahaza/grs/available-for-invoice', (d) => d?.items || []],
      // 13 Des 2026: upah CMT satu baris per PO × penjahit (hitungan Posisi per CMT) + bayar manual yang belum tertaut
      ['posisi', 'posisi upah CMT', '/api/dewi/maklon/finance/cmt-posisi', (d) => d?.vendors],
      ['manual', 'pembayaran CMT lewat jurnal manual', '/api/dewi/maklon/finance/cmt-bayar-manual', (d) => d || null],
    ];
    const hasil = await Promise.all(sumber.map(async ([key, label, url, ambil]) => {
      try { return [key, ambil(await apiGet(url)), null]; } catch (e) {
        return [key, ['posisi', 'manual'].includes(key) ? undefined : [], `${label}: ${e?.message || e}`];
      }
    }));
    setData(Object.fromEntries(hasil.map(([k, v]) => [k, v])));
    const err = hasil.map(([, , e]) => e).filter(Boolean);
    setGagal(err);
    if (err.length) toast.error(`Sebagian data hutang gagal dimuat: ${err.join('; ')}`);
    setLoading(false);
  }, []);
  useEffect(() => { load(); }, [load]);

  const semua = useMemo(() => urutkanHutang(susunHutang(data)), [data]);
  // penyaring selain status — dasar hitungan pil dan ringkasan
  const dasar = useMemo(() => {
    const s = cari.trim().toLowerCase();
    return semua.filter((r) => (!jenis || r.jenis === jenis) && (!pihak || r.pihak === pihak)
      && (!s || [r.nomor, r.pihak, r.ref].filter(Boolean).some((v) => String(v).toLowerCase().includes(s))));
  }, [semua, jenis, pihak, cari]);
  const rows = useMemo(() => dasar.filter((r) => cocokStatus(r, status)), [dasar, status]);
  const hitung = (st) => dasar.filter((r) => cocokStatus(r, st)).length;
  const ringkas = useMemo(() => ringkasHutang(dasar), [dasar]);
  const daftarPihak = useMemo(() => [...new Set(semua.filter((r) => !jenis || r.jenis === jenis).map((r) => r.pihak))]
    .sort((a, b) => a.localeCompare(b, 'id')), [semua, jenis]);
  const { page, setPage, totalPages, paged, pageSize } = useClientPagination(rows, 25);
  useEffect(() => { setPage(1); }, [status, jenis, pihak, cari, setPage]);

  const pilStatus = [
    { key: 'terbuka', label: 'Belum lunas' }, { key: 'terjadwal', label: 'Masih di penjahit' },
    { key: 'belum_difakturkan', label: 'Belum difakturkan' }, { key: 'draf', label: 'Belum disetujui' },
    { key: 'belum_dibayar', label: 'Belum dibayar' }, { key: 'sebagian', label: 'Dibayar sebagian' },
    { key: 'lewat', label: 'Lewat jatuh tempo' }, { key: 'lunas', label: 'Lunas' }, { key: 'semua', label: 'Semua' },
  ].map((o) => ({ ...o, count: hitung(o.key) }))
    .filter((o) => o.key !== 'draf' || o.count > 0 || status === 'draf');
  // 16 Nov 2026 (owner: "uinya buruk sekali"): dulu 8 pil status di toolbar (pecah 2–4 baris) + ringkasan satu kalimat
  // panjang. Kini status = satu pilihan; ringkasan = kartu angka yang sekaligus memilih statusnya.
  const kartu = [
    { key: 'belum_dibayar', label: 'Belum dibayar', value: fmt(ringkas.belumDibayar), accent: ringkas.lewat > 0.5 ? 'danger' : 'default',
      sub: ringkas.lewat > 0.5 ? (Math.abs(ringkas.lewat - ringkas.belumDibayar) < 1 ? 'semua lewat jatuh tempo' : `${fmt(ringkas.lewat)} lewat jatuh tempo`) : undefined,
      subTone: 'danger', hint: 'Tagihan pemasok & CMT yang sudah jadi hutang dan bisa dibayar.' },
    { key: 'terjadwal', label: 'Masih di penjahit', value: fmt(ringkas.terjadwal),
      sub: <RincianUmurKirim kirim={ringkas.kirim} format={formatRupiahShort} testId="hutang-umur-kirim" />,
      hint: 'Upah jahit barang yang masih di CMT; belum bisa dibayar. Jadi hutang saat barang lolos QC.' },
    ringkas.belumDifakturkan > 0.5 && { key: 'belum_difakturkan', label: 'Belum difakturkan', value: fmt(ringkas.belumDifakturkan),
      hint: 'Barang pemasok sudah diterima tetapi tagihannya belum dibuat (penerimaan lama, atau tagihan otomatis gagal — lihat Rekonsiliasi PO).' },
    { key: 'terbuka', label: 'Total belum lunas', value: fmt(ringkas.totalTerbuka), accent: 'primary', testId: 'hutang-total',
      sub: [gabungan && `CV Dewi Aditya ${formatRupiahShort(ringkas.perCv.DA)} · CV Sukma ${formatRupiahShort(ringkas.perCv.SMU)}`,
        ringkas.draf > 0 && `termasuk tagihan belum disetujui ${fmt(ringkas.draf)}`].filter(Boolean).join(' · ') || undefined,
      hint: 'Belum dibayar + terjadwal + belum difakturkan.' },
  ].filter(Boolean);

  const setujui = async (inv) => {
    setMenyetujui(true);
    try {
      const out = await apiPost(`/api/rahaza/ap-invoices/${inv.id}/send`, {});
      const posting = out?._posting_result;
      if (posting?.ok) toast.success(`Faktur ${inv.invoice_number} disetujui & dicatat ke buku besar`);
      else {
        toast.warning(`Faktur ${inv.invoice_number} disetujui, tetapi BELUM tercatat ke buku besar: `
          + `${posting?.error || 'hasil posting tidak diketahui'}. Perbaiki penyebabnya lalu posting ulang.`, { duration: 10000 });
      }
      setRincian(null);
      await load();
    } catch (e) { toast.error(e.message); } finally { setMenyetujui(false); }
  };
  const jurnalCmt = async (row) => {
    try {
      const out = await apiPost(`/api/dewi/maklon/finance/cmt-payments/${row.raw.id}/post-ap`, {});
      toast.success(`Tagihan CMT ${row.nomor} dijurnal${out?.je_number ? ` · ${out.je_number}` : ''}`);
      setRincian(null);
      await load();
    } catch (e) { toast.error(e.message); }
  };
  const bisaBayar = (r) => bolehBayar && (r.src === 'cmt'
    // tombol ada selama masih bersisa; dialog menjelaskan bila semuanya tertahan (bisa dibayar 0)
    ? CMT_PAYABLE.includes(r.raw.status) && r.sisa > 0
    : r.src === 'ap' && canPay(r.raw));
  const buka = (r) => (r.src === 'gr' ? setBuatFaktur(r.raw) : setRincian(r));
  const manualVendor = (r) => (r.src === 'pocmt' && r.vendorId ? data.manual?.per_vendor?.[r.vendorId] : null) || null;
  const bayarBarisPo = async (r) => {
    const m = manualVendor(r);
    if (m && !(await confirmDialog({
      title: `Bayar ${r.pihak}?`,
      body: `${r.pihak} pernah dibayar ${fmt(m.jumlah)} lewat jurnal manual yang belum ditautkan ke tagihan. Pastikan tagihan `
        + `${r.nomor} memang belum dibayar (cek bukti transfer) supaya tidak dibayar dua kali.`,
      confirmLabel: 'Sudah dicek, lanjut bayar',
    }))) return;
    setRincian(null);
    setBayarPo({ vendor_id: r.vendorId, vendor_name: r.pihak,
      tagihan: (r.raw.tagihan || []).filter((t) => Number(t.boleh_dibayar) > 0.005) });
  };

  const kolom = 8;
  const detail = rincian && (
    rincian.src === 'ap' ? (
      <InvoiceDetail inv={rincian.raw} token={token} onClose={() => setRincian(null)} onSend={setujui} sending={menyetujui}
        onPay={bolehBayar ? (inv) => { setRincian(null); setBayar(inv); } : null}
        onBatal={() => { setRincian(null); load(); }} onUbah={() => { setRincian(null); load(); }} />
    ) : rincian.src === 'pocmt' ? (
      <RincianPoCmt row={rincian} manual={manualVendor(rincian)} bolehBayar={bolehBayar} bolehJurnal={bolehJurnal}
        onClose={() => setRincian(null)} onPost={jurnalCmt} onPay={bayarBarisPo}
        onPosisi={(nama) => { setRincian(null); setCariCmt(nama || ''); setTampilan('cmt'); }} />
    ) : rincian.src === 'cmt' ? (
      <RincianTagihanCmt row={rincian} bolehBayar={bolehBayar} bolehJurnal={bolehJurnal} onClose={() => setRincian(null)} onPost={jurnalCmt}
        onPay={(r) => { setRincian(null); setBayar(r.raw); }}
        onPosisi={(nama) => { setRincian(null); setCariCmt(nama || ''); setTampilan('cmt'); }} />
    ) : <RincianTerjadwal row={rincian} onClose={() => setRincian(null)} />
  );
  const pilihTampilan = (
    <ViewToggle value={tampilan} onChange={(k) => { setCariCmt(''); setTampilan(k); }} options={TAMPILAN_HUTANG} testId="hutang-tampilan" denganTeks />
  );
  if (tampilan === 'cmt') {
    return <PosisiCmt key={cariCmt} token={token} hasPerm={hasPerm} toggle={pilihTampilan} cariAwal={cariCmt} />;
  }

  return (
    <PageLayout
      testId="fin-hutang"
      title="Hutang"
      subtitle="Semua hutang ke pemasok dan CMT. Klik kartu angka untuk menyaring daftarnya."
      filters={<>
        <div className="relative w-full sm:w-52">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
          <Input className="pl-8" placeholder="Cari nama, no. PO, no. tagihan" value={cari}
            onChange={(e) => setCari(e.target.value)} data-testid="hutang-cari" />
        </div>
        <SmartNativeSelect value={jenis} onChange={(e) => { setJenis(e.target.value); setPihak(''); }} searchable={false}
          className="h-9 w-36" aria-label="Jenis hutang" data-testid="hutang-jenis">
          <option value="">Semua jenis</option>
          <option value="pemasok">Pemasok</option>
          <option value="cmt">CMT</option>
        </SmartNativeSelect>
        <SmartNativeSelect value={pihak} onChange={(e) => setPihak(e.target.value)} className="h-9 w-full sm:w-52"
          aria-label="Nama pemasok atau CMT" data-testid="hutang-pihak">
          <option value="">Semua pemasok & CMT</option>
          {daftarPihak.map((n) => <option key={n} value={n}>{n}</option>)}
        </SmartNativeSelect>
        <SmartNativeSelect value={status} onChange={(e) => setStatus(e.target.value)} searchable={false}
          className="h-9 w-full sm:w-52" aria-label="Status hutang" data-testid="hutang-status">
          {pilStatus.map((o) => <option key={o.key} value={o.key}>{`${o.label} (${o.count})`}</option>)}
        </SmartNativeSelect>
      </>}
      tools={<>
        {pilihTampilan}
        <TombolUnduh namaBerkas={`hutang-${todayWIB()}`} namaLembar="Hutang" baris={rows} testId="hutang-unduh"
          kolom={[
            { label: 'Nomor', nilai: (r) => r.nomor || '' }, { label: 'Jenis', nilai: (r) => JENIS[r.jenis] },
            { label: 'Pemasok / CMT', nilai: (r) => r.pihak }, { label: 'Referensi', nilai: (r) => r.ref || '' },
            { label: 'CV', nilai: (r) => (r.entity ? ownerLabel(r.entity) : '') },
            { label: 'Tanggal', nilai: (r) => (r.tanggal ? formatDateID(r.tanggal) : '') },
            { label: 'Jatuh tempo', nilai: (r) => (r.jatuhTempo && r.src !== 'jadwal' ? formatDateID(r.jatuhTempo) : '') },
            { label: 'Umur', nilai: (r) => (r.umurKirim?.hari != null ? `${r.umurKirim.hari} hari sejak kirim ke CMT` : teksJatuhTempo(r.terlambat)) },
            { label: 'Total', nilai: (r) => r.total }, { label: 'Sisa', nilai: (r) => r.sisa },
            { label: 'Status', nilai: (r) => STATUS_HUTANG[r.status]?.label || r.status },
          ]} />
        <Button variant="outline" size="icon" onClick={load} title="Muat ulang" aria-label="Muat ulang" data-testid="hutang-muat-ulang">
          <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
        </Button>
      </>}
      summary={<>
        {gagal.length > 0 && <Notice tone="danger" icon={AlertTriangle} title="Sebagian data gagal dimuat">{gagal.join(' · ')}</Notice>}
        {!(loading && !semua.length) && (
          <div className={`grid grid-cols-2 gap-3 ${kartu.length > 3 ? 'lg:grid-cols-4' : 'lg:grid-cols-3'}`} data-testid="hutang-ringkasan">
            {kartu.map((k) => (
              <StatTile key={k.key} label={k.label} value={k.value} accent={k.accent} sub={k.sub} subTone={k.subTone}
                hint={k.hint} testId={k.testId || `hutang-kartu-${k.key}`} onClick={() => setStatus(k.key)}
                className={status === k.key ? 'border-[hsl(var(--primary)/0.6)] ring-1 ring-[hsl(var(--primary)/0.35)]' : undefined} />
            ))}
          </div>
        )}
        {Number(data.manual?.total || 0) > 0.5 && (
          <Notice tone="warning" icon={AlertTriangle} title="Ada pembayaran CMT lewat jurnal manual" testId="hutang-bayar-manual">
            {fmt(data.manual.total)} dibayar ke penjahit lewat jurnal manual dan belum ditautkan ke tagihan mana pun. Baris yang
            bertanda "Ada bayar manual" mungkin sudah dibayar — cocokkan dengan bukti transfer sebelum menekan Bayar.
          </Notice>
        )}
        {ringkas.belumDijurnal.length > 0 && (
          <Notice tone="warning" icon={AlertTriangle} testId="hutang-belum-dijurnal">
            {ringkas.belumDijurnal.length} tagihan CMT ({fmt(ringkas.belumDijurnal.reduce((t, r) => t + Number(r.tertagih ?? r.sisa), 0))}) belum
            dijurnal sehingga belum masuk buku besar — tekan Jurnal di barisnya.
          </Notice>
        )}
      </>}
      detail={detail}
      footer={rows.length > pageSize && (
        <PaginationLite page={page} totalPages={totalPages} total={rows.length} pageSize={pageSize} onPageChange={setPage} />
      )}
    >
      <GlassCard className="p-0 overflow-x-auto">
        {loading && !semua.length ? (
          <div className="space-y-2 p-4">{Array.from({ length: 5 }).map((_, i) => <Skeleton key={i} className="h-11 rounded-lg" />)}</div>
        ) : (
          <Table data-testid="hutang-tabel" className="md:min-w-0">
            <TableHeader>
              <TableRow>
                <TableHead>Nomor</TableHead>
                <TableHead>Pemasok / CMT</TableHead>
                <TableHead>Referensi</TableHead>
                <TableHead>Tanggal</TableHead>
                <TableHead>Umur</TableHead>
                <TableHead className="text-right">Sisa</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="text-right">Aksi</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.length === 0 && (
                <TableRow className="hover:bg-transparent">
                  <TableCell colSpan={kolom} className="p-0 [&>div]:py-8">
                    <EmptyState icon={Receipt} testId="hutang-kosong"
                      title={semua.length ? 'Tidak ada hutang yang cocok' : 'Belum ada hutang'}
                      description={semua.length ? 'Ubah pencarian atau penyaring.'
                        : 'Hutang muncul dari faktur pemasok, penerimaan barang, tagihan CMT, dan jadwal upah jahit PO.'} />
                  </TableCell>
                </TableRow>
              )}
              {paged.map((r) => (
                <TableRow key={r.key} data-testid={`hutang-baris-${r.key}`}>
                  <TableCell className="min-w-[8rem]">
                    <Button variant="link" size="sm" className="h-auto p-0 font-semibold" onClick={() => buka(r)}
                      data-testid={`hutang-buka-${r.key}`}>{r.nomor || '—'}</Button>
                    <div className="flex flex-wrap gap-1">
                      {/* 14 Des 2026: label Perkiraan hanya selama belum ada setoran lolos QC (sudah ada tagihan = hutang nyata) */}
                      {r.perkiraan && !(Number(r.setorQc || 0) > 0.5) && <StatusBadge status="perkiraan" label="Perkiraan" tone="muted" testId={`hutang-perkiraan-${r.key}`} />}
                      {r.antarCv && <StatusBadge status="antar-cv" label="Antar CV" tone="info" />}
                      {r.belumDijurnal && <StatusBadge status="belum-dijurnal" label="Belum dijurnal" tone="warning" />}
                      {manualVendor(r) && TERBUKA.has(r.status) && r.tertagih > 0.5 && (
                        <StatusBadge status="bayar-manual" label="Ada bayar manual" tone="warning" testId={`hutang-manual-${r.key}`} />
                      )}
                    </div>
                  </TableCell>
                  <TableCell>
                    {r.pihak}
                    <span className="block text-xs text-muted-foreground">
                      {[JENIS[r.jenis], gabungan && r.entity ? ownerLabel(r.entity) : null].filter(Boolean).join(' · ')}
                    </span>
                  </TableCell>
                  <TableCell className="text-xs text-muted-foreground">
                    {r.src === 'pocmt' ? (
                      <div className="space-y-0.5" data-testid={`hutang-ref-${r.key}`}>
                        {r.setorQc > 0.5 && (
                          <div className="text-foreground">Lolos QC {r.pcsSetor.toLocaleString('id-ID')} pcs · {fmt(r.setorQc)}
                            {r.dibayar > 0.5 && <span className="text-muted-foreground"> · dibayar {fmt(r.dibayar)}</span>}</div>
                        )}
                        {r.terjadwalSisa > 0.5 && (
                          <div>Masih di penjahit{r.pcsDiPenjahit ? ` ${r.pcsDiPenjahit.toLocaleString('id-ID')} pcs` : ''} · {fmt(r.terjadwalSisa)}</div>
                        )}
                        {r.status === 'lunas' && <div>Lunas</div>}
                      </div>
                    ) : (r.ref || '—')}
                  </TableCell>
                  <TableCell className="whitespace-nowrap">{r.tanggal ? formatDateID(r.tanggal) : '—'}</TableCell>
                  <TableCell>
                    {r.src === 'pocmt' ? (<>
                      {r.tertagih > 0.5 && r.menungguBayar != null && (
                        <span className="block text-xs" data-testid={`hutang-tunggu-${r.key}`}>menunggu dibayar {Math.max(r.menungguBayar, 0)} hari</span>
                      )}
                      {r.umurKirim && <UmurKirim hari={r.umurKirim.hari} kelompok={r.umurKirim.kelompok} testId={`hutang-umur-${r.key}`} />}
                    </>) : r.status === 'terjadwal'
                      ? <UmurKirim hari={r.umurKirim?.hari} kelompok={r.umurKirim?.kelompok} testId={`hutang-umur-${r.key}`} />
                      : <UmurJatuhTempo hari={r.terlambat} testId={`hutang-umur-${r.key}`} />}
                  </TableCell>
                  <TableCell className="text-right tabular-nums whitespace-nowrap">
                    {r.src === 'pocmt' ? (<>
                      <span className="font-medium" data-testid={`hutang-sisa-${r.key}`}>{fmt(r.status === 'terjadwal' ? r.terjadwalSisa : r.tertagih)}</span>
                      <span className="block text-xs text-muted-foreground">
                        {r.status === 'terjadwal' ? 'belum bisa dibayar' : r.status === 'lunas' ? `dari ${fmt(r.total)}`
                          : r.terjadwalSisa > 0.5 ? `+ ${fmt(r.terjadwalSisa)} masih di penjahit` : 'bisa dibayar'}
                      </span>
                    </>) : (<>
                      <span className="font-medium" data-testid={`hutang-sisa-${r.key}`}>{fmt(r.sisa)}</span>
                      {Math.abs(Number(r.total) - Number(r.sisa)) > 0.5 && (
                        <span className="block text-xs text-muted-foreground">dari {fmt(r.total)}</span>
                      )}
                    </>)}
                  </TableCell>
                  <TableCell><StatusBadge status={r.status} label={STATUS_HUTANG[r.status]?.label} tone={STATUS_HUTANG[r.status]?.tone} /></TableCell>
                  <TableCell className="text-right whitespace-nowrap">
                    <div className="flex items-center justify-end gap-1">
                      {r.src === 'gr' && (
                        <Button size="sm" variant="outline" onClick={() => setBuatFaktur(r.raw)} data-testid={`hutang-buat-faktur-${r.key}`}>Buat faktur</Button>
                      )}
                      {r.src === 'ap' && r.status === 'draf' && (
                        <Button size="sm" variant="outline" onClick={() => setRincian(r)} data-testid={`hutang-setujui-${r.key}`}>Setujui</Button>
                      )}
                      {bolehJurnal && r.belumDijurnal && r.src !== 'pocmt' && (
                        <Button size="sm" variant="outline" onClick={() => jurnalCmt(r)} title="Catat tagihan CMT ini ke buku besar"
                          data-testid={`hutang-jurnal-${r.key}`}>Jurnal</Button>
                      )}
                      {bisaBayar(r) && (
                        <Button size="sm" variant="success" onClick={() => setBayar(r.raw)} data-testid={`hutang-bayar-${r.key}`}>Bayar</Button>
                      )}
                      {r.src === 'pocmt' && bolehBayar && r.boleh > 0.005 && (
                        <Button size="sm" variant="success" onClick={() => bayarBarisPo(r)} data-testid={`hutang-bayar-${r.key}`}>Bayar</Button>
                      )}
                      {(r.src === 'jadwal' || r.src === 'pocmt') && (
                        <Button size="sm" variant="outline" onClick={() => setRincian(r)} data-testid={`hutang-rincian-${r.key}`}>Rincian</Button>
                      )}
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </GlassCard>

      {bayarPo && (
        <BayarCmtGabungan token={token} vendor={bayarPo} onClose={() => setBayarPo(null)} onDone={() => { setBayarPo(null); load(); }} />
      )}

      {buatFaktur && (
        <CreateInvoicePanel key={buatFaktur.id} token={token} gr={buatFaktur} onClose={() => setBuatFaktur(null)}
          onCreated={() => { setBuatFaktur(null); load(); }} />
      )}
      {bayar && <PayInvoiceModal token={token} inv={bayar} onClose={() => setBayar(null)} onPaid={() => load()} />}
    </PageLayout>
  );
}
