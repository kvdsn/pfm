// Belgian number, money, date and time formatting. No dependencies, no Intl
// number formatting: the output must match dist/py/ds_format.py exactly.

const NBSP = ' ';
const DASH = '—';
const EN_DASH = '–';
const TZ = 'Europe/Brussels';
const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

const isNil = (v) => v === null || v === undefined || (typeof v === 'number' && !Number.isFinite(v));

export function number(value, decimals = 0) {
  if (isNil(value)) return DASH;
  const v = Number(value);
  if (!Number.isFinite(v)) return DASH;
  const abs = Math.abs(v);
  // Exponent-string trick: shifts the decimal point as text, so 1.005 -> 100.5.
  let scaled = Math.round(Number(abs + 'e' + decimals));
  if (!Number.isFinite(scaled)) scaled = Math.round(abs * 10 ** decimals);
  let digits = scaled.toLocaleString('fullwide', { useGrouping: false });
  if (digits.length <= decimals) digits = '0'.repeat(decimals - digits.length + 1) + digits;
  let int = decimals ? digits.slice(0, -decimals) : digits;
  const frac = decimals ? digits.slice(-decimals) : '';
  if (int.length > 3) int = int.replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  const negative = v < 0 && scaled !== 0;
  return (negative ? '-' : '') + int + (decimals ? ',' + frac : '');
}

export function unit(value, unitStr, decimals = 0) {
  const n = number(value, decimals);
  return n === DASH ? n : n + NBSP + unitStr;
}

export function percent(value, decimals = 0) {
  const n = number(value, decimals);
  return n === DASH ? n : n + '%';
}

export function money(value, { cents = true } = {}) {
  const n = number(value, cents ? 2 : 0);
  if (n === DASH) return n;
  return n.startsWith('-') ? '-€' + NBSP + n.slice(1) : '€' + NBSP + n;
}

export function duration(minutes) {
  if (isNil(minutes) || minutes < 0) return DASH;
  const total = Math.round(minutes);
  const h = Math.floor(total / 60);
  const m = total % 60;
  if (h === 0) return m + NBSP + 'min';
  if (m === 0) return h + NBSP + 'h';
  return h + NBSP + 'h ' + String(m).padStart(2, '0');
}

function toDate(d) {
  if (d === null || d === undefined) return null;
  const r = d instanceof Date ? d : new Date(d);
  return Number.isNaN(r.getTime()) ? null : r;
}

const fmt = new Intl.DateTimeFormat('en-GB', {
  timeZone: TZ, year: 'numeric', month: 'numeric', day: 'numeric',
  hour: '2-digit', minute: '2-digit', hourCycle: 'h23', weekday: 'short',
});

function parts(d) {
  const o = {};
  for (const p of fmt.formatToParts(d)) {
    if (['year', 'month', 'day', 'hour', 'minute'].includes(p.type)) o[p.type] = Number(p.value);
  }
  o.weekday = new Date(Date.UTC(o.year, o.month - 1, o.day)).getUTCDay();
  return o;
}

const nowParts = (now) => parts(toDate(now) || new Date());

function dayText(p, withYear) {
  return `${WEEKDAYS[p.weekday]} ${p.day} ${MONTHS[p.month - 1]}` + (withYear ? ' ' + p.year : '');
}

export function date(d, { now } = {}) {
  const dt = toDate(d);
  if (!dt) return DASH;
  const p = parts(dt);
  return dayText(p, p.year !== nowParts(now).year);
}

export function time(d) {
  const dt = toDate(d);
  if (!dt) return DASH;
  const p = parts(dt);
  return String(p.hour).padStart(2, '0') + ':' + String(p.minute).padStart(2, '0');
}

export function dateTime(d, { now } = {}) {
  const dt = toDate(d);
  if (!dt) return DASH;
  return date(dt, { now }) + ', ' + time(dt);
}

export function range(a, b, { now } = {}) {
  const da = toDate(a);
  const db = toDate(b);
  if (!da || !db) return DASH;
  const pa = parts(da);
  const pb = parts(db);
  const y = nowParts(now).year;
  const withYear = pa.year !== y || pb.year !== y;
  const short = (p) => `${p.day} ${MONTHS[p.month - 1]}` + (withYear ? ' ' + p.year : '');
  return `${short(pa)} ${EN_DASH} ${short(pb)}`;
}

export function ago(d, { now } = {}) {
  const dt = toDate(d);
  if (!dt) return DASH;
  const nowDt = toDate(now) || new Date();
  const s = (nowDt - dt) / 1000;
  if (s < 45) return 'just now';
  if (s < 3600) return Math.max(1, Math.floor(s / 60)) + ' min ago';
  if (s < 86400) return Math.floor(s / 3600) + ' h ago';
  if (s < 14 * 86400) {
    const days = Math.floor(s / 86400);
    return days === 1 ? '1 day ago' : days + ' days ago';
  }
  return date(dt, { now: nowDt });
}

export function isStale(d, intervalSeconds, { now } = {}) {
  const dt = toDate(d);
  if (!dt) return false;
  const nowDt = toDate(now) || new Date();
  return nowDt - dt > 2 * intervalSeconds * 1000;
}

export default { number, unit, percent, money, duration, date, time, dateTime, range, ago, isStale };
