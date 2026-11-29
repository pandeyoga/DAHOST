/**
 * Hari kerja tanpa catatan absen di satu proses gaji (owner 30 Nov 2026: aturan "HR wajib memilih").
 * Satu baris per staf (centang = semua harinya); klik baris untuk memilih tanggal satu per satu. HR menandai pilihan
 * itu alpa / hadir (lupa absen) / izin / sakit lewat layanan absen yang sama dengan grid absensi
 * (`POST /api/rahaza/attendance/bulk`), lalu proses gaji dihitung ulang.
 * Izin/sakit yang ditandai di sini tanpa pengajuan = tidak dibayar (aturan Q2) — pengajuan dibuat di Cuti & Izin.
 */
import { useMemo, useState } from 'react';
import { CalendarX } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { formatTanggalID } from '@/components/ui/date-picker';
import SmartNativeSelect from '@/components/ui/smart-native-select';
import TabelData from '@/components/ui/tabel-data';
import { todayWIB } from '../../../lib/waktu';
import { Notice } from '../moduleAtoms';

const PILIHAN = [
  ['alpa', 'Alpa'],
  ['hadir', 'Hadir (lupa absen)'],
  ['izin', 'Izin (tidak dibayar)'],
  ['sakit', 'Sakit (tidak dibayar)'],
];
const tglPendek = (iso) => (formatTanggalID(iso) || iso).replace(/\s\d{4}$/, '');
const kunciHari = (empId, tanggal) => `${empId}|${tanggal}`;

/** Hari tanpa catatan satu slip: daftar slip + rincian harian yang sudah lewat (sama dengan pemeriksaan Ajukan). */
export function hariTanpaCatatan(slip = {}, hariIni = todayWIB()) {
  const dariHarian = (slip.harian || []).filter((h) => h.status === 'tanpa_catatan' && String(h.tanggal) <= hariIni)
    .map((h) => h.tanggal);
  return [...new Set([...(slip.tanpa_catatan || []), ...dariHarian])].sort();
}

/** Satu baris per staf yang masih punya hari tanpa catatan. */
export function grupTanpaCatatan(payslips = [], hariIni = todayWIB()) {
  return payslips.map((s) => ({
    id: s.employee_id, employee_id: s.employee_id, employee_name: s.employee_name || s.employee_code || '',
    employee_code: s.employee_code || '', tanggal: hariTanpaCatatan(s, hariIni),
  })).filter((g) => g.tanggal.length);
}

export default function HariTanpaCatatanPanel({ payslips, token, bisaUbah, onSelesai, testId = 'hari-tanpa-catatan' }) {
  const grup = useMemo(() => grupTanpaCatatan(payslips), [payslips]);
  const [pilih, setPilih] = useState(() => new Set());
  const [buka, setBuka] = useState(null);
  const [status, setStatus] = useState('alpa');
  const [menyimpan, setMenyimpan] = useState(false);
  if (!grup.length) return null;
  const totalHari = grup.reduce((n, g) => n + g.tanggal.length, 0);
  const semuaKunci = grup.flatMap((g) => g.tanggal.map((t) => kunciHari(g.employee_id, t)));
  const ubah = (keys, on) => setPilih((p) => { const n = new Set(p); keys.forEach((k) => (on ? n.add(k) : n.delete(k))); return n; });
  const centangStaf = (g) => {
    const n = g.tanggal.filter((t) => pilih.has(kunciHari(g.employee_id, t))).length;
    return n === 0 ? false : n === g.tanggal.length ? true : 'indeterminate';
  };
  const centangSemua = pilih.size === 0 ? false : pilih.size === semuaKunci.length ? true : 'indeterminate';

  const terapkan = async () => {
    const entries = [...pilih].map((k) => {
      const [employee_id, date] = k.split('|');
      return { employee_id, date, status, notes: 'Ditandai dari Proses gaji' };
    });
    if (!entries.length) return;
    setMenyimpan(true);
    try {
      const r = await fetch('/api/rahaza/attendance/bulk', {
        method: 'POST', headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ entries }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : `HTTP ${r.status}`);
      toast.success(`${d.saved ?? entries.length} hari ditandai ${status}. Gaji dihitung ulang…`);
      if ((d.warnings || []).length) toast.warning(`${d.warnings.length} hari izin/sakit tanpa pengajuan — dipotong dari gaji.`);
      setPilih(new Set());
      await onSelesai?.();
    } catch (e) { toast.error(`Gagal menandai: ${e.message}`); }
    finally { setMenyimpan(false); }
  };

  return (
    <div className="space-y-2" data-testid={testId}>
      <Notice tone="warning" icon={CalendarX} title={`${totalHari} hari kerja tanpa catatan absen · ${grup.length} staf`}>
        Pilih statusnya sebelum gaji diajukan ke Accounting. Izin atau sakit yang dibayar dicatat lewat pengajuan di Cuti &amp; Izin.
      </Notice>
      {bisaUbah && (
        <div className="flex flex-wrap items-center gap-2">
          <SmartNativeSelect value={status} onChange={(e) => setStatus(e.target.value)} searchable={false}
            aria-label="Tandai sebagai" data-testid={`${testId}-status`} className="w-56">
            {PILIHAN.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
          </SmartNativeSelect>
          <Button onClick={terapkan} disabled={!pilih.size || menyimpan} data-testid={`${testId}-terapkan`}>
            {menyimpan ? 'Menyimpan…' : pilih.size ? `Tandai ${pilih.size} hari terpilih` : 'Tandai hari terpilih'}
          </Button>
          <span className="text-xs text-muted-foreground">Klik baris staf untuk memilih tanggal satu per satu.</span>
        </div>
      )}
      <TabelData baris={grup} testId={`${testId}-tabel`}
        onKlikBaris={(g) => setBuka((b) => (b === g.id ? null : g.id))}
        rincian={(g) => (buka === g.id && bisaUbah ? (
          <div className="flex flex-wrap gap-x-4 gap-y-2" data-testid={`${testId}-tanggal-${g.employee_code}`}>
            {g.tanggal.map((t) => {
              const k = kunciHari(g.employee_id, t);
              return (
                <label key={t} className="inline-flex cursor-pointer items-center gap-1.5 text-sm">
                  <Checkbox checked={pilih.has(k)} onCheckedChange={(v) => ubah([k], !!v)} aria-label={`Pilih ${tglPendek(t)}`} />
                  {tglPendek(t)}
                </label>
              );
            })}
          </div>
        ) : null)}
        kolom={[
          ...(bisaUbah ? [{ kunci: 'pilih', label: (
            <Checkbox checked={centangSemua} aria-label="Pilih semua hari" data-testid={`${testId}-semua`}
              onCheckedChange={(v) => setPilih(v ? new Set(semuaKunci) : new Set())} />
          ), hp: 'aksi', isi: (g) => (
            <Checkbox checked={centangStaf(g)} aria-label={`Pilih semua hari ${g.employee_name}`}
              onCheckedChange={(v) => ubah(g.tanggal.map((t) => kunciHari(g.employee_id, t)), !!v)} />
          ) }] : []),
          { kunci: 'staf', label: 'Staf', hp: 'judul', isi: (g) => (
            <div className="min-w-0"><p className="font-medium">{g.employee_name}</p><p className="text-xs text-muted-foreground">{g.employee_code}</p></div>) },
          { kunci: 'jumlah', label: 'Hari', rata: 'kanan', isi: (g) => <span className="tabular-nums">{g.tanggal.length}</span> },
          { kunci: 'tanggal', label: 'Tanggal', hp: 'keterangan', isi: (g) => (
            <span className="text-sm text-muted-foreground">
              {g.tanggal.slice(0, 5).map(tglPendek).join(', ')}{g.tanggal.length > 5 ? `, +${g.tanggal.length - 5} lagi` : ''}
            </span>) },
        ]} />
    </div>
  );
}
