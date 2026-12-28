"""Why are some lit spots far too strong on the ray-traced map?   uv run python tests/strong_spots.py save 145.5 [seed]  |  sort 145.5 [seed]
`save` traces once (GPU) and stores, per spot: the map with and without each effect, exact line of sight at 100 points of the cell, and links
to the cell centre and 16 other points, with few and with many rays. `sort` works on the saved file."""
import pathlib, sys, time, pickle
import numpy as np
ROOT = pathlib.Path(__file__).resolve().parents[1]; D = ROOT / "data/strong"; sys.path.insert(0, str(D)); sys.path.insert(0, str(ROOT))
TX = {"1": dict(e=14522.5, n=36457.5, z=94.0), "2": dict(e=13900.0, n=37000.0, z=60.0), "3": dict(e=16100.0, n=35800.0, z=75.0)}

def links(s, f, tx, pts, samples):
    """Paths to many receivers in one solve: for each receiver a list of (raw loss, finite-wall loss, kinds, points)"""
    s._tune(f); s._place(tx)
    for i, p in enumerate(pts): s.scene.add(s.rt.Receiver(f"r{i}", [float(x) for x in p]))
    P = s.rt.PathSolver()(s.scene, max_depth=5, samples_per_src=int(samples), refraction=False, diffraction=True)
    a = np.array(P.a[0]) + 1j * np.array(P.a[1]); ok = np.array(P.valid); n = ok.shape[-1]; a = a.reshape(len(pts), n); ok = ok.reshape(len(pts), n)
    V = np.array(P.vertices).reshape(-1, len(pts), n, 3); I = np.array(P.interactions).reshape(-1, len(pts), n); src = np.array(s.pos(tx)); out = []
    for j, e in enumerate(pts):
        L = []
        for i in np.flatnonzero(ok[j] & (abs(a[j]) > 0)):
            h = [(int(k), V[d, j, i]) for d, k in enumerate(I[:, j, i]) if k]; q = [src] + [v for _, v in h] + [np.asarray(e)]; kinds = [{1: "reflection", 8: "diffraction"}.get(k, "other") for k, _ in h]
            L.append((float(-20 * np.log10(abs(a[j, i]))), s._finite_wall_loss(f, q, kinds), kinds, np.array(q, "f4")))
        out.append(L)
    return out

def save(f, who):
    from rt_snap import RayScene
    s = RayScene("boonlay"); tx = TX[who]; g = lambda **k: s.coverage(f, tx, **k)[0]; T = time.time()
    maps = dict(full=g(), direct=g(depth=1, reflect=False), los=g(depth=0, diffraction=False), nodiff=g(diffraction=False)); print("maps", round(time.time() - T), "s", flush=True)
    fine = s._sheet(5, 1.5); rm = s.solver(s.scene, measurement_surface=fine, samples_per_tx=int(2e8), max_depth=4, refraction=False, diffraction=True, specular_reflection=True)
    q = np.array(rm.path_gain).reshape(s.H, s.W, 2).mean(-1); maps["quarters"] = np.stack([q[::2, ::2], q[::2, 1::2], q[1::2, ::2], q[1::2, 1::2]], -1); print("5 m map", round(time.time() - T), "s", flush=True)
    out = (s.bld[1::2, 1::2] == 0) & (s.bld[::2, ::2] == 0); m = out & np.isfinite(maps["direct"]); rc = np.random.default_rng(int(who)).permutation(np.argwhere(m))[:96]
    X, cell, free = s._points(1.5, 10) if hasattr(s, "_points") else (None,) * 3; ny, nx = maps["full"].shape
    src = np.array(s.pos(tx)); rows = []
    idx = np.concatenate([((r * 10 + np.arange(10))[:, None] * nx * 10 + c * 10 + np.arange(10)).ravel() for r, c in rc]); pts = X[idx]; clear = s._clear(np.broadcast_to(src, pts.shape), pts).reshape(-1, 100)
    pts = pts.reshape(-1, 100, 3); many = [55] + [r * 10 + c for r in (1, 3, 6, 8) for c in (1, 3, 6, 8)]; print("exact sight", round(time.time() - T), "s", flush=True)
    for name, smp, which in (("few", 1e6, many[:1]), ("many", 8e6, many)):
        res = []
        for k in range(0, len(rc), 8): q = pts[k:k + 8][:, which].reshape(-1, 3); L = links(s, f, tx, q, smp); res += [L[i:i + len(which)] for i in range(0, len(L), len(which))]
        maps[name] = res; print(name, round(time.time() - T), "s", flush=True)
    pickle.dump(dict(f=f, tx=src, rc=rc, clear=clear, pts=pts, maps=maps), open(D / f"spots_{f:g}_{who}.pkl", "wb"))

def sort(f, who):
    d = pickle.load(open(D / f"spots_{f:g}_{who}.pkl", "rb")); M, rc = d["maps"], d["rc"]; at = lambda n: M[n][rc[:, 0], rc[:, 1]]; db = lambda x: -10 * np.log10(np.maximum(x, 1e-26))
    lin = lambda L, wall=True: sum(10 ** (-(p[0] + p[1] * wall) / 10) for p in L); P = np.array([[lin(L) for L in m] for m in M["many"]]); N = np.array([[lin(L, False) for L in m] for m in M["many"]])
    full, few, centre, mean = at("full"), db(np.array([lin(m[0]) for m in M["few"]])), db(P[:, 0]), db(P[:, 1:].mean(1)); clear = d["clear"].mean(1); found = few < 250
    q = lambda x: np.percentile(x, [10, 50, 90, 97]).round(1); bad = found & (few - full > 10)
    print(f"{f:g} MHz, station {who}: {len(rc)} spots. Map stronger than the link by dB, p10/50/90/97 (over 10 dB)")
    for n, x in (("old test: cell centre, few rays", few), ("cell centre, many rays", centre), ("16 points of the cell, many rays", mean), ("the same without finite walls", db(N[:, 1:].mean(1)))): k = x < 250; print(f"  {n:34}", q((x - full)[k]), int(((x - full)[k] > 10).sum()))
    late, avg = bad & (centre - full <= 10), bad & (centre - full > 10) & (mean - full <= 10); left = bad & (mean - full > 10) & ~late
    print(f"  bad {bad.sum()}: link missed a path {late.sum()}, centre is not the cell {avg.sum()} (part of the cell in plain sight {(avg & (clear > 0)).sum()}), unexplained {left.sum()}")
    for k in np.flatnonzero(left): print("   left:", rc[k], "map", full[k].round(), "points", np.sort(db(P[k, 1:])).round()[:6], "no diffraction", at("nodiff")[k].round(), "in sight", clear[k])
    med = np.median(db(P[:, 1:]), 1); Q = np.sort(db(M["quarters"][rc[:, 0], rc[:, 1]]), 1); mid = (Q[:, 1] + Q[:, 2]) / 2; ok = med < 200
    print("  typical spot (median of 16 points): cell mean stronger by", q((med - full)[ok]), int(((med - full)[ok] > 10).sum()), "| median of four 5 m quarters", q((med - mid)[ok & (mid < 200)]), int(((med - mid)[ok & (mid < 200)] > 10).sum()), f"| no value {(mid >= 200).sum()}")

if __name__ == "__main__":
    f, who = float(sys.argv[2]), (sys.argv[3:] or ["1"])[0]
    (save if sys.argv[1] == "save" else sort)(f, who)
