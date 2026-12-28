"""Error of the quick and dense coverage passes against every edge at every point, and the antenna patterns.   uv run python tests/rays.py [band] [stations]"""
import json, os, pathlib, subprocess, sys; ROOT = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT))
import numpy as np, raytrace
band, who = (sys.argv[1:] + ["vhf", "BC"][len(sys.argv) - 1:])[:2]; out = ROOT / "data/rt/_check.bin"
Q = json.loads(subprocess.run([str(ROOT / ".venv/Lib/site-packages/nodejs_wheel/node.exe"), "tests/stations.mjs", band, str(out)], capture_output=True, text=True, check=True, cwd=ROOT).stdout)
side = np.fromfile(out, "<f4").reshape(len(Q), 2, -1); out.unlink(); R = raytrace.RayScene("boonlay"); bad = 0
def run(q, n, **k): g, t = R.coverage(q["f"], q["tx"], q["rx"], samples=n, **k); return g.ravel().astype(float), t
run(Q[2], 1e6)
for q, (loss, add) in zip(Q, side):
    if q["id"] not in who: continue
    margin = lambda g: q["k"] - np.minimum(loss, g + add); keep = raytrace.SKIP, raytrace.FEW; raytrace.SKIP, raytrace.FEW = 0, 1e99; full, t = run(q, 1.6e9); raytrace.SKIP, raytrace.FEW = keep
    ref = margin(full); live = (ref > -12) & (ref < 25); print(f"{q['id']} {q['f']} MHz: reference {t:.0f} s, {live.sum():,} undecided spots")
    for name, n, least in (("quick", 5e7, .85), ("dense", 8e8, .95)):
        run(q, n); g, t = run(q, n); d = np.clip(margin(g) - ref, -60, 60)[live]; share = np.mean(abs(d) < 3); bad += share < least
        print(f"  {name} {t:.1f} s: {share:.0%} within 3 dB, 9 in 10 within {np.percentile(abs(d), 90):.1f} dB, average {d.mean():+.1f} dB", flush=True)
q = Q[2]; base, _ = run(q, 5e7); p = R.pos(q["tx"]); i = np.arange(base.size); x, y = i % (R.W // R.stride) * 10 + 5 - p[0], R.H * R.cell - i // (R.W // R.stride) * 10 - 5 - p[1]
r = int(np.flatnonzero((base < 100) & (np.hypot(x, y) > 300))[0]); az = float(np.degrees(np.arctan2(x[r], y[r]))); beam = lambda a: run(q, 5e7, ant=dict(kind="beam", d=12.0, az=a, tilt=0.0))[0][r] - base[r]
a, b = beam(az), beam(az + 180); bad += not a < 6 < b; print(f"12 dBi beam turned toward and away from a spot: {a:.1f} and {b:.1f} dB below its peak")
print(bad, "failed"); sys.exit(bool(bad))
