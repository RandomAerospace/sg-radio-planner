"""How right the ray maps are by distance, on large windows of the island.   uv run python tests/far.py <16km | island> [band] [rays ...]
A station on a 60 m high roof in the middle. Direct and bent paths are checked against every edge at a sample of spots; reflections against
the average of several different sets of many more rays. The margin is the app's: the better of path profile and rays."""
import json, os, pathlib, subprocess, sys, time; ROOT = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT))
import numpy as np, raytrace as R
kind, band = (sys.argv[1:] + ["16km", "vhf"][len(sys.argv) - 1:])[:2]; counts = [float(x) for x in sys.argv[3:]] or [5e7, 8e8]; ROWS, region = 16, "singapore"
win = dict(c0=0, r0=0, w=5000, h=3000, step=2) if kind == "island" else dict(c0=4400, r0=1600, w=3200, h=3200, step=1); m = R.region_info(region)
LOCK = ROOT / "data/gpu.lock"
class Gpu:
    def __enter__(s):
        while True:
            try: os.mkdir(LOCK); return
            except FileExistsError: time.sleep(1)
    def __exit__(s, *a): os.rmdir(LOCK)
# the roof between 45 and 80 m nearest to the middle
b = R.read_layer(region, "bld", win) / 10; y, x = np.nonzero((b > 45) & (b < 80)); i = np.hypot(y - win["h"] / 2, x - win["w"] / 2).argmin(); cell = m["cell"] * win["step"]
at = dict(id="M", e=m["e0"] + win["c0"] * m["cell"] + (x[i] + .5) * cell, n=m["n1"] - win["r0"] * m["cell"] - (y[i] + .5) * cell, mount="roof", kit="base"); out = ROOT / f"data/rt/_far{os.getpid()}.bin"; t = time.time()
q, = json.loads(subprocess.run([str(ROOT / ".venv/Lib/site-packages/nodejs_wheel/node.exe"), "tests/stations.mjs", band, str(out), json.dumps(dict(region=region, win=win, rows=ROWS, stations=[at]))], capture_output=True, text=True, check=True, cwd=ROOT).stdout)
ny, nx = win["h"] // 2, win["w"] // 2; loss, add = np.fromfile(out, "<f4").reshape(2, -1, nx); out.unlink(); rr = np.arange(0, ny, ROWS)[:, None] * nx + np.arange(nx); print(f"{kind}, {q['f']} MHz, station {q['tx']['z']:.0f} m high, path profiles {time.time() - t:.0f} s", flush=True)
with Gpu():
    S = R.RayScene(region, win); r, c = rr // nx, rr % nx; d = np.hypot((c + .5) * 2 * cell - (at["e"] - S.e0), S.H * cell - (r + .5) * 2 * cell - (at["n"] - S.n0)); fs = 20 * np.log10(np.maximum(d, 10) * q["f"]) - 27.55
    best = q["k"] - np.minimum(loss, fs + add); ok = (best > -12) & (b[::2, ::2][r, c] <= q["rx"]); rng = np.random.default_rng(3); BINS = ((0, 2), (2, 5), (5, 10), (10, 20), (20, 40)); pick = []
    for lo, hi in BINS: k = np.flatnonzero(ok.ravel() & (d.ravel() >= lo * 1e3) & (d.ravel() < hi * 1e3)); pick.append(rng.permutation(k)[:4000])
    pick = np.sort(np.concatenate(pick)); ids = rr.ravel()[pick]; d, loss, add = (a.ravel()[pick].astype("f8") for a in (d, loss, add)); tx = np.array(S.pos(q["tx"])); S.coverage(q["f"], q["tx"], q["rx"], samples=1e6); t = time.time(); bent = S.exact(tx, q["rx"], only=ids); print(f"reference at {len(ids):,} spots {time.time() - t:.0f} s", flush=True)
keep = S.exact; S.exact = lambda *a, **k: 0; refl, spread = [], 0
for n in (1.6e9, 1.5e9, 1.4e9, 1.3e9, 1.2e9):
    with Gpu(): g, t = S.coverage(q["f"], q["tx"], q["rx"], samples=n); refl.append(10 ** (-g.ravel()[ids].astype("f8") / 10))
print(f"reference reflections {t:.0f} s a pass", flush=True); refl = np.array(refl); mirror = refl.mean(0); S.exact = keep
margin = lambda p: q["k"] - np.minimum(loss, add - 10 * np.log10(np.maximum(p, 1e-30))); ref = margin(bent + mirror); live = (ref > -12) & (ref < 25)
def table(name, p):
    e = np.clip(margin(p) - ref, -60, 60); print(f"  {name:34}" + " | ".join(f"{lo}-{hi} km {np.mean(abs(e[k]) < 3):.0%} {e[k].mean():+.1f} dB ({k.sum()})" for lo, hi in BINS if (k := live & (d >= lo * 1e3) & (d < hi * 1e3)).sum() > 100), flush=True)
table("path profile alone", 0 * bent); table("without reflections", bent); table("one reference pass", bent + refl[0])
for n in counts:
    with Gpu(): S.last = (None, None); g, t = S.coverage(q["f"], q["tx"], q["rx"], samples=n); e, te = S.coverage(q["f"], q["tx"], q["rx"], samples=n, reflect=False); full, ex = (10 ** (-a.ravel()[ids].astype("f8") / 10) for a in (g, e))
    table(f"{n:.0e} rays, {t:.1f} s", full); table(f"  its bent part, {te:.1f} s", ex + mirror); table("  its reflected part", bent + np.maximum(full - ex, 0))
