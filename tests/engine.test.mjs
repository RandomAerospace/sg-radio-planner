// Physics and geometry checks.  node tests/engine.test.mjs
import assert from 'node:assert/strict';
import * as E from '../app/js/engine.js';
import * as A from '../app/js/antenna.js';
import * as R from '../app/js/radio.js';
const near = (a, b, tol, m) => assert.ok(Math.abs(a - b) <= tol, `${m}: ${a} vs ${b}`);
const grid = (w, h, fn = () => ({})) => { const g = { w, h, cell: 5, e0: 0, n1: h * 5, dtm: new Int16Array(w * h), bld: new Int16Array(w * h), can: new Int16Array(w * h) };
  for (let r = 0; r < h; r++) for (let c = 0; c < w; c++) { const o = fn(c, r); g.dtm[r * w + c] = (o.g || 0) * 10; g.bld[r * w + c] = (o.b || 0) * 10; g.can[r * w + c] = (o.t || 0) * 10; } return g; };
const go = (g, f, ea, eb, ha, hb, o = {}) => E.evalPath(g, f, E.terminal(g, { e: ea, n: 52, mount: o.ma || 'ground', height: ha }), E.terminal(g, { e: eb, n: 52, mount: o.mb || 'ground', height: hb }), {});
const T = {
  'SVY21 matches pyproj (EPSG:3414)'() { const [e, n] = E.toSvy(103.7060, 1.3386); near(e, REF[0], .01, 'E'); near(n, REF[1], .01, 'N'); const [lo, la] = E.toLonLat(e, n); near(lo, 103.7060, 1e-8, 'lon'); near(la, 1.3386, 1e-8, 'lat'); },
  'free space, 1 km at 145 MHz is 75.7 dB'() { near(E.fspl(145, 1000), 75.68, .02, 'fspl'); },
  'knife edge at grazing is 6 dB, P.526 value at v=1 is 13.9 dB'() { near(E.J(0), 6.0, .1, 'J0'); near(E.J(1), 13.9, .1, 'J1'); assert.equal(E.J(-1), 0); },
  'high clear path has no extra loss'() { const o = go(grid(400, 20), 433, 12, 1900, 60, 60); near(o.loss, o.fs, .01, 'loss'); assert.equal(o.cause, 0); },
  'low handhelds follow plane earth: doubling range costs 12 dB'() { const g = grid(900, 20); near(go(g, 145, 12, 4012, 1.5, 1.5).loss - go(g, 145, 12, 2012, 1.5, 1.5).loss, 12, 1.2, 'slope'); },
  'level ground adds nothing beyond plane earth'() { for (const f of [7, 145, 433, 5800]) near(go(grid(400, 20), f, 12, 1900, 1.5, 1.5).diff, 0, .2, f + ' MHz'); },
  'one wall matches the P.526 geometry'() { const g = grid(400, 20, c => ({ b: c === 200 ? 40 : 0 })), o = go(g, 433, 2.5, 1997.5, 10, 10), v = 30 * Math.sqrt(2 * 1995 / (299.79 / 433 * 1000 * 995)); near(o.v, v, .06, 'v'); assert.equal(o.blocker, 1); },
  'a hill is reported as terrain, not a building'() { assert.equal(go(grid(400, 20, c => ({ g: Math.abs(c - 200) < 30 ? 40 : 0 })), 145, 12, 1900, 5, 5).cause, 2); },
  'jungle: 500 m at 240 MHz is about 11 dB and is the reported cause'() { const o = go(grid(400, 20, c => ({ t: c >= 100 && c < 200 ? 15 : 0 })), 240, 12, 1900, 2, 2); near(o.dfol, 500, 12, 'depth'); near(o.veg, 0.48 * 240 ** .43 * 500 ** .13, .1, 'veg'); assert.equal(o.cause, 3); },
  'antenna above the canopy escapes the trees'() { assert.equal(go(grid(400, 20, () => ({ t: 15 })), 145, 12, 1900, 40, 40).veg, 0); },
  'same loss in both directions'() { let s = 7; const q = () => (s = s * 16807 % 2147483647) / 2147483647, g = grid(400, 20, () => ({ b: q() < .15 ? 30 * q() : 0, t: q() < .2 ? 12 : 0, g: 0 })); for (let c = 0; c < 2; c++) for (const r of [9]) { g.bld[r * 400 + c] = 0; } near(go(g, 433, 7, 1802, 30, 1.5).loss, go(g, 433, 1802, 7, 1.5, 30).loss, 1.5, 'reciprocal'); },
  'inside a block: own walls cost entry loss, not a knife edge'() { const o = go(grid(400, 20, c => ({ b: c < 6 ? 40 : 0 })), 433, 12, 1500, 20, 20, { ma: 'indoor' }); assert.ok(o.entry > 9 && o.diff < 6); },
  'roof antenna starts above the roof'() { assert.equal(E.terminal(grid(20, 20, () => ({ g: 10, b: 40 })), { e: 52, n: 52, mount: 'roof', height: 4 }).z, 54); },
  'S-meter: S9 is -93 dBm on VHF and -73 dBm on HF'() { assert.equal(R.sMeter(-93, 145), 'S9'); assert.equal(R.sMeter(-73, 7), 'S9'); assert.equal(R.sMeter(-73, 145), 'S9+20'); },
  'SINAD rises with margin and is 12 dB at zero'() { near(R.sinad(0), 12, 0, 's'); let p = -1; for (let m = -10; m < 30; m += .5) { assert.ok(R.sinad(m) >= p); p = R.sinad(m); } },
  'every band has modes, and every mode has a base and a portable'() { for (const b in R.BANDS) for (const m of R.BANDS[b].modes) { const k = Object.keys(R.kitsFor(m)); assert.ok(k.some(x => R.PRESETS[x].base) && k.some(x => !R.PRESETS[x].base), m); for (const x of k) { const s = R.preset(x, b), t = R.threshold(s, R.BANDS[b].f, m); assert.ok(Number.isFinite(t) && t > -135 && t < -60, `${b} ${m} ${x} ${t}`); } } },
  'Wi-Fi lowest rate needs about -90 dBm, analogue video about -85 dBm'() { near(R.threshold(R.preset('ap', 'c'), 5800, 'wifi'), -87, 4, 'wifi'); near(R.threshold(R.preset('goggles', 'c'), 5800, 'avid'), -83, 4, 'video'); },
  'video only flows from the camera'() { assert.equal(R.received(R.preset('goggles', 'c'), R.preset('drone', 'c'), 80, 'avid'), -Infinity); assert.ok(R.received(R.preset('drone', 'c'), R.preset('goggles', 'c'), 80, 'avid') > -60); },
  'skywave opens below foF2 only, and daytime absorbs more'() { assert.equal(R.skywave(14, 10, 5000, 12), Infinity); const n = R.skywave(7.1, 10, 5000, 1), d = R.skywave(7.1, 10, 5000, 13); near(n, 108, 3, 'night'); assert.ok(d - n > 6 && d - n < 20, 'absorption ' + (d - n)); },
  'HF ignores buildings, VHF does not'() { const g = grid(400, 20, c => ({ b: c === 200 ? 60 : 0 })); near(go(g, 7, 12, 1900, 2, 2).diff, 0, .1, 'HF'); assert.ok(go(g, 145, 12, 1900, 2, 2).diff > 10); },
  'a drone above a block is outdoors'() { assert.equal(E.terminal(grid(20, 20, () => ({ b: 30 })), { e: 52, n: 52, mount: 'ground', height: 50 }).indoor, false); },
  'crown loss is 1.3 dB/m at 870 MHz and falls below it'() { near(E.crownLoss(870, 5), 6.5, .01, '870'); assert.ok(E.crownLoss(435, 5) < 4 && E.crownLoss(145, 5) < 1 && E.crownLoss(145, 5) > .3); },
  'a street tree shades only its crown, and the trunk gap stays open'() {
    const g = grid(100, 100); g.trees = Float32Array.from([250, 270, 5, 6, 14]); const s = E.skyline(g, { e: 252 - 2, n: 250, mount: 'ground', height: 1.5 }); // tree 20 m south, crown 6 to 14 m
    near(E.leafAt(s, 180, Math.atan2(8.5, 20) * 57.3), 9.2, 1.6, 'through the middle'); assert.equal(E.leafAt(s, 181, 5), 0); assert.equal(E.leafAt(s, 181, 60), 0); assert.equal(E.leafAt(s, 0, 25), 0); },
  'standing under a crown, straight up crosses its full depth'() { const g = grid(100, 100); g.trees = Float32Array.from([250, 250, 5, 6, 14]); near(E.leafAt(E.skyline(g, { e: 250, n: 250, mount: 'ground', height: 1.5 }), 90, 89), 8, .1, 'up'); },
  'the grid and the exact crowns agree for a dense stand'() { const g = grid(100, 100, () => ({ t: 15 })), s = E.skyline(g, { e: 252, n: 252, mount: 'ground', height: 1.5 }); near(E.leafAt(s, 90, 45), 13.5 * Math.SQRT2, 2, '45 degrees'); near(E.leafAt(s, 90, 85), 13.5, 3, 'near overhead'); },
  'handhelds hear each other under a crown but not through a stand'() { const f = b => { const g = grid(400, 20, c => ({ t: c > 100 && c < 200 ? 15 : 0 })); g.cb = new Int16Array(8000).fill(b); return go(g, 433, 12, 1900, 1.5, 1.5).dfol; }; assert.equal(f(-50), 0); near(f(0), 495, 10, 'stand'); },
  'skyline sees a 45 degree wall to the east'() { const g = grid(100, 100, (c) => ({ b: c === 60 ? 48 : 0 })), s = E.skyline(g, { e: 252, n: 252, mount: 'ground', height: 1.5 }); near(s.hard[90], 43, 2, 'east'); assert.equal(s.hard[270], 0); },
  'each spot names the building that decides it'() { const g = grid(400, 20, c => ({ b: c === 100 ? 20 : c === 200 ? 60 : 0 })), bid = new Int32Array(8000); for (let i = 0; i < 8000; i++) if (g.bld[i]) bid[i] = i % 400 === 100 ? 1 : 2;
    const o = E.coverage(g, 433, { e: 12, n: 52, mount: 'ground', height: 5 }, 1.5, 2, 0, 10), n = E.deciders(o.edge, o.loss, 1e3, 0, 1e3, bid); assert.equal(bid[o.edge[5 * 200 + 190]], 2); assert.equal(o.edge[5 * 200 + 20], -1); assert.ok(n.get(2) > n.get(1)); },
  'the fast sweep gives the same map as path by path, every cell once'() {
    let s = 11; const q = () => (s = s * 16807 % 2147483647) / 2147483647, W = 320, H = 240, g = grid(W, H), box = (n, w, k, fn) => { while (n--) { const c0 = q() * W | 0, r0 = q() * H | 0, z = fn(); for (let r = r0; r < Math.min(H, r0 + w + q() * w); r++) for (let c = c0; c < Math.min(W, c0 + w); c++) g[k][r * W + c] = z; } };
    for (let r = 0; r < H; r++) for (let c = 0; c < W; c++) g.dtm[r * W + c] = 100 + 80 * Math.sin(c / 40) + 60 * Math.cos(r / 30); g.cb = new Int16Array(W * H); box(160, 6, 'bld', () => 100 + 700 * q()); box(60, 12, 'can', () => 80 + 120 * q()); box(60, 8, 'cb', () => -60 * q());
    const OW = W / 2, OH = H / 2, ant = { kind: 'beam', d: 12, az: 70, tilt: 0 };
    for (const [f, st] of [[145.5, { e: 803, n: 601, mount: 'roof', height: 4 }], [2437, { e: 41, n: 1177, mount: 'ground', height: 60 }], [7.1, { e: 800, n: 600, mount: 'ground', height: 8 }], [433.5, { e: 1111, n: 333, mount: 'ground', height: 1.5, ant }]]) {
      const o = E.arrays(OW * OH), c = E.coverage(g, f, st, 1.5, 2, 0, OH); for (const n in o) o[n].fill(n === 'cause' ? 99 : NaN); for (let p = 0; p < 7; p++) E.sweep(g, f, st, 1.5, 2, p, 7, o); let bias = 0, same = 0; const off = [];
      for (let i = 0; i < OW * OH; i++) { assert.ok(!Number.isNaN(o.best[i]) && o.cause[i] < 99, 'cell left out'); const d = o.best[i] - Math.min(c.loss[i], c.around[i]); bias += d; off.push(Math.abs(d)); same += o.cause[i] === c.cause[i]; }
      off.sort((a, b) => a - b); bias /= off.length; assert.ok(Math.abs(bias) < .25, `${f} MHz bias ${bias}`); assert.ok(off[off.length >> 1] < .3, `${f} MHz median ${off[off.length >> 1]}`); assert.ok(off[Math.floor(off.length * .9)] < 3, `${f} MHz 90% ${off[Math.floor(off.length * .9)]}`); assert.ok(same / off.length > .95, `${f} MHz cause ${same / off.length}`); } },
  'a known height wins over the grid'() { const t = E.terminal(grid(20, 20, () => ({ g: 10, b: 40 })), { e: 52, n: 52, mount: 'roof', height: 4, gnd: 12, bld: 50 }); assert.equal(t.z, 66); },
  'the fewest buildings that hold a share'() { assert.deepEqual([...E.most(new Map([[1, 5], [2, 80], [3, 15]]), 0.9)], [2, 3]); },
  'omni pattern: 3 dB down at the ITU half beamwidth, weak straight up, sharper with gain'() { const t3 = 107.6 * 10 ** -.6; near(t3, 27.03, .01, 'beamwidth at 6 dBi'); near(A.omniLoss(6, t3 / 2, 433), 3, .01, 'half'); near(A.omniLoss(6, 0, 433), 0, 0, 'horizon'); assert.ok(A.omniLoss(6, 90, 433) > 11 && A.omniLoss(6, 5, 433) > A.omniLoss(2.15, 5, 433)); },
  'beam pattern: 3 dB at half beamwidth, back lobe at -8 dBi, never rises off axis'() { near(A.beamLoss(12, Math.sqrt(27000 / 10 ** 1.2) / 2), 3, .01, 'half'); assert.equal(A.beamLoss(12, 180), 20); for (const d of [3, 6, 8, 12, 16, 19]) { let q = 0; for (let p = 0; p <= 180; p++) { assert.ok(A.beamLoss(d, p) >= q - .06, `${d} dBi at ${p}`); q = A.beamLoss(d, p); } } },
  'patterns are continuous and hold their total power near what the gain allows'() { for (const d of [6, 9, 12, 16]) { let s = 0; for (let p = .25; p < 180; p += .5) s += 10 ** (-A.beamLoss(d, p) / 10) * Math.sin(p * Math.PI / 180) * .5 * Math.PI / 180 / 2; const real = -10 * Math.log10(s); assert.ok(Math.abs(real - d) < 2.5, `${d} dBi beam integrates to ${real.toFixed(1)}`); } },
  'a Yagi pointed away loses its front-to-back ratio, and the budget adds up'() { const g = grid(400, 20), st = az => E.terminal(g, { e: 12, n: 52, mount: 'ground', height: 10, ant: { kind: 'beam', d: 12, az, tilt: 0 } }), b = E.terminal(g, { e: 1900, n: 52, mount: 'ground', height: 10 });
    const to = E.evalPath(g, 433, st(90), b, {}), off = E.evalPath(g, 433, st(270), b, {}), side = E.evalPath(g, 433, st(0), b, {}); near(to.pat, 0, .01, 'aimed'); near(off.loss - to.loss, 20, .05, 'behind'); assert.ok(side.pat > 13 && side.pat <= 20); near(off.loss, off.fs + off.ground + off.diff + off.veg + off.entry + off.pat, 1e-6, 'sum'); near(A.toward(1, 1, 0)[0], 45, 1e-9, 'bearing'); },
};
const REF = process.argv.slice(2).map(Number); let bad = 0;
for (const [n, f] of Object.entries(T)) try { f(); console.log('ok  ', n); } catch (e) { bad++; console.log('FAIL', n, '\n     ', e.message); }
process.exit(bad ? 1 : 0);
