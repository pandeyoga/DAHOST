/**
 * Jasa selesai (13 Des 2026, Fase 4): jasa dari PO tidak lewat Gudang. Pengadaan mencatat jasa yang sudah dikerjakan
 * pemasok → menjadi kedatangan ke-n di nomor penerimaan PO, langsung jadi biaya dan tagihan pemasok otomatis.
 */
import React, { useState } from 'react';
import { toast } from 'sonner';
import { Input } from '@/components/ui/input';
import DatePicker from '@/components/ui/date-picker';
import FormPopup, { Isian } from '@/components/ui/form-popup';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';

const n = (v) => { const x = parseFloat(v); return Number.isFinite(x) ? x : 0; };
const fmt = (v) => Number(v || 0).toLocaleString('id-ID', { maximumFractionDigits: 4 });

export const barisJasaSisa = (po) => (po?.items || [])
  .filter((it) => it.item_type === 'service')
  .map((it) => {
    const f = Number(it.uom_factor) || 1;
    return { ...it, sisa: Math.max(0, (Number(it.qty_ordered) || 0) - (Number(it.qty_received) || 0)) / f };
  })
  .filter((it) => it.sisa > 1e-9);

export default function JasaSelesaiPopup({ token, po, onClose, onSaved }) {
  const [baris, setBaris] = useState(() => barisJasaSisa(po).map((b) => ({ ...b, qty: '' })));
  const [tgl, setTgl] = useState('');
  const [catatan, setCatatan] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  const simpan = async () => {
    const lines = baris.filter((b) => n(b.qty) > 0).map((b) => ({ po_item_id: b.id, qty: n(b.qty) }));
    if (!lines.length) { setError('Isi jumlah jasa yang sudah selesai minimal untuk satu baris.'); return; }
    const lebih = baris.find((b) => n(b.qty) - b.sisa > 1e-6);
    if (lebih) { setError(`${lebih.description || 'Jasa'}: melebihi sisa ${fmt(lebih.sisa)}.`); return; }
    setSaving(true); setError('');
    try {
      const r = await fetch(`/api/rahaza/purchase-orders/${po.id}/jasa-selesai`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ lines, notes: catatan, ...(tgl ? { tanggal_transaksi: tgl } : {}) }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : 'Gagal mencatat jasa');
      toast.success(`Jasa tercatat (${d.receipt_number})${d.ap_auto_invoice_number ? ` — tagihan ${d.ap_auto_invoice_number}` : ''}.`);
      onSaved?.();
    } catch (e) {
      setError(e.message);
    } finally { setSaving(false); }
  };

  return (
    <FormPopup open onClose={onClose} ukuran="panjang" testId="jasa-selesai-popup" adaIsian={baris.some((b) => b.qty !== '')}
      judul={`Jasa selesai — ${po.po_number}`}
      keterangan="Isi jasa yang sudah dikerjakan pemasok. Langsung tercatat sebagai biaya dan tagihan pemasok terbit otomatis."
      onSimpan={simpan} menyimpan={saving} galat={error} labelSimpan="Simpan jasa selesai">
      <div className="grid gap-4 sm:grid-cols-2">
        <Isian label="Tanggal selesai" petunjuk="Kosong = hari ini.">
          <DatePicker value={tgl} onChange={setTgl} placeholder="Hari ini" testId="jasa-tanggal" />
        </Isian>
        <Isian label="Catatan">
          <Input value={catatan} onChange={(e) => setCatatan(e.target.value)} placeholder="Mis. nomor berita acara" />
        </Isian>
      </div>
      <div className="overflow-x-auto">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Jasa</TableHead>
              <TableHead className="text-right">Sisa</TableHead>
              <TableHead>Selesai sekarang</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {baris.map((b, i) => (
              <TableRow key={b.id}>
                <TableCell className="min-w-[10rem]">{b.description || '—'}</TableCell>
                <TableCell className="text-right tabular-nums whitespace-nowrap">{fmt(b.sisa)} {b.uom}</TableCell>
                <TableCell className="w-40">
                  <Input type="number" min="0" step="any" value={b.qty} aria-label={`Jumlah selesai ${b.description}`}
                    onChange={(e) => setBaris((xs) => xs.map((x, j) => (j === i ? { ...x, qty: e.target.value } : x)))}
                    data-testid={`jasa-qty-${i}`} />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </FormPopup>
  );
}
