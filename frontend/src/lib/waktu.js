/**
 * waktu.js — SSOT tanggal kalender WIB (Asia/Jakarta) di frontend.
 * =============================================================================
 * Pasangan `backend/utils/waktu.py`. Keputusan owner No.54(a): semua tanggal
 * operasional = WIB, TIDAK bergantung zona waktu browser/perangkat.
 *
 * JANGAN pakai `new Date().toISOString().slice(0, 10)` untuk "hari ini": itu
 * tanggal UTC, sehingga pukul 00:00–06:59 WIB hasilnya = KEMARIN. Jangan pula
 * membangun tanggal lokal `new Date(y, m, 1)` lalu `toISOString()` — di browser
 * WIB hasilnya mundur sehari (1 Nov → 31 Okt).
 *
 * Semua fungsi mengembalikan string kalender murni:
 *   'YYYY-MM-DD' (nilai <input type="date">) atau 'YYYY-MM' (<input type="month">).
 * Aritmetika tanggal dikerjakan pada bagian (y, m, d) di UTC — bebas DST/zona.
 *
 * Contoh (sekarang = 2026-11-02 06:30 WIB = 2026-11-01T23:30Z):
 *   todayWIB()                 -> '2026-11-02'
 *   thisMonthWIB()             -> '2026-11'
 *   daysAgoWIB(30)             -> '2026-10-03'
 *   monthStartWIB()            -> '2026-11-01'
 *   monthEndISO('2026-02')     -> '2026-02-28'
 *   lastMonthPeriodWIB()       -> { from: '2026-10-01', to: '2026-10-31' }
 *   toWIBDate('2026-11-01T23:30:00Z') -> '2026-11-02'
 */

export const WIB_TZ = 'Asia/Jakarta';

const pad = (n) => String(n).padStart(2, '0');

const PARTS_FMT = new Intl.DateTimeFormat('en-CA', {
  timeZone: WIB_TZ, year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});

function toDate(value) {
  if (value === null || value === undefined || value === '') return null;
  const d = value instanceof Date ? value : new Date(value);
  return Number.isNaN(d.getTime()) ? null : d;
}

/** Bagian waktu (y, m, d, hh, mm) menurut WIB untuk sebuah instan. */
export function wibDateParts(now = new Date()) {
  const d = toDate(now) || new Date();
  const parts = PARTS_FMT.formatToParts(d);
  const get = (t) => Number(parts.find((p) => p.type === t)?.value);
  return { y: get('year'), m: get('month'), d: get('day'), hh: get('hour'), mm: get('minute') };
}

/** 'YYYY-MM-DD' hari ini (WIB). */
export function todayWIB(now = new Date()) {
  const { y, m, d } = wibDateParts(now);
  return `${y}-${pad(m)}-${pad(d)}`;
}

/** 'YYYY-MM' bulan ini (WIB). */
export function thisMonthWIB(now = new Date()) {
  return todayWIB(now).slice(0, 7);
}

/**
 * Bulan Marketing — aturan berversi (keputusan pengguna 7 Des 2026: "marketing cutoff setiap tanggal 1 juga, dan
 * sekarang cutoff bisa di adjust tanggalnya di pengaturan"). Versi: [{ berlaku_mulai: 'YYYY-MM', hari_mulai: 1..28 }].
 * hari_mulai 1 = bulan kalender; 26 = tanggal 26 bulan lalu s/d 25 (aturan lama 11 Nov 2026). Bulan dinamai menurut
 * bulan tempat periodenya BERAKHIR; awal bulan = sehari sesudah akhir bulan sebelumnya (bulan transisi tidak kehilangan
 * tanggal). Dimuat dari server (`lib/bulanMarketing.muatBulanMarketing`); bawaan = bulan kalender.
 * Sama dengan `backend/core/bulan_marketing.py` — ubah keduanya bersamaan.
 */
const _VERSI_BAWAAN = [{ berlaku_mulai: '2000-01', hari_mulai: 1 }];
let _versiBulan = _VERSI_BAWAAN.map((v) => ({ ...v }));
const _BLN = ['Jan', 'Feb', 'Mar', 'Apr', 'Mei', 'Jun', 'Jul', 'Agu', 'Sep', 'Okt', 'Nov', 'Des'];

function _normalVersi(versi) {
  const out = [];
  for (const v of versi || []) {
    const mulai = String(v?.berlaku_mulai || '');
    const hari = Number(v?.hari_mulai);
    if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(mulai) || !Number.isInteger(hari) || hari < 1 || hari > 28) return null;
    out.push({ berlaku_mulai: mulai, hari_mulai: hari });
  }
  if (!out.length) return null;
  out.sort((a, b) => a.berlaku_mulai.localeCompare(b.berlaku_mulai));
  return out;
}

/** Pasang aturan dari server. Versi rusak/kosong → bulan kalender. */
export function aturVersiBulanMarketing(versi) {
  _versiBulan = _normalVersi(versi) || _VERSI_BAWAAN.map((v) => ({ ...v }));
}

export function versiBulanMarketing() {
  return _versiBulan.map((v) => ({ ...v }));
}

const _hariAkhirBulan = (y, m) => new Date(Date.UTC(y, m, 0)).getUTCDate();

function _hariMulai(y, m) {
  const kunci = `${y}-${pad(m)}`;
  let hari = _versiBulan[0].hari_mulai;
  for (const v of _versiBulan) {
    if (v.berlaku_mulai <= kunci) hari = v.hari_mulai; else break;
  }
  return hari;
}

/** [tahun, bulan, tanggal] akhir bulan Marketing (y, m). */
function _akhir(y, m) {
  const h = _hariMulai(y, m);
  return [y, m, h === 1 ? _hariAkhirBulan(y, m) : h - 1];
}

/** [tahun, bulan, tanggal] awal bulan Marketing (y, m) = sehari sesudah akhir bulan sebelumnya. */
function _awal(y, m) {
  const py = m === 1 ? y - 1 : y; const pm = m === 1 ? 12 : m - 1;
  const [ay, am, ad] = _akhir(py, pm);
  if (ad < _hariAkhirBulan(ay, am)) return [ay, am, ad + 1];
  return am === 12 ? [ay + 1, 1, 1] : [ay, am + 1, 1];
}

const _iso = ([y, m, d]) => `${y}-${pad(m)}-${pad(d)}`;

const _BULAN_PANJANG = ['Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni', 'Juli', 'Agustus', 'September',
  'Oktober', 'November', 'Desember'];
/** 'YYYY-MM' → 'Januari 2027'. */
export function namaBulanPanjang(ym) {
  return `${_BULAN_PANJANG[Number(String(ym).slice(5, 7)) - 1]} ${String(ym).slice(0, 4)}`;
}

/** 'YYYY-MM' bulan Marketing → 'YYYY-MM-DD' tanggal terakhirnya. */
export function akhirBulanMarketing(ym) {
  return _iso(_akhir(Number(String(ym).slice(0, 4)), Number(String(ym).slice(5, 7))));
}

/** 'YYYY-MM-DD' → 'YYYY-MM' bulan Marketing tempat tanggal itu jatuh. */
export function bulanMarketingDari(tgl) {
  const s = String(tgl || '');
  let y = Number(s.slice(0, 4)); let m = Number(s.slice(5, 7)); const d = Number(s.slice(8, 10));
  if (d > _akhir(y, m)[2]) { m += 1; if (m > 12) { m = 1; y += 1; } }
  return `${y}-${pad(m)}`;
}

/** 'YYYY-MM' bulan Marketing yang sedang berjalan (WIB). */
export function bulanMarketingWIB(now = new Date()) {
  return bulanMarketingDari(todayWIB(now));
}

/** 'YYYY-MM' bulan Marketing → { dari, sampai } ('YYYY-MM-DD', inklusif). */
export function rentangBulanMarketing(ym) {
  const y = Number(String(ym).slice(0, 4)); const m = Number(String(ym).slice(5, 7));
  return { dari: _iso(_awal(y, m)), sampai: _iso(_akhir(y, m)) };
}

/** '1 Des – 31 Des 2026' / '26 Okt – 25 Nov 2026' untuk bulan Marketing (tahun, bulan 1–12). */
export function labelRentangBulanMarketing(y, m) {
  const [ay, am, ad] = _awal(y, m); const [by, bm, bd] = _akhir(y, m);
  const kiri = `${ad} ${_BLN[am - 1]}${ay !== by ? ` ${ay}` : ''}`;
  return `${kiri} – ${bd} ${_BLN[bm - 1]} ${by}`;
}

/** Tahun berjalan (WIB). */
export function thisYearWIB(now = new Date()) {
  return wibDateParts(now).y;
}

/**
 * Tanggal kalender WIB dari instan apa pun (Date / ISO string / epoch ms) → 'YYYY-MM-DD'.
 * String yang SUDAH 'YYYY-MM-DD' dikembalikan apa adanya (itu tanggal kalender, bukan instan).
 * Nilai kosong/tidak valid → ''.
 */
export function toWIBDate(value) {
  if (typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value)) return value;
  const d = toDate(value);
  return d ? todayWIB(d) : '';
}

/** 'YYYY-MM-DDTHH:mm' waktu WIB sekarang — nilai bawaan <input type="datetime-local">. */
export function nowWIBLocalInput(now = new Date()) {
  const { y, m, d, hh, mm } = wibDateParts(now);
  return `${y}-${pad(m)}-${pad(d)}T${pad(hh)}:${pad(mm)}`;
}

/** Nilai <input type="datetime-local"> untuk instan apa pun (ISO/Date), dibaca dalam WIB. Kosong → ''. */
export function toWIBLocalInput(value) {
  const d = toDate(value);
  return d ? nowWIBLocalInput(d) : '';
}

/**
 * Kebalikan `toWIBLocalInput`: 'YYYY-MM-DDTHH:mm' yang diketik pengguna (jam WIB) → ISO instan UTC
 * untuk dikirim ke API. Tidak bergantung zona perangkat (beda dengan `new Date(local).toISOString()`).
 * Kosong/tidak valid → null.
 */
export function fromWIBLocalInput(local) {
  if (!local) return null;
  const s = String(local).trim();
  const withSec = /T\d{2}:\d{2}$/.test(s) ? `${s}:00` : s;
  const d = new Date(`${withSec}+07:00`);
  return Number.isNaN(d.getTime()) ? null : d.toISOString();
}

// ── Aritmetika kalender murni (tanpa zona) ───────────────────────────────────
function splitISO(iso) {
  const [y, m, d] = String(iso).slice(0, 10).split('-').map(Number);
  return { y, m, d };
}

/** Geser tanggal 'YYYY-MM-DD' sebanyak `n` hari (boleh negatif). */
export function addDaysISO(iso, n) {
  const { y, m, d } = splitISO(iso);
  const t = new Date(Date.UTC(y, m - 1, d + Number(n || 0)));
  return `${t.getUTCFullYear()}-${pad(t.getUTCMonth() + 1)}-${pad(t.getUTCDate())}`;
}

/**
 * Senin dari minggu tempat tanggal 'YYYY-MM-DD' berada (minggu Senin–Minggu). Sama dengan anggaran mingguan
 * Marketing (`routes/marketing_budget.awal_periode_berjalan`, owner 11 Nov 2026: "mingguannya dari hari Senin").
 */
export function seninDari(iso) {
  const { y, m, d } = splitISO(iso);
  const hari = new Date(Date.UTC(y, m - 1, d)).getUTCDay();   // Minggu = 0
  return addDaysISO(iso, -((hari + 6) % 7));
}

/** Geser bulan 'YYYY-MM' sebanyak `n` bulan (boleh negatif). */
export function addMonthsYM(ym, n) {
  const [y, m] = String(ym).slice(0, 7).split('-').map(Number);
  const t = new Date(Date.UTC(y, m - 1 + Number(n || 0), 1));
  return `${t.getUTCFullYear()}-${pad(t.getUTCMonth() + 1)}`;
}

/** Hari terakhir bulan 'YYYY-MM' → 'YYYY-MM-DD'. */
export function monthEndISO(ym) {
  const [y, m] = String(ym).slice(0, 7).split('-').map(Number);
  const t = new Date(Date.UTC(y, m, 0));
  return `${t.getUTCFullYear()}-${pad(t.getUTCMonth() + 1)}-${pad(t.getUTCDate())}`;
}

/** Selisih hari kalender b − a (keduanya 'YYYY-MM-DD'). */
export function daysBetweenISO(a, b) {
  const p = splitISO(a); const q = splitISO(b);
  return Math.round((Date.UTC(q.y, q.m - 1, q.d) - Date.UTC(p.y, p.m - 1, p.d)) / 86400000);
}

// ── Pintasan yang sering dipakai form/filter ─────────────────────────────────
/** 'YYYY-MM-DD' n hari sebelum hari ini (WIB). */
export function daysAgoWIB(n, now = new Date()) {
  return addDaysISO(todayWIB(now), -Number(n || 0));
}

/** 'YYYY-MM-DD' n hari setelah hari ini (WIB) — mis. jatuh tempo bawaan. */
export function daysAheadWIB(n, now = new Date()) {
  return addDaysISO(todayWIB(now), Number(n || 0));
}

/** Tanggal 1 bulan ini (WIB). */
export function monthStartWIB(now = new Date()) {
  return `${thisMonthWIB(now)}-01`;
}

/** Hari terakhir bulan ini (WIB). */
export function monthEndWIB(now = new Date()) {
  return monthEndISO(thisMonthWIB(now));
}

/** 1 Januari tahun ini (WIB). */
export function yearStartWIB(now = new Date()) {
  return `${thisYearWIB(now)}-01-01`;
}

/**
 * Instan dari server → Date. Server menyimpan UTC; stempel dari Mongo sering datang TANPA zona
 * ("2026-11-01T21:33:43.861000") dan `new Date()` membacanya sebagai jam LOKAL perangkat — di HP WIB
 * jam absen 03.04 tampil 20.04. Tanpa zona = UTC. Mikrodetik Python dipangkas ke milidetik.
 * (Dipindah dari NotificationBell.jsx, Tahap 7 2026-11-07 — satu tempat untuk semua layar.)
 */
export function parseServerTime(iso) {
  if (!iso) return null;
  let s = String(iso).trim();
  s = s.replace(/(\.\d{3})\d+/, '$1');
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(s)) s += 'Z';
  const d = new Date(s);
  return Number.isNaN(d.getTime()) ? null : d;
}

/** Periode bulan lalu penuh (WIB): { from: 'YYYY-MM-01', to: 'YYYY-MM-<akhir>' }. */
export function lastMonthPeriodWIB(now = new Date()) {
  const ym = addMonthsYM(thisMonthWIB(now), -1);
  return { from: `${ym}-01`, to: monthEndISO(ym) };
}

/* ── Periode gaji 26–25 (owner 30 Nov 2026: cut-off absen tgl 26 s/d 25; gaji Nov = absen 26 Okt–25 Nov) ──
   Sama dengan backend `core/workdays.periode_gaji`; tanggal mulai dijepit ke akhir bulan (Februari). */
const NAMA_BULAN = ['Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni', 'Juli', 'Agustus', 'September', 'Oktober',
  'November', 'Desember'];
const BULAN_PENDEK = ['Jan', 'Feb', 'Mar', 'Apr', 'Mei', 'Jun', 'Jul', 'Agu', 'Sep', 'Okt', 'Nov', 'Des'];

/** Rentang absen bulan gaji 'YYYY-MM' → { from, to, bulan }. */
export function periodeGajiDari(bulan, hariCutoff = 25) {
  const prev = addMonthsYM(bulan, -1);
  const akhirPrev = Number(monthEndISO(prev).slice(8, 10));
  const akhirIni = Number(monthEndISO(bulan).slice(8, 10));
  return {
    from: `${prev}-${pad(Math.min(hariCutoff + 1, akhirPrev))}`,
    to: `${bulan}-${pad(Math.min(hariCutoff, akhirIni))}`,
    bulan,
  };
}

/** Periode gaji terakhir yang SUDAH berakhir (tanggal WIB): 26–31 → bulan ini, 1–25 → bulan lalu. */
export function periodeGajiTerakhirWIB(now = new Date(), hariCutoff = 25) {
  const { d } = wibDateParts(now);
  const ym = thisMonthWIB(now);
  return periodeGajiDari(d > hariCutoff ? ym : addMonthsYM(ym, -1), hariCutoff);
}

/** Periode gaji yang MEMUAT hari ini (tanggal WIB): 1–25 → bulan ini, 26–31 → bulan berikutnya (26 Nov – 25 Des). */
export function periodeGajiBerjalanWIB(now = new Date(), hariCutoff = 25) {
  const { d } = wibDateParts(now);
  const ym = thisMonthWIB(now);
  return periodeGajiDari(d > hariCutoff ? addMonthsYM(ym, 1) : ym, hariCutoff);
}

/** "Gaji November 2026 (26 Okt – 25 Nov)" — bulan gaji = bulan tanggal akhir periode. */
export function labelPeriodeGaji(dari, sampai) {
  if (!dari || !sampai) return '';
  const [y, m, d] = String(sampai).slice(0, 10).split('-').map(Number);
  const [, m0, d0] = String(dari).slice(0, 10).split('-').map(Number);
  if (!y || !m || !m0) return '';
  return `Gaji ${NAMA_BULAN[m - 1]} ${y} (${d0} ${BULAN_PENDEK[m0 - 1]} – ${d} ${BULAN_PENDEK[m - 1]})`;
}

const waktu = {
  WIB_TZ, wibDateParts, todayWIB, thisMonthWIB, thisYearWIB, toWIBDate, nowWIBLocalInput,
  toWIBLocalInput, fromWIBLocalInput,
  addDaysISO, addMonthsYM, monthEndISO, daysBetweenISO,
  daysAgoWIB, daysAheadWIB, monthStartWIB, monthEndWIB, yearStartWIB, lastMonthPeriodWIB, parseServerTime,
  periodeGajiDari, periodeGajiTerakhirWIB, labelPeriodeGaji,
};

export default waktu;
