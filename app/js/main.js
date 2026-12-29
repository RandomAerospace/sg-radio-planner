import { toSvy, toLonLat, cellAt, inside, terminal, evalPath, profile, foliage, entryLoss, crownLoss, SKY, deciders, most, arrays } from './engine.js';
import { plan, reach, box, whole, sameWin, says, query } from './window.js';
import { BANDS, MODES, PRESETS, COLORS, ALPHA, bandOf, preset, kitsFor, swapKit, threshold, received, canSend, sinad, PHY, noise, noiseBand, withInterference, needed, grade, grades, sMeter, fade, skywave } from './radio.js';
import { patternLoss, beamLoss, toward } from './antenna.js';
import * as phy from './phy.js';
import { predict, heard, sendOn } from './passes.js';
import * as audio from './audio.js';

const $ = s => document.querySelector(s), PILOT = 'boonlay', params = new URLSearchParams(location.search);
const asked = params.get('region'), offline = params.get('offline') === '1';
async function metadata(region) {
  try {
    const r = await fetch('data/' + region + '/meta.json');
    if (r.ok) { const m = await r.json(); if (m.id === region && m.tiles) return m; }
  } catch { /* The other region may still be available. */ }
}
const [island, pilot] = await Promise.all(['singapore', PILOT].map(metadata));
const meta = asked === PILOT ? pilot ?? island : island ?? pilot, both = island && pilot;
if (!meta) {
  $('#engine').textContent = 'No map data available. Check the planner server and reload.';
  throw new Error('No map metadata available');
}
const REGION = meta.id;
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const CAUSES = [null, { name: 'Buildings', color: '#5b9bea' }, { name: 'Hills', color: '#e0b04a' }, { name: 'Trees', color: '#3fae78' }];
const DIRS = { both: 'Both ways', out: 'Sends', in: 'Receives' }, STRIDE = 2;

// ---------- state ----------
const KEY = 'radio-planner-2:' + REGION;
const fresh = () => ({
  band: 'vhf', f: 145.5, mode: 'fm', conf: 80, dir: 'both', unit: 'ht', uh: 1.5, fof2: null, phy: PHY, scope: 'net', show: 'signal', tilt: '3d', base: 'street', area: 'auto',
  layers: { buildings: true, forest: true, boundary: false }, sel: 'A', pair: ['A', 'B'],
  stations: [
    { id: 'A', name: 'Boon Lay base', lon: 103.71221, lat: 1.34598, mount: 'roof', ...preset('base', 'vhf') },
    { id: 'B', name: 'Eco-Garden team', lon: 103.6945, lat: 1.3548, mount: 'ground', ...preset('ht', 'vhf') },
    { id: 'C', name: 'Jurong West handheld', lon: 103.7005, lat: 1.3432, mount: 'ground', ...preset('ht', 'vhf') },
  ],
});
// The island starts with the stations of the pilot: the coordinates are the same
let S = fresh();
try {
  const saved = localStorage.getItem(KEY);
  const inherited = saved === null && REGION === 'singapore';
  const state = JSON.parse(inherited ? localStorage.getItem('radio-planner-2:' + PILOT) : saved);
  if (state && Array.isArray(state.stations)) {
    if (inherited) delete state.view; // Show the island on first use, then remember each region's camera.
    Object.assign(S, state);
  }
} catch { /* Use the example network when storage is unavailable. */ }
// S is what the map shows. D is the draft being edited; it becomes S only when you press Apply.
const SIM = ['band', 'f', 'mode', 'conf', 'dir', 'unit', 'uh', 'fof2', 'phy', 'area', 'stations'], clone = o => JSON.parse(JSON.stringify(o));
const simOf = o => clone(Object.fromEntries(SIM.map(k => [k, o[k]])));
S.phy = { ...PHY, ...S.phy }; let D = simOf(S);
const kept = S.view; // where the map was left last time
const save = () => {
  try { localStorage.setItem(KEY, JSON.stringify(S)); }
  catch { $('#region').textContent = meta.title + ' (changes cannot be saved)'; }
};
const byId = (id, o = S) => o.stations.find(s => s.id === id), sel = () => byId(S.sel) || S.stations[0];

function syncSelection() {
  if (!byId(S.sel)) S.sel = S.stations[0]?.id;
  if (S.pair.length !== Math.min(2, S.stations.length) || !S.pair.every(id => byId(id))) S.pair = S.stations.slice(0, 2).map(s => s.id);
}
syncSelection();

// ---------- data ----------
const SAB = self.crossOriginIsolated ? SharedArrayBuffer : ArrayBuffer, CELL = meta.cell; // shared with the workers without copying
// The window: the part of the map that is loaded and worked on (docs/ISLAND.md). Everything below that says grid, bid, trees, cover or links belongs to it.
let win = null, grid = null, bid = null, trees = new Float32Array(0), OW = 2, OH = 2, cover = new Map(), quickly = new Map(), links = new Map(), field = null, trouble = '';
const skies = new Map(), blocks = new Map(), BLOCK = 40, blockOf = v => Math.floor(v / BLOCK); // small pieces of 200 m, read for a station outside the window
/** Read one rectangle of the map from the server, straight into shared memory */
async function readGrid(w, { signal, tell } = {}) {
  const n = w.w * w.h, q = query(REGION, w); let got = 0;
  const get = async (u, left = 2) => { const r = await fetch(u, { signal }).catch(e => { if (e.name === 'AbortError' || !left) throw e; }); if (r?.ok) return r; if (!left) throw new Error(`the server answered ${r.status}`); await new Promise(ok => setTimeout(ok, 1500)); return get(u, left - 1); };
  const layer = async (name, T) => {
    const size = n * T.BYTES_PER_ELEMENT, u = new Uint8Array(new SAB(size)), rd = (await get(`api/grid/${name}?${q}`)).body.getReader(); let at = 0;
    for (;;) { const { done, value } = await rd.read(); if (done) break; if (at + value.length > size) throw new Error('too much map data'); u.set(value, at); at += value.length; got += value.length; tell?.(got / (n * 12)); }
    if (at !== size) throw new Error('part of the map is missing'); return new T(u.buffer);
  };
  const [dtm, bld, can, cb, bid, trees] = await Promise.all([...['dtm', 'bld', 'can', 'cb'].map(k => layer(k, Int16Array)), layer('bid', Int32Array), get(`api/trees?${q}`).then(r => r.arrayBuffer()).then(b => new Float32Array(b))]);
  const [e0, , , n1] = box(meta, w); return { w: w.w, h: w.h, cell: CELL * w.step, e0, n1, dtm, bld, can, cb, bid, trees };
}
$('#region').textContent = meta.title + (offline ? ' (offline)' : '');
const onMap = s => { const [e, n] = toSvy(s.lon, s.lat), [c, r] = cellAt(meta, e, n); return inside(meta, c, r); }, here = s => !!grid && inside(grid, ...cellAt(grid, ...toSvy(s.lon, s.lat)));
/** Ground, building and tree height in metres on one 5 m cell anywhere on the map, once `look` has read it. Stations always use this, so their height is the same in every window. */
function at(e, n) {
  const [c, r] = cellAt(meta, e, n), b = blocks.get(blockOf(c) + ',' + blockOf(r)); if (b) { const i = r % BLOCK * BLOCK + c % BLOCK; return { g: b[0][i] / 10, b: b[1][i] / 10, t: b[2][i] / 10 }; }
  if (win?.step !== 1) return null; const x = c - win.c0, y = r - win.r0; if (!inside(grid, x, y)) return null; const i = y * grid.w + x; return { g: grid.dtm[i] / 10, b: grid.bld[i] / 10, t: grid.can[i] / 10 };
}
const pendingBlocks = new Map();
const look = list => Promise.all(list.map(async s => {
  const [e, n] = toSvy(s.lon, s.lat); if (!onMap(s)) return;
  // Keep a fine sample even when the current 5 m window covers this site. It may be replaced by a 10 m window.
  const [c, r] = cellAt(meta, e, n).map(blockOf), key = c + ',' + r;
  if (blocks.has(key)) return;
  if (!pendingBlocks.has(key)) {
    const q = query(REGION, { c0: c * BLOCK, r0: r * BLOCK, w: BLOCK, h: BLOCK, step: 1 });
    pendingBlocks.set(key, Promise.all(['dtm', 'bld', 'can'].map(async k => {
      const x = await fetch('api/grid/' + k + '?' + q);
      if (!x.ok) throw new Error('the server answered ' + x.status);
      const values = new Int16Array(await x.arrayBuffer());
      if (values.length !== BLOCK * BLOCK) throw new Error('incomplete station heights');
      return values;
    })).then(data => blocks.set(key, data)).finally(() => pendingBlocks.delete(key)));
  }
  await pendingBlocks.get(key);
}));

const heading = (a, b) => { const [e, n] = toSvy(a.lon, a.lat), [x, y] = toSvy(b.lon, b.lat); return toward(x - e, y - n, 0)[0]; };
const isBeam = s => (s.pat ?? PRESETS[s.kit].ant) === 'beam';
/** The antenna as the engines need it: shape, directivity and where it points. A lossy handheld whip still has a dipole's shape. HF keeps its own two gains. */
function antOf(s, o = S) {
  if (o.f < 30) return null; if (!isBeam(s)) return { kind: 'omni', d: Math.max(2.15, s.gain), az: 0, tilt: 0 };
  const t = s.aim !== s.id && byId(s.aim, o); return { kind: 'beam', d: Math.max(3, s.gain), az: Math.round((t ? heading(s, t) : s.az ?? 0) * 10) / 10, tilt: s.tilt ?? 0 };
}
const place = s => { const [e, n] = toSvy(s.lon, s.lat), q = at(e, n); return { ...s, e, n, gnd: q?.g, bld: q?.b, ant: antOf(s) }; };
const term = s => { const p = place(s); return { ...p, ...terminal(grid, p) }; };
const groundAt = (e, n) => { if (!grid) return 0; const [c, r] = cellAt(grid, e, n); return inside(grid, c, r) ? grid.dtm[r * grid.w + c] / 10 : 0; };
function siteText(s) {
  const q = at(...toSvy(s.lon, s.lat)); if (!q) return 'Reading the map'; const h = q.b, t = q.t;
  if (s.mount === 'roof') return `Rooftop, antenna ${Math.round(h + s.height)} m above ground`;
  if (s.mount === 'indoor') return `Inside, floor ${Math.max(1, Math.round((s.height - 1.5) / 2.8) + 1)}`;
  if (s.height > Math.max(12, t)) return `In the air, ${Math.round(s.height)} m up`;
  return t > 0 ? `Under ${Math.round(t)} m trees` : 'Street level';
}

// ---------- worker pool ----------
const N = SAB === ArrayBuffer ? 1 : Math.max(2, Math.min(12, (navigator.hardwareConcurrency || 4) - 2)), jobs = new Map(), queue = []; let jobId = 0;
const pool = Array.from({ length: N }, () => {
  const w = new Worker('js/worker.js', { type: 'module' }); w.idle = true;
  w.onmessage = ({ data }) => { w.idle = true; jobs.get(data.id)?.(data); jobs.delete(data.id); pump(); };
  return w;
});
function discardSweeps(all) {
  for (let i = queue.length; i--;) {
    const job = queue[i];
    if (job.kind !== 'cover' || !(all || job.late)) continue;
    queue.splice(i, 1);
    jobs.get(job.id)?.();
    jobs.delete(job.id);
  }
}
function pump() { for (const w of pool) if (w.idle && queue.length) { w.idle = false; w.postMessage(queue.shift()); } }
const run = m => new Promise(ok => { m.id = ++jobId; jobs.set(m.id, ok); queue.push(m); pump(); });

// ---------- coverage: instant profile estimate, then rays from the GPU ----------
let rt = { state: 'loading', detail: '' }, busy = true, iono = {};
const spot = s => [s.lon.toFixed(6), s.lat.toFixed(6), s.mount, s.height, S.f].join();
const unitHeight = () => S.uh;
const wantsRays = () => S.f >= 100 && rt.state !== 'unavailable';
const hourSG = () => new Date(Date.now() + 288e5).getUTCHours();
const fof2 = (o = S) => o.fof2 ?? iono.fof2 ?? (hourSG() >= 7 && hourSG() < 20 ? 11 : 6);
/** Skywave loss as seen by the horizon gains used everywhere else */
const sky2 = (a, b, d) => { const l = skywave(S.f, fof2(), d, hourSG()); return l - ((a.up ?? a.gain) - a.gain) - ((b.up ?? b.gain) - b.gain); };
const covKey = s => spot(s) + '|' + unitHeight() + '|' + Object.values(antOf(s) || {});
const xyz = t => ({ e: t.e, n: t.n, z: t.z });

const ROUGH = 1.5e6; let made = 0, due = 0; // spots from which a map is worked out in two steps; pieces of path-model work, for the spinner
/** The path model for one station over the whole window, spread over all workers. `late` work gives way when something new is applied. */
async function sweepAll(s, c, stride, late) {
  const { e, n, gnd, bld, ant } = place(s), C = cover, out = { loss: c.loss, best: c.best, adders: c.adders, cause: c.cause, edge: c.edge }, parts = SAB === ArrayBuffer ? 1 : N * 3 | 1; if (!late) due += parts;
  await Promise.all(Array.from({ length: parts }, (_, part) => run({ kind: 'cover', late, st: { e, n, gnd, bld, mount: s.mount, height: s.height, ant }, f: S.f, rx: unitHeight(), stride, part, parts, out }).then(result => { if (result?.out) Object.assign(c, result.out); if (late) return; made++; if (busy && C === cover) spin(`Working out coverage, ${Math.floor(100 * made / due)}%`, true); if (made === due) made = due = 0; })));
}
function quick(s) {
  const k = covKey(s), C = cover, Q = quickly; if (C.has(k)) return C.get(k);
  if (Q.has(k)) return Q.get(k);
  const p = (async () => {
    // Over a large window every fourth spot comes first; `sharpen` works out the rest while the map is already on screen
    const rough = OW * OH > ROUGH, c = { ...arrays(OW * OH, SAB), rays: false, passes: 0, rough };
    if (!rough) await sweepAll(s, c, STRIDE); else {
      const w = OW / 2, few = arrays(w * OH / 2, SAB), all = OW, high = OH; await sweepAll(s, few, STRIDE * 2);
      for (const key in few) { const a = few[key], b = c[key]; for (let r = 0; r < high; r += 2) { const o = r * all, q = r / 2 * w; for (let x = 0; x < w; x++) b[o + 2 * x] = b[o + 2 * x + 1] = a[q + x]; b.copyWithin(o + all, o, o + all); } }
    }
    if (C !== cover) return c;
    C.set(k, c); Q.delete(k); const most = Math.max(8, Math.min(24, Math.floor(6e8 / (c.loss.length * 21)))); if (C.size > most) C.delete(C.keys().next().value); // up to about 600 MB
    return c;
  })();
  Q.set(k, p); return p;
}
const post = async (url, body) => { const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }); if (!r.ok) throw new Error((await r.json()).error); return r; };
// ---------- level of detail ----------
/** Buildings that hold most of the undecided spots: the ones where a wrong height would change the map */
let key = new Set(); const checked = new Set(); let asking;
const readChecked = () => asking ??= fetch(`data/${REGION}/buildings.json`).then(r => r.json()).then(j => { j.c.forEach((c, i) => c && checked.add(i + 1)); legend(); }).catch(() => { asking = null; });
function deciding() {
  const n = new Map(), gr = grades(S.mode);
  for (const s of S.stations) { const c = cover.get(covKey(s)); if (c) deciders(c.edge, c.best, K(s), gr[3].min - 10, gr[0].min + 10, bid, n); }
  const now = most(n, 0.8), mark = (b, on) => map.setFeatureState({ source: 'tiles', sourceLayer: 'buildings', id: b - 1 }, { key: on });
  for (const b of key) if (!now.has(b)) mark(b, false); for (const b of now) if (!key.has(b)) mark(b, true);
  key = now; if (S.lod) legend();
}
const RAYS = [5e7, 8e8]; // a quick pass to look at, then a dense one. Repeating the quick pass gains nothing: it launches the same rays again (tests/rays.py)
/** Best of the path model and the traced rays `g`, which come without ground, trees and entry loss */
function mixRays(c, g) {
  // Once the full sweep is available, preserve its street estimate as the fallback.
  // Reuse the ray buffer for the mixed result. Rough sweeps still need the raw rays.
  if (!c.rough) {
    c.pathBest ??= c.best;
    c.best = g;
  }
  for (let i = 0; i < g.length; i++) c.best[i] = Math.min(c.loss[i], g[i] + c.adders[i]);
}
function invalidateRays(c) {
  c.revision = (c.revision ?? 0) + 1;
  if (c.pathBest) c.best = c.pathBest;
  else if (c.rays) c.best.set(c.loss); // temporary until the full sweep supplies street estimates
  c.pathBest = c.raw = null;
  c.rays = false;
  c.passes = 0;
}
async function trace(s, c) {
  const pass = c.passes, revision = c.revision;
  const g = new Float32Array(await (await post('api/rt/coverage', { region: REGION, win, f: S.f, rx: unitHeight(), tx: { ...xyz(term(s)), ant: antOf(s) ?? undefined }, rays: RAYS[pass] })).arrayBuffer());
  if (g.length !== c.loss.length) throw new Error('the ray tracer answered for another area');
  if (c.revision !== revision || c.passes !== pass) return; // Apply invalidated the request or another pass finished first
  mixRays(c, g); c.raw = c.rough ? g : null; c.passes = pass + 1; c.rays = true; // `sharpen` needs the bare rays once more when the full path model arrives
}
let sharpening = '', dense = null, touched = 0; // station waiting or in work, the running dense pass, last time the user did something
const IDLE = 2000; // ms without input before a dense pass may start: once started it cannot be stopped, and Apply would have to wait for it
for (const e of ['pointerdown', 'keydown', 'input', 'wheel']) addEventListener(e, () => { touched = performance.now(); }, { capture: true, passive: true });
/** The quick pass is on screen; replace it with the dense one, station by station, while the user is only looking */
async function sharpen(list, old) {
  const wait = () => new Promise(ok => setTimeout(ok, 500));
  let failed = false; // no more dense passes, but every station still gets its full path model
  for (const s of list) for (let c; (c = cover.get(covKey(s))) && (c.rough || !failed && c.rays && c.passes < RAYS.length);) {
    if (c.rough) {
      sharpening = s.id; status();
      const full = arrays(c.loss.length, SAB);
      await sweepAll(s, full, STRIDE, true);
      if (old()) return;
      Object.assign(c, full);
      c.rough = false;
      if (c.rays) mixRays(c, c.raw);
      c.raw = null;
      paint();
      continue;
    }
    sharpening = s.id; status(); do { await wait(); if (old()) return; } while (document.hidden || diffs().length || performance.now() - touched < IDLE);
    try { dense = trace(s, c); await dense; } catch (e) { failed = true; console.warn('Kept the quick pass:', e.message); } finally { dense = null; }
    if (old()) return; if (!failed) paint();
  }
  if (!old()) { sharpening = ''; deciding(); status(); }
}

let gen = 0;
/** Best-case range of a station with the settings in use, 6 dB of luck included */
function range(s) {
  if (S.f < 30) return 2e5; const q = at(...toSvy(s.lon, s.lat)) ?? { g: 0, b: 0 }, agl = s.height + (s.mount === 'roof' ? q.b : 0);
  return reach(K(s) + 6 - grades(S.mode)[3].min, S.f, Math.max(agl, q.g + agl - 15), S.uh); // 15 m: ordinary ground level here
}
let past = false, loading; // does a station reach past the window
/** Make sure the window holds every station and suits the band. Loads new map data only when the present window no longer serves. */
async function fitWindow(old) {
  loading?.abort(); const blind = S.stations.some(s => !at(...toSvy(s.lon, s.lat))); await look(S.stations); if (old()) return; if (blind) panel();
  const list = S.stations.map(s => { const [e, n] = toSvy(s.lon, s.lat); return { e, n, r: range(s) }; }), want = plan(meta, list, S.area, S.area === 'auto' ? win : null);
  if (!sameWin(want, win)) {
    busy = true; spin('Loading the map'); drawLinks(); loading = new AbortController(); const g = await readGrid(want, { signal: loading.signal, tell: x => { if (!old()) spin(`Loading the map, ${Math.floor(x * 100)}%`, true); } }); if (old()) return;
    win = want; grid = g; bid = g.bid; trees = g.trees; OW = g.w / STRIDE; OH = g.h / STRIDE; cover = new Map(); quickly = new Map(); links = new Map(); field = null; discardSweeps(true);
    const { bid: _, ...shared } = g; for (const w of pool) w.postMessage({ grid: shared });
    canvas.width = OW; canvas.height = OH; upload(); map.getSource('area').setData(outline()); drawTrees();
  }
  const b = box(meta, win), M = box(meta, whole(meta)); past = win.step === 1 && list.some(s => [[s.e - b[0], b[0] > M[0]], [s.n - b[1], b[1] > M[1]], [b[2] - s.e, b[2] < M[2]], [b[3] - s.n, b[3] < M[3]]].some(([d, more]) => more && s.r > d));
  areaPanel();
}
const ring = b => [[b[0], b[3]], [b[2], b[3]], [b[2], b[1]], [b[0], b[1]]].map(p => toLonLat(...p)), corners = () => win ? ring(box(meta, win)) : meta.corners;
/** The window's edge, and everything outside it as a shape to dim */
const outline = () => { if (!win) return { type: 'FeatureCollection', features: [] }; const c = corners(), hole = [...c, c[0]], far = [[102, 0], [106, 0], [106, 3], [102, 3], [102, 0]];
  return { type: 'FeatureCollection', features: [{ type: 'Feature', properties: { k: 'out' }, geometry: { type: 'Polygon', coordinates: [far, hole] } }, { type: 'Feature', properties: { k: 'edge' }, geometry: { type: 'LineString', coordinates: hole } }] }; };
let shown, drawn = 0; // the picture on the map, as an object URL
const upload = () => { const my = ++drawn, c = corners(); canvas.toBlob(b => { if (my !== drawn) return; const url = URL.createObjectURL(b); map.getSource('cover').updateImage({ url, coordinates: c }); if (shown) setTimeout(URL.revokeObjectURL, 5000, shown); shown = url; }); };

/** Work out every map and link first, behind a spinner, then show them together */
async function compute() {
  discardSweeps(false);
  const my = ++gen, list = (S.scope === 'net' ? S.stations : [sel()]).filter(Boolean), old = () => my !== gen;
  try { await fitWindow(old); if (old()) return; trouble = ''; } catch (e) { if (old() || e.name === 'AbortError') return; trouble = `The map did not load: ${e.message}`; busy = false; spin(''); if (!win || !S.stations.every(here)) { field = null; canvas.width = OW; upload(); drawLinks(); return; } }
  const todo = () => list.filter(s => !cover.has(covKey(s)) || wantsRays() && !cover.get(covKey(s)).rays);
  const linksLeft = () => wantsRays() ? pairs().filter(([a, b]) => !links.has(linkKey(a, b))) : [];
  if (list.length && (todo().length || linksLeft().length)) {
    busy = true; const total = list.length, say = t => { if (!old()) spin(t); };
    say(wantsRays() ? rt.state === 'loading' ? 'Starting the ray tracer' : 'Tracing rays' : 'Working out coverage'); drawLinks();
    try {
      await Promise.all(list.map(quick)); if (old()) return;
      if (wantsRays()) {
        while (rt.state === 'loading') { await new Promise(ok => setTimeout(ok, 700)); if (old()) return; await engineState(); if (old()) return; }
        if (rt.state === 'ready') {
          if (dense) { say('Finishing the sharper pass first'); await dense.catch(() => {}); if (old()) return; }
          for (const [i, s] of list.entries()) { const c = await quick(s); if (old()) return; if (!c.rays) { say(`Tracing rays, station ${i + 1} of ${total}`); await trace(s, c); if (old()) return; } }
          for (const [a, b] of linksLeft()) { say(`Tracing the link ${a.id} to ${b.id}`); const l = await traceLink(a, b); if (old()) return; links.set(linkKey(a, b), l); }
        }
      }
    } catch (e) { if (!old()) rt = { state: 'unavailable', detail: e.message }; }
  }
  if (old()) return; busy = false; sharpening = ''; if (S.lod) readChecked(); deciding(); spin(''); paint(); drawLinks(); status(); if (S.tab === 'sat') passes(); if (list.length) sharpen(list, old);
}
function spin(text, only) { $('#spinner').hidden = !text; $('#spinner span').textContent = text; if (only) return; map.setPaintProperty('cover', 'raster-opacity', text ? 0.25 : 1); status(); }
let timer; const recompute = () => { clearTimeout(timer); timer = setTimeout(compute, 120); };

function status() {
  if (diffs().length) { $('#engine').textContent = 'Changes waiting. The map shows the last applied setup.'; return; }
  if (trouble) { $('#engine').textContent = trouble; return; } if (!S.stations.length) { $('#engine').textContent = 'No stations yet'; return; }
  $('#engine').textContent = busy ? 'Working' : S.f < 100 ? `Ground wave and skywave. Rays do not apply on HF.${sharpening ? ` Filling in detail for ${sharpening}` : ''}`
    : rt.state === 'unavailable' ? `Path model only. Ray tracer is off: ${rt.detail}` : sharpening ? `Ray traced, quick pass. Sharpening ${sharpening} with many more rays` : 'Ray traced';
}
async function engineState() { try { rt = await (await fetch('api/status')).json(); } catch { rt = { state: 'unavailable', detail: 'server not reachable' }; } }

/** The other end of the map: standard equipment, or a copy of one of the stations */
const other = (o = S) => { const s = o.unit[0] === '@' && byId(o.unit.slice(1), o); return s || preset(PRESETS[o.unit] ? o.unit : kitsOf(o)[0], o.band); };
const kitsOf = o => Object.keys(kitsFor(o.mode));
const margins = s => { const u = other(), t = x => threshold(x, S.f, S.mode, S.phy); return [received(s, u, 0, S.mode) - t(u), received(u, s, 0, S.mode) - t(s)]; };
/** Best-case constant: margin at a cell = K - loss */
function K(s) {
  const [out, inn] = margins(s);
  if (MODES[S.mode].oneWay) return Math.max(out, inn) - fade(S.conf); // video only flows from the camera
  return (S.dir === 'out' ? out : S.dir === 'in' ? inn : Math.min(out, inn)) - fade(S.conf);
}
const canvas = Object.assign(document.createElement('canvas'), { width: 2, height: 2 }), ctx2 = canvas.getContext('2d');
const rgb = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16));
const mbit = r => r >= 1e6 ? `${(r / 1e6).toFixed(r < 1e7 ? 2 : 1)} Mbit/s` : r > 0 ? `${Math.round(r / 1e3)} kbit/s` : 'none';
const odds = p => p < 1e-9 ? 'under 1 in a billion' : p >= 0.1 ? `${Math.round(p * 100)}%` : `1 in ${p > 1e-3 ? Math.round(1 / p).toLocaleString('en') : (x => x >= 1e6 ? `${+(x / 1e6).toPrecision(2)} million` : Math.round(+x.toPrecision(2)).toLocaleString('en'))(1 / p)}`;
const BLUES = ['#cde2fb', '#86b6ef', '#3987e5', '#1c5cab'], snrName = () => S.phy.int == null ? 'SNR' : 'SINR';
/** Colour steps when the map shows a measured value. A spot's margin, after the share of spots kept back, gives its SNR and from that the rest. */
function scale() {
  const digital = MODES[S.mode].digital, base = needed(S.mode, S.phy), got = m => phy.deliver(S.mode, m + base, S.phy), pick = (mins, v) => mins.findIndex(x => v >= x);
  const make = (name, note, labels, at) => ({ name, note, at, list: labels.map((label, i) => ({ label, color: BLUES[i] })) });
  if (S.show === 'snr') return make(snrName(), S.phy.int == null ? 'Signal over noise' : 'Signal over noise and interference', ['30 dB or more', '20 to 30 dB', '10 to 20 dB', '0 to 10 dB'], m => pick([30, 20, 10, 0], m + base));
  if (S.show === 'ber' && digital) return make('Bit errors', 'Share of bits received wrong, before error correction', ['Under 1 in a million', 'Under 1 in 10,000', 'Under 1 in 100', 'More, but still locked'], m => { const g = got(m); return !g.on ? -1 : pick([6, 4, 2, 0], -Math.log10(g.raw)); });
  if (S.show === 'rate' && digital) { const top = phy.deliver(S.mode, 60, S.phy).rate; if (S.mode === 'wifi' ? S.phy.mcs >= 0 : S.phy.mc) return make('Throughput', 'Useful data at the one rate you fixed', [mbit(top)], m => got(m).on ? 0 : -1);
    return make('Throughput', 'Useful data after all overhead', [.75, .5, .25].map(a => `Over ${mbit(top * a)}`).concat(`Up to ${mbit(top / 4)}`), m => { const g = got(m); return !g.on ? -1 : pick([.75, .5, .25, 0], g.rate / top); }); }
  return null;
}
function paint() {
  if (!grid) return;
  const list = (S.scope === 'net' ? S.stations : [sel()]).filter(s => s && cover.has(covKey(s)));
  const m = new Float32Array(OW * OH).fill(-999), who = new Uint8Array(OW * OH), why = new Uint8Array(OW * OH);
  list.forEach((s, k) => { const c = cover.get(covKey(s)), q = K(s), nv = sky2(s, other(), 3000); for (let i = 0; i < m.length; i++) { const v = q - Math.min(c.best[i], nv); if (v > m[i]) { m[i] = v; who[i] = k; why[i] = c.cause[i]; } } });
  field = { m, who, why, list, n: 0 };
  const sc = scale(), lut = sc && Array.from({ length: 1000 }, (_, i) => { const c = sc.list[sc.at(i / 4 - 100)]; return c && [...rgb(c.color), 205]; });
  const img = ctx2.createImageData(OW, OH), d = new Uint32Array(img.data.buffer), gr = grades(S.mode), px = c => c ? (c[3] << 24 | c[2] << 16 | c[1] << 8 | c[0]) >>> 0 : 0, cg = gr.map(g => px([...rgb(g.color), ALPHA[g.r]])), cc = CAUSES.map(c => px(c && [...rgb(c.color), 190])), [g0, g1, g2, g3] = gr.map(g => g.min), signal = S.show === 'signal', pic = sc && Uint32Array.from(lut, px);
  for (let i = 0; i < m.length; i++) { const v = m[i];
    if (sc) d[i] = pic[Math.max(0, Math.min(999, Math.round((v + 100) * 4)))]; else if (signal) d[i] = v >= g0 ? cg[0] : v >= g1 ? cg[1] : v >= g2 ? cg[2] : v >= g3 ? cg[3] : 0;
    else if (v < g1) d[i] = cc[why[i]];
  }
  ctx2.putImageData(img, 0, 0);
  upload();
  legend();
}

// ---------- links ----------
const pairs = () => S.stations.flatMap((a, i) => S.stations.slice(i + 1).map(b => [a, b]));
const linkKey = (a, b) => [spot(a), spot(b)].sort().join('/');
const traceLink = async (a, b) => (await post('api/rt/link', { region: REGION, win, f: S.f, tx: xyz(term(a)), rx: xyz(term(b)) })).json();
function solve(a, b) {
  const ta = term(a), tb = term(b), o = profile(grid, S.f, ta, tb), t = links.get(linkKey(a, b));
  let loss = o.loss, via = 'over', rays = [];
  if (t) {
    const off = (ant, p, q) => patternLoss(ant, ...toward(q[0] - p[0], q[1] - p[1], q[2] - p[2]), S.f);
    rays = t.paths.map(p => ({ ...p, total: off(ta.ant, p.pts[0], p.pts[1]) + off(tb.ant, p.pts.at(-1), p.pts.at(-2)) + p.loss + o.ground + foliage(S.f, p.foliage) + o.entry })).sort((x, y) => x.total - y.total);
    const sum = -10 * Math.log10(rays.reduce((q, p) => q + 10 ** (-p.total / 10), 0) || 1e-30);
    if (sum < loss) { loss = sum; via = 'rays'; }
  } else if (S.f >= 100 && o.around < loss) { loss = o.around; via = 'streets'; }
  const nv = sky2(a, b, o.d); if (nv < loss) { loss = nv; via = 'sky'; }
  const dir = (x, y) => { const rx = received(x, y, loss, S.mode), floor = noise(y, S.f, S.mode, S.phy), need = threshold(y, S.f, S.mode, S.phy), m = rx - need - fade(S.conf); return { from: x, to: y, rx, floor, snr: rx - floor, sinr: rx - withInterference(floor, S.phy), need, m, g: grade(m, S.mode), mute: !canSend(x, S.mode) }; };
  const ab = dir(a, b), ba = dir(b, a);
  const h = MODES[S.mode].digital && rays.length ? arrivals({ ab, o, loss, rays }).h : null; // echoes cost a data link signal quality: take that off the margin
  if (h?.length > 1) for (const d of [ab, ba]) if (!d.mute) { const low = d.sinr - fade(S.conf); d.echo = Math.max(0, low - phy.afterEchoes(S.mode, low, S.phy, h)); d.m -= d.echo; d.g = grade(d.m, S.mode); }
  return { a, b, o, h, loss, via, rays, traced: !!t, ab, ba, worst: ab.mute ? ba : ba.mute ? ab : ab.m < ba.m ? ab : ba };
}

let deckOverlay;
function drawLinks() {
  if (!S.stations.every(here)) { $('#matrix').innerHTML = busy ? '<div class="spin" aria-label="Working"></div>' : ''; $('#budget').innerHTML = ''; section(); if (S.tab === 'perf') perfPanel(); deckOverlay.setProps({ layers: [] }); return; } // the window that holds them is still loading
  const res = pairs().map(([a, b]) => solve(a, b));
  if (busy) { $('#matrix').innerHTML = $('#budget').innerHTML = '<div class="spin" aria-label="Working"></div>'; } else matrix(res);
  let cur = res.find(r => r.a.id === S.pair[0] && r.b.id === S.pair[1] || r.a.id === S.pair[1] && r.b.id === S.pair[0]);
  if (cur && cur.a.id !== S.pair[0]) cur = { ...cur, a: cur.b, b: cur.a, ab: cur.ba, ba: cur.ab };
  if (!busy) budget(cur); section(cur); if (S.tab === 'perf') perfPanel(cur);
  const z = (e, n, q) => { const [lon, lat] = toLonLat(e, n); return [lon, lat, Math.max(1, q - groundAt(e, n))]; };
  const lines = busy ? [] : res.map(r => { const p = term(r.a), q = term(r.b); return { path: [z(p.e, p.n, p.z), z(q.e, q.n, q.z)], color: r.worst.g.color, w: r === cur || r.a === cur?.b ? 4 : 2.5 }; });
  const rays = cur && !busy ? cur.rays.slice(0, 8).map((p, i) => ({ path: p.pts.map(v => z(...v)), color: '#e8f000', w: i ? 1.2 : 2.6 })) : [];
  const masts = S.stations.map(s => { const t = term(s); return { path: [z(t.e, t.n, t.gnd).with(2, 0), z(t.e, t.n, t.z)], color: '#ffffff', w: 3 }; });
  const layer = (id, data, x = {}) => new deck.PathLayer({ id, data, getPath: d => d.path, getColor: d => rgb(d.color), getWidth: d => d.w, widthUnits: 'pixels', capRounded: true, ...x });
  deckOverlay.setProps({ layers: [layer('links', S.tab === 'sat' ? [] : lines), layer('rays', S.tab === 'sat' ? [] : rays), layer('masts', masts), layer('dome', S.tab === 'sat' ? dome() : [])] });
}
const ink = g => g.r === 2 || g.r === 3 ? 'dark' : '';
function matrix(res) {
  const st = S.stations;
  if (st.length < 2) { $('#matrix').innerHTML = '<p>Add a second station to see a link.</p>'; return; }
  const cell = (a, b) => { const r = res.find(r => r.a === a && r.b === b || r.a === b && r.b === a), d = r.a === a ? r.ab : r.ba; const on = S.pair[0] === a.id && S.pair[1] === b.id;
    if (d.mute) return `<td class="mute" title="${esc(a.name)} does not send video">–</td>`;
    return `<td><button class="${ink(d.g)}" style="background:${d.g.color}" data-pair="${a.id},${b.id}" aria-pressed="${on}" aria-label="${esc(b.name)} hears ${esc(a.name)}: ${d.g.r}, ${d.g.name}">${d.g.r}</button></td>`; };
  $('#matrix').innerHTML = `<table><tr><td></td>${st.map(s => `<th scope="col" title="${esc(s.name)}">${s.id}</th>`).join('')}</tr>${st.map(a => `<tr><th scope="row" title="${esc(a.name)}">${a.id}</th>${st.map(b => a === b ? '<td></td>' : cell(a, b)).join('')}</tr>`).join('')}</table><p>Row sends, column receives. 5 is best, 1 is no link.</p>`;
}
const dB = (x, sign = '') => sign + Math.abs(x).toFixed(1);
let playing = false, picT;
function budget(r) {
  const el = $('#budget'); if (!r) { el.innerHTML = ''; return; }
  const d = r.ab, o = r.o, tx = d.from, rx = d.to, saved = o.loss - r.loss;
  const how = r.via === 'rays' ? `Arrives by ${r.rays[0].kinds.length ? 'reflection and bending around buildings' : 'direct path'}` : r.via === 'sky' ? 'Goes up and reflects off the ionosphere' : r.via === 'streets' ? 'Arrives around buildings along streets'
    : ['Clear path', 'Bends over buildings', 'Bends over a hill', 'Pushes through trees'][o.cause];
  const skyway = r.via === 'sky', rows = [['Transmit power', 30 + 10 * Math.log10(tx.power), 'dBm'], ['Transmit antenna, less feeder', tx.gain - tx.feeder], ['Off the antennas\' best direction', -o.pat], ['Distance', -o.fs], ['Low antennas near ground', -o.ground],
    [o.cause === 2 ? 'Hills in the way' : 'Buildings and hills in the way', -o.diff], [`Trees, ${Math.round(o.dfol)} m deep`, -o.veg], ['Walls', -o.entry], ['Recovered by other paths', saved], ['Receive antenna, less feeder', rx.gain - rx.feeder]]
    .filter(([, v], i) => i < 2 || Math.abs(v) >= 0.05);
  if (d.mute) { el.innerHTML = `<p>${esc(tx.name)} does not send video. Pick the other direction in the grid.</p>`; return; }
  const video = MODES[S.mode].oneWay, voice = ['voice', 'hf'].includes(MODES[S.mode].fam), got = phy.deliver(S.mode, d.sinr - fade(S.conf), S.phy, undefined, r.h), rate = got?.on ? `, ${mbit(got.rate)}` : '';
  el.innerHTML = `<div class="verdict"><span class="sw ${ink(d.g)}" style="background:${d.g.color}">${d.g.r}</span><div><b>${d.g.name}: ${tx.id} to ${rx.id}</b><span class="muted">${d.g.say}</span></div>${voice ? `<button id="play">${playing ? 'Stop' : 'Listen'}</button>` : ''}</div>${video ? '<canvas id="pic" width="288" height="108" role="img" aria-label="Predicted video picture"></canvas>' : ''}
  <p>${how}. ${(o.d / 1000).toFixed(2)} km${voice ? `, reads ${sMeter(d.rx, S.f)}` : rate}, <b>${dB(d.m, d.m < 0 ? '−' : '+')} dB margin</b>.</p><table>${rows.map(([n, v, u]) => `<tr><td>${n}</td><td>${dB(v, v < 0 ? '−' : u ? '' : '+')} ${u || 'dB'}</td></tr>`).join('')}
  <tr class="sum"><td>Received</td><td>−${dB(d.rx)} dBm</td></tr><tr><td>Needed for grade 3</td><td>−${dB(d.need)} dBm</td></tr>${S.conf > 50 ? `<tr><td>Kept back for ${S.conf}% of spots</td><td>${dB(fade(S.conf))} dB</td></tr>` : ''}
  ${d.echo >= 0.05 ? `<tr><td>Lost to echoes</td><td>${dB(d.echo)} dB</td></tr>` : ''}
  <tr class="sum"><td>Margin</td><td>${dB(d.m, d.m < 0 ? '−' : '+')} dB</td></tr></table>`;
  clearInterval(picT); if (video) { const cv = $('#pic'), go = () => audio.picture(cv, d.m, S.mode === 'dvid'); go(); if (!matchMedia('(prefers-reduced-motion:reduce)').matches) picT = setInterval(go, 120); }
  if (voice) $('#play').onclick = () => { if (playing) { audio.stop(); playing = false; } else { playing = true; audio.play(sinad(d.m, S.mode), () => { playing = false; const b = $('#play'); if (b) b.textContent = 'Listen'; }); } $('#play').textContent = playing ? 'Stop' : 'Listen'; };
}

// ---------- performance ----------
/** The chosen link as separate arrivals: gain from transmitter output to receiver input, delay and phase. One path when only the path model answers. */
function arrivals(r) {
  const d = r.ab, sent = 30 + 10 * Math.log10(d.from.power), all = d.rx - sent, sum = -10 * Math.log10(r.rays.reduce((q, p) => q + 10 ** (-p.total / 10), 0) || 1e-30), use = r.rays.length && sum - r.loss < 6;
  const h = phy.impulse(use ? r.rays.map(p => ({ gain: all + sum - p.total, len: p.len, phase: p.phase, kinds: p.kinds })) : [{ gain: all, len: r.o.d, phase: 0, kinds: [] }], S.f * 1e6);
  return { h, sent, traced: !!use };
}
function perfPanel(r) {
  const el = $('#numbers'), ch = $('#echoes'), info = $('#channel'); if (busy) { el.innerHTML = '<div class="spin"></div>'; ch.innerHTML = info.innerHTML = ''; return; }
  if (!r) { el.innerHTML = '<p>Add a second station to see a link.</p>'; ch.innerHTML = info.innerHTML = ''; return; }
  const d = r.ab, all = S.stations.flatMap(a => S.stations.filter(b => b !== a).map(b => [`${a.id},${b.id}`, `${a.id} to ${b.id}: ${esc(a.name)} to ${esc(b.name)}`])), head = `<label class="field">Link <select id="perfpair">${options(Object.fromEntries(all), S.pair.join())}</select></label>`;
  const chosen = () => { $('#perfpair').onchange = e => { S.pair = e.target.value.split(','); audio.stop(); playing = false; save(); drawLinks(); }; };
  if (d.mute) { el.innerHTML = head + `<p>${esc(d.from.name)} does not send video.</p>`; ch.innerHTML = info.innerHTML = ''; chosen(); return; }
  const { h, sent, traced } = arrivals(r), bw = noiseBand(S.mode, S.phy), c = phy.channel(h, bw), digital = MODES[S.mode].digital, low = d.sinr - fade(S.conf);
  const now = phy.deliver(S.mode, d.sinr, S.phy, traced ? c.K : undefined, r.h), sure = phy.deliver(S.mode, low, S.phy, undefined, r.h), cap = phy.capacity(bw, d.sinr), row = (n, v, hint = '') => `<tr${hint ? ` title="${hint}"` : ''}><td>${n}</td><td>${v}</td></tr>`, n1 = x => x.toFixed(1).replace('-', '−'), band = `${+(bw / 1e6).toPrecision(3)} MHz`;
  el.innerHTML = `${head}<div class="verdict"><span class="sw ${ink(d.g)}" style="background:${d.g.color}">${d.g.r}</span><div><b>${d.g.name}${sure ? sure.on ? `: ${mbit(sure.rate)}` : ': no data' : ''}</b><span class="muted">${S.conf > 50 ? sure && !sure.on ? `Too weak to hold at ${S.conf}% of spots like this` : `Holds at ${S.conf}% of spots like this` : 'At a typical spot'}${sure?.on ? `, using ${sure.name}` : ''}</span></div></div>
    <h3>What gets through at a typical spot</h3><table>${now ? `${row('Scheme in use', now.on ? now.name : 'none, no lock')}${row('Bit errors (BER), uncorrected', odds(now.raw))}${now.moving == null ? '' : row('Bit errors while moving, fading', odds(now.moving), 'Average over the fading these echoes cause when either end moves')}${row(S.mode === 'wifi' ? 'Packets lost' : 'Frames lost after correction', odds(now.fer))}${row(S.mode === 'wifi' ? 'Rate on air' : 'Net bit rate', now.on ? mbit(now.phyRate) : 'none')}${S.mode === 'wifi' ? row('Throughput after overhead', mbit(now.rate)) : ''}` : ''}${row('Shannon limit', mbit(cap), 'The most any radio could carry in this bandwidth')}</table>`;
  const levels = `<h3>Levels at the receiver</h3><table>${row('Signal', `${n1(d.rx)} dBm`)}${row(`Noise in ${band}`, `${n1(d.floor)} dBm`)}${S.phy.int == null ? '' : row('Unwanted signal', `${n1(S.phy.int)} dBm`)}${row('SNR, signal over noise', `${n1(d.snr)} dB`)}${S.phy.int == null ? '' : row('SINR, with the unwanted signal', `${n1(d.sinr)} dB`)}${now?.rs ? row('Es/N0, per symbol', `${n1(now.es)} dB`) : ''}${now ? row('Eb/N0, per useful bit', `${n1(now.es - 10 * Math.log10(now.bits))} dB`) : ''}</table>`;
  const e = digital && traced ? phy.echoes(S.mode, c, S.phy) : null, W = 420, H = 92, L = 34, top = Math.max(...h.map(p => p.gain)), far = Math.max(c.last * 1.15, 100), X = t => L + (W - L - 8) * t / far, Y = g => 8 + (H - 26) * Math.min(1, (top - g) / 40), lo = Math.min(-10, Math.floor(Math.min(...c.curve) / 10) * 10), YY = v => 8 + (H - 26) * (5 - v) / (5 - lo), XX = i => L + (W - L - 8) * i / (c.curve.length - 1), t = (x, y, s, a = 'middle') => `<text x="${x}" y="${y}" text-anchor="${a}">${s}</text>`, grid_ = (y, s) => `<line x1="${L}" x2="${W - 8}" y1="${y}" y2="${y}"/>${t(L - 5, y + 4, s, 'end')}`;
  ch.innerHTML = `<h3>Echoes: strength of each arrival, dB</h3><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Arrivals by delay">${grid_(Y(top), 0)}${grid_(Y(top - 20), '−20')}${grid_(Y(top - 40), '−40')}${h.filter(p => p.gain > top - 40 && p.ns <= far).map(p => `<path d="M${X(p.ns).toFixed(1)} ${H - 18}V${Y(p.gain).toFixed(1)}"><title>${Math.round(p.ns)} ns late, ${n1(p.gain - top)} dB</title></path><circle cx="${X(p.ns).toFixed(1)}" cy="${Y(p.gain).toFixed(1)}" r="3.5"/>`).join('')}${t(L, H - 3, 'first', 'start')}${t(W - 8, H - 3, `${Math.round(far)} ns later`, 'end')}</svg>
    <h3>Level across the ${band} channel, dB</h3><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Frequency response">${grid_(YY(0), 0)}${grid_(YY(lo), String(lo).replace('-', '−'))}<path d="M${c.curve.map((v, i) => `${XX(i).toFixed(1)} ${YY(Math.min(5, v)).toFixed(1)}`).join('L')}"/>${t(L, H - 3, `−${+(bw / 2e6).toPrecision(3)} MHz`, 'start')}${t((L + W - 8) / 2, H - 3, `${S.f} MHz`)}${t(W - 8, H - 3, `+${+(bw / 2e6).toPrecision(3)} MHz`, 'end')}</svg>
    ${e ? `<p class="${e.ok ? 'muted' : 'warn'}">${e.say}.${now?.cost >= 0.5 ? ` Cost: ${n1(now.cost)} dB, counted.` : ''}</p>` : traced ? '' : '<p class="muted">No traced paths reach this link, so echoes are unknown.</p>'}<div class="row"><button id="export">Export channel</button><span class="muted" id="exported" role="status">These paths and levels as a file, for GNU Radio</span></div>`;
  const mo = phy.motion(S.phy.speed, S.f * 1e6);
  info.innerHTML = levels + `<h3>Channel</h3><table>${traced ? `${row('Delay spread, RMS', `${c.rms < 10 ? c.rms.toFixed(1) : Math.round(c.rms)} ns`, 'How far apart the echoes arrive')}${row('Last echo within 20 dB', `${Math.round(c.last)} ns`)}${row('K-factor, strongest over the rest', c.K === Infinity ? 'one path only' : `${n1(10 * Math.log10(c.K))} dB`, 'Above about 10 dB the signal is steady. Below 0 dB it fades deeply.')}${row('Coherence bandwidth', c.coherence === Infinity ? 'unlimited' : c.coherence >= 1e6 ? `${+(c.coherence / 1e6).toPrecision(2)} MHz` : `${Math.round(c.coherence / 1e3)} kHz`, 'Signals narrower than this fade as a whole')}${row('Deepest dip in the channel', `${c.dip.toFixed(1)} dB`)}` : row('Paths', 'one, from the path model')}${S.phy.speed ? row('Doppler shift', `${mo.hz.toFixed(1)} Hz`) + row('Channel holds still for', `${+mo.ms.toPrecision(2)} ms`) : ''}</table>`;
  chosen(); $('#export').onclick = () => exportChannel(r);
}
/** Paths, levels and settings of the chosen link, for GNU Radio and other tools */
function channelFile(r) {
  const d = r.ab, { h, sent } = arrivals(r), bw = noiseBand(S.mode, S.phy), g = phy.deliver(S.mode, d.sinr - fade(S.conf), S.phy, undefined, r.h), code = g && (S.mode === 'wifi' ? phy.MCS.find(m => m.name === g.name) : phy.MODCODS.find(m => m.name === g.name));
  return { version: 1, from: d.from.id, to: d.to.id, f_hz: S.f * 1e6, bw_hz: bw, mode: S.mode, phy: S.mode === 'dvbs2' ? { modcod: code.modcod, rolloff: S.phy.ro, symbol_rate: Math.round(g.rs) } : S.mode === 'wifi' ? { mcs: code.mcs } : {},
    tx_dbm: sent, noise_dbm: d.floor, rx_dbm: d.rx, snr_db: d.snr, interference_dbm: S.phy.int, speed_kmh: S.phy.speed, paths: h.map(p => ({ delay_ns: p.ns, gain_db: p.gain, phase_rad: p.ph, kinds: p.kinds })) };
}
async function exportChannel(r) {
  const q = channelFile(r), a = document.createElement('a'), say = t => { const m = $('#exported'); if (m) m.textContent = t; }; a.href = URL.createObjectURL(new Blob([JSON.stringify(q, null, 1)], { type: 'application/json' })); a.download = `channel-${q.from}-${q.to}-${S.f}MHz.json`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  try { await post('api/channel', q); say(`Saved ${a.download}. GNU Radio can read it from this planner now.`); } catch (e) { say(`Saved ${a.download}. The planner's server did not take it: ${e.message}`); }
}

let sect = null;
function section(r, hover) {
  const fig = $('#section'), cv = fig.querySelector('canvas'), cap = fig.querySelector('figcaption'); sect = r;
  const w = cv.clientWidth, h = cv.clientHeight, q = devicePixelRatio; if (!w || !h) return;
  cv.width = w * q; cv.height = h * q; const c = cv.getContext('2d'); c.scale(q, q); c.font = '13px Barlow';
  if (!r) { cap.textContent = ''; return; }
  const o = r.o, n = o.n, L = 34, R = 10, T = 18, B = 22, max = Math.max(o.za, o.zb, ...o.solid_z, ...o.tree_z), min = Math.min(...o.ground_z), span = Math.max(30, (max - min) * 1.12);
  const X = i => L + (w - L - R) * i / n, Y = z => h - B - (h - T - B) * (z - min) / span, base = h - B;
  const area = (z, col) => { c.fillStyle = col; c.beginPath(); c.moveTo(X(0), base); for (let i = 0; i <= n; i++) { c.lineTo(X(Math.max(0, i - .5)), Y(z(i))); c.lineTo(X(Math.min(n, i + .5)), Y(z(i))); } c.lineTo(X(n), base); c.fill(); };
  c.strokeStyle = '#2c343b'; c.fillStyle = '#9aa5ae'; c.lineWidth = 1; const st = [10, 20, 50, 100, 200].find(s => span / s <= 4) || 400;
  c.textAlign = 'right'; for (let z = Math.ceil(min / st) * st; z < min + span; z += st) { c.beginPath(); c.moveTo(L, Y(z)); c.lineTo(w - R, Y(z)); c.stroke(); c.fillText(z, L - 5, Y(z) + 4); }
  area(i => Math.max(o.tree_z[i], o.ground_z[i]), '#3c7a58'); area(i => o.solid_z[i], '#77838d'); area(i => o.ground_z[i], '#6b5d48');
  // 60% first Fresnel zone
  const lam = 299.79 / S.f, z0 = i => o.za + (o.zb - o.za) * i / n, fz = i => .6 * Math.sqrt(lam * (i * o.ds) * ((n - i) * o.ds) / o.d);
  c.beginPath(); for (let i = 0; i <= n; i++) c.lineTo(X(i), Y(z0(i) + fz(i))); for (let i = n; i >= 0; i--) c.lineTo(X(i), Y(z0(i) - fz(i))); c.fillStyle = '#a99bff24'; c.fill();
  c.lineWidth = 2; c.strokeStyle = '#a99bff'; c.setLineDash(o.edge > 0 ? [5, 4] : []); c.beginPath(); c.moveTo(X(0), Y(o.za)); c.lineTo(X(n), Y(o.zb)); c.stroke(); c.setLineDash([]);
  if (o.edge > 0) { c.beginPath(); c.moveTo(X(0), Y(o.za)); c.lineTo(X(o.edge), Y(o.solid_z[o.edge])); c.lineTo(X(n), Y(o.zb)); c.stroke(); }
  c.fillStyle = '#eef1f3'; for (const [i, z] of [[0, o.za], [n, o.zb]]) { c.beginPath(); c.arc(X(i), Y(z), 4.5, 0, 7); c.fill(); }
  c.fillStyle = '#9aa5ae'; c.textAlign = 'left'; c.fillText(r.a.id, L, h - 6); c.textAlign = 'right'; c.fillText(`${r.b.id}  ${(o.d / 1000).toFixed(2)} km`, w - R, h - 6);
  c.textAlign = 'left'; c.fillText('m above sea', 0, 12);
  if (hover != null) { const i = Math.max(0, Math.min(n, Math.round((hover - L) / (w - L - R) * n))); c.strokeStyle = '#eef1f3'; c.lineWidth = 1; c.beginPath(); c.moveTo(X(i), T); c.lineTo(X(i), base); c.stroke();
    const b = o.solid_z[i] - o.ground_z[i], t = o.tree_z[i] ? o.tree_z[i] - o.ground_z[i] : 0; cap.textContent = `${Math.round(i * o.ds)} m from ${r.a.id}: ground ${o.ground_z[i].toFixed(0)} m${b > .5 ? `, building ${b.toFixed(0)} m tall` : ''}${t > .5 ? `, trees ${t.toFixed(0)} m tall` : ''}`; }
  else cap.innerHTML = `<b>${esc(r.a.name)} to ${esc(r.b.name)}</b> <span class="muted">side view: grey buildings, green trees, shaded clearance zone</span>`;
}
$('#section canvas').onpointermove = e => section(sect, e.offsetX); $('#section canvas').onpointerleave = () => section(sect);

// ---------- satellite passes ----------
let sats = null, passList = [], pass = null; const satOpt = { fm: true, clear: true };
const time = t => new Date(t).toLocaleTimeString('en-SG', { hour: '2-digit', minute: '2-digit', hour12: false, timeZone: 'Asia/Singapore' });
const day = t => new Date(t).toLocaleDateString('en-SG', { weekday: 'short', timeZone: 'Asia/Singapore' });
const card = a => ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'][Math.round(a / 45) % 8];
const VIEW = ['#39424a', '#77838d', '#3c7a58', '#a99bff'], VIEWNAME = ['', 'Behind buildings or hills', 'Too many leaves', 'Workable'];
async function passes() {
  if (offline) { $('#passes').textContent = 'Satellite passes are unavailable in offline mode.'; return; }
  const s = sel(); if (!s) return; if (!here(s)) { $('#passes').innerHTML = '<div class="spin"></div>'; return; }
  if (!sats) { $('#passes').innerHTML = '<p>Getting satellite orbits.</p>'; try { sats = await (await fetch('api/satellites')).json(); } catch { sats = { sats: [] }; } }
  if (!sats.sats.length) { $('#passes').innerHTML = '<p>No orbit data. Connect to the internet and restart the server.</p>'; return; }
  const k = spot(s); if (!skies.has(k)) { const { e, n, gnd, bld } = place(s); skies.set(k, (await run({ kind: 'skyline', st: { e, n, gnd, bld, mount: s.mount, height: s.height }, on: win.step === 1 ? null : await readGrid(plan(meta, [{ e, n, r: 2500 }])) })).r); if (s !== sel()) return; } // 10 m cells are too coarse for the trees beside a station
  const t = term(s); passList = predict(sats.sats.map(x => ({ ...x, trx: satOpt.fm ? x.trx.filter(q => q.mode === 'FM') : x.trx })).filter(x => x.trx.length), { lon: s.lon, lat: s.lat, z: t.z }, skies.get(k), new Date());
  const list = passList.filter(p => p.top.el >= 5 && (!satOpt.clear || p.clear >= 60)); if (!list.includes(pass)) pass = list.find(p => p.sat.id === pass?.sat.id && Math.abs(p.on - pass.on) < 6e4) || list[0];
  const old = (Date.now() / 1000 - sats.fetched) / 864e2, rows = list.map((p, i) => { const tot = p.track.length * 10, b = p.track.length - p.clear / 10 - p.trees / 10;
    return `<tr data-i="${i}" tabindex="0" aria-selected="${p === pass}"><td>${day(p.on)} ${time(p.on)}</td><td class="name">${esc(p.sat.name)}</td><td>${Math.round(p.top.el)}° ${card(p.top.az)}</td><td><span class="bar"><i style="flex:${p.clear / 10};background:${VIEW[3]}"></i><i style="flex:${p.trees / 10};background:${VIEW[2]}"></i><i style="flex:${b};background:${VIEW[1]}"></i></span>${(p.clear / 60).toFixed(0)} of ${(tot / 60).toFixed(0)} min</td></tr>`; }).join('');
  $('#passes').innerHTML = `<div class="opts"><h3>From ${esc(s.name)}, next 24 h</h3><label><input type="checkbox" data-o="fm" ${satOpt.fm ? 'checked' : ''}> FM voice only</label><label><input type="checkbox" data-o="clear" ${satOpt.clear ? 'checked' : ''}> With a workable minute</label></div>${skies.get(k).indoor ? '<p class="warn">This station is inside a building. Go outside to work a satellite.</p>' : ''}${old > 3 ? `<p class="warn">Orbit data is ${old.toFixed(0)} days old, so times may be off.</p>` : ''}${rows ? `<table><thead><tr><th>Starts</th><th>Satellite</th><th>Highest</th><th>Workable</th></tr></thead><tbody>${rows}</tbody></table>` : '<p>No passes match. Untick a filter, or move the station somewhere more open.</p>'}`;
  $('#passes').querySelectorAll('input').forEach(i => i.onchange = () => { satOpt[i.dataset.o] = i.checked; passes(); });
  $('#passes').querySelectorAll('tbody tr').forEach(tr => { const go = () => { pass = list[tr.dataset.i]; $('#passes').querySelectorAll('tbody tr').forEach(x => x.setAttribute('aria-selected', x === tr)); sky(skies.get(k)); }; tr.onclick = go; tr.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(); } }; });
  sky(skies.get(k));
}
/** Leaf map as three shapes: 1 to 3, 3 to 10 and over 10 dB at the pass frequency */
function leaves(sl) {
  const NE = 90 / SKY, out = ['', '', ''], f = pass ? Math.max(pass.sat.trx[0].up, pass.sat.trx[0].down) / 1e6 : 435, cls = v => v < 1 ? -1 : v < 3 ? 0 : v < 10 ? 1 : 2;
  const p = (az, el) => { const r = 100 * (90 - el) / 90, a = az * Math.PI / 180; return `${(r * Math.sin(a)).toFixed(1)},${(-r * Math.cos(a)).toFixed(1)}`; };
  for (let k = 0; k < 360 / SKY; k++) for (let e = 0; e < NE;) { const c = cls(crownLoss(f, sl.leaf[k * NE + e])); let q = e + 1; while (q < NE && cls(crownLoss(f, sl.leaf[k * NE + q])) === c) q++;
    if (c >= 0) out[c] += `M${p(k * SKY, e * SKY)}L${p(k * SKY + SKY, e * SKY)}L${p(k * SKY + SKY, q * SKY)}L${p(k * SKY, q * SKY)}Z`; e = q; }
  return out;
}
function sky(sl) {
  const P = (az, el, R = 100) => { const r = R * (90 - Math.max(0, el)) / 90, a = az * Math.PI / 180; return [r * Math.sin(a), -r * Math.cos(a)]; }, j = p => p.map(v => v.toFixed(1)).join();
  const ring = arr => `M${[...arr].map((e, a) => j(P(a, e))).join('L')}Z`, disc = 'M0,-100A100,100 0 1 1 -0.01,-100Z';
  let seg = '', prev = null; if (pass) for (const l of pass.track) { if (prev) seg += `<line x1="${P(prev.az, prev.el)[0]}" y1="${P(prev.az, prev.el)[1]}" x2="${P(l.az, l.el)[0]}" y2="${P(l.az, l.el)[1]}" stroke="${l.view === 3 ? VIEW[3] : '#fff'}" stroke-width="${l.view === 3 ? 3 : 2}" stroke-linecap="round"/>`; prev = l; }
  const lab = (l, t) => { const [x, y] = P(l.az, l.el); return `<circle cx="${x}" cy="${y}" r="3.5" fill="#fff" stroke="#14181c"/><text x="${x * 1.02 + (x < 0 ? -6 : 6)}" y="${y * 1.02 + 4}" text-anchor="${x < 0 ? 'end' : 'start'}" style="fill:#fff;font-weight:600;paint-order:stroke;stroke:#14181c;stroke-width:3px">${t}</text>`; };
  $('#sky').innerHTML = `<figcaption><b>Sky from ${esc(sel().name)}</b> <span class="muted">grey is blocked, green is leaves (brighter is thicker), purple is workable</span></figcaption><svg viewBox="-150 -116 300 232" role="img" aria-label="Sky view with the satellite track"><path d="${disc}" fill="#1d2329"/>${leaves(sl).map((d, i) => `<path d="${d}" fill="${['#24493a', '#357a55', '#62c490'][i]}"/>`).join('')}<path fill-rule="evenodd" d="${disc}${ring(sl.hard)}" fill="#77838d"/>${[30, 60].map(e => `<circle r="${100 * (90 - e) / 90}" fill="none" stroke="#ffffff30"/><text x="2" y="${-100 * (90 - e) / 90 - 2}">${e}°</text>`).join('')}<circle r="100" fill="none" stroke="#9aa5ae"/>${[['N', 0, -105], ['E', 109, 4], ['S', 0, 114], ['W', -109, 4]].map(([t, x, y]) => `<text x="${x}" y="${y}" text-anchor="middle">${t}</text>`).join('')}${seg}${pass ? lab(pass.track[0], time(pass.on)) + lab(pass.track.at(-1), time(pass.off)) : ''}</svg>`;
  const el = $('#tune'); if (!pass) { el.innerHTML = ''; drawLinks(); return; }
  const open = pass.track.filter(l => l.view === 3), pts = [['Start', pass.track[0]], ['Highest', pass.top], ['End', pass.track.at(-1)]], M = f => (f / 1e6).toFixed(4);
  el.innerHTML = `<h3>${esc(pass.sat.name)}</h3><p>${open.length ? `Workable from ${time(open[0].t)} to ${time(open.at(-1).t)}, first seen ${card(open[0].az)}${open[0].el >= 1 ? ` at ${Math.round(open[0].el)}° up` : ', on the horizon'}.` : 'Never workable from here: buildings or leaves are in the way.'} Closest ${Math.round(Math.min(...pass.track.map(l => l.range)))} km.</p>${pass.sat.trx.slice(0, 3).map(t => { const up = t.up2 ? (t.up + t.up2) / 2 : t.up, dn = t.down2 ? (t.down + t.down2) / 2 : t.down;
    return `<table><tr><th>${esc(t.mode)}</th><th>Listen, MHz</th><th>Send, MHz</th><th>Leaves</th></tr>${pts.map(([n, l]) => `<tr><td>${n}</td><td>${M(heard(dn, l.rate))}</td><td>${M(sendOn(up, l.rate))}</td><td>${l.view === 1 ? 'blocked' : l.loss < .05 ? 'none' : l.loss.toFixed(1) + ' dB'}</td></tr>`).join('')}</table><p class="muted">${esc(t.desc)}. Listed active, last updated ${t.checked}.</p>`; }).join('')}`;
  drawLinks();
}
function dome() {
  const s = sel(); if (!pass || !s || !here(s)) return []; const t = term(s), R = 1200, out = [];
  const pt = l => { const a = l.az * Math.PI / 180, e = l.el * Math.PI / 180, [lon, lat] = toLonLat(t.e + R * Math.cos(e) * Math.sin(a), t.n + R * Math.cos(e) * Math.cos(a)); return [lon, lat, t.agl + R * Math.sin(e)]; };
  for (let i = 1; i < pass.track.length; i++) out.push({ path: [pt(pass.track[i - 1]), pt(pass.track[i])], color: VIEW[pass.track[i].view], w: 5 });
  const c = pass.track.filter(l => l.view === 3); for (const l of [c[0], c.at(-1)]) if (l) out.push({ path: [[s.lon, s.lat, t.agl], pt(l)], color: VIEW[3], w: 1.5 });
  return out;
}

// ---------- map ----------
const om = n => [`https://www.onemap.gov.sg/maps/tiles/${n}/{z}/{x}/{y}.png`];
const empty = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==';
const pic = () => ({ type: 'image', url: empty, coordinates: meta.corners }), PIC = { s2: 'sentinel2', s1: 'sentinel1' }; // the photos load when first asked for
/** Recorded trees as six-sided crowns standing on their clear trunk height */
const PLAIN = ['match', ['get', 's'], 'guess', '#8a7d62', '#65717c'], LOD = ['case', ['has', 'c'], '#e0b04a', ['boolean', ['feature-state', 'key'], false], '#7fb2ee', '#3b444c'];
/** The pattern of every aimed antenna, drawn round its pin: full size at peak gain, nothing 25 dB below it */
const beams = () => ({ type: 'FeatureCollection', features: D.stations.filter(s => D.f >= 30 && isBeam(s)).map(s => { const a = antOf(s, D), [e, n] = toSvy(s.lon, s.lat);
  const ring = Array.from({ length: 121 }, (_, i) => { const t = i * 3 * Math.PI / 180, r = 450 * Math.max(0.03, 1 - beamLoss(a.d, Math.min(i * 3, 360 - i * 3)) / 25), q = t + a.az * Math.PI / 180; return toLonLat(e + r * Math.sin(q), n + r * Math.cos(q)); });
  return { type: 'Feature', properties: {}, geometry: { type: 'Polygon', coordinates: [ring] } }; }) });
/** Only the trees in view: a window can hold hundreds of thousands */
const crowns = (X, Y, R) => { const f = []; for (let i = 0; i < trees.length; i += 5) { if (Math.abs(trees[i] - X) > R || Math.abs(trees[i + 1] - Y) > R) continue; const [x, y, r, b, h] = trees.subarray(i, i + 5), ring = [0, 1, 2, 3, 4, 5, 0].map(k => toLonLat(grid.e0 + x + r * Math.cos(k * Math.PI / 3), grid.n1 - y + r * Math.sin(k * Math.PI / 3)));
  f.push({ type: 'Feature', geometry: { type: 'Polygon', coordinates: [ring] }, properties: { b, h } }); } return { type: 'FeatureCollection', features: f }; };
const TREEZOOM = 14.5; let wood = '';
function drawTrees() {
  const z = map.getZoom(), on = !!grid && S.layers.forest && z >= TREEZOOM - .3, c = map.getCenter(), [e, n] = toSvy(c.lng, c.lat), R = 600 + 3000 * 2 ** (TREEZOOM - z), k = on ? [win.c0, win.r0, win.w, win.h, win.step, Math.round(e / R * 3), Math.round(n / R * 3), Math.round(z * 2)].join() : '';
  if (k !== wood) { wood = k; map.getSource('trees').setData(on ? crowns(e - grid.e0, grid.n1 - n, R * 1.2) : { type: 'FeatureCollection', features: [] }); }
}
const here_ = new URL('.', location.href).href, tiles = `${here_}data/${REGION}/tiles/{z}/{x}/{y}.pbf`, extent = [...meta.corners[3], ...meta.corners[1]];
const map = new maplibregl.Map({
  container: 'map', center: meta.home.center, zoom: meta.home.zoom, pitch: S.tilt === '3d' ? 48 : 0, bearing: S.tilt === '3d' ? -18 : 0, maxPitch: 72, attributionControl: false,
  style: { version: 8, sources: {
    ...(offline ? {} : { street: { type: 'raster', tiles: om('Night'), tileSize: innerWidth > 760 ? 256 : 128, minzoom: 11, maxzoom: 18, attribution: '<img src="https://www.onemap.gov.sg/web-assets/images/logo/om_logo.png" alt="" style="height:16px;width:16px;vertical-align:middle"> <a target="_blank" rel="noopener" href="https://www.onemap.gov.sg/">OneMap</a> © contributors | <a target="_blank" rel="noopener" href="https://www.sla.gov.sg/">Singapore Land Authority</a>' } }),
    s2: pic(), s1: pic(), cover: { type: 'image', url: empty, coordinates: meta.corners },
    trees: { type: 'geojson', data: { type: 'FeatureCollection', features: [] }, tolerance: 0 }, area: { type: 'geojson', data: outline() },
    tiles: { type: 'vector', tiles: [tiles], minzoom: meta.tiles.minzoom, maxzoom: meta.tiles.maxzoom, bounds: extent, attribution: '© <a target="_blank" rel="noopener" href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>' },
    beams: { type: 'geojson', data: beams() },
    boundary: { type: 'geojson', data: `data/${REGION}/boundary.geojson` },
  }, layers: [
    { id: 'bg', type: 'background', paint: { 'background-color': '#14181c' } }, ...(offline ? [] : [{ id: 'street', type: 'raster', source: 'street' }]),
    { id: 's2', type: 'raster', source: 's2' }, { id: 's1', type: 'raster', source: 's1' },
    { id: 'cover', type: 'raster', source: 'cover', paint: { 'raster-opacity': 1, 'raster-resampling': ['step', ['zoom'], 'linear', 13, 'nearest'], 'raster-fade-duration': 0 } },
    { id: 'dim', type: 'fill', source: 'area', filter: ['==', ['get', 'k'], 'out'], paint: { 'fill-color': '#0b0e11', 'fill-opacity': 0.4, 'fill-antialias': false } }, { id: 'edge', type: 'line', source: 'area', filter: ['==', ['get', 'k'], 'edge'], paint: { 'line-color': '#b3a7ff', 'line-width': 1.5, 'line-opacity': 0.8 } },
    { id: 'boundary', type: 'line', source: 'boundary', paint: { 'line-color': '#ffffff', 'line-width': 2, 'line-dasharray': [3, 2] } },
    { id: 'forest', type: 'fill-extrusion', source: 'tiles', 'source-layer': 'forest', paint: { 'fill-extrusion-color': '#3f8f63', 'fill-extrusion-height': ['get', 'h'], 'fill-extrusion-opacity': 0.45 } },
    { id: 'trees', type: 'fill-extrusion', source: 'trees', minzoom: TREEZOOM, paint: { 'fill-extrusion-color': '#4fa878', 'fill-extrusion-height': ['get', 'h'], 'fill-extrusion-base': ['get', 'b'], 'fill-extrusion-opacity': 0.7 } },
    { id: 'buildings', type: 'fill-extrusion', source: 'tiles', 'source-layer': 'buildings', paint: { 'fill-extrusion-color': PLAIN, 'fill-extrusion-height': ['get', 'h'], 'fill-extrusion-base': ['case', ['has', 'thin'], ['max', 0, ['-', ['get', 'h'], 1]], 0], 'fill-extrusion-opacity': 0.9 } },
    { id: 'beamfill', type: 'fill', source: 'beams', paint: { 'fill-color': '#ffffff', 'fill-opacity': 0.14 } }, { id: 'beams', type: 'line', source: 'beams', paint: { 'line-color': '#ffffff', 'line-width': 2 } },
  ] },
});
map.addControl(new maplibregl.AttributionControl({ compact: innerWidth < 760 })); map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), 'bottom-right'); map.addControl(new maplibregl.ScaleControl(), 'bottom-right');
// A saved OneMap preference resumes online unless the user explicitly changes it.
const background = () => offline && S.base === 'street' ? 's2' : S.base;
map.on('error', e => { if (e.sourceId in PIC && background() === e.sourceId) { say('That background is not available.'); if (offline) return; S.base = 'street'; layersPanel(); applyLayers(); } else console.warn('map:', e.error?.message); });
deckOverlay = new deck.MapboxOverlay({ interleaved: false, layers: [] }); map.addControl(deckOverlay);
const goTo = (center, zoom) => map.easeTo({ center, zoom, pitch: S.tilt === '3d' ? 48 : 0, bearing: S.tilt === '3d' ? -18 : 0 }); // the island view lies flat, a close view follows the switch
const wide = () => innerWidth > 760;
function frame(to = 'stations', duration = 0) {
  const b = new maplibregl.LngLatBounds(); if (to === 'stations' && D.stations.length) D.stations.forEach(s => b.extend([s.lon, s.lat])); else meta.corners.forEach(c => b.extend(c));
  const all = to !== 'stations' || !D.stations.length, p = S.tilt === '3d', roomy = wide() && $('#map').clientWidth > 650;
  map.fitBounds(b, { padding: roomy ? all ? { left: 325, right: 20, top: 20, bottom: 20 } : { left: 370, right: 90, top: 90, bottom: 70 } : all ? { left: 4, right: 4, top: 90, bottom: 110 } : { left: 40, right: 40, top: 120, bottom: 150 }, maxZoom: 15.5, pitch: p && !all ? 45 : 0, bearing: p && !all ? -18 : 0, duration });
}
function applyLayers() {
  const base = background();
  if (PIC[base]) { map.getSource(base).updateImage({ url: `data/${REGION}/${PIC[base]}.jpg` }); PIC[base] = ''; }
  const v = (id, on) => map.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none');
  if (!offline) v('street', base === 'street');
  v('s2', base === 's2'); v('s1', base === 's1'); v('cover', S.show !== 'none');
  for (const k in S.layers) v(k, S.layers[k]); v('trees', S.layers.forest); drawTrees(); map.setPaintProperty('buildings', 'fill-extrusion-color', S.lod ? LOD : PLAIN);
}

const pins = new Map();
function drawPins() {
  map.getSource('beams')?.setData(beams());
  for (const [id, m] of pins) if (!byId(id, D)) { m.remove(); pins.delete(id); }
  for (const s of D.stations) {
    let m = pins.get(s.id);
    if (!m) {
      const el = document.createElement('button'); el.className = 'pin'; el.textContent = s.id; el.onclick = e => { e.stopPropagation(); S.sel = s.id; panel(); changed(); };
      m = new maplibregl.Marker({ element: el, draggable: true }).setLngLat([s.lon, s.lat]).addTo(map); pins.set(s.id, m);
      m.on('dragend', async () => { const { lng, lat } = m.getLngLat(), c = byId(s.id, D); if (!onMap({ lon: lng, lat })) { say(OFF); m.setLngLat([c.lon, c.lat]); return; } if (!await seen(lng, lat)) { m.setLngLat([c.lon, c.lat]); return; } settle(byId(s.id, D) ?? c, lng, lat); S.sel = s.id; edit(); });
    }
    m.setLngLat([s.lon, s.lat]); m.getElement().dataset.on = s.id === S.sel; const was = byId(s.id); m.getElement().dataset.draft = !was || was.lon !== s.lon || was.lat !== s.lat; m.getElement().setAttribute('aria-label', `Station ${s.id}, ${s.name}`);
  }
}
/** A beam that has never been aimed starts out pointing at the station it is paired with */
const point = s => { if (isBeam(s) && s.aim === undefined && s.az === undefined) s.aim = (S.pair.includes(s.id) && byId(S.pair.find(x => x !== s.id), D) || D.stations.find(x => x !== s))?.id; };
const OFF = 'That is off the edge of the map.', seen = (lon, lat) => look([{ lon, lat }]).then(() => true, e => { say(`Could not read the map there: ${e.message}`); return false; });
/** Put a station on what is under it: a rooftop on a building, otherwise the ground */
function settle(s, lon, lat) {
  s.lon = lon; s.lat = lat; const on = at(...toSvy(lon, lat)).b > 0;
  if (on && s.mount === 'ground') { s.mount = 'roof'; } if (!on && s.mount !== 'ground') { s.mount = 'ground'; s.height = PRESETS[s.kit].height; }
}
let adding = false, sayT;
function say(t) { const h = $('#hint'); h.textContent = t; h.hidden = false; clearTimeout(sayT); sayT = setTimeout(() => { h.hidden = true; if (adding) startAdd(); }, 2600); }
function startAdd() { adding = true; clearTimeout(sayT); map.getCanvas().style.cursor = 'crosshair'; $('#hint').innerHTML = 'Click the map to place the station <button>Cancel</button>'; $('#hint').hidden = false; $('#hint button').onclick = endAdd; }
function endAdd() { adding = false; map.getCanvas().style.cursor = ''; $('#hint').hidden = true; }
$('#add').onclick = () => { if (D.stations.length >= 8) return say('Eight stations is the limit for now.'); startAdd(); };
addEventListener('keydown', e => { if (e.key === 'Escape' && adding) endAdd(); });
map.on('click', async e => {
  if (!adding) return; const { lng, lat } = e.lngLat; if (!onMap({ lon: lng, lat })) return say(OFF); adding = false; if (!await seen(lng, lat)) { endAdd(); return; }
  const id = 'ABCDEFGH'.split('').find(x => !byId(x, D) && !byId(x)) || 'ABCDEFGH'.split('').find(x => !byId(x, D)), s = { id, name: 'Station ' + id, mount: 'ground', ...preset(D.unit[0] === '@' ? byId(D.unit.slice(1), D)?.kit ?? kitsOf(D)[0] : D.unit, D.band) }; settle(s, lng, lat);
  D.stations.push(s); point(s); S.sel = id; endAdd(); edit();
});
/** Measured values under the pointer, kept to what holds at the chosen share of spots */
const hover = m => { const x = m + needed(S.mode, S.phy), g = phy.deliver(S.mode, x, S.phy); return `<br>${snrName()} ${x.toFixed(0)} dB${g ? g.on ? `, ${g.name}, ${mbit(g.rate)}<br>Bit errors ${odds(g.raw)} before correction` : ', no lock' : ''}`; };
map.on('mousemove', e => {
  const t = $('#tip'), p = toSvy(e.lngLat.lng, e.lngLat.lat), put = () => { t.hidden = false; const W = $('#map').clientWidth; t.style.left = Math.min(e.point.x + 14, W - 260) + 'px'; t.style.top = e.point.y + 14 + 'px'; };
  if (!field || adding || !inside(meta, ...cellAt(meta, ...p))) { t.hidden = true; return; }
  const [c, r] = cellAt(grid, ...p); if (!inside(grid, c, r)) { t.innerHTML = '<b>Not worked out here</b>Outside the outlined area'; put(); return; }
  const i = Math.min(OH - 1, r >> 1) * OW + Math.min(OW - 1, c >> 1), m = field.m[i], g = grade(m, S.mode), s = field.list[field.who[i]], k = r * grid.w + c, why = CAUSES[field.why[i]];
  const hit = map.getLayer('buildings') && S.layers.buildings ? map.queryRenderedFeatures(e.point, { layers: ['buildings'] })[0] : null, b = hit?.properties;
  const src = { hdb: 'HDB floor count', osm_height: 'mapped height', osm_levels: 'mapped floors', cv_levels: 'height estimate with street-photo input', cv_fused: 'multi-source + street CV', fused: 'multi-source 3D estimate', satellite: 'satellite estimate', guess: 'height is a guess', photo: 'measured on street photos' };
  t.innerHTML = `${s ? `<b>${g.r} ${g.name} ${S.scope === 'net' ? 'with ' + s.id : ''}</b>${m > -40 ? `${m >= 0 ? '+' : '−'}${Math.abs(m).toFixed(0)} dB margin` : 'Far below the noise'}${why ? `, held back by ${why.name.toLowerCase()}` : ''}${m > -20 ? hover(m) : ''}` : ''}${b ? `<br>${esc(b.n || 'Building')}, ${Math.round(b.h)} m${b.l ? ` (${b.l} fl)` : ''}, ${src[b.s] || b.s}${b.c ? `. Confirmed on photos` : ''}${key.has(hit.id + 1) ? '. Decides part of this map' : ''}` : grid.can[k] ? `<br>Trees ${Math.round(grid.can[k] / 10)} m` : ''}`;
  put();
});
let viewT; map.on('moveend', () => { drawTrees(); clearTimeout(viewT); viewT = setTimeout(() => { const c = map.getCenter(); S.view = { center: [c.lng, c.lat], zoom: map.getZoom(), pitch: map.getPitch(), bearing: map.getBearing() }; save(); }, 400); });
map.getCanvas().addEventListener('mouseleave', () => $('#tip').hidden = true);

// ---------- panels ----------
const seg = (el, opts, cur, on) => { el.innerHTML = Object.entries(opts).map(([k, l]) => `<button type="button" data-k="${k}" aria-pressed="${String(k) === String(cur)}">${l}</button>`).join(''); el.querySelectorAll('button').forEach(b => b.onclick = () => on(b.dataset.k)); };
const options = (o, cur) => Object.entries(o).map(([k, l]) => `<option value="${k}" ${String(k) === String(cur) ? 'selected' : ''}>${l}</option>`).join('');
/** Change band or kind of link: every station and the other end get matching equipment */
function retune(band, mode, f) {
  const was = MODES[D.mode].fam, newBand = band !== D.band; D.band = band; D.f = f; D.mode = BANDS[band].modes.includes(mode) ? mode : BANDS[band].modes[0];
  if (newBand || MODES[D.mode].fam !== was) {
    for (const s of D.stations) { const mount = s.mount, h = s.height; Object.assign(s, preset(swapKit(s.kit, D.mode), band)); if (mount === 'indoor' || MODES[D.mode].fam === was) s.height = h; point(s); }
    const old = D.unit; if (D.unit[0] !== '@') D.unit = swapKit(D.unit, D.mode); if (D.unit !== old) D.uh = PRESETS[D.unit].height;
  }
  edit();
}

// ---------- draft, apply, undo ----------
const same = (a, b) => JSON.stringify({ ...a, name: 0 }) === JSON.stringify({ ...b, name: 0 });
function diffs() {
  const out = [], n = v => v ?? 'auto', P = { power: ['power', 'W'], height: ['antenna', 'm up'], gain: ['gain', 'dBi'], feeder: ['feeder loss', 'dB'], up: ['gain straight up', 'dBi'], sens: ['sensitivity', 'µV'], nf: ['noise figure', 'dB'] };
  if (D.f !== S.f) out.push(`${S.f} to ${D.f} MHz`); if (D.mode !== S.mode) out.push(MODES[D.mode].label); if (D.dir !== S.dir) out.push(DIRS[D.dir]);
  if (D.conf !== S.conf) out.push(`holds at ${D.conf}% of spots`); if (D.unit !== S.unit) out.push(`other end: ${D.unit[0] === '@' ? 'same as ' + D.unit.slice(1) : PRESETS[D.unit].label}`); if (D.uh !== S.uh) out.push(`other end ${D.uh} m up`); if (D.fof2 !== S.fof2) out.push(`foF2 ${n(D.fof2)} MHz`);
  const a = S.phy, b = D.phy, mc = p => p.mc ? phy.MODCODS[p.mc - 1].name : 'fastest that fits';
  if (a.bw !== b.bw) out.push(`bandwidth ${b.bw} MHz`); if (a.ro !== b.ro) out.push(`roll-off ${b.ro}`); if (a.mc !== b.mc) out.push(`coding ${mc(b)}`); if (a.mcs !== b.mcs) out.push(b.mcs < 0 ? 'fastest rate that fits' : `rate MCS ${b.mcs}`);
  if ((a.eq !== 0) !== (b.eq !== 0)) out.push(b.eq ? 'with equaliser' : 'no equaliser'); if (a.spare !== b.spare) out.push(`receiver ${b.spare} dB worse than ideal`); if (a.int !== b.int) out.push(b.int == null ? 'no interference' : `interference ${b.int} dBm`); if (a.speed !== b.speed) out.push(`moving at ${b.speed} km/h`);
  if (D.area !== S.area) out.push(D.area === 'island' ? 'work on the whole island' : 'work around the stations');
  for (const d of D.stations) {
    const s = byId(d.id); if (!s) { out.push(`add ${d.id}`); continue; } if (same(s, d)) continue;
    if (s.lon !== d.lon || s.lat !== d.lat) out.push(`move ${d.id}`); if (s.kit !== d.kit) { out.push(`${d.id}: ${PRESETS[d.kit].label}`); continue; }
    if (isBeam(s) !== isBeam(d)) out.push(`${d.id} ${isBeam(d) ? 'directional' : 'omni'}`); else if (isBeam(d) && (s.aim !== d.aim || s.az !== d.az || s.tilt !== d.tilt)) out.push(`${d.id} points ${byId(d.aim, D) ? 'at ' + d.aim : `${antOf(d, D).az}°`}${d.tilt ? `, tilted ${d.tilt}°` : ''}`);
    if (s.mount !== d.mount) out.push(`${d.id} ${{ roof: 'on the roof', indoor: 'inside', ground: 'at ground level' }[d.mount]}`);
    if (D.band === S.band) for (const k in P) if (s[k] !== d[k]) out.push(`${d.id} ${P[k][0]} ${+(+s[k]).toFixed(2)} to ${+(+d[k]).toFixed(2)} ${P[k][1]}`);
  }
  for (const s of S.stations) if (!byId(s.id, D)) out.push(`remove ${s.id}`);
  return out;
}
/** Something in the draft changed: show it in the controls and ask, but leave the map alone */
let edited = ''; addEventListener('change', e => { edited = e.target.dataset.p ? `[data-p="${e.target.dataset.p}"]` : e.target.id && '#' + e.target.id; }, true);
function edit() { panel(); drawPins(); legend(); bar(); }
function bar() {
  const d = diffs(), el = $('#apply'); el.hidden = !d.length; status(); if (!d.length) return;
  el.querySelector('b').textContent = d.slice(0, 3).join(', ') + (d.length > 3 ? ` and ${d.length - 3} more` : '');
  const low = edited && innerWidth <= 760 && document.querySelector(edited)?.getBoundingClientRect().bottom - el.getBoundingClientRect().top + 12; if (low > 0) scrollBy(0, low); // on a phone the bar must not sit on the field just changed
}
/** Every station you changed is traced again, also for power, which scales the result but does not move the rays */
function apply() {
  if (!diffs().length) return;
  const hit = D.stations.filter(d => { const s = byId(d.id); return !s || !same(s, d); }).map(d => d.id);
  Object.assign(S, clone(D)); syncSelection();
  for (const id of hit) {
    const s = byId(id), k = spot(s), c = cover.get(covKey(s));
    if (c && wantsRays()) invalidateRays(c);
    for (const l of [...links.keys()]) if (l.split('/').includes(k)) links.delete(l);
    if (hit.length === 1 && S.pair[1] !== id && S.pair[0] !== id && S.stations.length > 1) S.pair = [S.pair[0], id];
  }
  audio.stop(); playing = false; edit(); changed();
}
function undo() { D = simOf(S); if (!byId(S.sel)) S.sel = S.stations[0]?.id; edit(); }
$('#apply .primary').onclick = apply; $('#apply .quiet').onclick = undo;
addEventListener('keydown', e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { document.activeElement?.blur(); apply(); } });

function changed(what = 'all') { save(); drawPins(); if (what === 'all') { recompute(); legend(); } else paintSoon(); if (S.tab === 'sat') passes(); }
let raf; const paintSoon = () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(() => { if (!busy) paint(); else legend(); drawLinks(); }); };

function panel() {
  seg($('#band'), Object.fromEntries(Object.entries(BANDS).map(([k, b]) => [k, b.label])), D.band, k => retune(k, D.mode, BANDS[k].f));
  $('#freq').value = D.f; $('#mode').innerHTML = options(Object.fromEntries(BANDS[D.band].modes.map(k => [k, MODES[k].label])), D.mode);
  areaPanel(); phyPanel(); $('#hf').hidden = D.band !== 'hf'; $('#fof2').value = fof2(D).toFixed(1);
  $('#hfnote').textContent = `${D.fof2 ? 'Set by you' : iono.fof2 ? `Live from ${iono.name}, ${iono.age_min} min ago` : 'Typical for this hour, no live reading'}. Skywave works below ${(fof2(D) * 0.95).toFixed(1)} MHz.`;
  $('#stations').innerHTML = D.stations.map(s => {
    const on = s.id === S.sel, roof = at(...toSvy(s.lon, s.lat))?.b > 0;
    return `<li class="st" data-on="${on}" data-id="${s.id}"><button aria-expanded="${on}"><span class="tag">${s.id}</span><span><b>${esc(s.name)}</b><small>${siteText(s)}</small></span></button>${on ? `<div class="edit">
      <input class="name" data-p="name" aria-label="Station name" maxlength="40" value="${esc(s.name)}">
      <label class="field">Equipment <select data-p="kit" style="width:190px">${options(kitsFor(D.mode), s.kit)}</select></label>
      ${isBeam(s) && D.f >= 30 ? `<label class="field">Points at <select data-p="aim">${options({ '': 'Set direction', ...Object.fromEntries(D.stations.filter(x => x !== s).map(x => [x.id, `${x.id}, ${esc(x.name)}`])) }, byId(s.aim, D) ? s.aim : '')}</select></label>
      ${byId(s.aim, D) ? '' : `<label class="field">Direction from north <span><input type="number" data-p="az" min="0" max="360" step="1" value="${Math.round(s.az ?? 0)}">°</span></label>`}
      <label class="field">Tilt up <span><input type="number" data-p="tilt" min="-90" max="90" step="1" value="${s.tilt ?? 0}">°</span></label>` : ''}
      ${roof ? '<div class="seg" data-mount role="group" aria-label="Position in the building"></div>' : ''}
      ${s.mount === 'indoor' ? `<label class="field">Floor <input type="number" data-p="floor" min="1" max="70" value="${Math.max(1, Math.round((s.height - 1.5) / 2.8) + 1)}"></label>` : `<label class="field">Antenna above ${s.mount === 'roof' ? 'roof' : 'ground'} <span><input type="number" data-p="height" min="0.5" max="150" step="0.5" value="${s.height}"> m</span></label>`}
      <label class="field">Power <span><input type="number" data-p="power" min="0" max="2000" step="any" value="${s.power}"> W</span></label>
      <details ${panel.adv ? 'open' : ''}><summary>Antenna and receiver</summary>
        ${D.f >= 30 ? `<label class="field">Antenna shape <select data-p="pat">${options({ omni: 'Omni, all round', beam: 'Yagi or other beam' }, isBeam(s) ? 'beam' : 'omni')}</select></label>` : ''}
        <label class="field">Antenna gain <span><input type="number" data-p="gain" min="-20" max="25" step="0.5" value="${s.gain}"> dBi</span></label>
        <label class="field">Feeder loss <span><input type="number" data-p="feeder" min="0" max="20" step="0.5" value="${s.feeder}"> dB</span></label>
        ${D.band === 'hf' ? `<label class="field">Gain straight up <span><input type="number" data-p="up" min="-40" max="12" step="0.5" value="${s.up}"> dBi</span></label>` : ''}${MODES[D.mode].fam === 'voice' ? `<label class="field">Sensitivity <span><input type="number" data-p="sens" min="0.05" max="5" step="0.01" value="${s.sens}"> µV</span></label>` : `<label class="field">Receiver noise figure <span><input type="number" data-p="nf" min="0" max="20" step="0.5" value="${s.nf ?? MODES[D.mode].nf}"> dB</span></label>`}</details>
      <div class="row"><button data-act="go">Show on map</button><button data-act="del" class="quiet">Remove</button></div></div>` : ''}</li>`;
  }).join('') || '<li class="muted" style="padding:8px">Add a station to see how far it reaches.</li>';
  $('#stations').querySelectorAll('.st').forEach(li => {
    const s = byId(li.dataset.id, D); li.querySelector('button').onclick = () => { if (S.sel === s.id) return; S.sel = s.id; panel(); changed(); };
    const m = li.querySelector('[data-mount]'); if (m) seg(m, { roof: 'On the roof', indoor: 'Inside' }, s.mount, k => { s.mount = k; s.height = k === 'roof' ? Math.min(PRESETS[s.kit].height, 10) : 1.5 + 2.8 * 4; edit(); });
    li.querySelectorAll('[data-p]').forEach(i => i.onchange = () => {
      const k = i.dataset.p;
      if (k === 'kit') { const h = s.height, mount = s.mount; Object.assign(s, preset(i.value, D.band)); if (mount === 'indoor') s.height = h; point(s); }
      else if (k === 'pat') { s.pat = i.value; point(s); }
      else if (k === 'aim') { if (!i.value) s.az = Math.round(antOf(s, D).az); s.aim = i.value; }
      else if (k === 'name') { s.name = i.value.trim() || 'Station ' + s.id; const live = byId(s.id); if (live) live.name = s.name; panel(); changed('paint'); return; } // a name needs no tracing
      else { const v = Math.min(+i.max, Math.max(+i.min, parseFloat(i.value))); if (!Number.isFinite(v)) { panel(); return; } if (k === 'floor') s.height = 1.5 + 2.8 * (Math.round(v) - 1); else s[k] = v; }
      edit();
    });
    const d = li.querySelector('details'); if (d) d.ontoggle = () => { panel.adv = d.open; };
    li.querySelector('[data-act=go]')?.addEventListener('click', () => goTo([s.lon, s.lat], Math.max(16, map.getZoom())));
    li.querySelector('[data-act=del]')?.addEventListener('click', () => { D.stations = D.stations.filter(x => x !== s); S.sel = D.stations[0]?.id; edit(); });
  });
}
$('#freq').onchange = e => { const v = +e.target.value; if (v >= 1.8 && v <= 6000) retune(bandOf(v), D.mode, v); else panel(); };
$('#mode').onchange = e => retune(D.band, e.target.value, D.f);
$('#fof2').onchange = e => { const v = +e.target.value; D.fof2 = v >= 1 && v <= 25 ? v : null; edit(); };

/** "Both ways" follows the weaker direction, so raising the stronger side's power changes nothing. Say so. */
function weaker() {
  const s = sel(); if (S.dir !== 'both' || MODES[S.mode].oneWay || !s) return '';
  const [out, inn] = margins(s), gap = Math.round(Math.abs(out - inn));
  return gap < 1 ? '' : `<p class="muted">Limited by the ${out < inn ? `signal from ${s.id}` : `reply to ${s.id}`}, ${gap} dB weaker. ${out < inn ? '' : `More power at ${s.id} will not extend this map.`}</p>`;
}
/** Which part of the map is worked on. Not shown when the whole map fits in one window of 5 m cells. */
function areaPanel() {
  const el = $('#area'); el.hidden = whole(meta).step === 1; if (el.hidden) return;
  el.innerHTML = `<div class="field"><span>Area</span><div class="seg" role="group" aria-label="Area worked on"></div></div><p class="muted">${D.area !== S.area ? D.area === 'island' ? 'Everything, in 10 m squares' : 'Up to 16 by 16 km, in 5 m squares' : win ? `Now ${says(meta, win)}${past ? '. Signals may reach further' : ''}` : ''}</p>`;
  seg(el.querySelector('.seg'), { auto: 'Around stations', island: 'Whole island' }, D.area, k => { D.area = k; edit(); });
}
/** Settings of the data link itself */
function phyPanel() {
  const p = D.phy, el = $('#phy'), open = el.querySelector('details')?.open, dvb = D.mode === 'dvbs2', num = (k, label, min, max, step, unit, v = p[k]) => `<label class="field">${label} <span><input type="number" data-phy="${k}" min="${min}" max="${max}" step="${step}" value="${v ?? ''}" ${k === 'int' ? 'placeholder="none"' : ''}> ${unit}</span></label>`;
  el.innerHTML = `${dvb ? `${num('bw', 'Bandwidth', 0.05, 72, 'any', 'MHz')}<label class="field">Roll-off <select data-phy="ro">${options(Object.fromEntries(phy.ROLLOFFS.map(r => [r, r])), p.ro)}</select></label>
    <label class="field">Coding (MODCOD) <select data-phy="mc">${options({ 0: 'Fastest that fits', ...Object.fromEntries(phy.MODCODS.map(m => [m.modcod, m.name])) }, p.mc)}</select></label><label class="field">Receiver has equaliser <select data-phy="eq">${options({ 1: 'Yes', 0: 'No' }, p.eq === 0 ? 0 : 1)}</select></label><p class="muted">${mbit(phy.symbolRate(p.bw * 1e6, p.ro)).replace('bit/s', 'symbols/s')}</p>` : ''}
    ${D.mode === 'wifi' ? `<label class="field">Rate (MCS) <select data-phy="mcs">${options({ '-1': 'Fastest that fits', ...Object.fromEntries(phy.MCS.map(m => [m.mcs, `${m.mcs}: ${m.name}`])) }, p.mcs)}</select></label>` : ''}
    <details ${open ? 'open' : ''}><summary>Receiver, interference and movement</summary>${num('int', 'Unwanted signal at the receiver', -160, 0, 1, 'dBm')}${num('speed', 'Moving at', 0, 1000, 1, 'km/h')}${num('spare', 'Receiver worse than ideal by', 0, 12, 0.1, 'dB')}${dvb ? '' : '<p class="muted">About 5 dB for the GNU Radio Wi-Fi receiver.</p>'}</details>`;
  el.querySelectorAll('[data-phy]').forEach(i => i.onchange = () => { const k = i.dataset.phy, v = parseFloat(i.value); if (k === 'int' && i.value === '') D.phy.int = null; else if (!Number.isFinite(v)) return edit(); else D.phy[k] = i.min === '' || i.min === undefined ? v : Math.min(+i.max, Math.max(+i.min, v)); edit(); });
}
function legend() {
  const el = $('#legend'), gr = grades(S.mode), pct = gr.map(() => 0);
  if (field) { field.n ||= gr.reduce((n, g, k) => { n[k] = 0; return n; }, []); if (field.of !== S.mode) { field.of = S.mode; const n = field.n.fill(0), [a, b, c, d] = gr.map(g => g.min); for (const v of field.m) if (v >= d) n[v >= a ? 0 : v >= b ? 1 : v >= c ? 2 : 3]++; } field.n.forEach((v, k) => { pct[k] = v; }); }
  const km = n => { if (!field) return ''; const v = n * (STRIDE * grid.cell) ** 2 / 1e6; return v.toFixed(v < 1 && v > 0 ? 2 : 1) + ' km²'; };
  const cp = [0, 0, 0, 0]; if (field && S.show === 'cause') for (let i = 0; i < field.m.length; i++) if (field.m[i] < gr[1].min) cp[field.why[i]]++;
  const sc = scale(), cs = [0, 0, 0, 0]; if (sc && field) { const lut = Array.from({ length: 1000 }, (_, i) => sc.at(i / 4 - 100)); for (let i = 0; i < field.m.length; i++) { const k = lut[Math.max(0, Math.min(999, Math.round((field.m[i] + 100) * 4)))]; if (k >= 0) cs[k]++; } }
  el.innerHTML = `<label class="field">Map shows <select id="show">${options({ signal: 'Link quality', cause: 'What blocks it', snr: `Signal over noise (${snrName()})`, ...(MODES[S.mode].digital ? { ber: 'Bit errors (BER)', rate: 'Throughput' } : {}) }, S.show)}</select></label>
  ${sc ? `<p class="muted">${sc.note}</p><ul>${sc.list.map((c, i) => `<li><span class="sw" style="background:${c.color}"></span><span>${c.label}</span><span class="muted">${km(cs[i])}</span></li>`).join('')}</ul>` : S.show === 'signal' ? `<ul>${gr.map((g, i) => `<li title="${g.say}"><span class="sw ${ink(g)}" style="background:${g.color}">${g.r}</span><span>${g.name}</span><span class="muted">${km(pct[i])}</span></li>`).join('')}</ul>` : S.show === 'cause' ? `<p class="muted">Main obstacle where the link is grade 3 or worse</p><ul>${CAUSES.slice(1).map((g, i) => `<li><span class="sw" style="background:${g.color}"></span><span>${g.name}</span><span class="muted">${km(cp[i + 1])}</span></li>`).join('')}</ul>` : ''}
  ${S.lod ? `<ul class="key" title="Deciding buildings block 80% of the spots that could go either way">${[['#7fb2ee', `${[...key].filter(b => !checked.has(b)).length.toLocaleString('en')} decide this map, unchecked`], ['#e0b04a', `${checked.size.toLocaleString('en')} confirmed on photos`], ['#3b444c', 'Little or no effect']].map(([c, t]) => `<li><span class="sw" style="background:${c}"></span><span>${t}</span></li>`).join('')}</ul>` : ''}
  <div class="extra"><div class="seg" id="scope" role="group" aria-label="Stations shown"></div>${MODES[D.mode].oneWay ? '' : '<div class="seg" id="dir" role="group" aria-label="Direction"></div>'}${weaker()}
  <label class="field">Other end <select id="unit">${options({ ...kitsFor(D.mode), ...Object.fromEntries(D.stations.map(s => ['@' + s.id, `Same as ${s.id}, ${esc(s.name)}`])) }, D.unit)}</select></label><label class="field">Its height <span><input type="number" id="uh" min="0.5" max="150" step="0.5" value="${D.uh}"> m</span></label><label class="field">Holds at <select id="conf">${options({ 50: '50% of spots', 80: '80% of spots', 95: '95% of spots' }, D.conf)}</select></label></div>`;
  $('#show').onchange = e => { S.show = e.target.value; save(); applyLayers(); paint(); };
  seg($('#scope'), { net: 'Whole net', one: `Only ${S.sel || ''}` }, S.scope, k => { S.scope = k; changed(); });
  if ($('#dir')) seg($('#dir'), DIRS, D.dir, k => { D.dir = k; edit(); });
  $('#unit').onchange = e => { D.unit = e.target.value; D.uh = D.unit[0] === '@' ? D.uh : PRESETS[D.unit].height; edit(); }; $('#uh').onchange = e => { const v = +e.target.value; if (v >= 0.5 && v <= 150) D.uh = v; edit(); }; $('#conf').onchange = e => { D.conf = +e.target.value; edit(); };
}
function layersPanel() {
  const L = { buildings: 'Buildings', forest: 'Forest and trees', boundary: 'Electoral boundaries (GE2025)' }, B = { ...(offline ? {} : { street: 'OneMap streets' }), s2: 'Sentinel-2 photo, 2025 to 2026', s1: 'Sentinel-1 radar, late 2026' };
  $('#layers>div').innerHTML = `${both ? `<label class="field">Map data <select id="mapdata">${options({ singapore: 'Singapore', [PILOT]: 'Boon Lay pilot' }, REGION)}</select></label>` : ''}<h3>Background</h3>${Object.entries(B).map(([k, l]) => `<label><input type="radio" name="base" value="${k}" ${background() === k ? 'checked' : ''}>${l}</label>`).join('')}<h3>On top</h3>${Object.entries(L).map(([k, l]) => `<label><input type="checkbox" value="${k}" ${S.layers[k] ? 'checked' : ''}>${l}</label>`).join('')}<label><input type="checkbox" id="covon" ${S.show !== 'none' ? 'checked' : ''}>Coverage</label><label><input type="checkbox" id="lod" ${S.lod ? 'checked' : ''}>Buildings that decide the map</label><p class="muted">${S.lod ? 'Where a wrong height would change this map most.' : 'Sand-coloured buildings have a guessed height.'}</p><h3>Data credits</h3><p class="muted credits">Buildings: OpenStreetMap (ODbL). Contains HDB and Elections Department data from data.gov.sg under the <a target="_blank" rel="noopener" href="https://data.gov.sg/open-data-licence">Singapore Open Data Licence</a>. Heights: Google Open Buildings (ODbL / CC BY 4.0), GlobalBuildingAtlas LoD1 (TUM 2025, CC BY-NC 4.0), Overture Maps (ODbL), Copernicus DEM GLO-30, with estimates from street-level CV on <a target="_blank" rel="noopener" href="https://kartaview.org">KartaView</a> photos (CC BY-SA). Trees: Meta/WRI canopy, <a target="_blank" rel="noopener" href="https://doi.org/10.3390/data4030116">Gaw et al. 2019</a>, ESA WorldCover, Impact Observatory, Hansen/UMD, OpenStreetMap, © Trees.sg / NParks via sgtreesdata (reuse terms unverified). Redistribution of the combined map remains unresolved. See NOTICE.txt. Ground: GEDTM30 (CC BY 4.0). Contains modified Copernicus Sentinel data.</p>`;
  $('#layers>div').onchange = e => { const t = e.target; if (t.name === 'base') S.base = t.value; else if (t.id === 'mapdata') { params.set('region', t.value); location.search = params.toString(); return; } else if (t.id === 'lod') { S.lod = t.checked; if (S.lod) readChecked(); layersPanel(); legend(); } else if (t.id === 'covon') { S.show = t.checked ? 'signal' : 'none'; legend(); if (t.checked) paint(); } else S.layers[t.value] = t.checked; save(); applyLayers(); };
}
const tilt = () => seg($('#tilt'), { plan: 'Plan', '3d': '3D' }, S.tilt, k => { S.tilt = k; save(); tilt(); map.easeTo({ pitch: k === '3d' ? 48 : 0, bearing: k === '3d' ? -18 : 0 }); });

let names = null, searchId = 0;
const readNames = () => names ??= fetch(`data/${REGION}/names.json`).then(r => r.json()).then(l => l.map(([n, x, y]) => ({ n, k: n.toLowerCase(), c: [x, y] }))).catch(() => { names = null; return null; });
const input = $('#q'), hits = $('#hits');
input.onfocus = readNames;
function dismissSearch() { searchId++; hits.hidden = true; hits.replaceChildren(); }
input.onkeydown = e => { if (e.key === 'Escape') dismissSearch(); };
document.addEventListener('pointerdown', e => { if (!$('#search').contains(e.target)) dismissSearch(); });
/** Keep only seven distinct names, shortest first. Break ties and duplicate names by distance. */
function find(all, words, [x, y]) {
  const best = [];
  for (const h of all) {
    if (best.length === 7 && h.k.length > best[6].k.length || !words.every(q => h.k.includes(q))) continue;
    const d = (h.c[0] - x) ** 2 + (h.c[1] - y) ** 2;
    const i = best.findIndex(o => o.k === h.k);
    if (i >= 0) {
      if (best[i].d <= d) continue;
      best.splice(i, 1);
    }
    const j = best.findIndex(o => o.k.length > h.k.length || o.k.length === h.k.length && o.d > d);
    if (j >= 0 || best.length < 7) best.splice(j < 0 ? best.length : j, 0, { ...h, d });
    if (best.length > 7) best.pop();
  }
  return best;
}
async function search(first) {
  dismissSearch();
  const id = searchId, words = input.value.toLowerCase().trim().split(/\s+/).filter(Boolean);
  if (!words.length) return;
  const all = await readNames();
  if (searchId !== id) return;
  const hit = all ? find(all, words, map.getCenter().toArray()) : [];
  const choose = h => { dismissSearch(); input.value = h.n; input.blur(); goTo(h.c, 17); };
  if (first && hit.length) return choose(hit[0]);
  hits.innerHTML = hit.map((x, i) => `<li><button type="button" data-i="${i}">${esc(x.n)}</button></li>`).join('') || (all ? '<li><p>Nothing by that name on the map</p></li>' : '<li><p>Could not load names. Try again.</p></li>');
  hits.hidden = false;
  hits.querySelectorAll('button').forEach(b => b.onclick = () => choose(hit[b.dataset.i]));
}
input.oninput = () => search(false);
$('#search').onsubmit = e => { e.preventDefault(); search(true); };

function tab(t) { S.tab = t; save(); document.querySelectorAll('[data-tab]').forEach(b => b.setAttribute('aria-selected', b.dataset.tab === t)); $('#link').hidden = t !== 'link'; $('#perf').hidden = t !== 'perf'; $('#sat').hidden = t !== 'sat'; fold(false); if (t === 'sat') passes(); else drawLinks(); }
function fold(f) { $('#dock').dataset.folded = f; $('#fold').textContent = f ? 'Show' : 'Hide'; $('#fold').setAttribute('aria-expanded', !f); map.resize(); }
document.querySelectorAll('[data-tab]').forEach(b => b.onclick = () => tab(b.dataset.tab));
$('#fold').onclick = () => { fold($('#dock').dataset.folded !== 'true'); if (S.tab !== 'sat') drawLinks(); };
$('#matrix').onclick = e => { const p = e.target.dataset.pair; if (p) { S.pair = p.split(','); audio.stop(); playing = false; save(); drawLinks(); } };
new ResizeObserver(() => { map.resize(); section(sect); }).observe($('#section'));

document.querySelectorAll('[data-fit]').forEach(b => b.onclick = () => frame(b.dataset.fit, 900)); $('[data-fit=all]').textContent = REGION === 'singapore' ? 'Island' : 'All';
panel(); layersPanel(); tilt(); legend(); status(); look(D.stations).then(panel, () => {});
map.on('load', () => { applyLayers(); drawPins(); tab(S.tab || 'link'); if (kept) map.jumpTo(kept); else frame('all'); engineState().then(compute); if (!offline) fetch('api/ionosphere').then(r => r.json()).then(j => { iono = j; panel(); if (S.f < 30) { paint(); drawLinks(); } }).catch(() => {}); });
window.planner = { S, term, get D() { return D; }, apply, edit, K, get bid() { return bid; }, get win() { return win; }, range, here, phy, arrivals, channelFile, scale, get key() { return key; }, get sharpening() { return sharpening; }, map, solve, byId, get cover() { return cover; }, get grid() { return grid; }, compute, predict }; // for tests and the console
