// Which part of the map gets loaded.  node tests/window.test.mjs
import assert from 'node:assert/strict';
import * as W from '../app/js/window.js';
import * as R from '../app/js/radio.js';
import { toSvy } from '../app/js/engine.js';
const sg = { e0: 2000, n1: 51000, cell: 5, w: 10000, h: 6000 }, bl = { e0: 10400, n1: 40200, cell: 5, w: 1560, h: 1440 };
const at = (lon, lat, r) => { const [e, n] = toSvy(lon, lat); return { e, n, r }; }, inside = (m, w, l) => l.every(s => W.holds(m, w, s.e, s.n, 999) || s.edge);
const CHANGI = [103.9890, 1.3570], TUAS = [103.6400, 1.3000], WOODLANDS = [103.7865, 1.4370], CBD = [103.8510, 1.2830], BOONLAY = [103.7122, 1.3460];
const legal = (m, w) => { assert.ok(w.c0 % 8 === 0 && w.r0 % 8 === 0 && w.w % 4 === 0 && w.h % 4 === 0 && w.w > 0 && w.h > 0, JSON.stringify(w)); assert.ok(w.c0 >= 0 && w.r0 >= 0 && w.c0 + w.w * w.step <= m.w && w.r0 + w.h * w.step <= m.h, 'inside the region ' + JSON.stringify(w)); assert.ok(w.step === 1 ? w.w <= 3200 && w.h <= 3200 : w.w <= 5000 && w.h <= 3000, 'limits'); };
const T = {
  'range: Wi-Fi a few km, street handhelds under 16 km, a roof base far past it'() { const k = (a, b, band, mode, h) => { const f = R.BANDS[band].f, A = R.preset(a, band), B = R.preset(b, band); return W.reach(Math.min(R.received(A, B, 0, mode) - R.threshold(B, f, mode), R.received(B, A, 0, mode) - R.threshold(A, f, mode)) + 5, f, h, 1.5) / 1000; };
    const wifi = k('ap', 'client', 's', 'wifi', 10), ht = k('ht', 'ht', 'vhf', 'fm', 1.5), roof = k('base', 'ht', 'vhf', 'fm', 80); assert.ok(wifi > .8 && wifi < 4, wifi); assert.ok(ht > 4 && ht < 16, ht); assert.ok(roof > 16, roof); assert.equal(W.reach(-50, 145, 2, 2), 0); },
  'short range gives a small window, long range the full 16 km at 5 m'() { const a = W.plan(sg, [at(...BOONLAY, 2700)]), b = W.plan(sg, [at(...BOONLAY, 5e4)]); legal(sg, a); legal(sg, b); assert.equal(a.step, 1); assert.ok(a.w * 5 >= 5400 && a.w * 5 <= 5480, a.w); assert.deepEqual([b.w, b.h, b.step], [3200, 3200, 1]); },
  'stations further apart than 16 km switch to 10 m cells and all stay inside'() { const l = [at(...TUAS, 2e4), at(...CHANGI, 2e4)], w = W.plan(sg, l); legal(sg, w); assert.equal(w.step, 2); assert.ok(inside(sg, w, l)); assert.ok(l[1].e - l[0].e > 38000); },
  'short range over a long link: only the strip that holds it'() { const w = W.plan(sg, [at(...TUAS, 2000), at(...CHANGI, 2000)]); legal(sg, w); assert.ok(w.h * 10 < 14000, w.h); },
  'whole island is every cell at 10 m; the pilot area stays at 5 m'() { const w = W.whole(sg); legal(sg, w); assert.deepEqual(w, { c0: 0, r0: 0, w: 5000, h: 3000, step: 2 }); const p = W.plan(bl, [at(...BOONLAY, 5e4)]); legal(bl, p); assert.deepEqual(p, { c0: 0, r0: 0, w: 1560, h: 1440, step: 1 }); assert.deepEqual(W.whole(bl), p); },
  'a window that still serves is kept'() { const s = [at(...CBD, 5e4)], w = W.plan(sg, s); const near = [{ ...s[0], e: s[0].e + 1500 }]; assert.equal(W.plan(sg, near, 'auto', w), w); const far = [at(...WOODLANDS, 5e4)]; assert.notDeepEqual(W.plan(sg, far, 'auto', w), w); assert.equal(W.plan(sg, [at(...CBD, 900)], 'auto', w).w < 1000, true, 'a much smaller need gets a smaller window'); },
  'after the whole island, automatic goes back to 5 m cells'() { assert.equal(W.plan(sg, [at(...CBD, 5e4)], 'auto', W.whole(sg)).step, 1); },
  'any stations: legal, and every station inside with ground around it'() { let q = 5; const rnd = () => (q = q * 16807 % 2147483647) / 2147483647; let cur = null;
    for (let i = 0; i < 4000; i++) { const l = Array.from({ length: Math.floor(rnd() * 8) }, () => { const near = rnd() < .5; return { e: 2000 + 50000 * (near ? .4 + rnd() * .1 : rnd()), n: 21000 + 30000 * (near ? .4 + rnd() * .1 : rnd()), r: 5e4 * rnd() ** 3 }; }), w = W.plan(sg, l, 'auto', cur); legal(sg, w);
      for (const s of l) { assert.ok(W.holds(sg, w, s.e, s.n), 'station inside'); const b = W.box(sg, w); for (const [d, end] of [[s.e - b[0], b[0] <= 2000], [b[2] - s.e, b[2] >= 52000], [s.n - b[1], b[1] <= 21000], [b[3] - s.n, b[3] >= 51000]]) assert.ok(d >= 959 || end, `${d} m of ground`); } cur = w; } },
  'no stations still loads a small piece of map'() { legal(sg, W.plan(sg, [])); },
  'the size is told in plain words'() { assert.equal(W.says(sg, W.whole(sg)), '50 by 30 km, in 10 m squares'); },
};
for (const [n, f] of Object.entries(T)) { try { f(); console.log('ok  ', n); } catch (e) { console.log('FAIL', n, e.message); process.exitCode = 1; } }
