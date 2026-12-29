## @file cv_harvest.py
#  @brief Harvest KartaView street-level panoramas and extract leak-free tilt-shift facade crops.
#
#  Queries or reuses data/cache/kartaview panoramas and writes 256x384 crops plus manifest.jsonl under data/heights/REGION/cv_crops/.

"""Island-wide KartaView harvester & leak-free 5-channel CV facade crop extractor.

Produces fixed-FOV zero-pitch tilt-shift street facade crops (256x384 JPEG) with ZERO
dependence on prior modelled building height h, and writes manifest.jsonl for cv_levels.py.

Usage:
  .venv/Scripts/python.exe pipeline/cv_harvest.py cache --region singapore
  .venv/Scripts/python.exe pipeline/cv_harvest.py swarm --region singapore --zones river_valley_orchard cbd_marina_bugis --budget 200
  .venv/Scripts/python.exe pipeline/cv_harvest.py swarm --region singapore --priority 1 --budget 180
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures as cf
import io
import json
import math
import pathlib
import random
import threading
import time
from typing import Any

import numpy as np
import requests
import shapely
from PIL import Image
from pyproj import Transformer
from shapely import STRtree
from shapely.geometry import Point
from shapely.ops import nearest_points

import build

ROOT = build.ROOT
CACHE = ROOT / "data/cache/kartaview"
CACHE.mkdir(parents=True, exist_ok=True)
Image.MAX_IMAGE_PIXELS = None

# Fixed zero-pitch tilt-shift camera parameters (100% independent of building height h)
CROP_W = 256
CROP_H = 384
HFOV_DEG = 48.0
ELEV_MIN_DEG = -6.0
ELEV_MAX_DEG = 46.0
CAM_H = 2.5  # KartaView roof-mounted camera height above road (m)
MIN_DIST = 16.0
MAX_DIST = 175.0
MIN_ANG_WIDTH = math.radians(3.5)

to_svy = Transformer.from_crs(4326, 3414, always_xy=True).transform
to_ll = Transformer.from_crs(3414, 4326, always_xy=True).transform

# Precompute tilt-shift pixel coordinate grids once
_U_MAX = math.tan(math.radians(HFOV_DEG * 0.5))
_V_TOP = math.tan(math.radians(ELEV_MAX_DEG))
_V_BOT = math.tan(math.radians(ELEV_MIN_DEG))
_U_1D = -_U_MAX + ((np.arange(CROP_W, dtype=np.float32) + 0.5) / CROP_W) * (2.0 * _U_MAX)
_V_1D = _V_TOP - ((np.arange(CROP_H, dtype=np.float32) + 0.5) / CROP_H) * (_V_TOP - _V_BOT)
_U_GRID, _V_GRID = np.meshgrid(_U_1D, _V_1D)
_DAZ_GRID = np.arctan(_U_GRID).astype(np.float32)
_EL_GRID = np.arctan2(_V_GRID, np.hypot(_U_GRID, 1.0)).astype(np.float32)


class Grids:
    """Memory-mapped DTM / building / canopy grids in decimetres."""

    def __init__(self, region: str) -> None:
        self.m = json.load(open(ROOT / "app/data" / region / "meta.json", encoding="utf-8"))
        rt = ROOT / "data/rt" / region
        self.dtm = np.load(rt / "dtm.npy", mmap_mode="r")
        self.bld = np.load(rt / "bld.npy", mmap_mode="r")
        self.can = np.load(rt / "can.npy", mmap_mode="r")
        self.bid = np.load(rt / "bid.npy", mmap_mode="r")
        self.e0 = float(self.m["e0"])
        self.n1 = float(self.m["n1"])
        self.cell = float(self.m["cell"])
        self.h = int(self.m["h"])
        self.w = int(self.m["w"])

    def rc(self, x: float, y: float) -> tuple[int, int]:
        r = int((self.n1 - y) / self.cell)
        c = int((x - self.e0) / self.cell)
        return min(max(r, 0), self.h - 1), min(max(c, 0), self.w - 1)

    def at(self, arr: np.ndarray, x: float, y: float) -> float:
        r, c = self.rc(x, y)
        return float(arr[r, c]) * 0.1


def valid_heading(ph: dict[str, Any]) -> float | None:
    h = ph.get("heading")
    if h is None:
        return None
    s = str(h).strip()
    if not s:
        return None
    try:
        val = float(s)
        return val if math.isfinite(val) else None
    except ValueError:
        return None


def load_all_cached_queries() -> dict[str, dict[str, Any]]:
    """Load every SPHERE panorama metadata record already in data/cache/kartaview/q_*.json."""
    photos: dict[str, dict[str, Any]] = {}
    for f in CACHE.glob("q_*.json"):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        for ph in data:
            if ph.get("projection") != "SPHERE":
                continue
            if valid_heading(ph) is None:
                continue
            pid = str(ph["id"])
            if pid not in photos and ph.get("imageProcUrl"):
                photos[pid] = ph
    return photos


def query_point(lat: float, lon: float, radius: int = 80, session: requests.Session | None = None) -> list[dict[str, Any]]:
    """Query KartaView API near (lat, lon) with disk cache."""
    f = CACHE / f"q_{lat:.4f}_{lon:.4f}{'' if radius >= 130 else f'_{radius}'}.json"
    if not f.exists():
        sess = session or requests
        for attempt in range(3):
            try:
                r = sess.get(
                    "https://api.kartaview.org/2.0/photo/",
                    params=dict(lat=lat, lng=lon, radius=radius, itemsPerPage=100),
                    timeout=30,
                )
                if r.status_code == 429:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                r.raise_for_status()
                d = (r.json().get("result") or {}).get("data") or []
                clean = [
                    {k: x.get(k) for k in ("id", "lat", "lng", "heading", "projection", "shotDate", "imageProcUrl")}
                    for x in d
                ]
                tmp = f.with_suffix(f".{threading.get_ident()}.tmp")
                tmp.write_text(json.dumps(clean), encoding="utf-8")
                tmp.replace(f)
                break
            except Exception:
                if attempt == 2:
                    return []
                time.sleep(0.8 * (attempt + 1))
    try:
        rows = json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return []
    return [x for x in rows if x.get("projection") == "SPHERE" and valid_heading(x) is not None and x.get("imageProcUrl")]


def download_pano(ph: dict[str, Any], session: requests.Session | None = None) -> pathlib.Path | None:
    """Download and cache a 6000x3000 panorama JPEG."""
    pid = str(ph["id"])
    f = CACHE / f"p_{pid}.jpg"
    if f.exists() and f.stat().st_size > 40_000:
        return f
    url = ph.get("imageProcUrl")
    if not url:
        return None
    sess = session or requests
    for attempt in range(3):
        try:
            r = sess.get(url, timeout=45)
            if r.status_code == 429:
                time.sleep(2.0 * (attempt + 1))
                continue
            if r.status_code >= 400:
                return None
            im = Image.open(io.BytesIO(r.content))
            im.draft("RGB", (6500, 3250))
            im = im.convert("RGB").resize((6000, 3000), Image.BILINEAR)
            tmp = f.with_suffix(f".{threading.get_ident()}.jpg")
            im.save(tmp, quality=88)
            tmp.replace(f)
            return f
        except Exception:
            if attempt == 2:
                return None
            time.sleep(1.0 * (attempt + 1))
    return None


def zenith_tilt_ok(pano: np.ndarray, max_p2p_deg: float = 12.0) -> bool:
    """Reject panoramas with broken dark frames or extreme camera pitch/roll tilt."""
    H, W = pano.shape[:2]
    # Sample 24 columns in the upper hemisphere to detect black zenith cap boundary
    cols = np.linspace(0, W - 1, 24, dtype=int)
    strip = pano[: H // 2, cols].mean(axis=2)  # (H/2, 24)
    # Reject nearly all-black frames (night / tunnel / corrupt)
    if float(pano[H // 3 : 2 * H // 3, ::20].mean()) < 22.0:
        return False
    cap_rows = []
    for j in range(strip.shape[1]):
        bright = np.flatnonzero(strip[:, j] > 18.0)
        if len(bright) == 0:
            return False
        cap_rows.append(int(bright[0]))
    p2p_deg = (max(cap_rows) - min(cap_rows)) * (180.0 / H)
    return p2p_deg <= max_p2p_deg


def extract_tilt_shift_crop(pano: np.ndarray, az_rad: float, heading_deg: float) -> Image.Image:
    """Vectorized zero-pitch tilt-shift crop (256x384) with exact floor-mod wrap-around."""
    H, W = pano.shape[:2]
    A = az_rad + _DAZ_GRID - math.radians(heading_deg)
    u_px = np.floor(((A / (2.0 * math.pi)) + 0.5) * W).astype(np.int32) % W
    v_px = np.clip(np.floor((0.5 - _EL_GRID / math.pi) * H).astype(np.int32), 0, H - 1)
    return Image.fromarray(pano[v_px, u_px])


def leak_free_ray_check(
    G: Grids,
    cam_x: float,
    cam_y: float,
    zc: float,
    qx: float,
    qy: float,
    dist: float,
    target_idx1: int,
) -> tuple[bool, int, float]:
    """Check foreground building and canopy occlusion along the camera-to-building ray.

    Rejects rays where any non-target foreground building exceeds 10° elevation
    (`max_bld_el > 10°`) or where canopy exceeding 12° elevation (`can_el > 12°`)
    covers more than 55% of ray samples. Completely independent of target building
    height h (zero leakage).

    Returns (is_clear, tree_hits_12deg, max_bld_el_rad).
    """
    n_steps = max(2, int((dist - 8.0) / 3.5))
    if n_steps <= 1:
        return True, 0, 0.0
    ts = np.linspace(4.5, dist - 4.5, n_steps)
    dx = (qx - cam_x) / dist
    dy = (qy - cam_y) / dist
    xs = cam_x + dx * ts
    ys = cam_y + dy * ts
    rs = np.clip(((G.n1 - ys) / G.cell).astype(np.int32), 0, G.h - 1)
    cs = np.clip(((xs - G.e0) / G.cell).astype(np.int32), 0, G.w - 1)

    bids = G.bid[rs, cs]
    other = bids != target_idx1
    dtms = G.dtm[rs, cs].astype(np.float32) * 0.1
    blds = np.where(other, G.bld[rs, cs].astype(np.float32) * 0.1, 0.0)
    cans = G.can[rs, cs].astype(np.float32) * 0.1

    # Maximum elevation angle subtended by any foreground building along the ray
    bld_el = np.where(blds > 0.5, np.arctan2(dtms + blds - zc, ts), -1.0)
    max_bld_el = float(bld_el.max()) if len(bld_el) else -1.0
    # If another building blocks sight above 10° elevation (or stands right in front), reject
    if max_bld_el > math.radians(10.0):
        return False, 0, max_bld_el

    # Count canopy hits blocking sight at fixed 12° elevation (moderate foliage filter)
    can_el = np.where(cans > 1.0, np.arctan2(dtms + cans - zc, ts), -1.0)
    tree_hits = int((can_el > math.radians(12.0)).sum())
    tree_frac = tree_hits / float(len(ts))
    if tree_frac > 0.55:
        return False, tree_hits, max_bld_el
    return True, tree_hits, max_bld_el


def building_azimuth_span(g: Any, cam_x: float, cam_y: float, az_center: float) -> tuple[float, float]:
    """Exact wrapped azimuth span [az_lo, az_hi] relative to az_center using full exterior ring."""
    poly = max(getattr(g, "geoms", [g]), key=lambda p: p.area)
    coords = np.asarray(poly.exterior.coords[:-1], dtype=np.float64)
    ang = np.arctan2(coords[:, 0] - cam_x, coords[:, 1] - cam_y) - az_center
    ang = (ang + math.pi) % (2.0 * math.pi) - math.pi
    return float(ang.min()), float(ang.max())


def crop_quality_ok(im: Image.Image, az_lo: float, az_hi: float) -> tuple[bool, float]:
    """Quick free RGB check on the target column strip: reject solid foliage wall, dark/blurry crops."""
    arr = np.asarray(im, dtype=np.float32)
    # Focus on target azimuth columns inside middle-lower facade band
    fx = (CROP_W * 0.5) / _U_MAX
    c0 = max(0, int(CROP_W * 0.5 + fx * math.tan(max(az_lo, -0.42))))
    c1 = min(CROP_W, int(CROP_W * 0.5 + fx * math.tan(min(az_hi, 0.42))) + 1)
    if c1 - c0 < 14:
        mid = CROP_W // 2
        c0, c1 = mid - 24, mid + 24
    # Rows 90..350 cover roughly 0°..35° elevation (below KartaView's ~42° zenith cap)
    patch = arr[90:350, c0:c1]
    lum = patch.mean(axis=2)
    # Reject if >60% of patch is pitch black (zenith/car mask) or overexposed white
    dark_frac = float((lum < 18.0).mean())
    if dark_frac > 0.55:
        return False, 0.0
    green = 2.0 * patch[..., 1] - patch[..., 0] - patch[..., 2]
    green_frac = float((green > 18.0).mean())
    sharp = float(np.abs(np.diff(lum, axis=1)).mean())
    if green_frac > 0.62 or sharp < 2.0:
        return False, 0.0
    score = (1.0 - green_frac) * min(sharp / 10.0, 1.5) * (1.0 - dark_frac)
    return True, float(score)


def load_buildings(region: str) -> tuple[list[dict[str, Any]], list[Any], STRtree]:
    """Load non-thin buildings (>25 m2) with precomputed centroids & footprints."""
    props_list: list[dict[str, Any]] = []
    geoms_list: list[Any] = []
    for idx1, (p, g) in enumerate(build.built(region), start=1):
        if p.get("thin"):
            continue
        area = float(g.area)
        if area < 25.0:
            continue
        c = g.centroid
        p_rec = {
            "idx1": idx1,
            "id": str(p["o"]),
            "src": str(p["s"]),
            "kind": str(p.get("k") or ""),
            "area": round(area, 1),
            "e": round(float(c.x), 1),
            "n": round(float(c.y), 1),
            "gt_levels": float(p["l"]) if p.get("l") is not None and p["s"] in ("hdb", "osm_levels") else None,
            "gt_height": float(p["h"]) if p["s"] in ("hdb", "osm_levels", "osm_height") else None,
            "model_h": float(p["h"]),
        }
        props_list.append(p_rec)
        geoms_list.append(g)
    tree = STRtree(geoms_list)
    return props_list, geoms_list, tree


def load_existing_manifest(manifest_path: pathlib.Path) -> tuple[set[tuple[str, str]], dict[str, list[float]]]:
    """Track already-extracted (building_id, photo_id) pairs and per-building view distances."""
    seen_pairs: set[tuple[str, str]] = set()
    bld_dists: dict[str, list[float]] = collections.defaultdict(list)
    if not manifest_path.exists():
        return seen_pairs, bld_dists
    with manifest_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            bid, pid = str(rec["id"]), str(rec["photo"])
            seen_pairs.add((bid, pid))
            bld_dists[bid].append(float(rec["dist"]))
    return seen_pairs, bld_dists


def dist_band(d: float) -> int:
    if d < 55.0:
        return 0
    if d < 110.0:
        return 1
    return 2


def plan_views_for_panos(
    pano_list: list[dict[str, Any]],
    props: list[dict[str, Any]],
    geoms: list[Any],
    tree: STRtree,
    G: Grids,
    seen_pairs: set[tuple[str, str]],
    bld_dists: dict[str, list[float]],
    max_views_per_bld: int = 3,
    min_az_sep_deg: float = 15.0,
) -> dict[str, list[dict[str, Any]]]:
    """For a set of panoramas, pick up to max_views_per_bld distance/azimuth-diverse leak-free views per building.

    Returns mapping photo_id -> list of crop job dicts so each 6000x3000 panorama is opened ONCE.
    """
    # Collect candidate views per building
    cand_by_bld: dict[int, list[dict[str, Any]]] = collections.defaultdict(list)
    pano_xy: dict[str, tuple[float, float, float]] = {}

    for ph in pano_list:
        pid = str(ph["id"])
        hdg = valid_heading(ph)
        if hdg is None:
            continue
        cx, cy = to_svy(float(ph["lng"]), float(ph["lat"]))
        if not (G.e0 <= cx < G.e0 + G.w * G.cell and G.n1 - G.h * G.cell < cy <= G.n1):
            continue
        zc = G.at(G.dtm, cx, cy) + CAM_H
        pano_xy[pid] = (cx, cy, zc)
        cam_pt = Point(cx, cy)
        hit_idxs = tree.query(cam_pt.buffer(MAX_DIST), predicate="intersects")
        for bi in hit_idxs:
            p = props[bi]
            bid = p["id"]
            if (bid, pid) in seen_pairs:
                continue
            if len(bld_dists.get(bid, ())) >= max_views_per_bld:
                continue
            g = geoms[bi]
            q_pt = nearest_points(g, cam_pt)[0]
            dist = cam_pt.distance(q_pt)
            if not (MIN_DIST <= dist <= MAX_DIST):
                continue
            az_center = math.atan2(q_pt.x - cx, q_pt.y - cy)
            az_lo, az_hi = building_azimuth_span(g, cx, cy, az_center)
            span = az_hi - az_lo
            if span < MIN_ANG_WIDTH:
                continue
            # Ensure target building is reasonably centered inside [-24°, +24°]
            az_mid = 0.5 * (az_lo + az_hi)
            az_aim = az_center + az_mid
            az_lo_c = az_lo - az_mid
            az_hi_c = az_hi - az_mid
            if az_hi_c - az_lo_c > math.radians(44.0):
                # Very wide building at close range: aim at nearest wall point instead
                az_aim = az_center
                az_lo_c = max(az_lo, -math.radians(23.5))
                az_hi_c = min(az_hi, math.radians(23.5))

            ok, tree_hits, _ = leak_free_ray_check(G, cx, cy, zc, q_pt.x, q_pt.y, dist, p["idx1"])
            if not ok:
                continue
            zq = G.at(G.dtm, q_pt.x, q_pt.y)
            # Pure geometric score (ZERO dependence on prior h): fewer trees, comfortable mid distance, clear angular span
            # Prefer distance near ~60m for balanced facade + roofline visibility
            score = tree_hits * 2.5 + abs(dist - 62.0) / 35.0 - min(span, 0.5) * 2.0
            cand_by_bld[bi].append(
                {
                    "bi": bi,
                    "photo": pid,
                    "ph": ph,
                    "hdg": hdg,
                    "cx": cx,
                    "cy": cy,
                    "zc": zc,
                    "zq": zq,
                    "dist": dist,
                    "az_aim": az_aim,
                    "az_lo": az_lo_c,
                    "az_hi": az_hi_c,
                    "cam_az_from_bld": math.degrees(math.atan2(cx - p["e"], cy - p["n"])),
                    "band": dist_band(dist),
                    "tree_hits": tree_hits,
                    "score": score,
                }
            )

    # Select up to remaining views per building with distance-band and azimuth diversity
    jobs_by_photo: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for bi, cands in cand_by_bld.items():
        bid = props[bi]["id"]
        existing_d = bld_dists.get(bid, [])
        need = max_views_per_bld - len(existing_d)
        if need <= 0:
            continue
        used_bands = {dist_band(d) for d in existing_d}
        chosen: list[dict[str, Any]] = []
        cands.sort(key=lambda c: c["score"])

        # First pass: try to fill distinct distance bands (near / mid / far)
        for c in cands:
            if len(chosen) >= need:
                break
            if c["band"] in used_bands:
                continue
            if any(abs((c["cam_az_from_bld"] - o["cam_az_from_bld"] + 180) % 360 - 180) < min_az_sep_deg for o in chosen):
                continue
            chosen.append(c)
            used_bands.add(c["band"])

        # Second pass: fill remaining slots with azimuth-diverse clear views
        for c in cands:
            if len(chosen) >= need:
                break
            if c in chosen:
                continue
            if any(abs((c["cam_az_from_bld"] - o["cam_az_from_bld"] + 180) % 360 - 180) < min_az_sep_deg for o in chosen):
                continue
            chosen.append(c)

        for c in chosen:
            jobs_by_photo[c["photo"]].append(c)

    return jobs_by_photo


def process_panos_to_crops(
    jobs_by_photo: dict[str, list[dict[str, Any]]],
    props: list[dict[str, Any]],
    crops_dir: pathlib.Path,
    manifest_path: pathlib.Path,
    download_missing: bool = False,
    workers: int = 8,
) -> tuple[int, int]:
    """Open each panorama once, extract all assigned crops, filter bad RGB crops, append to manifest."""
    crops_dir.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()
    written = 0
    panos_used = 0

    def run_one(item: tuple[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
        pid, jobs = item
        pfile = CACHE / f"p_{pid}.jpg"
        if not pfile.exists():
            if not download_missing:
                return []
            pfile = download_pano(jobs[0]["ph"])
            if pfile is None:
                return []
        try:
            with Image.open(pfile) as im_p:
                pano = np.asarray(im_p.convert("RGB"))
        except Exception:
            return []
        if not zenith_tilt_ok(pano):
            return []

        out_rows: list[dict[str, Any]] = []
        for j in jobs:
            p = props[j["bi"]]
            crop_name = f"{p['id']}_{pid}.jpg"
            crop_path = crops_dir / crop_name
            crop_im = extract_tilt_shift_crop(pano, j["az_aim"], j["hdg"])
            ok, qscore = crop_quality_ok(crop_im, j["az_lo"], j["az_hi"])
            if not ok:
                continue
            crop_im.save(crop_path, quality=90)
            out_rows.append(
                {
                    "crop": crop_name,
                    "id": p["id"],
                    "photo": pid,
                    "dist": round(j["dist"], 2),
                    "zq": round(j["zq"], 2),
                    "zc": round(j["zc"], 2),
                    "az_lo": round(j["az_lo"], 4),
                    "az_hi": round(j["az_hi"], 4),
                    "e": p["e"],
                    "n": p["n"],
                    "src": p["src"],
                    "kind": p["kind"],
                    "area": p["area"],
                    "gt_levels": p["gt_levels"],
                    "gt_height": p["gt_height"],
                    "hfov_deg": HFOV_DEG,
                    "elev_min_deg": ELEV_MIN_DEG,
                    "elev_max_deg": ELEV_MAX_DEG,
                    "projection": "tilt_shift",
                    "trees_ray": j["tree_hits"],
                    "rgb_q": round(qscore, 3),
                }
            )
        return out_rows

    items = list(jobs_by_photo.items())
    t0 = time.time()
    with manifest_path.open("a", encoding="utf-8") as mf:
        with cf.ThreadPoolExecutor(workers) as ex:
            for k, rows in enumerate(ex.map(run_one, items), start=1):
                if rows:
                    panos_used += 1
                    with lock:
                        for r in rows:
                            mf.write(json.dumps(r, separators=(",", ":")) + "\n")
                        written += len(rows)
                if k % 200 == 0 or k == len(items):
                    mf.flush()
                    print(
                        f"  [{time.time() - t0:5.1f}s] panos {k}/{len(items)} | usable {panos_used} | crops +{written}",
                        flush=True,
                    )
    return panos_used, written


def select_best_panos_greedy(
    cand_photos: list[dict[str, Any]],
    props: list[dict[str, Any]],
    geoms: list[Any],
    tree: STRtree,
    G: Grids,
    bld_dists: dict[str, list[float]],
    budget: int,
    max_views_per_bld: int = 3,
) -> list[dict[str, Any]]:
    """Greedy set-cover selection of highest-value panoramas to download for a zone."""
    # Precompute which buildings each candidate panorama is near (fast spatial buffer)
    pano_hits: list[tuple[dict[str, Any], list[int]]] = []
    for ph in cand_photos:
        cx, cy = to_svy(float(ph["lng"]), float(ph["lat"]))
        if not (G.e0 <= cx < G.e0 + G.w * G.cell and G.n1 - G.h * G.cell < cy <= G.n1):
            continue
        idxs = list(tree.query(Point(cx, cy).buffer(130.0), predicate="intersects"))
        if idxs:
            pano_hits.append((ph, idxs))

    # Weight buildings: prioritize rare tall GT (>=19F), low-rise GT (1-4F), and big/mid/small unmapped!
    def bld_weight(bi: int) -> float:
        p = props[bi]
        lv = p["gt_levels"]
        if lv is not None:
            if lv >= 26:
                return 8.0
            if lv >= 19:
                return 4.5
            if lv <= 4:
                return 2.5
            return 1.5
        if p["src"] in ("guess", "satellite"):
            if p["area"] >= 1200:
                return 4.0
            if p["area"] >= 400:
                return 2.8
            return 1.8
        return 1.0

    cov_count = {bi: len(bld_dists.get(props[bi]["id"], ())) for bi in range(len(props))}
    selected: list[dict[str, Any]] = []
    used_idx: set[int] = set()
    used_xy: list[tuple[float, float]] = []

    for _ in range(min(budget, len(pano_hits))):
        best_i = -1
        best_gain = 0.0
        for i, (ph, hits) in enumerate(pano_hits):
            if i in used_idx:
                continue
            cx, cy = to_svy(float(ph["lng"]), float(ph["lat"]))
            # Encourage spatial spacing >= 28 m between newly downloaded panos
            if any((cx - ux) ** 2 + (cy - uy) ** 2 < 28.0 ** 2 for ux, uy in used_xy):
                continue
            gain = 0.0
            for bi in hits:
                c = cov_count[bi]
                if c < max_views_per_bld:
                    # First view is worth most, 2nd & 3rd diminishing
                    gain += bld_weight(bi) / (1.0 + c)
            # Bonus if already cached on disk (zero download cost)
            if (CACHE / f"p_{ph['id']}.jpg").exists():
                gain *= 1.5
            if gain > best_gain:
                best_gain = gain
                best_i = i
        if best_i < 0 or best_gain < 2.0:
            break
        used_idx.add(best_i)
        ph, hits = pano_hits[best_i]
        selected.append(ph)
        cx, cy = to_svy(float(ph["lng"]), float(ph["lat"]))
        used_xy.append((cx, cy))
        for bi in hits:
            cov_count[bi] += 1
    return selected


def swarm_zone(
    zone: dict[str, Any],
    props: list[dict[str, Any]],
    geoms: list[Any],
    tree: STRtree,
    G: Grids,
    crops_dir: pathlib.Path,
    manifest_path: pathlib.Path,
    seen_pairs: set[tuple[str, str]],
    bld_dists: dict[str, list[float]],
    step_m: float = 160.0,
    budget: int = 160,
    max_views: int = 3,
    workers: int = 8,
) -> tuple[int, int]:
    """Query KartaView lattice over a zone box, select highest-value panos, download & crop."""
    x0, y0, x1, y1 = zone.get("svy21_box") or zone["svy21"]
    zid = zone.get("id") or zone["name"]
    pts = [
        to_ll(float(x), float(y))[::-1]
        for x in np.arange(x0 + step_m * 0.5, x1, step_m)
        for y in np.arange(y0 + step_m * 0.5, y1, step_m)
    ]
    print(f"\n[zone {zid}] box={[x0, y0, x1, y1]} grid_pts={len(pts)} budget={budget}", flush=True)
    t0 = time.time()
    sess = requests.Session()
    found: dict[str, dict[str, Any]] = {}
    with cf.ThreadPoolExecutor(workers) as ex:
        for res in ex.map(lambda q: query_point(q[0], q[1], radius=110, session=sess), pts):
            for ph in res:
                found[str(ph["id"])] = ph
    print(f"  queried {len(pts)} pts in {time.time() - t0:.1f}s -> {len(found)} unique SPHERE panos", flush=True)
    if not found:
        return 0, 0

    chosen_panos = select_best_panos_greedy(
        list(found.values()), props, geoms, tree, G, bld_dists, budget=budget, max_views_per_bld=max_views
    )
    print(f"  greedy set-cover picked {len(chosen_panos)} panos", flush=True)

    jobs_by_photo = plan_views_for_panos(
        chosen_panos, props, geoms, tree, G, seen_pairs, bld_dists, max_views_per_bld=max_views
    )
    total_jobs = sum(len(v) for v in jobs_by_photo.values())
    print(f"  planned {total_jobs} leak-free views across {len(jobs_by_photo)} panos", flush=True)
    if not jobs_by_photo:
        return 0, 0

    panos_used, written = process_panos_to_crops(
        jobs_by_photo, props, crops_dir, manifest_path, download_missing=True, workers=workers
    )
    # Refresh seen tracking in memory
    for pid, jobs in jobs_by_photo.items():
        for j in jobs:
            bid = props[j["bi"]]["id"]
            if (crops_dir / f"{bid}_{pid}.jpg").exists():
                seen_pairs.add((bid, pid))
                bld_dists[bid].append(j["dist"])
    return panos_used, written


def summarize_manifest(manifest_path: pathlib.Path) -> None:
    if not manifest_path.exists():
        print("Manifest empty.")
        return
    blds: dict[str, dict[str, Any]] = {}
    n_crops = 0
    with manifest_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            r = json.loads(line)
            n_crops += 1
            blds.setdefault(r["id"], r)
    by_src = collections.Counter(b["src"] for b in blds.values())
    buckets = collections.Counter()
    for b in blds.values():
        lv = b.get("gt_levels")
        if lv is None:
            continue
        if lv <= 2:
            buckets["1-2"] += 1
        elif lv <= 4:
            buckets["3-4"] += 1
        elif lv <= 8:
            buckets["5-8"] += 1
        elif lv <= 12:
            buckets["9-12"] += 1
        elif lv <= 18:
            buckets["13-18"] += 1
        elif lv <= 25:
            buckets["19-25"] += 1
        elif lv <= 40:
            buckets["26-40"] += 1
        else:
            buckets["41+"] += 1
    print(f"\n=== Manifest Summary ({manifest_path.name}) ===")
    print(f"Total crops: {n_crops:,} | Unique buildings: {len(blds):,}")
    print(f"By source: {dict(by_src)}")
    print(f"GT floor buckets: {dict(sorted(buckets.items()))}")


def default_plan(region, override):
    if override:
        return pathlib.Path(override)
    if region == "singapore":
        return ROOT / "pipeline/swarm_plan.json"
    return ROOT / "data/heights" / region / "swarm_plan.json"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_cache = sub.add_parser("cache", help="Extract crops from already-cached panoramas (zero API calls)")
    p_cache.add_argument("--region", default="singapore")
    p_cache.add_argument("--max-views", type=int, default=3)
    p_cache.add_argument("--workers", type=int, default=8)
    p_cache.add_argument("--include-cached-queries", type=int, default=0, help="Also greedily download up to N undownloaded panos already in q_*.json")

    p_swarm = sub.add_parser("swarm", help="Mass-swarm KartaView API across swarm_plan.json zones")
    p_swarm.add_argument("--region", default="singapore")
    p_swarm.add_argument("--plan", default="")
    p_swarm.add_argument("--zones", nargs="*", default=None)
    p_swarm.add_argument("--priority", type=int, default=0, help="Run all zones with priority <= this value (0 = all)")
    p_swarm.add_argument("--step", type=float, default=160.0)
    p_swarm.add_argument("--budget", type=int, default=150, help="Max new panos per zone")
    p_swarm.add_argument("--max-views", type=int, default=3)
    p_swarm.add_argument("--workers", type=int, default=8)

    p_sc = sub.add_parser("swarm-cached", help="Download & crop best panos per zone using already-indexed q_*.json")
    p_sc.add_argument("--region", default="singapore")
    p_sc.add_argument("--plan", default="")
    p_sc.add_argument("--zones", nargs="*", default=None)
    p_sc.add_argument("--priority", type=int, default=0)
    p_sc.add_argument("--budget-p1", type=int, default=160)
    p_sc.add_argument("--budget-p2", type=int, default=120)
    p_sc.add_argument("--budget-p3", type=int, default=90)
    p_sc.add_argument("--max-views", type=int, default=3)
    p_sc.add_argument("--workers", type=int, default=12)

    p_sum = sub.add_parser("summary", help="Print manifest statistics")
    p_sum.add_argument("--region", default="singapore")

    args = ap.parse_args()
    crops_dir = ROOT / "data/heights" / args.region / "cv_crops"
    manifest_path = crops_dir / "manifest.jsonl"

    if args.cmd == "summary":
        summarize_manifest(manifest_path)
        return

    t0 = time.time()
    print(f"Loading {args.region} grids & buildings...", flush=True)
    G = Grids(args.region)
    props, geoms, tree = load_buildings(args.region)
    seen_pairs, bld_dists = load_existing_manifest(manifest_path)
    print(
        f"Loaded {len(props):,} non-thin buildings in {time.time() - t0:.1f}s | existing crops: {len(seen_pairs):,} ({len(bld_dists):,} blds)",
        flush=True,
    )

    if args.cmd == "cache":
        all_q = load_all_cached_queries()
        cached_panos = [ph for pid, ph in all_q.items() if (CACHE / f"p_{pid}.jpg").exists()]
        print(f"Found {len(cached_panos):,} locally cached panoramas (of {len(all_q):,} indexed in q_*.json)", flush=True)
        jobs = plan_views_for_panos(
            cached_panos, props, geoms, tree, G, seen_pairs, bld_dists, max_views_per_bld=args.max_views
        )
        print(f"Planned {sum(len(v) for v in jobs.values()):,} crops across {len(jobs):,} cached panos", flush=True)
        process_panos_to_crops(jobs, props, crops_dir, manifest_path, download_missing=False, workers=args.workers)

        if args.include_cached_queries > 0:
            seen_pairs, bld_dists = load_existing_manifest(manifest_path)
            undl = [ph for pid, ph in all_q.items() if not (CACHE / f"p_{pid}.jpg").exists()]
            picked = select_best_panos_greedy(
                undl, props, geoms, tree, G, bld_dists, budget=args.include_cached_queries, max_views_per_bld=args.max_views
            )
            print(f"Greedy picked {len(picked)} undownloaded q_*.json panos", flush=True)
            jobs2 = plan_views_for_panos(
                picked, props, geoms, tree, G, seen_pairs, bld_dists, max_views_per_bld=args.max_views
            )
            process_panos_to_crops(jobs2, props, crops_dir, manifest_path, download_missing=True, workers=args.workers)
        summarize_manifest(manifest_path)

    elif args.cmd == "swarm":
        plan_path = default_plan(args.region, args.plan)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        zones = plan.get("zones", plan) if isinstance(plan, dict) else plan
        if args.zones:
            wanted = set(args.zones)
            zones = [z for z in zones if z.get("id") in wanted or z.get("name") in wanted]
        elif args.priority > 0:
            zones = [z for z in zones if int(z.get("priority", 99)) <= args.priority]
        zones.sort(key=lambda z: (int(z.get("priority", 99)), z.get("id") or z.get("name", "")))
        print(f"Swarming {len(zones)} zones: {[z.get('id') or z.get('name') for z in zones]}", flush=True)
        for z in zones:
            swarm_zone(
                z,
                props,
                geoms,
                tree,
                G,
                crops_dir,
                manifest_path,
                seen_pairs,
                bld_dists,
                step_m=args.step,
                budget=args.budget,
                max_views=args.max_views,
                workers=args.workers,
            )
        summarize_manifest(manifest_path)

    elif args.cmd == "swarm-cached":
        plan_path = default_plan(args.region, args.plan)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        zones = plan.get("zones", plan) if isinstance(plan, dict) else plan
        if args.zones:
            wanted = set(args.zones)
            zones = [z for z in zones if z.get("id") in wanted or z.get("name") in wanted]
        elif args.priority > 0:
            zones = [z for z in zones if int(z.get("priority", 99)) <= args.priority]
        zones.sort(key=lambda z: (int(z.get("priority", 99)), z.get("id") or z.get("name", "")))

        all_q = load_all_cached_queries()
        print(f"Loaded {len(all_q):,} indexed SPHERE panos from q_*.json; projecting coords...", flush=True)
        q_xy: list[tuple[float, float, dict[str, Any]]] = []
        for ph in all_q.values():
            try:
                cx, cy = to_svy(float(ph["lng"]), float(ph["lat"]))
                q_xy.append((cx, cy, ph))
            except Exception:
                continue

        budgets = {1: args.budget_p1, 2: args.budget_p2, 3: args.budget_p3}
        for z in zones:
            zid = z.get("id") or z["name"]
            x0, y0, x1, y1 = z.get("svy21_box") or z["svy21"]
            pri = int(z.get("priority", 3))
            bgt = budgets.get(pri, args.budget_p3)
            cands = [ph for cx, cy, ph in q_xy if (x0 - 150 <= cx <= x1 + 150 and y0 - 150 <= cy <= y1 + 150)]
            print(f"\n[zone P{pri} {zid}] indexed={len(cands)} budget={bgt}", flush=True)
            if not cands:
                continue
            chosen = select_best_panos_greedy(
                cands, props, geoms, tree, G, bld_dists, budget=bgt, max_views_per_bld=args.max_views
            )
            jobs = plan_views_for_panos(
                chosen, props, geoms, tree, G, seen_pairs, bld_dists, max_views_per_bld=args.max_views
            )
            print(f"  picked {len(chosen)} panos -> planned {sum(len(v) for v in jobs.values())} views across {len(jobs)} panos", flush=True)
            if not jobs:
                continue
            process_panos_to_crops(
                jobs, props, crops_dir, manifest_path, download_missing=True, workers=args.workers
            )
            for pid, jlist in jobs.items():
                for j in jlist:
                    bid = props[j["bi"]]["id"]
                    if (crops_dir / f"{bid}_{pid}.jpg").exists():
                        seen_pairs.add((bid, pid))
                        bld_dists[bid].append(j["dist"])
        summarize_manifest(manifest_path)


if __name__ == "__main__":
    main()
