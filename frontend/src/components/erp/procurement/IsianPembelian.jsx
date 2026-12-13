/**
 * Isian bersama PO (13 Des 2026, Fase 2a pengadaan — keputusan owner):
 *  - CaraBayarIsian: tempo N hari / COD / bayar di muka penuh / DP x% + sisa tempo (bawaan dari master pemasok);
 *  - LokasiKirimSelect: gudang/lokasi tujuan kiriman (alamat pemasok TIDAK diketik ulang di PO).
 */
import React, { useEffect, useState } from 'react';
import SmartNativeSelect from '@/components/ui/smart-native-select';
import { Input } from '@/components/ui/input';
import { Isian } from '@/components/ui/form-popup';
import { PAYMENT_TERM_LABEL } from './procApi';

export function CaraBayarIsian({ value, onChange, idPrefix = 'cara-bayar' }) {
  const v = value || {};
  const kode = v.payment_terms || 'net30';
  return (
    <div className="grid gap-4 sm:grid-cols-3">
      <Isian label="Cara bayar" htmlFor={`${idPrefix}-kode`}
        petunjuk={kode === 'cod' ? 'Dibayar saat barang diterima.'
          : kode === 'cbd' ? 'Dibayar penuh sebelum barang dikirim (catat lewat Bayar di muka di detail PO).'
            : kode === 'dp' ? 'Sebagian dibayar di muka, sisanya tempo setelah barang diterima.'
              : 'Jatuh tempo = tanggal barang diterima + jumlah hari.'}>
        <SmartNativeSelect id={`${idPrefix}-kode`} searchable={false} value={kode}
          onChange={(e) => onChange({ ...v, payment_terms: e.target.value })} data-testid={`${idPrefix}-kode`}>
          {Object.entries(PAYMENT_TERM_LABEL).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
        </SmartNativeSelect>
      </Isian>
      {kode === 'dp' && (
        <>
          <Isian label="DP (%)" htmlFor={`${idPrefix}-dp`} wajib>
            <Input id={`${idPrefix}-dp`} type="number" min="1" max="99" inputMode="decimal"
              value={v.dp_pct ?? 50} onChange={(e) => onChange({ ...v, dp_pct: e.target.value })}
              data-testid={`${idPrefix}-dp`} />
          </Isian>
          <Isian label="Sisa dibayar (hari setelah terima)" htmlFor={`${idPrefix}-hari`}>
            <Input id={`${idPrefix}-hari`} type="number" min="0" max="180" inputMode="numeric"
              value={v.payment_term_days ?? 30} onChange={(e) => onChange({ ...v, payment_term_days: e.target.value })}
              data-testid={`${idPrefix}-hari`} />
          </Isian>
        </>
      )}
    </div>
  );
}

/** Payload cara bayar untuk API (hanya field yang relevan). */
export const caraBayarPayload = (v = {}) => {
  const out = { payment_terms: v.payment_terms || 'net30' };
  if (out.payment_terms === 'dp') {
    out.dp_pct = Number(v.dp_pct ?? 50);
    out.payment_term_days = Number(v.payment_term_days ?? 30);
  }
  return out;
};

export function LokasiKirimSelect({ token, value, onChange, id = 'lokasi-kirim' }) {
  const [lokasi, setLokasi] = useState([]);
  useEffect(() => {
    fetch('/api/rahaza/storage-locations', { headers: { Authorization: `Bearer ${token}` } })
      .then((r) => (r.ok ? r.json() : []))
      .then((d) => setLokasi(Array.isArray(d) ? d : (d?.items || [])))
      .catch(() => setLokasi([]));
  }, [token]);
  return (
    <SmartNativeSelect id={id} value={value || ''} onChange={(e) => onChange(e.target.value)} data-testid={id}>
      <option value="">Pilih gudang/lokasi tujuan</option>
      {lokasi.map((l) => (
        <option key={l.id} value={l.id}>{[l.code, l.name].filter(Boolean).join(' - ')}</option>
      ))}
    </SmartNativeSelect>
  );
}
