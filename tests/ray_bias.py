"""Coverage map against links traced point by point: the 4 points the map uses in a cell, their powers averaged, against the value of the cell.   uv run python tests/ray_bias.py [MHz]"""
import pathlib, sys, time; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import numpy as np
from raytrace import RayScene
s = RayScene("boonlay"); rng = np.random.default_rng(1); tx = dict(e=14522.5, n=36457.5, z=94.0); f = float(sys.argv[1]) if len(sys.argv) > 1 else 145.5
full, _ = s.coverage(f, tx, samples=8e8); direct, _ = s.coverage(f, tx, samples=8e8, reflect=False); full, direct = full.astype(float), direct.astype(float); open_ = (s.bld[1::2, 1::2] == 0) & (s.bld[::2, ::2] == 0) & (s.bld[1::2, ::2] == 0) & (s.bld[::2, 1::2] == 0)
print(f, "MHz. Cells reached: all", np.isfinite(full).mean().round(3), "without reflection", np.isfinite(direct).mean().round(3))
for name, m in (("mostly direct or bent", full > direct - 1), ("mostly reflected", full < direct - 3)):
    d = []; t = time.time(); m = m & open_ & (full < 150)
    for r, c in rng.permutation(np.argwhere(m)):
        if time.time() - t > 25: break
        P = [s.link(f, tx, dict(e=s.e0 + (c + (i + .5) / 2) * 10, n=s.n0 + s.H * s.cell - (r + (j + .5) / 2) * 10, z=float(s.dtm[r * 2 + j, c * 2 + i]) + 1.5), samples=2e6)["paths"] for i in range(2) for j in range(2)]
        g = np.mean([sum(10 ** (-p["loss"] / 10) for p in L) for L in P])
        if g > 0: d.append(-10 * np.log10(g) - full[r, c])
    print(f"  {name}: {len(d)} cells, map stronger than links by dB p10/50/90", np.percentile(d, [10, 50, 90]).round(1), flush=True)
