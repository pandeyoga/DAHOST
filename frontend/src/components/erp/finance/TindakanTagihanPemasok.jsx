/**
 * Tindakan Keuangan atas tagihan pemasok (13 Des 2026, Pengadaan Fase 4):
 *  · Cocokkan nota — nomor nota pemasok + nomor & tanggal faktur pajak (data dokumen, tanpa jurnal);
 *  · Ajukan koreksi — nilai tagihan berbeda dari nota pemasok → Persetujuan Perubahan Faktur;
 *  · Batalkan tagihan — belum dibayar & belum ada nota debit; penerimaannya kembali "Belum difakturkan".
 */
import React, { useState } from 'react';
import { toast } from 'sonner';
import { FileCheck2, FilePen, XCircle } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { MoneyInput } from '@/components/ui/money-input';
import DatePicker from '@/components/ui/date-picker';
import FormPopup, { Isian } from '@/components/ui/form-popup';
import { confirmDialog } from '@/components/ui/confirm-dialog';

const rp = (v) => `Rp ${Number(v || 0).toLocaleString('id-ID', { maximumFractionDigits: 0 })}`;
const detail = async (r, fallback) => {
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : fallback);
  return d;
};

export default function TindakanTagihanPemasok({ inv, token, onSelesai }) {
  const [buka, setBuka] = useState('');   // 'nota' | 'koreksi'
  const [nota, setNota] = useState({ no: inv.supplier_invoice_no || '', faktur: inv.supplier_faktur_number || '',
    tgl: inv.supplier_faktur_date || '' });
  const [koreksi, setKoreksi] = useState({ total: inv.total || 0, alasan: '' });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const headers = { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' };
  const terbuka = !['cancelled', 'draft'].includes(inv.status);
  const belumDibayar = !(Number(inv.paid_amount) > 0.009) && !(Number(inv.debit_note_amount) > 0.009);

  const simpanNota = async () => {
    if (!nota.no.trim()) { setError('Nomor nota pemasok wajib diisi.'); return; }
    if (nota.faktur.trim() && !nota.tgl) { setError('Isi tanggal faktur pajak bersama nomornya.'); return; }
    setSaving(true); setError('');
    try {
      await detail(await fetch(`/api/rahaza/ap-invoices/${inv.id}/nota-pemasok`, {
        method: 'POST', headers,
        body: JSON.stringify({ supplier_invoice_no: nota.no, supplier_faktur_number: nota.faktur, supplier_faktur_date: nota.tgl }),
      }), 'Gagal menyimpan nota pemasok');
      toast.success('Nota pemasok dicocokkan.');
      setBuka(''); onSelesai?.();
    } catch (e) { setError(e.message); } finally { setSaving(false); }
  };

  const simpanKoreksi = async () => {
    const total = Number(koreksi.total) || 0;
    if (total <= 0) { setError('Isi total tagihan sesuai nota pemasok.'); return; }
    if (Math.abs(total - Number(inv.total || 0)) < 1) { setError('Total sama dengan tagihan sekarang.'); return; }
    if (koreksi.alasan.trim().length < 5) { setError('Tulis alasan koreksi (mis. harga di nota pemasok berbeda).'); return; }
    setSaving(true); setError('');
    try {
      await detail(await fetch('/api/invoice-edit-requests', {
        method: 'POST', headers,
        body: JSON.stringify({
          target_collection: 'rahaza_ap_invoices', target_invoice_id: inv.id, invoice_category: 'VENDOR',
          after_snapshot: { total_amount: total, notes: `${inv.notes ? `${inv.notes}\n` : ''}Koreksi: ${koreksi.alasan.trim()}` },
          change_summary: `Total ${rp(inv.total)} → ${rp(total)} · ${koreksi.alasan.trim()}`,
        }),
      }), 'Gagal mengajukan koreksi');
      toast.success('Koreksi diajukan — menunggu di Persetujuan Perubahan Faktur.');
      setBuka(''); onSelesai?.();
    } catch (e) { setError(e.message); } finally { setSaving(false); }
  };

  const batalkan = async () => {
    const ok = await confirmDialog({
      title: `Batalkan tagihan ${inv.invoice_number}?`,
      body: 'Jurnalnya dibalik dan penerimaannya kembali ke "Belum difakturkan" untuk ditagih ulang sesuai nota pemasok.',
      confirmLabel: 'Batalkan tagihan', danger: true,
    });
    if (!ok) return;
    try {
      await detail(await fetch(`/api/rahaza/ap-invoices/${inv.id}/status`, {
        method: 'POST', headers, body: JSON.stringify({ status: 'cancelled' }),
      }), 'Gagal membatalkan tagihan');
      toast.success(`Tagihan ${inv.invoice_number} dibatalkan.`);
      onSelesai?.();
    } catch (e) { toast.error(e.message); }
  };

  if (inv.status === 'cancelled') return null;
  return (
    <>
      {terbuka && (
        <Button variant="outline" onClick={() => { setError(''); setBuka('nota'); }} data-testid="ap-detail-nota">
          <FileCheck2 className="w-4 h-4" />{inv.nota_dicocokkan ? 'Ubah nota pemasok' : 'Cocokkan nota'}
        </Button>
      )}
      {terbuka && belumDibayar && (
        <Button variant="outline" onClick={() => { setError(''); setBuka('koreksi'); }} data-testid="ap-detail-koreksi">
          <FilePen className="w-4 h-4" />Ajukan koreksi
        </Button>
      )}
      {belumDibayar && (
        <Button variant="outline" onClick={batalkan} data-testid="ap-detail-batal-tagihan">
          <XCircle className="w-4 h-4" />Batalkan tagihan
        </Button>
      )}
      <FormPopup open={buka === 'nota'} onClose={() => setBuka('')} judul={`Cocokkan nota — ${inv.invoice_number}`}
        keterangan="Samakan tagihan dengan nota pemasok. Nilai yang berbeda diajukan lewat Ajukan koreksi."
        onSimpan={simpanNota} menyimpan={saving} galat={error} labelSimpan="Simpan" testId="ap-nota-popup">
        <Isian label="Nomor nota pemasok" wajib>
          <Input value={nota.no} onChange={(e) => setNota((x) => ({ ...x, no: e.target.value }))} data-testid="ap-nota-no" />
        </Isian>
        <div className="grid gap-4 sm:grid-cols-2">
          <Isian label="Nomor faktur pajak" petunjuk="Kosongkan bila pemasok bukan PKP.">
            <Input value={nota.faktur} onChange={(e) => setNota((x) => ({ ...x, faktur: e.target.value }))} data-testid="ap-nota-faktur" />
          </Isian>
          <Isian label="Tanggal faktur pajak">
            <DatePicker value={nota.tgl} onChange={(v) => setNota((x) => ({ ...x, tgl: v || '' }))} testId="ap-nota-tgl" />
          </Isian>
        </div>
      </FormPopup>
      <FormPopup open={buka === 'koreksi'} onClose={() => setBuka('')} judul={`Ajukan koreksi — ${inv.invoice_number}`}
        keterangan={`Total sekarang ${rp(inv.total)}. Koreksi berlaku setelah disetujui di Persetujuan Perubahan Faktur.`}
        onSimpan={simpanKoreksi} menyimpan={saving} galat={error} labelSimpan="Ajukan" testId="ap-koreksi-popup">
        <Isian label="Total sesuai nota pemasok (termasuk PPN)" wajib>
          <MoneyInput value={koreksi.total} onChange={(e) => setKoreksi((x) => ({ ...x, total: e.target.value }))} data-testid="ap-koreksi-total" />
        </Isian>
        <Isian label="Alasan" wajib>
          <Input value={koreksi.alasan} onChange={(e) => setKoreksi((x) => ({ ...x, alasan: e.target.value }))}
            placeholder="mis. harga di nota pemasok Rp 21.000/roll" data-testid="ap-koreksi-alasan" />
        </Isian>
      </FormPopup>
    </>
  );
}
