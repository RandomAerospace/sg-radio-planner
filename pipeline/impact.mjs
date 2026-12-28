// Which buildings are worth a photo check?  node pipeline/impact.mjs [boonlay] [stations]
// Puts stations at random (half handhelds in streets, half on roofs), and counts for every building the spots it decides that could go either way.
import fs from 'node:fs'; import os from 'node:os';
import { Worker, isMainThread, workerData, parentPort } from 'node:worker_threads';
import { coverage, deciders, most } from '../app/js/engine.js'; import { preset, received, threshold, fade, grades } from '../app/js/radio.js';
const [region = 'boonlay', N = 120] = process.argv.slice(2), d = new URL(`../app/data/${region}/`, import.meta.url), rt = new URL(`../data/rt/${region}/`, import.meta.url), meta = JSON.parse(fs.readFileSync(new URL('meta.json', d)));
const load = (n, T = Int16Array) => { const b = fs.readFileSync(new URL(n + '.npy', rt)).subarray(128); return new T(b.buffer.slice(b.byteOffset, b.byteOffset + b.length)); };
const F = [145.5, 433.5, 2437];
if (!isMainThread) {
  const g = { ...meta, dtm: load('dtm'), bld: load('bld'), can: load('can'), cb: load('cb') }, bid = load('bid', Int32Array);
  for (const { s, f } of workerData) {
    const [band, mode, base, hand] = f < 200 ? ['vhf', 'fm', 'base', 'ht'] : f < 1000 ? ['uhf', 'fm', 'base', 'ht'] : ['s', 'wifi', 'ap', 'client'], kits = s.mount === 'roof' ? preset(base, band) : preset(hand, band), u = preset(hand, band);
    const k = received(kits, u, 0, mode) - threshold(u, f, mode) - fade(80), gr = grades(mode), o = coverage(g, f, s, 1.5, 10, 0, Math.floor(g.h / 10));
    parentPort.postMessage([s.id, [...deciders(o.edge, o.loss, k, gr[3].min - 10, gr[0].min + 10, bid)]]);
  }
} else {
  let seed = 7; const rnd = () => (seed = seed * 16807 % 2147483647) / 2147483647, bld = load('bld'), S = [];
  while (S.length < N) { const c = rnd() * meta.w | 0, r = rnd() * meta.h | 0, roof = S.length % 2 === 1, h = bld[r * meta.w + c]; if (roof ? h > 150 : h === 0) S.push({ id: S.length, e: meta.e0 + (c + .5) * meta.cell, n: meta.n1 - (r + .5) * meta.cell, mount: roof ? 'roof' : 'ground', height: roof ? 6 : 1.5 }); }
  const jobs = S.flatMap(s => F.map(f => ({ s, f }))), W = Math.min(10, os.cpus().length - 2), half = [new Map(), new Map()];
  await Promise.all(Array.from({ length: W }, (_, i) => new Promise((ok, no) => { const w = new Worker(new URL(import.meta.url), { workerData: jobs.filter((_, j) => j % W === i), argv: process.argv.slice(2) }); w.on('message', ([id, m]) => { const n = half[(id >> 1) % 2]; for (const [b, c] of m) n.set(b, (n.get(b) || 0) + c); }); w.on('error', no); w.on('exit', ok); })));
  const all = new Map(half[0]); for (const [b, c] of half[1]) all.set(b, (all.get(b) || 0) + c);
  const fs_ = fs.readFileSync(new URL('footprints.jsonl', rt), 'utf8').trim().split('\n').map(x => ({ properties: JSON.parse(x.split('\t')[0]) })), tot = [...all.values()].reduce((a, b) => a + b, 0), old = n => most(n, .8);
  console.log(`${N} stations, ${F.join(' / ')} MHz, ${fs_.length} buildings, ${all.size} decide at least one spot`);
  for (const s of [.5, .8, .95]) { const m = most(all, s), t = {}; for (const b of m) { const p = fs_[b - 1].properties, k = p.c ? 'checked' : p.s; t[k] = (t[k] || 0) + 1; } console.log(`${s * 100}% of the influence: ${m.size} buildings (${(m.size / fs_.length * 100).toFixed(1)}%)`, t); }
  // Does a ranking made with half the stations hold for the other half?
  const top = old(half[0]); let a = 0, b = 0; for (const [k, c] of half[1]) { b += c; if (top.has(k)) a += c; } console.log(`Ranked on one half of the stations (${top.size} buildings), it covers ${(a / b * 100).toFixed(0)}% of the influence in the other half`);
  const rank = [...all].sort((x, y) => y[1] - x[1]).map(([b, c]) => ({ b: b - 1, share: +(c / tot).toFixed(6), o: fs_[b - 1].properties.o, n: fs_[b - 1].properties.n, h: fs_[b - 1].properties.h, s: fs_[b - 1].properties.s, checked: !!fs_[b - 1].properties.c }));
  fs.writeFileSync(new URL(`impact_${region}.json`, import.meta.url), JSON.stringify(rank)); console.log(rank.slice(0, 5).map(x => `${x.n || x.o} ${x.h} m (${x.s})`).join('; '));
}
