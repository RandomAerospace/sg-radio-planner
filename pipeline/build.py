## @file build.py
#  @brief Turn the downloaded layers of one region into the grids, 3D mesh, vector tiles and lists the app uses.
#
#  Read data/raw/REGION, write data/rt/REGION and app/data/REGION. The method is described in docs/base-map.md.

"""Turn data/raw/<region> into the grid, vectors and mesh the app uses.
Usage: uv run python pipeline/build.py --region boonlay
Every step is region-agnostic; adding an area means adding a box to regions.json. Grids are made in blocks by a few
processes and written to memory-mapped files, so the island needs no more memory than a town. Format: docs/ISLAND.md."""
import argparse, collections, csv, gzip, json, os, pathlib, re, shutil, time
from concurrent.futures import ProcessPoolExecutor
import numpy as np
import rasterio, shapely
from rasterio.features import rasterize, shapes, sieve
from rasterio.transform import from_bounds, from_origin
from rasterio.warp import Resampling, reproject
from pyproj import Transformer
from scipy.ndimage import gaussian_filter, label, uniform_filter
from shapely import STRtree, constrained_delaunay_triangles, make_valid
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, mapping, shape
from shapely import transform as _shp
from shapely.ops import polygonize, unary_union
import tiles

ROOT = pathlib.Path(__file__).resolve().parent.parent
to_svy = Transformer.from_crs(4326, 3414, always_xy=True).transform
to_ll = Transformer.from_crs(3414, 4326, always_xy=True).transform

# metres per storey and default height by use, applied only when nothing better exists
STOREY = collections.defaultdict(lambda: 3.2, {"industrial": 5.0, "warehouse": 5.0, "commercial": 4.0, "retail": 4.0,
    "office": 4.0, "school": 3.6, "university": 3.8, "hospital": 4.2, "parking": 3.0})
DEFAULT = collections.defaultdict(lambda: 9.0, {"industrial": 14.0, "warehouse": 14.0, "commercial": 12.0, "retail": 10.0,
    "house": 9.0, "terrace": 9.0, "detached": 9.0, "semidetached_house": 9.0, "apartments": 36.0, "residential": 30.0,
    "school": 15.0, "university": 18.0, "hut": 3.5, "shed": 3.5, "service": 4.0, "transportation": 6.0,
    "train_station": 14.0, "storage_tank": 14.0, "dormitory": 25.0})
THIN = {"roof", "canopy", "carport", "bridge"}  # sheet roofs and covered walkways: drawn, not treated as solid blocks
ABBR = {"STREET": "ST", "AVENUE": "AVE", "ROAD": "RD", "DRIVE": "DR", "PLACE": "PL", "CENTRAL": "CTRL", "NORTH": "NTH",
        "SOUTH": "STH", "CRESCENT": "CRES", "CLOSE": "CL", "TERRACE": "TER", "JALAN": "JLN", "BUKIT": "BT", "UPPER": "UPP",
        "GARDENS": "GDNS", "LORONG": "LOR", "PARK": "PK", "HEIGHTS": "HTS", "TANJONG": "TG", "KAMPONG": "KG"}
norm = lambda s: " ".join(ABBR.get(w, w) for w in re.sub(r"[.,']", "", s.upper()).split())


def shp_transform(fn, g):
    """! @brief 2-D reprojection, vectorised over coordinates.
    @param fn Function (x array, y array) to (x, y, ...).
    @param g Geometry or array of geometries.
    @return The reprojected geometry or array."""
    return _shp(g, lambda c: np.column_stack(fn(c[:, 0], c[:, 1])[:2]))


def num(v):
    """! @brief Leading number of an OSM tag value. The unit is ignored, so "30 ft" gives 30.
    @param v Tag value or None.
    @return Float, or None when the value does not start with a number."""
    m = re.match(r"\s*([\d.]+)", str(v or ""))
    return float(m.group(1)) if m and m.group(1) != "." else None


def osm_polygon(el):
    """! @brief Polygon of an OSM way or multipolygon relation, in longitude and latitude.
    @param el Overpass element with geometry.
    @return Shapely geometry, or None when there is no closed outline."""
    if el["type"] == "way":
        pts = [(p["lon"], p["lat"]) for p in el.get("geometry", [])]
        return Polygon(pts) if len(pts) >= 4 else None
    rings = {"outer": [], "inner": []}
    for m in el.get("members", []):
        if m["type"] == "way" and m.get("geometry"):
            rings.setdefault(m["role"] or "outer", []).append([(p["lon"], p["lat"]) for p in m["geometry"]])
    outer = unary_union(list(polygonize(unary_union([shape({"type": "LineString", "coordinates": r}) for r in rings["outer"]])))) if rings["outer"] else None
    if outer is None or outer.is_empty:
        return None
    for r in rings["inner"]:
        if len(r) >= 4 and r[0] == r[-1]:
            outer = outer.difference(make_valid(Polygon(r)))
    return outer


def clean(g):
    """! @brief Repair a geometry and keep only its polygons over 6 m2.
    @param g Shapely geometry in metres.
    @return Polygon, MultiPolygon or None."""
    g = make_valid(g)
    parts = [p for p in getattr(g, "geoms", [g]) if p.geom_type == "Polygon" and p.area > 6]
    return None if not parts else parts[0] if len(parts) == 1 else MultiPolygon(parts)


def land_area(raw):
    """! @brief Singapore's land in SVY21 with 60 m of slack for jetties and piers, or None when the region has no such file.
    @param raw Folder data/raw/REGION.
    @return Shapely geometry or None."""
    f = raw / "singapore_land.geojson"
    if not f.exists(): return None
    d = json.load(open(f, encoding="utf-8")); g = [make_valid(shape(q["geometry"])) for q in d.get("features", [d] if "geometry" in d else [])]
    return unary_union(shp_transform(to_svy, np.array(g, object))).buffer(60, quad_segs=2)


def load_buildings(raw, shared):
    """! @brief Merge OSM and HDB footprints and give every building a height and a source for it.

    Order of the height rules: HDB storeys, OSM height, OSM floors, default by use. Mapped parts may then replace an
    outline, satellite rules may replace a default, CV_CONFIRMED multi-source fusion and street-level CV
    (cv_levels, cv_fused, fused) may replace a guess or satellite estimate on solid buildings, and a manually
    photo-checked height replaces anything.
    Uses the globals BOX, FIX, CHECKED and CV_CONFIRMED, which main() sets.
    @param raw Folder data/raw/REGION.
    @param shared Folder data/raw/shared with the island-wide HDB files.
    @return (list of building dicts, dict of QA counts). Keys used later: o id, g footprint, h height in m, src height
    source, lv floors, kind use, thin sheet roof, name, ok photo-confirmed."""
    floors, qa = {}, collections.Counter()
    for r in csv.DictReader(open(shared / "hdb_property.csv", encoding="utf-8")):
        floors[r["blk_no"].strip().upper(), norm(r["street"])] = (int(r["max_floor_lvl"]), r["multistorey_carpark"] == "Y" and r["residential"] != "Y")
    out = []
    els = [(g, {k: el[k] for k in ("type", "id", "tags")}) for el in json.load(open(raw / "osm_buildings.json", encoding="utf-8"))["elements"]
           if el["tags"].get("location") != "underground" and el["tags"].get("building") != "no" and (g := osm_polygon(el)) is not None]
    G = shp_transform(to_svy, np.array([g for g, _ in els], object)); land = land_area(raw)
    if land is not None: shapely.prepare(land)
    for g, (_, el) in zip(G, els):
        g = clean(g)
        if g is None: continue
        if land is not None and not land.intersects(g): qa["outside_singapore"] += 1; continue
        out.append({"o": el["type"][0] + str(el["id"]), "g": g, "t": el["tags"], "part": "building:part" in el["tags"] and "building" not in el["tags"]})
    tree = STRtree([b["g"] for b in out])

    # HDB footprints carry a block and street code, no street name. Learn code -> street from OSM addresses.
    hdb = []
    for f in json.load(open(shared / "hdb_buildings.geojson", encoding="utf-8"))["features"]:
        g = shape(f["geometry"]); c = to_svy(*g.representative_point().coords[0])
        if BOX[0] - 100 < c[0] < BOX[2] + 100 and BOX[1] - 100 < c[1] < BOX[3] + 100:
            g = clean(shp_transform(to_svy, g))
            if g is not None:
                hdb.append({"g": g, "blk": f["properties"]["BLK_NO"].strip().upper(), "code": f["properties"]["ST_COD"], "i": None})
    votes = collections.defaultdict(collections.Counter)
    for h in hdb:
        best = max((i for i in tree.query(h["g"], "intersects") if not out[i]["part"]), default=None,
                   key=lambda i: out[i]["g"].intersection(h["g"]).area)
        if best is not None and out[best]["g"].intersection(h["g"]).area > 0.4 * min(h["g"].area, out[best]["g"].area):
            h["i"] = best; t = out[best]["t"]
            if t.get("addr:street") and t.get("addr:housenumber", "").upper() == h["blk"]:
                votes[h["code"]][norm(t["addr:street"])] += 1
    for h in hdb:
        t = out[h["i"]]["t"] if h["i"] is not None else {}
        street = norm(t["addr:street"]) if t.get("addr:street") else (votes[h["code"]].most_common(1) or [("", 0)])[0][0]
        fl = floors.get((h["blk"], street))
        if fl is None and votes[h["code"]]:
            fl = floors.get((h["blk"], votes[h["code"]].most_common(1)[0][0]))
        if h["i"] is None:  # HDB block missing from OSM
            out.append({"o": f"hdb-{h['blk']}-{h['code']}", "g": h["g"], "t": {"building": "apartments", "addr:housenumber": h["blk"], "addr:street": street.title()}, "part": False})
            h["i"] = len(out) - 1; qa["added_from_hdb"] += 1
        if fl:
            out[h["i"]]["hdb"] = fl

    diffs = []
    for b in out:
        t = b["t"]; kind = t.get("building") if t.get("building") not in (None, "yes") else t.get("building:part", "yes")
        lv, ht = num(t.get("building:levels")), num(t.get("height"))
        per = STOREY[kind]
        if b.get("hdb"):
            n, carpark = b["hdb"]; b["lv"] = n
            # HDB/BCA precast guide: 3.6 m first storey, 2.8 m above, so 2.8 n + 0.8 to the roof slab. The rest is parapet, set by the photo check
            b["h"], b["src"] = (n * 3.0 + 1.5 if carpark else 2.8 * n + FIX["hdb_add"]), "hdb"
            if lv: diffs.append(n - lv)
            if ht: qa["hdb_and_osm_height"] += 1
        elif ht: b["h"], b["src"], b["lv"] = ht, "osm_height", lv
        elif lv and lv >= 10 and FIX.get("new_hdb") and re.fullmatch(r"\d+[A-Z]", t.get("addr:housenumber", "")) and kind in ("apartments", "residential", "yes", "construction"):
            b["h"], b["src"], b["lv"] = 2.8 * lv + FIX["hdb_add"], "osm_levels", lv; qa["new_hdb_by_number"] += 1  # number plus letter: an HDB block newer than the HDB list, with HDB storeys
        elif lv: b["h"], b["src"], b["lv"] = lv * per * FIX["floors_scale"] + 1, "osm_levels", lv
        else: b["h"], b["src"], b["lv"] = DEFAULT[kind], "guess", None
        b["thin"] = kind in THIN or t.get("man_made") == "bridge"
        if b["thin"] and b["src"] == "guess": b["h"] = 4.0
        b["h"] = float(np.clip(b["h"], 2.5, 300)); b["kind"] = kind
        name = t.get("name") or (f"Blk {t['addr:housenumber']} {t.get('addr:street', '')}".strip() if t.get("addr:housenumber") else "")
        b["name"] = name
    # When mapped parts cover most of an outline, the parts carry the real shape
    parts = [b for b in out if b["part"]]
    if parts:
        pt = STRtree([p["g"] for p in parts])
        keep = []
        for b in out:
            if not b["part"]:
                hit = [parts[i] for i in pt.query(b["g"], "intersects")]
                if hit and unary_union([p["g"] for p in hit]).intersection(b["g"]).area > 0.7 * b["g"].area:
                    for p in hit:
                        p["name"] = p["name"] or b["name"]
                        if p["src"] == "guess" or (b["src"] == "hdb" and p["lv"] and b["lv"] and p["lv"] >= b["lv"] * .8):
                            p["h"], p["src"], p["lv"] = b["h"], b["src"], b["lv"]
                    qa["outline_replaced_by_parts"] += 1; continue
            keep.append(b)
        out = keep
    if FIX.get("satellite"):
        sat = satellite_heights(raw, out)
        for i, b in enumerate(out):
            if b["src"] != "guess" or b["thin"]: continue
            size = "big" if b["g"].area >= BIG else "mid" if b["g"].area >= 400 else "small"; r = FIX["satellite"].get(size)
            if size == "small" and b["kind"] in ("residential", "apartments", "dormitory") and FIX.get("small_homes"): b["h"] = FIX["small_homes"]
            if not r or not np.isfinite(sat[i]) or ("curve" in r and (b["kind"] in ("hut", "shed", "service", "storage_tank") or sat[i] < r["curve"][0][0])): continue
            b["h"], b["src"] = float(np.clip(np.interp(sat[i], *zip(*r["curve"])) if "curve" in r else r["a"] + r["b"] * sat[i], 3, 120)), "satellite"
    for b in out:
        b["ok"] = False
        if b["thin"]: continue
        cv = CV_CONFIRMED.get(b["o"])
        if not cv: continue
        if cv.get("h") is not None and b["src"] in ("guess", "satellite"):
            b["h"], b["src"] = float(np.clip(cv["h"], 2.5, 300)), cv.get("s", "fused")
            if cv.get("l") is not None: b["lv"] = int(cv["l"])
        if cv.get("c"): b["ok"] = True
    for b in out:
        q = CHECKED.get(b["o"])
        if q: b["ok"] = True
        if q and q.get("h"): b["h"], b["src"] = q["h"], "photo"
    for b in out: qa["height_" + b["src"]] += 1
    d = np.array(diffs)
    qa_out = dict(qa, buildings=len(out), hdb_vs_osm_levels={"n": len(d), "within_1": round(float((abs(d) <= 1).mean()), 3), "median_diff": float(np.median(d)), "worst": float(abs(d).max())} if len(d) else {})
    return out, qa_out


CHECKED = {}  # building id -> what several street photos showed (pipeline/check_patch.py)
CV_CONFIRMED = {}  # building id -> CV level-counting + multi-source fusion (pipeline/cv_confirm.py)
BIG = 1200  # m2: large sheds and flats, against houses and small sheds
# Corrections learned by pipeline/verify_heights.py; these are the values before any photo check
FIX = {"hdb_add": 2.0, "floors_scale": 1.0}


def satellite_heights(raw, blds):
    """! @brief 80th percentile of Google Open Buildings 2.5D (2023) inside each footprint; nan where it sees no building.

    Raw values run high in dense blocks, so never use them without the fitted correction. A pixel counts when building
    presence is over 0.4, and a footprint needs at least three such pixels.
    @param raw Folder data/raw/REGION.
    @param blds Dicts with the footprint under "g".
    @return Array of heights in metres, one per building."""
    out = np.full(len(blds), np.nan)
    if not (raw / "h_google.tif").exists(): return out
    bb = shapely.bounds(np.array([b["g"] for b in blds], object)); H, W = int((BOX[3] - BOX[1]) / 4), int((BOX[2] - BOX[0]) / 4); K, V = [], []
    for r0 in range(0, H, 1800):
        n = min(1800, H - r0); top = BOX[3] - 4 * r0; tf = from_origin(BOX[0], top, 4, 4); a = []; L = np.flatnonzero((bb[:, 3] > top - 4 * n) & (bb[:, 1] < top))
        if not len(L): continue
        for f in ("h_google.tif", "p_google.tif"):
            with rasterio.open(raw / f) as d: z = np.full((n, W), np.nan, "f4"); reproject(rasterio.band(d, 1), z, dst_transform=tf, dst_crs="EPSG:3414", dst_nodata=np.nan); a.append(z)
        ids = rasterize(((blds[i]["g"], i + 1) for i in L), (n, W), transform=tf, dtype="i4")
        m = (ids > 0) & (np.nan_to_num(a[1]) > 0.4) & np.isfinite(a[0]); K.append(ids[m] - 1); V.append(a[0][m])
    k, v = np.concatenate(K), np.concatenate(V)
    o = np.lexsort((v, k)); k, v = k[o], v[o]; st = np.flatnonzero(np.r_[True, k[1:] != k[:-1]]); n = np.diff(np.r_[st, len(k)])
    ok = n >= 3; out[k[st[ok]]] = v[st[ok] + (0.8 * (n[ok] - 1)).astype(int)]
    return out


TREE_LC = (4, 6, 8, 10)  # classes with tree canopy in the 2019 Singapore ecosystem map


PALMS = re.compile(r"Livistona|Roystonea|Ptychosperma|Cocos|Archontophoenix|Elaeis|Wodyetia|Caryota|Phoenix|Sabal|Veitchia|Areca|Dypsis|Licuala|Washingtonia|Bismarckia|Cyrtostachys|Oncosperma|Saribus|Adonidia|Corypha", re.I)


def crown(species, h, girth):
    """! @brief Crown radius and clear trunk height, m.

    Rain tree crowns are as wide as the tree is tall (NParks: 20-30 m both ways) once grown; palms carry 5 m on top of a
    bare stem (NParks). The 0.3 h for other species and the 0.35 h of clear trunk are assumptions.
    @param species Botanical name.
    @param h Tree height in metres.
    @param girth Girth band as text, for example "> 1.5".
    @return (crown radius, clear trunk height) in metres."""
    if PALMS.search(species): return 2.5, max(h - 3, 0.6 * h)
    if species.startswith("Samanea"): return (0.5 if girth.startswith(("> 1.5", "1.1")) else 0.35) * h, 0.35 * h
    return 0.3 * h, 0.35 * h


TYPICAL = 14.53865909576416  # median canopy height of the pilot's trees, m: stands in (times 0.7) where only the maps see trees
PAD = 40  # cells of overlap round a block: more than any filter or crown reaches


def reader(raw, tf, H, W):
    """! @brief Make a function that reads any raw raster onto one target grid.
    @param raw Folder data/raw/REGION.
    @param tf Affine transform of the target grid.
    @param H Rows of the target grid.
    @param W Columns of the target grid.
    @return Function read(name, how, band)."""
    def read(name, how=Resampling.bilinear, band=1):
        """! @brief Warp one band of a raw raster onto the grid as float32, nan where there is no data."""
        dst = np.full((H, W), np.nan, "f4")
        with rasterio.open(raw / name) as s:
            reproject(rasterio.band(s, band), dst, dst_transform=tf, dst_crs="EPSG:3414", resampling=how, dst_nodata=np.nan)
        return dst
    return read


def blocks(H, W, size=2000):
    """! @brief Core rectangles r0, r1, c0, c1, each with its padded rectangle.
    @param H Rows of the region.
    @param W Columns of the region.
    @param size Core size in cells.
    @return Generator of (core, padded)."""
    for r in range(0, H, size):
        for c in range(0, W, size):
            q = (r, min(r + size, H), c, min(c + size, W)); yield q, (max(q[0] - PAD, 0), min(q[1] + PAD, H), max(q[2] - PAD, 0), min(q[3] + PAD, W))


def paint(job):
    """! @brief Building heights and numbers of one block. Shapes come lowest first, so the tallest is painted last.
    @param job (rt folder, core rectangle, transform, footprints, heights, building numbers, sliver flags)."""
    rt, core, tf, g, h, n, sliver = job; (r0, r1, c0, c1), S = core, (core[1] - core[0], core[3] - core[2])
    bld, bid = np.zeros(S, "f4"), np.zeros(S, "i4")
    if len(g):
        bld = rasterize(zip(g, h), S, transform=tf, dtype="f4"); bid = rasterize(zip(g, n), S, transform=tf, dtype="i4")
        if sliver.any(): bld = np.maximum(bld, rasterize(zip(g[sliver], h[sliver]), S, transform=tf, dtype="f4", all_touched=True))  # keep slivers narrower than a cell
    put(rt, "bld", core, dm(bld)); put(rt, "bid", core, bid)


dm = lambda a: np.clip(np.round(a * 10), -32000, 32000).astype("<i2")
## @brief Write one block into a grid file on disk.
#  @param rt Folder data/rt/REGION.
#  @param name Grid name without .npy.
#  @param q Rectangle r0, r1, c0, c1.
#  @param a Values of the block.
def put(rt, name, q, a): m = np.load(rt / f"{name}.npy", mmap_mode="r+"); m[q[0]:q[1], q[2]:q[3]] = a; m.flush()
## @brief Create an empty grid file on disk.
#  @param rt Folder data/rt/REGION.
#  @param name Grid name without .npy.
#  @param shp Shape (rows, columns).
#  @param t Numpy type.
def new(rt, name, shp, t): np.lib.format.open_memmap(rt / f"{name}.npy", "w+", t, shp).flush()


def load_trees(raw):
    """! @brief Street and park trees, one by one, with species and a height band.

    The file trees.csv is optional. The candidate includes it. Redistribution rights remain unverified. Trees under 4 m are dropped.
    @param raw Folder data/raw/REGION.
    @return Array n x 5, lowest tree first: e, n, crown radius, clear trunk, height."""
    T = []
    if (raw / "trees.csv").exists():
        for t in csv.DictReader(open(raw / "trees.csv", encoding="utf-8")):
            b = [float(q) for q in re.findall(r"\d+(?:\.\d+)?", t["height_band_m"])]; hh = sum(b) / len(b) if b else 0
            if hh >= 4: T.append((float(t["x_svy21"]), float(t["y_svy21"]), *crown(t["species"], hh, t["girth_band_m"]), hh))
    T = np.array(T, "f8").reshape(-1, 5); return T[np.argsort(T[:, 4], kind="stable")]


def mapped_trees(raw):
    """! @brief Single mapped trees and tree rows the canopy models miss: 8 m crowns.
    @param raw Folder data/raw/REGION.
    @return (array of crown shapes, array of heights in metres)."""
    g = []
    if (raw / "osm_trees.json").exists():
        for el in json.load(open(raw / "osm_trees.json", encoding="utf-8"))["elements"]:
            t = el.get("tags", {})
            if t.get("natural") == "tree" and "lon" in el: g.append((Point(*to_svy(el["lon"], el["lat"])).buffer(4), num(t.get("height")) or TYPICAL * 0.7))
            elif t.get("natural") == "tree_row" and len(el.get("geometry", [])) > 1: g.append((shp_transform(to_svy, LineString([(q["lon"], q["lat"]) for q in el["geometry"]])).buffer(4), num(t.get("height")) or TYPICAL * 0.7))
    return np.array([q[0] for q in g], object), np.array([q[1] for q in g], "f8")


def foliage(job):
    """! @brief Canopy height of one block in metres, 0 where there is no tree.

    Three fine maps vote on where trees stand, two coarse ones break ties, and recent satellite passes veto what has since
    been cleared. Optional layers that are missing are skipped. Writes the grids can, cb, treecheck and band.
    @param job (raw folder, rt folder, core rectangle, padded rectangle, e0, n1, cell size, recorded trees, (mapped tree
    shapes, their heights), land shape or None).
    @return (recorded trees kept in the core rectangle, dict of areas in hectares)."""
    raw, rt, core, full, e0, n1, cell, T, (mg, mh), land = job; H, W = full[1] - full[0], full[3] - full[2]; tf = from_origin(e0 + full[2] * cell, n1 - full[0] * cell, cell, cell)
    read = reader(raw, tf, H, W); bld = np.load(rt / "bld.npy", mmap_mode="r")[full[0]:full[1], full[2]:full[3]]; has = lambda n: (raw / n).exists(); near = Resampling.nearest
    c1 = np.nan_to_num(read("canopy_height.tif", near)); c2 = np.nan_to_num(read("chm_v2.tif", near)) if has("chm_v2.tif") else c1
    lc = np.nan_to_num(read("sg_landcover.tif", near)) if has("sg_landcover.tif") else np.zeros((H, W), "u1")
    red, nir, vh = read("s2_red.tif"), read("s2_nir.tif"), read("s1_vh.tif") if has("s1_vh.tif") else np.ones((H, W), "f4")  # no radar, no radar veto
    ndvi = (nir - red) / np.maximum(nir + red, 1); vh_db = 10 * np.log10(np.maximum(uniform_filter(np.nan_to_num(vh), 5), 1e-5)); del red, nir, vh
    fine = [c1 > 3, c2 > 3] + ([np.isin(lc, TREE_LC)] if has("sg_landcover.tif") else [])
    coarse = [read(n, near) == v for n, v in (("worldcover.tif", 10), ("lulc_io.tif", 2)) if has(n)]
    votes = sum(v.astype("u1") for v in fine); back = sum(v.astype("u1") for v in coarse) == len(coarse) if coarse else np.zeros((H, W), bool)
    tree = (votes >= 2) | ((votes == 1) & back & (ndvi > 0.6))
    # Height: the newer model where it sees a tree, the older one otherwise, and a typical stand height where only the maps see trees
    h = np.where(c2 > 3, c2, np.where(c1 > 3, c1, 0)); h = np.where(tree & (h == 0), TYPICAL * 0.7, h)
    patch = uniform_filter(tree.astype("f4"), max(3, 50 // cell)) > 0.6  # stands, not street trees
    loss = np.nan_to_num(read("forest_loss.tif", near)) if has("forest_loss.tif") else np.zeros((H, W), "u1")
    cleared = tree & patch & ((ndvi < 0.45) | (vh_db < -18) | ((loss >= 20) & (ndvi < 0.6)))
    can = np.where(tree & ~cleared, h, 0).astype("f4")
    if len(mg): m = rasterize(zip(mg, mh), (H, W), transform=tf, dtype="f4"); can = np.where((can == 0) & (ndvi > 0.3), m, can)
    # Crown base: leaves of a dense stand reach the ground, a lone tree has a bare trunk. Negative marks a tree recorded one by one
    cb = np.where((can > 0) & ~patch, 0.3 * can, 0).astype("f4")
    if len(T):  # recorded trees: canopy models miss most of these
        r, c = ((tf.f - T[:, 1]) / cell).astype(int), ((T[:, 0] - tf.c) / cell).astype(int); ok = (T[:, 1] <= tf.f) & (T[:, 0] >= tf.c) & (r < H) & (c < W); T, r, c = T[ok], r[ok], c[ok]
        ok = ~patch[r, c] & (bld[r, c] == 0) & (ndvi[r, c] > 0.2); T, r, c = T[ok], r[ok] + full[0], c[ok] + full[2]
        if len(T): i = rasterize(zip(shapely.buffer(shapely.points(T[:, :2]), np.maximum(T[:, 2], 2.6), quad_segs=16), range(1, len(T) + 1)), (H, W), transform=tf, dtype="i4") * ~patch; Q = np.vstack([np.zeros((1, 5)), T]).astype("f4"); can = np.where(i > 0, Q[i, 4], can); cb = np.where(i > 0, -Q[i, 3], cb)
        T = T[(r >= core[0]) & (r < core[1]) & (c >= core[2]) & (c < core[3])]
    if land is not None: can[(rasterize([land], (H, W), transform=tf, dtype="u1") if not land.is_empty else can * 0) == 0] = 0
    can[bld > 0] = 0; cb[can == 0] = 0; ha = lambda m: float(m[I].sum()) * cell**2 / 1e4
    I = np.s_[core[0] - full[0]:core[1] - full[0], core[2] - full[2]:core[3] - full[2]]
    old = np.where((bld == 0) & (c1 >= 3), c1, 0); op = uniform_filter((old > 4).astype("f4"), max(3, 50 // cell)) > 0.6; old[op & ((ndvi < 0.45) | (vh_db < -18))] = 0
    put(rt, "can", core, dm(can[I])); put(rt, "cb", core, dm(cb[I])); put(rt, "treecheck", core, votes[I] | (old[I] > 0).astype("u1") << 4)
    put(rt, "band", core, bands(np.where(cb < 0, 0, can), cell)[I])
    return T.astype("f4"), {"tree_ha": ha(can > 0), "canopy_model_only_ha": ha(old > 0), "added_ha": ha((can > 0) & (old == 0)), "dropped_ha": ha((can == 0) & (old > 0)), "removed_as_cleared_ha": ha(cleared & (bld == 0)), "_agree": ha((votes == len(fine)) & (can > 0))}


def bands(can, cell):
    """! @brief Forest for display in 5 m height bands. Trees recorded one by one are drawn as trees instead.
    @param can Canopy height in metres.
    @param cell Cell size in metres (not used).
    @return Array of band numbers 0 to 5; BAND_H gives the height drawn for each."""
    stand = uniform_filter((can > 0).astype("f4"), 7) > 0.5; sm = np.where(stand, gaussian_filter(can, 1.5), can)
    band = np.digitize(sm, [4, 8, 12, 16, 20]).astype("u1"); big = sieve(band, 24, connectivity=4); band = np.where(stand, big, (can > 0) * np.maximum(np.digitize(can, [4, 10, 16]) * 2 - 1, 1)).astype("u1")
    return sieve(band, 2, connectivity=4)


BAND_H = np.array([0, 6, 10, 14, 18, 22])
def forest_tile(job):
    """! @brief Forest layer of one tile. Shapes are cut from a window wider than the tile, so neighbours agree along the edge.
    @param job (rt folder, zoom, x, y, highest zoom, e0, n1, cell size).
    @return ((x, y), layer bytes); the bytes are empty when the tile has no forest."""
    rt, z, x, y, top, e0, n1, cell = job; size = 2 * tiles.R / 2**z; k = 2 ** max(top - z, 0); step = cell * k; X, Y = x * size - tiles.R, tiles.R - y * size
    p = np.array([to_svy(*merc_ll(a, b)) for a in (X, X + size) for b in (Y, Y - size)]); m = size / 32; B = np.load(rt / "band.npy", mmap_mode="r"); H, W = (n // k * k for n in B.shape)
    c0, c1 = (int(np.clip((q - e0) / step, 0, W // k)) * k for q in (p[:, 0].min() - m, p[:, 0].max() + m)); r0, r1 = (int(np.clip((n1 - q) / step, 0, H // k)) * k for q in (p[:, 1].max() + m, p[:, 1].min() - m))
    if c1 <= c0 or r1 <= r0: return (x, y), b""
    b = np.array(B[r0:r1, c0:c1])
    if k > 1:
        q = b.reshape(b.shape[0] // k, k, -1, k); n = (q > 0).sum((1, 3)); b = np.where(n * 2 >= k * k, np.rint(q.sum((1, 3), dtype="i4") / np.maximum(n, 1)), 0).astype("u1"); b = sieve(b, 6, connectivity=4)
    if not b.any(): return (x, y), b""
    S = [(shape(s), int(v)) for s, v in shapes(b, transform=from_origin(e0 + c0 * cell, n1 - r0 * cell, step, step))]; G = np.array([s for s, _ in S], object); v = np.array([q for _, q in S])
    G = shapely.coverage_simplify(G, step * .9)[v > 0]; G = shapely.make_valid(shp_transform(to_merc, G)); out = tiles.cut("forest", z, G, None, [{"h": int(BAND_H[q])} for q in v[v > 0]], only=lambda a, b: (a, b) == (x, y))
    return (x, y), out.get((x, y), b"")


def mesh(job):
    """! @brief Every solid building as its footprint pulled up to its height: triangles in SVY21 metres minus the region origin.

    Every corner and shed stays: rays cost the same, and dropping them moved 3 to 37% of the undecided spots by over 3 dB.
    Walls start 2 m below the lowest ground at a corner. The flat roof is at the median corner ground plus the height.
    Courtyards are closed over, because only the outer ring is used.
    @param job (rt folder, footprints, heights with 0 for thin roofs, region box, cell size).
    @return (vertices n x 3 float32, faces m x 3 uint32, vertex count after each building, face count after each building)."""
    rt, geoms, heights, box, cell = job; V, F, nv, nf = [], [], [], []; d = np.load(rt / "ground.npy", mmap_mode="r"); H, W = d.shape
    ground_at = lambda x, y: d[np.clip(((box[3] - y) / cell).astype(int), 0, H - 1), np.clip(((x - box[0]) / cell).astype(int), 0, W - 1)]
    for g, h in zip(geoms, heights):
        for p in getattr(g, "geoms", [g]) if h > 0 else []:
            p = Polygon(p.exterior).simplify(0.1)
            if p.geom_type != "Polygon" or len(p.exterior.coords) < 4: continue
            ring = np.array(p.exterior.coords)[:-1]
            if not Polygon(ring).exterior.is_ccw: ring = ring[::-1]
            n, gz = len(ring), ground_at(ring[:, 0], ring[:, 1]); lo, hi, o = gz.min() - 2, float(np.median(gz)) + h, len(V)
            V += [(x, y, lo) for x, y in ring] + [(x, y, hi) for x, y in ring]
            for i in range(n): j = (i + 1) % n; F += [(o + i, o + j, o + n + j), (o + i, o + n + j, o + n + i)]
            idx = {(round(x, 3), round(y, 3)): i for i, (x, y) in enumerate(ring)}; t = shapely.get_parts(constrained_delaunay_triangles(Polygon(ring))); c = shapely.get_coordinates(t).reshape(-1, 4, 2)
            for q, up in zip(c[:, :3], shapely.is_ccw(shapely.get_exterior_ring(t))):
                k = [idx.get((round(x, 3), round(y, 3))) for x, y in (q if up else q[::-1])]
                if None not in k: F.append(tuple(o + n + i for i in k))
        nv.append(len(V)); nf.append(len(F))
    return np.array(V, "f4").reshape(-1, 3) - np.array([box[0], box[1], 0], "f4"), np.array(F, "u4").reshape(-1, 3), nv, nf


def building_tiles(job):
    """! @brief Buildings of a few tile columns of one zoom, written together with the forest layer already made for them.
    @param job (folder, zoom, first column, column after the last, outline tolerance in m, tile extent, footprints, ids,
    properties, forest layers by tile).
    @return (zoom, dict with tile count, bytes and largest tile)."""
    folder, z, x0, x1, tol, extent, g, ids, props, forest = job
    g = shp_transform(to_merc, shapely.make_valid(shapely.simplify(g, tol))) if len(g) else g
    return z, tiles.write(folder, z, tiles.cut("buildings", z, g, ids, props, extent=extent, only=lambda x, y: x0 <= x < x1) if len(g) else {}, forest)


def flatten(dtm, water, cell):
    """! @brief Level water, in place: the largest sheet is the sea (0 m); lakes and reservoirs from 5 ha lie at their median height.
    @param dtm Ground height in metres, changed in place.
    @param water Boolean water mask of the same shape.
    @param cell Cell size in metres."""
    l, _ = label(water); n = np.bincount(l.ravel()); n[0] = 0; big = np.flatnonzero(n >= 5e4 / cell**2); sea = n.argmax(); m = np.isin(l, big); ids, v = l[m], dtm[m]; o = np.lexsort((v, ids)); i, v = ids[o], v[o]
    level = np.zeros(len(n), "f4"); st = np.searchsorted(i, big); level[big] = v[st + n[big] // 2]; level[sea] = 0; dtm[m] = level[ids]


def halve(rt, H, W):
    """! @brief Step 2: four 5 m cells become one of 10 m. Rule chosen by measurement, see tests/step2.mjs.
    @param rt Folder data/rt/REGION.
    @param H Rows of the 5 m grid, even.
    @param W Columns of the 5 m grid, even."""
    L = {n: np.load(rt / f"{n}.npy", mmap_mode="r") for n in ("dtm", "bld", "can", "cb", "bid")}; O = {n: np.lib.format.open_memmap(rt / f"{n}10.npy", "w+", a.dtype, (H // 2, W // 2)) for n, a in L.items()}
    for r in range(0, H, 1000):
        q = coarse(*(np.array(L[n][r:r + 1000]).reshape(-1, 2, W // 2, 2).transpose(0, 2, 1, 3).reshape(-1, W // 2, 4) for n in L))
        for n, a in zip(L, q): O[n][r // 2:r // 2 + len(a)] = a


def coarse(dtm, bld, can, cb, bid, need=2, wood=2, top="mean"):
    """! @brief Combine four 5 m cells into one of 10 m. The last axis of every array holds the four cells.
    @param dtm Ground height.
    @param bld Building height.
    @param can Canopy height.
    @param cb Crown base height.
    @param bid Building number.
    @param need How many of the four cells must be built on for the 10 m cell to count as such.
    @param wood How many of the four cells must be wooded for the 10 m cell to count as such.
    @param top Height taken from those cells: "mean" or "max".
    @return The five arrays at 10 m, in the order of the arguments."""
    ## @brief Value of the chosen one of four cells.
    def pick(a, m): return np.take_along_axis(a, m[..., None], -1)[..., 0]
    ## @brief Mean over the n occupied cells, or the highest cell.
    def height(a, n): return np.rint(a.sum(-1, dtype="i4") / np.maximum(n, 1)) if top == "mean" else a.max(-1)
    nb = (bld > 0).sum(-1); on = nb >= need; b = np.where(on, height(bld, nb), 0).astype("i2"); t = bld.argmax(-1); ids = np.where(on, np.where(pick(bid, t) > 0, pick(bid, t), bid.max(-1)), 0)
    nc = (can > 0).sum(-1); on = (nc >= wood) & ~on; c = np.where(on, height(can, nc), 0).astype("i2"); t = np.where(on, pick(cb, can.argmax(-1)), 0).astype("i2")
    return np.rint(dtm.mean(-1)).astype("i2"), b, c, t, ids.astype("i4")


to_merc = Transformer.from_crs(3414, 3857, always_xy=True).transform
merc_ll = Transformer.from_crs(3857, 4326, always_xy=True).transform
ZOOMS = {10: (8000, 15), 11: (3000, 8), 12: (900, 3), 13: (150, 1), 14: (0, .3)}  # zoom: smallest footprint in m2 (or 60 m tall), and outline tolerance in m


def built(region):
    """! @brief Buildings of a finished region for the other pipeline tools.
    @param region Region id from regions.json.
    @return Generator of (properties, footprint in SVY21)."""
    for s in open(ROOT / "data/rt" / region / "footprints.jsonl", encoding="utf-8"):
        p, g = s.split("\t"); yield json.loads(p), shapely.from_wkb(g.strip())


def main():
    """! @brief Build one region from the command line: grids, mesh, tiles, lists, boundary, basemap images and meta.json."""
    global BOX, FIX, CHECKED, CV_CONFIRMED
    ap = argparse.ArgumentParser(); ap.add_argument("--region", default="boonlay"); ap.add_argument("--workers", type=int, default=4); a = ap.parse_args(); t0 = time.time()
    reg = json.load(open(ROOT / "pipeline/regions.json"))[a.region]; say = lambda s: print(f"{time.time() - t0:6.0f} s  {s}", flush=True)
    BOX = e0, n0, e1, n1 = reg["svy21"]; cell = reg["cell"]; W, H = (e1 - e0) // cell, (n1 - n0) // cell
    fix = next(f for r in (a.region, "boonlay") if (f := ROOT / "pipeline" / f"heights_{r}.json").exists()); FIX = {**FIX, **json.load(open(fix))["rules"]}  # other regions start from the pilot's rules
    for f in sorted((ROOT / "pipeline").glob("checked_*.json")): CHECKED |= json.load(open(f))
    CV_CONFIRMED = {}
    if (cvf := ROOT / "pipeline" / f"heights_cv_{a.region}.json.gz").exists():
        with gzip.open(cvf, "rt", encoding="utf-8") as fh: CV_CONFIRMED = json.load(fh).get("buildings", {})
    raw, out, rt = ROOT / "data/raw" / a.region, ROOT / "app/data" / a.region, ROOT / "data/rt" / a.region
    out.mkdir(parents=True, exist_ok=True); rt.mkdir(parents=True, exist_ok=True); B = list(blocks(H, W)); origin = lambda q: from_origin(e0 + q[2] * cell, n1 - q[0] * cell, cell, cell)

    # Terrain: smoothed because 30 m machine-learned ground has metre-scale bumps that would shadow a 1.5 m antenna
    dtm = np.nan_to_num(reader(raw, from_origin(e0, n1, cell, cell), H, W)("dtm_bare.tif", Resampling.cubic), nan=0.0)
    dtm = np.maximum(gaussian_filter(dtm, 30 / cell), 0)
    if reg.get("flat_water"): flatten(dtm, reader(raw, from_origin(e0, n1, cell, cell), H, W)("lulc_io.tif", Resampling.nearest) == 1, cell)
    np.save(rt / "ground.npy", dtm); np.save(rt / "dtm.npy", dm(dtm)); del dtm; say("terrain")

    blds, qa = load_buildings(raw, ROOT / "data/raw/shared"); say(f"{len(blds)} buildings")
    G = np.array([b["g"] for b in blds], object); hs = np.array([b["h"] for b in blds]); thin = np.array([b["thin"] for b in blds]); bb = shapely.bounds(G)
    order = np.argsort(np.where(thin, np.inf, hs), kind="stable")[:(~thin).sum()]; sliver = np.minimum(shapely.length(shapely.minimum_rotated_rectangle(G)) / 4, 99) < cell * 1.5
    for n, t in (("bld", "<i2"), ("bid", "<i4"), ("can", "<i2"), ("cb", "<i2"), ("treecheck", "u1"), ("band", "u1")): new(rt, n, (H, W), t)
    with ProcessPoolExecutor(a.workers) as ex:
        def jobs():
            """! @brief Work for paint(): the buildings that touch each block."""
            for q, _ in B:
                t = origin(q); s = order[(bb[order, 0] < t.c + (q[3] - q[2] + 1) * cell) & (bb[order, 2] > t.c - cell) & (bb[order, 3] > t.f - (q[1] - q[0] + 1) * cell) & (bb[order, 1] < t.f + cell)]; yield rt, q, t, G[s], hs[s], s + 1, sliver[s]
        list(ex.map(paint, jobs())); say("building grid")
        T, (mg, mh), land = load_trees(raw), mapped_trees(raw), land_area(raw); mb = shapely.bounds(mg) if len(mg) else np.zeros((0, 4))
        def jobs():
            """! @brief Work for foliage(): the trees and land that touch each block."""
            for q, f in B:
                t = origin(f); x0, x1, y0, y1 = t.c, t.c + (f[3] - f[2]) * cell, t.f - (f[1] - f[0]) * cell, t.f; m = (mb[:, 0] < x1) & (mb[:, 2] > x0) & (mb[:, 3] > y0) & (mb[:, 1] < y1)
                yield raw, rt, q, f, e0, n1, cell, T[(T[:, 0] >= x0) & (T[:, 0] < x1) & (T[:, 1] > y0) & (T[:, 1] <= y1)], (mg[m], mh[m]), None if land is None else land.intersection(shapely.box(x0, y0, x1, y1))
        R = list(ex.map(foliage, jobs())); say("forest")
        can = np.load(rt / "can.npy", mmap_mode="r"); cn = sum(np.bincount(can[r:r + 1000].ravel(), minlength=1200) for r in range(0, H, 1000)); del can
        F = {k: sum(q[1][k] for q in R) for k in R[0][1]}; cn[0] = 0; cum = np.cumsum(cn) / max(cn.sum(), 1); T = np.vstack([q[0] for q in R])
        qa["forest"] = {"street_trees": len(T), **{k: round(v) for k, v in F.items() if k[0] != "_"}, "all_fine_maps_agree_share": round(F["_agree"] / max(F["tree_ha"], 1), 2), "height_p50_p90": [int(np.searchsorted(cum, q)) / 10 for q in (.5, .9)]}
        k = 1000; cols, rows = -(-(e1 - e0) // k), -(-(n1 - n0) // k); t = np.clip((n1 - T[:, 1]) // k, 0, rows - 1).astype(int) * cols + np.clip((T[:, 0] - e0) // k, 0, cols - 1).astype(int)
        np.save(rt / "trees.npy", T[np.argsort(t, kind="stable")]); json.dump({"tile_m": k, "e0": e0, "n1": n1, "cols": cols, "rows": rows, "start": np.r_[0, np.cumsum(np.bincount(t, minlength=cols * rows))].tolist()}, open(rt / "trees_idx.json", "w"))
        halve(rt, H, W); say("10 m grids")

        N = 1500; hh = np.where(thin, 0, hs); M = list(ex.map(mesh, ((rt, G[i:i + N], hh[i:i + N], BOX, cell) for i in range(0, len(G), N))))
        ov, of = np.cumsum([0] + [len(m[0]) for m in M]), np.cumsum([0] + [len(m[1]) for m in M]); qa["faces"] = int(of[-1]); qa["checked"] = sum(b["ok"] for b in blds)
        np.savez(rt / "buildings.npz", v=np.concatenate([m[0] for m in M]), f=np.concatenate([m[1] + np.uint32(o) for m, o in zip(M, ov)]), vs=np.r_[0, np.concatenate([m[2] + o for m, o in zip(M, ov)])].astype("i8"),
                 fs=np.r_[0, np.concatenate([m[3] + o for m, o in zip(M, of)])].astype("i8"), box=(bb - [e0, n0, e0, n0]).astype("f4")); del M; (rt / "ground.npy").unlink(); say(f"mesh, {qa['faces']} faces")

        props = [{"i": i, "o": b["o"], "h": round(b["h"], 1), **({"n": b["name"]} if b["name"] else {}), **({"l": round(b["lv"])} if b["lv"] else {}), "s": b["src"], "k": b["kind"], **({"c": 1} if b["ok"] else {}), **({"thin": 1} if b["thin"] else {})} for i, b in enumerate(blds)]
        with open(rt / "footprints.jsonl", "w", encoding="utf-8") as fh:
            for p, g in zip(props, shapely.to_wkb(G, hex=True)): fh.write(json.dumps(p, ensure_ascii=False) + "\t" + g + "\n")
        src = sorted({p["s"] for p in props}); json.dump({"src": src, "h": [p["h"] for p in props], "s": [src.index(p["s"]) for p in props], "c": [p.get("c", 0) for p in props], "total": len(props), "checked": qa["checked"], "by_source": dict(collections.Counter(p["s"] for p in props))}, open(out / "buildings.json", "w"), separators=(",", ":"))
        ce = shapely.point_on_surface(G); xy = np.column_stack(to_ll(shapely.get_x(ce), shapely.get_y(ce))); names = {}
        for p, (x, y) in zip(props, xy.round(5).tolist()):
            if p.get("n"): names.setdefault((p["n"], round(x, 3), round(y, 3)), [p["n"], x, y])
        json.dump(list(names.values()), open(out / "names.json", "w", encoding="utf-8"), separators=(",", ":"), ensure_ascii=False); say("names and lists")

        area = shapely.area(G); shutil.rmtree(out / "tiles", ignore_errors=True); top = max(ZOOMS); qa["tiles"] = {}; corner = np.array([to_merc(x, y) for x in (e0, e1) for y in (n0, n1)])
        Z = [(z, np.flatnonzero((area >= m) | ((hs >= 60) & (z > 10))), tol) for z, (m, tol) in ZOOMS.items()]; TJ = []
        for z in ZOOMS:
            s = 2 * tiles.R / 2**z; TJ += [(rt, z, x, y, top, e0, n1, cell) for x in range(int((corner[:, 0].min() + tiles.R) // s), int((corner[:, 0].max() + tiles.R) // s) + 1) for y in range(int((tiles.R - corner[:, 1].max()) // s), int((tiles.R - corner[:, 1].min()) // s) + 1)]
        fo = collections.defaultdict(dict)
        for j, (k, b) in zip(TJ, ex.map(forest_tile, TJ)):
            if b: fo[j[1]][k] = b
        say("forest tiles")
        def jobs():
            """! @brief Work for building_tiles(): three tile columns at a time."""
            for z, L, tol in Z:
                w = 2 * tiles.R / 2**z; mx = np.column_stack([np.asarray(to_merc(bb[L, k], (bb[L, 1] + bb[L, 3]) / 2)[0]) for k in (0, 2)]); lo, hi = int((corner[:, 0].min() + tiles.R) // w), int((corner[:, 0].max() + tiles.R) // w)
                for x0 in range(lo, hi + 1, 3):
                    m = L[(mx[:, 1] > (x0 - .1) * w - tiles.R) & (mx[:, 0] < (x0 + 3.1) * w - tiles.R)]; yield out / "tiles", z, x0, x0 + 3, tol, 8192 if z == top else 4096, G[m], m, [props[i] for i in m], {k: v for k, v in fo[z].items() if x0 <= k[0] < x0 + 3}
        for z, q in ex.map(building_tiles, jobs()): t = qa["tiles"].setdefault(z, {"tiles": 0, "bytes": 0, "largest": 0}); t["tiles"] += q["tiles"]; t["bytes"] += q["bytes"]; t["largest"] = max(t["largest"], q["largest"])
        (rt / "band.npy").unlink(); say(f"tiles {qa['tiles']}")

    rnd = lambda g: json.loads(json.dumps(mapping(g)), parse_float=lambda s: round(float(s), 6))
    ed = json.load(open(ROOT / "data/raw/shared/ge2025_boundary.geojson", encoding="utf-8")); ll = shp_transform(to_ll, shapely.box(*BOX)); keep = []
    for f in ed["features"]:
        g = make_valid(shape(f["geometry"]))
        if g.intersects(ll):
            keep.append({"type": "Feature", "geometry": rnd(g.simplify(1e-5)), "properties": {"n": f["properties"]["ED_DESC_FU"]}})
    json.dump({"type": "FeatureCollection", "features": keep}, open(out / "boundary.geojson", "w"), separators=(",", ":"))

    # Sentinel basemaps as small images on the same grid (10 m native, 4096 pixels at most)
    from PIL import Image
    iw = min(W // 2, 4096); ih = round(iw * H / W); read = reader(raw, from_bounds(*BOX, iw, ih), ih, iw)
    rgb = np.stack([read("s2_rgb.tif", band=b) for b in (1, 2, 3)], -1)
    lo, hi = np.nanpercentile(rgb, [1, 98]); rgb = np.nan_to_num(np.clip((rgb - lo) / (hi - lo), 0, 1)) ** 0.75
    Image.fromarray((rgb * 255).astype("u1")).save(out / "sentinel2.jpg", quality=88)
    if (raw / "s1_vv.tif").exists():
        vv, vh = read("s1_vv.tif"), read("s1_vh.tif"); db = lambda x, a, b: np.clip((10 * np.log10(np.maximum(np.nan_to_num(x), 1e-5)) - a) / (b - a), 0, 1)
        sar = np.stack([db(vv, -18, 3), db(vh, -25, -5), db(vv / np.maximum(np.nan_to_num(vh), 1e-5), 2, 14)], -1)
        Image.fromarray((sar * 255).astype("u1")).save(out / "sentinel1.jpg", quality=88)

    corners = [to_ll(*p) for p in ((e0, n1), (e1, n1), (e1, n0), (e0, n0))]
    json.dump({"id": a.region, "title": reg["title"], "e0": e0, "n1": n1, "cell": cell, "w": W, "h": H, "corners": corners, "home": reg["home"], "tiles": {"minzoom": min(ZOOMS), "maxzoom": top}, "qa": qa},
              open(out / "meta.json", "w"), indent=1)
    print(json.dumps(qa, indent=1)); say("done")


if __name__ == "__main__":
    main()
