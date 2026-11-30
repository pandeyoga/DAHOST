/**
 * Aturan kehadiran & potongan gaji (30 Nov 2026, keputusan owner).
 *
 * Owner: aturan potongan (terlambat, izin, sakit, alpa, setengah hari, dll.) harus bisa diatur HR / pemegang izin,
 * mudah diubah (belum final), boleh beda per kelompok staf, dan dampaknya terlihat sebelum disimpan. Gaji per hari
 * = (gaji pokok + komponen bertanda) ÷ hari kerja aktif periode. Setiap simpan = versi baru yang berlaku mulai
 * periode gaji tertentu; gaji yang sudah final tidak berubah.
 *
 * Satu halaman: kiri aturan kelompok terpilih (gaji per hari, terlambat, tabel kejadian, bonus kehadiran, hari tanpa
 * catatan); kanan "Contoh hitung" yang langsung berubah; "Lihat dampak" membuka panel di halaman.
 * API: /api/rahaza/payroll-attendance-rules (centang "Aturan Kehadiran & Potongan Gaji").
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Plus, RefreshCw, Trash2, Users } from 'lucide-react';
import { toast } from 'sonner';
import { GlassCard } from '@/components/ui/glass';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Checkbox } from '@/components/ui/checkbox';
import { MoneyInput } from '@/components/ui/money-input';
import SmartNativeSelect from '@/components/ui/smart-native-select';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import FormPopup, { Isian } from '@/components/ui/form-popup';
import PageLayout from '../layout/PageLayout';
import { Notice } from '../moduleAtoms';
import ContohHitungPanel from './ContohHitungPanel';
import DampakAturanPanel from './DampakAturanPanel';
import {
  BARIS, LABEL_BARIS, PILIHAN_POTONG, PILIHAN_TELAT, PILIHAN_TINDAKAN, daftarBulanGaji, teksVersi,
} from './aturanKehadiran';

const API = process.env.REACT_APP_BACKEND_URL || '';
const salin = (o) => JSON.parse(JSON.stringify(o || {}));

async function pesanGalat(r, cadangan) {
  try { const d = await r.json(); return (typeof d.detail === 'string' ? d.detail : d.detail?.message) || cadangan; }
  catch { return cadangan; }
}

function Pilih({ value, onChange, pilihan, label, disabled, testId }) {
  return (
    <SmartNativeSelect value={String(value ?? '')} onChange={(e) => onChange(e.target.value)} searchable={false}
      aria-label={label} disabled={disabled} data-testid={testId}>
      {pilihan.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
    </SmartNativeSelect>
  );
}

const GRID_KEJADIAN = 'grid grid-cols-1 items-start gap-2 sm:grid-cols-[minmax(0,1.15fr)_repeat(3,minmax(0,1fr))]';
// Di HP judul kolom tabel tersembunyi dan tiga pilihan bertumpuk — tiap pilihan diberi judulnya sendiri
// (tinjauan layar produksi 30 Nov: "Hilang" dan "Hangus" tidak bisa dibedakan tanpa judul).
const JudulHp = ({ children }) => <span className="text-xs font-medium text-muted-foreground sm:hidden">{children}</span>;
const LABEL_SINGKAT = {
  alpa: 'Alpa', izin_tanpa_bukti: 'Izin tanpa bukti', izin_dengan_bukti: 'Izin dengan bukti',
  sakit_tanpa_surat: 'Sakit tanpa surat', sakit_dengan_surat: 'Sakit dengan surat', cuti_dibayar: 'Cuti dibayar',
  cuti_tanpa_gaji: 'Cuti tanpa gaji', setengah_hari: 'Setengah hari',
};
const KETERANGAN_BARIS = {
  alpa: 'Tidak masuk tanpa keterangan', sakit_tanpa_surat: 'Tanpa surat dokter', sakit_dengan_surat: 'Dengan surat dokter',
  setengah_hari: 'Izin, sakit, atau cuti ½ hari yang tidak dibayar',
};

/** "Boleh N kali" sebelum bonus hangus (0 = sekali langsung hangus). */
function Toleransi({ value, onChange, disabled, label }) {
  return (
    <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
      <span className="whitespace-nowrap">boleh</span>
      <Input type="number" min="0" step="0.5" className="h-8 w-16" value={value} disabled={disabled}
        aria-label={`Toleransi bonus: ${label}`} onChange={(e) => onChange(Number(e.target.value || 0))} />
      <span className="whitespace-nowrap">kali</span>
    </label>
  );
}

function Kartu({ judul, keterangan, children, testId }) {
  return (
    <GlassCard className="space-y-3 p-4" data-testid={testId}>
      <div>
        <p className="text-base font-semibold text-foreground">{judul}</p>
        {keterangan && <p className="mt-0.5 text-sm text-muted-foreground">{keterangan}</p>}
      </div>
      {children}
    </GlassCard>
  );
}

export default function AturanKehadiranModule({ token }) {
  const headers = useMemo(() => ({ Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' }), [token]);
  const [info, setInfo] = useState(null);         // GET daftar
  const [kelompok, setKelompok] = useState('umum');
  const [draf, setDraf] = useState(null);
  const [versi, setVersi] = useState([]);
  const [memuat, setMemuat] = useState(false);
  const [simpanBuka, setSimpanBuka] = useState(false);
  const [berlakuMulai, setBerlakuMulai] = useState('semua');
  const [menyimpan, setMenyimpan] = useState(false);
  const [galat, setGalat] = useState('');
  const [kelompokBaru, setKelompokBaru] = useState(null);   // null | nama
  const [dampak, setDampak] = useState(null);
  const [memuatDampak, setMemuatDampak] = useState(false);

  const muat = useCallback(async (pilih) => {
    setMemuat(true);
    try {
      const r = await fetch(`${API}/api/rahaza/payroll-attendance-rules`, { headers });
      if (!r.ok) { toast.error(await pesanGalat(r, `Gagal memuat aturan (HTTP ${r.status})`)); return; }
      const d = await r.json();
      setInfo(d);
      const gid = pilih || kelompok;
      const k = (d.kelompok || []).find((x) => x.id === gid) || (d.kelompok || [])[0];
      if (k) { setKelompok(k.id); setDraf(salin(k.aturan_berlaku)); }
      const rv = await fetch(`${API}/api/rahaza/payroll-attendance-rules/${k ? k.id : 'umum'}/versions`, { headers });
      setVersi(rv.ok ? ((await rv.json()).versi || []) : []);
    } finally { setMemuat(false); }
  }, [headers, kelompok]);
  useEffect(() => { muat(); }, []);   // eslint-disable-line react-hooks/exhaustive-deps

  const kel = (info?.kelompok || []).find((x) => x.id === kelompok);
  const bolehUbah = !!info?.boleh_ubah;
  const berubah = useMemo(() => kel && draf && JSON.stringify(draf) !== JSON.stringify(kel.aturan_berlaku), [kel, draf]);
  const bulanList = useMemo(() => (info ? daftarBulanGaji(info.bulan_gaji, 12) : []), [info]);
  const labelPeriode = info ? (bulanList[0]?.label || '') : '';

  const ubah = (fn) => setDraf((d) => { const x = salin(d); fn(x); return x; });
  const setBaris = (nama, kunci, nilai) => ubah((x) => { x.kejadian[nama][kunci] = nilai; });
  const setTelat = (kunci, nilai) => ubah((x) => { x.telat[kunci] = nilai; });
  const setTingkat = (i, kunci, nilai) => ubah((x) => { x.telat.tingkat[i][kunci] = nilai; });

  const gantiKelompok = (gid) => { setDampak(null); muat(gid); };

  const lihatDampak = async () => {
    setMemuatDampak(true);
    try {
      const r = await fetch(`${API}/api/rahaza/payroll-attendance-rules/${kelompok}/impact-preview`, {
        method: 'POST', headers,
        body: JSON.stringify({ aturan: draf, period_from: info.periode.dari, period_to: info.periode.sampai }),
      });
      if (!r.ok) { toast.error(await pesanGalat(r, 'Gagal menghitung dampak')); return; }
      setDampak(await r.json());
    } finally { setMemuatDampak(false); }
  };

  const simpan = async () => {
    setMenyimpan(true);
    setGalat('');
    try {
      const r = await fetch(`${API}/api/rahaza/payroll-attendance-rules/${kelompok}`, {
        method: 'PUT', headers,
        body: JSON.stringify({ aturan: draf, berlaku_mulai: berlakuMulai === 'semua' ? null : berlakuMulai }),
      });
      if (!r.ok) throw new Error(await pesanGalat(r, `HTTP ${r.status}`));
      toast.success('Aturan tersimpan sebagai versi baru.');
      setSimpanBuka(false);
      await muat(kelompok);
    } catch (e) { setGalat(`Gagal menyimpan: ${e.message}`); }
    finally { setMenyimpan(false); }
  };

  const buatKelompok = async () => {
    setMenyimpan(true);
    setGalat('');
    try {
      const r = await fetch(`${API}/api/rahaza/payroll-attendance-rules/groups`, {
        method: 'POST', headers, body: JSON.stringify({ nama: kelompokBaru }),
      });
      if (!r.ok) throw new Error(await pesanGalat(r, `HTTP ${r.status}`));
      const k = await r.json();
      toast.success(`Kelompok ${k.nama} dibuat dari aturan Umum.`);
      setKelompokBaru(null);
      await muat(k.id);
    } catch (e) { setGalat(e.message); }
    finally { setMenyimpan(false); }
  };

  const tools = (
    <Button variant="outline" size="icon" onClick={() => muat(kelompok)} disabled={memuat} title="Muat ulang"
      aria-label="Muat ulang" data-testid="ak-muat-ulang">
      <RefreshCw className={memuat ? 'animate-spin' : ''} />
    </Button>
  );
  const actions = bolehUbah ? (
    <>
      <Button variant="outline" onClick={() => { setGalat(''); setKelompokBaru(''); }} data-testid="ak-kelompok-baru">
        <Users />Kelompok baru
      </Button>
      <Button onClick={() => { setGalat(''); setBerlakuMulai('semua'); setSimpanBuka(true); }} disabled={!berubah}
        data-testid="ak-simpan">Simpan aturan</Button>
    </>
  ) : null;
  const filters = info ? (
    <div className="flex flex-wrap items-center gap-2">
      <div className="w-56">
        <Pilih label="Kelompok staf" value={kelompok} onChange={gantiKelompok} testId="ak-kelompok"
          pilihan={(info.kelompok || []).map((k) => [k.id, `${k.nama} · ${k.jumlah_staf} staf`])} />
      </div>
      {versi.length > 0 && (
        <span className="text-sm text-muted-foreground" data-testid="ak-versi">
          {teksVersi(versi)}
        </span>
      )}
    </div>
  ) : null;

  if (!info || !draf) {
    return (
      <PageLayout title="Aturan kehadiran & potongan" tools={tools}
        subtitle="Potongan terlambat, izin, sakit, alpa, dan setengah hari per kelompok staf.">
        <p className="py-6 text-center text-sm text-muted-foreground">Memuat aturan…</p>
      </PageLayout>
    );
  }

  const t = draf.telat;
  const tb = draf.terlambat_bonus;
  const nonaktif = !bolehUbah;
  const shiftTeks = (info.shift || []).map((s) => `${s.kode} ${s.toleransi_menit} menit`).join(' · ') || 'bawaan 5 menit';

  return (
    <PageLayout testId="aturan-kehadiran-page" title="Aturan kehadiran & potongan"
      subtitle="Potongan terlambat, izin, sakit, alpa, dan setengah hari per kelompok staf. Setiap simpan menjadi versi baru."
      actions={actions} filters={filters} tools={tools}
      detail={dampak ? <DampakAturanPanel data={dampak} labelPeriode={labelPeriode} onClose={() => setDampak(null)} /> : null}>
      {!bolehUbah && (
        <Notice tone="info" title="Hanya lihat">Mengubah aturan butuh centang Ubah "Aturan Kehadiran & Potongan Gaji".</Notice>
      )}
      {berubah && (
        <Notice tone="warning" title="Ada perubahan yang belum disimpan">
          Contoh hitung sudah memakai aturan baru. Lihat dampaknya ke gaji periode berjalan sebelum menyimpan.
        </Notice>
      )}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(16rem,1fr)]">
        <div className="min-w-0 space-y-4">
          <Kartu judul="Gaji per hari" testId="ak-gaji-harian"
            keterangan="Gaji pokok + komponen bertanda “ikut dihitung dalam gaji per hari” (menu Tunjangan), dibagi hari kerja aktif periode. Nilai ini menjadi potongan tidak masuk.">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <Isian label="Jam kerja per hari" petunjuk="Dipakai untuk upah per menit (potongan terlambat prorata).">
                <Input type="number" min="1" max="24" step="0.5" value={draf.jam_kerja_per_hari} disabled={nonaktif}
                  onChange={(e) => ubah((x) => { x.jam_kerja_per_hari = Number(e.target.value || 0); })} aria-label="Jam kerja per hari" />
              </Isian>
              <Isian label="Hari kerja periode berjalan">
                <p className="py-2 text-sm text-foreground" data-testid="ak-hari-kerja">
                  {info.periode.hari_kerja} hari · {labelPeriode}
                </p>
              </Isian>
            </div>
          </Kartu>

          <Kartu judul="Terlambat" testId="ak-telat"
            keterangan={`Menit terlambat dihitung dari jam masuk shift dikurangi toleransi shift (${shiftTeks}). Potongan per hari paling besar satu gaji harian.`}>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <Isian label="Cara potong">
                <Pilih label="Cara potong terlambat" value={t.cara} onChange={(v) => setTelat('cara', v)} pilihan={PILIHAN_TELAT}
                  disabled={nonaktif} testId="ak-telat-cara" />
              </Isian>
              {t.cara === 'rp_per_menit' && (
                <Isian label="Rp per menit"><MoneyInput value={t.rp_per_menit} disabled={nonaktif}
                  onChange={(e) => setTelat('rp_per_menit', Number(e.target.value || 0))} aria-label="Rp per menit" /></Isian>
              )}
              {t.cara === 'flat' && (
                <Isian label="Rp per kejadian"><MoneyInput value={t.flat} disabled={nonaktif}
                  onChange={(e) => setTelat('flat', Number(e.target.value || 0))} aria-label="Rp per kejadian" /></Isian>
              )}
              {t.cara === 'prorata_blok' && (
                <Isian label="Dibulatkan ke atas per">
                  <Pilih label="Blok menit" value={String(t.blok_menit)} onChange={(v) => setTelat('blok_menit', Number(v))}
                    disabled={nonaktif} pilihan={[['15', '15 menit'], ['30', '30 menit'], ['60', '1 jam']]} />
                </Isian>
              )}
            </div>
            {t.cara === 'bertingkat' && (
              <div className="space-y-2" data-testid="ak-tingkat">
                <Table>
                  <TableHeader>
                    <TableRow><TableHead>Dari menit</TableHead><TableHead>Sampai menit</TableHead><TableHead>Potong</TableHead>
                      <TableHead className="text-right">Rp</TableHead><TableHead className="w-10" /></TableRow>
                  </TableHeader>
                  <TableBody>
                    {(t.tingkat || []).map((r, i) => (
                      <TableRow key={i}>
                        <TableCell><Input type="number" min="0" value={r.dari} disabled={nonaktif} aria-label={`Dari menit tingkat ${i + 1}`}
                          onChange={(e) => setTingkat(i, 'dari', Number(e.target.value || 0))} /></TableCell>
                        <TableCell><Input type="number" min="0" value={r.sampai ?? ''} placeholder="tanpa batas" disabled={nonaktif}
                          aria-label={`Sampai menit tingkat ${i + 1}`}
                          onChange={(e) => setTingkat(i, 'sampai', e.target.value === '' ? null : Number(e.target.value))} /></TableCell>
                        <TableCell><Pilih label={`Potong tingkat ${i + 1}`} value={r.tindakan} pilihan={PILIHAN_TINDAKAN} disabled={nonaktif}
                          onChange={(v) => setTingkat(i, 'tindakan', v)} /></TableCell>
                        <TableCell className="text-right">
                          {r.tindakan === 'rp'
                            ? <MoneyInput value={r.rp} disabled={nonaktif} aria-label={`Rp tingkat ${i + 1}`}
                              onChange={(e) => setTingkat(i, 'rp', Number(e.target.value || 0))} />
                            : <span className="text-sm text-muted-foreground">—</span>}
                        </TableCell>
                        <TableCell>
                          {!nonaktif && (
                            <Button variant="ghost" size="icon" title="Hapus tingkat" aria-label={`Hapus tingkat ${i + 1}`}
                              onClick={() => ubah((x) => { x.telat.tingkat.splice(i, 1); })}><Trash2 /></Button>
                          )}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
                {!nonaktif && (
                  <Button variant="outline" size="sm" data-testid="ak-tingkat-tambah"
                    onClick={() => ubah((x) => {
                      const akhir = x.telat.tingkat[x.telat.tingkat.length - 1];
                      const dari = akhir ? Number(akhir.sampai || akhir.dari || 0) + 1 : 1;
                      x.telat.tingkat.push({ dari, sampai: null, tindakan: 'rp', rp: 0 });
                    })}><Plus />Tambah tingkat</Button>
                )}
              </div>
            )}
            <Isian label="Pulang cepat">
              <Pilih label="Pulang cepat" value={draf.pulang_cepat} disabled={nonaktif} onChange={(v) => ubah((x) => { x.pulang_cepat = v; })}
                pilihan={[['catat', 'Hanya dicatat, tidak dipotong'], ['seperti_telat', 'Dipotong dengan cara yang sama dengan terlambat']]} />
            </Isian>
          </Kartu>

          <Kartu judul="Tidak masuk" testId="ak-kejadian"
            keterangan="Keputusan HR saat menyetujui izin/sakit memilih barisnya: dibayar → baris “dengan bukti/surat”, tidak dibayar → baris “tanpa bukti/surat”.">
            <div className="divide-y divide-[var(--glass-border)]" data-testid="ak-tabel-kejadian">
              <div className={`${GRID_KEJADIAN} hidden pb-2 text-xs font-medium text-muted-foreground sm:grid`}>
                <span>Kejadian</span><span>Potong gaji</span><span>Uang harian</span><span>Bonus kehadiran</span>
              </div>
              {BARIS.map((b) => {
                const r = draf.kejadian[b];
                return (
                  <div key={b} className={`${GRID_KEJADIAN} py-2.5`} data-testid={`ak-baris-${b}`}>
                    <div className="min-w-0">
                      <p className="text-sm font-medium text-foreground">{LABEL_SINGKAT[b]}</p>
                      {KETERANGAN_BARIS[b] && <p className="text-xs text-muted-foreground">{KETERANGAN_BARIS[b]}</p>}
                    </div>
                    <div className="flex min-w-0 flex-col gap-1">
                      <JudulHp>Potong gaji</JudulHp>
                      <Pilih label={`Potong gaji: ${LABEL_BARIS[b]}`} value={r.potong} pilihan={PILIHAN_POTONG} disabled={nonaktif}
                        onChange={(v) => setBaris(b, 'potong', v)} />
                      {r.potong === 'rp' && (
                        <MoneyInput value={r.rp} disabled={nonaktif} aria-label={`Rp tetap: ${LABEL_BARIS[b]}`}
                          onChange={(e) => setBaris(b, 'rp', Number(e.target.value || 0))} />
                      )}
                    </div>
                    <div className="flex min-w-0 flex-col gap-1">
                      <JudulHp>Uang harian</JudulHp>
                      <Pilih label={`Uang harian: ${LABEL_BARIS[b]}`} value={r.uang_harian} disabled={nonaktif}
                        pilihan={[['hilang', 'Hilang'], ['dibayar', 'Dibayar']]} onChange={(v) => setBaris(b, 'uang_harian', v)} />
                    </div>
                    <div className="flex min-w-0 flex-col gap-1">
                      <JudulHp>Bonus kehadiran</JudulHp>
                      <Pilih label={`Bonus kehadiran: ${LABEL_BARIS[b]}`} value={r.bonus} disabled={nonaktif}
                        pilihan={[['tetap', 'Tetap'], ['hangus', 'Hangus']]} onChange={(v) => setBaris(b, 'bonus', v)} />
                      {r.bonus === 'hangus' && (
                        <Toleransi value={r.bonus_toleransi} disabled={nonaktif} label={LABEL_BARIS[b]}
                          onChange={(v) => setBaris(b, 'bonus_toleransi', v)} />
                      )}
                    </div>
                  </div>
                );
              })}
              <div className={`${GRID_KEJADIAN} py-2.5`} data-testid="ak-baris-terlambat">
                <div className="min-w-0">
                  <p className="text-sm font-medium text-foreground">Terlambat</p>
                  <p className="text-xs text-muted-foreground">Potongan diatur di kartu Terlambat</p>
                </div>
                <span className="hidden text-sm text-muted-foreground sm:block">—</span>
                <p className="text-sm text-muted-foreground">
                  <span className="sm:hidden">Uang harian: </span>Dibayar
                </p>
                <div className="flex min-w-0 flex-col gap-1">
                  <JudulHp>Bonus kehadiran</JudulHp>
                  <Pilih label="Bonus kehadiran: terlambat" value={tb.bonus} disabled={nonaktif}
                    pilihan={[['tetap', 'Tetap'], ['hangus', 'Hangus']]} onChange={(v) => ubah((x) => { x.terlambat_bonus.bonus = v; })} />
                  {tb.bonus === 'hangus' && (
                    <Toleransi value={tb.toleransi_kali} disabled={nonaktif} label="terlambat"
                      onChange={(v) => ubah((x) => { x.terlambat_bonus.toleransi_kali = v; })} />
                  )}
                </div>
              </div>
            </div>
          </Kartu>

          <Kartu judul="Bonus kehadiran & hari tanpa catatan" testId="ak-bonus">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <Isian label="Hari kerja tanpa catatan absen"
                petunjuk="Mis. lupa absen atau belum diunggah dari mesin. Hari mendatang dalam periode tidak dihitung.">
                <Pilih label="Hari tanpa catatan" value={draf.tanpa_catatan} disabled={nonaktif}
                  onChange={(v) => ubah((x) => { x.tanpa_catatan = v; })} testId="ak-tanpa-catatan"
                  pilihan={[['hr_wajib_pilih', 'HR wajib memilih statusnya sebelum gaji diajukan'], ['anggap_alpa', 'Dianggap alpa']]} />
              </Isian>
              <Isian label="Bonus hangus bila total terlambat lebih dari (menit)" petunjuk="0 = tidak dipakai">
                <Input type="number" min="0" value={tb.batas_menit} disabled={nonaktif} aria-label="Batas total menit terlambat"
                  onChange={(e) => ubah((x) => { x.terlambat_bonus.batas_menit = Number(e.target.value || 0); })} />
              </Isian>
              <Isian label="Minimal hari hadir untuk bonus" petunjuk="0 = tidak dipakai">
                <Input type="number" min="0" value={draf.min_hari_hadir_bonus} disabled={nonaktif} aria-label="Minimal hari hadir"
                  onChange={(e) => ubah((x) => { x.min_hari_hadir_bonus = Number(e.target.value || 0); })} />
              </Isian>
              <label className="flex items-start gap-2.5 pt-7 text-sm">
                <Checkbox className="mt-0.5" checked={!!draf.bonus_aktif} disabled={nonaktif}
                  onCheckedChange={(v) => ubah((x) => { x.bonus_aktif = v === true; })} />
                <span>Terapkan aturan hangus bonus kehadiran</span>
              </label>
            </div>
          </Kartu>
        </div>

        <div className="min-w-0 space-y-3 lg:sticky lg:top-4 lg:self-start">
          <ContohHitungPanel aturan={draf} hariKerja={info.periode.hari_kerja} />
          {info.boleh_lihat_dampak && (
            <Button variant="outline" className="w-full" onClick={lihatDampak} disabled={memuatDampak} data-testid="ak-lihat-dampak">
              {memuatDampak ? <RefreshCw className="animate-spin" /> : <Users />}Lihat dampak ke periode berjalan
            </Button>
          )}
          {berubah && (
            <Button variant="link" className="w-full" onClick={() => setDraf(salin(kel.aturan_berlaku))} data-testid="ak-batal-ubah">
              Batalkan perubahan
            </Button>
          )}
        </div>
      </div>

      <FormPopup open={simpanBuka} onClose={() => !menyimpan && setSimpanBuka(false)} ukuran="pendek" judul="Simpan aturan"
        keterangan={`Kelompok ${kel?.nama || ''}. Gaji yang sudah final tidak ikut berubah; proses gaji yang masih draf memakai aturan ini saat dihitung ulang.`}
        onSimpan={simpan} menyimpan={menyimpan} galat={galat} testId="ak-simpan-form">
        <Isian label="Berlaku mulai">
          <Pilih label="Berlaku mulai" value={berlakuMulai} onChange={setBerlakuMulai} testId="ak-berlaku-mulai"
            pilihan={[['semua', 'Semua periode (termasuk yang masih draf)'], ...bulanList.map((b) => [b.kode, b.label])]} />
        </Isian>
      </FormPopup>

      <FormPopup open={kelompokBaru !== null} onClose={() => !menyimpan && setKelompokBaru(null)} ukuran="pendek"
        judul="Kelompok aturan baru" keterangan="Aturan awal disalin dari kelompok Umum. Staf dipindah ke kelompok ini di Profil gaji."
        onSimpan={buatKelompok} menyimpan={menyimpan} galat={galat} bisaSimpan={!!(kelompokBaru || '').trim()} testId="ak-kelompok-form">
        <Isian label="Nama kelompok" wajib>
          <Input value={kelompokBaru || ''} onChange={(e) => setKelompokBaru(e.target.value)} placeholder="Produksi" aria-label="Nama kelompok" />
        </Isian>
      </FormPopup>
    </PageLayout>
  );
}
