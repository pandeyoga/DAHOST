/**
 * Usulan kenaikan harga PO (13 Des 2026, Fase 4 — K4): harga baris PO yang sudah disetujui dinaikkan Keuangan →
 * menjadi usulan yang disetujui ulang menurut nilai kenaikannya. Harga baru baru berlaku setelah tahap terakhir.
 */
import React, { useState } from 'react';
import { toast } from 'sonner';
import { Input } from '@/components/ui/input';
import { Button } from '@/components/ui/button';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { StatusBadge } from '../moduleAtoms';

const STATUS = { menunggu: ['Menunggu persetujuan', 'warning'], disetujui: ['Disetujui — harga berlaku', 'success'],
  ditolak: ['Ditolak', 'danger'] };
const rp = (v) => `Rp ${Number(v || 0).toLocaleString('id-ID', { maximumFractionDigits: 0 })}`;

export default function UsulanHargaPO({ token, po, usulan = [], onChanged }) {
  const [catatan, setCatatan] = useState({});
  const [saving, setSaving] = useState('');
  if (!usulan.length) return null;

  const putuskan = async (u, aksi) => {
    setSaving(`${u.id}:${aksi}`);
    try {
      const r = await fetch(`/api/rahaza/purchase-orders/${po.id}/usulan-harga/${u.id}/${aksi}`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ comment: catatan[u.id] || '' }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : 'Gagal menyimpan keputusan');
      toast.success(aksi === 'tolak' ? 'Kenaikan harga ditolak.' : 'Persetujuan tersimpan.');
      onChanged?.();
    } catch (e) {
      toast.error(e.message);
    } finally { setSaving(''); }
  };

  return (
    <div data-testid="po-detail-usulan-harga">
      <p className="mb-2 text-sm font-semibold text-foreground">Kenaikan harga setelah PO disetujui</p>
      <div className="overflow-x-auto">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Barang</TableHead>
              <TableHead>Harga</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Keputusan</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {usulan.map((u) => {
              const [label, nada] = STATUS[u.status] || [u.status, 'muted'];
              return (
                <TableRow key={u.id}>
                  <TableCell className="min-w-[9rem]">
                    <p className="font-medium">{u.description || '—'}</p>
                    <p className="text-xs text-muted-foreground">diusulkan {u.by_name || '—'} · {u.reason}</p>
                  </TableCell>
                  <TableCell className="min-w-[10rem] text-sm">
                    {rp(u.old_unit_cost_input)} → {rp(u.new_unit_cost_input)} / {u.uom}
                    <span className="block text-xs text-muted-foreground">Tambahan nilai PO {rp(u.kenaikan)}</span>
                  </TableCell>
                  <TableCell>
                    <StatusBadge status={u.status} label={u.status === 'menunggu' && u.tahap_label ? `Menunggu ${u.tahap_label}` : label} tone={nada} />
                  </TableCell>
                  <TableCell className="min-w-[14rem]">
                    {u.bisa_putuskan ? (
                      <div className="space-y-1.5">
                        <Input placeholder="Catatan (wajib bila ditolak)" value={catatan[u.id] || ''}
                          onChange={(e) => setCatatan((c) => ({ ...c, [u.id]: e.target.value }))} aria-label={`Catatan ${u.description}`} />
                        <div className="flex gap-2">
                          <Button size="sm" onClick={() => putuskan(u, 'setujui')} disabled={!!saving}>Setujui</Button>
                          <Button size="sm" variant="outline" onClick={() => putuskan(u, 'tolak')} disabled={!!saving}>Tolak</Button>
                        </div>
                      </div>
                    ) : (
                      <span className="text-xs text-muted-foreground">
                        {u.status === 'menunggu' ? (u.alasan_tidak_bisa || 'Menunggu penyetuju tahap ini')
                          : (u.langkah || []).map((l) => `${l.action_label} oleh ${l.actor_name}`).join(' · ')}
                      </span>
                    )}
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </div>
    </div>
  );
}
