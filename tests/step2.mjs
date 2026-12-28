// Which way of merging four 5 m cells into one keeps path loss closest to the full map?  uv run python tests/step2_grids.py <folder>; node tests/step2.mjs <folder>
import fs from 'node:fs'; import { Worker, isMainThread, workerData, parentPort } from 'node:worker_threads'; import { coverage } from '../app/js/engine.js';
const dir = process.argv[2], rt = new URL('../data/rt/boonlay/', import.meta.url), m = JSON.parse(fs.readFileSync(new URL('../app/data/boonlay/meta.json', import.meta.url))), L = ['dtm', 'bld', 'can', 'cb'];
const i16 = b => new Int16Array(b.buffer.slice(b.byteOffset, b.byteOffset + b.length)), fine = { ...m }; for (const n of L) fine[n] = i16(fs.readFileSync(new URL(n + '.npy', rt)).subarray(128));
const SKIP = 3; // every third 20 m spot each way
if (!isMainThread) {
  const g = { ...m, cell: 10, w: m.w / 2, h: m.h / 2 }, load = r => { for (const n of L) g[n] = i16(fs.readFileSync(`${dir}/${r}.${n}`)); }, res = [];
  for (const { s, f } of workerData.jobs) {
    const rows = Math.floor(m.h / 2 / 2), W2 = m.w / 2, R = []; for (let r = 0; r < rows; r += SKIP) R.push(r);
    const a = R.map(r => coverage(fine, f, s, 1.5, 2, 2 * r, 2 * r + 2).loss);
    for (const rule of workerData.rules) { load(rule); const e = [];
      R.forEach((r, k) => { const b = coverage(g, f, s, 1.5, 2, r, r + 1).loss; for (let c = 0; c < W2 / 2; c += SKIP) { const q = [a[k][2 * c], a[k][2 * c + 1], a[k][W2 + 2 * c], a[k][W2 + 2 * c + 1]].sort((x, y) => x - y); e.push(b[c] - (q[1] + q[2]) / 2); } });
      const u = e.map(Math.abs).sort((x, y) => x - y); res.push([rule, f, s.mount, e.reduce((x, y) => x + y) / e.length, u.reduce((x, y) => x + y) / e.length, u[Math.floor(.9 * u.length)], e.filter(x => Math.abs(x) > 10).length / e.length]); } }
  parentPort.postMessage(res);
} else {
  let seed = 11; const rnd = () => (seed = seed * 16807 % 2147483647) / 2147483647, S = [];
  while (S.length < 16) { const c = rnd() * m.w | 0, r = rnd() * m.h | 0, roof = S.length % 2 === 1, h = fine.bld[r * m.w + c]; if (roof ? h > 200 : h === 0 && fine.can[r * m.w + c] === 0) S.push({ e: m.e0 + (c + .5) * 5, n: m.n1 - (r + .5) * 5, mount: roof ? 'roof' : 'ground', height: roof ? 6 : 1.5 }); }
  const jobs = S.flatMap(s => [145.5, 433.5].map(f => ({ s, f }))), rules = [...new Set(fs.readdirSync(dir).map(x => x.split('.')[0]))], W = 6, all = [];
  await Promise.all(Array.from({ length: W }, (_, i) => new Promise((ok, no) => { const w = new Worker(new URL(import.meta.url), { argv: [dir], workerData: { rules, jobs: jobs.filter((_, j) => j % W === i) } }); w.on('message', x => all.push(...x)); w.on('error', no); w.on('exit', ok); })));
  const mean = (x, k) => x.reduce((p, q) => p + q[k], 0) / x.length, out = rules.map(r => { const x = all.filter(q => q[0] === r), at = (f, t) => { const y = x.filter(q => q[1] === f && q[2] === t); return `${mean(y, 3).toFixed(1)}/${mean(y, 4).toFixed(1)}`; }; return [r, mean(x, 3), mean(x, 4), mean(x, 5), mean(x, 6), at(145.5, 'ground'), at(433.5, 'ground'), at(145.5, 'roof'), at(433.5, 'roof')]; }).sort((a, b) => a[2] - b[2]);
  console.log('rule (built, wooded cells of 4, height) | bias dB | mean miss dB | 90% miss | over 10 dB | bias/miss 145 ground, 433 ground, 145 roof, 433 roof'); for (const o of out) console.log(o.map((x, i) => i === 0 ? x : i === 4 ? (x * 100).toFixed(1) + '%' : typeof x === 'number' ? x.toFixed(2) : x).join(' | '));
}
