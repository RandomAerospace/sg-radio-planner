## @file fetch_vector.py
#  @brief Download OSM, HDB and electoral boundary data for one region.
#
#  osm_landuse.json is fetched but not used by any other script.

"""Download open vector data for a region. Idempotent: existing files are skipped unless --force.

    uv run python pipeline/fetch_vector.py --region boonlay
"""
import argparse
import io
import json
import math
import time
from pathlib import Path

import requests
from pyproj import Transformer

ROOT = Path(__file__).resolve().parent.parent
PAD_M = 300
HEADERS = {"User-Agent": "geodata-fetch/1.0"}
OVERPASS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
OSM_QUERIES = {
    "osm_buildings.json": ['way["building"]', 'relation["building"]',
                           'way["building:part"]', 'relation["building:part"]'],
    "osm_landuse.json": [f"{t}{f}" for t in ("way", "relation") for f in
                         ('["natural"~"^(wood|scrub|water)$"]', '["landuse"="forest"]',
                          '["leisure"="park"]')],
}
# data.gov.sg dataset ids (island-wide, stored in data/raw/shared/)
DATASETS = {
    "hdb_property.csv": "d_17f5382f26140b1fdae0ba2ef6239d2f",       # HDB Property Information
    "hdb_buildings.geojson": "d_16b157c52ed637edd6ba1232e026258d",  # HDB Existing Building
    "ge2025_boundary.geojson": "d_7ddf956dfc1c59080bf95bba1c58a5d2",  # Electoral Boundary 2025
}


def region_bbox(region):
    """! @brief (south, west, north, east) in WGS84 covering the padded SVY21 box.
    @param region Region id from regions.json.
    @return Four values in degrees."""
    regions = json.loads((ROOT / "pipeline" / "regions.json").read_text(encoding="utf-8"))
    e0, n0, e1, n1 = regions[region]["svy21"]
    to_wgs = Transformer.from_crs(3414, 4326, always_xy=True)
    w, s, e, n = to_wgs.transform_bounds(e0 - PAD_M, n0 - PAD_M, e1 + PAD_M, n1 + PAD_M)
    return s, w, n, e


def save(path, content):
    """! @brief Write bytes through a temporary file, so a broken run leaves no half file.
    @param path Output file under the project folder.
    @param content Bytes to write."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")  # never leave a half file that a rerun would skip
    tmp.write_bytes(content)
    tmp.replace(path)
    print(f"saved {path.relative_to(ROOT)} ({len(content):,} bytes)")


def overpass(selectors, bbox, allow_empty=False):
    """! @brief Ask Overpass for elements with geometry, trying each mirror twice.
    @param selectors Overpass selectors without the box.
    @param bbox (south, west, north, east) in degrees.
    @param allow_empty Accept an answer without elements.
    @return JSON as bytes."""
    box = ",".join(f"{v:.6f}" for v in bbox)
    query = f"[out:json][timeout:240];({''.join(f'{s}({box});' for s in selectors)});out body geom;"
    for attempt, url in enumerate(OVERPASS * 2):
        try:
            r = requests.post(url, data={"data": query}, headers=HEADERS, timeout=300)
            r.raise_for_status()
            data = r.json()
            # a server-side timeout comes back as HTTP 200 with partial data and a "remark"
            if "remark" in data or not (allow_empty or data.get("elements")):
                raise ValueError(data.get("remark", "no elements"))
            return r.content
        except (requests.RequestException, ValueError) as exc:
            print(f"overpass failed at {url}: {exc}")
            time.sleep(5 * (attempt + 1))
    raise RuntimeError("all Overpass mirrors failed")


TILE_DEG = 0.1  # about 11 km: a box wider than this (plus a half) is asked for in tiles


def overpass_tiled(selectors, bbox, cache, name, force=False):
    """! @brief overpass() for any box size.

    One polite request per tile, each cached in `cache`, merged without duplicates (by type and id). A tile the servers
    cannot answer is split in four.
    @param selectors Overpass selectors without the box.
    @param bbox (south, west, north, east) in degrees.
    @param cache Folder for the tiles.
    @param name Start of the tile file names.
    @param force Ask again for cached tiles.
    @return JSON as bytes."""
    s, w, n, e = bbox
    if max(n - s, e - w) <= 1.5 * TILE_DEG:
        return overpass(selectors, bbox)
    rows, cols = math.ceil((n - s) / TILE_DEG), math.ceil((e - w) / TILE_DEG)
    dy, dx = (n - s) / rows, (e - w) / cols

    def tile(box, key, depth=0):
        """! @brief Fetch one tile, or its four quarters, and return the cached files."""
        path = cache / f"{name}_{key}.json"
        if path.exists() and not force:
            return [path]
        try:
            save(path, overpass(selectors, box, allow_empty=True))
            time.sleep(5)  # be polite to a free service
            return [path]
        except RuntimeError:
            if depth == 2:
                raise
            a, b, c, d = box
            my, mx = (a + c) / 2, (b + d) / 2
            quads = [(a, b, my, mx), (a, mx, my, d), (my, b, c, mx), (my, mx, c, d)]
            return [p for i, q in enumerate(quads) for p in tile(q, f"{key}{i}", depth + 1)]

    paths = []
    for i in range(rows):
        for j in range(cols):
            print(f"{name}: tile {i * cols + j + 1}/{rows * cols}", flush=True)
            paths += tile((s + i * dy, w + j * dx, s + (i + 1) * dy, w + (j + 1) * dx), f"{i}-{j}")
    seen, out, head = set(), io.BytesIO(), None
    for p in paths:  # one tile in memory at a time
        data = json.loads(p.read_bytes())
        if head is None:
            head = {k: v for k, v in data.items() if k != "elements"}
            out.write(json.dumps(head)[:-1].encode() + b', "elements": [\n')
        for el in data["elements"]:
            key = (el["type"], el["id"])
            if key not in seen:
                out.write((b",\n" if seen else b"") +
                          json.dumps(el, ensure_ascii=False, separators=(",", ":")).encode())
                seen.add(key)
    if not seen:
        raise RuntimeError(f"no elements for {name}")
    out.write(b"\n]}\n")
    print(f"{name}: {len(seen):,} elements from {len(paths)} tiles")
    return out.getvalue()


def singapore_land(bbox):
    """! @brief Land of Singapore inside the box, from OSM.

    The faces that coastlines cut out of the box (OSM draws them with land on the left), clipped to the admin_level 2
    boundary.
    @param bbox (south, west, north, east) in degrees.
    @return GeoJSON as bytes."""
    from shapely import STRtree
    from shapely.geometry import LineString, Point, box, mapping
    from shapely.ops import polygonize, unary_union

    s, w, n, e = bbox
    wide = (s - 0.05, w - 0.05, n + 0.05, e + 0.05)
    coast = json.loads(overpass(['way["natural"="coastline"]'], wide))["elements"]
    q = '[out:json][timeout:240];rel["boundary"="administrative"]["admin_level"="2"]["ISO3166-1"="SG"];out geom;'
    for url in OVERPASS:
        try:
            r = requests.post(url, data={"data": q}, headers=HEADERS, timeout=300)
            r.raise_for_status()
            rel = r.json()["elements"][0]
            break
        except (requests.RequestException, ValueError, IndexError) as exc:
            print(f"overpass failed at {url}: {exc}")
            time.sleep(10)
    else:
        raise RuntimeError("no Singapore boundary")
    rings = [LineString([(p["lon"], p["lat"]) for p in m["geometry"]])
             for m in rel["members"] if m["type"] == "way" and m.get("role") != "inner"]
    country = unary_union(list(polygonize(unary_union(rings))))

    frame = box(w, s, e, n)
    lines = [LineString([(p["lon"], p["lat"]) for p in el["geometry"]])
             for el in coast if len(el.get("geometry", [])) > 1]
    faces = list(polygonize(unary_union([ln.intersection(frame) for ln in lines] + [frame.boundary])))
    tree, votes = STRtree(faces), [0] * len(faces)
    for ln in lines:
        c = list(ln.coords)
        for (x0, y0), (x1, y1) in zip(c, c[1:]):
            d = math.hypot(x1 - x0, y1 - y0)
            if not d:
                continue
            ox, oy = -(y1 - y0) / d * 2e-6, (x1 - x0) / d * 2e-6  # 0.2 m to the left
            for side in (1, -1):
                for i in tree.query(Point((x0 + x1) / 2 + side * ox, (y0 + y1) / 2 + side * oy), "intersects"):
                    votes[i] += side
    land = unary_union([f for f, v in zip(faces, votes) if v > 0]).intersection(country)
    if land.is_empty:
        raise RuntimeError("no land")
    return json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {
        "name": "Singapore land", "source": "OpenStreetMap coastline and admin_level 2 boundary",
        "licence": "ODbL 1.0, (c) OpenStreetMap contributors"}, "geometry": mapping(land)}]},
        separators=(",", ":")).encode()


def get_with_backoff(url, **kw):
    """! @brief GET that waits and tries again when the server answers 429.
    @param url Address.
    @param kw Passed to requests.get().
    @return Response."""
    for attempt in range(6):
        r = requests.get(url, headers=HEADERS, timeout=600, **kw)
        if r.status_code != 429:
            r.raise_for_status()
            return r
        wait = 15 * 2 ** attempt
        print(f"rate limited, waiting {wait}s")
        time.sleep(wait)
    raise RuntimeError(f"still rate limited: {url}")


def data_gov(dataset_id):
    """! @brief Download one data.gov.sg dataset.
    @param dataset_id Dataset id.
    @return File content as bytes."""
    api = f"https://api-open.data.gov.sg/v1/public/api/datasets/{dataset_id}/poll-download"
    for _ in range(10):
        reply = get_with_backoff(api).json()
        url = (reply.get("data") or {}).get("url")
        if url:
            return get_with_backoff(url).content
        print(f"download not ready: {reply.get('errorMsg') or reply.get('data')}")
        time.sleep(10)
    raise RuntimeError(f"no download url for {dataset_id}")


def main():
    """! @brief Command line: fetch the vector files of a region and the island-wide shared files."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--region", required=True)
    ap.add_argument("--force", action="store_true", help="re-download existing files")
    args = ap.parse_args()

    raw = ROOT / "data" / "raw"
    bbox = region_bbox(args.region)
    print("bbox S,W,N,E:", ",".join(f"{v:.5f}" for v in bbox))
    tiles = raw / args.region / "tiles"
    jobs = [(raw / args.region / name,
             lambda name=name, q=q: overpass_tiled(q, bbox, tiles, name[:-5], args.force))
            for name, q in OSM_QUERIES.items()]
    if args.region == "singapore":  # the box also holds part of Johor; build.py masks it with this
        jobs.append((raw / args.region / "singapore_land.geojson", lambda: singapore_land(bbox)))
    jobs += [(raw / "shared" / name, lambda i=i: data_gov(i)) for name, i in DATASETS.items()]

    failed = []
    for path, fetch in jobs:
        if path.exists() and not args.force:
            print(f"skip {path.relative_to(ROOT)} (exists)")
            continue
        try:
            save(path, fetch())
        except (requests.RequestException, RuntimeError, ValueError) as exc:
            print(f"FAILED {path.name}: {exc}")
            failed.append(path.name)
    if failed:
        raise SystemExit(f"failed: {', '.join(failed)}")


if __name__ == "__main__":
    main()
