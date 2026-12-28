// What a data link delivers: error rates, rates that fit, and what the traced paths do to a wide signal. Pure functions.
// Tables come from data/phy/tables.json, sources in data/phy/sources.md. "Assumed" marks what no standard gives.
import T from './phy-tables.js';
const lg = Math.log10, lin = d => 10 ** (d / 10), db = x => 10 * lg(x);

// ---------- noise and ratios ----------
/** Thermal noise in bw Hz at 290 K behind a receiver of noise figure nf dB, dBm */
export const noiseDbm = (bw, nf = 0) => -173.975 + db(bw) + nf;
export const esn0 = (snr, bw, rs) => snr + db(bw / rs);          // noise counted in bw, signal sent at rs symbols/s
export const ebn0 = (es, bitsPerSymbol) => es - db(bitsPerSymbol);
export const capacity = (bw, snr) => bw * Math.log2(1 + lin(snr)); // Shannon limit, bit/s

// ---------- bit error rate before any error correction ----------
// Every modulation is a list of [c, a]: BER = sum of c Q(sqrt(2 a Es/N0)). Gray mapping. Then fading has an exact average (Simon and Alouini).
const psk = M => Array.from({ length: Math.max(1, M / 4) }, (_, i) => [2 / Math.max(Math.log2(M), 2), Math.sin((2 * i + 1) * Math.PI / M) ** 2]);
const qam = M => Array.from({ length: Math.sqrt(M) / 2 }, (_, i) => [4 / Math.log2(M) * (1 - 1 / Math.sqrt(M)), (2 * i + 1) ** 2 * 1.5 / (M - 1)]);
/** Rings of points: nearest neighbours only, one wrong bit each. Slightly low at poor signals. */
function rings(list) {
  const p = list.flatMap(([n, r, turn]) => Array.from({ length: n }, (_, i) => [r * Math.cos(2 * Math.PI * i / n + turn), r * Math.sin(2 * Math.PI * i / n + turn)]));
  const E = p.reduce((s, [x, y]) => s + x * x + y * y, 0) / p.length, by = new Map(), bits = Math.log2(p.length);
  for (const a of p) { const d = p.filter(b => b !== a).map(b => ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) / E), near = Math.min(...d); for (const q of d) if (q < near * 1.45) { const k = q.toFixed(4); by.set(k, (by.get(k) || 0) + 1 / bits / p.length); } }
  return [...by].map(([d2, c]) => [c, +d2 / 4]);
}
// Ring ratios for the linear channel: EN 302 307-1 tables 9 and 10
const R16 = { '2/3': 3.15, '3/4': 2.85, '4/5': 2.75, '5/6': 2.7, '8/9': 2.6, '9/10': 2.57 }, R32 = { '3/4': [2.84, 5.27], '4/5': [2.72, 4.87], '5/6': [2.64, 4.64], '8/9': [2.54, 4.33], '9/10': [2.53, 4.3] };
const memo = new Map();
const shape = (mod, rate) => { const k = mod + rate; if (!memo.has(k)) memo.set(k, { BPSK: () => [[1, 1]], QPSK: () => [[1, 0.5]], '8PSK': () => psk(8), '16QAM': () => qam(16), '64QAM': () => qam(64), '256QAM': () => qam(256),
  '16APSK': () => rings([[4, 1, Math.PI / 4], [12, R16[rate] ?? 2.85, Math.PI / 12]]), '32APSK': () => { const [a, b] = R32[rate] ?? R32['3/4']; return rings([[4, 1, Math.PI / 4], [12, a, Math.PI / 12], [16, b, 0]]); } }[mod]()); return memo.get(k); };
const N = 48;
const sin2 = Array.from({ length: N }, (_, i) => Math.sin((i + 0.5) / N * Math.PI / 2) ** 2);
/** BER at Es/N0 in dB. K is the Rice factor as a ratio: Infinity = steady signal, 0 = Rayleigh (no direct path). */
export function ber(mod, es, K = Infinity, rate = '3/4') {
  return scaledBer(shape(mod, rate), es, K, 0);
}
function scaledBer(terms, es, K, shift) {
  const g = lin(es); let out = 0;
  for (const [c, a] of terms) { let s = 0;
    for (let i = 0; i < N; i++) { const q = a * g / sin2[i]; s += K === Infinity ? Math.exp(shift - q) : (1 + K) / (1 + K + q) * Math.exp(-K * q / (1 + K + q)); }
    out += c * s / N / 2; }
  return shift ? out : Math.min(0.5, out);
}

// ---------- frames ----------
/** Chance of losing a packet of `bits` when bit errors are independent */
export const per = (pb, bits) => pb >= 1 ? 1 : -Math.expm1(bits * Math.log1p(-pb));
/** Coded frame error rate `m` dB above the point where the standard quotes rate `at`: falls tenfold every `slope` dB. Slopes are assumed. */
const fall = (m, at, slope) => Math.min(1, at * 10 ** (-m / slope));

// ---------- DVB-S2 ----------
export const MODCODS = T.dvbs2, ROLLOFFS = T.dvbs2_params.rolloff;
export const symbolRate = (bw, ro) => bw / (1 + ro);
const LDPC_CLIFF = 0.07; // dB per tenfold: 1 in 10 million at the threshold to almost everything lost half a dB below it (assumed)
/** MODCOD in use at an Es/N0: the fixed one, or the one that carries most with `spare` dB of receiver margin. Null if none locks. */
export function modcod(es, spare = 1, fixed = 0) {
  if (fixed) return MODCODS[fixed - 1];
  return MODCODS.filter(m => es >= m.esn0_db + spare).reduce((a, b) => !a || b.eff > a.eff ? b : a, null);
}
export const dvbFer = (es, m, spare = 1) => fall(es - m.esn0_db - spare, 1e-7, LDPC_CLIFF);

// ---------- Wi-Fi: 802.11n, 20 MHz, one stream, 800 ns guard time ----------
export const MCS = T.mcs, GUARD = 800; // ns
/** SNR in 20 MHz where a perfect receiver loses 1 packet in 10 of 1458 bytes (ns-3 link simulation) */
export const mcsSnr = m => m.snr10;
/** Packet loss at an SNR from the same simulation, for packets of `bytes` */
export function wifiPer(snr, m, bytes = 1458) {
  const t = m.per, i = t.findIndex(([x]) => x >= snr); let p;
  if (i === 0) p = 1; else { const [a, b] = i < 0 ? t.slice(-2) : [t[i - 1], t[i]]; p = Math.min(1, 10 ** (lg(a[1]) + (lg(b[1]) - lg(a[1])) * (snr - a[0]) / (b[0] - a[0]))); }
  return p >= 1 ? 1 : -Math.expm1(bytes / 1458 * Math.log1p(-p));
}
const AIR = T.timing_us, B = T.bytes, AGGREGATE = 32, BLOCKACK = 32, LONGEST = 5484; // frames, bytes, us: 802.11n limits, assumed (not in the sourced tables)
/** Useful data after preambles, gaps, backoff and acknowledgement: one sender on a quiet channel, bit/s. most = 1 sends every packet alone. */
export function wifiGoodput(m, loss = 0, bytes = 1500, most = AGGREGATE) {
  const mpdu = bytes + B.qos_data_header + B.llc_snap + B.fcs, sub = most > 1 ? Math.ceil((mpdu + 4) / 4) * 4 : mpdu, head = B.service_bits + B.tail_bits;
  const air = n => AIR.preamble_ht_mixed_1ss + AIR.symbol_gi800 * Math.ceil((head + 8 * sub * n) / m.ndbps); let n = 1; while (n < most && (n + 1) * sub <= 65535 && air(n + 1) <= LONGEST) n++;
  const ack = AIR.preamble_plus_signal_ag + AIR.symbol_gi800 * Math.ceil((head + 8 * (most > 1 ? BLOCKACK : B.ack_frame)) / 96); // at 24 Mbit/s
  return n * bytes * 8 * (1 - loss) / (AIR.difs + AIR.cwmin / 2 * AIR.slot + air(n) + AIR.sifs + ack) * 1e6;
}
/** Rate in use: the fixed one, or the one that delivers most and still gets 9 packets in 10 through */
export function mcs(snr, spare = 1, fixed = -1, h) {
  if (fixed >= 0) return MCS[fixed];
  const eff = {}, at = m => eff[m.mod] ??= ofdmSnr(m.mod, snr, h);
  return MCS.filter(m => at(m) >= m.snr10 + spare).reduce((a, m) => { const g = wifiGoodput(m, wifiPer(at(m) - spare, m)); return !a || g > a[1] ? [m, g] : a; }, null)?.[0] ?? null;
}

// ---------- what echoes cost: the steady signal that would do as well ----------
const total = h => db(h.reduce((s, p) => s + lin(p.gain), 0));
/** Wi-Fi: average the bit errors over the 52 subcarriers and turn that back into an SNR (Halperin et al., SIGCOMM 2010, eq. 1 and 2) */
export function ofdmSnr(mod, snr, h) {
  if (!h || h.length < 2) return snr;
  const t = total(h), carriers = [], terms = shape(mod, '3/4');
  for (let i = -26; i <= 26; i++) if (i) carriers.push(snr + response(h, i * 312500) - t);
  let a = Math.min(...carriers), b = Math.max(...carriers);
  // Apply the same exponential scale to both sides of the inversion. The weakest
  // carrier's largest term stays representable even when every raw BER underflows.
  const minQ = Math.min(...terms.map(([, k]) => k)) * lin(a) / sin2[N - 1];
  const shift = minQ > 500 ? minQ : 0;
  const errors = es => scaledBer(terms, es, Infinity, shift);
  const mean = carriers.reduce((sum, es) => sum + errors(es), 0) / carriers.length;
  for (let i = 0; i < 40; i++) { const m = (a + b) / 2; errors(m) > mean ? a = m : b = m; }
  return (a + b) / 2;
}
const rc = (x, r) => { const d = 1 - (2 * r * x) ** 2, s = Math.abs(x) < 1e-9 ? 1 : Math.sin(Math.PI * x) / (Math.PI * x); return Math.abs(d) < 1e-6 ? r / 2 * Math.sin(Math.PI / (2 * r)) : s * Math.cos(Math.PI * r * x) / d; };
/** One carrier at rs symbols/s. With an equaliser: the ideal linear (MMSE) one. Without: symbols smear into each other and count as noise. */
export function carrierSnr(es, h, rs, ro, equaliser = true) {
  if (!h || h.length < 2) return es; const t = total(h), g = lin(es);
  if (equaliser) { const n = 128; let s = 0;
    for (let i = 0; i < n; i++) { const f = (i + 0.5) / n - 0.5; let c = 0;
      for (const m of [-1, 0, 1]) { const x = Math.abs(f + m), w = x <= (1 - ro) / 2 ? 1 : x >= (1 + ro) / 2 ? 0 : 0.5 * (1 + Math.cos(Math.PI / ro * (x - (1 - ro) / 2))); if (w) c += w * lin(response(h, (f + m) * rs) - t); }
      s += 1 / (1 + g * c) / n; }
    return db(Math.max(1 / s - 1, 1e-9)); }
  const u = h.map(p => ({ a: 10 ** ((p.gain - t) / 20), c: p.ph, x: p.ns * 1e-9 * rs })), far = Math.ceil(Math.max(...u.map(p => p.x))); let best = 1e-9;
  for (let at = -0.5; at <= far; at += 0.05) { let main = 0, rest = 0; // the receiver picks its best sampling moment
    for (let k = -10; k <= far + 10; k++) { let re = 0, im = 0; for (const p of u) { const v = p.a * rc(at + k - p.x, ro); re += v * Math.cos(p.c); im += v * Math.sin(p.c); } const q = re * re + im * im; k ? rest += q : main = q; }
    best = Math.max(best, main / (rest + 1 / g)); }
  return db(best);
}
/** SNR after the echoes, for the scheme in use: what the margin and grade follow */
export function afterEchoes(mode, snr, phy, h) {
  if (mode === 'wifi') return ofdmSnr((mcs(snr, phy.spare, phy.mcs, h) || MCS[0]).mod, snr, h);
  if (mode !== 'dvbs2') return snr; const shift = db(1 + phy.ro); return carrierSnr(snr + shift, h, symbolRate(phy.bw * 1e6, phy.ro), phy.ro, phy.eq !== 0) - shift;
}

// ---------- one answer for the app ----------
/** bw Hz over which SNR is counted */
export const bandwidth = (mode, bw, phy) => mode === 'dvbs2' ? phy.bw * 1e6 : mode === 'wifi' ? 20e6 : bw;
/** SNR needed for the lowest grade that works */
export function need(mode, phy) {
  if (mode === 'wifi') return MCS[Math.max(0, phy.mcs)].snr10 + phy.spare;
  const m = MODCODS[(phy.mc || 1) - 1]; return m.esn0_db + phy.spare - db(1 + phy.ro);
}
/** What a data link delivers at `snr` (or SINR), dB in its bandwidth. h: arrivals from impulse(), whose echoes are then charged for. K: Rice factor for the "while moving" error rate */
export function deliver(mode, snr, phy, K, h) {
  if (mode === 'wifi') {
    const m = mcs(snr, phy.spare, phy.mcs, h), use = m || MCS[0], eff = ofdmSnr(use.mod, snr, h), fer = wifiPer(eff - phy.spare, use), raw = ber(use.mod, eff);
    return { on: !!m && fer <= 0.1001, name: use.name, mod: use.mod, es: snr, bits: use.ndbps / 52, phyRate: use.mbps * 1e6, rate: m && fer <= 0.1001 ? wifiGoodput(use, fer) : 0, fer, raw, cost: snr - eff, moving: K === undefined ? null : ber(use.mod, snr, K), cap: capacity(20e6, snr) };
  }
  if (mode !== 'dvbs2') return null;
  const bw = phy.bw * 1e6, rs = symbolRate(bw, phy.ro), sent = esn0(snr, bw, rs), es = carrierSnr(sent, h, rs, phy.ro, phy.eq !== 0), m = modcod(es, phy.spare, phy.mc), use = m || MODCODS[0], fer = dvbFer(es, use, phy.spare), on = !!m && fer < 1e-4;
  return { on, name: use.name, mod: use.mod, es: sent, cost: sent - es, rs, bits: use.eff, phyRate: use.eff * rs, rate: on ? use.eff * rs : 0, fer, raw: ber(use.mod, es, Infinity, use.rate), moving: K === undefined ? null : ber(use.mod, sent, K, use.rate), cap: capacity(bw, snr) };
}

// ---------- the channel the traced paths make ----------
/** paths: [{gain dB, len m, phase rad}] -> delays from the first arrival and phases as a receiver tuned to f Hz sees them */
export function impulse(paths, f) {
  const t0 = Math.min(...paths.map(p => p.len)) / 299792458, w = x => Math.atan2(Math.sin(x), Math.cos(x));
  return paths.map(p => { const t = p.len / 299792458; return { ...p, ns: (t - t0) * 1e9, ph: w((p.phase || 0) - 2 * Math.PI * ((f * t) % 1)) }; }).sort((a, b) => a.ns - b.ns);
}
/** Power gain at `x` Hz from the centre, dB */
export const response = (h, x) => { let re = 0, im = 0; for (const p of h) { const a = 10 ** (p.gain / 20), q = p.ph - 2 * Math.PI * x * p.ns * 1e-9; re += a * Math.cos(q); im += a * Math.sin(q); } return db(Math.max(re * re + im * im, 1e-30)); };
export function channel(h, bw, n = 129) {
  const P = h.map(p => lin(p.gain)), tot = P.reduce((a, b) => a + b, 0), mean = h.reduce((s, p, i) => s + p.ns * P[i], 0) / tot, top = Math.max(...P);
  const rms = Math.sqrt(Math.max(0, h.reduce((s, p, i) => s + (p.ns - mean) ** 2 * P[i], 0) / tot)), last = Math.max(...h.filter((p, i) => P[i] > top / 100).map(p => p.ns)); // within 20 dB of the strongest
  const curve = Array.from({ length: n }, (_, i) => response(h, (i / (n - 1) - 0.5) * bw) - db(tot)), av = db(curve.reduce((s, x) => s + lin(x), 0) / n);
  return { rms, last, K: tot - top > top * 1e-6 ? top / (tot - top) : Infinity, coherence: rms > 0 ? 1e9 / (5 * rms) : Infinity, curve, dip: av - Math.min(...curve), flat: av };
}
/** Fastest fading at a speed: Doppler shift in Hz and time the channel holds still, ms (0.423 / shift) */
export const motion = (kmh, f) => { const d = kmh / 3.6 * f / 299792458; return { hz: d, ms: d > 0 ? 423 / d : Infinity }; };
/** Can the receiver cope with the echoes? */
export function echoes(mode, c, phy) {
  if (c.last < 0.5) return { ok: true, say: 'One arrival stands 20 dB above every echo: nothing to equalise' };
  if (mode === 'wifi') { const gi = GUARD; return c.last <= gi ? { ok: true, say: `Echoes end within ${Math.round(c.last)} ns, inside the ${gi} ns guard time` } : { ok: false, say: `Echoes last ${Math.round(c.last)} ns, longer than the ${gi} ns guard time: expect more errors than shown` }; }
  const ts = 1e9 / symbolRate(phy.bw * 1e6, phy.ro), s = c.rms / ts, how = `Echoes spread ${(s * 100).toFixed(s < 0.01 ? 1 : 0)}% of a symbol`;
  return s <= 0.1 ? { ok: true, say: how } : phy.eq !== 0 ? { ok: true, say: `${how}` } : { ok: false, say: `${how}: needs an equaliser` };
}
