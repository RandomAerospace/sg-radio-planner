## @file check_patch.py
#  @brief Check every building of a small patch against several street photos.
#
#  The result goes to pipeline/checked_REGION.json, which build.py treats as fact.

"""Check every building in a small patch from several street photos.
  sheets  one row per building, up to three photos from different directions, each with a blind ruler
  (the reader fills data/heights/<region>/patch_<name>/readings.csv: building, ticks per view (x = roof hidden))
  learn   combine the views and write pipeline/checked_<region>.json, which build.py treats as fact"""
import argparse, csv, json, math, random
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from shapely.geometry import box
import street_ruler as R, verify_heights as V

ROOT = V.ROOT; PATCHES = {"boonlay": {"base": [14221, 36157, 14821, 36757], "jw64": [13400, 35850, 14000, 36450], "jw52": [12650, 35400, 13250, 36000]}}
R.TW, R.TH = 480, 520


def clear(t):
    """! @brief Free score for a tile: sharp, with a roofline against sky, little foliage around the ruler.
    @param t Tile image from street_ruler.tile().
    @return Share of the middle that is not green or dark, or None when the tile is not worth paying for."""
    a = np.asarray(t).astype(float); mid = a[60:, R.TW // 2 - 110:R.TW // 2 + 110]; lum = mid.mean(2)
    green = float(((2 * mid[..., 1] - mid[..., 0] - mid[..., 2] > 12) | (lum < 38)).mean()); sharp = float(np.abs(np.diff(lum, axis=1)).mean())
    return None if t.info["edge"] is None or green > 0.5 or sharp < 2.2 else 1 - green


def choose(L, G, photos, want=3, most=48):
    """! @brief Pick the best photos of each building. Every candidate photo is opened once and used for all the buildings it can see.
    @param L List of (properties, footprint).
    @param G Grids object of the region.
    @param photos Photo records from street_ruler.photos_in().
    @param want Views wanted per building, from directions at least 12 degrees apart.
    @param most Candidate views tried per building.
    @return For each building a list of (view, tile image, metres per tick)."""
    rng = random.Random(5); unit = [p["h"] * rng.uniform(1.25, 2.0) / 10 for p, _ in L]; jobs = {}
    with R.cf.ThreadPoolExecutor(8) as ex: cand = list(ex.map(lambda x: R.pick_view(x[1], x[0]["h"], G, V.svy, V.ll, most=most, per=3, photos=photos), L))
    for i, vs in enumerate(cand):
        for v in vs: jobs.setdefault(v[1]["id"], []).append((i, v))
    def one(J):
        """! @brief Draw and score all tiles that use one photo."""
        out = []
        for i, v in J:
            try: t = R.tile("", L[i][1], v, unit[i]); q = clear(t)
            except Exception: continue
            if q is not None: out.append((q, i, v, t))
        return out
    with R.cf.ThreadPoolExecutor(5) as ex: good = [x for r in ex.map(one, jobs.values()) for x in r]
    out = [[] for _ in L]
    for q, i, v, t in sorted(good, key=lambda x: -x[0]):
        c = L[i][1].centroid; az = lambda o: math.degrees(math.atan2(o[2][0] - c.x, o[2][1] - c.y))
        if len(out[i]) < want and all(abs((az(v) - az(o) + 180) % 360 - 180) >= 12 for o, *_ in out[i]): out[i].append((v, t, unit[i]))
    print(len(jobs), "photos opened,", sum(map(len, cand)), "tiles tried,", len(good), "clear"); return out


def patch(region, name):
    """! @brief Solid buildings over 30 m2 whose centre lies in a patch.
    @param region Region id.
    @param name Patch name in PATCHES.
    @return List of (properties, footprint) sorted by building id."""
    b = box(*PATCHES[region][name]); L = []
    for p, g in V.build.built(region):
        if b.contains(g.centroid) and not p.get("thin") and g.area > 30: L.append((p, g))
    return sorted(L, key=lambda x: x[0]["o"])


def main():
    """! @brief Command line: "sheets" draws the contact sheets, "learn" turns the readings into checked heights."""
    ap = argparse.ArgumentParser(); ap.add_argument("cmd"); ap.add_argument("--region", default="boonlay"); ap.add_argument("--name", default="base"); a = ap.parse_args()
    d = ROOT / "data/heights" / a.region / f"patch_{a.name}"; d.mkdir(parents=True, exist_ok=True); L = patch(a.region, a.name)
    if a.cmd == "sheets":
        key, rows = {}, []
        for (p, g), vs in zip(L, choose(L, V.Grids(a.region), R.photos_in(PATCHES[a.region][a.name], V.ll))):
            info = {"views": [{"unit": u, "dist": round(v[4]), "photo": v[1]["id"], "auto": t.info["edge"]} for v, t, u in vs], "model": p["h"], "src": p["s"], "l": p.get("l"), "name": p.get("n", "")}
            if vs: rows.append((len(rows) + 1, [t for _, t, _ in vs])); info["n"] = len(rows)
            key[p["o"]] = info
        for q in d.glob("sheet*.jpg"): q.unlink()
        font = ImageFont.truetype("arialbd.ttf", 24)
        for i in range(0, len(rows), 2):
            im = Image.new("RGB", (R.TW * 3, R.TH * 2))
            for j, (n, row) in enumerate(rows[i:i + 2]):
                for q, t in enumerate(row): im.paste(t, (q * R.TW, j * R.TH)); D = ImageDraw.Draw(im); D.rectangle([q * R.TW, j * R.TH, q * R.TW + 66, j * R.TH + 30], fill="#000"); D.text((q * R.TW + 6, j * R.TH + 2), f"{n}{'abc'[q]}", fill="#fff", font=font)
            im.save(d / f"sheet{i // 2 + 1:02}.jpg", quality=86)
        json.dump(key, open(d / "key.json", "w"), indent=0); print(len(L), "buildings,", len(rows), "with photos,", sum(len(r) for _, r in rows), "views,", (len(rows) + 1) // 2, "sheets")
    if a.cmd == "learn":
        key = json.load(open(d / "key.json")); by = {v["n"]: (o, v) for o, v in key.items() if "n" in v}; f = ROOT / "pipeline" / f"checked_{a.region}.json"; out = json.load(open(f)) if f.exists() else {}
        for n, ticks, *_ in csv.reader(open(d / "readings.csv")):
            o, v = by[int(n)]; h = [float(t) * q["unit"] for t, q in zip(ticks.split(), v["views"]) if t != "x"]; tall = v["src"] == "hdb" and (v["l"] or 0) >= 5
            if not h: continue
            p = round(float(np.median(h)), 1); out[o] = {"views": len(h), "photo_h": p, "h": None if tall else p}  # official storeys beat a ruler; anything else does not
        json.dump(out, open(f, "w"), indent=0); print(len(out), "buildings checked,", sum(bool(q.get("h")) for q in out.values()), "heights replaced")


if __name__ == "__main__": main()
