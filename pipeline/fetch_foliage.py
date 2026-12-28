## @file fetch_foliage.py
#  @brief Download the vegetation layers of one region.
#
#  Not every layer is used by build.py: palsar_hv, treecover2000 and the NParks polygons are fetched only. See
#  docs/base-map.md.

"""Fetch extra vegetation layers for one region into data/raw/<region>/ (no logins).

    uv run python pipeline/fetch_foliage.py --region boonlay [--force]

Island-wide vector files go to data/raw/shared/. Provenance: foliage_sources.json.
Rasters are EPSG:3414 on the same padded grid as fetch_raster.py. Existing outputs are
skipped unless --force. Each layer is tried twice.
"""
import argparse
import csv
import io
import json
import time
import zipfile
from datetime import date

import numpy as np
import rasterio
import requests
from pyproj import Transformer
from rasterio.warp import Resampling, reproject

from fetch_raster import (CRS, ENV, PAD, PC, ROOT, Grid, _coords, blocks, mosaic, quadkeys,
                          wgs_bbox, write)
from fetch_vector import HEADERS, data_gov, overpass_tiled, region_bbox, save

SHARED = ROOT / "data" / "raw" / "shared"
TREES_ZIP = "https://codeload.github.com/cheeaun/sgtreesdata/zip/refs/heads/main"
FIGSHARE = "https://ndownloader.figshare.com/files/17280035"  # figure1.tif, article 8267510
CHM2 = "https://dataforgood-fb-data.s3.amazonaws.com/forests/v2/global/dinov3_global_chm_v2_ml3/"
GFC_VER = "GFC-2025-v1.13"
GFC = f"https://storage.googleapis.com/earthenginepartners-hansen/{GFC_VER}/Hansen_{GFC_VER}_{{}}_10N_100E.tif"
TREE_COLS = ["id", "lon", "lat", "x_svy21", "y_svy21", "type", "species", "common_name",
             "height_band_m", "girth_band_m", "age"]
GAW_CLASSES = {
    1: "Buildings", 2: "Impervious surfaces", 3: "Non-vegetated pervious surfaces",
    4: "Vegetation, limited human management, with tree canopy",
    5: "Vegetation, limited human management, without tree canopy",
    6: "Vegetation, human-managed, with tree canopy",
    7: "Vegetation, human-managed, without tree canopy",
    8: "Freshwater swamp forest", 9: "Freshwater marsh", 10: "Mangrove",
    11: "Water courses", 12: "Water bodies", 13: "Marine"}
IO_CLASSES = {0: "No data", 1: "Water", 2: "Trees", 4: "Flooded vegetation", 5: "Crops",
              7: "Built area", 8: "Bare ground", 9: "Snow/ice", 10: "Clouds", 11: "Rangeland"}


def trees(d, box):
    """! @brief Recorded street and park trees (trees.csv). The source states no licence, so the released map leaves them out.
    @param d Folder data/raw/REGION that receives the file.
    @param box Padded region box in SVY21 metres (e0, n0, e1, n1).
    @return Provenance record stored in the *_sources.json file."""
    island = SHARED / "trees_sg.csv"
    if not island.exists():
        r = requests.get(TREES_ZIP, headers=HEADERS, timeout=600)
        r.raise_for_status()
        z = zipfile.ZipFile(io.BytesIO(r.content))
        rows = {}
        for name in z.namelist():
            if "/data/grid/grid-" in name:  # grid.json is the cell index, not trees
                for f in json.loads(z.read(name))["features"]:
                    p, (lon, lat) = f["properties"], f["geometry"]["coordinates"][:2]
                    rows[f["id"]] = [f["id"], lon, lat, 0, 0, p.get("Type"), p.get("SPSC_NM"),
                                     p.get("COMMON_NM"), p.get("HEIGHT"), p.get("Girth"),
                                     p.get("AGE")]
        rows = list(rows.values())
        x, y = Transformer.from_crs(4326, 3414, always_xy=True).transform(
            [r[1] for r in rows], [r[2] for r in rows])
        for row, a, b in zip(rows, x, y):
            row[3], row[4] = round(a, 2), round(b, 2)
        write_csv(island, rows)
    with island.open(encoding="utf-8", newline="") as f:
        all_rows = list(csv.reader(f))[1:]
    e0, n0, e1, n1 = box
    rows = [r for r in all_rows if e0 <= float(r[3]) <= e1 and n0 <= float(r[4]) <= n1]
    write_csv(d / "trees.csv", rows)
    return {"product": "NParks trees.sg inventory, scraped by cheeaun/sgtreesdata",
            "urls": [TREES_ZIP], "date": "snapshot 2021-10-22 (repository archive timestamp)",
            "licence": "Repository states no licence; underlying data (c) NParks. "
                       "Check terms before redistribution.",
            "island_file": "shared/trees_sg.csv", "island_count": len(all_rows),
            "region_count": len(rows),
            "coverage": "managed street and park trees only; not forests or private land"}


def write_csv(path, rows):
    """! @brief Write tree rows with the TREE_COLS header, through a temporary file.
    @param path Output file.
    @param rows Rows in the order of TREE_COLS."""
    tmp = path.with_name(path.name + ".part")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(TREE_COLS)
        w.writerows(rows)
    tmp.replace(path)


def download(url, path):
    """! @brief Resumable download of a large file: a rerun carries on from the .part file.
    @param url Address of the file.
    @param path Output file."""
    part = path.with_name(path.name + ".part")
    part.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(8):
        have = part.stat().st_size if part.exists() else 0
        try:
            with requests.get(url, headers={**HEADERS, "Range": f"bytes={have}-"},
                              stream=True, timeout=120) as r:
                r.raise_for_status()
                if r.status_code != 206:
                    have = 0
                total = have + int(r.headers["Content-Length"])
                with part.open("ab" if have else "wb") as f:
                    for n, chunk in enumerate(r.iter_content(1 << 20), 1):
                        f.write(chunk)
                        if n % 50 == 0:
                            print(f"  {path.name}: {f.tell() >> 20} of {total >> 20} MB", flush=True)
            if part.stat().st_size == total:
                part.replace(path)
                return
        except requests.RequestException as exc:
            print(f"  {path.name}: {type(exc).__name__}, retrying")
            time.sleep(10)
    raise RuntimeError(f"download failed: {path.name}")


def sg_landcover(d, box):
    """! @brief Singapore ecosystem map of 2019, the most common class in each 5 m cell (sg_landcover.tif).
    @param d Folder data/raw/REGION that receives the file.
    @param box Padded region box in SVY21 metres (e0, n0, e1, n1).
    @return Provenance record stored in the *_sources.json file."""
    g = Grid(box, 5)
    out = np.zeros((g.height, g.width), "uint8")
    source, local = "/vsicurl/" + FIGSHARE, d / "tiles" / "figure1.tif"
    if max(g.width, g.height) > 2200:  # a large box reads most of the 0.57 GB file: fetch it once
        if not local.exists():
            download(FIGSHARE, local)
        source = local
    with rasterio.Env(**ENV, GDAL_CACHEMAX=512), rasterio.open(source) as src:
        # GDAL reads only the source blocks under each destination block
        for i, (rows, cols, sub) in enumerate(parts := list(blocks(g, 2048)), 1):
            a = np.zeros((sub.height, sub.width), "uint8")
            reproject(rasterio.band(src, 1), a, dst_transform=sub.transform, dst_crs=CRS,
                      dst_nodata=0, resampling=Resampling.mode, warp_mem_limit=512,
                      num_threads=4)
            out[rows, cols] = a
            print(f"  sg_landcover block {i}/{len(parts)}", flush=True)
    write(d / "sg_landcover.tif", out, g, "uint8", 0)
    return {"product": "Gaw, Yee & Richards 2019, High-resolution map of Singapore's "
                       "terrestrial ecosystems (doi:10.3390/data4030116)",
            "urls": [FIGSHARE, "https://figshare.com/articles/8267510"],
            "resolution_m": "0.3 source, mode-resampled to 5", "nodata": 0,
            "date": "published 2019; WorldView/QuickBird imagery (see paper)",
            "licence": "CC-BY 4.0 (stated in the data descriptor)",
            "classes": GAW_CLASSES, "tree_cover_classes": [4, 6, 8, 10]}


def chm_v2(d, box):
    """! @brief Meta/WRI canopy height version 2, averaged to 5 m (chm_v2.tif).
    @param d Folder data/raw/REGION that receives the file.
    @param box Padded region box in SVY21 metres (e0, n0, e1, n1).
    @return Provenance record stored in the *_sources.json file."""
    g = Grid(box, 5)
    w, s, e, n = wgs_bbox(g)
    keys = quadkeys((w, s, e, n), 10)
    urls = [f"{CHM2}chm/{k}.tif" for k in keys]
    with rasterio.Env(**ENV):
        a = mosaic(urls, g, Resampling.average, src_nodata=255)
    write(d / "chm_v2.tif", a, g, "float32", -9999)
    dates = set()
    for k in keys:
        r = requests.get(f"{CHM2}metadata/{k}.geojson", headers=HEADERS, timeout=300)
        r.raise_for_status()
        for f in r.json()["features"]:
            c = np.array(list(_coords(f["geometry"]["coordinates"])))
            lo, hi = c.min(0), c.max(0)
            if lo[0] < e and hi[0] > w and lo[1] < n and hi[1] > s:
                dates.add(str(f["properties"].get("acq_date")))
    return {"product": "Meta/WRI CHM v2 (dinov3_global_chm_v2_ml3), ~1.19 m averaged to 5 m",
            "urls": urls, "resolution_m": 5, "units": "metres", "nodata": -9999,
            "imagery_dates": sorted(dates),
            "licence": "CC-BY 4.0 (AWS Open Data registry entry for dataforgood-fb-forests)"}


def forest(d, box):
    """! @brief Hansen forest loss year and tree cover in 2000, 30 m (forest_loss.tif, treecover2000.tif).
    @param d Folder data/raw/REGION that receives the file.
    @param box Padded region box in SVY21 metres (e0, n0, e1, n1).
    @return Provenance record stored in the *_sources.json file."""
    g = Grid(box, 30)
    urls = [GFC.format(v) for v in ("lossyear", "treecover2000")]
    with rasterio.Env(**ENV):
        loss, cover = (mosaic([u], g, Resampling.nearest, nodata=255) for u in urls)
    write(d / "forest_loss.tif", loss, g, "uint8", 255)
    write(d / "treecover2000.tif", cover, g, "uint8", 255)
    return {"product": f"Hansen/UMD Global Forest Change {GFC_VER}", "urls": urls,
            "resolution_m": 30, "nodata": 255, "licence": "CC-BY 4.0",
            "forest_loss_values": "0 = no loss; 1-25 = year of loss 2001-2025",
            "treecover2000_values": "0-100 percent canopy closure in 2000"}


def pc_latest(collection, box, asset):
    """! @brief Newest items of a Planetary Computer collection over the box.
    @param collection Collection id.
    @param box Padded region box in SVY21 metres.
    @param asset Asset name to read.
    @return (year, plain addresses, signed addresses)."""
    r = requests.post(PC + "stac/v1/search", headers=HEADERS, timeout=60, json={
        "collections": [collection], "bbox": wgs_bbox(Grid(box, 10)), "limit": 100})
    r.raise_for_status()
    items = r.json()["features"]
    year = max(i["properties"]["start_datetime"][:4] for i in items)
    items = [i for i in items if i["properties"]["start_datetime"][:4] == year]
    r = requests.get(f"{PC}sas/v1/token/{collection}", headers=HEADERS, timeout=60)
    r.raise_for_status()
    token = r.json()["token"]
    hrefs = [i["assets"][asset]["href"] for i in items]
    return int(year), hrefs, [f"{h}?{token}" for h in hrefs]


def lulc(d, box):
    """! @brief Newest Impact Observatory land cover map, 10 m (lulc_io.tif).
    @param d Folder data/raw/REGION that receives the file.
    @param box Padded region box in SVY21 metres (e0, n0, e1, n1).
    @return Provenance record stored in the *_sources.json file."""
    g = Grid(box, 10)
    year, hrefs, signed = pc_latest("io-lulc-annual-v02", box, "data")
    with rasterio.Env(**ENV):
        a = mosaic(signed, g, Resampling.nearest, nodata=0)
    write(d / "lulc_io.tif", a, g, "uint8", 0)
    return {"product": "Impact Observatory 10 m annual LULC v02 (Planetary Computer)",
            "urls": hrefs, "access": "anonymous SAS", "resolution_m": 10, "year": year,
            "nodata": 0, "licence": "CC-BY 4.0", "classes": IO_CLASSES,
            "tree_cover_classes": [2], "note": "class 4 flooded vegetation includes some mangrove"}


def palsar(d, box):
    """! @brief Newest PALSAR-2 HV radar mosaic, 25 m (palsar_hv.tif). Not used by build.py.
    @param d Folder data/raw/REGION that receives the file.
    @param box Padded region box in SVY21 metres (e0, n0, e1, n1).
    @return Provenance record stored in the *_sources.json file."""
    g = Grid(box, 25)
    year, hrefs, signed = pc_latest("alos-palsar-mosaic", box, "HV")
    with rasterio.Env(**ENV):
        a = mosaic(signed, g, Resampling.nearest, nodata=0)
    write(d / "palsar_hv.tif", a, g, "uint16", 0)
    return {"product": "JAXA ALOS PALSAR-2 25 m annual mosaic, HV (Planetary Computer)",
            "urls": hrefs, "access": "anonymous SAS", "resolution_m": 25, "year": year,
            "nodata": 0, "units": "DN; gamma0 dB = 10*log10(DN^2) - 83.0",
            "licence": "JAXA global mosaic terms (free use with attribution; (c) JAXA)"}


def osm(d, box):
    """! @brief Single trees, tree rows, forests and orchards from OSM (osm_trees.json). build.py uses only the first two.
    @param d Folder data/raw/REGION that receives the file.
    @param box Padded region box in SVY21 metres (e0, n0, e1, n1).
    @return Provenance record stored in the *_sources.json file."""
    selectors = ['node["natural"="tree"]', 'way["natural"="tree_row"]',
                 'way["landuse"~"^(forest|orchard)$"]', 'relation["landuse"~"^(forest|orchard)$"]']
    save(d / "osm_trees.json",
         overpass_tiled(selectors, region_bbox(d.name), d / "tiles", "osm_trees"))
    els = json.loads((d / "osm_trees.json").read_text(encoding="utf-8"))["elements"]
    counts = {}
    for el in els:
        t = el.get("tags", {})
        k = t.get("natural") if t.get("natural") in ("tree", "tree_row") else t.get("landuse")
        counts[k] = counts.get(k, 0) + 1
    return {"product": "OpenStreetMap via Overpass", "licence": "ODbL 1.0, (c) OpenStreetMap contributors",
            "selectors": selectors, "counts": counts}


def nparks(d, box):
    """! @brief NParks park and nature way shapes. Not used by build.py.
    @param d Folder data/raw/REGION that receives the file.
    @param box Padded region box in SVY21 metres (e0, n0, e1, n1).
    @return Provenance record stored in the *_sources.json file."""
    ids = {"nparks_parks_reserves.geojson": "d_77d7ec97be83d44f61b85454f844382f",
           "nparks_nature_ways.geojson": "d_af948e3f29cd12bc8b0caea19ae68286"}
    for name, i in ids.items():
        if not (SHARED / name).exists():
            save(SHARED / name, data_gov(i))
    return {"product": "NParks Parks and Nature Reserves (polygons); Nature Ways (lines), data.gov.sg",
            "dataset_ids": ids, "licence": "Singapore Open Data Licence",
            "note": "administrative extents, not measured canopy"}


LAYERS = {  # name: (outputs relative to the region dir, fetcher)
    "trees": (["trees.csv", "../shared/trees_sg.csv"], trees),
    "sg_landcover": (["sg_landcover.tif"], sg_landcover),
    "chm_v2": (["chm_v2.tif"], chm_v2),
    "forest": (["forest_loss.tif", "treecover2000.tif"], forest),
    "lulc_io": (["lulc_io.tif"], lulc),
    "palsar_hv": (["palsar_hv.tif"], palsar),
    "osm_trees": (["osm_trees.json"], osm),
    "nparks": (["../shared/nparks_parks_reserves.geojson",
                "../shared/nparks_nature_ways.geojson"], nparks),
}


def main():
    """! @brief Command line: fetch the layers, trying each one twice, and record where they came from."""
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
    SHARED.mkdir(parents=True, exist_ok=True)
    meta_path = out / "foliage_sources.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    meta.update(crs=CRS, box_svy21_padded=list(box))
    layers = meta.setdefault("layers", {})
    failed = []
    for name, (files, fn) in LAYERS.items():
        if args.only and name not in args.only:
            continue
        if name == "trees" and not args.only:  # no licence stated: only on request, and not for redistribution
            print("skip trees (no licence stated; add with --only trees for private use)")
            continue
        if not args.force and name in layers and all((out / f).exists() for f in files):
            print("skip", name)
            continue
        print("fetch", name, flush=True)
        for attempt in (1, 2):
            try:
                layers[name] = {"files": files, "fetched": str(date.today()), **fn(out, box)}
                meta_path.write_text(json.dumps(meta, indent=1), encoding="utf-8")
                break
            except Exception as ex:  # keep going; report at the end
                print(f"attempt {attempt} {name}: {type(ex).__name__}: {str(ex).split('?')[0][:300]}")
        else:
            failed.append(name)
    if failed:
        raise SystemExit(f"failed: {', '.join(failed)}")


if __name__ == "__main__":
    main()
