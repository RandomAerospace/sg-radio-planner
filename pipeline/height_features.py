## @file height_features.py
#  @brief Extract multi-source geospatial building height features and audit raw height datasets.
#
#  Reads data/rt/REGION/footprints.jsonl and raw height/elevation layers, writes data/heights/REGION/features.npz and features_meta.json.

"""Extract multi-source geospatial height features and audit raw height datasets.

Usage:
    .venv\\Scripts\\python.exe pipeline/height_features.py --region singapore
    .venv\\Scripts\\python.exe pipeline/height_features.py --region boonlay

Reads:
    data/rt/<region>/footprints.jsonl
    data/raw/<region>/gba.geojson
    data/raw/<region>/overture.geojson
    data/raw/<region>/h_google.tif, p_google.tif
    data/raw/<region>/dem_glo30.tif, dtm_bare.tif
    data/raw/<region>/osm_landuse.json

Writes:
    data/heights/<region>/features.npz
    data/heights/<region>/features_meta.json
"""
from __future__ import annotations

import argparse
import collections
import gc
import json
import math
import pathlib
import re
import time
from typing import Any, Callable

import numpy as np
import rasterio
import shapely
from pyproj import Transformer
from rasterio.features import rasterize
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject
from rasterio.windows import Window
from scipy.ndimage import map_coordinates, maximum_filter, uniform_filter
from scipy.spatial import cKDTree
from shapely import STRtree, make_valid
from shapely.geometry import Polygon, shape
from shapely.ops import polygonize, unary_union

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Mirror build.py priors so height_features.py stays standalone and consistent.
STOREY: dict[str, float] = {
    "industrial": 5.0,
    "warehouse": 5.0,
    "commercial": 4.0,
    "retail": 4.0,
    "office": 4.0,
    "school": 3.6,
    "university": 3.8,
    "hospital": 4.2,
    "parking": 3.0,
}
DEFAULT_STOREY = 3.2

DEFAULT_H: dict[str, float] = {
    "industrial": 14.0,
    "warehouse": 14.0,
    "commercial": 12.0,
    "retail": 10.0,
    "house": 9.0,
    "terrace": 9.0,
    "detached": 9.0,
    "semidetached_house": 9.0,
    "apartments": 36.0,
    "residential": 30.0,
    "school": 15.0,
    "university": 18.0,
    "hut": 3.5,
    "shed": 3.5,
    "service": 4.0,
    "transportation": 6.0,
    "train_station": 14.0,
    "storage_tank": 14.0,
    "dormitory": 25.0,
}
DEFAULT_FALLBACK_H = 9.0

GT_SOURCES = ("hdb", "osm_levels", "osm_height", "photo")
UNMAPPED_SOURCES = ("guess", "satellite")
BLK_LETTER_RE = re.compile(r"^Blk\s+\d+[A-Z]\b")
CBD_SVY21 = (30000.0, 29700.0)  # Raffles Place / Marina Bay reference


def _log(t0: float, msg: str) -> None:
    print(f"{time.time() - t0:6.1f}s  {msg}", flush=True)


def _shp_to_svy(geoms: np.ndarray, to_svy: Transformer) -> np.ndarray:
    """Vectorized 2D reprojection WGS84 -> SVY21."""
    return shapely.transform(
        geoms, lambda c: np.column_stack(to_svy.transform(c[:, 0], c[:, 1]))
    )


def _fix_invalid(geoms: np.ndarray) -> np.ndarray:
    """Call make_valid only on geometries that are actually invalid."""
    if len(geoms) == 0:
        return geoms
    bad = ~shapely.is_valid(geoms)
    if np.any(bad):
        geoms = geoms.copy()
        geoms[bad] = make_valid(geoms[bad])
    return geoms


def _load_footprints(region: str) -> tuple[list[dict[str, Any]], np.ndarray]:
    fp_path = ROOT / "data" / "rt" / region / "footprints.jsonl"
    if not fp_path.exists():
        raise FileNotFoundError(f"Missing {fp_path}")
    props: list[dict[str, Any]] = []
    wkbs: list[str] = []
    with fp_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            p_str, wkb_hex = line.split("\t", 1)
            props.append(json.loads(p_str))
            wkbs.append(wkb_hex.strip())
    geoms = shapely.from_wkb(wkbs)
    return props, geoms


def _build_wgs_occupancy_mask(
    fp_geoms: np.ndarray,
    to_ll: Transformer,
    wgs_bbox: tuple[float, float, float, float],
    cell_deg: float = 0.005,
) -> tuple[np.ndarray, float, float, float]:
    """Build a dilated boolean WGS84 grid (~550 m cells, +-550 m halo) covering all footprints.

    Used to skip distant out-of-region polygons (e.g. Johor Bahru in Singapore bounding boxes)
    before allocating coordinates, building Shapely geometries, or reprojecting.
    """
    w, s, e, n_lat = wgs_bbox
    bb = shapely.bounds(fp_geoms)
    x0, y0 = to_ll.transform(bb[:, 0], bb[:, 1])
    x1, y1 = to_ll.transform(bb[:, 2], bb[:, 3])
    nx = max(1, int(math.ceil((e - w) / cell_deg)))
    ny = max(1, int(math.ceil((n_lat - s) / cell_deg)))
    occ = np.zeros((ny, nx), dtype=bool)
    c0 = np.clip(np.floor((np.minimum(x0, x1) - w) / cell_deg).astype(np.int32), 0, nx - 1)
    c1 = np.clip(np.floor((np.maximum(x0, x1) - w) / cell_deg).astype(np.int32), 0, nx - 1)
    r0 = np.clip(np.floor((np.minimum(y0, y1) - s) / cell_deg).astype(np.int32), 0, ny - 1)
    r1 = np.clip(np.floor((np.maximum(y0, y1) - s) / cell_deg).astype(np.int32), 0, ny - 1)
    occ[r0, c0] = True
    occ[r0, c1] = True
    occ[r1, c0] = True
    occ[r1, c1] = True
    # Dilate by 1 cell (~550 m halo) so any building straddling a cell border is kept
    occ = maximum_filter(occ.astype(np.uint8), size=3, mode="constant", cval=0) > 0
    return occ, w, s, cell_deg


def _load_geojson_polygons(
    path: pathlib.Path,
    wgs_bbox: tuple[float, float, float, float],
    keep_fn: Callable[[dict[str, Any]], bool],
    stats_fn: Callable[[dict[str, Any]], None] | None = None,
    occ_mask: tuple[np.ndarray, float, float, float] | None = None,
    bbox_pad_deg: float = 0.02,
) -> tuple[list[dict[str, Any]], np.ndarray, int]:
    """Single-pass fast GeoJSON Polygon/MultiPolygon loader with vectorized Shapely construction.

    Uses `occ_mask` (dilated ~550 m footprint occupancy grid) when provided, else a padded
    WGS84 bbox, to skip out-of-region polygons before allocating coordinates or Shapely objects.
    """
    w, s, e, n_lat = wgs_bbox
    w0, s0, e0, n0 = w - bbox_pad_deg, s - bbox_pad_deg, e + bbox_pad_deg, n_lat + bbox_pad_deg
    if occ_mask is not None:
        occ, ow, os_, ocell = occ_mask
        ony, onx = occ.shape
        inv_cell = 1.0 / ocell
    else:
        occ = None
        ow = os_ = inv_cell = 0.0
        ony = onx = 0

    with path.open("rb") as fh:
        data = json.load(fh)
    feats = data.get("features", [])
    total_features = len(feats)
    del data

    kept_props: list[dict[str, Any]] = []
    simple_ring_lens: list[int] = []
    simple_coords: list[Any] = []
    simple_idx: list[int] = []
    complex_geoms: list[Any] = []
    complex_idx: list[int] = []

    for ft in feats:
        p = ft.get("properties") or {}
        if stats_fn is not None:
            stats_fn(p)
        if not keep_fn(p):
            continue
        g = ft.get("geometry")
        if not g:
            continue
        gt = g.get("type")
        coords = g.get("coordinates")
        if not coords:
            continue

        if gt == "Polygon":
            outer = coords[0]
            if len(outer) < 4:
                continue
            x0, y0 = outer[0][0], outer[0][1]
            if occ is not None:
                gx = int((x0 - ow) * inv_cell)
                gy = int((y0 - os_) * inv_cell)
                if gx < 0 or gx >= onx or gy < 0 or gy >= ony or not occ[gy, gx]:
                    continue
            elif x0 < w0 or x0 > e0 or y0 < s0 or y0 > n0:
                continue
            idx = len(kept_props)
            kept_props.append(p)
            if len(coords) == 1:
                simple_ring_lens.append(len(outer))
                if len(outer[0]) == 2:
                    simple_coords.extend(outer)
                else:
                    simple_coords.extend((pt[0], pt[1]) for pt in outer)
                simple_idx.append(idx)
            else:
                holes = [r for r in coords[1:] if len(r) >= 4]
                complex_geoms.append(shapely.Polygon(outer, holes or None))
                complex_idx.append(idx)
        elif gt == "MultiPolygon":
            if not coords[0] or not coords[0][0]:
                continue
            pt0 = coords[0][0][0]
            x0, y0 = pt0[0], pt0[1]
            if occ is not None:
                gx = int((x0 - ow) * inv_cell)
                gy = int((y0 - os_) * inv_cell)
                if gx < 0 or gx >= onx or gy < 0 or gy >= ony or not occ[gy, gx]:
                    continue
            elif x0 < w0 or x0 > e0 or y0 < s0 or y0 > n0:
                continue
            parts = []
            for poly in coords:
                if poly and len(poly[0]) >= 4:
                    holes = [r for r in poly[1:] if len(r) >= 4]
                    parts.append((poly[0], holes or None))
            if not parts:
                continue
            idx = len(kept_props)
            kept_props.append(p)
            complex_geoms.append(shapely.MultiPolygon(parts))
            complex_idx.append(idx)

    del feats
    out_geoms = np.empty(len(kept_props), dtype=object)
    if simple_idx:
        arr_c = np.asarray(simple_coords, dtype=np.float64)
        lens = np.asarray(simple_ring_lens, dtype=np.int64)
        ring_ids = np.repeat(np.arange(len(lens), dtype=np.int64), lens)
        rings = shapely.linearrings(arr_c, indices=ring_ids)
        out_geoms[np.asarray(simple_idx, dtype=np.int64)] = shapely.polygons(rings)
        del arr_c, lens, ring_ids, rings
    if complex_idx:
        out_geoms[np.asarray(complex_idx, dtype=np.int64)] = np.array(
            complex_geoms, dtype=object
        )
    del simple_coords, simple_ring_lens, simple_idx, complex_geoms, complex_idx
    gc.collect()
    return kept_props, out_geoms, total_features


def _spatial_join_polygons(
    fp_geoms: np.ndarray,
    fp_area: np.ndarray,
    ref_geoms: np.ndarray,
    min_match: float = 0.25,
) -> tuple[
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray,
]:
    """Vectorized STRtree spatial join.

    Returns:
        best_ref_idx: int32 (N,) index into ref_geoms (-1 if no match meeting threshold)
        best_iou: float32 (N,) IoU of best match (0 if none)
        best_ov_fp: float32 (N,) intersection / fp_area of best match (0 if none)
        i_fp: int64 pair indices into fp_geoms for all intersecting pairs
        i_ref: int64 pair indices into ref_geoms for all intersecting pairs
        inter: float64 intersection areas for all intersecting pairs
        ref_area: float64 areas of ref_geoms
    """
    n = len(fp_geoms)
    best_ref = np.full(n, -1, dtype=np.int32)
    best_iou = np.zeros(n, dtype=np.float32)
    best_ov_fp = np.zeros(n, dtype=np.float32)
    empty_i = np.empty(0, dtype=np.int64)
    empty_f = np.empty(0, dtype=np.float64)
    if len(ref_geoms) == 0:
        return best_ref, best_iou, best_ov_fp, empty_i, empty_i, empty_f, empty_f

    ref_area = shapely.area(ref_geoms)
    tree = STRtree(ref_geoms)
    i_fp, i_ref = tree.query(fp_geoms, predicate="intersects")
    if len(i_fp) == 0:
        return best_ref, best_iou, best_ov_fp, empty_i, empty_i, empty_f, ref_area

    inter = shapely.area(shapely.intersection(fp_geoms[i_fp], ref_geoms[i_ref]))
    pos = inter > 0
    i_fp, i_ref, inter = i_fp[pos], i_ref[pos], inter[pos]
    if len(i_fp) == 0:
        return best_ref, best_iou, best_ov_fp, empty_i, empty_i, empty_f, ref_area

    union = fp_area[i_fp] + ref_area[i_ref] - inter
    iou = inter / np.maximum(union, 1e-6)
    ov_fp = inter / np.maximum(fp_area[i_fp], 1e-6)

    # Keep candidates meeting max(IoU, overlap_ratio_on_fp) >= min_match; rank by IoU.
    ok = (iou >= min_match) | (ov_fp >= min_match)
    if np.any(ok):
        kf = i_fp[ok]
        kr = i_ref[ok]
        ki = iou[ok]
        ko = ov_fp[ok]
        order = np.lexsort((-ko, -ki, kf))
        kf, kr, ki, ko = kf[order], kr[order], ki[order], ko[order]
        first = np.r_[True, kf[1:] != kf[:-1]]
        idx = kf[first]
        best_ref[idx] = kr[first].astype(np.int32)
        best_iou[idx] = ki[first].astype(np.float32)
        best_ov_fp[idx] = ko[first].astype(np.float32)

    return best_ref, best_iou, best_ov_fp, i_fp, i_ref, inter, ref_area


def extract_gba(
    raw_dir: pathlib.Path,
    fp_geoms: np.ndarray,
    fp_area: np.ndarray,
    wgs_bbox: tuple[float, float, float, float],
    occ_mask: tuple[np.ndarray, float, float, float],
    to_svy: Transformer,
    t0: float,
) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    """Extract GlobalBuildingAtlas LoD1 features via single-pass GeoJSON + STRtree join."""
    n = len(fp_geoms)
    out = {
        "gba_h": np.full(n, np.nan, dtype=np.float32),
        "gba_var": np.full(n, np.nan, dtype=np.float32),
        "gba_std": np.full(n, np.nan, dtype=np.float32),
        "gba_cv": np.full(n, np.nan, dtype=np.float32),
        "gba_h_wmean": np.full(n, np.nan, dtype=np.float32),
        "gba_h_max": np.full(n, np.nan, dtype=np.float32),
        "gba_iou": np.zeros(n, dtype=np.float32),
        "gba_ov_fp": np.zeros(n, dtype=np.float32),
        "gba_total_cov": np.zeros(n, dtype=np.float32),
        "gba_src_id": np.full(n, -1, dtype=np.float32),
        "gba_valid": np.zeros(n, dtype=np.float32),
        "gba_n_matches": np.zeros(n, dtype=np.float32),
    }
    src_vocab = ["osm", "google", "ms"]
    src_to_id = {s: i for i, s in enumerate(src_vocab)}
    meta: dict[str, Any] = {"available": False, "gba_src_vocab": src_vocab}

    path = raw_dir / "gba.geojson"
    if not path.exists():
        _log(t0, "gba.geojson not found; skipping")
        return out, meta

    # Note: GBA uses height = -999.0 for missing height and var = -1.0 for missing variance.
    invalid_h = 0
    invalid_var = 0
    height_lt_1m = 0
    region_counts: collections.Counter[str] = collections.Counter()

    def _stats(p: dict[str, Any]) -> None:
        nonlocal invalid_h, invalid_var, height_lt_1m
        reg = p.get("region")
        if reg is not None:
            region_counts[str(reg)] += 1
        h = p.get("height")
        if h is None or h <= 0:
            invalid_h += 1
        else:
            if h < 1.0:
                height_lt_1m += 1
            v = p.get("var")
            if v is None or v < 0:
                invalid_var += 1

    def _keep(p: dict[str, Any]) -> bool:
        h = p.get("height")
        return h is not None and h > 0

    kept_props, ref_geoms, total_features = _load_geojson_polygons(
        path, wgs_bbox, keep_fn=_keep, stats_fn=_stats, occ_mask=occ_mask
    )

    meta.update(
        {
            "available": True,
            "crs": "EPSG:4326",
            "total_features": total_features,
            "invalid_height_le_0": invalid_h,
            "valid_height_invalid_var": invalid_var,
            "valid_height_lt_1m": height_lt_1m,
            "region_counts": dict(region_counts),
            "valid_in_bbox": len(kept_props),
        }
    )
    _log(
        t0,
        f"GBA loaded {len(kept_props):,} valid bbox features "
        f"(filtered {invalid_h:,} <=0 sentinel from {total_features:,})",
    )
    if not kept_props:
        return out, meta

    ref_src = np.array([src_to_id.get(p.get("source"), -1) for p in kept_props], dtype=np.int16)
    ref_h = np.array([float(p["height"]) for p in kept_props], dtype=np.float32)
    ref_var = np.array(
        [
            float(p["var"]) if (p.get("var") is not None and p["var"] >= 0) else np.nan
            for p in kept_props
        ],
        dtype=np.float32,
    )
    meta["height_max_bbox"] = round(float(ref_h.max()), 2)
    del kept_props

    ref_geoms = _fix_invalid(_shp_to_svy(ref_geoms, to_svy))

    best_ref, best_iou, best_ov_fp, i_fp, i_ref, inter, ref_area = _spatial_join_polygons(
        fp_geoms, fp_area, ref_geoms, min_match=0.25
    )

    matched = best_ref >= 0
    mr = best_ref[matched]
    out["gba_h"][matched] = ref_h[mr]
    out["gba_var"][matched] = ref_var[mr]
    std = np.sqrt(np.maximum(ref_var[mr], 0.0))
    std = np.where(np.isfinite(ref_var[mr]), std, np.nan)
    out["gba_std"][matched] = std.astype(np.float32)
    out["gba_cv"][matched] = (std / np.maximum(ref_h[mr], 1.0)).astype(np.float32)
    out["gba_iou"] = best_iou
    out["gba_ov_fp"] = best_ov_fp
    out["gba_src_id"][matched] = ref_src[mr].astype(np.float32)
    out["gba_valid"][matched] = 1.0

    if len(i_fp) > 0:
        w_sum = np.bincount(i_fp, weights=inter, minlength=n)
        wh_sum = np.bincount(i_fp, weights=inter * ref_h[i_ref], minlength=n)
        n_mat = np.bincount(i_fp, minlength=n)
        tot_cov = np.clip(w_sum / np.maximum(fp_area, 1e-6), 0.0, 2.0)
        out["gba_total_cov"] = tot_cov.astype(np.float32)
        out["gba_n_matches"] = n_mat.astype(np.float32)
        cov_ok = tot_cov >= 0.25
        out["gba_h_wmean"][cov_ok] = (wh_sum[cov_ok] / np.maximum(w_sum[cov_ok], 1e-6)).astype(
            np.float32
        )

        # Max GBA height across meaningful overlaps (>= 10% of footprint or >= 0.25 IoU)
        sig = (inter / np.maximum(fp_area[i_fp], 1e-6) >= 0.10) | (
            inter / np.maximum(fp_area[i_fp] + ref_area[i_ref] - inter, 1e-6) >= 0.25
        )
        if np.any(sig):
            h_max = np.full(n, -np.inf, dtype=np.float32)
            np.maximum.at(h_max, i_fp[sig], ref_h[i_ref[sig]])
            out["gba_h_max"] = np.where(np.isfinite(h_max), h_max, np.nan).astype(np.float32)

    del ref_geoms
    gc.collect()
    _log(t0, f"GBA joined: {int(matched.sum()):,}/{n:,} ({matched.mean():.1%}) matched")
    return out, meta


def extract_overture(
    raw_dir: pathlib.Path,
    fp_geoms: np.ndarray,
    fp_area: np.ndarray,
    wgs_bbox: tuple[float, float, float, float],
    occ_mask: tuple[np.ndarray, float, float, float],
    to_svy: Transformer,
    t0: float,
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray], dict[str, Any]]:
    """Extract Overture Maps features.

    Leak-free semantic/geometric match features go into `safe_feats`;
    height & num_floors (which are OSM-sourced in SG) go into `aux_arrays`
    alongside dataset provenance flags so ML trainers never leak OSM targets.
    """
    n = len(fp_geoms)
    safe_feats = {
        "overture_subtype_id": np.full(n, -1, dtype=np.float32),
        "overture_class_id": np.full(n, -1, dtype=np.float32),
        "overture_iou": np.zeros(n, dtype=np.float32),
        "overture_ov_fp": np.zeros(n, dtype=np.float32),
        "overture_has_match": np.zeros(n, dtype=np.float32),
    }
    aux_arrays = {
        "overture_height": np.full(n, np.nan, dtype=np.float32),
        "overture_num_floors": np.full(n, np.nan, dtype=np.float32),
        "overture_height_is_osm": np.full(n, -1, dtype=np.int8),
        "overture_floors_is_osm": np.full(n, -1, dtype=np.int8),
        "overture_height_non_osm": np.full(n, np.nan, dtype=np.float32),
        "overture_floors_non_osm": np.full(n, np.nan, dtype=np.float32),
    }
    meta: dict[str, Any] = {
        "available": False,
        "overture_subtype_vocab": [],
        "overture_class_vocab": [],
    }

    path = raw_dir / "overture.geojson"
    if not path.exists():
        _log(t0, "overture.geojson not found; skipping")
        return safe_feats, aux_arrays, meta

    def _keep(p: dict[str, Any]) -> bool:
        return (
            p.get("height") is not None
            or p.get("num_floors") is not None
            or p.get("subtype") is not None
            or p.get("class") is not None
        )

    kept_props, ref_geoms, total_features = _load_geojson_polygons(
        path, wgs_bbox, keep_fn=_keep, occ_mask=occ_mask
    )

    h_ds_counts = collections.Counter(
        p.get("height_dataset") for p in kept_props if p.get("height") is not None
    )
    f_ds_counts = collections.Counter(
        p.get("floors_dataset") for p in kept_props if p.get("num_floors") is not None
    )
    sub_vocab = sorted({p["subtype"] for p in kept_props if p.get("subtype") is not None})
    cls_vocab = sorted({p["class"] for p in kept_props if p.get("class") is not None})
    sub_map = {v: i for i, v in enumerate(sub_vocab)}
    cls_map = {v: i for i, v in enumerate(cls_vocab)}

    meta.update(
        {
            "available": True,
            "crs": "EPSG:4326",
            "total_features": total_features,
            "attributed_in_bbox": len(kept_props),
            "height_dataset_counts_bbox": dict(h_ds_counts),
            "floors_dataset_counts_bbox": dict(f_ds_counts),
            "overture_subtype_vocab": sub_vocab,
            "overture_class_vocab": cls_vocab,
            "osm_leakage_warning": (
                "Overture height/num_floors with height_dataset/floors_dataset == 'OpenStreetMap' "
                "are copies of OSM and NOT independent of osm_height/osm_levels ground truth."
            ),
        }
    )
    _log(
        t0,
        f"Overture loaded {len(kept_props):,} attributed bbox features (of {total_features:,} total)",
    )
    if not kept_props:
        return safe_feats, aux_arrays, meta

    ref_h = np.array(
        [
            float(p["height"]) if (p.get("height") is not None and p["height"] > 0) else np.nan
            for p in kept_props
        ],
        dtype=np.float32,
    )
    ref_fl = np.array(
        [
            float(p["num_floors"])
            if (p.get("num_floors") is not None and p["num_floors"] > 0)
            else np.nan
            for p in kept_props
        ],
        dtype=np.float32,
    )
    ref_sub = np.array([sub_map.get(p.get("subtype"), -1) for p in kept_props], dtype=np.int16)
    ref_cls = np.array([cls_map.get(p.get("class"), -1) for p in kept_props], dtype=np.int16)
    ref_h_osm = np.array(
        [
            -1
            if p.get("height") is None
            else (1 if p.get("height_dataset") == "OpenStreetMap" else 0)
            for p in kept_props
        ],
        dtype=np.int8,
    )
    ref_fl_osm = np.array(
        [
            -1
            if p.get("num_floors") is None
            else (1 if p.get("floors_dataset") == "OpenStreetMap" else 0)
            for p in kept_props
        ],
        dtype=np.int8,
    )
    del kept_props

    ref_geoms = _fix_invalid(_shp_to_svy(ref_geoms, to_svy))

    best_ref, best_iou, best_ov_fp, _, _, _, _ = _spatial_join_polygons(
        fp_geoms, fp_area, ref_geoms, min_match=0.25
    )

    matched = best_ref >= 0
    mr = best_ref[matched]
    safe_feats["overture_subtype_id"][matched] = ref_sub[mr].astype(np.float32)
    safe_feats["overture_class_id"][matched] = ref_cls[mr].astype(np.float32)
    safe_feats["overture_iou"] = best_iou
    safe_feats["overture_ov_fp"] = best_ov_fp
    safe_feats["overture_has_match"][matched] = 1.0

    aux_arrays["overture_height"][matched] = ref_h[mr]
    aux_arrays["overture_num_floors"][matched] = ref_fl[mr]
    aux_arrays["overture_height_is_osm"][matched] = ref_h_osm[mr]
    aux_arrays["overture_floors_is_osm"][matched] = ref_fl_osm[mr]
    aux_arrays["overture_height_non_osm"][matched] = np.where(
        ref_h_osm[mr] == 0, ref_h[mr], np.nan
    )
    aux_arrays["overture_floors_non_osm"][matched] = np.where(
        ref_fl_osm[mr] == 0, ref_fl[mr], np.nan
    )

    del ref_geoms
    gc.collect()
    _log(
        t0,
        f"Overture joined: {int(matched.sum()):,}/{n:,} ({matched.mean():.1%}) matched "
        f"(h={int(np.isfinite(aux_arrays['overture_height']).sum()):,}, "
        f"fl={int(np.isfinite(aux_arrays['overture_num_floors']).sum()):,})",
    )
    return safe_feats, aux_arrays, meta


def _grouped_quantiles(
    keys: np.ndarray, vals: np.ndarray, n: int, qs: tuple[float, ...]
) -> tuple[dict[float, np.ndarray], np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Vectorized grouped quantiles, max, mean, std, count for 0 <= keys < n."""
    q_out = {q: np.full(n, np.nan, dtype=np.float32) for q in qs}
    v_max = np.full(n, np.nan, dtype=np.float32)
    v_mean = np.full(n, np.nan, dtype=np.float32)
    v_std = np.full(n, np.nan, dtype=np.float32)
    counts = np.zeros(n, dtype=np.int32)
    if len(keys) == 0:
        return q_out, v_max, v_mean, v_std, counts

    order = np.lexsort((vals, keys))
    k = keys[order]
    v = vals[order]
    st = np.flatnonzero(np.r_[True, k[1:] != k[:-1]])
    cnt = np.diff(np.r_[st, len(k)])
    uk = k[st]
    counts[uk] = cnt.astype(np.int32)

    for q in qs:
        pos = q * (cnt - 1)
        lo = np.floor(pos).astype(np.int64)
        hi = np.ceil(pos).astype(np.int64)
        frac = (pos - lo).astype(np.float32)
        q_out[q][uk] = v[st + lo] * (1.0 - frac) + v[st + hi] * frac

    v_max[uk] = v[st + cnt - 1]
    v64 = v.astype(np.float64)
    sums = np.add.reduceat(v64, st)
    means = sums / cnt
    sums2 = np.add.reduceat(v64 * v64, st)
    stds = np.sqrt(np.maximum(sums2 / cnt - means * means, 0.0))
    v_mean[uk] = means.astype(np.float32)
    v_std[uk] = stds.astype(np.float32)
    return q_out, v_max, v_mean, v_std, counts


def extract_google_25d(
    raw_dir: pathlib.Path,
    fp_geoms: np.ndarray,
    fp_area: np.ndarray,
    fp_thin: np.ndarray,
    pts_xy: np.ndarray,
    t0: float,
    strip_rows: int = 1600,
) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    """Extract Google Open Buildings 2.5D height & presence statistics strip-by-strip."""
    n = len(fp_geoms)
    out = {
        "google_h_p50": np.full(n, np.nan, dtype=np.float32),
        "google_h_p80": np.full(n, np.nan, dtype=np.float32),
        "google_h_p90": np.full(n, np.nan, dtype=np.float32),
        "google_h_max": np.full(n, np.nan, dtype=np.float32),
        "google_h_mean": np.full(n, np.nan, dtype=np.float32),
        "google_h_std": np.full(n, np.nan, dtype=np.float32),
        "google_h_spread": np.full(n, np.nan, dtype=np.float32),
        "google_p_mean": np.full(n, np.nan, dtype=np.float32),
        "google_p_max": np.full(n, np.nan, dtype=np.float32),
        "google_p_p50": np.full(n, np.nan, dtype=np.float32),
        "google_n_px": np.zeros(n, dtype=np.float32),
        "google_h_p50_p40": np.full(n, np.nan, dtype=np.float32),
        "google_h_p80_p40": np.full(n, np.nan, dtype=np.float32),
        "google_h_p90_p40": np.full(n, np.nan, dtype=np.float32),
        "google_h_max_p40": np.full(n, np.nan, dtype=np.float32),
        "google_n_px_p40": np.zeros(n, dtype=np.float32),
        "google_frac_p40": np.zeros(n, dtype=np.float32),
    }
    meta: dict[str, Any] = {"available": False}

    h_path = raw_dir / "h_google.tif"
    p_path = raw_dir / "p_google.tif"
    if not h_path.exists() or not p_path.exists():
        _log(t0, "h_google.tif or p_google.tif missing; skipping")
        return out, meta

    bb = shapely.bounds(fp_geoms)
    # Paint thin first, then large -> small so smaller solid footprints keep their pixels.
    paint_order = np.lexsort((-fp_area, ~fp_thin))

    k_all_list: list[np.ndarray] = []
    h_all_list: list[np.ndarray] = []
    p_all_list: list[np.ndarray] = []

    with rasterio.open(h_path) as sh, rasterio.open(p_path) as sp:
        meta.update(
            {
                "available": True,
                "crs": str(sh.crs),
                "shape": list(sh.shape),
                "res": list(sh.res),
                "nodata_h": sh.nodata,
                "nodata_p": sp.nodata,
            }
        )
        same_grid = (
            sh.crs == sp.crs
            and sh.shape == sp.shape
            and sh.transform == sp.transform
            and sh.crs is not None
            and sh.crs.to_epsg() == 3414
        )
        if same_grid:
            H, W = sh.height, sh.width
            tf_full = sh.transform
            fb_col = np.floor((pts_xy[:, 0] - tf_full.c) / tf_full.a).astype(np.int32)
            fb_row = np.floor((pts_xy[:, 1] - tf_full.f) / tf_full.e).astype(np.int32)
            fb_h = np.full(n, np.nan, dtype=np.float32)
            fb_p = np.full(n, np.nan, dtype=np.float32)

            for r0 in range(0, H, strip_rows):
                nr = min(strip_rows, H - r0)
                win = Window(0, r0, W, nr)
                tf = sh.window_transform(win)
                y_top = tf.f
                y_bot = tf.f + nr * tf.e
                x_left = tf.c
                x_right = tf.c + W * tf.a

                in_strip = (
                    (bb[paint_order, 3] > y_bot)
                    & (bb[paint_order, 1] < y_top)
                    & (bb[paint_order, 2] > x_left)
                    & (bb[paint_order, 0] < x_right)
                )
                idx = paint_order[in_strip]
                fb_idx = np.flatnonzero(
                    (fb_row >= r0) & (fb_row < r0 + nr) & (fb_col >= 0) & (fb_col < W)
                )
                if len(idx) == 0 and len(fb_idx) == 0:
                    continue

                h_arr = sh.read(1, window=win)
                p_arr = sp.read(1, window=win)
                if sh.nodata is not None:
                    h_arr = np.where(h_arr == sh.nodata, np.nan, h_arr)
                if sp.nodata is not None:
                    p_arr = np.where(p_arr == sp.nodata, np.nan, p_arr)

                if len(fb_idx) > 0:
                    fb_h[fb_idx] = h_arr[fb_row[fb_idx] - r0, fb_col[fb_idx]]
                    fb_p[fb_idx] = p_arr[fb_row[fb_idx] - r0, fb_col[fb_idx]]

                if len(idx) > 0:
                    ids = rasterize(
                        ((fp_geoms[i], int(i) + 1) for i in idx),
                        out_shape=(nr, W),
                        transform=tf,
                        dtype="int32",
                    )
                    m = (ids > 0) & np.isfinite(h_arr) & np.isfinite(p_arr)
                    if np.any(m):
                        k_all_list.append((ids[m] - 1).astype(np.int32))
                        h_all_list.append(h_arr[m].astype(np.float32))
                        p_all_list.append(p_arr[m].astype(np.float32))
        else:
            e0 = math.floor(bb[:, 0].min() / 4.0) * 4.0
            n0 = math.floor(bb[:, 1].min() / 4.0) * 4.0
            e1 = math.ceil(bb[:, 2].max() / 4.0) * 4.0
            n1 = math.ceil(bb[:, 3].max() / 4.0) * 4.0
            W = int(round((e1 - e0) / 4.0))
            H = int(round((n1 - n0) / 4.0))
            fb_col = np.floor((pts_xy[:, 0] - e0) / 4.0).astype(np.int32)
            fb_row = np.floor((n1 - pts_xy[:, 1]) / 4.0).astype(np.int32)
            fb_h = np.full(n, np.nan, dtype=np.float32)
            fb_p = np.full(n, np.nan, dtype=np.float32)

            for r0 in range(0, H, strip_rows):
                nr = min(strip_rows, H - r0)
                y_top = n1 - 4.0 * r0
                y_bot = y_top - 4.0 * nr
                tf = from_origin(e0, y_top, 4.0, 4.0)
                in_strip = (bb[paint_order, 3] > y_bot) & (bb[paint_order, 1] < y_top)
                idx = paint_order[in_strip]
                fb_idx = np.flatnonzero(
                    (fb_row >= r0) & (fb_row < r0 + nr) & (fb_col >= 0) & (fb_col < W)
                )
                if len(idx) == 0 and len(fb_idx) == 0:
                    continue
                h_arr = np.full((nr, W), np.nan, dtype=np.float32)
                p_arr = np.full((nr, W), np.nan, dtype=np.float32)
                reproject(
                    rasterio.band(sh, 1),
                    h_arr,
                    dst_transform=tf,
                    dst_crs="EPSG:3414",
                    dst_nodata=np.nan,
                )
                reproject(
                    rasterio.band(sp, 1),
                    p_arr,
                    dst_transform=tf,
                    dst_crs="EPSG:3414",
                    dst_nodata=np.nan,
                )
                if len(fb_idx) > 0:
                    fb_h[fb_idx] = h_arr[fb_row[fb_idx] - r0, fb_col[fb_idx]]
                    fb_p[fb_idx] = p_arr[fb_row[fb_idx] - r0, fb_col[fb_idx]]
                if len(idx) > 0:
                    ids = rasterize(
                        ((fp_geoms[i], int(i) + 1) for i in idx),
                        out_shape=(nr, W),
                        transform=tf,
                        dtype="int32",
                    )
                    m = (ids > 0) & np.isfinite(h_arr) & np.isfinite(p_arr)
                    if np.any(m):
                        k_all_list.append((ids[m] - 1).astype(np.int32))
                        h_all_list.append(h_arr[m].astype(np.float32))
                        p_all_list.append(p_arr[m].astype(np.float32))

    k_all = np.concatenate(k_all_list) if k_all_list else np.empty(0, dtype=np.int32)
    h_all = np.concatenate(h_all_list) if h_all_list else np.empty(0, dtype=np.float32)
    p_all = np.concatenate(p_all_list) if p_all_list else np.empty(0, dtype=np.float32)
    del k_all_list, h_all_list, p_all_list

    # Add point-on-surface fallback pixel ONLY for footprints with 0 rasterized pixels
    has_px = np.zeros(n, dtype=bool)
    if len(k_all) > 0:
        has_px[k_all] = True
    fb_need = (~has_px) & np.isfinite(fb_h) & np.isfinite(fb_p)
    fb_ids = np.flatnonzero(fb_need).astype(np.int32)
    meta["n_fallback_px"] = int(len(fb_ids))
    if len(fb_ids) > 0:
        k_all = np.concatenate([k_all, fb_ids])
        h_all = np.concatenate([h_all, fb_h[fb_ids]])
        p_all = np.concatenate([p_all, fb_p[fb_ids]])

    hq, hmax, hmean, hstd, cnt = _grouped_quantiles(k_all, h_all, n, (0.50, 0.80, 0.90))
    pq, pmax, pmean, _, _ = _grouped_quantiles(k_all, p_all, n, (0.50,))
    out["google_h_p50"] = hq[0.50]
    out["google_h_p80"] = hq[0.80]
    out["google_h_p90"] = hq[0.90]
    out["google_h_max"] = hmax
    out["google_h_mean"] = hmean
    out["google_h_std"] = hstd
    out["google_h_spread"] = (hmax - hq[0.50]).astype(np.float32)
    out["google_p_mean"] = pmean
    out["google_p_max"] = pmax
    out["google_p_p50"] = pq[0.50]
    out["google_n_px"] = cnt.astype(np.float32)

    m40 = p_all > 0.4
    hq40, hmax40, _, _, cnt40 = _grouped_quantiles(
        k_all[m40], h_all[m40], n, (0.50, 0.80, 0.90)
    )
    out["google_h_p50_p40"] = hq40[0.50]
    out["google_h_p80_p40"] = hq40[0.80]
    out["google_h_p90_p40"] = hq40[0.90]
    out["google_h_max_p40"] = hmax40
    out["google_n_px_p40"] = cnt40.astype(np.float32)
    out["google_frac_p40"] = (cnt40 / np.maximum(cnt, 1)).astype(np.float32)
    if len(h_all) > 0:
        meta["height_max_observed"] = round(float(np.nanmax(h_all)), 2)

    del k_all, h_all, p_all
    gc.collect()
    _log(
        t0,
        f"Google 2.5D extracted: all_px={int((cnt > 0).sum()):,}/{n:,}, "
        f"p>0.4={int((cnt40 > 0).sum()):,}/{n:,} ({(cnt40 > 0).mean():.1%}), "
        f"fallback={len(fb_ids):,}",
    )
    return out, meta


def _bilinear_sample(arr: np.ndarray, rows: np.ndarray, cols: np.ndarray) -> np.ndarray:
    """NaN-aware bilinear interpolation on a 2D raster array."""
    H, W = arr.shape
    valid = np.isfinite(arr).astype(np.float32)
    filled = np.where(np.isfinite(arr), arr, 0.0).astype(np.float32)
    r = np.clip(rows, 0.0, H - 1.0001)
    c = np.clip(cols, 0.0, W - 1.0001)
    oob = (rows < -0.5) | (rows > H - 0.5) | (cols < -0.5) | (cols > W - 0.5)
    num = map_coordinates(filled, [r, c], order=1, mode="nearest")
    den = map_coordinates(valid, [r, c], order=1, mode="nearest")
    out = np.where((den > 0.25) & (~oob), num / np.maximum(den, 1e-6), np.nan)
    return out.astype(np.float32)


def extract_dsm_dtm(
    raw_dir: pathlib.Path,
    fp_geoms: np.ndarray,
    pts_xy: np.ndarray,
    t0: float,
) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    """Extract DSM - DTM (dem_glo30.tif - dtm_bare.tif) height difference features."""
    n = len(fp_geoms)
    out = {
        "dsm_dtm_center": np.full(n, np.nan, dtype=np.float32),
        "dsm_dtm_mean": np.full(n, np.nan, dtype=np.float32),
        "dsm_dtm_max": np.full(n, np.nan, dtype=np.float32),
        "dsm_dtm_p90": np.full(n, np.nan, dtype=np.float32),
        "dsm_dtm_local_max_90m": np.full(n, np.nan, dtype=np.float32),
        "dsm_dtm_local_mean_90m": np.full(n, np.nan, dtype=np.float32),
        "dtm_elev": np.full(n, np.nan, dtype=np.float32),
        "dsm_elev": np.full(n, np.nan, dtype=np.float32),
    }
    meta: dict[str, Any] = {"available": False}

    dsm_path = raw_dir / "dem_glo30.tif"
    dtm_path = raw_dir / "dtm_bare.tif"
    if not dsm_path.exists() or not dtm_path.exists():
        _log(t0, "dem_glo30.tif or dtm_bare.tif missing; skipping")
        return out, meta

    with rasterio.open(dsm_path) as s_dsm, rasterio.open(dtm_path) as s_dtm:
        meta.update(
            {
                "available": True,
                "crs": str(s_dsm.crs),
                "shape": list(s_dsm.shape),
                "res": list(s_dsm.res),
            }
        )
        dsm = s_dsm.read(1).astype(np.float32)
        if s_dsm.nodata is not None:
            dsm = np.where(dsm == s_dsm.nodata, np.nan, dsm)

        if (
            s_dsm.crs == s_dtm.crs
            and s_dsm.shape == s_dtm.shape
            and s_dsm.transform == s_dtm.transform
        ):
            dtm = s_dtm.read(1).astype(np.float32)
            if s_dtm.nodata is not None:
                dtm = np.where(dtm == s_dtm.nodata, np.nan, dtm)
        else:
            dtm = np.full(dsm.shape, np.nan, dtype=np.float32)
            reproject(
                rasterio.band(s_dtm, 1),
                dtm,
                dst_transform=s_dsm.transform,
                dst_crs=s_dsm.crs,
                dst_nodata=np.nan,
                resampling=Resampling.bilinear,
            )
        tf = s_dsm.transform
        H, W = dsm.shape

    diff = np.where(np.isfinite(dsm) & np.isfinite(dtm), dsm - dtm, np.nan).astype(np.float32)
    meta["dsm_nodata_frac"] = round(float(np.mean(~np.isfinite(dsm))), 4)
    meta["dtm_nodata_frac"] = round(float(np.mean(~np.isfinite(dtm))), 4)
    fin_diff = diff[np.isfinite(diff)]
    if len(fin_diff) > 0:
        qs = np.percentile(fin_diff, [5, 50, 95, 99])
        meta["raster_diff_p05_p50_p95_p99"] = [round(float(x), 2) for x in qs]

    # Pixel center coordinates: col = (x - c)/a - 0.5, row = (y - f)/e - 0.5
    cols = (pts_xy[:, 0] - tf.c) / tf.a - 0.5
    rows = (pts_xy[:, 1] - tf.f) / tf.e - 0.5
    oob_pt = (rows < -0.5) | (rows > H - 0.5) | (cols < -0.5) | (cols > W - 0.5)

    center = _bilinear_sample(diff, rows, cols)
    out["dsm_dtm_center"] = center
    out["dtm_elev"] = _bilinear_sample(dtm, rows, cols)
    out["dsm_elev"] = _bilinear_sample(dsm, rows, cols)

    # 3x3 (90m x 90m) local neighborhood max and mean (strictly NaN outside raster extent)
    diff_for_max = np.where(np.isfinite(diff), diff, -1e9)
    loc_max = maximum_filter(diff_for_max, size=3, mode="nearest")
    loc_max = np.where(loc_max > -1e8, loc_max, np.nan).astype(np.float32)
    valid_f = np.isfinite(diff).astype(np.float32)
    sum_f = uniform_filter(np.where(np.isfinite(diff), diff, 0.0), size=3, mode="nearest")
    cnt_f = uniform_filter(valid_f, size=3, mode="nearest")
    loc_mean = np.where(cnt_f > 0.1, sum_f / np.maximum(cnt_f, 1e-6), np.nan).astype(np.float32)

    ri = np.clip(np.rint(rows).astype(np.int32), 0, H - 1)
    ci = np.clip(np.rint(cols).astype(np.int32), 0, W - 1)
    out["dsm_dtm_local_max_90m"] = np.where(oob_pt, np.nan, loc_max[ri, ci]).astype(np.float32)
    out["dsm_dtm_local_mean_90m"] = np.where(oob_pt, np.nan, loc_mean[ri, ci]).astype(np.float32)

    # Footprint bbox cell stats: never clip completely out-of-bounds footprints onto edge pixels
    bb = shapely.bounds(fp_geoms)
    c0_r = np.floor((bb[:, 0] - tf.c) / tf.a).astype(np.int32)
    c1_r = np.floor((bb[:, 2] - tf.c) / tf.a).astype(np.int32)
    r0_r = np.floor((bb[:, 3] - tf.f) / tf.e).astype(np.int32)
    r1_r = np.floor((bb[:, 1] - tf.f) / tf.e).astype(np.int32)
    oob_box = (c1_r < 0) | (c0_r >= W) | (r1_r < 0) | (r0_r >= H)

    c0 = np.clip(c0_r, 0, W - 1)
    c1 = np.clip(c1_r, 0, W - 1)
    r0 = np.clip(r0_r, 0, H - 1)
    r1 = np.clip(r1_r, 0, H - 1)

    single = (c0 == c1) & (r0 == r1)
    d_mean = np.where(oob_box, np.nan, center).astype(np.float32)
    d_max = np.where(oob_box, np.nan, center).astype(np.float32)
    d_p90 = np.where(oob_box, np.nan, center).astype(np.float32)

    # Single-cell in-bounds coastal fallback if bilinear center hit adjacent nodata
    single_fb = single & (~oob_box) & (~np.isfinite(d_mean))
    if np.any(single_fb):
        cell_v = diff[r0[single_fb], c0[single_fb]]
        d_mean[single_fb] = cell_v
        d_max[single_fb] = cell_v
        d_p90[single_fb] = cell_v

    # Vectorize small multi-cell footprints (1x2, 2x1, 2x2 cells = ~98% of multi-cell)
    dr = r1 - r0 + 1
    dc = c1 - c0 + 1
    small_multi = (~single) & (~oob_box) & (dr <= 2) & (dc <= 2)
    if np.any(small_multi):
        sm = np.flatnonzero(small_multi)
        sr0, sr1, sc0, sc1 = r0[sm], r1[sm], c0[sm], c1[sm]
        same_r = sr0 == sr1
        same_c = sc0 == sc1
        # Collect up to 4 unique cells; mark duplicates NaN so mean/max/p90 are exact
        v00 = diff[sr0, sc0]
        v01 = np.where(same_c, np.nan, diff[sr0, sc1])
        v10 = np.where(same_r, np.nan, diff[sr1, sc0])
        v11 = np.where(same_r | same_c, np.nan, diff[sr1, sc1])
        mat = np.column_stack([v00, v01, v10, v11])
        fin = np.isfinite(mat)
        cnt_m = fin.sum(axis=1)
        has_v = cnt_m > 0
        if np.any(has_v):
            idx_v = sm[has_v]
            m_v = mat[has_v]
            f_v = fin[has_v]
            c_v = cnt_m[has_v]
            d_mean[idx_v] = (np.where(f_v, m_v, 0.0).sum(axis=1) / c_v).astype(np.float32)
            # Sort finite values to front (NaNs sort last in numpy.sort)
            ms = np.sort(m_v, axis=1)
            d_max[idx_v] = ms[np.arange(len(idx_v)), c_v - 1].astype(np.float32)
            pos = 0.9 * (c_v - 1)
            lo = np.floor(pos).astype(np.int32)
            hi = np.minimum(lo + 1, c_v - 1)
            frac = (pos - lo).astype(np.float32)
            rr_v = np.arange(len(idx_v))
            d_p90[idx_v] = (ms[rr_v, lo] * (1.0 - frac) + ms[rr_v, hi] * frac).astype(np.float32)

    multi_idx = np.flatnonzero((~single) & (~oob_box) & (~small_multi))
    for i in multi_idx:
        patch = diff[r0[i] : r1[i] + 1, c0[i] : c1[i] + 1]
        v = patch[np.isfinite(patch)]
        nv = v.size
        if nv > 0:
            d_mean[i] = float(v.mean())
            if nv == 1:
                d_max[i] = float(v[0])
                d_p90[i] = float(v[0])
            else:
                vs = np.sort(v)
                d_max[i] = float(vs[-1])
                pos = 0.9 * (nv - 1)
                lo = int(pos)
                hi = min(lo + 1, nv - 1)
                d_p90[i] = float(vs[lo] + (pos - lo) * (vs[hi] - vs[lo]))

    out["dsm_dtm_mean"] = d_mean
    out["dsm_dtm_max"] = d_max
    out["dsm_dtm_p90"] = d_p90
    meta["n_oob_center"] = int(oob_pt.sum())
    meta["n_oob_bbox"] = int(oob_box.sum())

    valid_n = int(np.isfinite(center).sum())
    _log(
        t0,
        f"DSM-DTM extracted: {valid_n:,}/{n:,} ({valid_n / n:.1%}) valid, "
        f"multi-cell={len(multi_idx):,}, oob_bbox={int(oob_box.sum())}",
    )
    return out, meta


def _osm_polygon(el: dict[str, Any]) -> Any:
    if el["type"] == "way":
        pts = [(p["lon"], p["lat"]) for p in el.get("geometry", [])]
        return Polygon(pts) if len(pts) >= 4 else None
    rings: dict[str, list[Any]] = {"outer": [], "inner": []}
    for m in el.get("members", []):
        if m["type"] == "way" and m.get("geometry"):
            rings.setdefault(m["role"] or "outer", []).append(
                [(p["lon"], p["lat"]) for p in m["geometry"]]
            )
    if not rings["outer"]:
        return None
    outer = unary_union(
        list(
            polygonize(
                unary_union(
                    [shape({"type": "LineString", "coordinates": r}) for r in rings["outer"]]
                )
            )
        )
    )
    if outer is None or outer.is_empty:
        return None
    for r in rings["inner"]:
        if len(r) >= 4 and r[0] == r[-1]:
            outer = outer.difference(make_valid(Polygon(r)))
    return outer


def extract_landuse(
    raw_dir: pathlib.Path,
    fp_geoms: np.ndarray,
    pts_geom: np.ndarray,
    to_svy: Transformer,
    t0: float,
) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    """Extract OSM landuse intersection flags and distances (park, forest/wood, scrub, water)."""
    n = len(fp_geoms)
    out = {
        "lu_in_park": np.zeros(n, dtype=np.float32),
        "lu_in_forest": np.zeros(n, dtype=np.float32),
        "lu_in_scrub": np.zeros(n, dtype=np.float32),
        "lu_in_water": np.zeros(n, dtype=np.float32),
        "lu_dist_park_m": np.full(n, np.nan, dtype=np.float32),
        "lu_dist_forest_m": np.full(n, np.nan, dtype=np.float32),
        "lu_dist_water_m": np.full(n, np.nan, dtype=np.float32),
    }
    meta: dict[str, Any] = {"available": False}

    path = raw_dir / "osm_landuse.json"
    if not path.exists():
        _log(t0, "osm_landuse.json not found; skipping")
        return out, meta

    data = json.loads(path.read_text(encoding="utf-8"))
    cats: dict[str, list[Any]] = {"park": [], "forest": [], "scrub": [], "water": []}
    for el in data.get("elements", []):
        tags = el.get("tags", {})
        cat = None
        if tags.get("leisure") == "park":
            cat = "park"
        elif tags.get("landuse") == "forest" or tags.get("natural") == "wood":
            cat = "forest"
        elif tags.get("natural") == "scrub":
            cat = "scrub"
        elif tags.get("natural") == "water":
            cat = "water"
        if cat is None:
            continue
        g = _osm_polygon(el)
        if g is not None and not g.is_empty:
            cats[cat].append(g)

    meta["available"] = True
    meta["polygon_counts"] = {k: len(v) for k, v in cats.items()}

    for cat, glist in cats.items():
        if not glist:
            continue
        g_arr = _fix_invalid(_shp_to_svy(np.array(glist, dtype=object), to_svy))
        g_arr = g_arr[~shapely.is_empty(g_arr)]
        if len(g_arr) == 0:
            continue
        tree = STRtree(g_arr)
        i_fp, _ = tree.query(fp_geoms, predicate="intersects")
        if len(i_fp) > 0:
            out[f"lu_in_{cat}"][np.unique(i_fp)] = 1.0
        if cat in ("park", "forest", "water"):
            # Simplify complex reservoir/coastline polygons by 2.5 m for fast distance queries
            g_simp = shapely.simplify(g_arr, 2.5, preserve_topology=False)
            g_simp = np.where(shapely.is_empty(g_simp), g_arr, g_simp)
            s_tree = STRtree(g_simp)
            nearest_idx = s_tree.nearest(pts_geom)
            dists = shapely.distance(pts_geom, g_simp[nearest_idx])
            dists = np.where(out[f"lu_in_{cat}"] > 0.5, 0.0, dists)
            out[f"lu_dist_{cat}_m"] = dists.astype(np.float32)

    _log(t0, f"OSM landuse extracted: {meta['polygon_counts']}")
    return out, meta


def extract_geometry_and_metadata(
    props: list[dict[str, Any]],
    fp_geoms: np.ndarray,
    fp_area: np.ndarray,
    pts_xy: np.ndarray,
    t0: float,
) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    """Extract vectorized footprint geometry features and OSM metadata priors."""
    n = len(fp_geoms)
    perim = shapely.length(fp_geoms)
    compact = (4.0 * math.pi * fp_area) / np.maximum(perim * perim, 1e-6)
    compact = np.clip(compact, 0.0, 1.0)

    # Minimum rotated rectangle width, length, aspect, elongation, rectangularity
    mrr = shapely.minimum_rotated_rectangle(fp_geoms)
    mrr_area = shapely.area(mrr)
    mrr_w = np.full(n, np.nan, dtype=np.float32)
    mrr_l = np.full(n, np.nan, dtype=np.float32)
    ok_rect = (shapely.get_type_id(mrr) == 3) & (shapely.get_num_coordinates(mrr) == 5)
    if np.any(ok_rect):
        c = shapely.get_coordinates(mrr[ok_rect]).reshape(-1, 5, 2)
        e1 = np.hypot(c[:, 1, 0] - c[:, 0, 0], c[:, 1, 1] - c[:, 0, 1])
        e2 = np.hypot(c[:, 2, 0] - c[:, 1, 0], c[:, 2, 1] - c[:, 1, 1])
        mrr_w[ok_rect] = np.minimum(e1, e2).astype(np.float32)
        mrr_l[ok_rect] = np.maximum(e1, e2).astype(np.float32)
    bad = ~np.isfinite(mrr_w)
    if np.any(bad):
        bb = shapely.bounds(fp_geoms[bad])
        dx = bb[:, 2] - bb[:, 0]
        dy = bb[:, 3] - bb[:, 1]
        mrr_w[bad] = np.minimum(dx, dy).astype(np.float32)
        mrr_l[bad] = np.maximum(dx, dy).astype(np.float32)

    mrr_aspect = mrr_l / np.maximum(mrr_w, 0.5)
    elongation = np.clip(1.0 - mrr_w / np.maximum(mrr_l, 0.5), 0.0, 1.0)
    rectangularity = np.clip(fp_area / np.maximum(mrr_area, 1.0), 0.0, 1.0)
    hull_area = shapely.area(shapely.convex_hull(fp_geoms))
    convexity = np.clip(fp_area / np.maximum(hull_area, 1.0), 0.0, 1.0)

    n_parts = shapely.get_num_geometries(fp_geoms).astype(np.float32)
    n_coords = shapely.get_num_coordinates(fp_geoms).astype(np.float32)
    n_vertices = np.maximum(n_coords - n_parts, 3.0)
    n_rings = np.array(
        [sum(len(g.interiors) for g in getattr(geom, "geoms", [geom])) for geom in fp_geoms],
        dtype=np.float32,
    )

    kinds = [p.get("k", "yes") for p in props]
    kind_vocab = sorted(set(kinds))
    kind_map = {k: i for i, k in enumerate(kind_vocab)}
    kind_id = np.array([kind_map[k] for k in kinds], dtype=np.float32)
    default_h = np.array([DEFAULT_H.get(k, DEFAULT_FALLBACK_H) for k in kinds], dtype=np.float32)
    storey_h = np.array([STOREY.get(k, DEFAULT_STOREY) for k in kinds], dtype=np.float32)
    is_thin_f = np.array([1.0 if p.get("thin") else 0.0 for p in props], dtype=np.float32)

    names = [p.get("n", "") for p in props]
    has_name = np.array([1.0 if nm else 0.0 for nm in names], dtype=np.float32)
    is_blk_name = np.array(
        [1.0 if nm.startswith("Blk ") else 0.0 for nm in names], dtype=np.float32
    )
    is_blk_letter = np.array(
        [1.0 if (nm and BLK_LETTER_RE.match(nm)) else 0.0 for nm in names],
        dtype=np.float32,
    )
    dist_cbd_km = (
        np.hypot(pts_xy[:, 0] - CBD_SVY21[0], pts_xy[:, 1] - CBD_SVY21[1]) / 1000.0
    ).astype(np.float32)

    out = {
        "geom_area": fp_area.astype(np.float32),
        "geom_log_area": np.log1p(np.maximum(fp_area, 0.0)).astype(np.float32),
        "geom_perimeter": perim.astype(np.float32),
        "geom_compactness": compact.astype(np.float32),
        "geom_mrr_width": mrr_w,
        "geom_mrr_length": mrr_l,
        "geom_mrr_aspect": mrr_aspect.astype(np.float32),
        "geom_elongation": elongation.astype(np.float32),
        "geom_rectangularity": rectangularity.astype(np.float32),
        "geom_convexity": convexity.astype(np.float32),
        "geom_n_vertices": n_vertices.astype(np.float32),
        "geom_n_parts": n_parts,
        "geom_has_holes": (n_rings > 0).astype(np.float32),
        "osm_kind_id": kind_id,
        "osm_default_h": default_h,
        "osm_storey_h": storey_h,
        "is_thin_f": is_thin_f,
        "has_name": has_name,
        "is_blk_name": is_blk_name,
        "is_blk_letter": is_blk_letter,
        "coord_x": pts_xy[:, 0].astype(np.float32),
        "coord_y": pts_xy[:, 1].astype(np.float32),
        "dist_cbd_km": dist_cbd_km,
    }
    meta = {"osm_kind_vocab": kind_vocab}
    _log(t0, f"Geometry & metadata extracted ({len(out)} features, {len(kind_vocab)} OSM kinds)")
    return out, meta


def _row_nanmedian(mat: np.ndarray) -> np.ndarray:
    """Vectorized C-speed row-wise nanmedian (NaNs sort last in np.sort)."""
    n_rows = mat.shape[0]
    res = np.full(n_rows, np.nan, dtype=np.float32)
    if mat.size == 0:
        return res
    cnt = np.isfinite(mat).sum(axis=1)
    ok = cnt > 0
    if not np.any(ok):
        return res
    s = np.sort(mat[ok], axis=1)
    c = cnt[ok]
    rr = np.arange(len(c))
    res[ok] = (0.5 * (s[rr, (c - 1) // 2] + s[rr, c // 2])).astype(np.float32)
    return res


def compute_spatial_blocks(
    pts_xy: np.ndarray, block_m: float = 1000.0
) -> tuple[np.ndarray, np.ndarray]:
    """Deterministic SVY21 spatial blocks and non-adjacent 5-fold Latin-square tiling.

    `(bx + 2 * by) % 5` guarantees that no two orthogonally or diagonally adjacent
    `block_m` tiles share the same fold, providing geographically balanced folds
    across all urban typologies with zero fold-boundary adjacency.
    """
    bx = np.floor(pts_xy[:, 0] / block_m).astype(np.int32)
    by = np.floor(pts_xy[:, 1] / block_m).astype(np.int32)
    block_id = (bx * 10000 + by).astype(np.int32)
    fold_5 = ((bx + 2 * by) % 5).astype(np.int8)
    return block_id, fold_5


def compute_fold_known_neighbors(
    pts_xy: np.ndarray,
    target_h: np.ndarray,
    known_mask: np.ndarray,
    fold_ids: np.ndarray,
    kind_id: np.ndarray | None = None,
) -> dict[str, np.ndarray]:
    """Compute strictly out-of-fold spatial-block neighbor height features.

    For every building in fold `f`, queries ONLY known-height reference buildings
    in folds `!= f`. Safe for spatial-block cross-validation with zero block leakage.
    """
    n = len(pts_xy)
    out = {
        "nbr_blk_k5_dist_mean_m": np.full(n, np.nan, dtype=np.float32),
        "nbr_blk_k5_h_med": np.full(n, np.nan, dtype=np.float32),
        "nbr_blk_k5_h_idw": np.full(n, np.nan, dtype=np.float32),
        "nbr_blk_k15_dist_mean_m": np.full(n, np.nan, dtype=np.float32),
        "nbr_blk_k15_h_med": np.full(n, np.nan, dtype=np.float32),
        "nbr_blk_k15_h_idw": np.full(n, np.nan, dtype=np.float32),
        "nbr_blk_same_kind_k5_h_med": np.full(n, np.nan, dtype=np.float32),
    }
    known_idx = np.flatnonzero(known_mask)
    if len(known_idx) < 2:
        return out

    kind_int = kind_id.astype(np.int32) if kind_id is not None else None
    unique_folds = np.unique(fold_ids)
    for f in unique_folds:
        q_idx = np.flatnonzero(fold_ids == f)
        r_idx = known_idx[fold_ids[known_idx] != f]
        if len(q_idx) == 0 or len(r_idx) == 0:
            continue
        assert not np.any(fold_ids[r_idx] == f), "Spatial block fold leakage detected!"
        tree = cKDTree(pts_xy[r_idx])
        k_q = min(15, len(r_idx))
        d, ii = tree.query(pts_xy[q_idx], k=k_q, workers=-1)
        if k_q == 1:
            d = d[:, None]
            ii = ii[:, None]
        h = target_h[r_idx[ii]]

        k5 = min(5, k_q)
        d5, h5 = d[:, :k5], h[:, :k5]
        w5 = 1.0 / (d5 + 50.0)
        out["nbr_blk_k5_dist_mean_m"][q_idx] = d5.mean(axis=1).astype(np.float32)
        out["nbr_blk_k5_h_med"][q_idx] = np.median(h5, axis=1).astype(np.float32)
        out["nbr_blk_k5_h_idw"][q_idx] = ((h5 * w5).sum(axis=1) / w5.sum(axis=1)).astype(
            np.float32
        )

        w15 = 1.0 / (d + 50.0)
        out["nbr_blk_k15_dist_mean_m"][q_idx] = d.mean(axis=1).astype(np.float32)
        out["nbr_blk_k15_h_med"][q_idx] = np.median(h, axis=1).astype(np.float32)
        out["nbr_blk_k15_h_idw"][q_idx] = ((h * w15).sum(axis=1) / w15.sum(axis=1)).astype(
            np.float32
        )

        if kind_int is not None:
            for kv in np.unique(kind_int[q_idx]):
                r_sub = r_idx[kind_int[r_idx] == kv]
                if len(r_sub) < 5:
                    continue
                q_sub = q_idx[kind_int[q_idx] == kv]
                sub_tree = cKDTree(pts_xy[r_sub])
                ks = min(5, len(r_sub))
                _, isub = sub_tree.query(pts_xy[q_sub], k=ks, workers=-1)
                if ks == 1:
                    isub = isub[:, None]
                out["nbr_blk_same_kind_k5_h_med"][q_sub] = np.median(
                    target_h[r_sub[isub]], axis=1
                ).astype(np.float32)

    return out


def extract_spatial_context(
    fp_geoms: np.ndarray,
    pts_xy: np.ndarray,
    fp_area: np.ndarray,
    target_h: np.ndarray,
    is_gt: np.ndarray,
    is_thin: np.ndarray,
    kind_id: np.ndarray,
    gba_h: np.ndarray,
    google_h: np.ndarray,
    spatial_fold_5: np.ndarray,
    t0: float,
) -> tuple[dict[str, np.ndarray], list[str], list[str], dict[str, Any]]:
    """Extract local urban density + strictly leak-free LOO and 5-fold block-OOF neighbor context.

    - LOO neighbor statistics exclude BOTH self and any overlapping (`inter > 1 m2`) or
      co-located (`dist < 1 m`) stacked `building:part` polygon of the same structure.
    - Block-OOF neighbor statistics exclude the entire 1 km spatial fold (`spatial_fold_5 != f`)
      so spatial block CV models have zero block leakage.
    """
    n = len(pts_xy)
    out: dict[str, np.ndarray] = {}
    ctx_meta: dict[str, Any] = {}

    # 1. Local building density & morphology (all buildings, excluding self)
    all_tree = cKDTree(pts_xy)
    k_morph = min(31, n)
    d_all, i_all = all_tree.query(pts_xy, k=k_morph, workers=-1)
    if k_morph == 1:
        d_all = d_all[:, None]
        i_all = i_all[:, None]

    self_idx = np.arange(n)[:, None]
    not_self = i_all != self_idx
    k_use = max(1, k_morph - 1)
    valid_order = np.argsort(~not_self, axis=1, kind="stable")[:, :k_use]
    rows_ar = np.arange(n)[:, None]
    d_m = d_all[rows_ar, valid_order]
    i_m = i_all[rows_ar, valid_order]

    out["density_nearest_bld_m"] = d_m[:, 0].astype(np.float32)
    out["density_k10_dist_m"] = d_m[:, : min(10, k_use)].mean(axis=1).astype(np.float32)
    out["density_k10_med_area"] = np.median(fp_area[i_m[:, : min(10, k_use)]], axis=1).astype(
        np.float32
    )

    # Exact radius counts & built-up site coverage ratio via vectorized cKDTree + bincount
    c50 = all_tree.query_ball_point(pts_xy, r=50.0, return_length=True, workers=-1)
    out["density_n_50m"] = np.maximum(np.asarray(c50, dtype=np.int32) - 1, 0).astype(np.float32)

    fp_area_f64 = fp_area.astype(np.float64, copy=False)
    for r in (150.0, 300.0):
        pairs = all_tree.query_pairs(r=r, output_type="ndarray")
        if len(pairs) > 0:
            p0, p1 = pairs[:, 0], pairs[:, 1]
            cnt = np.bincount(p0, minlength=n) + np.bincount(p1, minlength=n)
            area_sum = np.bincount(p0, weights=fp_area_f64[p1], minlength=n) + np.bincount(
                p1, weights=fp_area_f64[p0], minlength=n
            )
            del pairs, p0, p1
        else:
            cnt = np.zeros(n, dtype=np.int64)
            area_sum = np.zeros(n, dtype=np.float64)
        out[f"density_n_{int(r)}m"] = cnt.astype(np.float32)
        out[f"density_cov_{int(r)}m"] = np.clip(
            area_sum / (math.pi * r * r), 0.0, 1.5
        ).astype(np.float32)

    gba_nbr = gba_h[i_m[:, : min(10, k_use)]]
    out["nbr_k10_gba_h_med"] = _row_nanmedian(gba_nbr)
    goog_nbr = google_h[i_m[:, : min(10, k_use)]]
    out["nbr_k10_google_h_med"] = _row_nanmedian(goog_nbr)

    # 2. Strictly LOO K-nearest known-height buildings (excluding self + overlapping/co-located parts)
    known_mask = is_gt & (~is_thin) & np.isfinite(target_h) & (target_h > 0)
    known_idx = np.flatnonzero(known_mask)
    target_nbr_loo_names: list[str] = []

    def _add_loo(name: str, arr: np.ndarray) -> None:
        out[name] = arr.astype(np.float32)
        target_nbr_loo_names.append(name)

    if len(known_idx) >= 2:
        # Identify overlapping (>1 m2) or co-located (<1 m) GT pairs (e.g. stacked building:part slices)
        excl_map: dict[int, set[int]] = collections.defaultdict(set)
        gt_geoms = fp_geoms[known_idx]
        gt_tree = STRtree(gt_geoms)
        ia, ib = gt_tree.query(gt_geoms, predicate="intersects")
        neq = ia != ib
        ia, ib = ia[neq], ib[neq]
        if len(ia) > 0:
            inter = shapely.area(shapely.intersection(gt_geoms[ia], gt_geoms[ib]))
            ga = known_idx[ia]
            gb = known_idx[ib]
            dist_ab = np.hypot(pts_xy[ga, 0] - pts_xy[gb, 0], pts_xy[ga, 1] - pts_xy[gb, 1])
            same_struct = (inter > 1.0) | (dist_ab < 1.0)
            for u, v in zip(ga[same_struct].tolist(), gb[same_struct].tolist()):
                excl_map[u].add(v)
        max_excl = max((len(s) for s in excl_map.values()), default=0)
        ctx_meta["loo_excluded_same_structure_gt_buildings"] = len(excl_map)
        ctx_meta["loo_max_excluded_partners_per_building"] = max_excl

        k_tree = cKDTree(pts_xy[known_idx])
        k_keep = min(30, len(known_idx) - 1)
        k_query = min(len(known_idx), k_keep + 4)
        dk, ik = k_tree.query(pts_xy, k=k_query, workers=-1)
        if k_query == 1:
            dk = dk[:, None]
            ik = ik[:, None]
        orig_nbr = known_idx[ik]
        valid_nbr = orig_nbr != self_idx
        for gi, bad_set in excl_map.items():
            row_n = orig_nbr[gi]
            for j in range(k_query):
                if int(row_n[j]) in bad_set:
                    valid_nbr[gi, j] = False

        ord_k = np.argsort(~valid_nbr, axis=1, kind="stable")[:, :k_keep]
        d_k = dk[rows_ar, ord_k]
        o_k = orig_nbr[rows_ar, ord_k]
        v_k = valid_nbr[rows_ar, ord_k]

        # Re-query ONLY the few multi-part structures that had > (k_query - k_keep) excluded parts
        short_rows = np.flatnonzero(~v_k[:, -1])
        if len(short_rows) > 0:
            k_big = min(len(known_idx), k_keep + 1 + max_excl)
            db, ib = k_tree.query(pts_xy[short_rows], k=k_big, workers=-1)
            if k_big == 1:
                db = db[:, None]
                ib = ib[:, None]
            ob = known_idx[ib]
            for loc_i, gi in enumerate(short_rows.tolist()):
                bad_set = excl_map.get(gi, set())
                picked_d = []
                picked_o = []
                for j in range(k_big):
                    cand = int(ob[loc_i, j])
                    if cand != gi and cand not in bad_set:
                        picked_d.append(db[loc_i, j])
                        picked_o.append(cand)
                        if len(picked_o) == k_keep:
                            break
                m_p = len(picked_o)
                if m_p > 0:
                    d_k[gi, :m_p] = picked_d
                    o_k[gi, :m_p] = picked_o
                    v_k[gi, :m_p] = True
                if m_p < k_keep:
                    v_k[gi, m_p:] = False

        assert not np.any(v_k & (o_k == self_idx)), "Self-leakage detected in LOO neighbor query!"
        assert bool(v_k.all()), "Expected all rows to have k_keep clean LOO neighbors!"

        h_k = target_h[o_k]
        a_k = fp_area[o_k]

        _add_loo("nbr_k1_dist_m", d_k[:, 0])
        _add_loo("nbr_k1_h", h_k[:, 0])

        k5 = min(5, k_keep)
        d5, h5 = d_k[:, :k5], h_k[:, :k5]
        w5 = 1.0 / (d5 + 20.0)
        _add_loo("nbr_k5_dist_mean_m", d5.mean(axis=1))
        _add_loo("nbr_k5_dist_med_m", np.median(d5, axis=1))
        _add_loo("nbr_k5_h_med", np.median(h5, axis=1))
        _add_loo("nbr_k5_h_mean", h5.mean(axis=1))
        _add_loo("nbr_k5_h_std", h5.std(axis=1))
        _add_loo("nbr_k5_h_idw", (h5 * w5).sum(axis=1) / w5.sum(axis=1))

        k15 = min(15, k_keep)
        d15, h15 = d_k[:, :k15], h_k[:, :k15]
        w15 = 1.0 / (d15 + 20.0)
        _add_loo("nbr_k15_dist_mean_m", d15.mean(axis=1))
        _add_loo("nbr_k15_h_med", np.median(h15, axis=1))
        _add_loo("nbr_k15_h_mean", h15.mean(axis=1))
        _add_loo("nbr_k15_h_std", h15.std(axis=1))
        p25_75 = np.percentile(h15, [25, 75], axis=1)
        _add_loo("nbr_k15_h_p25", p25_75[0])
        _add_loo("nbr_k15_h_p75", p25_75[1])
        _add_loo("nbr_k15_h_idw", (h15 * w15).sum(axis=1) / w15.sum(axis=1))

        # Similar-area neighbor height (among K nearest clean known buildings, ratio in [0.4, 2.5])
        ratio = a_k / np.maximum(fp_area[:, None], 1.0)
        sim = (ratio >= 0.4) & (ratio <= 2.5)
        sim_h = np.where(sim, h_k, np.nan)
        _add_loo("nbr_sim_area_h_med", _row_nanmedian(sim_h))
        _add_loo("nbr_sim_area_n", sim.sum(axis=1))

        # Same-OSM-kind nearest 5 known-height buildings (excluding self + same-structure overlap)
        same_k_dist = np.full(n, np.nan, dtype=np.float32)
        same_k_h = np.full(n, np.nan, dtype=np.float32)
        kind_int = kind_id.astype(np.int32)
        for kv in np.unique(kind_int):
            k_sub = known_idx[kind_int[known_idx] == kv]
            if len(k_sub) < 10:
                continue
            q_sub = np.flatnonzero(kind_int == kv)
            sub_tree = cKDTree(pts_xy[k_sub])
            kk = min(5, len(k_sub) - 1)
            kq = min(len(k_sub), kk + 3)
            ds, isub = sub_tree.query(pts_xy[q_sub], k=kq, workers=-1)
            if kq == 1:
                ds = ds[:, None]
                isub = isub[:, None]
            orig_s = k_sub[isub]
            ns = orig_s != q_sub[:, None]
            for li, gi in enumerate(q_sub.tolist()):
                bad_set = excl_map.get(gi)
                if bad_set:
                    for j in range(kq):
                        if int(orig_s[li, j]) in bad_set:
                            ns[li, j] = False
            os_ord = np.argsort(~ns, axis=1, kind="stable")[:, :kk]
            rr = np.arange(len(q_sub))[:, None]
            ds_k = ds[rr, os_ord]
            os_k = orig_s[rr, os_ord]
            vs_k = ns[rr, os_ord]

            short_s = np.flatnonzero(~vs_k[:, -1])
            if len(short_s) > 0:
                kq_big = min(len(k_sub), kk + 1 + max_excl)
                db, ib = sub_tree.query(pts_xy[q_sub[short_s]], k=kq_big, workers=-1)
                if kq_big == 1:
                    db = db[:, None]
                    ib = ib[:, None]
                ob = k_sub[ib]
                for loc_j, li in enumerate(short_s.tolist()):
                    gi = int(q_sub[li])
                    bad_set = excl_map.get(gi, set())
                    pd, po = [], []
                    for j in range(kq_big):
                        cand = int(ob[loc_j, j])
                        if cand != gi and cand not in bad_set:
                            pd.append(db[loc_j, j])
                            po.append(cand)
                            if len(po) == kk:
                                break
                    mp = len(po)
                    if mp > 0:
                        ds_k[li, :mp] = pd
                        os_k[li, :mp] = po
                        vs_k[li, :mp] = True
                    if mp < kk:
                        vs_k[li, mp:] = False

            assert not np.any(vs_k & (os_k == q_sub[:, None])), "Self-leakage in same-kind LOO!"
            all_ok = vs_k.all(axis=1)
            if np.any(all_ok):
                same_k_dist[q_sub[all_ok]] = ds_k[all_ok].mean(axis=1).astype(np.float32)
                same_k_h[q_sub[all_ok]] = np.median(target_h[os_k[all_ok]], axis=1).astype(np.float32)
            part_ok = (~all_ok) & vs_k.any(axis=1)
            if np.any(part_ok):
                same_k_dist[q_sub[part_ok]] = np.nanmean(
                    np.where(vs_k[part_ok], ds_k[part_ok], np.nan), axis=1
                ).astype(np.float32)
                same_k_h[q_sub[part_ok]] = _row_nanmedian(
                    np.where(vs_k[part_ok], target_h[os_k[part_ok]], np.nan)
                )
        _add_loo("nbr_same_kind_k5_dist_m", same_k_dist)
        _add_loo("nbr_same_kind_k5_h_med", same_k_h)
    else:
        for name in (
            "nbr_k1_dist_m", "nbr_k1_h", "nbr_k5_dist_mean_m", "nbr_k5_dist_med_m",
            "nbr_k5_h_med", "nbr_k5_h_mean", "nbr_k5_h_std", "nbr_k5_h_idw",
            "nbr_k15_dist_mean_m", "nbr_k15_h_med", "nbr_k15_h_mean", "nbr_k15_h_std",
            "nbr_k15_h_p25", "nbr_k15_h_p75", "nbr_k15_h_idw",
            "nbr_sim_area_h_med", "nbr_sim_area_n",
            "nbr_same_kind_k5_dist_m", "nbr_same_kind_k5_h_med",
        ):
            _add_loo(name, np.full(n, np.nan, dtype=np.float32))

    # 3. Strictly leak-free 5-fold 1 km spatial-block out-of-fold neighbor height features
    blk_feats = compute_fold_known_neighbors(
        pts_xy=pts_xy,
        target_h=target_h,
        known_mask=known_mask,
        fold_ids=spatial_fold_5,
        kind_id=kind_id,
    )
    out.update(blk_feats)
    target_nbr_blk_names = list(blk_feats.keys())

    _log(
        t0,
        f"Spatial density, LOO & 5-fold block-OOF neighbor context extracted "
        f"({len(known_idx):,} known-height refs, {len(out)} features)",
    )
    return out, target_nbr_loo_names, target_nbr_blk_names, ctx_meta


def _audit_metrics(pred: np.ndarray, gt: np.ndarray, mask: np.ndarray) -> dict[str, Any]:
    total = int(mask.sum())
    ok = mask & np.isfinite(pred) & np.isfinite(gt) & (gt > 0)
    n_cov = int(ok.sum())
    if n_cov == 0:
        return {"n_total": total, "n_cov": 0, "cov_pct": 0.0}
    p = pred[ok].astype(np.float64)
    y = gt[ok].astype(np.float64)
    err = p - y
    abs_err = np.abs(err)
    rel_err = err / y
    abs_rel = np.abs(rel_err)
    corr = (
        float(np.corrcoef(p, y)[0, 1])
        if n_cov >= 3 and np.std(p) > 0 and np.std(y) > 0
        else float("nan")
    )
    return {
        "n_total": total,
        "n_cov": n_cov,
        "cov_pct": round(100.0 * n_cov / max(total, 1), 2),
        "medae_m": round(float(np.median(abs_err)), 2),
        "medre_pct": round(100.0 * float(np.median(abs_rel)), 2),
        "bias_m": round(float(np.median(err)), 2),
        "bias_pct": round(100.0 * float(np.median(rel_err)), 2),
        "mae_m": round(float(np.mean(abs_err)), 2),
        "pearson_r": round(corr, 3) if math.isfinite(corr) else None,
    }


def run_audit(
    sources: np.ndarray,
    target_h: np.ndarray,
    is_thin: np.ndarray,
    storey_h: np.ndarray,
    feats: dict[str, np.ndarray],
    aux: dict[str, np.ndarray],
) -> dict[str, Any]:
    """Compute and print comprehensive source audit table."""
    overture_fl_h = np.where(
        np.isfinite(aux["overture_num_floors"]),
        aux["overture_num_floors"] * storey_h + 1.0,
        np.nan,
    ).astype(np.float32)

    candidates: list[tuple[str, np.ndarray, bool]] = [
        ("GBA LoD1 (best IoU)", feats["gba_h"], True),
        ("GBA LoD1 (area-wtd)", feats["gba_h_wmean"], True),
        ("Google 2.5D p80 (p>0.4)", feats["google_h_p80_p40"], True),
        ("Google 2.5D p50 (p>0.4)", feats["google_h_p50_p40"], True),
        ("Google 2.5D p90 (p>0.4)", feats["google_h_p90_p40"], True),
        ("Google 2.5D p80 (all px)", feats["google_h_p80"], True),
        ("Overture height [OSM]", aux["overture_height"], False),
        ("Overture floors*h+1 [OSM]", overture_fl_h, False),
        ("DSM - DTM (center)", feats["dsm_dtm_center"], True),
        ("DSM - DTM (bbox max)", feats["dsm_dtm_max"], True),
    ]

    gt_strata = [
        ("hdb", sources == "hdb"),
        ("osm_levels", sources == "osm_levels"),
        ("osm_height", sources == "osm_height"),
        ("ALL_GT", np.isin(sources, GT_SOURCES)),
    ]
    unmapped_mask = np.isin(sources, UNMAPPED_SOURCES)
    guess_mask = sources == "guess"
    sat_mask = sources == "satellite"
    unmapped_solid = unmapped_mask & (~is_thin)

    audit: dict[str, Any] = {
        "counts_by_source": dict(collections.Counter(sources.tolist())),
        "unmapped_total": int(unmapped_mask.sum()),
        "unmapped_solid": int(unmapped_solid.sum()),
        "sources": {},
    }

    print("\n" + "=" * 112)
    print("HEIGHT SOURCE AUDIT vs GROUND TRUTH (hdb, osm_levels, osm_height) & UNMAPPED COVERAGE")
    print("=" * 112)
    hdr = (
        f"{'Source':<26} {'Stratum':<11} {'N_cov':>7} {'Cov%':>6} "
        f"{'MedAE(m)':>8} {'MedRE%':>7} {'Bias(m)':>8} {'Bias%':>7} {'r':>6}"
    )
    print(hdr)
    print("-" * 112)

    for label, arr, is_indep in candidates:
        s_res: dict[str, Any] = {"independent": is_indep, "gt": {}}
        for s_name, mask in gt_strata:
            m = _audit_metrics(arr, target_h, mask)
            s_res["gt"][s_name] = m
            if m["n_cov"] > 0:
                r_str = f"{m['pearson_r']:6.3f}" if m["pearson_r"] is not None else "   n/a"
                print(
                    f"{label:<26} {s_name:<11} {m['n_cov']:7d} {m['cov_pct']:6.1f} "
                    f"{m['medae_m']:8.2f} {m['medre_pct']:7.1f} "
                    f"{m['bias_m']:+8.2f} {m['bias_pct']:+7.1f} {r_str}"
                )
            else:
                print(
                    f"{label:<26} {s_name:<11} {0:7d} {0.0:6.1f} "
                    f"{'-':>8} {'-':>7} {'-':>8} {'-':>7} {'-':>6}"
                )

        u_cov = int((unmapped_mask & np.isfinite(arr)).sum())
        g_cov = int((guess_mask & np.isfinite(arr)).sum())
        st_cov = int((sat_mask & np.isfinite(arr)).sum())
        us_cov = int((unmapped_solid & np.isfinite(arr)).sum())
        s_res["unmapped_coverage"] = {
            "unmapped_n": u_cov,
            "unmapped_pct": round(100.0 * u_cov / max(int(unmapped_mask.sum()), 1), 2),
            "unmapped_solid_n": us_cov,
            "unmapped_solid_pct": round(100.0 * us_cov / max(int(unmapped_solid.sum()), 1), 2),
            "guess_n": g_cov,
            "guess_pct": round(100.0 * g_cov / max(int(guess_mask.sum()), 1), 2),
            "satellite_n": st_cov,
            "satellite_pct": round(100.0 * st_cov / max(int(sat_mask.sum()), 1), 2),
        }
        audit["sources"][label] = s_res
        print("-" * 112)

    print("\nUNMAPPED BUILDINGS COVERAGE SUMMARY (guess + satellite)")
    print("-" * 100)
    print(
        f"{'Source':<38} {'Unmapped':>10} {'Cov%':>7} {'SolidCov%':>10} "
        f"{'Guess%':>8} {'Sat%':>8}"
    )
    print("-" * 100)
    for label, _, _ in candidates:
        u = audit["sources"][label]["unmapped_coverage"]
        print(
            f"{label:<38} {u['unmapped_n']:10d} {u['unmapped_pct']:7.1f} "
            f"{u['unmapped_solid_pct']:10.1f} {u['guess_pct']:8.1f} {u['satellite_pct']:8.1f}"
        )

    has_gba = np.isfinite(feats["gba_h"])
    has_g40 = np.isfinite(feats["google_h_p80_p40"])
    has_gall = np.isfinite(feats["google_h_p80"])
    has_dsm = np.isfinite(feats["dsm_dtm_center"])
    has_ov_sem = (feats["overture_subtype_id"] >= 0) | (feats["overture_class_id"] >= 0)
    has_ov_any_h = np.isfinite(aux["overture_height"]) | np.isfinite(aux["overture_num_floors"])

    combos = {
        "GBA OR Google(p>0.4)": has_gba | has_g40,
        "GBA AND Google(p>0.4)": has_gba & has_g40,
        "GBA OR Google(p>0.4) OR DSM-DTM": has_gba | has_g40 | has_dsm,
        "GBA OR Google(all) OR DSM-DTM": has_gba | has_gall | has_dsm,
        "Overture subtype/class present": has_ov_sem,
        "Overture height/floors [OSM] present": has_ov_any_h,
    }
    audit["unmapped_combined_coverage"] = {}
    print("-" * 100)
    for cname, cmask in combos.items():
        un = int((unmapped_mask & cmask).sum())
        up = 100.0 * un / max(int(unmapped_mask.sum()), 1)
        us = 100.0 * int((unmapped_solid & cmask).sum()) / max(int(unmapped_solid.sum()), 1)
        gp = 100.0 * int((guess_mask & cmask).sum()) / max(int(guess_mask.sum()), 1)
        sp = 100.0 * int((sat_mask & cmask).sum()) / max(int(sat_mask.sum()), 1)
        audit["unmapped_combined_coverage"][cname] = {
            "unmapped_n": un,
            "unmapped_pct": round(up, 2),
            "unmapped_solid_pct": round(us, 2),
            "guess_pct": round(gp, 2),
            "satellite_pct": round(sp, 2),
        }
        print(f"{cname:<38} {un:10d} {up:7.1f} {us:10.1f} {gp:8.1f} {sp:8.1f}")
    print("=" * 100 + "\n")
    return audit


def build_features(region: str) -> tuple[pathlib.Path, pathlib.Path]:
    t0 = time.time()
    raw_dir = ROOT / "data" / "raw" / region
    out_dir = ROOT / "data" / "heights" / region
    out_dir.mkdir(parents=True, exist_ok=True)

    _log(t0, f"Starting height feature extraction for region='{region}'")
    props, fp_geoms = _load_footprints(region)
    n = len(fp_geoms)
    fp_area = shapely.area(fp_geoms)
    pts_geom = shapely.point_on_surface(fp_geoms)
    pts_xy = np.column_stack([shapely.get_x(pts_geom), shapely.get_y(pts_geom)])
    spatial_block_1km, spatial_fold_5 = compute_spatial_blocks(pts_xy, block_m=1000.0)

    bb = shapely.bounds(fp_geoms)
    to_ll = Transformer.from_crs(3414, 4326, always_xy=True)
    to_svy = Transformer.from_crs(4326, 3414, always_xy=True)
    wgs_bbox = to_ll.transform_bounds(
        float(bb[:, 0].min()) - 60.0,
        float(bb[:, 1].min()) - 60.0,
        float(bb[:, 2].max()) + 60.0,
        float(bb[:, 3].max()) + 60.0,
    )
    occ_mask = _build_wgs_occupancy_mask(fp_geoms, to_ll, wgs_bbox, cell_deg=0.005)
    _log(t0, f"Loaded {n:,} footprints from data/rt/{region}/footprints.jsonl")

    # Targets & identifiers (kept strictly outside feature matrix X)
    building_idx = np.array([int(p["i"]) for p in props], dtype=np.int32)
    building_id = np.array([str(p["o"]) for p in props])
    target_h = np.array([float(p["h"]) for p in props], dtype=np.float32)
    target_levels = np.array(
        [float(p["l"]) if p.get("l") is not None else np.nan for p in props],
        dtype=np.float32,
    )
    sources = np.array([str(p["s"]) for p in props])
    source_vocab = sorted(set(sources.tolist()))
    src_map = {s: i for i, s in enumerate(source_vocab)}
    source_id = np.array([src_map[s] for s in sources], dtype=np.int8)
    is_gt = np.isin(sources, GT_SOURCES)
    is_unmapped = np.isin(sources, UNMAPPED_SOURCES)
    is_thin = np.array([bool(p.get("thin")) for p in props], dtype=bool)
    is_checked = np.array([bool(p.get("c")) for p in props], dtype=bool)

    # Extract each feature group
    feats: dict[str, np.ndarray] = {}
    groups: dict[str, list[str]] = {}
    source_meta: dict[str, Any] = {}

    gba_feats, gba_meta = extract_gba(raw_dir, fp_geoms, fp_area, wgs_bbox, occ_mask, to_svy, t0)
    feats.update(gba_feats)
    groups["gba"] = list(gba_feats.keys())
    source_meta["gba"] = gba_meta

    ov_safe, ov_aux, ov_meta = extract_overture(
        raw_dir, fp_geoms, fp_area, wgs_bbox, occ_mask, to_svy, t0
    )
    feats.update(ov_safe)
    groups["overture_semantic"] = list(ov_safe.keys())
    source_meta["overture"] = ov_meta

    goog_feats, goog_meta = extract_google_25d(
        raw_dir, fp_geoms, fp_area, is_thin, pts_xy, t0
    )
    feats.update(goog_feats)
    groups["google_25d"] = list(goog_feats.keys())
    source_meta["google_25d"] = goog_meta

    dsm_feats, dsm_meta = extract_dsm_dtm(raw_dir, fp_geoms, pts_xy, t0)
    feats.update(dsm_feats)
    groups["dsm_dtm"] = list(dsm_feats.keys())
    source_meta["dsm_dtm"] = dsm_meta

    lu_feats, lu_meta = extract_landuse(raw_dir, fp_geoms, pts_geom, to_svy, t0)
    feats.update(lu_feats)
    groups["osm_landuse"] = list(lu_feats.keys())
    source_meta["osm_landuse"] = lu_meta

    geom_feats, geom_meta = extract_geometry_and_metadata(props, fp_geoms, fp_area, pts_xy, t0)
    feats.update(geom_feats)
    groups["geometry_and_meta"] = list(geom_feats.keys())
    source_meta["geometry_and_meta"] = geom_meta

    ctx_feats, target_nbr_loo_names, target_nbr_blk_names, ctx_meta = extract_spatial_context(
        fp_geoms=fp_geoms,
        pts_xy=pts_xy,
        fp_area=fp_area,
        target_h=target_h,
        is_gt=is_gt,
        is_thin=is_thin,
        kind_id=geom_feats["osm_kind_id"],
        gba_h=gba_feats["gba_h"],
        google_h=goog_feats["google_h_p80_p40"],
        spatial_fold_5=spatial_fold_5,
        t0=t0,
    )
    feats.update(ctx_feats)
    target_nbr_all = set(target_nbr_loo_names) | set(target_nbr_blk_names)
    groups["spatial_density_and_source_nbr"] = [
        k for k in ctx_feats.keys() if k not in target_nbr_all
    ]
    groups["spatial_known_height_nbr_loo"] = target_nbr_loo_names
    groups["spatial_known_height_nbr_block_oof"] = target_nbr_blk_names
    source_meta["spatial_context"] = {
        **ctx_meta,
        "block_size_m": 1000,
        "n_unique_blocks": int(len(np.unique(spatial_block_1km))),
        "fold_5_counts": {int(f): int((spatial_fold_5 == f).sum()) for f in range(5)},
        "fold_5_gt_counts": {
            int(f): int((is_gt & (~is_thin) & (spatial_fold_5 == f)).sum()) for f in range(5)
        },
    }

    # Cross-source agreement & availability features
    gba_h = feats["gba_h"]
    goog_h = feats["google_h_p80_p40"]
    dsm_h = feats["dsm_dtm_center"]
    cross_feats = {
        "diff_gba_google": (gba_h - goog_h).astype(np.float32),
        "ratio_gba_google": (gba_h / np.maximum(goog_h, 1.0)).astype(np.float32),
        "diff_gba_dsmdtm": (gba_h - dsm_h).astype(np.float32),
        "diff_google_dsmdtm": (goog_h - dsm_h).astype(np.float32),
        "mean_gba_google": (0.5 * (gba_h + goog_h)).astype(np.float32),
        "n_height_sources_avail": (
            np.isfinite(gba_h).astype(np.float32)
            + np.isfinite(goog_h).astype(np.float32)
            + np.isfinite(dsm_h).astype(np.float32)
        ),
    }
    feats.update(cross_feats)
    groups["cross_source"] = list(cross_feats.keys())

    # Assemble compact float32 matrix X
    feature_names = list(feats.keys())
    X = np.column_stack([feats[k].astype(np.float32, copy=False) for k in feature_names])
    assert X.shape == (n, len(feature_names))

    # Audit against ground truth & unmapped buildings
    audit = run_audit(
        sources=sources,
        target_h=target_h,
        is_thin=is_thin,
        storey_h=geom_feats["osm_storey_h"],
        feats=feats,
        aux=ov_aux,
    )

    npz_path = out_dir / "features.npz"
    meta_path = out_dir / "features_meta.json"

    np.savez_compressed(
        npz_path,
        X=X,
        feature_names=np.array(feature_names),
        building_idx=building_idx,
        building_id=building_id,
        target_h=target_h,
        target_levels=target_levels,
        source_id=source_id,
        source_vocab=np.array(source_vocab),
        is_ground_truth=is_gt,
        is_unmapped=is_unmapped,
        is_thin=is_thin,
        is_checked=is_checked,
        cx=pts_xy[:, 0].astype(np.float32),
        cy=pts_xy[:, 1].astype(np.float32),
        spatial_block_1km=spatial_block_1km,
        spatial_fold_5=spatial_fold_5,
        **ov_aux,
    )

    meta_doc = {
        "region": region,
        "n_buildings": n,
        "n_features": len(feature_names),
        "feature_names": feature_names,
        "categorical_features": [
            "gba_src_id",
            "overture_subtype_id",
            "overture_class_id",
            "osm_kind_id",
        ],
        "feature_groups": groups,
        "source_vocab": source_vocab,
        "gt_sources": list(GT_SOURCES),
        "unmapped_sources": list(UNMAPPED_SOURCES),
        "leakage_notes": {
            "overture_height_and_floors": (
                "Stored outside X (in aux arrays overture_height, overture_num_floors) because "
                "all values in Singapore have dataset == 'OpenStreetMap'. Do NOT feed "
                "OSM-sourced Overture height/floors into models trained on osm_height/osm_levels."
            ),
            "spatial_known_height_nbr_loo": (
                "Computed strictly leave-one-out excluding both self and any overlapping (>1 m2) "
                "or co-located (<1 m) stacked building:part polygon. Use for in-fill prediction "
                "or building-level CV; for spatial block CV, exclude this group and use "
                "`spatial_known_height_nbr_block_oof` or recompute with `compute_fold_known_neighbors`."
            ),
            "spatial_known_height_nbr_block_oof": (
                "Computed strictly out-of-fold over `spatial_fold_5` (1 km non-adjacent Latin-square "
                "blocks `(bx + 2*by) % 5`). Every building queries only known-height buildings in "
                "other spatial folds (`spatial_fold_5 != f`), giving zero block leakage in 5-fold spatial CV."
            ),
        },
        "source_meta": source_meta,
        "audit": audit,
        "elapsed_sec": round(time.time() - t0, 2),
    }
    meta_path.write_text(json.dumps(meta_doc, indent=2), encoding="utf-8")

    _log(
        t0,
        f"Saved {npz_path.relative_to(ROOT)} ({npz_path.stat().st_size / 1e6:.2f} MB, "
        f"X={X.shape}) and {meta_path.relative_to(ROOT)}",
    )
    return npz_path, meta_path


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--region", default="singapore")
    args = ap.parse_args()
    build_features(args.region)


if __name__ == "__main__":
    main()
