## @file verify_heights.py
#  @brief Measure building heights on street photos and fit height rules.
#
#  The learn command rewrites pipeline/heights_REGION.json. The island's file was edited by hand, so keep a copy
#  first.

"""Building-height verification loop. Token cost follows the number of data sources, not the number of buildings.

  auto    --only S    free: a program reads rooflines on hundreds of buildings (S = hdb, big, small; run them side by side)
  sample  --round N   blind-ruler contact sheets for a vision model or a person: roundN/readings.csv, tile,tick (or tile,x)
  area    --name A    free: the same reader on every kind of building in one of AREAS, to see whether the pilot's rules hold there
  learn               fit rules on the free readings, with HDB as the control; keep a rule only if it wins on the vision readings
  score   --round N   compare the model with vision readings, per source
then rebuild and sample a new round, which never reuses a building.
"""
import argparse, csv, json, pathlib, random, time
import numpy as np
from pyproj import Transformer
import build, street_ruler as R

ROOT = build.ROOT
PASS_BIAS, PASS_N = 0.20, 6  # one photo is good to 15-20%, so claim no more: the whole 80% range of the median must lie inside this
svy = Transformer.from_crs(4326, 3414, always_xy=True).transform; ll = Transformer.from_crs(3414, 4326, always_xy=True).transform


class Grids:
    """! @brief Finished 5 m grids of a region, for lookups by position."""
    def __init__(self, region):
        """! @brief Open the ground, building and canopy grids.
        @param region Region id."""
        self.m = json.load(open(ROOT / "app/data" / region / "meta.json")); self.d = {n: np.load(ROOT / "data/rt" / region / f"{n}.npy", mmap_mode="r") for n in ("dtm", "bld", "can")}
    def at(self, n, x, y):
        """! @brief Value at an SVY21 position, clamped to the region.
        @param n Grid name: dtm, bld or can.
        @param x Easting in metres.
        @param y Northing in metres.
        @return Height in metres."""
        r, c = int((self.m["n1"] - y) / self.m["cell"]), int((x - self.m["e0"]) / self.m["cell"]); return float(self.d[n][min(max(r, 0), self.m["h"] - 1), min(max(c, 0), self.m["w"] - 1)]) / 10


def stratum(p, area):
    """! @brief Group of a building in the check: hdb, floors, mapped, big or small.
    @param p Building properties.
    @param area Footprint in m2.
    @return Group name, or None when the building is not used."""
    if p["s"] == "hdb": return "hdb" if (p.get("l") or 0) >= 5 else None  # low HDB amenities are few
    size = "big" if area >= build.BIG else "small"
    return {"osm_levels": "floors", "osm_height": "mapped", "guess": size, "satellite": size}.get(p["s"])


def load(region, box=None):
    """! @brief Solid buildings over 60 m2 with their group.
    @param region Region id.
    @param box Optional SVY21 box that must hold the centre.
    @return Generator of (properties, footprint, group)."""
    for p, g in build.built(region):
        if p.get("thin") or (box and not (box[0] < g.centroid.x < box[2] and box[1] < g.centroid.y < box[3])): continue
        s = stratum(p, g.area)
        if s and g.area > 60: yield p, g, s


# Areas unlike the pilot, for `area`: SVY21 boxes
AREAS = {"cbd": [28600, 28400, 31200, 31200], "eastcoast": [34500, 30800, 38500, 33500], "changi": [39000, 34500, 43500, 38500], "yishun": [27000, 44000, 30500, 47000], "serangoongardens": [30800, 37800, 32800, 39800]}


def readings(base):
    """! @brief All blind ruler readings of a region.
    @param base Folder data/heights/REGION.
    @return List of dicts with the reading in metres under "h" and the model under "model"."""
    out = []
    for d in sorted(base.glob("round*")):
        if not (d / "readings.csv").exists(): continue
        key = json.load(open(d / "key.json"))
        for r in csv.reader(open(d / "readings.csv")):
            if len(r) >= 2 and r[0].strip() in key and r[1].strip().lower() != "x":
                k = key[r[0].strip()]; t = float(r[1])
                if t > 0: out.append({**k, "round": int(d.name[5:]), "h": t * k["unit"]})
    return out


def main():
    """! @brief Command line: auto, sample, area, learn and score. See the text at the top of this file."""
    ap = argparse.ArgumentParser(); ap.add_argument("cmd"); ap.add_argument("--region", default="boonlay"); ap.add_argument("--round", type=int, default=1)
    ap.add_argument("--n", type=int, default=12); ap.add_argument("--only", default=""); ap.add_argument("--name", default="cbd"); ap.add_argument("--seconds", type=float, default=100); a = ap.parse_args()
    base = ROOT / "data/heights" / a.region; d = base / f"round{a.round}"
    if a.cmd == "sample":
        used = {k["id"] for q in base.glob("round*/key.json") if q.parent != d for k in json.load(open(q)).values()}
        G, rng, pool, t0 = Grids(a.region), random.Random(a.round), {}, time.time()
        for p, g, s in load(a.region):
            if p["o"] not in used and (not a.only or s in a.only.split(",")): pool.setdefault(s, []).append((p, g))
        items, tried = [], {}
        for s, L in sorted(pool.items()):
            L.sort(key=lambda x: rng.random() ** (1 / (x[1].area ** 0.5 * x[0]["h"])), reverse=True); got = 0
            for i in range(0, min(len(L), a.n * 20), 16):  # query photos in parallel, then choose
                with R.cf.ThreadPoolExecutor(8) as ex: V = list(ex.map(lambda x: safe(x, G), L[i:i + 16]))
                for (p, g), v in zip(L[i:i + 16], V):
                    tried[s] = tried.get(s, 0) + 1
                    if v and got < a.n: got += 1; items.append({"key": p["o"], "g": g, "view": v, "h": p["h"], "stratum": s, "scale": v[1], "tile": v[2]}); items[-1]["view"] = v[0]
                if got >= a.n or time.time() - t0 > 60 * (1 + sorted(pool).index(s)): break
        rng.shuffle(items); P = R.sheets(items, d, seed=a.round); print("tried", tried, "| sheets", len(P), "| tiles", len(items), "|", round(time.time() - t0), "s"); return
    if a.cmd == "area":  # turn by turn through the kinds of building, until n of them have been read
        G, rng, t0 = Grids(a.region), random.Random(3), time.time(); f = base / f"area_{a.name}.json"; f.parent.mkdir(parents=True, exist_ok=True); done = json.load(open(f)) if f.exists() else {}; pool = {}
        for p, g, s in load(a.region, AREAS[a.name]):
            if p["o"] not in done: pool.setdefault(s, []).append((p, g, s))
        for L in pool.values(): L.sort(key=lambda x: rng.random() ** (1 / (x[1].area ** 0.5 * x[0]["h"])))  # pop() takes the likeliest to matter
        while any(pool.values()) and time.time() - t0 < a.seconds and sum(v["read"] is not None for v in done.values()) < a.n:
            J = [L.pop() for L in pool.values() for _ in range(3) if L]
            with R.cf.ThreadPoolExecutor(4) as ex:
                for (p, g, s), v in zip(J, ex.map(lambda x: safe(x, G), J)): done[p["o"]] = {"stratum": s, "kind": p["k"], "name": p.get("n", ""), "area": round(g.area), "model": p["h"], "read": round(v[2].info["edge"] * p["h"] * v[1] / 10, 1) if v else None}
            json.dump(done, open(f, "w"), indent=0)
        print(a.name, "tried", len(done), "read", sum(v["read"] is not None for v in done.values()), round(time.time() - t0), "s"); return
    if a.cmd == "auto":  # free: read rooflines by program on as many buildings as time allows; one process per stratum
        G, rng, t0, s = Grids(a.region), random.Random(7), time.time(), a.only; f = base / f"auto_{s}.json"; f.parent.mkdir(parents=True, exist_ok=True)
        done = json.load(open(f)) if f.exists() else {}; L = [(p, g) for p, g, q in load(a.region) if q == s and p["o"] not in done]
        L.sort(key=lambda x: rng.random() ** (1 / (x[1].area ** 0.5 * x[0]["h"])), reverse=True)
        for i in range(0, len(L), 12):
            if time.time() - t0 > a.seconds: break
            with R.cf.ThreadPoolExecutor(4) as ex:
                for (p, g), v in zip(L[i:i + 12], ex.map(lambda x: safe(x, G), L[i:i + 12])): done[p["o"]] = [round(v[2].info["edge"] * p["h"] * v[1] / 10, 1), p["h"], round(v[0][4])] if v else None
        json.dump(done, open(f, "w")); print(s, "tried", len(done), "read", sum(v is not None for v in done.values()), "of", len(L), round(time.time() - t0), "s"); return
    read = readings(base)
    if a.cmd == "score":
        for s in sorted({r["stratum"] for r in read if r["round"] == a.round}):
            e = np.array([r["model"] / r["h"] - 1 for r in read if r["stratum"] == s and r["round"] == a.round]); b = np.median(e)
            lo, hi = np.percentile(np.median(e[np.random.default_rng(0).integers(0, len(e), (4000, len(e)))], 1), [10, 90])
            print(f"{s:7} n={len(e):2} model vs photo: median {b:+.0%} (80% range {lo:+.0%} to {hi:+.0%}), typical miss {np.median(abs(e)):.0%}, worst {e[abs(e).argmax()]:+.0%}  {'too few readings' if len(e) < PASS_N else 'PASS' if max(-lo, hi) <= PASS_BIAS else 'off' if lo > PASS_BIAS or hi < -PASS_BIAS else 'not settled'}")
    if a.cmd == "learn":
        build.BOX = json.load(open(ROOT / "pipeline/regions.json"))[a.region]["svy21"]; f = ROOT / "pipeline" / f"heights_{a.region}.json"
        B = [(p, g) for p, g, s in load(a.region)]; sat = dict(zip((p["o"] for p, _ in B), build.satellite_heights(ROOT / "data/raw" / a.region, [{"g": g} for _, g in B])))
        kind = {p["o"]: p["k"] for p, _ in B}; auto = {s: {k: v for k, v in json.load(open(base / f"auto_{s}.json")).items() if v} for s in ("hdb", "big", "small") if (base / f"auto_{s}.json").exists()}
        # HDB storeys are official, so HDB blocks measure the program reader itself; divide its bias out of the rest
        bias = float(np.median([v[0] / v[1] for v in auto["hdb"].values()])); print(f"program reader runs {bias - 1:+.0%} on {len(auto['hdb'])} HDB blocks"); rules = {"satellite": {}}
        for size in ("big", "small"):
            test = [(sat[r["id"]], build.DEFAULT[kind[r["id"]]], r["h"]) for r in read if r["stratum"] == size and np.isfinite(sat.get(r["id"], np.nan))]; seen = {r["id"] for r in read}
            x, y = np.array([(sat[k], v[0] / bias) for k, v in auto[size].items() if k not in seen and np.isfinite(sat.get(k, np.nan))]).T
            b = float(np.clip(np.median([(y[i] - y[j]) / (x[i] - x[j]) for i in range(len(x)) for j in range(i) if abs(x[i] - x[j]) > 1]), 0, 1.5)); c = float(np.median(y - b * x))  # Theil-Sen: outlier-proof
            z, g, t = np.array(test).T; new, old = (float(np.median(abs(q / t - 1))) for q in (c + b * z, g)); use = new < 0.8 * old
            print(f"{size}: {c:.1f} + {b:.2f} x satellite, from {len(x)} free readings. On {len(t)} vision readings it never saw: miss {new:.0%}, the guess {old:.0%} -> {'use' if use else 'keep the guess'}")
            if use: rules["satellite"][size] = {"a": round(c, 1), "b": round(b, 2)}
        json.dump({"rules": rules, "readings": len(read), "free_readings": sum(map(len, auto.values()))}, open(f, "w"), indent=1)


def safe(x, G):
    """! @brief First photo of this building that passes the free roofline check, with its tile, or None.
    @param x (properties, footprint).
    @param G Grids object of the region.
    @return (view, ruler scale, tile image) or None."""
    try:
        for v in R.pick_view(x[1], x[0]["h"], G, svy, ll):
            scale = random.Random(x[0]["o"]).uniform(1.25, 2.3); t = R.tile("", x[1], v, x[0]["h"] * scale / 10)
            if t.info["edge"] is not None: return v, scale, t
    except Exception as e: return None  # one failed photo query must not stop the sample


if __name__ == "__main__": main()
