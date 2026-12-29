"""Is a finished region sound?  uv run python tests/build_check.py [singapore]
Prints counts and shares, then OK or BAD per check; exits 1 when one is BAD."""
import collections, json, pathlib, sys
import numpy as np, rasterio, shapely
from pyproj import Transformer
from rasterio.features import rasterize
from rasterio.transform import from_origin
from shapely.geometry import shape
root = pathlib.Path(__file__).resolve().parent.parent; sys.path.insert(0, str(root / "pipeline")); import build
region = sys.argv[1] if len(sys.argv) > 1 else "singapore"; app, rt = root / "app/data" / region, root / "data/rt" / region; m = json.load(open(app / "meta.json")); e0, n1, cell, W, H = (m[k] for k in ("e0", "n1", "cell", "w", "h")); bad = 0
def ok(name, good, note=""):
    global bad; bad += not good; print("OK  " if good else "BAD ", name, note)
L = {n: np.load(rt / f"{n}.npy", mmap_mode="r") for n in ("dtm", "bld", "can", "cb", "bid", "dtm10", "bld10", "can10", "cb10", "bid10")}; svy = Transformer.from_crs(4326, 3414, always_xy=True).transform
B = list(build.built(region)); P = [p for p, _ in B]; G = np.array([g for _, g in B], object); h = np.array([p["h"] for p in P]); s = np.array([p["s"] for p in P]); area = shapely.area(G); c = shapely.centroid(G); x, y = shapely.get_x(c), shapely.get_y(c)

print(f"\n{region}: {len(B)} buildings, {area.sum() / 1e4:.0f} ha"); print("source      buildings  share  share of footprint  median h")
for k, n in collections.Counter(s).most_common(): q = s == k; print(f"{k:11} {n:9} {n / len(B):6.0%} {area[q].sum() / area.sum():12.0%} {np.median(h[q]):14.1f}")
D = [(f["properties"]["ED_DESC_FU"], build.shp_transform(svy, shapely.make_valid(shape(f["geometry"])))) for f in json.load(open(root / "data/raw/shared/ge2025_boundary.geojson", encoding="utf-8"))["features"]]
print("\nconstituency                       buildings  hdb  floors  height  cv_lvl  fused  default  default share of footprint"); pts = shapely.points(x, y); tree = shapely.STRtree(pts); inside = np.zeros(len(B), bool)
for n, g in sorted(D):
    i = tree.query(g, "contains"); inside[i] = True
    if len(i):
        q = [(s[i] == "hdb").mean(), (s[i] == "osm_levels").mean(), (s[i] == "osm_height").mean(), np.isin(s[i], ("cv_levels", "cv_fused", "photo")).mean(), np.isin(s[i], ("fused", "satellite")).mean(), (s[i] == "guess").mean()]
        print(f"{n[:34]:34} {len(i):8}  " + "  ".join(f"{v:5.0%}" for v in q), f"  {area[i][s[i] == 'guess'].sum() / area[i].sum():6.0%}")
print(f"outside every constituency: {(~inside).sum()}")
print("\ntallest:", "; ".join(f"{p['h']:.0f} {p.get('n', p['o'])} ({p['s']})" for _, p in sorted({(q["h"], q.get("n", q["o"])): (q["h"], q) for q in P}.items(), reverse=True)[:12] for p in [p[1]]))

ok("grid shapes", all(L[n].shape == ((H, W) if n[-1] != "0" else (H // 2, W // 2)) for n in L))
ok("every solid building over 100 m2 is on the grid", not (miss := np.setdiff1d(np.flatnonzero((area > 100) & np.array([not p.get("thin") for p in P]) & (x > e0) & (x < e0 + W * cell) & (y < n1) & (y > n1 - H * cell)) + 1, np.unique(L["bid"]))).size > .015 * len(B), f"{miss.size} missing (hidden under a taller one)")
z = dict(np.load(rt / "buildings.npz")); ok("mesh index", len(z["vs"]) == len(B) + 1 and z["vs"][-1] == len(z["v"]) and z["fs"][-1] == len(z["f"]) and int(z["f"].max()) < len(z["v"]) and np.isfinite(z["v"]).all(), f"{len(z['f'])} faces"); ch = np.arange(0, len(B), max(len(B) // 3000, 1)); ok("faces use their own building's vertices", all(z["f"][z["fs"][i]:z["fs"][i + 1]].min(initial=2**32 - 1) >= z["vs"][i] and z["f"][z["fs"][i]:z["fs"][i + 1]].max(initial=0) <= z["vs"][i + 1] for i in ch))
T, I = np.load(rt / "trees.npy", mmap_mode="r"), json.load(open(rt / "trees_idx.json")); k = np.clip((I["n1"] - T[:, 1]) // 1000, 0, I["rows"] - 1).astype(int) * I["cols"] + np.clip((T[:, 0] - I["e0"]) // 1000, 0, I["cols"] - 1).astype(int); ok("tree index", I["start"][-1] == len(T) and (np.diff(k) >= 0).all() and (np.searchsorted(k, np.arange(I["cols"] * I["rows"])) == I["start"][:-1]).all(), f"{len(T)} trees")
ok("no canopy on roofs", not any(((L["can"][r:r + 1000] > 0) & (L["bld"][r:r + 1000] > 0)).any() for r in range(0, H, 1000)))
ok("ground is never below the sea and never above 170 m", L["dtm"].min() >= 0 and L["dtm"].max() <= 1700, f"max {L['dtm'].max() / 10}")
# Seams: a jump across a block edge should be no more common than a jump anywhere else
for n in ("dtm", "can"):
    e = [np.abs(np.diff(L[n][:, k - 1:k + 1].astype(int), axis=1)).mean() for k in range(2000, W, 2000)]; o = [np.abs(np.diff(L[n][:, k - 1:k + 1].astype(int), axis=1)).mean() for k in range(2000, W, 2000) for k in (k - 7, k + 7)]
    e += [np.abs(np.diff(L[n][k - 1:k + 1].astype(int), axis=0)).mean() for k in range(2000, H, 2000)]; o += [np.abs(np.diff(L[n][k - 1:k + 1].astype(int), axis=0)).mean() for k in range(2000, H, 2000) for k in (k - 7, k + 7)]
    if e: ok(f"no seam in {n}", np.mean(e) < 1.15 * np.mean(o), f"mean step {np.mean(e) / 10:.2f} m at block edges, {np.mean(o) / 10:.2f} m beside them")
f = {k: sum(int((L["can"][r:r + 1000] > t).sum()) for r in range(0, H, 1000)) * cell**2 / 1e4 for k, t in (("any", 0), ("over 10 m", 100))}; print(f"     tree cover {f['any']:.0f} ha, over 10 m {f['over 10 m']:.0f} ha; tiles", m["qa"]["tiles"])
g = {n: (L[n][::2, ::2] > 0).mean() / max((L[n + "10"][:] > 0).mean(), 1e-9) for n in ("bld", "can")}; ok("10 m grids cover the same share", all(.85 < v < 1.15 for v in g.values()), str({k: round(float(v), 2) for k, v in g.items()}))

if region == "singapore":
    def top(lon, lat, r=60): e, n = svy(lon, lat); q = np.hypot(x - e, y - n) < r + np.sqrt(area) / 2; return h[q].max() if q.any() else 0
    for n, lon, lat, want, tol in (("Guoco Tower", 103.8456, 1.2768, 290, .05), ("One Raffles Place", 103.8510, 1.2844, 280, .05), ("UOB Plaza One", 103.8499, 1.2854, 280, .05), ("Republic Plaza", 103.8508, 1.2832, 280, .05), ("Marina Bay Sands", 103.8607, 1.2834, 200, .1), ("Pinnacle@Duxton", 103.8414, 1.2774, 156, .1)):
        v = top(lon, lat); ok(n, abs(v / want - 1) <= tol, f"{v:.0f} m, known {want}")
    def hill(lon, lat, r=300): e, n = svy(lon, lat); a, b = int((n1 - n) / cell), int((e - e0) / cell); q = r // cell; return L["dtm"][a - q:a + q, b - q:b + q].max() / 10
    v = hill(103.7764, 1.3547); ok("Bukit Timah Hill", 140 <= v <= 170, f"{v:.0f} m, known 163.6"); v = hill(103.8190, 1.2712, 500); print(f"     Mount Faber {v:.0f} m, known 105")
    o = json.load(open(root / "app/data/boonlay/meta.json")); r, k = int((n1 - o["n1"]) / cell), int((o["e0"] - e0) / cell); S = np.s_[r:r + o["h"], k:k + o["w"]]
    pilot = list(build.built("boonlay"))
    island = {p["o"]: p for p in P}
    # Isolate geometry from calibration. Repaint the pilot footprints using the island's heights.
    shapes = sorted(((g, island.get(p["o"], p)["h"]) for p, g in pilot if not p.get("thin")), key=lambda item: item[1])
    tf = from_origin(o["e0"], o["n1"], cell, cell)
    expected = rasterize(shapes, (o["h"], o["w"]), transform=tf, dtype="f4")
    thin = shapely.length(shapely.minimum_rotated_rectangle([g for g, _ in shapes])) < 6 * cell
    if thin.any():
        extra = rasterize([shapes[i] for i in np.flatnonzero(thin)], expected.shape, transform=tf, dtype="f4", all_touched=True)
        expected = np.maximum(expected, extra)
    for n in ("dtm", "bld", "can"):
        a = L[n][S].astype(int)
        b = np.load(root / f"data/rt/boonlay/{n}.npy").astype(int)
        if n == "bld":
            print(f"     original pilot heights: {(np.abs(a - b) > 10).mean():.2%} of cells differ by over 1 m before matching calibrations")
            b = build.dm(expected)
        d = np.abs(a - b)
        ok(f"pilot box, {n}", (d > 10).mean() < .02, f"{(d > 0).mean():.2%} of cells differ, {(d > 10).mean():.2%} by over 1 m")
    changes = collections.Counter()
    for p, _ in pilot:
        q = island.get(p["o"])
        if not q: changes["absent"] += 1
        elif abs(p["h"] - q["h"]) <= .2: continue
        elif p["s"] in ("guess", "satellite", "fused", "cv_levels", "cv_fused"): changes["estimated"] += 1
        elif q["s"] == "hdb" and p["s"] != "hdb" and q["l"] and any(abs(q["h"] - h) <= .2 for h in (2.8*q["l"] + 2, 3*q["l"] + 1.5)):
            changes["new HDB record"] += 1
        elif p["s"] == q["s"] == "osm_levels" and p["l"] == q["l"] and q["l"] >= 10 and abs(q["h"] - (2.8*q["l"] + 2)) <= .2:
            changes["new HDB storey rule"] += 1
        else: changes["unexplained"] += 1
    ok("pilot buildings with mapped heights", changes["absent"] + changes["unexplained"] < 20, str(dict(changes)))
sys.exit(bad > 0)
