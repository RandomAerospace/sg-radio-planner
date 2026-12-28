// The part of the map that is worked on: one rectangle holding every station (docs/ISLAND.md). Pure functions, tested in Node.
import { fspl, minHeight } from './engine.js';

export const FINE = 3200, EDGE = 1000; // most 5 m cells per side (16 km); metres kept around the outermost station
const lap = (a0, a1, b0, b1) => Math.max(0, Math.min(a1, b1) - Math.max(a0, b0));
/** Window as metres: west, south, east, north */
export const box = (m, w) => { const s = m.cell * w.step, e = m.e0 + w.c0 * m.cell, n = m.n1 - w.r0 * m.cell; return [e, n - w.h * s, e + w.w * s, n]; };
export const whole = m => { const s = m.w > FINE || m.h > FINE ? 2 : 1; return { c0: 0, r0: 0, w: Math.floor(m.w / s / 4) * 4, h: Math.floor(m.h / s / 4) * 4, step: s }; };
export const sameWin = (a, b) => !!a && !!b && ['c0', 'r0', 'w', 'h', 'step'].every(k => a[k] === b[k]);
export const holds = (m, w, e, n, pad = 0) => { const b = box(m, w); return e - pad >= b[0] && e + pad <= b[2] && n - pad >= b[1] && n + pad <= b[3]; };

/** Best-case range in metres: where free space or plane earth alone uses up `loss` dB, with antennas `ha` and `hb` metres up */
export function reach(loss, f, ha, hb) {
  const h0 = minHeight(f) ** 2, g = 10 * Math.log10((ha * ha + h0) * (hb * hb + h0)), at = d => Math.max(fspl(f, d), 40 * Math.log10(d) - g);
  let lo = 1, hi = 2e5; if (at(hi) <= loss) return hi; if (!(at(lo) < loss)) return 0;
  while (hi - lo > 10) { const d = (lo + hi) / 2; if (at(d) < loss) lo = d; else hi = d; } return lo;
}

/** One axis: from..to must be inside, a..b is wanted, `most` is the longest allowed; result lies in 0..size */
function axis(from, to, a, b, most, size) {
  a = Math.max(0, Math.min(a, from)); b = Math.min(size, Math.max(b, to));
  if (b - a > most) { const mid = (from + to) / 2; a = Math.max(a, Math.min(b - most, mid - most / 2)); a = Math.max(0, Math.min(a, size - most)); b = a + most; }
  return [a, b];
}
/**
 * The window to load for stations [{e, n, r}], r being each one's best-case range in metres.
 * 5 m cells up to 16 km; 10 m cells when the stations do not fit in that, or for the whole island.
 * `cur` is kept when it still serves, because everything worked out for it stays valid.
 */
export function plan(m, stations, area = 'auto', cur = null) {
  if (area === 'island') return whole(m);
  const W = m.w * m.cell, H = m.h * m.cell, home = m.home?.svy ?? [m.e0 + W / 2, m.n1 - H / 2], P = stations.length ? stations.map(s => [s.e - m.e0, m.n1 - s.n, Math.max(EDGE, s.r)]) : [[home[0] - m.e0, m.n1 - home[1], 3000]];
  const lo = i => Math.min(...P.map(p => p[i])), hi = i => Math.max(...P.map(p => p[i])), pad = (i, k) => k * Math.max(...P.map(p => k * p[i] + p[2])); // farthest wanted edge
  const x0 = Math.max(0, lo(0) - EDGE), x1 = Math.min(W, hi(0) + EDGE), y0 = Math.max(0, lo(1) - EDGE), y1 = Math.min(H, hi(1) + EDGE);
  const step = Math.max(x1 - x0, y1 - y0) > FINE * m.cell - 8 * m.cell ? 2 : 1, s = m.cell * step, most = step === 1 ? FINE * m.cell : Infinity;
  const side = (from, to, i, size) => {
    const [a, b] = axis(from, to, pad(i, -1), pad(i, 1), most, size), c0 = Math.floor(a / m.cell / 8) * 8, room = Math.floor((size / m.cell - c0) / step / 4) * 4;
    return [c0, Math.min(room, step === 1 ? FINE : Infinity, Math.ceil((b / m.cell - c0) / step / 4) * 4)];
  };
  const [c0, w] = side(x0, x1, 0, W), [r0, h] = side(y0, y1, 1, H), want = { c0, r0, w, h, step };
  if (cur && cur.step === step && stations.every(q => holds(m, cur, q.e, q.n, 0) && near(m, cur, q))) {
    const A = box(m, want), B = box(m, cur), all = (A[2] - A[0]) * (A[3] - A[1]), both = lap(A[0], A[2], B[0], B[2]) * lap(A[1], A[3], B[1], B[3]);
    if (both >= .75 * all && (B[2] - B[0]) * (B[3] - B[1]) <= 2.5 * all) return cur;
  }
  return want;
}
/** At least EDGE metres between the station and the window's edge, except where the map itself ends */
const near = (m, w, q) => { const b = box(m, w), M = [m.e0, m.n1 - m.h * m.cell, m.e0 + m.w * m.cell, m.n1]; return [q.e - b[0], q.n - b[1], b[2] - q.e, b[3] - q.n].every((d, i) => d >= EDGE || Math.abs(b[i] - M[i]) < 40); };
/** What the window means to a person */
export const says = (m, w) => { const b = box(m, w), k = v => +(v / 1000).toFixed(v < 9950 ? 1 : 0); return `${k(b[2] - b[0])} by ${k(b[3] - b[1])} km, in ${m.cell * w.step} m squares`; };
export const query = (region, w) => `region=${region}&` + ['c0', 'r0', 'w', 'h', 'step'].map(k => `${k}=${w[k]}`).join('&');
