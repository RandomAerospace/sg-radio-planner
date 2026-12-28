"""Ray tracer against textbook physics on small made-up scenes.   uv run python tests/ray_truth.py [ref|links]   (ref: only check the reference, no GPU; links: single links only)
The reference below shares no code with Sionna or raytrace.py. It uses UTD wedge diffraction (Kouyoumjian and Pathak 1974, with Luebbers'
finite-conductivity form as in ITU-R P.526), ITU-R P.2040 concrete, image reflections and the Huygens screen integral, and is itself
checked first against exact or published values. For concrete the wedge formula was compared
with a full-wave solution of a corner (data/truth/fdtd.py): 1.2 dB rms in shadow, both polarisations. Powers are averaged over each 10 m map cell. No ground reflection, as in the ray scene."""
import json, pathlib, sys, time
import numpy as np
from scipy.special import fresnel, jv
ROOT = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT)); BASE = ROOT / "data/truth"
C = 299.792458; bad = 0; FREQ = (145.5, 433.5, 2437.0, 5800.0)
def check(name, err, tol, note=""):
    global bad; ok = bool(err <= tol); bad += not ok; print(f"{'ok  ' if ok else 'FAIL'} {name:58} {err:6.2f} (limit {tol}) {note}", flush=True)
dB = lambda p: 10 * np.log10(np.maximum(p, 1e-30))

# ---------- reference ----------
def eta(f): return 5.24 - 1j * 17.98 * 0.0462 * (f / 1000) ** 0.7822 / (f / 1000)  # P.2040 concrete
def fres(th, e, hard):
    """Half-space reflection, th from the face. hard: E in the plane of incidence"""
    s, q = np.sin(th), np.sqrt(e - np.cos(th) ** 2 + 0j)
    return (e * s - q) / (e * s + q) if hard else (s - q) / (s + q)
def slab(th, e, hard, f, d=0.25):
    """Reflection of a wall d metres thick, P.2040-3 eq. 43"""
    r = fres(th, e, hard); x = np.exp(-2j * 2 * np.pi * d * f / C * np.sqrt(e - np.cos(th) ** 2 + 0j)); return r * (1 - x) / (1 - r * r * x)
def F(x):
    x = np.maximum(x, 1e-12); S, K = fresnel(np.sqrt(2 * x / np.pi)); return 2j * np.sqrt(x) * np.exp(1j * x) * np.sqrt(np.pi / 2) * ((0.5 - K) - 1j * (0.5 - S))
def D(k, n, ph, p0, L, sb, R0, Rn):
    def t(b, sg):  # one term: cotangent times transition function, finite at the boundary
        N = np.round((b + sg * np.pi) / (2 * np.pi * n)); a = 2 * np.cos((2 * n * np.pi * N - b) / 2) ** 2; x = (np.pi + sg * b) / (2 * n); x = np.where(abs(np.sin(x)) < 1e-9, x + 1e-9, x)
        return np.cos(x) / np.sin(x) * F(k * L * a)
    m, p = ph - p0, ph + p0
    return -np.exp(-1j * np.pi / 4) / (2 * n * np.sqrt(2 * np.pi * k) * sb) * (t(m, 1) + t(m, -1) + R0 * t(p, -1) + Rn * t(p, 1))
def wedge(f, ph, p0, s1, s2, hard, sb=1.0, n=1.5, e=None):
    """Bent field for a unit source (free space is exp(-jkr)/r), phase included"""
    k = 2 * np.pi * f / C; e = eta(f) if e is None else e; pec = np.isinf(e)
    R0, Rn = ((1, 1) if hard else (-1, -1)) if pec else (slab(p0, e, hard, f), slab(np.clip(n * np.pi - ph, 1e-4, np.pi - 1e-4), e, hard, f))  # the scene's walls are 0.25 m slabs. A face the far end cannot see counts as grazed
    return D(k, n, ph, p0, s1 * s2 / (s1 + s2) * sb**2, sb, R0, Rn) * np.exp(-1j * k * (s1 + s2)) / np.sqrt(s1 * s2 * (s1 + s2))
def screens(f, xs, hs, X, z0, z1, step=0.12):
    """Field over absorbing screens at xs of heights hs, relative to free space (repeated Huygens integral, paraxial, 2D)"""
    k = 2 * np.pi * f / C; pos = [0, *xs, X]; out = []; u = z = None; lam = C / f
    top = max(max(hs), z0, np.max(z1)) + 9 * np.sqrt(lam * X); dz = min(step * np.sqrt(lam * min(np.diff(pos))), step * lam * min(np.diff(pos)) / (top - min(hs)) * 3)
    for a, b, h in zip(pos[:-1], pos[1:], [*hs, None]):
        zn = np.arange(h + dz / 2, top, dz) if h is not None else np.atleast_1d(z1).astype(float); g = lambda q: np.exp(-1j * k * (zn[:, None] - q) ** 2 / 2 / (b - a))
        if u is None: un = g(np.array([z0]))[:, 0] / np.sqrt(b - a)
        else:
            w = np.where(z > top - 0.45 * (top - min(hs)), 0.5 * (1 + np.cos(np.pi * (z - top + 0.45 * (top - min(hs))) / (0.45 * (top - min(hs))))), 1); un = np.concatenate([np.exp(-1j * k * (q[:, None] - z) ** 2 / 2 / (b - a)) @ (u * w) for q in np.array_split(zn, max(1, len(zn) * len(z) // 4_000_000))]) * dz * np.sqrt(1j / lam / (b - a))
        u, z = un, zn
    return u / (np.exp(-1j * k * (z - z0) ** 2 / 2 / X) / np.sqrt(X))

def reference():
    print("Reference against known values")
    f, k = 433.5, 2 * np.pi * 433.5 / C
    J = lambda v: -20 * np.log10(abs((1 + 1j) / 2 * ((0.5 - fresnel(v)[1]) - 1j * (0.5 - fresnel(v)[0]))))
    h = np.array([0, 5, 15.0]); v = h * np.sqrt(2 / (C / f) * (1 / 300 + 1 / 300)); got = [-20 * np.log10(abs(screens(f, [300], [q], 600, 0, 0)[0])) for q in h]
    check("one screen, against the exact Fresnel integral (P.526)", max(abs(got - J(v))), .3)
    check("two and three grazing screens give 1/3 and 1/4 (Lee 1978)", max(abs(20 * np.log10(abs(screens(f, x, [0] * len(x), 100 * (len(x) + 1), 0, 0)[0]) * (len(x) + 1))) for x in ([100], [100, 200], [100, 200, 300])), .3)
    # PEC wedge, plane wave: exact eigenfunction series (Bowman, Senior and Uslenghi)
    r, p0, n = 4.0, .5, 1.5; ph = np.radians([100., 175, 205, 209, 215, 240, 262]); m = np.arange(0, 220)[:, None]; w = []
    for hard in (0, 1):
        g = np.cos if hard else np.sin; ex = (2 / n * np.where((m == 0), .5, 1) * np.exp(1j * np.pi * m / 2 / n) * jv(m / n, k * r) * g(m * ph / n) * g(m * p0 / n)).sum(0) * (1 if hard else 1) * 2 / 1
        go = lambda b: np.where(np.cos(b) > -1, np.exp(1j * k * r * np.cos(b)), 0); sg = 1 if hard else -1
        u = go(ph - p0) * (ph < np.pi + p0) + sg * go(ph + p0) * (ph < np.pi - p0) + D(k, n, ph, p0, r, 1., sg, sg) * np.exp(-1j * k * r) / np.sqrt(r); w += list(abs(abs(u) - abs(ex)) / np.maximum(abs(ex), .02))
    check("metal wedge against the exact series, worst error in %", 100 * max(w), 12)
    x = np.pi + .1; e1 = wedge(f, x + 1e-6, .1, 100., 100., 1) ; check("on the shadow edge the bent ray is 6 dB down", abs(dB(abs(e1) ** 2 * 200**2) + 6), 1)
    a, b = wedge(f, 4.2, .3, 80., 33., 1), wedge(f, 1.5 * np.pi - .3, 1.5 * np.pi - 4.2, 33., 80., 1); check("same loss both ways round a concrete corner", abs(dB(abs(a / b) ** 2)), .02)
    check("concrete at normal incidence reflects |(1-n)/(1+n)|", abs(abs(fres(np.pi / 2, 5.24 + 0j, 0)) - .392), .002)

# ---------- scenes: 800 x 800 m, flat, blocks as (x0, y0, x1, y1, height) ----------
W = 800
def write(name, blocks):
    a, b = BASE / "app/data" / name, BASE / "data/rt" / name; a.mkdir(parents=True, exist_ok=True); b.mkdir(parents=True, exist_ok=True); n = W // 5
    json.dump({"cell": 5, "w": n, "h": n, "e0": 0, "n1": W, "corners": []}, open(a / "meta.json", "w")); z = np.zeros((n, n), "i2"); bld = z.copy(); V, T = [], []
    y, x = np.mgrid[0:n, 0:n] * 5 + 2.5; y = W - y
    for x0, y0, x1, y1, h in blocks or [(1, 1, 1.5, 1.5, .2)]:
        bld[(x > x0) & (x < x1) & (y > y0) & (y < y1)] = int(h * 10); o = len(V); R = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]; V += [(*p, -2) for p in R] + [(*p, h) for p in R]
        for i in range(4): j = (i + 1) % 4; T += [(o + i, o + j, o + 4 + j), (o + i, o + 4 + j, o + 4 + i)]
        T += [(o + 4, o + 5, o + 6), (o + 4, o + 6, o + 7)]
    for q, v in (("dtm", z), ("can", z), ("cb", z), ("bld", bld)): np.save(b / f"{q}.npy", v)
    np.save(b / "bid.npy", (bld > 0).astype("i4")); V, T = np.array(V, "f4"), np.array(T, "u4")
    np.savez(b / "lod.npz", **{q + s: a for s in ("", "0", "1", "2") for q, a in (("v", V), ("f", T))}); np.savez(b / "buildings.npz", v=V, f=T)
def cells(rows, cols, sub=6):
    """Points in map cells: arrays (cells, sub*sub) of x and y"""
    r, c = np.meshgrid(rows, cols, indexing="ij"); u = (np.arange(sub) + .5) / sub * 10; a, b = np.meshgrid(u, u); return r.ravel(), c.ravel(), c.ravel()[:, None] * 10 + a.ravel(), W - r.ravel()[:, None] * 10 - b.ravel()

def direct(f, tx, x, y, z=1.5): d = np.sqrt((x - tx[0]) ** 2 + (y - tx[1]) ** 2 + (z - tx[2]) ** 2); return np.exp(-2j * np.pi * f / C * d) / d
def roof(f, tx, y, edge, h, z=1.5):
    """Over the last roof edge of an east-west block, in the plane straight behind it: total field with direct ray where lit"""
    a, b = np.arctan2(tx[2] - h, edge - tx[1]), np.arctan2(h - z, y - edge); s1, s2 = np.hypot(tx[2] - h, edge - tx[1]), np.hypot(h - z, y - edge)
    return wedge(f, np.pi + b, a, s1, s2, True), direct(f, tx, tx[0], y) * (b < a)
def corner(f, tx, x, y, cx, cy, z=1.5):
    """Round the south-west corner of a block, station on the west side"""
    p0, ph = np.arctan2(cx - tx[0], tx[1] - cy), np.arctan2(cx - x, y - cy) % (2 * np.pi); r1, r2 = np.hypot(cx - tx[0], cy - tx[1]), np.hypot(x - cx, y - cy)
    L = np.hypot(r1 + r2, tx[2] - z); sb = (r1 + r2) / L; return wedge(f, ph, p0, r1 / sb, r2 / sb, False, sb), direct(f, tx, x, y) * (ph < np.pi + p0)
def canyon(f, tx, x, y, x0, x1, order, z=1.5):
    """Reflections between two long walls, powers added (their phases average out over a cell)"""
    P = abs(direct(f, tx, x, y)) ** 2; w = x1 - x0
    for n in range(1, order + 1):
        for side in (0, 1):
            t = tx[0] - x0; k = n // 2; X = x0 + ((-t if side == 0 else 2 * w - t) + (0 if n % 2 else 0) + (-1 if side == 0 else 1) * 2 * w * ((n - 1) // 2) if n % 2 else t + (-1 if side == 0 else 1) * 2 * w * k)
            d = np.sqrt((x - X) ** 2 + (y - tx[1]) ** 2 + (z - tx[2]) ** 2); P = P + abs(slab(np.arcsin(abs(x - X) / d), eta(f), False, f)) ** (2 * n) / d**2
    return P

SCENES = {"open": [], "roof": [(5, 380, 795, 420, 20)], "corner": [(400, 400, 600, 600, 150)], "two": [(5, 380, 795, 420, 20), (5, 500, 795, 540, 20)], "canyon": [(370, 5, 385, 795, 60), (415, 5, 430, 795, 60)], "yard": [(400, 400, 600, 600, 150), (180, 5, 200, 795, 150)]}
def links(raytrace):
    """Bent arrivals of single links, amplitude and phase together, against the reference. Error in % of the reference field.
    10% is 6 degrees of phase, 0.9 mm at 5.8 GHz: about what single precision leaves"""
    print("\nSingle links against the reference"); at = lambda p: dict(e=p[0], n=p[1], z=p[2])
    def report(name, got, want):  # want: one or two right answers. Where the station sees both faces of a corner, either may count as face 0
        e = min(((abs(g / w - 1), g / w) for g in got for w in want), default=(9.99, 0), key=lambda x: x[0]); check(name, 100 * e[0], 10, f"{20 * np.log10(abs(e[1]) + 1e-9):+.2f} dB, {np.degrees(np.angle(e[1])):+.1f} degrees")
    whole = lambda loss, phase, d, f: 10 ** (-loss / 20) * 4 * np.pi * f / C * np.exp(1j * (phase - 2 * np.pi * f / C * d))  # joined as impulse() in phy.js does
    # Upright corner at (400, 400), angles from its west face, and a wall at x = 200 that mirrors the station to 400 - x
    S = raytrace.RayScene("yard"); ang = lambda p: np.arctan2(400 - p[0], p[1] - 400) % (2 * np.pi); far = lambda p: np.hypot(p[0] - 400, p[1] - 400)
    for name, tx, rx in (("one face seen", (330., 520., 10.), (560., 330., 10.)), ("both faces seen", (330., 340., 10.), (560., 320., 10.)), ("both seen, other way", (380., 250., 10.), (350., 560., 10.))):
        for f in FREQ:
            P = S.link(f, at(tx), at(rx))["paths"]
            for kinds, src in ((["diffraction"], tx), (["reflection", "diffraction"], (400 - tx[0], tx[1]))):
                a, b, m = ang(src), ang(rx), 1.5 * np.pi; want = [wedge(f, b, a, far(src), far(rx), False)] + [wedge(f, m - b, m - a, far(src), far(rx), False)] * int(a > np.pi / 2)
                if len(kinds) > 1: r = slab(np.arctan2(400 - src[0], abs(400 - src[1])), eta(f), False, f); want = [w * r for w in want]
                report(f"{name}, {' + '.join(kinds)}, {f:.0f} MHz", [whole(p["loss"], p["phase"], p["len"], f) for p in P if p["kinds"] == kinds and far(p["pts"][-2]) < .5], want)
    # Level edge, field across it. Links drop Sionna's own single bends, so ask Sionna itself
    S = raytrace.RayScene("roof"); tx, y = (400., 200., 50.), 470.
    for f in FREQ:
        S.link(f, at(tx), at((400., y, 1.5))); P = S.rt.PathSolver()(S.scene, max_depth=1, samples_per_src=int(4e6), refraction=False, diffraction=True); n = np.array(P.valid).size
        a = (np.array(P.a[0]) + 1j * np.array(P.a[1])).reshape(-1, n)[0]; V = np.array(P.vertices).reshape(-1, n, 3)[0]; k = (np.array(P.interactions).reshape(-1, n)[0] == 8) & (abs(V[:, 1] - 420) < .1)
        d = np.hypot(30, 220) + np.hypot(18.5, 50); report(f"roof edge, Sionna's own bend, {f:.0f} MHz", [whole(-20 * np.log10(abs(q)), np.angle(q), d, f) for q in a[k & (abs(a) > 0)]], [roof(f, tx, y, 420, 20)[0]])

def main():
    reference()
    if sys.argv[1:] == ["ref"]: return
    for n, b in SCENES.items(): write(n, b)
    import raytrace; raytrace.ROOT = BASE; links(raytrace)
    if sys.argv[1:] == ["links"]: return
    t0 = time.time(); mean = lambda p: p.mean(1)
    def solve(S, f, tx):
        g, _ = S.coverage(f, dict(e=tx[0], n=tx[1], z=tx[2]), 1.5, samples=3e7); return 10 ** (-g.astype(float) / 10) * (4 * np.pi * f / C) ** 2
    def line(name, f, got, want, tol, note=""):
        d = dB(got) - dB(want); hit = got > 0; m = np.median(d[hit]) if hit.any() else -99; check(f"{name}, {f:.0f} MHz", max(abs(m), 0 if hit.all() else 99), tol, f"middle {m:+.1f} dB, spread {np.percentile(d[hit], 10):+.1f} to {np.percentile(d[hit], 90):+.1f}, {(~hit).mean():.0%} of cells empty" if hit.any() else "no signal in any cell")
    print("\nSolver against the reference")
    S = raytrace.RayScene("open"); r, c, x, y = cells(range(2, 78, 3), range(2, 78, 3)); far = np.hypot(x.mean(1) - 400, y.mean(1) - 400) > 40
    for z in (3.0, 20.0, 100.0): tx = (401.0, 402.0, z); g = solve(S, 145.5, tx)[r, c][far]; line(f"open ground, antenna at {z:.0f} m", 145.5, g, mean(abs(direct(145.5, tx, x, y)) ** 2)[far], .3)
    S = raytrace.RayScene("roof"); tx = (400.0, 200.0, 50.0)
    for f in FREQ:
        g = solve(S, f, tx)
        for name, ys, tol in (("roof edge, deep shadow", range(430, 480, 10), 1.5), ("roof edge, just in shadow", range(520, 550, 10), 1.5), ("roof edge, just in the clear", range(560, 590, 10), 1.5), ("roof edge, well clear", range(680, 790, 10), 1)):
            r, c, x, y = cells([(W - q) // 10 - 1 for q in ys], range(38, 42)); a, b = roof(f, tx, y, 420, 20); line(name, f, g[r, c], mean(abs(a + b) ** 2), tol)
    S = raytrace.RayScene("corner"); tx = (360.0, 560.0, 10.0)
    for f in FREQ:
        g = solve(S, f, tx)
        for name, cs, tol in (("wall corner, deep shadow", range(55, 70), 1.5), ("wall corner, just in shadow", (43, 44), 1.5), ("wall corner, just in the clear", (40, 41), 1.5)):
            r, c, x, y = cells(range(48, 51), cs); a, b = corner(f, tx, x, y, 400, 400); line(name, f, g[r, c], mean(abs(a + b) ** 2), tol)
    S = raytrace.RayScene("canyon"); tx = (400.0, 100.0, 10.0)
    for f in FREQ: r, c, x, y = cells(range(10, 50, 3), (39, 40)); line("street canyon", f, solve(S, f, tx)[r, c], mean(canyon(f, tx, x, y, 385, 415, 12)), 1)
    S = raytrace.RayScene("two")
    for z in (30.0, 12.0):
        tx = (400.0, 200.0, z)
        for f in FREQ[:2]:
            r, c, x, y = cells([(W - q) // 10 - 1 for q in range(660, 780, 20)], (39, 40)); yc = y.mean(1); want = np.array([abs(screens(f, [180, 220, 300, 340], [20] * 4, q - 200, z, np.array([1.5]))[0]) ** 2 / ((q - 200) ** 2 + (z - 1.5) ** 2) for q in yc]); name = f"two blocks, antenna {'above' if z > 20 else 'below'} the roofs"; g = solve(S, f, tx)[r, c]
            if z > 20: line(name, f, g, want, 6)  # wide limit: at 1.7 degrees over a 40 m roof even a correct single bend is 4 to 6 dB weaker than the screens
            else: print(f"info {name}, {f:.0f} MHz: rays reach {(g > 0).mean():.0%} of cells; two or more bends are left to the path profile (true loss over free space {np.median(-dB(want * ((yc - 200) ** 2 + (z - 1.5) ** 2))):.0f} dB)")
    print(f"{bad} failed, {time.time() - t0:.0f} s in the solver part")

if __name__ == "__main__": main(); sys.exit(bool(bad))
