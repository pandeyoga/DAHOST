/**
 * Catat kedatangan barang PO (13 Des 2026, Fase 3a — keputusan owner):
 * satu PO = satu nomor penerimaan; setiap kiriman pemasok dicatat di sini sebagai kedatangan ke-n.
 * Per barang: qty di surat jalan, qty yang benar-benar datang, qty bermasalah + jenisnya. Disimpan = langsung masuk
 * stok (barang bermasalah ke karantina) dan tagihan pemasok terbit otomatis untuk qty yang diterima.
 */
import React, { useEffect, useState } from 'react';
import { toast } from 'sonner';
import SmartNativeSelect from '@/components/ui/smart-native-select';
import { Input } from '@/components/ui/input';
import DatePicker from '@/components/ui/date-picker';
import FormPopup, { Isian } from '@/components/ui/form-popup';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Notice } from '../moduleAtoms';
import RollLinesEditor from './RollLinesEditor';
import { fmtQty } from './rollLines';

const JENIS_MASALAH = [
  ['salah_barang', 'Salah barang'], ['rusak', 'Rusak / cacat'], ['warna', 'Warna tidak sesuai'],
  ['ukuran', 'Ukuran tidak sesuai'], ['kemasan_rusak', 'Kemasan rusak'], ['lainnya', 'Lainnya'],
];
const n = (v) => { const x = parseFloat(v); return Number.isFinite(x) ? x : 0; };

export default function CatatKedatanganPopup({ token, po, onClose, onSaved }) {
  const [lokasi, setLokasi] = useState([]);
  const [lokasiId, setLokasiId] = useState(po.lokasi_kirim_id || '');
  const [tgl, setTgl] = useState('');
  const [sj, setSj] = useState('');
  const [baris, setBaris] = useState(() => (po.baris || []).map((b) => ({
    ...b, qty_sj: '', qty_datang: '', qty_bermasalah: '', jenis_masalah: '', catatan: '', rolls: [],
  })));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    fetch('/api/rahaza/storage-locations', { headers: { Authorization: `Bearer ${token}` } })
      .then((r) => (r.ok ? r.json() : []))
      .then((d) => setLokasi(Array.isArray(d) ? d : (d?.items || [])))
      .catch(() => setLokasi([]));
  }, [token]);

  const ubah = (i, patch) => setBaris((b) => b.map((x, j) => (j === i ? { ...x, ...patch } : x)));
  const diterima = (b) => Math.max(n(b.qty_datang === '' ? b.qty_sj : b.qty_datang) - n(b.qty_bermasalah), 0);

  const simpan = async () => {
    const isi = baris.filter((b) => n(b.qty_sj) > 0 || n(b.qty_datang) > 0);
    if (!isi.length) return setError('Isi qty yang datang minimal untuk satu barang.');
    if (!lokasiId) return setError('Pilih lokasi simpan barang yang datang.');
    setSaving(true); setError('');
    try {
      const lok = lokasi.find((l) => String(l.id) === String(lokasiId));
      const r = await fetch(`/api/warehouse/receiving/po/${po.po_id}/kedatangan`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({
          location_id: lokasiId, location_name: lok ? [lok.code, lok.name].filter(Boolean).join(' - ') : '',
          tanggal_transaksi: tgl || undefined, surat_jalan_no: sj,
          lines: isi.map((b) => ({
            po_item_id: b.po_item_id, qty_sj: n(b.qty_sj || b.qty_datang),
            qty_datang: b.qty_datang === '' ? n(b.qty_sj) : n(b.qty_datang), qty_bermasalah: n(b.qty_bermasalah),
            jenis_masalah: b.jenis_masalah, catatan: b.catatan,
            rolls: b.pakai_roll ? (b.rolls || []).filter((l) => parseFloat(l.qty) > 0) : [],
          })),
        }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : 'Gagal mencatat kedatangan');
      toast.success(`Kedatangan ${d.receipt_number || ''} tercatat — stok bertambah dan tagihan pemasok terbit.`);
      onSaved(d);
    } catch (e) {
      setError(e.message);
    } finally { setSaving(false); }
  };

  return (
    <FormPopup open onClose={onClose} ukuran="panjang" testId="kedatangan-popup"
      judul={`Catat kedatangan — ${po.nomor_penerimaan || po.po_number}`}
      keterangan={`PO ${po.po_number} dari ${po.pemasok}. Isi yang benar-benar datang hari ini; sisanya tetap menunggu di nomor penerimaan yang sama.`}
      onSimpan={simpan} menyimpan={saving} galat={error} labelSimpan="Simpan kedatangan">
      <div className="grid gap-4 sm:grid-cols-3">
        <Isian label="Lokasi simpan" wajib>
          <SmartNativeSelect value={lokasiId} onChange={(e) => setLokasiId(e.target.value)} data-testid="kedatangan-lokasi">
            <option value="">Pilih lokasi</option>
            {lokasi.map((l) => <option key={l.id} value={l.id}>{[l.code, l.name].filter(Boolean).join(' - ')}</option>)}
          </SmartNativeSelect>
        </Isian>
        <Isian label="Tanggal barang datang" petunjuk="Kosong = hari ini.">
          <DatePicker value={tgl} onChange={setTgl} placeholder="Hari ini" testId="kedatangan-tanggal" />
        </Isian>
        <Isian label="No. surat jalan pemasok" htmlFor="kedatangan-sj">
          <Input id="kedatangan-sj" value={sj} onChange={(e) => setSj(e.target.value)} data-testid="kedatangan-sj" />
        </Isian>
      </div>
      <div className="overflow-x-auto rounded-lg border border-[var(--glass-border)]">
        <Table data-testid="kedatangan-baris">
          <TableHeader>
            <TableRow>
              <TableHead>Barang</TableHead>
              <TableHead className="text-right">Sisa PO</TableHead>
              <TableHead className="text-right">Di surat jalan</TableHead>
              <TableHead className="text-right">Datang (dihitung)</TableHead>
              <TableHead className="text-right">Bermasalah</TableHead>
              <TableHead>Jenis masalah</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {baris.map((b, i) => (
              <TableRow key={b.po_item_id}>
                <TableCell className="min-w-[10rem]">
                  <p className="font-medium">{b.nama}</p>
                  {b.material_code && <p className="text-xs text-muted-foreground">{b.material_code}</p>}
                </TableCell>
                <TableCell className="whitespace-nowrap text-right tabular-nums">{fmtQty(b.sisa)} {b.satuan}</TableCell>
                <TableCell className="text-right">
                  <Input type="number" min="0" inputMode="decimal" className="ml-auto w-24 text-right" value={b.qty_sj}
                    onChange={(e) => ubah(i, { qty_sj: e.target.value })} aria-label={`Qty surat jalan ${b.nama}`}
                    data-testid={`kedatangan-sj-${i}`} />
                </TableCell>
                <TableCell className="text-right">
                  <Input type="number" min="0" inputMode="decimal" className="ml-auto w-24 text-right" value={b.qty_datang}
                    placeholder={b.qty_sj || '0'} onChange={(e) => ubah(i, { qty_datang: e.target.value })}
                    aria-label={`Qty datang ${b.nama}`} data-testid={`kedatangan-datang-${i}`} />
                </TableCell>
                <TableCell className="text-right">
                  <Input type="number" min="0" inputMode="decimal" className="ml-auto w-24 text-right" value={b.qty_bermasalah}
                    onChange={(e) => ubah(i, { qty_bermasalah: e.target.value })} aria-label={`Qty bermasalah ${b.nama}`}
                    data-testid={`kedatangan-masalah-${i}`} />
                </TableCell>
                <TableCell className="min-w-[10rem]">
                  {n(b.qty_bermasalah) > 0 ? (
                    <div className="space-y-1">
                      <SmartNativeSelect searchable={false} value={b.jenis_masalah}
                        onChange={(e) => ubah(i, { jenis_masalah: e.target.value })} data-testid={`kedatangan-jenis-${i}`}>
                        <option value="">Pilih jenis</option>
                        {JENIS_MASALAH.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
                      </SmartNativeSelect>
                      <Input placeholder="Catatan" value={b.catatan} onChange={(e) => ubah(i, { catatan: e.target.value })}
                        aria-label={`Catatan masalah ${b.nama}`} />
                    </div>
                  ) : <span className="text-xs text-muted-foreground">—</span>}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      {baris.some((b) => n(b.qty_sj) > 0 && n(b.qty_datang || b.qty_sj) < n(b.qty_sj)) && (
        <Notice tone="warning" testId="kedatangan-kurang">
          Ada barang yang datang kurang dari surat jalan. Kekurangannya tidak ditagih dan dicatat untuk Pengadaan.
        </Notice>
      )}
      {baris.map((b, i) => (b.pakai_roll && diterima(b) > 0 ? (
        <RollLinesEditor key={`roll-${b.po_item_id}`} lines={b.rolls} accepted={diterima(b) * (b.faktor || 1)}
          unit={b.satuan_stok} onChange={(lines) => ubah(i, { rolls: lines })} testPrefix={`kedatangan-roll-${i}`}
          title={`Gulungan ${b.nama}`}
          subtitle={`Kain dilacak per gulungan. Total harus ${fmtQty(diterima(b) * (b.faktor || 1))} ${b.satuan_stok}.`} />
      ) : null))}
    </FormPopup>
  );
}
