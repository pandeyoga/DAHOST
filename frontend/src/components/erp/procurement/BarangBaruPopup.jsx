/**
 * Barang baru & satuan beli dari portal Pengadaan (13 Des 2026, Fase 2b — keputusan owner):
 * "bisa buat dari portal pengadaan saat menambah item tapi harus lengkap, dengan spek yang jelas dan detail".
 *  - BarangBaruPopup: semua kolom spek wajib (jenis, kategori, kelompok, nama, spesifikasi, satuan stok, satuan beli
 *    + isinya; kain: warna, lebar, gramasi). Kode dibuat otomatis oleh server.
 *  - SatuanBeliPopup: tambah satuan beli pemasok (mis. 1 roll = 2.240 cm) ke barang yang sudah ada.
 */
import React, { useMemo, useState } from 'react';
import axios from 'axios';
import SmartNativeSelect from '@/components/ui/smart-native-select';
import { Input } from '@/components/ui/input';
import FormPopup, { Isian } from '@/components/ui/form-popup';
import { MATERIAL_UNITS } from '@/lib/uom';

const API = process.env.REACT_APP_BACKEND_URL || '';
const JENIS = [
  ['accessory', 'Aksesoris'], ['fabric', 'Kain'], ['packaging', 'Kemasan'], ['yarn', 'Benang'],
  ['other', 'Bahan pembantu / lainnya'],
];

export function BarangBaruPopup({ token, materials = [], onClose, onCreated }) {
  const kategoriOpsi = useMemo(() => {
    const m = new Map();
    materials.forEach((x) => { if (x.category && x.category_name && x.type !== 'fg') m.set(x.category, x.category_name); });
    return [...m.entries()].sort((a, b) => a[1].localeCompare(b[1], 'id'));
  }, [materials]);
  const [f, setF] = useState({
    type: 'accessory', category: '', sub_category: '', name: '', spesifikasi: '', color: '',
    unit: 'pcs', satuan_beli: 'pcs', isi_satuan_beli: '', width_cm: '', gsm: '', notes: '',
  });
  const kelompokOpsi = useMemo(() => [...new Set(materials
    .filter((x) => x.type === f.type && x.sub_category).map((x) => String(x.sub_category).toLowerCase()))].sort(),
  [materials, f.type]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const set = (k, v) => setF((p) => ({ ...p, [k]: v }));

  const simpan = async () => {
    setSaving(true); setError('');
    try {
      const r = await axios.post(`${API}/api/procurement/requests/barang-baru`, {
        ...f, isi_satuan_beli: f.satuan_beli === f.unit ? 1 : Number(f.isi_satuan_beli || 0),
        width_cm: f.width_cm === '' ? null : Number(f.width_cm), gsm: f.gsm === '' ? null : Number(f.gsm),
      }, { headers: { Authorization: `Bearer ${token}` } });
      onCreated(r.data);
    } catch (e) {
      setError(e.response?.data?.detail || 'Gagal menyimpan barang baru');
    } finally { setSaving(false); }
  };

  return (
    <FormPopup open onClose={onClose} ukuran="panjang" testId="barang-baru-popup" judul="Barang baru"
      keterangan="Barang yang belum ada di master. Semua kolom spek wajib diisi supaya data barang lengkap; kode dibuat otomatis."
      onSimpan={simpan} menyimpan={saving} galat={error} labelSimpan="Simpan ke master">
      <div className="grid gap-4 sm:grid-cols-3">
        <Isian label="Jenis barang" wajib>
          <SmartNativeSelect searchable={false} value={f.type} onChange={(e) => set('type', e.target.value)}
            data-testid="barang-baru-jenis">
            {JENIS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
          </SmartNativeSelect>
        </Isian>
        <Isian label="Kategori" wajib>
          <SmartNativeSelect value={f.category} onChange={(e) => set('category', e.target.value)}
            data-testid="barang-baru-kategori">
            <option value="">Pilih kategori</option>
            {kategoriOpsi.map(([id, nama]) => <option key={id} value={id}>{nama}</option>)}
          </SmartNativeSelect>
        </Isian>
        <Isian label="Kelompok" wajib htmlFor="barang-baru-kelompok" petunjuk="mis. kancing, renda, karet, kertas pola">
          <Input id="barang-baru-kelompok" list="barang-baru-kelompok-opsi" value={f.sub_category}
            onChange={(e) => set('sub_category', e.target.value)} data-testid="barang-baru-kelompok" />
          <datalist id="barang-baru-kelompok-opsi">{kelompokOpsi.map((k) => <option key={k} value={k} />)}</datalist>
        </Isian>
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        <Isian label="Nama barang" wajib htmlFor="barang-baru-nama">
          <Input id="barang-baru-nama" value={f.name} onChange={(e) => set('name', e.target.value)}
            placeholder="mis. Karet sepul 2 cm" data-testid="barang-baru-nama" />
        </Isian>
        <Isian label={f.type === 'fabric' ? 'Warna' : 'Warna (bila ada)'} wajib={f.type === 'fabric'} htmlFor="barang-baru-warna">
          <Input id="barang-baru-warna" value={f.color} onChange={(e) => set('color', e.target.value)}
            data-testid="barang-baru-warna" />
        </Isian>
      </div>
      <Isian label="Spesifikasi" wajib htmlFor="barang-baru-spek" petunjuk="Bahan, ukuran, ketebalan, merek — yang membedakan barang ini.">
        <Input id="barang-baru-spek" value={f.spesifikasi} onChange={(e) => set('spesifikasi', e.target.value)}
          data-testid="barang-baru-spek" />
      </Isian>
      <div className="grid gap-4 sm:grid-cols-3">
        <Isian label="Satuan stok" wajib petunjuk="Satuan saat dipakai/dihitung di gudang.">
          <SmartNativeSelect value={f.unit} onChange={(e) => set('unit', e.target.value)} data-testid="barang-baru-satuan">
            {MATERIAL_UNITS.map((u) => <option key={u} value={u}>{u}</option>)}
          </SmartNativeSelect>
        </Isian>
        <Isian label="Satuan beli" wajib petunjuk="Satuan di nota pemasok (roll, pack, bungkus).">
          <SmartNativeSelect value={f.satuan_beli} onChange={(e) => set('satuan_beli', e.target.value)}
            data-testid="barang-baru-satuan-beli">
            {MATERIAL_UNITS.map((u) => <option key={u} value={u}>{u}</option>)}
          </SmartNativeSelect>
        </Isian>
        {f.satuan_beli !== f.unit && (
          <Isian label={`Isi 1 ${f.satuan_beli} (${f.unit})`} wajib htmlFor="barang-baru-isi">
            <Input id="barang-baru-isi" type="number" min="0" inputMode="decimal" value={f.isi_satuan_beli}
              onChange={(e) => set('isi_satuan_beli', e.target.value)} data-testid="barang-baru-isi" />
          </Isian>
        )}
      </div>
      {f.type === 'fabric' && (
        <div className="grid gap-4 sm:grid-cols-2">
          <Isian label="Lebar kain (cm)" wajib htmlFor="barang-baru-lebar">
            <Input id="barang-baru-lebar" type="number" min="0" inputMode="decimal" value={f.width_cm}
              onChange={(e) => set('width_cm', e.target.value)} data-testid="barang-baru-lebar" />
          </Isian>
          <Isian label="Gramasi (g/m²)" wajib htmlFor="barang-baru-gsm">
            <Input id="barang-baru-gsm" type="number" min="0" inputMode="decimal" value={f.gsm}
              onChange={(e) => set('gsm', e.target.value)} data-testid="barang-baru-gsm" />
          </Isian>
        </div>
      )}
    </FormPopup>
  );
}

export function SatuanBeliPopup({ token, barang, satuanStok, onClose, onSaved }) {
  const [kode, setKode] = useState('roll');
  const [isi, setIsi] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const simpan = async () => {
    setSaving(true); setError('');
    try {
      const r = await axios.post(`${API}/api/procurement/requests/satuan-beli`,
        { material_id: barang.id, code: kode, factor: Number(isi || 0) },
        { headers: { Authorization: `Bearer ${token}` } });
      onSaved(r.data);
    } catch (e) {
      setError(e.response?.data?.detail || 'Gagal menyimpan satuan beli');
    } finally { setSaving(false); }
  };
  return (
    <FormPopup open onClose={onClose} testId="satuan-beli-popup" judul="Tambah satuan beli"
      keterangan={`${barang.name} disimpan dalam ${satuanStok}. Isi satuan yang dipakai pemasok di notanya.`}
      onSimpan={simpan} menyimpan={saving} galat={error} labelSimpan="Simpan satuan beli">
      <div className="grid gap-4 sm:grid-cols-2">
        <Isian label="Satuan beli" wajib>
          <SmartNativeSelect value={kode} onChange={(e) => setKode(e.target.value)} data-testid="satuan-beli-kode">
            {MATERIAL_UNITS.filter((u) => u !== satuanStok).map((u) => <option key={u} value={u}>{u}</option>)}
          </SmartNativeSelect>
        </Isian>
        <Isian label={`Isi 1 ${kode} (${satuanStok})`} wajib htmlFor="satuan-beli-isi">
          <Input id="satuan-beli-isi" type="number" min="0" inputMode="decimal" value={isi}
            onChange={(e) => setIsi(e.target.value)} data-testid="satuan-beli-isi" />
        </Isian>
      </div>
    </FormPopup>
  );
}
