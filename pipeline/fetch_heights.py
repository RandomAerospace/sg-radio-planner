## @file fetch_heights.py
#  @brief Download independent building height data for one region.
#
#  build.py reads the Google layer directly; Google, GlobalBuildingAtlas LoD1 (CC BY-NC 4.0, non-commercial)
#  and Overture are consumed by height_features.py and height_fusion.py for multi-source height fusion.

"""Fetch independent building-height datasets for one region into data/raw/<region>/.

    uv run python pipeline/fetch_heights.py --region boonlay [--force]

Anonymous access, window/bbox reads only. Existing files are skipped unless --force.
"""
import argparse
import json
from datetime import date

import numpy as np
import rasterio
import requests
from rasterio.enums import Resampling
from rasterio.warp import reproject, transform_bounds
from rasterio.windows import Window, from_bounds

from fetch_raster import CRS, ENV, PAD, ROOT, Grid, blocks, wgs_bbox, write
from fetch_vector import HEADERS

GOOGLE = "https://storage.googleapis.com/open-buildings-temporal-data/v1/"
GOOGLE_YEAR = 2023
# S2 level-1 cell "31" in UTM 48N covers Singapore
GOOGLE_MANIFEST = GOOGLE + f"manifests/31_EPSG_32648_{GOOGLE_YEAR}_06_30.json"
GBA = "https://data.source.coop/tge-labs/globalbuildingatlas-lod1/e100_n05_e105_n00.parquet"
STAC = "https://stac.overturemaps.org/catalog.json"


def fetch_google(d, box):
    """! @brief Google Open Buildings 2.5D of 2023, height and presence, averaged from 0.5 m to 4 m (h_google.tif, p_google.tif).
    @param d Folder data/raw/REGION that receives the file.
    @param box Padded region box in SVY21 metres (e0, n0, e1, n1).
    @return Provenance record stored in the *_sources.json file."""
    g = Grid(box, 4)
    m = requests.get(GOOGLE_MANIFEST, headers=HEADERS, timeout=120).json()
    bands = {"h_google.tif": "building_height", "p_google.tif": "building_presence"}
    out = {f: np.full((g.height, g.width), -9999, "float32") for f in bands}
    urls = []
    for s in m["tilesets"][0]["sources"]:
        a, dim = s["affineTransform"], s["dimensions"]
        x0, y1 = a["translateX"], a["translateY"]
        x1, y0 = x0 + a["scaleX"] * dim["width"], y1 + a["scaleY"] * dim["height"]
        b = transform_bounds(CRS, "EPSG:32648", *g.bounds, densify_pts=21)
        if x1 <= b[0] or x0 >= b[2] or y1 <= b[1] or y0 >= b[3]:
            continue
        url = m["uriPrefix"].replace("gs://", "https://storage.googleapis.com/") + s["uris"][0]
        with rasterio.open(url) as src:
            names = list(src.descriptions)
            for rows, cols, sub in blocks(g):  # block by block: the island is 6 billion source pixels
                b = transform_bounds(CRS, src.crs, *sub.bounds, densify_pts=21)
                w = from_bounds(*b, transform=src.transform)
                # offsets on multiples of 8, so neighbouring blocks average the same source pixels
                c0, r0 = (int(w.col_off) - 16) // 8 * 8, (int(w.row_off) - 16) // 8 * 8
                w = Window(c0, r0, (int(w.col_off + w.width) + 24 - c0) // 8 * 8,
                           (int(w.row_off + w.height) + 24 - r0) // 8 * 8)
                if not rasterio.windows.intersect(w, Window(0, 0, src.width, src.height)):
                    continue
                w = w.intersection(Window(0, 0, src.width, src.height))
                shape = (max(1, round(w.height / 8)), max(1, round(w.width / 8)))  # 0.5 m -> 4 m
                transform = src.window_transform(w) * rasterio.Affine.scale(
                    w.width / shape[1], w.height / shape[0])
                for f, name in bands.items():
                    data = src.read(names.index(name) + 1, window=w, out_shape=shape,
                                    resampling=Resampling.average)
                    data = np.where(data == src.nodata, np.nan, data)
                    part = np.full((sub.height, sub.width), -9999, "float32")
                    reproject(data, part, src_transform=transform, src_crs=src.crs,
                              src_nodata=np.nan, dst_transform=sub.transform, dst_crs=CRS,
                              dst_nodata=-9999, resampling=Resampling.bilinear,
                              init_dest_nodata=True)
                    out[f][rows, cols] = np.where(out[f][rows, cols] == -9999, part,
                                                  out[f][rows, cols])
                if cols.stop == g.width:
                    print(f"  google tile {s['uris'][0].rsplit('/', 1)[-1]}: "
                          f"rows {rows.stop}/{g.height}", flush=True)
        urls.append(url)
    for f, a in out.items():
        if not (a != -9999).any():
            raise RuntimeError(f"no Open Buildings data in window for {f}")
        write(d / f, a, g, "float32", -9999)
    return {"product": "Google Open Buildings 2.5D Temporal v1", "year": f"{GOOGLE_YEAR}-06-30",
            "manifest": GOOGLE_MANIFEST, "urls": urls, "resolution_m": 4, "nodata": -9999,
            "units": "h_google: metres; p_google: model building presence 0-1",
            "licence": "CC-BY 4.0 or ODbL 1.0"}


def duck():
    """! @brief DuckDB connection with the network and spatial extensions loaded.
    @return Open connection."""
    import duckdb
    c = duckdb.connect()
    c.execute("SET enable_progress_bar=false")
    c.execute("SET memory_limit='1500MB'")
    for ext in ("httpfs", "spatial"):
        c.execute(f"INSTALL {ext}; LOAD {ext}")
    c.execute("SET s3_region='us-west-2'")
    return c


def bbox_where(box):
    """! @brief SQL condition for features whose bounding box touches the region.
    @param box Padded region box in SVY21 metres.
    @return SQL text."""
    w, s, e, n = wgs_bbox(Grid(box, 1))
    return f"bbox.xmin<{e} AND bbox.xmax>{w} AND bbox.ymin<{n} AND bbox.ymax>{s}"


def write_geojson(path, result, keys, fix=lambda row: row):
    """! @brief Stream a DuckDB result (geometry last) to GeoJSON.
    @param path Output file.
    @param result Executed DuckDB query.
    @param keys Property names for the columns before the geometry.
    @param fix Function applied to each row first.
    @return The features' properties, without the id."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    props = []
    with tmp.open("w", encoding="utf-8", newline="") as f:
        f.write('{"type":"FeatureCollection","features":[')
        while rows := result.fetchmany(20000):
            for r in rows:
                r = fix(list(r))
                p = dict(zip(keys, r[:-1]))
                f.write(("," if props else "") + json.dumps(
                    {"type": "Feature", "properties": p, "geometry": json.loads(r[-1])},
                    separators=(",", ":")))
                props.append({k: v for k, v in p.items() if k != "id"})
            print(f"  {path.name}: {len(props):,} features", flush=True)
        f.write("]}")
    if not props:
        raise RuntimeError("no buildings in bbox")
    tmp.replace(path)
    print(f"saved {path.relative_to(ROOT)} ({path.stat().st_size:,} bytes)")
    return props


def fetch_gba(d, box):
    """! @brief GlobalBuildingAtlas LoD1 buildings (gba.geojson; CC BY-NC 4.0, non-commercial). Consumed by height_features.py and height_fusion.py.
    @param d Folder data/raw/REGION that receives the file.
    @param box Padded region box in SVY21 metres (e0, n0, e1, n1).
    @return Provenance record stored in the *_sources.json file."""
    keys = ["source", "id", "height", "var", "region"]
    result = duck().execute(f"SELECT {','.join(keys)}, ST_AsGeoJSON(geometry) "
                            f"FROM read_parquet('{GBA}') WHERE {bbox_where(box)}")
    props = write_geojson(d / "gba.geojson", result, keys)
    return {"product": "GlobalBuildingAtlas LoD1 (TUM 2025), Source Cooperative GeoParquet mirror",
            "urls": [GBA], "original": "https://mediatum.ub.tum.de/1782307",
            "features": len(props), "units": "height: model estimate, metres; var: its variance",
            "footprint_sources": count(p["source"] for p in props),
            "licence": "CC BY-NC 4.0 (LoD1); OSM/Microsoft footprints ODbL"}


def count(values):
    """! @brief How often each value occurs.
    @param values Iterable of values.
    @return Dict from text to count."""
    out = {}
    for v in values:
        out[str(v)] = out.get(str(v), 0) + 1
    return out


def height_origin(sources, prop):
    """! @brief Dataset that supplied one property: its own sources entry, else the feature's.
    @param sources Overture sources list.
    @param prop Property name, or an empty string for the feature.
    @return Dataset name or None."""
    by_prop = {(s.get("property") or "").strip("/").split("/")[-1]: s["dataset"] for s in sources}
    return by_prop.get(prop) or by_prop.get("")


def fetch_overture(d, box):
    """! @brief Overture Maps buildings of the latest release (overture.geojson). Consumed by height_features.py and height_fusion.py.
    @param d Folder data/raw/REGION that receives the file.
    @param box Padded region box in SVY21 metres (e0, n0, e1, n1).
    @return Provenance record stored in the *_sources.json file."""
    release = requests.get(STAC, headers=HEADERS, timeout=60).json()["latest"]
    url = f"s3://overturemaps-us-west-2/release/{release}/theme=buildings/type=building/*"
    keys = ["id", "height", "num_floors", "subtype", "class", "sources"]
    result = duck().execute(f"SELECT {','.join(keys)}, ST_AsGeoJSON(geometry) "
                            f"FROM read_parquet('{url}') WHERE {bbox_where(box)}")

    def origins(r):
        """! @brief Add the datasets behind height and floor count to a row."""
        src = r[5] or []
        r.insert(6, height_origin(src, "height") if r[1] is not None else None)
        r.insert(7, height_origin(src, "num_floors") if r[2] is not None else None)
        return r

    p = write_geojson(d / "overture.geojson", result,
                      keys + ["height_dataset", "floors_dataset"], origins)
    return {"product": "Overture Maps buildings", "release": release, "urls": [url],
            "features": len(p),
            "footprint_datasets": count(height_origin(x["sources"] or [], "") for x in p),
            "height_by_dataset": count(x["height_dataset"] for x in p if x["height"] is not None),
            "floors_by_dataset": count(x["floors_dataset"] for x in p
                                       if x["num_floors"] is not None),
            "note": "height_dataset == 'OpenStreetMap' means a copy of OSM, not independent",
            "licence": "ODbL (buildings theme); attribution: Overture Maps Foundation, OSM contributors"}


LAYERS = {
    "google_25d": (["h_google.tif", "p_google.tif"], fetch_google),
    "gba_lod1": (["gba.geojson"], fetch_gba),
    "overture": (["overture.geojson"], fetch_overture),
}


def main():
    """! @brief Command line: fetch the height layers and record where they came from."""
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
    meta_path = out / "height_sources.json"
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
                print(f"FAILED {name}: {type(ex).__name__}: {str(ex)[:300]}")
                continue
            meta_path.write_text(json.dumps(meta, indent=1), encoding="utf-8")
    if failed:
        raise SystemExit(f"failed: {', '.join(failed)}")


if __name__ == "__main__":
    main()
