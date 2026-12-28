// Replacing the quick map with the full one: rays and path model must belong together.  node tests/sharpen.test.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { arrays } from '../app/js/engine.js';
// main.js needs a page and a map, so the block under test is cut out and given stand-ins
const src = fs.readFileSync(process.argv[2] ?? new URL('../app/js/main.js', import.meta.url), 'utf8'), a = src.indexOf('const RAYS = '), b = src.indexOf('let gen = 0;', a);
assert.ok(a > 0 && b > a, 'block found in main.js');
function setup({ rough = true } = {}) {
  const w = { cover: new Map(), paints: [], posts: [], old: false, decided: 0, onSweep() {}, reply: n => [n === 5e7 ? 70 : 60, 200] };
  const env = { cover: w.cover, covKey: s => s.id, SAB: ArrayBuffer, STRIDE: 2, REGION: 'x', win: {}, S: { f: 145 }, arrays, unitHeight: () => 1.5, xyz: () => ({}), term: () => ({}), antOf: () => null,
    status() {}, deciding() { w.decided++; }, diffs: () => [], paint: () => w.paints.push([...w.cover.get('A').best]), document: { hidden: false }, performance: { now: () => 1e9 }, setTimeout: f => queueMicrotask(f), addEventListener() {}, console: { warn() {} },
    async sweepAll(s, c) { c.loss.set([90, 95]); c.best.set([85, 88]); c.adders.set([5, 6]); await w.onSweep(s); },
    async post(_, m) { w.posts.push(m.rays); const g = await w.reply(m.rays); return { arrayBuffer: async () => Float32Array.from(g).buffer }; } };
  Object.assign(w, Function(...Object.keys(env), src.slice(a, b) + '; return { trace, sharpen, invalidateRays, get dense() { return dense; } };')(...Object.values(env)));
  w.add = id => { const c = { ...arrays(2), rays: false, passes: 0, rough }; c.loss.set([80, 99]); c.best.set([80, 99]); c.adders.set([20, 1]); w.cover.set(id, c); return c; };
  w.go = (...ids) => w.sharpen(ids.map(id => ({ id })), () => w.old); return w;
}
const fail = n => { if (n === 8e8) throw new Error('GPU'); return [70, 200]; };
const T = {
  async 'an in-flight trace cannot undo Apply even when both runs start on pass zero'() {
    const w = setup(), c = w.add('A');
    let land;
    w.reply = () => new Promise(ok => { land = ok; });
    const late = w.trace({ id: 'A' }, c);
    w.invalidateRays(c);
    land([10, 10]); await late;
    assert.equal(c.passes, 0); assert.equal(c.rays, false);
    assert.deepEqual([...c.best], [80, 99]);
  },
  async 'failed retrace after Apply restores the full street estimate'() {
    for (const rough of [true, false]) {
      const w = setup({ rough }), c = w.add('A');
      if (!rough) c.best.set([85, 88]);
      await w.trace({ id: 'A' }, c);
      await w.go('A');
      w.invalidateRays(c);
      w.reply = () => { throw new Error('offline'); };
      await assert.rejects(w.trace({ id: 'A' }, c), /offline/);
      assert.deepEqual([...c.best], [85, 88]);
      assert.equal(c.rays, false);
    }
  },
  async 'quick rays are mixed again with the full path model, shown, then dense replaces them'() { const w = setup(), c = w.add('A'); await w.trace({ id: 'A' }, c); assert.deepEqual([...c.best], [80, 99]); await w.go('A'); assert.deepEqual(w.paints, [[75, 95], [65, 95]]); assert.equal(c.raw, null); assert.equal(c.passes, 2); },
  async 'dense fails: the accurate mix stays, and the other stations still lose their rough grid'() { const w = setup(), l = ['A', 'B'].map(w.add); w.reply = fail; for (const id of ['A', 'B']) await w.trace({ id }, w.cover.get(id)); await w.go('A', 'B'); for (const c of l) { assert.deepEqual([...c.best], [75, 95]); assert.equal(c.rough, false); assert.equal(c.raw, null); } assert.equal(w.posts.filter(n => n === 8e8).length, 1); assert.equal(w.dense, null); assert.equal(w.decided, 1); },
  async 'cancelled during the sweep: nothing changes and the next run can still finish'() { const w = setup(), c = w.add('A'); await w.trace({ id: 'A' }, c); w.onSweep = () => { w.old = true; }; await w.go('A'); assert.deepEqual([...c.best], [80, 99]); assert.ok(c.rough && c.raw); assert.equal(w.paints.length, 0); w.old = false; w.onSweep = () => {}; w.reply = fail; await w.go('A'); assert.deepEqual([...c.best], [75, 95]); assert.equal(c.raw, null); },
  async 'no rays: the path model, street estimate included, is used as it is'() { const w = setup(), c = w.add('A'); await w.go('A'); assert.deepEqual([...c.best], [85, 88]); assert.equal(w.posts.length, 0); },
  async 'Apply cleared the rays and the retrace failed: held rays are dropped, not used'() { const w = setup(), c = w.add('A'); await w.trace({ id: 'A' }, c); w.invalidateRays(c); await w.go('A'); assert.deepEqual([...c.best], [85, 88]); assert.equal(c.raw, null); },
  async 'two runs trace the same station: still one quick pass, so dense runs'() { const w = setup(), c = w.add('A'); await Promise.all([w.trace({ id: 'A' }, c), w.trace({ id: 'A' }, c)]); assert.equal(c.passes, 1); await w.go('A'); assert.equal(w.posts.at(-1), 8e8); },
  async 'an obsolete quick trace landing late does not replace dense rays'() { const w = setup({ rough: false }), c = w.add('A'); let land; w.reply = () => new Promise(ok => { land = ok; }); const late = w.trace({ id: 'A' }, c); w.reply = n => [n === 5e7 ? 50 : 40, 200]; await w.trace({ id: 'A' }, c); await w.trace({ id: 'A' }, c); land([10, 10]); await late; assert.deepEqual([...c.best], [60, 99]); assert.equal(c.passes, 2); },
  async 'a small window reuses the ray buffer and retains the path fallback'() { const w = setup({ rough: false }), c = w.add('A'), path = c.best; await w.trace({ id: 'A' }, c); assert.equal(c.raw, null); assert.equal(c.pathBest, path); },
};
for (const [n, f] of Object.entries(T)) { try { await f(); console.log('ok  ', n); } catch (e) { console.log('FAIL', n, e.message); process.exitCode = 1; } }
