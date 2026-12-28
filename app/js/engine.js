// Path-profile propagation engine. Pure functions: runs in the page, in workers and in Node tests.
// Heights in the grid are Int16 decimetres; row 0 is the north edge. See docs/WORKFLOW.md for the model.

import { patternLoss, toward } from './antenna.js';
export const RE = 8.495e6; // 4/3 earth radius, m

// ---------- SVY21 (EPSG:3414) <-> WGS84 ----------
const A = 6378137, Fl = 1 / 298.257223563, E2 = Fl * (2 - Fl), EP2 = E2 / (1 - E2);
const LAT0 = 1.3666666666666667 * Math.PI / 180, LON0 = 103.83333333333333 * Math.PI / 180;
const FE = 28001.642, FN = 38744.572;
const arc = p => A * ((1 - E2 / 4 - 3 * E2 ** 2 / 64 - 5 * E2 ** 3 / 256) * p
  - (3 * E2 / 8 + 3 * E2 ** 2 / 32 + 45 * E2 ** 3 / 1024) * Math.sin(2 * p)
  + (15 * E2 ** 2 / 256 + 45 * E2 ** 3 / 1024) * Math.sin(4 * p) - (35 * E2 ** 3 / 3072) * Math.sin(6 * p));
const M0 = arc(LAT0);

export function toSvy(lon, lat) {
  const p = lat * Math.PI / 180, s = Math.sin(p), c = Math.cos(p), t = Math.tan(p) ** 2;
  const N = A / Math.sqrt(1 - E2 * s * s), C = EP2 * c * c, a = (lon * Math.PI / 180 - LON0) * c;
  return [FE + N * (a + (1 - t + C) * a ** 3 / 6),
    FN + arc(p) - M0 + N * Math.tan(p) * (a * a / 2 + (5 - t + 9 * C + 4 * C * C) * a ** 4 / 24)];
}
export function toLonLat(e, n) { // fixed-point inversion; sub-millimetre in 4 rounds
  let lon = LON0 * 180 / Math.PI + (e - FE) / 111290, lat = 1.3666666666666667 + (n - FN) / 110576;
  for (let i = 0; i < 4; i++) {
    const [x, y] = toSvy(lon, lat);
    lon += (e - x) / 111290; lat += (n - y) / 110576;
  }
  return [lon, lat];
}

// ---------- loss terms ----------
/** ITU-R P.526 single knife-edge, dB */
export const J = v => v <= -0.78 ? 0 : 6.9 + 20 * Math.log10(Math.sqrt((v - 0.1) ** 2 + 1) + v - 0.1);
export const fspl = (f, d) => 32.45 + 20 * Math.log10(f) + 20 * Math.log10(Math.max(d, 1) / 1000);
/** Foliage: early ITU-R law while short, capped by LITU-R (Meng/Lee/Ng, Singapore) lateral-wave law.
 *  Below 100 MHz also capped by dB per metre, extrapolated from the two published P.833 woodland points. */
export const foliage = (f, d) => d <= 0 ? 0 :
  Math.min(0.2 * f ** 0.3 * d ** 0.6, 0.48 * f ** 0.43 * d ** 0.13, f < 100 ? 0.04 * (f / 105.9) ** 0.74 * d : Infinity);
/** Minimum effective antenna height over average ground, vertical polarisation, m */
export const minHeight = f => {
  const lam = 299.79 / f, eps = 15, sig = 0.005;
  return lam / (2 * Math.PI) * ((eps + 1) ** 2 + (60 * lam * sig) ** 2) ** 0.25;
};
/** ITU-R P.2109-2 median building entry loss, traditional construction. el: how steeply the path meets the building, degrees from level, either sign */
export const entryLoss = (f, el = 0) => { const l = Math.log10(Math.max(f, 80) / 1000), A = 12.64 + 3.72 * l + 0.96 * l * l + 0.212 * Math.abs(el), B = 9.1 - 3 * l; return 10 * Math.log10(10 ** (A / 10) + 10 ** (B / 10) + 10 ** -0.3); };
const steep = (dz, D) => Math.atan2(dz, D) * 180 / Math.PI;
/** ITU-R P.1411 site-general NLoS (both ends in the street, high-rise) */
export const street1411 = (f, d) => 9.5 + 45 * Math.log10(f) + 40 * Math.log10(Math.max(d, 20) / 1000) + 2.3;

// ---------- terminals ----------
export const cellAt = (g, e, n) => [Math.floor((e - g.e0) / g.cell), Math.floor((g.n1 - n) / g.cell)];
export const inside = (g, c, r) => c >= 0 && r >= 0 && c < g.w && r < g.h;

/** Station {e,n,mount:'ground'|'roof'|'indoor',height} -> terminal in grid units with absolute height */
export function terminal(g, s) {
  const x = (s.e - g.e0) / g.cell, y = (g.n1 - s.n) / g.cell;
  const i = Math.floor(y) * g.w + Math.floor(x);
  const gnd = s.gnd ?? g.dtm[i] / 10, bld = s.bld ?? g.bld[i] / 10; // known heights win over a coarser grid
  const agl = (s.mount === 'roof' ? bld : 0) + s.height;
  return { x, y, gnd, bld, agl, z: gnd + agl, indoor: s.mount === 'indoor' || (s.mount !== 'roof' && s.height < bld), ant: s.ant };
}

const MAXN = 16384, H = new Float32Array(MAXN), G = new Float32Array(MAXN), T = new Float32Array(MAXN), U = new Float32Array(MAXN);

/**
 * Evaluate one path. Writes to `o` (reused, no allocation in the hot loop).
 * o: d, fs, ground, diff, veg, entry, dfol, pat (both antennas, below their peak gain), loss, cause(0 clear,1 building,2 terrain,3 forest), edge
 */
export function evalPath(g, f, a, b, o) {
  const { w, h, cell, dtm, bld, can, cb } = g, lam = 299.79 / f;
  const dx = b.x - a.x, dy = b.y - a.y, nD = Math.hypot(dx, dy), D = Math.max(nD * cell, 1);
  const n = Math.min(MAXN - 1, Math.max(1, Math.ceil(nD))), ds = D / n;
  let sumG = 0; const solid = f >= 50; // HF waves are longer than buildings are wide: only hills shadow them
  for (let i = 0; i <= n; i++) {
    let c = (a.x + dx * i / n) | 0, r = (a.y + dy * i / n) | 0;
    if (c < 0) c = 0; else if (c >= w) c = w - 1;
    if (r < 0) r = 0; else if (r >= h) r = h - 1;
    const k = r * w + c, bulge = (i * ds) * (D - i * ds) / (2 * RE), gz = dtm[k] / 10 + bulge;
    G[i] = gz; H[i] = solid ? gz + bld[k] / 10 : gz; T[i] = can[k] > 0 ? gz + can[k] / 10 : 0; U[i] = cb ? gz + Math.abs(cb[k]) / 10 : -1e9; sumG += gz;
  }
  // An indoor terminal sees out through its own block: the entry loss replaces that block.
  if (a.indoor) for (let i = 0; i <= n && H[i] > G[i]; i++) H[i] = G[i];
  if (b.indoor) for (let i = n; i >= 0 && H[i] > G[i]; i--) H[i] = G[i];

  // Strongest edge between samples s..e with end heights zs, ze; compares v*|v| to avoid square roots
  let best = 0, bi = -1;
  const scan = (s, e, zs, ze) => {
    best = -1e9; bi = -1; const len = e - s;
    for (let i = s + 1; i < e; i++) {
      const u = (i - s) / len, c = H[i] - (zs + (ze - zs) * u), q = c * Math.abs(c) / (u * (1 - u));
      if (q > best) { best = q; bi = i; }
    }
    if (bi < 0) return -9;
    const v2 = 2 * best / (lam * len * ds);
    return v2 < 0 ? -Math.sqrt(-v2) : Math.sqrt(v2);
  };
  let diff = 0; const vp = scan(0, n, a.z, b.z), p = bi;
  if (vp > -0.78) {
    let jp = J(vp);
    if (H[p] <= G[p] + 0.5) { // bare ground: plane earth already charges for level ground, so count only what rises above it
      const u = p / n, flat = -(a.agl + (b.agl - a.agl) * u);
      jp = Math.max(0, jp - J(flat * Math.sqrt(2 / (lam * D * u * (1 - u)))));
    }
    diff = jp;
    if (vp > 0 && jp > 0) {
      const jt = J(scan(0, p, a.z, H[p])), jr = J(scan(p, n, H[p], b.z));
      diff += (1 - Math.exp(-jp / 6)) * (jt + jr + 10 + 0.04 * D / 1000);
    }
  }
  // Foliage is measured along the path actually taken: straight, or bent over the main edge
  let fol = 0; const bent = vp > 0;
  for (let i = 0; i <= n; i++) {
    if (!T[i]) continue;
    const z = !bent ? a.z + (b.z - a.z) * i / n
      : i <= p ? a.z + (H[p] - a.z) * i / p : H[p] + (b.z - H[p]) * (i - p) / (n - p);
    if (z < T[i] && z >= U[i]) fol++; // under a street tree's crown there is only a trunk
  }
  fol = Math.min(fol * ds, D);
  const mean = sumG / (n + 1), h0 = minHeight(f);
  const ha = Math.max(a.agl, a.z - mean), hb = Math.max(b.agl, b.z - mean);
  const d3 = Math.hypot(D, a.z - b.z), fs = fspl(f, d3);
  const pe = 40 * Math.log10(d3) - 10 * Math.log10((ha * ha + h0 * h0) * (hb * hb + h0 * h0));
  o.d = D; o.n = n; o.ds = ds; o.fs = fs; o.ground = Math.max(0, pe - fs); o.diff = diff; o.dfol = fol;
  o.veg = foliage(f, fol); o.entry = a.indoor || b.indoor ? (a.indoor + b.indoor) * entryLoss(f, steep(b.z - a.z, D)) : 0;
  o.edge = bent ? p : -1; o.v = vp;
  const byBuilding = p > 0 && H[p] > G[p] + 0.5;
  o.blocker = diff > 6 ? (byBuilding ? 1 : 2) : 0;
  o.cause = Math.max(diff, o.veg) < 6 ? 0 : o.veg > diff ? 3 : byBuilding ? 1 : 2;
  // Each antenna works in the direction the path leaves it: at the other end, or up to the edge it bends over
  o.pat = 0; const dir = (t, ex, ny, up, m) => patternLoss(t.ant, ...toward(ex * cell, ny * cell, up - m * m / (2 * RE)), f);
  if (a.ant) o.pat += bent ? dir(a, dx, -dy, (H[p] - a.z) * D / (p * ds), 0) : dir(a, dx, -dy, b.z - a.z, D);
  if (b.ant) o.pat += bent ? dir(b, -dx, dy, (H[p] - b.z) * D / ((n - p) * ds), 0) : dir(b, -dx, dy, a.z - b.z, D);
  o.loss = fs + o.ground + diff + o.veg + o.entry + o.pat;
  // Without ray tracing, energy arriving around buildings is taken from P.1411 (street-level statistics)
  o.around = o.blocker === 1 ? street1411(f, d3) + o.veg + o.entry + o.pat : Infinity;
  return o;
}

/** Vertical cross-section for drawing. Copies the scratch buffers of a fresh evaluation. */
export function profile(g, f, a, b) {
  const o = evalPath(g, f, a, b, {}), m = o.n + 1;
  return { ...o, ground_z: G.slice(0, m), solid_z: H.slice(0, m), tree_z: T.slice(0, m), base_z: U.slice(0, m), za: a.z, zb: b.z };
}

/** Loss from station to every `stride`-th cell. Returns row-major arrays for rows r0..r1 of the output grid. */
export function coverage(g, f, st, rxHeight, stride, r0, r1) {
  const W = Math.floor(g.w / stride), a = terminal(g, st), o = {}, N = (r1 - r0) * W;
  const loss = new Float32Array(N), around = new Float32Array(N), adders = new Float32Array(N), cause = new Uint8Array(N), edge = new Int32Array(N).fill(-1);
  const b = { x: 0, y: 0, gnd: 0, bld: 0, agl: rxHeight, z: 0, indoor: false };
  for (let r = r0, k = 0; r < r1; r++) for (let c = 0; c < W; c++, k++) {
    b.x = c * stride + stride / 2; b.y = r * stride + stride / 2;
    const i = (b.y | 0) * g.w + (b.x | 0);
    b.gnd = g.dtm[i] / 10; b.bld = g.bld[i] / 10; b.z = b.gnd + rxHeight; b.indoor = b.bld > rxHeight;
    evalPath(g, f, a, b, o);
    loss[k] = o.loss; around[k] = o.around; adders[k] = o.ground + o.veg + o.entry; cause[k] = o.cause;
    if (o.edge > 0) edge[k] = Math.min(g.h - 1, (a.y + (b.y - a.y) * o.edge / o.n) | 0) * g.w + Math.min(g.w - 1, (a.x + (b.x - a.x) * o.edge / o.n) | 0); // the obstacle that decides this spot
  }
  return { loss, around, adders, cause, edge };
}

/** Loss through one or a few tree crowns on a slant path, dB. 1.3 dB per metre of crown at 870 MHz, scaled by the Goldhirsh-Vogel
 *  law (measured 0.87 to 20 GHz; below that an extrapolation), and capped by the long-path law above. */
export const crownLoss = (f, d) => d <= 0 ? 0 : Math.min(1.3 * Math.exp(1.5 * (0.87 ** -0.5 - (f / 1000) ** -0.5)) * d, 0.48 * f ** 0.43 * Math.max(d, 1) ** 0.13);

export const SKY = 2; // degrees per cell of the leaf map
/** What a station sees of the sky: `hard`, elevation of buildings and hills per degree of azimuth, and `leaf`, metres of tree crown
 *  in every SKY x SKY degree direction (azimuth by elevation). Near trees are solid crowns on bare trunks, far ones come from the grid. */
export function skyline(g, st, near = 200) {
  const a = terminal(g, st), hard = new Float32Array(360), NA = 360 / SKY, NE = 90 / SKY, leaf = new Float32Array(NA * NE), rad = Math.PI / 180;
  for (let k = 0; k < 360; k++) {
    const sx = Math.sin(k * rad), sy = -Math.cos(k * rad); let own = a.indoor;
    for (let i = 1; i < 4000; i++) {
      const c = Math.floor(a.x + sx * i), r = Math.floor(a.y + sy * i); if (!inside(g, c, r)) break;
      const q = r * g.w + c, d = i * g.cell, z = g.dtm[q] / 10 - d * d / (2 * RE) - a.z;
      if (own && g.bld[q] > 0) continue; own = false;
      hard[k] = Math.max(hard[k], Math.atan2(z + g.bld[q] / 10, d) / rad);
    }
  }
  const tan = Float32Array.from({ length: NE + 1 }, (_, e) => Math.tan(Math.min(e * SKY, 89.9) * rad));
  for (let k = 0; k < NA; k++) {
    const az = (k + .5) * SKY * rad, sx = Math.sin(az) / 2, sy = -Math.cos(az) / 2; // half-cell steps
    for (let i = 0; i < 1600; i++) {
      const c = Math.floor(a.x + sx * i), r = Math.floor(a.y + sy * i); if (!inside(g, c, r)) break;
      const q = r * g.w + c, top = g.can[q]; if (!top) continue; const b = g.cb ? g.cb[q] : 0, d = Math.max(i, .5) * g.cell / 2;
      if (b < 0 && d < near) continue; // recorded tree: done exactly below
      const z = g.dtm[q] / 10 - d * d / (2 * RE) - a.z, lo = z + Math.abs(b) / 10, hi = z + top / 10;
      for (let e = 0; e < NE; e++) { const t = (tan[e] + tan[e + 1]) / 2, h0 = t * (d - g.cell / 4), h1 = t * (d + g.cell / 4); if (h0 > hi) break; if (e === NE - 1 && d > g.cell) break;
        const in_ = Math.min(h1, hi) - Math.max(h0, lo); if (h1 <= lo || in_ <= 0) continue; leaf[k * NE + e] += Math.min(1, in_ / Math.max(h1 - h0, .01)) * g.cell / 2 * Math.hypot(1, t); }
    }
  }
  const X = a.x * g.cell, Y = a.y * g.cell, tr = g.trees || [];
  for (let i = 0; i < tr.length; i += 5) {
    const dx = tr[i] - X, dy = tr[i + 1] - Y, d = Math.hypot(dx, dy), R = tr[i + 2]; if (d > near) continue;
    const [c, r] = [Math.floor(tr[i] / g.cell), Math.floor(tr[i + 1] / g.cell)], z = g.dtm[r * g.w + c] / 10 - a.z, zc = z + (tr[i + 3] + tr[i + 4]) / 2, V = (tr[i + 4] - tr[i + 3]) / 2;
    if (z + tr[i + 4] < 0) continue;
    const mid = Math.atan2(dx, -dy) / rad, half = d <= R ? 180 : Math.asin(R / d) / rad, eMax = d <= R ? 90 : Math.atan2(zc + V, d - R) / rad;
    for (let k = Math.floor((mid - half) / SKY); k <= Math.floor((mid + half) / SKY); k++) {
      const kk = (k % NA + NA) % NA, az = (kk + .5) * SKY * rad, ux = Math.sin(az), uy = -Math.cos(az);
      for (let e = 0; e < NE && e * SKY < eMax; e++) { // chord of the line of sight through the crown ellipsoid
        const el = (e + .5) * SKY * rad, ch = Math.cos(el), vx = ux * ch / R, vy = uy * ch / R, vz = Math.sin(el) / V, px = dx / R, py = dy / R, pz = zc / V;
        const A = vx * vx + vy * vy + vz * vz, B = vx * px + vy * py + vz * pz, q = B * B - A * (px * px + py * py + pz * pz - 1); if (q <= 0) continue;
        const s = Math.sqrt(q), t1 = (B + s) / A, t0 = Math.max(0, (B - s) / A); if (t1 > t0) leaf[kk * NE + e] += t1 - t0;
      }
      if (half === 180 && k - Math.floor((mid - half) / SKY) >= NA - 1) break;
    }
  }
  return { hard, leaf, indoor: a.indoor };
}
export const leafAt = (sky, az, el) => sky.leaf[(Math.floor(az / SKY) % (360 / SKY)) * (90 / SKY) + Math.min(90 / SKY - 1, Math.floor(Math.max(0, el) / SKY))];

/** Count, per building, the spots it decides: `edge` names the obstacle that blocks each spot, and only spots with a margin between lo and hi could still go either way */
export function deciders(edge, loss, k, lo, hi, bid, n = new Map()) {
  for (let i = 0; i < edge.length; i++) { const b = edge[i] < 0 ? 0 : bid[edge[i]], m = k - loss[i]; if (b && m > lo && m < hi) n.set(b, (n.get(b) || 0) + 1); }
  return n;
}
/** The fewest keys that together hold `share` of the total */
export function most(n, share) {
  const all = [...n].sort((a, b) => b[1] - a[1]), out = new Set(); let left = share * all.reduce((t, x) => t + x[1], 0);
  for (const [b, c] of all) { if (left <= 0) break; out.add(b); left -= c; } return out;
}

// ---------- fast coverage ----------
/** The same model as `coverage`, about 20 times faster, for windows of many kilometres. Every ray that leaves the station samples the
 *  ground once and serves all cells along it; blocks of 8 and 64 samples with their highest and lowest values let a scan skip what cannot matter.
 *  A cell is served by the ray that passes within a quarter of its width, which is the only approximation (tests/engine.test.mjs compares both).
 *  Writes ray `part`, `part + parts`, … into the shared arrays of `out`: {loss, best, adders, cause, edge}. */
export function sweep(g, f, st, rxHeight, stride, part, parts, out) {
  const { w, h, cell, dtm, bld, can, cb } = g, W = Math.floor(w / stride), HH = Math.floor(h / stride), a = terminal(g, st), lam = 299.79 / f, solid = f >= 50, R2 = 2 * RE, half = stride / 2;
  const far = Math.ceil(Math.max(a.x, w - a.x, a.y, h - a.y) * 2 / stride), LEN = Math.ceil(Math.hypot(w, h)) + 80, B = Math.ceil(LEN / 8) + 8, C = Math.ceil(B / 8) + 1;
  const F = n => new Float32Array(n), Hs = F(LEN), Gs = F(LEN), Ts = F(LEN), Us = F(LEN), IX = new Int32Array(LEN), sum = new Float64Array(LEN + 1);
  const h8 = F(B), h64 = F(C), n8 = new Uint8Array(B), n64 = new Uint8Array(C), t8 = F(B), t64 = F(C), l8 = F(B), l64 = F(C), u8 = F(B), u64 = F(C); // block maxima of solid tops; count, highest and lowest crown top, highest crown base
  const h0 = minHeight(f), h02 = h0 * h0, jOf = q => q > 0 ? J(Math.sqrt(q)) : J(-Math.sqrt(-q));
  let bi = -1, X = 0, sX = 0, zs = 0, k = 0, xe = 0, best = 0;
  const score = (z, j) => { const x = Math.min(j, xe - 1) - sX, L = xe - sX, c = z - zs - k * (j - sX), u = x / L; return c * Math.abs(c) / (u * (1 - u)); };
  const top = (hm, j0, j1) => { // the most any sample of j0..j1 can score
    const l0 = k * (j0 - sX), l1 = k * (j1 - sX), c = hm - zs - (l0 < l1 ? l0 : l1), L = xe - sX, u0 = (j0 - sX) / L, u1 = (j1 - sX) / L;
    if (c <= 0) return -4 * c * c; const w0 = u0 * (1 - u0), w1 = u1 * (1 - u1); return c * c / (w0 < w1 ? w0 : w1); };
  /** Strongest edge strictly between s and e; samples from `own` on count as bare ground (the receiver's own building) */
  function scan(s, e, zA, zB, own, hint) {
    sX = s; xe = e; zs = zA; const L = e - s; k = (zB - zA) / L; const lim = lam * L * cell / 2, last = Math.ceil(e) - 1, stop = Math.min(own, last - 1); best = -0.6084 * lim; bi = -1;
    if (L < 2) { best = last > s && L > 1 ? score(s + 1 >= own ? Gs[s + 1] : Hs[s + 1], s + 1) : -1e9; if (best > -1e9) bi = s + 1; return best / lim; }
    if (hint > s && hint < stop) { const q = score(Hs[hint], hint); if (q > best) { best = q; bi = hint; } }
    let j = s + 1;
    while (j < stop) {
      if (!(j & 7) && j + 8 <= stop) {
        if (!(j & 63) && j + 64 <= stop && top(h64[j >> 6], j, j + 63) <= best) { j += 64; continue; }
        if (top(h8[j >> 3], j, j + 7) <= best) { j += 8; continue; }
      }
      const q = score(Hs[j], j); if (q > best) { best = q; bi = j; } j++;
    }
    for (; j <= last; j++) { if (j >= e) break; const q = score(j >= own ? Gs[j] : Hs[j], j); if (q > best) { best = q; bi = j; } }
    return bi < 0 ? -0.61 : best / lim; // v squared, with its sign
  }
  /** Samples s..e-1 whose crown the straight line from (s, zA) to (x1, zB) passes through */
  function leaves(s, e, x1, zA, zB) {
    const m = (zB - zA) / Math.max(x1 - s, 1e-6), z = j => zA + m * (j - s); let n = 0, j = s;
    while (j < e) {
      if (!(j & 7) && j + 8 <= e) {
        const big = !(j & 63) && j + 64 <= e, len = big ? 64 : 8, i = big ? j >> 6 : j >> 3, c = (big ? n64 : n8)[i]; if (!c) { j += len; continue; }
        const p = z(j), q = z(j + len - 1), lo = p < q ? p : q, hi = p < q ? q : p; if (lo >= (big ? t64 : t8)[i]) { j += len; continue; }
        if (hi < (big ? l64 : l8)[i] && lo >= (big ? u64 : u8)[i]) { n += c; j += len; continue; }
      }
      if (Ts[j] > -1e8) { const q = z(j); if (q < Ts[j] && q >= Us[j]) n++; } j++;
    }
    return n;
  }
  const rays = 2 * far + 1; // slopes -1..1 of each quadrant
  for (let id = part; id < 4 * rays; id += parts) {
    const quad = id % 4, i0 = Math.floor(id / 4) - far, sl = i0 / far, s0 = (i0 - .5) / far, s1 = (i0 + .5) / far;
    // quadrants: 0 east, 1 west, 2 south, 3 north. `u` runs along the main axis, `v` across it
    const eastWest = quad < 2, sg = quad & 1 ? -1 : 1, U0 = eastWest ? a.x : a.y, V0 = eastWest ? a.y : a.x, nu = eastWest ? W : HH, nv = eastWest ? HH : W, nrm = Math.hypot(1, sl), du = sg / nrm, dv = sl / nrm;
    const maxU = sg > 0 ? (eastWest ? w : h) - U0 : U0; if (maxU <= 0) continue;
    // leave early when the ray never meets a cell centre
    let m = Math.ceil(maxU * nrm) + 1, own = a.indoor; m = Math.min(m, LEN - 72);
    const vEdge = eastWest ? h : w; if (sl > 0) m = Math.min(m, Math.ceil((vEdge - V0 + stride) / dv) + 1); else if (sl < 0) m = Math.min(m, Math.ceil((V0 + stride) / -dv) + 1);
    for (let j = 0; j <= m; j++) {
      let p = (U0 + du * j) | 0, q = (V0 + dv * j) | 0, c = eastWest ? p : q, r = eastWest ? q : p; if (c < 0) c = 0; else if (c >= w) c = w - 1; if (r < 0) r = 0; else if (r >= h) r = h - 1;
      const i = r * w + c, x = j * cell, gz = dtm[i] / 10 - x * x / R2, b = solid ? bld[i] / 10 : 0; IX[j] = i; if (own && !(b > 0)) own = false;
      Gs[j] = gz; Hs[j] = own ? gz : gz + b; Ts[j] = can[i] > 0 ? gz + can[i] / 10 : -1e9; Us[j] = cb ? gz + Math.abs(cb[i]) / 10 : -1e9; sum[j + 1] = sum[j] + dtm[i] / 10;
    }
    const nb = (m >> 3) + 1; for (let j = m + 1; j < nb * 8 + 64; j++) { Hs[j] = Ts[j] = -1e9; Us[j] = 0; }
    for (let i = 0; i < nb; i++) { let x = -1e9, n = 0, t = -1e9, l = 1e9, u = -1e9; for (let j = i * 8; j < i * 8 + 8; j++) { if (Hs[j] > x) x = Hs[j]; if (Ts[j] > -1e8) { n++; if (Ts[j] > t) t = Ts[j]; if (Ts[j] < l) l = Ts[j]; if (Us[j] > u) u = Us[j]; } } h8[i] = x; n8[i] = n; t8[i] = t; l8[i] = l; u8[i] = u; }
    for (let i = 0; i <= nb >> 3; i++) { let x = -1e9, n = 0, t = -1e9, l = 1e9, u = -1e9; for (let j = i * 8; j < Math.min(nb, i * 8 + 8); j++) { if (h8[j] > x) x = h8[j]; n += n8[j]; if (t8[j] > t) t = t8[j]; if (l8[j] < l) l = l8[j]; if (u8[j] > u) u = u8[j]; } h64[i] = x; n64[i] = n; t64[i] = t; l64[i] = l; u64[i] = u; }
    let hint = -1, hintT = -1, hintR = -1;
    // cells along the main axis, nearest first; across it, the centres that fall within half a ray spacing
    let cu = sg > 0 ? Math.ceil((U0 - half) / stride) : Math.floor((U0 - half) / stride); if (sg < 0 && cu * stride + half === U0) cu--; // the station's own column belongs to the eastward or southward rays
    for (; cu >= 0 && cu < nu; cu += sg) {
      const U = cu * stride + half, d = Math.abs(U - U0); let v0 = (V0 + s0 * d - half) / stride, v1 = (V0 + s1 * d - half) / stride, lo = Math.ceil(v0), hi = Math.ceil(v1) - 1; if (i0 === far) hi = Math.floor(v1);
      if (d === 0) { if (i0 !== 0 || !eastWest) continue; const q = Math.round((V0 - half) / stride); lo = hi = q; }
      if (lo < 0) lo = 0; if (hi >= nv) hi = nv - 1;
      for (let cv = lo; cv <= hi; cv++) {
        const V = cv * stride + half, dV = V - V0; if (d > 0 && (eastWest ? Math.abs(dV) > d : Math.abs(dV) >= d)) continue; // the diagonal belongs to east and west
        const c = eastWest ? cu : cv, r = eastWest ? cv : cu, bx = c * stride + half, by = r * stride + half, i = (by | 0) * w + (bx | 0), o = r * W + c;
        const nD = Math.hypot(d, dV), D = Math.max(nD * cell, 1), bulge = D * D / R2, gnd = dtm[i] / 10, bb = bld[i] / 10, bz = gnd + rxHeight, zb = bz - bulge, indoor = bb > rxHeight, x = Math.max(nD, 1e-3), last = Math.ceil(x) - 1;
        let own = 1e9; if (indoor && solid) { own = last + 1; while (own > 1 && Hs[own - 1] > Gs[own - 1]) own--; }
        let diff = 0, p = -1, bent = false, byB = false, hp = 0; X = x;
        if (last >= 1) {
          const q = scan(0, x, a.z, zb, own, hint); p = bi;
          if (p > 0 && q > -0.6084) {
            const real = p < own ? Hs[p] : Gs[p]; hp = real; byB = real > Gs[p] + .5; bent = q > 0; hint = p; let jp = jOf(q);
            if (!byB) { const u = Math.min(p / x, 1 - 1 / x), flat = -(a.agl + (rxHeight - a.agl) * u); jp = Math.max(0, jp - J(flat * Math.sqrt(2 / (lam * D * u * (1 - u))))); }
            diff = jp;
            if (bent && jp > 0) { const qt = scan(0, p, a.z, hp, own, hintT); hintT = bi; const qr = scan(p, x, hp, zb, own, hintR); hintR = bi; diff += (1 - Math.exp(-jp / 6)) * (jOf(qt) + jOf(qr) + 10 + .04 * D / 1000); }
          }
        }
        let fol = bent ? leaves(0, p, p, a.z, hp) + leaves(p, last + 1, x, hp, zb) : leaves(0, last + 1, x, a.z, zb);
        if (can[i] > 0 && bz < gnd + can[i] / 10 && bz >= (cb ? gnd + Math.abs(cb[i]) / 10 : -1e9)) fol++;
        fol = Math.min(fol * cell * x / (last + 1), D);
        const mean = (sum[last + 1] + gnd) / (last + 2) + D * D / (12 * RE), ha = Math.max(a.agl, a.z - mean), hb = Math.max(rxHeight, bz - mean), d3 = Math.hypot(D, a.z - bz), fs = fspl(f, d3);
        const pe = 40 * Math.log10(d3) - 10 * Math.log10((ha * ha + h02) * (hb * hb + h02)), ground = Math.max(0, pe - fs), veg = foliage(f, fol), entry = a.indoor || indoor ? (a.indoor + indoor) * entryLoss(f, steep(bz - a.z, D)) : 0;
        let pat = 0; if (a.ant) { const E = (bx - a.x) * cell, N = (a.y - by) * cell; pat = patternLoss(a.ant, ...toward(E, N, bent ? (hp + p * cell * D / R2 - a.z) * D / (p * cell) : bz - a.z - bulge), f); }
        const loss = fs + ground + diff + veg + entry + pat;
        out.loss[o] = loss; out.adders[o] = ground + veg + entry; out.best[o] = diff > 6 && byB ? Math.min(loss, street1411(f, d3) + veg + entry + pat) : loss;
        out.cause[o] = Math.max(diff, veg) < 6 ? 0 : veg > diff ? 3 : byB ? 1 : 2; out.edge[o] = bent ? IX[p] : -1;
      }
    }
  }
}
export const arrays = (n, B = ArrayBuffer) => ({ loss: new Float32Array(new B(n * 4)), best: new Float32Array(new B(n * 4)), adders: new Float32Array(new B(n * 4)), cause: new Uint8Array(new B(n)), edge: new Int32Array(new B(n * 4)) });
