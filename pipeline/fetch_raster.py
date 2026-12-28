## @file fetch_raster.py
#  @brief Download terrain, canopy, land cover and Sentinel rasters for one region.
#
#  Also holds the grid and warp helpers that the other download scripts import. GLO-30 is fetched but not used by
#  build.py.

"""Window-read open cloud rasters for one region into data/raw/<region>/.

    uv run python pipeline/fetch_raster.py --region boonlay [--force]

All outputs are EPSG:3414 on grids sharing the padded region box's origin.
Existing files are skipped unless --force.
"""
import argparse
import json
import math
import tempfile
import time
import warnings
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import rasterio
import requests
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject, transform_bounds
from rasterio.windows import Window, from_bounds
from scipy.ndimage import binary_dilation

ROOT = Path(__file__).resolve().parent.parent
CRS = "EPSG:3414"
PAD = 300
ENV = dict(
    GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
    GDAL_HTTP_MERGE_CONSECUTIVE_RANGES="YES",
    GDAL_HTTP_MULTIRANGE="YES",
    GDAL_HTTP_MAX_RETRY="5",
    GDAL_HTTP_RETRY_DELAY="2",
    GDAL_HTTP_TIMEOUT="120",
)

GLO30 = "https://copernicus-dem-30m.s3.amazonaws.com/{n}/{n}.tif"
GEDTM = ("https://s3.opengeohub.org/global/edtm/"
         "gedtm_rf_m_30m_s_20060101_20151231_go_epsg.4326.3855_v20250611.tif")
WORLDCOVER = ("https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/"
              "ESA_WorldCover_10m_2021_v200_{t}_Map.tif")
CHM = "https://dataforgood-fb-data.s3.amazonaws.com/forests/v1/alsgedi_global_v6_float/"
S2_STAC = "https://earth-search.aws.element84.com/v1/search"
PC = "https://planetarycomputer.microsoft.com/api/"

S2_MONTHS = 24
S2_SCENES = 8
S1_PER_ORBIT = 6
S2_WANT, S2_MAX_DAYS = 5, 20  # large boxes: clear looks wanted per pixel, days at most
# SCL: no data, defective, cloud shadow, cloud medium/high, cirrus, snow (= cloud here)
SCL_BAD = [0, 1, 3, 8, 9, 10, 11]


class Grid:
    """! @brief North-up raster grid in SVY21 that covers a box."""
    def __init__(self, box, res):
        """! @brief Set up the grid from the south-west corner of the box, rounding its size up to whole cells.
        @param box (e0, n0, e1, n1) in SVY21 metres.
        @param res Cell size in metres."""
        e0, n0, e1, n1 = box
        self.res = res
        self.width = math.ceil((e1 - e0) / res)
        self.height = math.ceil((n1 - n0) / res)
        self.transform = from_origin(e0, n0 + self.height * res, res, res)
        self.bounds = (e0, n0, e0 + self.width * res, n0 + self.height * res)


BLOCK = 1024  # destination pixels: larger grids are warped block by block to bound memory


def blocks(grid, size=BLOCK):
    """! @brief (rows, cols, sub-grid) pieces that tile `grid` exactly.
    @param grid Grid to cut up.
    @param size Largest piece in cells.
    @return Generator of (row slice, column slice, Grid)."""
    for r in range(0, grid.height, size):
        for c in range(0, grid.width, size):
            h, w = min(size, grid.height - r), min(size, grid.width - c)
            x, y = grid.transform * (c, r)
            sub = Grid((x, y - h * grid.res, x + w * grid.res, y), grid.res)
            yield slice(r, r + h), slice(c, c + w), sub


def warp(url, grid, resampling, nodata=-9999.0, **kw):
    """! @brief Read only the source window under `grid`, warp it to float32 on `grid`.
    @param url Raster address.
    @param grid Target grid.
    @param resampling Rasterio resampling method.
    @param nodata Value where the source has nothing.
    @param kw Passed to warp_window().
    @return Float32 array."""
    if max(grid.width, grid.height) <= 2200:  # the pilot's size: one read
        return warp_window(url, grid, resampling, nodata, **kw)
    out = np.full((grid.height, grid.width), nodata, "float32")

    def one(part):
        """! @brief Warp one block, with up to four attempts."""
        rows, cols, sub = part
        for attempt in range(4):  # a long run must survive a dropped connection
            try:
                with rasterio.Env(**ENV):
                    out[rows, cols] = warp_window(url, sub, resampling, nodata, **kw)
                return
            except rasterio.errors.RasterioError:
                if attempt == 3:
                    raise
                time.sleep(10 * (attempt + 1))

    parts = list(blocks(grid))
    with ThreadPoolExecutor(4) as ex:
        for i, _ in enumerate(ex.map(one, parts), 1):
            if i % 10 == 0 or i == len(parts):
                print(f"  {url.split('?')[0].rsplit('/', 1)[-1]}: block {i}/{len(parts)}", flush=True)
    return out


def warp_window(url, grid, resampling, nodata=-9999.0, src_nodata=None, scale=1.0, band=1):
    """! @brief Warp one source window onto a grid in a single read.
    @param url Raster address.
    @param grid Target grid.
    @param resampling Rasterio resampling method.
    @param nodata Value where the source has nothing.
    @param src_nodata Overrides the source's own empty value.
    @param scale Factor applied to the source values.
    @param band Source band, from 1.
    @return Float32 array."""
    out = np.full((grid.height, grid.width), nodata, "float32")
    with rasterio.open(url) as src:
        w = from_bounds(*transform_bounds(CRS, src.crs, *grid.bounds, densify_pts=21),
                        transform=src.transform)
        col, row = math.floor(w.col_off) - 4, math.floor(w.row_off) - 4
        w = Window(col, row, math.ceil(w.col_off + w.width) + 4 - col,
                   math.ceil(w.row_off + w.height) + 4 - row)
        if not rasterio.windows.intersect(w, Window(0, 0, src.width, src.height)):
            return out
        w = w.intersection(Window(0, 0, src.width, src.height))
        data = src.read(band, window=w)
        snd = src.nodata if src_nodata is None else src_nodata
        data_f = data.astype("float32")
        if snd is not None:
            data_f[data == snd] = np.nan
        data_f *= scale
        reproject(data_f, out, src_transform=src.window_transform(w), src_crs=src.crs,
                  src_nodata=np.nan, dst_transform=grid.transform, dst_crs=CRS,
                  dst_nodata=nodata, resampling=resampling, init_dest_nodata=True)
    return out


def write(path, bands, grid, dtype, nodata, names=None):
    """! @brief Write a compressed GeoTIFF in EPSG:3414, through a temporary file.
    @param path Output file.
    @param bands One array, or a stack of bands.
    @param grid Grid of the arrays.
    @param dtype Type on disk.
    @param nodata Empty value.
    @param names Band descriptions."""
    bands = np.asarray(bands)
    if bands.ndim == 2:
        bands = bands[None]
    tmp = path.with_suffix(".tmp.tif")
    with rasterio.open(tmp, "w", driver="GTiff", width=grid.width, height=grid.height,
                       count=len(bands), dtype=dtype, crs=CRS, transform=grid.transform,
                       nodata=nodata, compress="deflate", tiled=True,
                       blockxsize=256, blockysize=256) as dst:
        dst.write(bands.astype(dtype))
        if names:
            dst.descriptions = tuple(names)
    tmp.replace(path)


def wgs_bbox(grid):
    """! @brief Bounds of a grid in degrees.
    @param grid Grid in SVY21.
    @return [west, south, east, north]."""
    return list(transform_bounds(CRS, "EPSG:4326", *grid.bounds, densify_pts=21))


def deg_tiles(bbox, step):
    """! @brief Names of the degree tiles that touch a box.
    @param bbox (west, south, east, north) in degrees.
    @param step Tile size in whole degrees.
    @return Generator of (latitude name, longitude name), for example ("N01", "E103")."""
    w, s, e, n = bbox
    for lat in range(math.floor(s / step) * step, math.floor(n / step) * step + 1, step):
        for lon in range(math.floor(w / step) * step, math.floor(e / step) * step + 1, step):
            yield (f"{'N' if lat >= 0 else 'S'}{abs(lat):02d}",
                   f"{'E' if lon >= 0 else 'W'}{abs(lon):03d}")


def mosaic(urls, grid, resampling, nodata=-9999.0, **kw):
    """! @brief Warp several rasters onto one grid; the first one with data wins.
    @param urls Raster addresses.
    @param grid Target grid.
    @param resampling Rasterio resampling method.
    @param nodata Value where no source has data.
    @param kw Passed to warp().
    @return Float32 array."""
    out = None
    for url in urls:
        a = warp(url, grid, resampling, nodata=nodata, **kw)
        out = a if out is None else np.where(out == nodata, a, out)
    return out


def fetch_glo30(d, box):
    """! @brief Copernicus GLO-30 surface model, 30 m (dem_glo30.tif). Not used by build.py.
    @param d Folder data/raw/REGION that receives the file.
    @param box Padded region box in SVY21 metres (e0, n0, e1, n1).
    @return Provenance record stored in the *_sources.json file."""
    g = Grid(box, 30)
    urls = [GLO30.format(n=f"Copernicus_DSM_COG_10_{a}_00_{o}_00_DEM")
            for a, o in deg_tiles(wgs_bbox(g), 1)]
    write(d / "dem_glo30.tif", mosaic(urls, g, Resampling.bilinear), g, "float32", -9999)
    return {"product": "Copernicus GLO-30 DSM (surface model)", "urls": urls,
            "resolution_m": 30, "vertical_datum": "EGM2008", "date": "TanDEM-X 2011-2015",
            "licence": "Copernicus DEM free licence; (c) DLR/Airbus, provided under COPERNICUS by EU and ESA",
            "nodata": -9999}


def fetch_gedtm(d, box):
    """! @brief GEDTM30 bare ground, 30 m (dtm_bare.tif). Source values are decimetres.
    @param d Folder data/raw/REGION that receives the file.
    @param box Padded region box in SVY21 metres (e0, n0, e1, n1).
    @return Provenance record stored in the *_sources.json file."""
    g = Grid(box, 30)
    a = warp(GEDTM, g, Resampling.bilinear, scale=0.1)
    write(d / "dtm_bare.tif", a, g, "float32", -9999)
    return {"product": "GEDTM30 v1.1 (OpenLandMap/OpenGeoHub), ML-estimated bare-earth DTM",
            "urls": [GEDTM], "resolution_m": 30, "vertical_datum": "EGM2008",
            "date": "nominal 2006-2015", "licence": "CC-BY 4.0", "nodata": -9999}


def s2_search(bbox):
    """! @brief All Sentinel-2 L2A scenes of the last S2_MONTHS months over a box.
    @param bbox [west, south, east, north] in degrees.
    @return List of STAC items."""
    start = date.today() - timedelta(days=round(S2_MONTHS * 30.44))
    body = {"collections": ["sentinel-2-l2a"], "bbox": bbox, "limit": 250,
            "datetime": f"{start}T00:00:00Z/{date.today()}T23:59:59Z"}
    url, items = S2_STAC, []
    while url:
        r = requests.post(url, json=body, timeout=60)
        r.raise_for_status()
        page = r.json()
        items += page["features"]
        nxt = next((l for l in page.get("links", []) if l["rel"] == "next"), None)
        url = nxt["href"] if nxt and page["features"] else None
        body = nxt.get("body", body) if nxt else body
    return items


def pick_days(days, big):
    """! @brief Days to composite, from {day: clear mask on a coarse grid}.

    A small box takes the clearest days. A large one is never clear all at once, so it takes the days that add most where a
    pixel still has fewer than S2_WANT clear looks.
    @param days Clear mask per day.
    @param big True for a box over 2200 cells of 10 m on a side.
    @return List of days."""
    order = sorted(days, key=lambda k: (-days[k].mean(), k))
    if not big:
        return order[:S2_SCENES]
    chosen, seen = [], np.zeros(next(iter(days.values())).shape, "int16")
    while len(chosen) < S2_MAX_DAYS:
        need = seen < S2_WANT
        rest = [k for k in order if k not in chosen and days[k].mean() > 0.2]
        if not rest or (len(chosen) >= S2_SCENES and need.mean() < 0.005):
            break
        best = max(rest, key=lambda k: (days[k][need].sum(), days[k].mean()))
        chosen.append(best)
        seen += days[best]
    return chosen


def fetch_s2(d, box):
    """! @brief Cloud-free Sentinel-2 median at 10 m (s2_rgb.tif, s2_red.tif, s2_nir.tif).
    @param d Folder data/raw/REGION that receives the file.
    @param box Padded region box in SVY21 metres (e0, n0, e1, n1).
    @return Provenance record stored in the *_sources.json file."""
    g = Grid(box, 10)
    big = max(g.width, g.height) > 2200
    coarse = Grid(box, 100) if big else g
    items = s2_search(wgs_bbox(g))

    def look(it):
        """! @brief Cloud mask of one scene, True where clear."""
        with rasterio.Env(**ENV):
            scl = warp(it["assets"]["scl"]["href"], coarse, Resampling.nearest, nodata=0)
        return it, ~np.isin(scl, SCL_BAD)

    days, by_day = {}, {}
    with ThreadPoolExecutor(8) as ex:
        for i, (it, clear) in enumerate(ex.map(look, sorted(items, key=lambda i: i["id"])), 1):
            day = it["properties"]["datetime"][:10]
            days[day] = days.get(day, False) | clear
            by_day.setdefault(day, []).append((float(clear.mean()), it))
            if i % 25 == 0:
                print(f"  s2 cloud masks {i}/{len(items)}", flush=True)
    chosen = pick_days(days, big)
    used = []  # (day, item, offset, cloud mask with fringes, fraction bad)
    for day in chosen:
        # a large box may need two tiles or two processing runs of one day; a small one only the best
        ranked = sorted(by_day[day], key=lambda r: (-r[0], r[1]["id"]))
        for frac, it in ranked[:4 if big else 1]:
            if frac == 0:
                continue
            with rasterio.Env(**ENV):
                scl = warp(it["assets"]["scl"]["href"], g, Resampling.nearest, nodata=0)
            bad = binary_dilation(np.isin(scl, SCL_BAD), iterations=3)  # cloud fringes
            # earth-search normally removes the +1000 DN baseline offset itself
            off = 0 if it["properties"].get("earthsearch:boa_offset_applied") else (
                -1000 if it["properties"].get("s2:processing_baseline", "0") >= "04.00" else 0)
            used.append((day, it, off, bad, 1 - frac))
            print("  s2", it["id"], f"{1 - frac:.0%} cloudy or empty", flush=True)

    med = np.zeros((4, g.height, g.width), "float32")
    clear = np.zeros((g.height, g.width), "int16")
    parts = list(blocks(g))
    for n, (rows, cols, sub) in enumerate(parts, 1):
        def load(u):
            """! @brief Four bands of one scene for one block, nan under cloud."""
            day, it, off, bad, _ = u
            hole = bad[rows, cols]
            out = np.full((4, sub.height, sub.width), np.nan, "float32")
            if not hole.all():
                with rasterio.Env(**ENV):
                    for k, b in enumerate(("red", "green", "blue", "nir")):
                        a = warp_window(it["assets"][b]["href"], sub, Resampling.bilinear,
                                        nodata=np.nan, src_nodata=0)
                        a = np.clip(a + off, 1, None)
                        a[hole] = np.nan
                        out[k] = a
            return day, out

        stack = {}
        with ThreadPoolExecutor(6) as ex:
            for day, a in ex.map(load, used):  # one look per day: fill its gaps item by item
                stack[day] = a if day not in stack else np.where(np.isnan(stack[day]), a, stack[day])
        stack = np.stack([stack[k] for k in sorted(stack)])
        clear[rows, cols] = np.isfinite(stack[:, 0]).sum(0)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            med[:, rows, cols] = np.nanmedian(stack, axis=0)
        print(f"  s2 composite block {n}/{len(parts)}", flush=True)
    med = np.nan_to_num(np.rint(med, out=med), copy=False, nan=0)
    write(d / "s2_rgb.tif", med[:3], g, "uint16", 0, ["B04 red", "B03 green", "B02 blue"])
    write(d / "s2_red.tif", med[0], g, "uint16", 0, ["B04 red"])
    write(d / "s2_nir.tif", med[3], g, "uint16", 0, ["B08 nir"])
    return {"product": "Sentinel-2 L2A, SCL-masked median", "stac": S2_STAC,
            "collection": "sentinel-2-l2a", "resolution_m": 10, "nodata": 0,
            "units": "surface reflectance x 10000",
            "scenes_searched": len(items), "months_searched": S2_MONTHS,
            "scenes": [{"id": it["id"], "datetime": it["properties"]["datetime"],
                        "bad_fraction_in_window": round(f, 4),
                        "urls": [it["assets"][b]["href"]
                                 for b in ("red", "green", "blue", "nir", "scl")]}
                       for _, it, _, _, f in used],
            "clear_obs_per_pixel": {"min": int(clear.min()), "median": float(np.median(clear)),
                                    "share_with_none": round(float((clear == 0).mean()), 6)},
            "licence": "Copernicus Sentinel data (free and open); contains modified "
                       f"Copernicus Sentinel data {date.today().year}"}


def fetch_s1(d, box):
    """! @brief Median of the newest full Sentinel-1 passes, six per orbit direction, 10 m (s1_vv.tif, s1_vh.tif).
    @param d Folder data/raw/REGION that receives the file.
    @param box Padded region box in SVY21 metres (e0, n0, e1, n1).
    @return Provenance record stored in the *_sources.json file."""
    g = Grid(box, 10)
    big = max(g.width, g.height) > 2200
    coarse = Grid(box, 100) if big else g
    bbox = wgs_bbox(g)
    token = requests.get(PC + "sas/v1/token/sentinel-1-rtc", timeout=60).json()["token"]
    w, s, e, n = bbox

    def mosaic_pass(items, pol, grid):
        """! @brief One polarisation of one satellite pass on a grid."""
        with rasterio.Env(**ENV):
            return mosaic([f"{it['assets'][pol]['href']}?{token}" for it in items], grid,
                          Resampling.bilinear, nodata=-32768.0)

    chosen = []  # one list of items per satellite pass: a large box can straddle two slices
    for orbit in ("ascending", "descending"):
        r = requests.post(PC + "stac/v1/search", timeout=60, json={
            "collections": ["sentinel-1-rtc"], "limit": 120 if big else 60,
            "intersects": {"type": "Polygon", "coordinates":
                           [[[w, s], [e, s], [e, n], [w, n], [w, s]]]},
            "query": {"sat:orbit_state": {"eq": orbit}},
            "sortby": [{"field": "datetime", "direction": "desc"}]})
        r.raise_for_status()
        passes = {}
        for it in r.json()["features"]:
            if {"vv", "vh"} <= it["assets"].keys():
                passes.setdefault((it["properties"]["datetime"][:10],
                                   it["properties"].get("sat:relative_orbit")), []).append(it)
        got = 0
        for items in passes.values():
            if got == S1_PER_ORBIT:
                break
            a = mosaic_pass(items, "vv", coarse)
            if (a != -32768).mean() < 0.99:  # partial swath
                continue
            chosen.append(items)
            got += 1
            print("  s1", *[it["id"] for it in items], flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        for pol in ("vv", "vh"):
            stack = np.memmap(Path(tmp) / pol, "float32", "w+",
                              shape=(len(chosen), g.height, g.width))
            for i, items in enumerate(chosen):
                a = mosaic_pass(items, pol, g)
                a[a == -32768] = np.nan
                stack[i] = a
                print(f"  s1 {pol} pass {i + 1}/{len(chosen)}", flush=True)
            med = np.empty((g.height, g.width), "float32")
            for r0 in range(0, g.height, 256):
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", RuntimeWarning)
                    med[r0:r0 + 256] = np.nanmedian(np.asarray(stack[:, r0:r0 + 256]), axis=0)
            med = np.where(np.isfinite(med), med, -32768)
            write(d / f"s1_{pol}.tif", med, g, "float32", -32768, [f"{pol.upper()} gamma0 linear power"])
            del stack
    return {"product": "Sentinel-1 RTC (Planetary Computer), temporal median",
            "stac": PC + "stac/v1", "collection": "sentinel-1-rtc", "resolution_m": 10,
            "units": "gamma0, linear power", "nodata": -32768,
            "access": "anonymous SAS token (not stored; hrefs need signing)",
            "passes": len(chosen),
            "scenes": [{"id": it["id"], "datetime": it["properties"]["datetime"],
                        "orbit": it["properties"].get("sat:orbit_state"),
                        "relative_orbit": it["properties"].get("sat:relative_orbit"),
                        "urls": [it["assets"][p]["href"] for p in ("vv", "vh")]}
                       for items in chosen for it in items],
            "licence": "CC-BY 4.0 (RTC product, Catalyst/Microsoft); Copernicus Sentinel data"}


def quadkeys(bbox, z=9):
    """! @brief Every zoom-z quadkey touching the (w, s, e, n) box, not only those under its corners.
    @param bbox (west, south, east, north) in degrees.
    @param z Zoom level.
    @return Sorted list of quadkeys."""
    w, s, e, n = bbox

    def xy(lon, lat):
        """! @brief Web Mercator tile column and row of a point."""
        y = math.sin(math.radians(lat))
        return (int((lon + 180) / 360 * 2**z),
                int((0.5 - math.log((1 + y) / (1 - y)) / (4 * math.pi)) * 2**z))

    (x0, y0), (x1, y1) = xy(w, n), xy(e, s)
    return sorted("".join(str(((x >> i) & 1) + 2 * ((y >> i) & 1)) for i in range(z - 1, -1, -1))
                  for x in range(x0, x1 + 1) for y in range(y0, y1 + 1))


def fetch_canopy(d, box):
    """! @brief Meta/WRI canopy height version 1, averaged to 5 m (canopy_height.tif).
    @param d Folder data/raw/REGION that receives the file.
    @param box Padded region box in SVY21 metres (e0, n0, e1, n1).
    @return Provenance record stored in the *_sources.json file."""
    g = Grid(box, 5)
    w, s, e, n = wgs_bbox(g)
    keys = quadkeys((w, s, e, n))
    urls = [f"{CHM}chm/{k}.tif" for k in keys]
    a = mosaic(urls, g, Resampling.average, src_nodata=255)
    write(d / "canopy_height.tif", a, g, "float32", -9999)
    dates = set()
    for k in keys:  # imagery acquisition dates under the window
        r = requests.get(f"{CHM}metadata/{k}.geojson", timeout=60)
        if r.ok:
            for f in r.json()["features"]:
                c = np.array(list(_coords(f["geometry"]["coordinates"])))
                lo, hi = c.min(0), c.max(0)
                if abs(lo[0]) > 180:  # metadata in web mercator
                    b = transform_bounds("EPSG:3857", "EPSG:4326", *lo, *hi)
                    lo, hi = b[:2], b[2:]
                if lo[0] < e and hi[0] > w and lo[1] < n and hi[1] > s:
                    dates.add(str(f["properties"].get("acq_date")))
    return {"product": "Meta/WRI Global Canopy Height (alsgedi_global_v6_float), "
                       "1.19 m averaged to 5 m", "urls": urls, "resolution_m": 5,
            "units": "metres", "nodata": -9999, "imagery_dates": sorted(dates),
            "licence": "CC-BY 4.0"}


def _coords(c):
    """! @brief Flatten nested GeoJSON coordinates to points.
    @param c Coordinates of any depth.
    @return Generator of [x, y]."""
    if isinstance(c[0], (int, float)):
        yield c[:2]
    else:
        for x in c:
            yield from _coords(x)


def fetch_worldcover(d, box):
    """! @brief ESA WorldCover 2021 classes, 10 m (worldcover.tif).
    @param d Folder data/raw/REGION that receives the file.
    @param box Padded region box in SVY21 metres (e0, n0, e1, n1).
    @return Provenance record stored in the *_sources.json file."""
    g = Grid(box, 10)
    urls = [WORLDCOVER.format(t=a + o) for a, o in deg_tiles(wgs_bbox(g), 3)]
    a = mosaic(urls, g, Resampling.nearest, nodata=0)
    write(d / "worldcover.tif", a, g, "uint8", 0)
    return {"product": "ESA WorldCover 2021 v200", "urls": urls, "resolution_m": 10,
            "date": "2021", "licence": "CC-BY 4.0, (c) ESA WorldCover project 2021",
            "nodata": 0}


LAYERS = {
    "dem_glo30": (["dem_glo30.tif"], fetch_glo30),
    "dtm_bare": (["dtm_bare.tif"], fetch_gedtm),
    "canopy_height": (["canopy_height.tif"], fetch_canopy),
    "worldcover": (["worldcover.tif"], fetch_worldcover),
    "sentinel2": (["s2_rgb.tif", "s2_nir.tif", "s2_red.tif"], fetch_s2),
    "sentinel1": (["s1_vv.tif", "s1_vh.tif"], fetch_s1),
}


def main():
    """! @brief Command line: fetch the raster layers and record where they came from."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--region", required=True)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--only", nargs="+", choices=LAYERS, help="just these layers")
    args = ap.parse_args()
    regions = json.loads((ROOT / "pipeline" / "regions.json").read_text(encoding="utf-8"))
    e0, n0, e1, n1 = regions[args.region]["svy21"]
    box = (e0 - PAD, n0 - PAD, e1 + PAD, n1 + PAD)
    out = ROOT / "data" / "raw" / args.region
    out.mkdir(parents=True, exist_ok=True)
    meta_path = out / "raster_sources.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    meta.update(crs=CRS, box_svy21_padded=list(box))
    layers = meta.setdefault("layers", {})
    failed = []
    with rasterio.Env(**ENV):
        for name, (files, fn) in LAYERS.items():
            if args.only and name not in args.only:
                continue
            if not args.force and name in layers and all((out / f).exists() for f in files):
                print("skip", name)
                continue
            print("fetch", name, flush=True)
            try:
                layers[name] = {"files": files, "fetched": str(date.today()), **fn(out, box)}
            except Exception as ex:  # keep going; report at the end
                failed.append(name)
                print(f"FAILED {name}: {type(ex).__name__}: {str(ex).split('?')[0]}")
                continue
            meta_path.write_text(json.dumps(meta, indent=1), encoding="utf-8")
    if failed:
        raise SystemExit(f"failed: {', '.join(failed)}")


if __name__ == "__main__":
    main()
