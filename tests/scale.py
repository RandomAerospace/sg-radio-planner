"""How ray tracing scales to the island: map area, map cell size and ray count, and rings of map detail.
  First `node data/scale/prof.mjs`, then
  uv run python tests/scale.py size <tiles across> <tiles down> <cell> <rays> [...rays]
  uv run python tests/scale.py rings <job number> | cut <job number> | far
Uses a frozen copy of raytrace.py (data/scale/raysnap.py) so results stay comparable while the tracer changes."""
import sys, pathlib, json, time, subprocess, threading, atexit, os
import numpy as np
ROOT = pathlib.Path(__file__).resolve().parents[1]; S = ROOT / "data/scale"; sys.path.insert(0, str(S)); LOCK = ROOT / "data/gpu.lock"
smi = lambda: [int(x) for x in subprocess.check_output(["nvidia-smi", "--query-gpu=memory.used,memory.free", "--format=csv,noheader,nounits"], text=True).split(",")]
held = [0.0]
def lock():
    while True:
        try: os.mkdir(LOCK); held[0] = time.time(); return
        except FileExistsError: time.sleep(2)
def unlock():
    if held[0]: print(f"(gpu held {time.time() - held[0]:.0f} s)", flush=True); held[0] = 0; os.rmdir(LOCK)
atexit.register(unlock)

import raysnap as R
class Scene(R.RayScene):
    """The pilot mesh repeated nx by ny times. Only terrain and buildings; the map sheet is made per call."""
    def __init__(self, nx=1, ny=1, terrain=20):
        import mitsuba as mi, sionna.rt as rt
        self.mi, self.rt = mi, rt; m = json.load(open(ROOT / "app/data/boonlay/meta.json")); d = ROOT / "data/rt/boonlay"
        one = np.load(d / "dtm.npy") / 10.0; self.dtm = np.tile(one, (ny, nx)); self.cell, self.H, self.W = m["cell"], m["h"] * ny, m["w"] * nx
        self.e0, self.n0, self.stride, self.nx, self.ny = m["e0"], m["n1"] - m["h"] * m["cell"], 2, nx, ny
        s = self.scene = rt.load_scene(None); self.wall = rt.RadioMaterial("wall", thickness=0.25, relative_permittivity=5.24, conductivity=0.024); self.ground = rt.RadioMaterial("ground", thickness=1.0, relative_permittivity=1.0, conductivity=0.0)
        z = np.load(d / "buildings.npz"); k = 1 if "v1" in z else ""; v, f = (z[f"v{k}"], z[f"f{k}"]) if f"v{k}" in z else (z["v"], z["f"]); w, h = m["w"] * m["cell"], m["h"] * m["cell"]; n = len(v)
        off = [(i, j) for j in range(ny) for i in range(nx)]; self.lod = {"v": np.concatenate([v + np.array([i * w, j * h, 0], "f4") for i, j in off]), "f": np.concatenate([f + n * t for t in range(len(off))])}
        a = smi()[0]; s.edit(add=[rt.SceneObject(mi_mesh=self._buildings(), name="buildings", radio_material=self.wall)]); b = smi()[0]
        s.edit(add=[rt.SceneObject(mi_mesh=self._sheet(terrain, 0.0), name="terrain", radio_material=self.ground)]); self.mem = (b - a, smi()[0] - b)
        s.tx_array = s.rx_array = rt.PlanarArray(num_rows=1, num_cols=1, pattern="iso", polarization="V"); self.solver = R._load_solver()()
    def rings(self, level, rx):
        """Map sheet from square cells of 1, 2 or 4 grid steps of 10 m. level: one number per 40 m block, 0 = no map there"""
        z = self.dtm[np.ix_(np.minimum(np.arange(self.H // 2 + 1) * 2, self.H - 1), np.minimum(np.arange(self.W // 2 + 1) * 2, self.W - 1))] + rx; V, own = [], np.full((self.H // 2, self.W // 2), -1); n = 0
        for s in (1, 2, 4):
            by, bx = np.nonzero(level == s); k = 4 // s
            if not len(by): continue
            r = (by[:, None] * 4 + np.repeat(np.arange(k), k) * s).ravel(); c = (bx[:, None] * 4 + np.tile(np.arange(k), k) * s).ravel()
            q = [np.stack([(c + j * s) * 10.0, self.H * self.cell - (r + i * s) * 10.0, z[r + i * s, c + j * s]], -1) for i, j in ((0, 0), (0, 1), (1, 0), (1, 1))]; V.append(np.stack(q, 1).reshape(-1, 3))
            for i in range(s):
                for j in range(s): own[r + i, c + j] = np.arange(n, n + len(r))
            n += len(r)
        v = np.concatenate(V).astype("f4"); b = np.arange(n)[:, None] * 4; f = np.concatenate([b + [0, 2, 3], b + [0, 3, 1]], 1).reshape(-1, 3).astype("u4")
        mesh = self.mi.Mesh("rings", len(v), len(f)); p = self.mi.traverse(mesh); p["vertex_positions"] = v.ravel(); p["faces"] = f.ravel(); p.update(); return mesh, own, n
    def trace(self, f, tx, sheet, rays):
        t = time.time(); self._tune(f); self._place(tx); rm = self.solver(self.scene, measurement_surface=sheet, samples_per_tx=int(rays), max_depth=4, refraction=False, diffraction=True, specular_reflection=True)
        g = np.array(rm.path_gain).reshape(-1, 2).mean(-1); return g, time.time() - t

def size(nx, ny, cell, rays):
    peak = [0, 9e9]; stop = threading.Event()
    lock(); base = smi(); print("free before", base[1], "MB", flush=True); t = time.time(); sc = Scene(nx, ny); t1 = time.time() - t
    import drjit as dr; clean = lambda: (dr.sync_thread(), dr.flush_malloc_cache()); a = smi()[0]; clean(); print(f'scene: buildings {sc.mem[0]} terrain {sc.mem[1]} MB, {a - base[0]} MB in all, {smi()[0] - base[0]} MB after clearing the cache', flush=True)
    def watch():
        while not stop.wait(0.15):
            u, fr = smi(); peak[0], peak[1] = max(peak[0], u), min(peak[1], fr)
            if fr < 600: print("OUT OF ROOM", u, fr, flush=True); unlock(); os._exit(3)
    threading.Thread(target=watch, daemon=True).start()
    a = smi()[0]; t = time.time(); sheet = sc._sheet(cell, 1.5); ts = time.time() - t; m = smi()[0] - a; q = json.load(open(S / "jobs.json"))[0]["tx"]; tx = {**q, "e": q["e"] + nx // 2 * 7800, "n": q["n"] + ny // 2 * 7200}
    sc.trace(145.5, tx, sheet, 1e6); print(f"{nx}x{ny} pilots = {56.2 * nx * ny:.0f} km2, {len(sc.lod['f']):,} building faces, map cell {cell} m = {sc.H * sc.W * 25 / cell**2 / 1e6:.2f} M cells | set-up {t1:.1f} s, buildings {sc.mem[0]} MB, terrain {sc.mem[1]} MB, sheet mesh {m} MB", flush=True)
    for n in rays:
        if time.time() - held[0] > 48: unlock(); time.sleep(3); lock()
        clean(); peak[0] = 0; g, t = sc.trace(145.5, tx, sheet, n); time.sleep(.2); print(f"   {n:.0e} rays: {t:.1f} s, peak {peak[0] - base[0]} MB over the start, {smi()[0] - base[0]} MB after, {np.isfinite(g).mean() * 0 + (g > 0).mean():.0%} of cells reached", flush=True)
    stop.set(); unlock()

def dist(sc, tx):
    r, c = np.mgrid[0:sc.H // 2, 0:sc.W // 2]; p = sc.pos(tx); return np.hypot((c + .5) * 10 - p[0], sc.H * sc.cell - (r + .5) * 10 - p[1])
def rings(i, dense=1.2e9):
    q = json.load(open(S / "jobs.json"))[i]; a = np.fromfile(S / f"p{i}.f4", "f4").reshape(2, 720, 780); loss, add = a; K, low, top = q["k"], q["mins"][-1], q["mins"][0]
    lock(); sc = Scene(); d = dist(sc, q["tx"]); fs = 20 * np.log10(np.maximum(d, 10) * q["f"]) - 27.55; tx = q["tx"]
    best = K - fs - add; block = lambda x, how: how(x.reshape(180, 4, 195, 4), axis=(1, 3))
    alive = block(best, np.max) > low - 6; done = block(K - loss, np.min) > top + 0  # best case still usable; path model alone already gives the top grade everywhere
    far = block(d, np.min); full = np.ones(far.shape, int); near = lambda r1, r2: np.where(far < r1, 1, np.where(far < r2, 2, 4))
    sc.trace(q["f"], tx, sc.rings(full, q["rx"])[0], 1e6)
    def run(lv, rays):
        sheet, own, n = sc.rings(lv, q["rx"]); g, t = sc.trace(q["f"], tx, sheet, rays); o = np.where(own >= 0, g[np.maximum(own, 0)], 0)
        with np.errstate(divide="ignore"): return K - np.minimum(loss, add - 10 * np.log10(o)), t, n, o
    ref, t, n, og = run(full, dense); live = ref > low; print(f"job {i}: station {q['id']}, {q['f']} MHz, margin 0 at {K:.0f} dB | alive {alive.mean():.0%}, already top grade {done.mean():.0%}, live spots {live.sum():,} | reference {dense:.1e} rays {t:.0f} s; cells the rays changed {np.mean((K - loss < ref - 1)[live]):.0%}", flush=True)
    print(f"   spots in reach that lie in blocks cut as dead: {np.mean(~np.repeat(np.repeat(alive, 4, 0), 4, 1)[live]):.2%}")
    plans = (("full 10 m", full, 2e8), ("full 10 m", full, 5e7), ("10 m, dead cut", full * alive, 5e7), ("10/20/40 at 1.5, 3 km", near(1500, 3000) * alive, 5e7), ("10/20/40 at 2.5, 5 km", near(2500, 5000) * alive, 5e7), ("20 m past 2.5 km", near(2500, 9e9) * alive, 5e7), ("all 40 m", full * 4 * alive, 5e7), ("all 40 m", full * 4 * alive, 2e8), ("path model only", None, 0))
    for name, lv, rays in plans:
        if time.time() - held[0] > 50: unlock(); time.sleep(3); lock()
        x, t, n, o = run(lv, rays) if lv is not None else (K - loss, 0, 0, None); e = abs(np.clip(x - ref, -60, 60)); f = lambda m: f"{np.mean(e[m] < 3):.0%}" if m.sum() > 200 else "-"
        print(f"   {name:24} {rays:.0e} rays {n:>8,} cells {t:5.1f} s | within 3 dB {f(live)}, by distance <1.5 km {f(live & (d < 1500))}, 1.5-3 {f(live & (d >= 1500) & (d < 3000))}, 3-5 {f(live & (d >= 3000) & (d < 5000))}, >5 {f(live & (d >= 5000))}", flush=True)
    unlock()

def cut(i, dense=1.2e9):
    """10 m cells only where rays can change the grade: not dead at best, not already top grade by the path model"""
    q = json.load(open(S / "jobs.json"))[i]; loss, add = np.fromfile(S / f"p{i}.f4", "f4").reshape(2, 720, 780); K, mins, tx = q["k"], q["mins"], q["tx"]; gr = lambda m: sum((m >= x).astype(int) for x in mins)
    lock(); sc = Scene(); d = dist(sc, tx); best = K - (20 * np.log10(np.maximum(d, 10) * q["f"]) - 27.55) - add; B = lambda x, how: how(x.reshape(180, 4, 195, 4), axis=(1, 3)); full = np.ones((180, 195), int)
    alive = B(best, np.max) > mins[-1] - 6; open_ = B(K - loss, np.min) < mins[0]; sc.trace(q["f"], tx, sc.rings(full, q["rx"])[0], 1e6)
    def run(s, lv, rays):
        sheet, own, n = s.rings(lv, q["rx"]); g, t = s.trace(q["f"], tx, sheet, rays); o = np.where(own >= 0, g[np.maximum(own, 0)], 0)
        with np.errstate(divide="ignore"): return K - np.minimum(loss, add - 10 * np.log10(o)), t, n
    ref, t, _ = run(sc, full, dense); far = d[alive.repeat(4, 0).repeat(4, 1)]; reach = (gr(ref) > 0) | (gr(K - loss) > 0); print(f"job {i}: {q['id']} {q['f']} MHz, 0 dB at {K:.0f}: alive {alive.mean():.0%} (out to {far.max() / 1000 if far.size else 0:.1f} km), alive and undecided {(alive & open_).mean():.0%}, spots in reach {reach.mean():.0%}, reach spots in dead blocks {np.mean(~alive.repeat(4, 0).repeat(4, 1)[reach]):.2%}, ref {t:.0f} s", flush=True)
    sc4 = None
    for name, lv, rays, ter in (("every 10 m cell", full, 2e8, 20), ("alive only", full * alive, 2e8, 20), ("alive and undecided", full * (alive & open_), 2e8, 20), ("every cell, 40 m terrain", full, 2e8, 40), ("path model only", None, 0, 20)):
        if ter == 40: sc = Scene(terrain=40); sc.trace(q["f"], tx, sc.rings(full, q["rx"])[0], 1e6)
        x, t, n = run(sc, lv, rays) if lv is not None else (K - loss, 0, 0); print(f"   {name:26} {n:>8,} cells {t:4.1f} s | same grade {np.mean((gr(x) == gr(ref))[reach]):.0%}, within 3 dB {np.mean(abs(np.clip(x - ref, -60, 60))[reach] < 3):.0%}", flush=True)
    unlock()
def far(h=0):
    """Do far cells still get enough rays? Three pilots side by side, station in the west, raw ray gain against 8 times the rays"""
    lock(); sc = Scene(3, 1, 40); q = json.load(open(S / "jobs.json"))[0]; tx = q["tx"]; d = dist(sc, tx); lv = np.ones((180, 585), int); sheet, own, _ = sc.rings(lv, 1.5); sc.trace(145.5, tx, sheet, 1e6)
    L = lambda g: np.where(g[own] > 0, -10 * np.log10(np.maximum(g[own], 1e-30)), 300); fs = 20 * np.log10(np.maximum(d, 10) * 145.5) - 27.55; ref, t = sc.trace(145.5, tx, sheet, 1.6e9); ref = L(ref); ok = ref < fs + 25; print(f"1.6e9 rays {t:.0f} s", flush=True)
    for n in (5e7, 2e8): x, t = sc.trace(145.5, tx, sheet, n); x = L(x); print(f"   {n:.0e} rays {t:.1f} s, within 3 dB: " + ", ".join(f"{a}-{b} km {np.mean(abs(x - ref)[ok & (d >= a * 1e3) & (d < b * 1e3)] < 3):.0%}" for a, b in ((0, 2), (2, 5), (5, 8), (8, 12), (12, 16), (16, 21)) if (ok & (d >= a * 1e3) & (d < b * 1e3)).sum() > 200), flush=True)
    unlock()

if __name__ == "__main__":
    if sys.argv[1] == "cut": cut(int(sys.argv[2]))
    if sys.argv[1] == "far": far()
    if sys.argv[1] == "rings": rings(int(sys.argv[2]))
    if sys.argv[1] == "size": size(int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), [float(x) for x in sys.argv[5:]])
