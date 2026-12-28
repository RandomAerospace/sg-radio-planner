// Path-profile side of the ray checks: loss and adders per map cell.  node tests/stations.mjs <band> <out file> [job]
// job, JSON: {region, win: {c0, r0, w, h, step}, rows: use every so many rows, stations: [{id, e, n, mount, kit: base | hand}]}. Without it: the three starting stations on the whole pilot.
import fs from 'node:fs';
import { coverage, terminal, toSvy } from '../app/js/engine.js'; import { BANDS, preset, received, threshold, fade } from '../app/js/radio.js';
const [band, out, text] = process.argv.slice(2), job = text ? JSON.parse(text) : {}, region = job.region ?? 'boonlay', json = f => JSON.parse(fs.readFileSync(new URL(f, import.meta.url)));
const { svy21: [e0, n0, e1, n1], cell } = json('../pipeline/regions.json')[region], W = (e1 - e0) / cell, win = job.win ?? { c0: 0, r0: 0, w: W, h: (n1 - n0) / cell, step: 1 }, k = win.step;
const g = { e0: e0 + win.c0 * cell, n1: n1 - win.r0 * cell, cell: cell * k, w: win.w, h: win.h };
for (const n of ['dtm', 'bld', 'can', 'cb']) {
  const fd = fs.openSync(new URL(`../data/rt/${region}/${n}${k === 1 ? '' : 10}.npy`, import.meta.url)), head = Buffer.alloc(10); fs.readSync(fd, head, 0, 10, 0); const at = 10 + head.readUInt16LE(8); g[n] = new Int16Array(g.w * g.h);
  for (let r = 0; r < g.h; r++) fs.readSync(fd, g[n], r * g.w * 2, g.w * 2, at + ((win.r0 / k + r) * (W / k) + win.c0 / k) * 2);
  fs.closeSync(fd);
}
const { f, modes: [mode] } = BANDS[band], voice = !['s', 'c'].includes(band), kits = { base: voice ? 'base' : 'ap', hand: voice ? 'ht' : 'client' }, u = preset(kits.hand, band), rx = u.height, head = [], parts = [], rows = job.rows ?? 1;
const start = [['A', 103.71221, 1.34598, 'roof', 'base'], ['B', 103.6945, 1.3548, 'ground', 'hand'], ['C', 103.7005, 1.3432, 'ground', 'hand']].map(([id, lon, lat, mount, kit]) => { const [e, n] = toSvy(lon, lat); return { id, e, n, mount, kit }; });
for (const { id, kit, ...at } of job.stations ?? start) {
  const s = { ...preset(kits[kit], band), ...at }, t = terminal(g, s), H = g.h / 2, c = rows === 1 ? [coverage(g, f, s, rx, 2, 0, H)] : Array.from({ length: Math.ceil(H / rows) }, (_, i) => coverage(g, f, s, rx, 2, i * rows, i * rows + 1));
  head.push({ id, f, rx, tx: { e: s.e, n: s.n, z: t.z }, k: Math.min(received(s, u, 0, mode) - threshold(u, f, mode), received(u, s, 0, mode) - threshold(s, f, mode)) - fade(80) }); for (const key of ['loss', 'adders']) parts.push(...c.map(x => x[key]));
}
fs.writeFileSync(out, Buffer.concat(parts.map(p => Buffer.from(p.buffer)))); console.log(JSON.stringify(head));
