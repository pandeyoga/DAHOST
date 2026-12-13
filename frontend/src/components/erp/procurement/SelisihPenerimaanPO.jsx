/**
 * Selisih penerimaan PO (13 Des 2026, Fase 3b — keputusan owner): barang kurang / bermasalah yang dicatat Gudang
 * saat kedatangan menjadi kasus yang DIPUTUSKAN Pengadaan di detail PO. Tukar / kembalikan / potongan harga
 * meneruskan ke Retur Pembelian (potongan harga diselesaikan Keuangan lewat Nota Debit).
 */
import React, { useState } from 'react';
import { toast } from 'sonner';
import SmartNativeSelect from '@/components/ui/smart-native-select';
import { Input } from '@/components/ui/input';
import { Button } from '@/components/ui/button';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { StatusBadge } from '../moduleAtoms';

const NADA = { menunggu: 'warning', di_retur: 'info', menunggu_keuangan: 'warning', selesai: 'success', diproses: 'muted' };
const fmt = (v) => Number(v || 0).toLocaleString('id-ID', { maximumFractionDigits: 4 });

export default function SelisihPenerimaanPO({ token, po, kasus = [], onChanged }) {
  const [pilih, setPilih] = useState({});
  const [catatan, setCatatan] = useState({});
  const [saving, setSaving] = useState('');
  if (!kasus.length) return null;

  const putuskan = async (k) => {
    const pilihan = pilih[k.id];
    if (!pilihan) { toast.error('Pilih keputusannya dulu.'); return; }
    setSaving(k.id);
    try {
      const r = await fetch(`/api/rahaza/purchase-orders/${po.id}/selisih/${k.id}/putuskan`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ pilihan, catatan: catatan[k.id] || '' }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : 'Gagal menyimpan keputusan');
      toast.success(d.rtp_number ? `Keputusan tersimpan — Retur Pembelian ${d.rtp_number} dibuat.` : 'Keputusan tersimpan.');
      onChanged?.();
    } catch (e) {
      toast.error(e.message);
    } finally { setSaving(''); }
  };

  const menunggu = kasus.filter((k) => k.status === 'menunggu').length;
  return (
    <div data-testid="po-detail-selisih">
      <p className="mb-2 text-sm font-semibold text-foreground">
        Selisih penerimaan{menunggu ? ` — ${menunggu} menunggu keputusan` : ''}
      </p>
      <div className="overflow-x-auto">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Barang</TableHead>
              <TableHead>Masalah dari Gudang</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Keputusan</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {kasus.map((k) => (
              <TableRow key={k.id} data-testid={`selisih-${k.nomor}`}>
                <TableCell className="min-w-[9rem]">
                  <p className="font-medium">{k.barang}</p>
                  <p className="text-xs text-muted-foreground">{k.receipt_number}</p>
                </TableCell>
                <TableCell className="min-w-[10rem] text-sm">
                  {fmt(k.qty)} {k.satuan} · {k.jenis_label}
                  {k.catatan_gudang && <span className="block text-xs text-muted-foreground">{k.catatan_gudang}</span>}
                </TableCell>
                <TableCell><StatusBadge status={k.status} label={k.status_label} tone={NADA[k.status] || 'muted'} /></TableCell>
                <TableCell className="min-w-[16rem]">
                  {k.bisa_putuskan ? (
                    <div className="space-y-1.5">
                      <SmartNativeSelect searchable={false} value={pilih[k.id] || ''}
                        onChange={(e) => setPilih((p) => ({ ...p, [k.id]: e.target.value }))} data-testid={`selisih-pilih-${k.nomor}`}>
                        <option value="">Pilih keputusan</option>
                        {Object.entries(k.pilihan_label || {}).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                      </SmartNativeSelect>
                      <Input placeholder="Catatan (mis. hasil bicara dengan pemasok)" value={catatan[k.id] || ''}
                        onChange={(e) => setCatatan((c) => ({ ...c, [k.id]: e.target.value }))} aria-label={`Catatan ${k.barang}`} />
                      <Button size="sm" onClick={() => putuskan(k)} disabled={saving === k.id} data-testid={`selisih-simpan-${k.nomor}`}>
                        {saving === k.id ? 'Menyimpan…' : 'Simpan keputusan'}
                      </Button>
                    </div>
                  ) : k.keputusan ? (
                    <p className="text-sm">
                      {k.keputusan.label}
                      {k.rtp_number && <span className="block text-xs text-muted-foreground">Retur Pembelian {k.rtp_number}</span>}
                      <span className="block text-xs text-muted-foreground">
                        oleh {k.keputusan.oleh_nama || '—'}{k.keputusan.catatan ? ` · ${k.keputusan.catatan}` : ''}
                      </span>
                    </p>
                  ) : <span className="text-xs text-muted-foreground">Menunggu Pengadaan</span>}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </div>
  );
}
