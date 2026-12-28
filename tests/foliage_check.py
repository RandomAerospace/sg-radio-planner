"""Blind check of the forest map against aerial photos.
  sample OUT.jpg N 48 points: half where the old and new maps disagree, half where they agree. Label the centre of each tile.
  score            labels go in data/foliage/labelsN.txt as 48 characters: t tree, n no tree, x unsure"""
import io, json, math, pathlib, sys, urllib.request
import numpy as np
from PIL import Image, ImageDraw
from pyproj import Transformer
root = pathlib.Path(__file__).resolve().parent.parent; seed = int(sys.argv[3]) if len(sys.argv) > 3 else 1
z = np.load(root / "data/rt/boonlay/treecheck.npy"); old, new = z > 15, np.load(root / "data/rt/boonlay/can.npy") > 0; bld = np.load(root / "data/rt/boonlay/bld.npy") > 0
m = json.load(open(root / "app/data/boonlay/meta.json")); rng = np.random.default_rng(seed); ll = Transformer.from_crs(3414, 4326, always_xy=True).transform
store = root / "data/foliage"; store.mkdir(exist_ok=True); pf = store / f"points{seed}.json"
if sys.argv[1] == "sample":
    S = {"added": new & ~old, "dropped": old & ~new, "both tree": new & old, "both clear": ~new & ~old & ~bld}
    pts = [(k, int(r), int(c), float(S[k].sum()) / 12) for k in S for r, c in rng.permutation(np.argwhere(S[k]))[:12]]; pts = [pts[i] for i in rng.permutation(len(pts))]; json.dump(pts, open(pf, "w"))
    Z, T = 18, 150; W = Image.new("RGB", (8 * T, 6 * T)); d = ImageDraw.Draw(W); cache = {}
    def tile(x, y):
        if (x, y) not in cache: cache[x, y] = Image.open(io.BytesIO(urllib.request.urlopen(urllib.request.Request(f"https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{Z}/{y}/{x}", headers={"User-Agent": "map-check"}), timeout=20).read())).convert("RGB")
        return cache[x, y]
    for i, (k, r, c, _) in enumerate(pts):
        lon, lat = ll(m["e0"] + (c + .5) * 5, m["n1"] - (r + .5) * 5); n = 2 ** Z * 256
        px, py = (lon + 180) / 360 * n, (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n; h = 50; im = Image.new("RGB", (100, 100))
        for tx in range(int((px - h) // 256), int((px + h) // 256) + 1):
            for ty in range(int((py - h) // 256), int((py + h) // 256) + 1): im.paste(tile(tx, ty), (int(tx * 256 - px + h), int(ty * 256 - py + h)))
        X, Y = i % 8 * T, i // 8 * T; W.paste(im.resize((T, T)), (X, Y)); q = T / 2; e = 2.5 / .597 * T / 100
        d.rectangle([X + q - e, Y + q - e, X + q + e, Y + q + e], outline="#ff2bd6"); d.rectangle([X, Y, X + T - 1, Y + T - 1], outline="black"); d.text((X + 4, Y + 3), str(i + 1), fill="yellow", stroke_width=2, stroke_fill="black")
    W.save(sys.argv[2], quality=88); print("saved", len(cache), "tiles")
else:  # every labelled round counts, against whatever the map says now
    P = [(r, c, w, l == "t") for f in sorted(store.glob("points*.json")) for (k, r, c, w), l in zip(json.load(open(f)), (store / f.name.replace("points", "labels").replace("json", "txt")).read_text().strip()) if l != "x"]
    r, c, w, t = (np.array(v) for v in zip(*P)); bs = np.random.default_rng(0).integers(0, len(P), (2000, len(P)))
    for n, M in (("old", old), ("new", new)):
        hit = M[r, c] == t; acc = (hit[bs] * w[bs]).sum(1) / w[bs].sum(1)
        print(f"{n}: agrees with photo on {np.average(hit, weights=w):.0%} of area ({np.percentile(acc, 5):.0%} to {np.percentile(acc, 95):.0%}), finds {np.average(M[r, c][t], weights=w[t]):.0%} of trees, {len(P)} points")
