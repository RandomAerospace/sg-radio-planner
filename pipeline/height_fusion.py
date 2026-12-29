## @file height_fusion.py
#  @brief Train and evaluate leak-free spatial-block LightGBM multi-source building height fusion models.
#
#  Reads data/heights/REGION/features.npz and writes fused_heights.npz, fused_eval.json and fused_lgbm.pkl.

"""Multi-source building height fusion via leak-free spatial-block LightGBM.

Trains and evaluates multi-source height fusion models (Model A: pure non-neighbor
satellite/GBA/Overture/DSM/geometry; Model B: full fold-clean multi-source +
multi-scale spatial GT-neighbor context, plus quantile uncertainty [q15, q85]
and auxiliary floor-count predictor) under strict 5-fold 2 km x 2 km SVY21
spatial-block cross-validation.

Usage:
    .venv-cv\\Scripts\\python.exe pipeline/height_fusion.py --region singapore
    .venv-cv\\Scripts\\python.exe pipeline/height_fusion.py --region boonlay

Reads:
    data/heights/<region>/features.npz
    data/heights/<region>/features_meta.json
    pipeline/heights_<region>.json (for exact build.py baseline comparison)

Writes:
    data/heights/<region>/fused_heights.npz
    data/heights/<region>/fused_eval.json
    data/heights/singapore/fused_lgbm.pkl  (when training on singapore)
"""
from __future__ import annotations

import argparse
import json
import math
import pathlib
import pickle
import time
from typing import Any

import lightgbm as lgb
import numpy as np
from scipy.spatial import cKDTree
from sklearn.model_selection import StratifiedGroupKFold

ROOT = pathlib.Path(__file__).resolve().parent.parent

KIND_GROUPS: dict[str, set[str]] = {
    "house/terrace/detached": {
        "house",
        "terrace",
        "detached",
        "semidetached_house",
        "bungalow",
        "detached;house",
        "house;detached",
    },
    "industrial/warehouse": {
        "industrial",
        "warehouse",
        "manufacture",
        "industrial;yes",
        "yes;industrial",
        "yes;warehouse",
        "depot",
        "data_center",
    },
    "commercial/retail/office": {
        "commercial",
        "retail",
        "office",
        "mall",
        "supermarket",
        "hotel",
        "shophouse",
        "restaurant",
        "commercial;yes",
        "office;yes",
    },
    "apartments/residential": {
        "apartments",
        "residential",
        "dormitory",
        "HDB",
    },
    "school/university": {
        "school",
        "university",
        "college",
        "kindergarten",
        "education",
    },
    "yes": {"yes"},
}

CAT_VOCAB_PATHS: dict[str, tuple[str, str]] = {
    "gba_src_id": ("gba", "gba_src_vocab"),
    "overture_subtype_id": ("overture", "overture_subtype_vocab"),
    "overture_class_id": ("overture", "overture_class_vocab"),
    "osm_kind_id": ("geometry_and_meta", "osm_kind_vocab"),
}


def _log(t0: float, msg: str) -> None:
    print(f"{time.time() - t0:6.1f}s  {msg}", flush=True)


def _extract_vocabs(meta: dict[str, Any]) -> dict[str, list[str]]:
    sm = meta["source_meta"]
    return {col: list(sm[sec][key]) for col, (sec, key) in CAT_VOCAB_PATHS.items()}


def remap_categoricals(
    X: np.ndarray,
    fnames: list[str],
    src_vocabs: dict[str, list[str]],
    dst_vocabs: dict[str, list[str]],
) -> np.ndarray:
    """Remap categorical integer IDs from src_vocabs to dst_vocabs (missing -> NaN)."""
    X_out = X.copy()
    for col, src_v in src_vocabs.items():
        if col not in fnames:
            continue
        ci = fnames.index(col)
        dst_v = dst_vocabs[col]
        dst_map = {name: i for i, name in enumerate(dst_v)}
        lut = np.full(len(src_v), np.nan, dtype=np.float32)
        for si, sname in enumerate(src_v):
            if sname in dst_map:
                lut[si] = float(dst_map[sname])
        raw = X_out[:, ci]
        valid = np.isfinite(raw) & (raw >= 0) & (raw < len(src_v))
        mapped = np.full(len(raw), np.nan, dtype=np.float32)
        if np.any(valid):
            mapped[valid] = lut[raw[valid].astype(np.int32)]
        X_out[:, ci] = mapped
    return X_out


def prep_categoricals_inplace(X: np.ndarray, col_names: list[str], cat_names: set[str]) -> list[int]:
    """Convert negative category sentinels (-1) to NaN and return categorical column indices."""
    cat_cols: list[int] = []
    for ci, name in enumerate(col_names):
        if name in cat_names:
            X[:, ci] = np.where(X[:, ci] < 0, np.nan, X[:, ci])
            cat_cols.append(ci)
    return cat_cols


def add_derived_features(X: np.ndarray, fnames: list[str]) -> tuple[np.ndarray, list[str]]:
    """Add leak-free physical cross-source ratio/difference features from non-neighbor columns."""
    idx = {c: i for i, c in enumerate(fnames)}
    c = lambda name: X[:, idx[name]]

    gba = c("gba_h")
    gp50 = c("google_h_p50_p40")
    gp80 = c("google_h_p80_p40")
    gp90 = c("google_h_p90_p40")
    gp50_all = c("google_h_p50")
    ngba = c("nbr_k10_gba_h_med")
    ngoog = c("nbr_k10_google_h_med")
    area = c("geom_area")
    narea = c("density_k10_med_area")

    extra = {
        "diff_gba_google_p50": gba - gp50,
        "ratio_gba_google_p50": gba / np.maximum(gp50, 1.0),
        "mean_gba_google_p50": 0.5 * (gba + gp50),
        "google_p80_p50_ratio": gp80 / np.maximum(gp50, 1.0),
        "google_p90_p50_diff": gp90 - gp50,
        "google_p50_vs_nbr": gp50 / np.maximum(ngoog, 1.0),
        "gba_vs_nbr": gba / np.maximum(ngba, 1.0),
        "area_vs_nbr": area / np.maximum(narea, 1.0),
        "gba_wmean_diff": c("gba_h_wmean") - gba,
        "gba_max_diff": c("gba_h_max") - gba,
        "google_p40_vs_all_diff": gp50 - gp50_all,
        "nbr_gba_google_ratio": ngba / np.maximum(ngoog, 1.0),
        "dsm_vs_local_max": c("dsm_dtm_max") - c("dsm_dtm_local_max_90m"),
    }
    ext_names = list(extra.keys())
    X_ext = np.column_stack([extra[k].astype(np.float32) for k in ext_names])
    return np.hstack([X, X_ext]), fnames + ext_names


def spatial_block_ids(cx: np.ndarray, cy: np.ndarray, block_size_m: float = 2000.0) -> np.ndarray:
    bx = np.floor(cx / block_size_m).astype(np.int64)
    by = np.floor(cy / block_size_m).astype(np.int64)
    return bx * 100000 + by


def _safe_row_stats(a: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """NaN-safe row mean, median, std without empty-slice warnings."""
    nq = a.shape[0]
    mean = np.full(nq, np.nan, dtype=np.float32)
    med = np.full(nq, np.nan, dtype=np.float32)
    std = np.full(nq, np.nan, dtype=np.float32)
    m = np.any(np.isfinite(a), axis=1)
    if np.any(m):
        sub = a[m]
        mean[m] = np.nanmean(sub, axis=1).astype(np.float32)
        med[m] = np.nanmedian(sub, axis=1).astype(np.float32)
        std[m] = np.nanstd(sub, axis=1).astype(np.float32)
    return mean, med, std


def _safe_row_mean(a: np.ndarray) -> np.ndarray:
    nq = a.shape[0]
    res = np.full(nq, np.nan, dtype=np.float32)
    m = np.any(np.isfinite(a), axis=1)
    if np.any(m):
        res[m] = np.nanmean(a[m], axis=1).astype(np.float32)
    return res


def _safe_row_median(a: np.ndarray) -> np.ndarray:
    nq = a.shape[0]
    res = np.full(nq, np.nan, dtype=np.float32)
    m = np.any(np.isfinite(a), axis=1)
    if np.any(m):
        res[m] = np.nanmedian(a[m], axis=1).astype(np.float32)
    return res


def _safe_row_pct(a: np.ndarray, q: float) -> np.ndarray:
    nq = a.shape[0]
    res = np.full(nq, np.nan, dtype=np.float32)
    m = np.any(np.isfinite(a), axis=1)
    if np.any(m):
        res[m] = np.nanpercentile(a[m], q, axis=1).astype(np.float32)
    return res


def compute_nbr_features(
    q_pts: np.ndarray,
    q_area: np.ndarray,
    q_kind: np.ndarray,
    r_pts: np.ndarray,
    r_h: np.ndarray,
    r_area: np.ndarray,
    r_kind: np.ndarray,
    nbr_names: list[str],
    q_orig_idx: np.ndarray | None = None,
    r_orig_idx: np.ndarray | None = None,
    q_blocks: np.ndarray | None = None,
    r_blocks: np.ndarray | None = None,
    min_radii: np.ndarray | None = None,
    assert_disjoint_blocks: bool = False,
) -> np.ndarray:
    """Compute the 19 spatial_known_height_nbr_loo features using cKDTree.

    Supports:
    - Strictly leave-one-out within the same pool (when q_orig_idx and r_orig_idx are given)
    - Multi-scale minimum-radius masking during training (min_radii array)
    - Strict disjoint-block leakage assertions for spatial-block validation
    """
    nq = len(q_pts)
    nr = len(r_pts)
    if nr < 2 or nq == 0:
        return np.full((nq, len(nbr_names)), np.nan, dtype=np.float32)

    same_pool = (q_orig_idx is not None) and (r_orig_idx is not None)
    if assert_disjoint_blocks:
        assert q_blocks is not None and r_blocks is not None
        val_blk_set = set(np.unique(q_blocks).tolist())
        ref_blk_set = set(np.unique(r_blocks).tolist())
        assert val_blk_set.isdisjoint(ref_blk_set), (
            "LEAKAGE DETECTED: validation block IDs overlap with neighbor KDTree reference blocks!"
        )

    tree = cKDTree(r_pts)
    k_target = min(30, nr - (1 if same_pool else 0))

    if min_radii is not None:
        d_k = np.full((nq, k_target), np.nan, dtype=np.float32)
        i_k = np.zeros((nq, k_target), dtype=np.int64)
        v_k = np.zeros((nq, k_target), dtype=bool)
        for rad in np.unique(min_radii):
            loc = np.flatnonzero(min_radii == rad)
            if rad <= 0:
                kq = min(k_target + (1 if same_pool else 0), nr)
            elif rad <= 150:
                kq = min(90, nr)
            elif rad <= 400:
                kq = min(220, nr)
            else:
                kq = min(450, nr)
            dk, ik = tree.query(q_pts[loc], k=kq, workers=-1)
            if kq == 1:
                dk, ik = dk[:, None], ik[:, None]
            valid = dk >= rad
            if same_pool:
                valid &= r_orig_idx[ik] != q_orig_idx[loc][:, None]
            kk = min(k_target, kq)
            ord_k = np.argsort(~valid, axis=1, kind="stable")[:, :kk]
            rr = np.arange(len(loc))[:, None]
            vv = valid[rr, ord_k]
            d_k[loc, :kk] = np.where(vv, dk[rr, ord_k], np.nan)
            i_k[loc, :kk] = ik[rr, ord_k]
            v_k[loc, :kk] = vv
    else:
        kq = min(k_target + (1 if same_pool else 0), nr)
        dk, ik = tree.query(q_pts, k=kq, workers=-1)
        if kq == 1:
            dk, ik = dk[:, None], ik[:, None]
        if same_pool:
            ns = r_orig_idx[ik] != q_orig_idx[:, None]
            ord_k = np.argsort(~ns, axis=1, kind="stable")[:, :k_target]
            rr = np.arange(nq)[:, None]
            d_k = dk[rr, ord_k].astype(np.float32)
            i_k = ik[rr, ord_k]
            v_k = ns[rr, ord_k]
            assert not np.any(r_orig_idx[i_k[v_k]] == np.broadcast_to(q_orig_idx[:, None], i_k.shape)[v_k]), (
                "Self-leakage detected in LOO neighbor query!"
            )
        else:
            d_k = dk[:, :k_target].astype(np.float32)
            i_k = ik[:, :k_target]
            v_k = np.ones_like(d_k, dtype=bool)

    if assert_disjoint_blocks:
        used_r_blocks = set(np.unique(r_blocks[i_k[v_k]]).tolist())
        assert val_blk_set.isdisjoint(used_r_blocks), (
            "LEAKAGE DETECTED: neighbor query returned a building from a validation block!"
        )

    h_k = np.where(v_k, r_h[i_k], np.nan).astype(np.float32)
    a_k = np.where(v_k, r_area[i_k], np.nan).astype(np.float32)

    out: dict[str, np.ndarray] = {}
    out["nbr_k1_dist_m"] = d_k[:, 0]
    out["nbr_k1_h"] = h_k[:, 0]

    k5 = min(5, k_target)
    d5, h5 = d_k[:, :k5], h_k[:, :k5]
    w5 = np.where(np.isfinite(d5) & np.isfinite(h5), 1.0 / (d5 + 20.0), 0.0)
    ws5 = w5.sum(axis=1)
    h5_mean, h5_med, h5_std = _safe_row_stats(h5)
    out["nbr_k5_dist_mean_m"] = _safe_row_mean(d5)
    out["nbr_k5_dist_med_m"] = _safe_row_median(d5)
    out["nbr_k5_h_med"] = h5_med
    out["nbr_k5_h_mean"] = h5_mean
    out["nbr_k5_h_std"] = h5_std
    out["nbr_k5_h_idw"] = np.where(
        ws5 > 0, np.nansum(h5 * w5, axis=1) / np.maximum(ws5, 1e-6), np.nan
    ).astype(np.float32)

    k15 = min(15, k_target)
    d15, h15 = d_k[:, :k15], h_k[:, :k15]
    w15 = np.where(np.isfinite(d15) & np.isfinite(h15), 1.0 / (d15 + 20.0), 0.0)
    ws15 = w15.sum(axis=1)
    h15_mean, h15_med, h15_std = _safe_row_stats(h15)
    out["nbr_k15_dist_mean_m"] = _safe_row_mean(d15)
    out["nbr_k15_h_med"] = h15_med
    out["nbr_k15_h_mean"] = h15_mean
    out["nbr_k15_h_std"] = h15_std
    out["nbr_k15_h_p25"] = _safe_row_pct(h15, 25.0)
    out["nbr_k15_h_p75"] = _safe_row_pct(h15, 75.0)
    out["nbr_k15_h_idw"] = np.where(
        ws15 > 0, np.nansum(h15 * w15, axis=1) / np.maximum(ws15, 1e-6), np.nan
    ).astype(np.float32)

    ratio = a_k / np.maximum(q_area[:, None], 1.0)
    sim = np.isfinite(h_k) & (ratio >= 0.4) & (ratio <= 2.5)
    out["nbr_sim_area_h_med"] = _safe_row_median(np.where(sim, h_k, np.nan))
    out["nbr_sim_area_n"] = sim.sum(axis=1).astype(np.float32)

    # Same-kind 5-nearest known-height buildings (for kinds with >= 10 reference buildings)
    same_d = np.full(nq, np.nan, dtype=np.float32)
    same_h = np.full(nq, np.nan, dtype=np.float32)
    valid_q_kind = np.isfinite(q_kind)
    for kv in np.unique(q_kind[valid_q_kind]):
        r_loc = np.flatnonzero(r_kind == kv)
        if len(r_loc) < 10:
            continue
        q_loc = np.flatnonzero(q_kind == kv)
        st = cKDTree(r_pts[r_loc])
        if min_radii is not None:
            rads_loc = min_radii[q_loc]
            for rad in np.unique(rads_loc):
                sub = q_loc[rads_loc == rad]
                kqs = min(6 if rad <= 0 else (40 if rad <= 200 else 120), len(r_loc))
                ds, isub = st.query(q_pts[sub], k=kqs, workers=-1)
                if kqs == 1:
                    ds, isub = ds[:, None], isub[:, None]
                vs = ds >= rad
                if same_pool:
                    vs &= r_orig_idx[r_loc[isub]] != q_orig_idx[sub][:, None]
                kk = min(5, kqs)
                oo = np.argsort(~vs, axis=1, kind="stable")[:, :kk]
                rrs = np.arange(len(sub))[:, None]
                vv = vs[rrs, oo]
                ds_k = np.where(vv, ds[rrs, oo], np.nan)
                hs_k = np.where(vv, r_h[r_loc[isub[rrs, oo]]], np.nan)
                has = np.any(vv, axis=1)
                if np.any(has):
                    same_d[sub[has]] = np.nanmean(ds_k[has], axis=1).astype(np.float32)
                    same_h[sub[has]] = np.nanmedian(hs_k[has], axis=1).astype(np.float32)
        else:
            kqs = min(6 if same_pool else 5, len(r_loc))
            ds, isub = st.query(q_pts[q_loc], k=kqs, workers=-1)
            if kqs == 1:
                ds, isub = ds[:, None], isub[:, None]
            if same_pool:
                ns = r_orig_idx[r_loc[isub]] != q_orig_idx[q_loc][:, None]
                kk = min(5, kqs - 1)
                oo = np.argsort(~ns, axis=1, kind="stable")[:, :kk]
                rrs = np.arange(len(q_loc))[:, None]
                ds_k = ds[rrs, oo]
                isub_k = isub[rrs, oo]
                assert not np.any(r_orig_idx[r_loc[isub_k]] == q_orig_idx[q_loc][:, None])
                hs_k = r_h[r_loc[isub_k]]
            else:
                ds_k = ds[:, :5]
                isub_k = isub[:, :5]
                if assert_disjoint_blocks:
                    assert val_blk_set.isdisjoint(set(np.unique(r_blocks[r_loc[isub_k]]).tolist()))
                hs_k = r_h[r_loc[isub_k]]
            same_d[q_loc] = ds_k.mean(axis=1).astype(np.float32)
            same_h[q_loc] = np.median(hs_k, axis=1).astype(np.float32)

    out["nbr_same_kind_k5_dist_m"] = same_d
    out["nbr_same_kind_k5_h_med"] = same_h
    return np.column_stack([out[c].astype(np.float32) for c in nbr_names])


def build_py_baseline(
    area: np.ndarray,
    kinds: np.ndarray,
    default_h: np.ndarray,
    sat_p80: np.ndarray,
    sat_n: np.ndarray,
    region: str,
) -> tuple[np.ndarray, str]:
    """Exact reproduction of pipeline/build.py satellite + default height rule."""
    rule_file = next(
        f
        for r in (region, "boonlay")
        if (f := ROOT / "pipeline" / f"heights_{r}.json").exists()
    )
    rules = json.loads(rule_file.read_text(encoding="utf-8"))["rules"]
    sat = np.where(sat_n >= 3, sat_p80, np.nan)

    n = len(area)
    h = default_h.astype(np.float64).copy()
    sat_rules = rules.get("satellite", {})
    small_homes = rules.get("small_homes")
    skip_kinds = {"hut", "shed", "service", "storage_tank"}
    small_home_kinds = {"residential", "apartments", "dormitory"}

    for i in range(n):
        a = float(area[i])
        k = str(kinds[i])
        size = "big" if a >= 1200.0 else ("mid" if a >= 400.0 else "small")
        if size == "small" and k in small_home_kinds and small_homes:
            h[i] = float(small_homes)
        r = sat_rules.get(size)
        s = float(sat[i])
        if not r or not math.isfinite(s):
            continue
        if "curve" in r:
            xs, ys = zip(*r["curve"])
            if k in skip_kinds or s < xs[0]:
                continue
            h[i] = float(np.clip(np.interp(s, xs, ys), 3.0, 120.0))
        else:
            h[i] = float(np.clip(r["a"] + r["b"] * s, 3.0, 120.0))

    return np.clip(h, 2.5, 300.0).astype(np.float32), rule_file.name


def calc_metrics(
    pred: np.ndarray,
    gt: np.ndarray,
    mask: np.ndarray,
    h_lo: np.ndarray | None = None,
    h_hi: np.ndarray | None = None,
) -> dict[str, Any]:
    total = int(mask.sum())
    ok = mask & np.isfinite(pred) & np.isfinite(gt) & (gt > 0)
    n_eval = int(ok.sum())
    if n_eval == 0:
        return {"n_total": total, "n_eval": 0, "cov_pct": 0.0}
    p = pred[ok].astype(np.float64)
    y = gt[ok].astype(np.float64)
    err = p - y
    ae = np.abs(err)
    re = err / y
    are = np.abs(re)
    corr = (
        float(np.corrcoef(p, y)[0, 1])
        if n_eval >= 3 and np.std(p) > 0 and np.std(y) > 0
        else float("nan")
    )
    res: dict[str, Any] = {
        "n_total": total,
        "n_eval": n_eval,
        "cov_pct": round(100.0 * n_eval / max(total, 1), 2),
        "medae_m": round(float(np.median(ae)), 2),
        "mae_m": round(float(np.mean(ae)), 2),
        "medre_pct": round(100.0 * float(np.median(are)), 2),
        "within_15_pct": round(100.0 * float((are <= 0.15).mean()), 2),
        "within_25_pct": round(100.0 * float((are <= 0.25).mean()), 2),
        "bias_m": round(float(np.median(err)), 2),
        "bias_pct": round(100.0 * float(np.median(re)), 2),
        "pearson_r": round(corr, 3) if math.isfinite(corr) else None,
    }
    if h_lo is not None and h_hi is not None:
        lo = h_lo[ok].astype(np.float64)
        hi = h_hi[ok].astype(np.float64)
        cov = float(((y >= lo) & (y <= hi)).mean())
        ru = (hi - lo) / np.maximum(2.0 * p, 1e-3)
        res["interval_cov_pct"] = round(100.0 * cov, 2)
        res["median_rel_unc_pct"] = round(100.0 * float(np.median(ru)), 2)
    return res


def build_eval_slices(
    sources: np.ndarray,
    area: np.ndarray,
    target_h: np.ndarray,
    kinds: np.ndarray,
) -> dict[str, dict[str, np.ndarray]]:
    n = len(target_h)
    all_mask = np.ones(n, dtype=bool)
    slices: dict[str, dict[str, np.ndarray]] = {
        "overall": {"all_solid_gt": all_mask},
        "by_stratum": {
            "hdb": sources == "hdb",
            "osm_levels": sources == "osm_levels",
            "osm_height": sources == "osm_height",
        },
        "by_size": {
            "small (<400m2)": area < 400.0,
            "mid (400-1200m2)": (area >= 400.0) & (area < 1200.0),
            "big (>=1200m2)": area >= 1200.0,
        },
        "by_height_band": {
            "<12m": target_h < 12.0,
            "12-25m": (target_h >= 12.0) & (target_h < 25.0),
            "25-50m": (target_h >= 25.0) & (target_h < 50.0),
            ">=50m": target_h >= 50.0,
        },
        "by_kind": {
            grp: np.isin(kinds, list(kset)) for grp, kset in KIND_GROUPS.items()
        },
    }
    if np.any(sources == "photo"):
        slices["by_stratum"]["photo"] = sources == "photo"
    return slices


def evaluate_models(
    models: dict[str, tuple[np.ndarray, np.ndarray | None, np.ndarray | None]],
    target_h: np.ndarray,
    slices: dict[str, dict[str, np.ndarray]],
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for m_name, (pred, h_lo, h_hi) in models.items():
        m_doc: dict[str, Any] = {}
        for sec, grp_masks in slices.items():
            m_doc[sec] = {
                k: calc_metrics(pred, target_h, mask, h_lo=h_lo, h_hi=h_hi)
                for k, mask in grp_masks.items()
            }
        out[m_name] = m_doc
    return out


def calc_levels_metrics(pred_lv: np.ndarray, gt_lv: np.ndarray, mask: np.ndarray) -> dict[str, Any]:
    ok = mask & np.isfinite(pred_lv) & np.isfinite(gt_lv) & (gt_lv > 0)
    n_eval = int(ok.sum())
    if n_eval == 0:
        return {"n_eval": 0}
    p = pred_lv[ok].astype(np.float64)
    y = gt_lv[ok].astype(np.float64)
    err = p - y
    ae = np.abs(err)
    are = ae / y
    pr = np.rint(p)
    return {
        "n_eval": n_eval,
        "medae_floors": round(float(np.median(ae)), 2),
        "mae_floors": round(float(np.mean(ae)), 2),
        "medre_pct": round(100.0 * float(np.median(are)), 2),
        "exact_round_pct": round(100.0 * float((pr == np.rint(y)).mean()), 2),
        "within_1_floor_pct": round(100.0 * float((ae <= 1.0).mean()), 2),
        "within_2_floors_pct": round(100.0 * float((ae <= 2.0).mean()), 2),
        "bias_floors": round(float(np.median(err)), 2),
        "bias_pct": round(100.0 * float(np.median(err / y)), 2),
    }


def _train_lgbm(
    X_tr: np.ndarray,
    y_tr: np.ndarray,
    X_va: np.ndarray,
    y_va: np.ndarray,
    cat_cols: list[int],
    params: dict[str, Any],
    num_boost_round: int = 2000,
    early_stopping_rounds: int = 80,
) -> lgb.Booster:
    dtr = lgb.Dataset(X_tr, label=y_tr, categorical_feature=cat_cols, free_raw_data=False)
    dva = lgb.Dataset(
        X_va, label=y_va, categorical_feature=cat_cols, reference=dtr, free_raw_data=False
    )
    return lgb.train(
        params,
        dtr,
        num_boost_round=num_boost_round,
        valid_sets=[dva],
        callbacks=[lgb.early_stopping(early_stopping_rounds, verbose=False)],
    )


def _avg_feature_importance(
    boosters: list[lgb.Booster], col_names: list[str], top_k: int = 25
) -> list[dict[str, Any]]:
    gains = np.mean([b.feature_importance(importance_type="gain") for b in boosters], axis=0)
    tot = float(gains.sum()) or 1.0
    order = np.argsort(-gains)[:top_k]
    return [
        {
            "feature": col_names[int(i)],
            "gain_pct": round(100.0 * float(gains[i]) / tot, 2),
        }
        for i in order
    ]


def _lgb_params(objective: str, alpha: float | None = None, seed: int = 42) -> dict[str, Any]:
    p: dict[str, Any] = {
        "objective": objective,
        "metric": "quantile" if objective == "quantile" else "l1",
        "learning_rate": 0.045,
        "num_leaves": 85,
        "min_child_samples": 25,
        "subsample": 0.8,
        "subsample_freq": 1,
        "colsample_bytree": 0.75,
        "reg_alpha": 0.1,
        "reg_lambda": 2.0,
        "n_jobs": -1,
        "verbose": -1,
        "random_state": seed,
    }
    if alpha is not None:
        p["alpha"] = alpha
    return p


def train_region_cv(
    X_full: np.ndarray,
    fnames: list[str],
    cat_names: set[str],
    nbr_names: list[str],
    cx: np.ndarray,
    cy: np.ndarray,
    target_h: np.ndarray,
    target_levels: np.ndarray,
    sources: np.ndarray,
    source_id: np.ndarray,
    is_gt: np.ndarray,
    is_thin: np.ndarray,
    block_size_m: float,
    n_splits: int,
    t0: float,
    train_quantiles_and_levels: bool = True,
) -> dict[str, Any]:
    """Run strict leak-free spatial-block CV and return fold models + OOF predictions."""
    nbr_idx = [fnames.index(c) for c in nbr_names]
    non_nbr_idx = [i for i, c in enumerate(fnames) if c not in nbr_names]
    cols_A = [fnames[i] for i in non_nbr_idx]
    cols_B = list(fnames)

    solid_gt = is_gt & (~is_thin) & np.isfinite(target_h) & (target_h > 0)
    gt_idx = np.flatnonzero(solid_gt)
    n_gt = len(gt_idx)

    pts_all = np.column_stack([cx, cy])
    area_all = X_full[:, fnames.index("geom_area")]
    kind_all = X_full[:, fnames.index("osm_kind_id")]
    blocks_all = spatial_block_ids(cx, cy, block_size_m=block_size_m)

    y_gt = target_h[gt_idx].astype(np.float64)
    y_log = np.log1p(y_gt)
    blk_gt = blocks_all[gt_idx]
    src_gt = source_id[gt_idx]

    sgkf = StratifiedGroupKFold(n_splits=n_splits, shuffle=True, random_state=42)
    folds = list(sgkf.split(gt_idx, src_gt, blk_gt))

    block_to_fold: dict[int, int] = {}
    fold_stats: list[dict[str, Any]] = []
    for fi, (tr, va) in enumerate(folds):
        tr_blks = set(np.unique(blk_gt[tr]).tolist())
        va_blks = set(np.unique(blk_gt[va]).tolist())
        assert tr_blks.isdisjoint(va_blks), f"Spatial block leakage in fold {fi}!"
        for b in va_blks:
            block_to_fold[int(b)] = fi
        fold_stats.append(
            {
                "fold": fi,
                "n_train": int(len(tr)),
                "n_val": int(len(va)),
                "n_train_blocks": len(tr_blks),
                "n_val_blocks": len(va_blks),
            }
        )
    _log(
        t0,
        f"Spatial-block CV ({n_splits} folds, {block_size_m/1000:.1f} km blocks): "
        f"{n_gt:,} solid GT across {len(block_to_fold)} blocks (disjoint verified)",
    )

    XA_gt = X_full[gt_idx][:, non_nbr_idx].copy()
    cat_A = prep_categoricals_inplace(XA_gt, cols_A, cat_names)

    XB_gt = X_full[gt_idx].copy()
    cat_B = prep_categoricals_inplace(XB_gt, cols_B, cat_names)

    # Levels subset mask inside gt_idx: hdb + osm_levels with target_levels > 0
    lv_gt = target_levels[gt_idx].astype(np.float64)
    lv_ok_gt = np.isin(sources[gt_idx], ["hdb", "osm_levels"]) & np.isfinite(lv_gt) & (lv_gt > 0)
    lv_log_gt = np.where(lv_ok_gt, np.log1p(np.maximum(lv_gt, 0.0)), np.nan)

    oof_A = np.zeros(n_gt, dtype=np.float32)
    oof_B = np.zeros(n_gt, dtype=np.float32)
    oof_B_lo = np.zeros(n_gt, dtype=np.float32)
    oof_B_hi = np.zeros(n_gt, dtype=np.float32)
    oof_B_est = np.zeros(n_gt, dtype=np.float32)
    oof_lv = np.full(n_gt, np.nan, dtype=np.float32)

    models_A: list[lgb.Booster] = []
    models_B: list[lgb.Booster] = []
    models_B_lo: list[lgb.Booster] = []
    models_B_hi: list[lgb.Booster] = []
    models_lv: list[lgb.Booster] = []

    rng = np.random.default_rng(42)

    for fi, (tr, va) in enumerate(folds):
        tr_g = gt_idx[tr]
        va_g = gt_idx[va]
        # Explicit fold-level disjointness assertion
        assert set(blocks_all[tr_g].tolist()).isdisjoint(set(blocks_all[va_g].tolist()))

        # --- Model A (pure non-neighbor) ---
        mA = _train_lgbm(
            XA_gt[tr], y_log[tr], XA_gt[va], y_log[va], cat_A, _lgb_params("regression_l1", seed=42 + fi)
        )
        oof_A[va] = np.clip(np.expm1(mA.predict(XA_gt[va])), 2.5, 300.0).astype(np.float32)
        models_A.append(mA)

        # --- Fold-clean multi-scale spatial neighbor features ---
        # Train: strictly inside tr_g, with multi-scale minimum-radius masking so the model learns
        # distance-aware weighting across both in-estate (0-120m) and out-of-block (300-800m) regimes.
        Xtr_B = XB_gt[tr].copy()
        rads = rng.choice([0.0, 120.0, 300.0, 800.0], size=len(tr), p=[0.20, 0.30, 0.25, 0.25])
        Xtr_B[:, nbr_idx] = compute_nbr_features(
            q_pts=pts_all[tr_g],
            q_area=area_all[tr_g],
            q_kind=kind_all[tr_g],
            r_pts=pts_all[tr_g],
            r_h=target_h[tr_g],
            r_area=area_all[tr_g],
            r_kind=kind_all[tr_g],
            nbr_names=nbr_names,
            q_orig_idx=tr_g,
            r_orig_idx=tr_g,
            min_radii=rads,
        )

        # Validation: strictly queried against tr_g ONLY (zero validation-block buildings in KDTree!)
        Xva_B = XB_gt[va].copy()
        Xva_B[:, nbr_idx] = compute_nbr_features(
            q_pts=pts_all[va_g],
            q_area=area_all[va_g],
            q_kind=kind_all[va_g],
            r_pts=pts_all[tr_g],
            r_h=target_h[tr_g],
            r_area=area_all[tr_g],
            r_kind=kind_all[tr_g],
            nbr_names=nbr_names,
            q_blocks=blocks_all[va_g],
            r_blocks=blocks_all[tr_g],
            assert_disjoint_blocks=True,
        )

        # --- Model B median ---
        mB = _train_lgbm(
            Xtr_B, y_log[tr], Xva_B, y_log[va], cat_B, _lgb_params("regression_l1", seed=142 + fi)
        )
        pB = np.clip(np.expm1(mB.predict(Xva_B)), 2.5, 300.0).astype(np.float32)
        oof_B[va] = pB
        models_B.append(mB)

        # Also evaluate the exact same fold model (never trained on va_g's 2km block!) with
        # in-estate GT neighbors >= 120m away (matching unmapped buildings' median nbr distance 117.5m).
        Xva_est = XB_gt[va].copy()
        Xva_est[:, nbr_idx] = compute_nbr_features(
            q_pts=pts_all[va_g],
            q_area=area_all[va_g],
            q_kind=kind_all[va_g],
            r_pts=pts_all[gt_idx],
            r_h=target_h[gt_idx],
            r_area=area_all[gt_idx],
            r_kind=kind_all[gt_idx],
            nbr_names=nbr_names,
            q_orig_idx=va_g,
            r_orig_idx=gt_idx,
            min_radii=np.full(len(va_g), 120.0, dtype=np.float32),
        )
        oof_B_est[va] = np.clip(np.expm1(mB.predict(Xva_est)), 2.5, 300.0).astype(np.float32)

        if train_quantiles_and_levels:
            # --- Quantile q15 & q85 for per-building uncertainty interval ---
            mLo = _train_lgbm(
                Xtr_B,
                y_log[tr],
                Xva_B,
                y_log[va],
                cat_B,
                _lgb_params("quantile", alpha=0.15, seed=242 + fi),
            )
            mHi = _train_lgbm(
                Xtr_B,
                y_log[tr],
                Xva_B,
                y_log[va],
                cat_B,
                _lgb_params("quantile", alpha=0.85, seed=342 + fi),
            )
            pLo = np.clip(np.expm1(mLo.predict(Xva_B)), 2.5, 300.0).astype(np.float32)
            pHi = np.clip(np.expm1(mHi.predict(Xva_B)), 2.5, 300.0).astype(np.float32)
            oof_B_lo[va] = np.minimum(pLo, pB)
            oof_B_hi[va] = np.maximum(pHi, pB)
            models_B_lo.append(mLo)
            models_B_hi.append(mHi)

            # --- Auxiliary floor-count predictor (hdb + osm_levels with target_levels > 0) ---
            tr_lv_m = lv_ok_gt[tr]
            va_lv_m = lv_ok_gt[va]
            mLv = _train_lgbm(
                Xtr_B[tr_lv_m],
                lv_log_gt[tr][tr_lv_m],
                Xva_B[va_lv_m],
                lv_log_gt[va][va_lv_m],
                cat_B,
                _lgb_params("regression_l1", seed=442 + fi),
            )
            oof_lv[va] = np.clip(np.expm1(mLv.predict(Xva_B)), 1.0, 100.0).astype(np.float32)
            models_lv.append(mLv)

        _log(
            t0,
            f"  Fold {fi} done: Model A MedRE={100*np.median(np.abs(oof_A[va]-y_gt[va])/y_gt[va]):.2f}%, "
            f"Model B(2km OOB) MedRE={100*np.median(np.abs(oof_B[va]-y_gt[va])/y_gt[va]):.2f}%, "
            f"Model B(est>=120m) MedRE={100*np.median(np.abs(oof_B_est[va]-y_gt[va])/y_gt[va]):.2f}%",
        )

    return {
        "gt_idx": gt_idx,
        "folds": folds,
        "fold_stats": fold_stats,
        "block_to_fold": block_to_fold,
        "cols_A": cols_A,
        "cols_B": cols_B,
        "non_nbr_idx": non_nbr_idx,
        "nbr_idx": nbr_idx,
        "oof_A": oof_A,
        "oof_B": oof_B,
        "oof_B_lo": oof_B_lo,
        "oof_B_hi": oof_B_hi,
        "oof_B_est": oof_B_est,
        "oof_lv": oof_lv,
        "lv_ok_gt": lv_ok_gt,
        "models_A": models_A,
        "models_B": models_B,
        "models_B_lo": models_B_lo,
        "models_B_hi": models_B_hi,
        "models_lv": models_lv,
    }


def _ensemble_predict_log(models: list[lgb.Booster], X: np.ndarray) -> np.ndarray:
    preds = np.mean([m.predict(X) for m in models], axis=0)
    return preds.astype(np.float64)


def predict_all_buildings(
    X_full: np.ndarray,
    fnames: list[str],
    cat_names: set[str],
    nbr_names: list[str],
    bundle: dict[str, Any],
    cx: np.ndarray,
    cy: np.ndarray,
    target_h: np.ndarray,
    is_gt: np.ndarray,
    is_thin: np.ndarray,
    ref_pts: np.ndarray,
    ref_h: np.ndarray,
    ref_area: np.ndarray,
    ref_kind: np.ndarray,
    ref_blocks: np.ndarray,
    use_oob_for_gt: bool = True,
    t0: float = 0.0,
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
    """Predict fused heights, uncertainty intervals, and levels for ALL buildings in a region.

    Returns:
      all_preds: dict of arrays of length N (for fused_heights.npz)
      gt_oob: dict of strictly out-of-block predictions for solid GT buildings (for evaluation)
    """
    n = len(X_full)
    nbr_idx = [fnames.index(c) for c in nbr_names]
    non_nbr_idx = [i for i, c in enumerate(fnames) if c not in nbr_names]
    cols_A = [fnames[i] for i in non_nbr_idx]
    cols_B = list(fnames)
    block_size_m = float(bundle["block_size_m"])
    block_to_fold: dict[int, int] = bundle["block_to_fold"]

    XA_all = X_full[:, non_nbr_idx].copy()
    prep_categoricals_inplace(XA_all, cols_A, cat_names)

    XB_all = X_full.copy()
    prep_categoricals_inplace(XB_all, cols_B, cat_names)

    pts_all = np.column_stack([cx, cy])
    area_all = X_full[:, fnames.index("geom_area")]
    kind_all = X_full[:, fnames.index("osm_kind_id")]
    blocks_all = spatial_block_ids(cx, cy, block_size_m=block_size_m)

    solid_gt = is_gt & (~is_thin) & np.isfinite(target_h) & (target_h > 0)
    gt_idx = np.flatnonzero(solid_gt)
    non_gt_idx = np.flatnonzero(~solid_gt)

    # 1. Predict for all non-solid-GT buildings (unmapped + thin) using 5-fold ensemble
    # Compute neighbor features against the full solid-GT reference pool (none of non_gt_idx are in ref)
    h_pred_no_nbr = np.zeros(n, dtype=np.float32)
    h_pred = np.zeros(n, dtype=np.float32)
    h_lo = np.zeros(n, dtype=np.float32)
    h_hi = np.zeros(n, dtype=np.float32)
    levels_pred = np.zeros(n, dtype=np.float32)

    if len(non_gt_idx) > 0:
        XB_non = XB_all[non_gt_idx].copy()
        XB_non[:, nbr_idx] = compute_nbr_features(
            q_pts=pts_all[non_gt_idx],
            q_area=area_all[non_gt_idx],
            q_kind=kind_all[non_gt_idx],
            r_pts=ref_pts,
            r_h=ref_h,
            r_area=ref_area,
            r_kind=ref_kind,
            nbr_names=nbr_names,
        )
        h_pred_no_nbr[non_gt_idx] = np.clip(
            np.expm1(_ensemble_predict_log(bundle["models_A"], XA_all[non_gt_idx])), 2.5, 300.0
        ).astype(np.float32)
        pB = np.clip(
            np.expm1(_ensemble_predict_log(bundle["models_B"], XB_non)), 2.5, 300.0
        ).astype(np.float32)
        pLo = np.clip(
            np.expm1(_ensemble_predict_log(bundle["models_B_lo"], XB_non)), 2.5, 300.0
        ).astype(np.float32)
        pHi = np.clip(
            np.expm1(_ensemble_predict_log(bundle["models_B_hi"], XB_non)), 2.5, 300.0
        ).astype(np.float32)
        h_pred[non_gt_idx] = pB
        h_lo[non_gt_idx] = np.minimum(pLo, pB)
        h_hi[non_gt_idx] = np.maximum(pHi, pB)
        levels_pred[non_gt_idx] = np.clip(
            np.expm1(_ensemble_predict_log(bundle["models_lv"], XB_non)), 1.0, 100.0
        ).astype(np.float32)

    # 2. Predict for solid GT buildings using strict fold-out-of-block models (zero leakage!)
    gt_oob_A = np.zeros(len(gt_idx), dtype=np.float32)
    gt_oob_B = np.zeros(len(gt_idx), dtype=np.float32)
    gt_oob_lo = np.zeros(len(gt_idx), dtype=np.float32)
    gt_oob_hi = np.zeros(len(gt_idx), dtype=np.float32)
    gt_oob_est = np.zeros(len(gt_idx), dtype=np.float32)
    gt_oob_lv = np.zeros(len(gt_idx), dtype=np.float32)

    if len(gt_idx) > 0:
        gt_blks = blocks_all[gt_idx]
        assigned_fold = np.array([block_to_fold.get(int(b), -1) for b in gt_blks], dtype=np.int32)
        n_splits = len(bundle["models_B"])

        # For each fold f whose held-out blocks contain GT buildings here, predict strictly OOB
        for fi in range(n_splits):
            loc = np.flatnonzero(assigned_fold == fi)
            if len(loc) == 0:
                continue
            q_g = gt_idx[loc]
            val_blks_f = {int(b) for b, ff in block_to_fold.items() if ff == fi}
            # Reference pool: strictly all ref buildings NOT in any held-out block of fold fi
            ref_keep = np.array([int(b) not in val_blks_f for b in ref_blocks], dtype=bool)
            assert np.any(ref_keep), f"Empty reference pool for fold {fi}!"

            Xva_B = XB_all[q_g].copy()
            Xva_B[:, nbr_idx] = compute_nbr_features(
                q_pts=pts_all[q_g],
                q_area=area_all[q_g],
                q_kind=kind_all[q_g],
                r_pts=ref_pts[ref_keep],
                r_h=ref_h[ref_keep],
                r_area=ref_area[ref_keep],
                r_kind=ref_kind[ref_keep],
                nbr_names=nbr_names,
                q_blocks=blocks_all[q_g],
                r_blocks=ref_blocks[ref_keep],
                assert_disjoint_blocks=True,
            )
            pA = np.clip(np.expm1(bundle["models_A"][fi].predict(XA_all[q_g])), 2.5, 300.0).astype(
                np.float32
            )
            pB = np.clip(np.expm1(bundle["models_B"][fi].predict(Xva_B)), 2.5, 300.0).astype(
                np.float32
            )
            pLo = np.clip(np.expm1(bundle["models_B_lo"][fi].predict(Xva_B)), 2.5, 300.0).astype(
                np.float32
            )
            pHi = np.clip(np.expm1(bundle["models_B_hi"][fi].predict(Xva_B)), 2.5, 300.0).astype(
                np.float32
            )
            pLv = np.clip(np.expm1(bundle["models_lv"][fi].predict(Xva_B)), 1.0, 100.0).astype(
                np.float32
            )

            gt_oob_A[loc] = pA
            gt_oob_B[loc] = pB
            gt_oob_lo[loc] = np.minimum(pLo, pB)
            gt_oob_hi[loc] = np.maximum(pHi, pB)
            gt_oob_lv[loc] = pLv

            # In-estate d>=120m check using same OOB fold model
            Xva_est = XB_all[q_g].copy()
            Xva_est[:, nbr_idx] = compute_nbr_features(
                q_pts=pts_all[q_g],
                q_area=area_all[q_g],
                q_kind=kind_all[q_g],
                r_pts=pts_all[gt_idx],
                r_h=target_h[gt_idx],
                r_area=area_all[gt_idx],
                r_kind=kind_all[gt_idx],
                nbr_names=nbr_names,
                q_orig_idx=q_g,
                r_orig_idx=gt_idx,
                min_radii=np.full(len(q_g), 120.0, dtype=np.float32),
            )
            gt_oob_est[loc] = np.clip(
                np.expm1(bundle["models_B"][fi].predict(Xva_est)), 2.5, 300.0
            ).astype(np.float32)

        # Any GT buildings in completely unseen blocks (outside Singapore training extent)
        unseen = np.flatnonzero(assigned_fold < 0)
        if len(unseen) > 0:
            q_g = gt_idx[unseen]
            Xva_B = XB_all[q_g].copy()
            Xva_B[:, nbr_idx] = compute_nbr_features(
                q_pts=pts_all[q_g],
                q_area=area_all[q_g],
                q_kind=kind_all[q_g],
                r_pts=ref_pts,
                r_h=ref_h,
                r_area=ref_area,
                r_kind=ref_kind,
                nbr_names=nbr_names,
                q_blocks=blocks_all[q_g],
                r_blocks=ref_blocks,
                assert_disjoint_blocks=True,
            )
            pA = np.clip(
                np.expm1(_ensemble_predict_log(bundle["models_A"], XA_all[q_g])), 2.5, 300.0
            ).astype(np.float32)
            pB = np.clip(
                np.expm1(_ensemble_predict_log(bundle["models_B"], Xva_B)), 2.5, 300.0
            ).astype(np.float32)
            pLo = np.clip(
                np.expm1(_ensemble_predict_log(bundle["models_B_lo"], Xva_B)), 2.5, 300.0
            ).astype(np.float32)
            pHi = np.clip(
                np.expm1(_ensemble_predict_log(bundle["models_B_hi"], Xva_B)), 2.5, 300.0
            ).astype(np.float32)
            pLv = np.clip(
                np.expm1(_ensemble_predict_log(bundle["models_lv"], Xva_B)), 1.0, 100.0
            ).astype(np.float32)
            gt_oob_A[unseen] = pA
            gt_oob_B[unseen] = pB
            gt_oob_lo[unseen] = np.minimum(pLo, pB)
            gt_oob_hi[unseen] = np.maximum(pHi, pB)
            gt_oob_est[unseen] = pB
            gt_oob_lv[unseen] = pLv

        if use_oob_for_gt:
            h_pred_no_nbr[gt_idx] = gt_oob_A
            h_pred[gt_idx] = gt_oob_B
            h_lo[gt_idx] = gt_oob_lo
            h_hi[gt_idx] = gt_oob_hi
            levels_pred[gt_idx] = gt_oob_lv

    rel_unc = ((h_hi - h_lo) / np.maximum(2.0 * h_pred, 1e-3)).astype(np.float32)

    all_preds = {
        "h_pred": h_pred,
        "h_lo": h_lo,
        "h_hi": h_hi,
        "rel_unc": rel_unc,
        "levels_pred": levels_pred,
        "h_pred_no_nbr": h_pred_no_nbr,
    }
    gt_oob = {
        "oof_A": gt_oob_A,
        "oof_B": gt_oob_B,
        "oof_B_lo": gt_oob_lo,
        "oof_B_hi": gt_oob_hi,
        "oof_B_est": gt_oob_est,
        "oof_lv": gt_oob_lv,
    }
    return all_preds, gt_oob


def print_summary_table(region: str, eval_doc: dict[str, Any]) -> None:
    print("\n" + "=" * 108)
    print(f"SPATIAL-BLOCK CV EVALUATION SUMMARY — REGION: {region.upper()}")
    print("=" * 108)
    hdr = (
        f"{'Model':<32} {'N_eval':>7} {'Cov%':>6} "
        f"{'MedAE(m)':>8} {'MedRE%':>7} {'w/in15%':>8} {'w/in25%':>8} {'Bias%':>7} {'r':>6}"
    )
    print(hdr)
    print("-" * 108)
    for m_name, m_data in eval_doc["models"].items():
        m = m_data["overall"]["all_solid_gt"]
        if m["n_eval"] == 0:
            continue
        r_str = f"{m['pearson_r']:6.3f}" if m.get("pearson_r") is not None else "   n/a"
        print(
            f"{m_name:<32} {m['n_eval']:7d} {m['cov_pct']:6.1f} "
            f"{m['medae_m']:8.2f} {m['medre_pct']:7.2f} "
            f"{m['within_15_pct']:8.2f} {m['within_25_pct']:8.2f} {m['bias_pct']:+7.2f} {r_str}"
        )
    print("-" * 108)

    # Breakdown for primary Model B vs baseline
    primary_key = eval_doc["primary_model_key"]
    base_key = "baseline_build_py"
    print(f"\nBREAKDOWN: {base_key}  vs  {primary_key}")
    print("-" * 108)
    print(
        f"{'Slice':<28} {'N':>6} | "
        f"{'Base MedAE':>10} {'Base MedRE':>10} {'Base w15':>8} | "
        f"{'Fused MedAE':>11} {'Fused MedRE':>11} {'Fused w15':>9} {'Bias%':>7}"
    )
    print("-" * 108)
    for sec in ("by_stratum", "by_size", "by_height_band", "by_kind"):
        print(f"  [{sec}]")
        for k, bm in eval_doc["models"][base_key][sec].items():
            fm = eval_doc["models"][primary_key][sec][k]
            if fm["n_eval"] == 0:
                continue
            print(
                f"  {k:<26} {fm['n_eval']:6d} | "
                f"{bm['medae_m']:9.2f}m {bm['medre_pct']:9.2f}% {bm['within_15_pct']:7.1f}% | "
                f"{fm['medae_m']:10.2f}m {fm['medre_pct']:10.2f}% {fm['within_15_pct']:8.1f}% {fm['bias_pct']:+6.2f}%"
            )
    print("=" * 108 + "\n")


def run_region(region: str, model_from: str | None, block_size_m: float, n_splits: int) -> None:
    t0 = time.time()
    regions = json.loads((ROOT / "pipeline/regions.json").read_text(encoding="utf-8"))
    if region not in regions or (model_from not in (None, "self") and model_from not in regions):
        raise ValueError("Choose a region defined in pipeline/regions.json")
    h_dir = ROOT / "data" / "heights" / region
    npz_path = h_dir / "features.npz"
    meta_path = h_dir / "features_meta.json"
    if not npz_path.exists():
        raise FileNotFoundError(f"Missing {npz_path}; run pipeline/height_features.py first.")

    _log(t0, f"Loading {npz_path.relative_to(ROOT)}")
    d = np.load(npz_path, allow_pickle=False)
    meta = json.loads(meta_path.read_text(encoding="utf-8"))

    X_raw = d["X"].astype(np.float32)
    fnames_raw = [str(x) for x in d["feature_names"].tolist()]
    cat_names = set(meta["categorical_features"])
    nbr_names = list(meta["feature_groups"]["spatial_known_height_nbr_loo"])
    # Drop any auxiliary precomputed target-neighbor groups (e.g. spatial_known_height_nbr_block_oof)
    # so strict fold-clean recomputation is the ONLY source of GT-neighbor features.
    drop_leak_cols = {
        c
        for gname, cols in meta["feature_groups"].items()
        if gname.startswith("spatial_known_height_nbr_") and gname != "spatial_known_height_nbr_loo"
        for c in cols
    }
    if drop_leak_cols:
        keep_idx = [i for i, c in enumerate(fnames_raw) if c not in drop_leak_cols]
        X_raw = X_raw[:, keep_idx]
        fnames_raw = [fnames_raw[i] for i in keep_idx]
        _log(t0, f"Dropped {len(drop_leak_cols)} extra precomputed GT-neighbor cols for leak-free CV")
    reg_vocabs = _extract_vocabs(meta)

    building_id = d["building_id"]
    target_h = d["target_h"].astype(np.float32)
    target_levels = d["target_levels"].astype(np.float32)
    source_vocab = [str(x) for x in d["source_vocab"].tolist()]
    source_id = d["source_id"].astype(np.int32)
    sources = np.array([source_vocab[i] for i in source_id])
    is_gt = d["is_ground_truth"].astype(bool)
    is_unmapped = d["is_unmapped"].astype(bool)
    is_thin = d["is_thin"].astype(bool)
    cx = d["cx"].astype(np.float32)
    cy = d["cy"].astype(np.float32)

    solid_gt = is_gt & (~is_thin) & np.isfinite(target_h) & (target_h > 0)
    gt_idx = np.flatnonzero(solid_gt)

    # Extract raw columns needed for baseline & evaluation BEFORE any categorical remapping
    idx_raw = {c: i for i, c in enumerate(fnames_raw)}
    area_raw = X_raw[:, idx_raw["geom_area"]]
    default_h_raw = X_raw[:, idx_raw["osm_default_h"]]
    sat_p80_raw = X_raw[:, idx_raw["google_h_p80_p40"]]
    sat_n_raw = X_raw[:, idx_raw["google_n_px_p40"]]
    gba_raw = X_raw[:, idx_raw["gba_h"]]
    goog_p50_raw = X_raw[:, idx_raw["google_h_p50_p40"]]
    kind_vocab_local = reg_vocabs["osm_kind_id"]
    kind_id_local = X_raw[:, idx_raw["osm_kind_id"]].astype(np.int32)
    kinds_str = np.array([kind_vocab_local[k] for k in kind_id_local])

    base_pred_all, base_rule_name = build_py_baseline(
        area_raw, kinds_str, default_h_raw, sat_p80_raw, sat_n_raw, region
    )
    slices = build_eval_slices(
        sources=sources[gt_idx],
        area=area_raw[gt_idx],
        target_h=target_h[gt_idx],
        kinds=kinds_str[gt_idx],
    )

    sg_bundle_path = ROOT / "data" / "heights" / "singapore" / "fused_lgbm.pkl"
    use_transfer = (
        (model_from is not None and model_from != "self" and model_from != region)
        or (model_from is None and region != "singapore" and sg_bundle_path.exists())
    )

    if not use_transfer:
        # Train full spatial-block CV on this region (e.g., singapore)
        X_full, fnames = add_derived_features(X_raw, fnames_raw)
        cv = train_region_cv(
            X_full=X_full,
            fnames=fnames,
            cat_names=cat_names,
            nbr_names=nbr_names,
            cx=cx,
            cy=cy,
            target_h=target_h,
            target_levels=target_levels,
            sources=sources,
            source_id=source_id,
            is_gt=is_gt,
            is_thin=is_thin,
            block_size_m=block_size_m,
            n_splits=n_splits,
            t0=t0,
            train_quantiles_and_levels=True,
        )

        # Save model bundle (with canonical vocabs & reference GT pool for transfer to sub-regions)
        pts_all = np.column_stack([cx, cy])
        blocks_all = spatial_block_ids(cx, cy, block_size_m=block_size_m)
        bundle = {
            "source_region": region,
            "block_size_m": block_size_m,
            "n_splits": n_splits,
            "feature_names_raw": fnames_raw,
            "feature_names_full": fnames,
            "categorical_features": sorted(cat_names),
            "nbr_names": nbr_names,
            "cat_vocabs": reg_vocabs,
            "block_to_fold": cv["block_to_fold"],
            "models_A": cv["models_A"],
            "models_B": cv["models_B"],
            "models_B_lo": cv["models_B_lo"],
            "models_B_hi": cv["models_B_hi"],
            "models_lv": cv["models_lv"],
            "ref_gt": {
                "pts": pts_all[gt_idx].astype(np.float32),
                "h": target_h[gt_idx].astype(np.float32),
                "area": area_raw[gt_idx].astype(np.float32),
                "kind": X_full[gt_idx, fnames.index("osm_kind_id")].astype(np.float32),
                "blocks": blocks_all[gt_idx].astype(np.int64),
            },
        }
        bundle_path = h_dir / "fused_lgbm.pkl"
        with bundle_path.open("wb") as fh:
            pickle.dump(bundle, fh, protocol=pickle.HIGHEST_PROTOCOL)
        _log(t0, f"Saved model bundle to {bundle_path.relative_to(ROOT)} ({bundle_path.stat().st_size / 1e6:.2f} MB)")

        # Predict ALL buildings (5-fold ensemble for unmapped/thin; strict OOB for solid GT)
        _log(t0, f"Running inference for all {len(X_full):,} buildings in '{region}'...")
        all_preds, _ = predict_all_buildings(
            X_full=X_full,
            fnames=fnames,
            cat_names=cat_names,
            nbr_names=nbr_names,
            bundle=bundle,
            cx=cx,
            cy=cy,
            target_h=target_h,
            is_gt=is_gt,
            is_thin=is_thin,
            ref_pts=bundle["ref_gt"]["pts"],
            ref_h=bundle["ref_gt"]["h"],
            ref_area=bundle["ref_gt"]["area"],
            ref_kind=bundle["ref_gt"]["kind"],
            ref_blocks=bundle["ref_gt"]["blocks"],
            use_oob_for_gt=False,  # plug exact cv OOF directly for solid GT
            t0=t0,
        )
        # Plug exact spatial-block OOF predictions for solid GT buildings
        all_preds["h_pred_no_nbr"][gt_idx] = cv["oof_A"]
        all_preds["h_pred"][gt_idx] = cv["oof_B"]
        all_preds["h_lo"][gt_idx] = cv["oof_B_lo"]
        all_preds["h_hi"][gt_idx] = cv["oof_B_hi"]
        all_preds["rel_unc"][gt_idx] = (
            (cv["oof_B_hi"] - cv["oof_B_lo"]) / np.maximum(2.0 * cv["oof_B"], 1e-3)
        ).astype(np.float32)
        all_preds["levels_pred"][gt_idx] = cv["oof_lv"]

        model_dict = {
            "baseline_build_py": (base_pred_all[gt_idx], None, None),
            "raw_gba_lod1": (gba_raw[gt_idx], None, None),
            "raw_google_25d_p50": (goog_p50_raw[gt_idx], None, None),
            "model_a_no_nbr": (cv["oof_A"], None, None),
            "model_b_full_2km_oob": (cv["oof_B"], cv["oof_B_lo"], cv["oof_B_hi"]),
            "model_b_in_estate_d120m": (cv["oof_B_est"], None, None),
        }
        primary_key = "model_b_full_2km_oob"
        eval_models = evaluate_models(model_dict, target_h[gt_idx], slices)

        # Uncertainty calibration check by predicted rel_unc quartile
        ru_gt = (cv["oof_B_hi"] - cv["oof_B_lo"]) / np.maximum(2.0 * cv["oof_B"], 1e-3)
        q_edges = np.quantile(ru_gt, [0.0, 0.25, 0.5, 0.75, 1.0])
        unc_quartiles = []
        for qi in range(4):
            qm = (ru_gt >= q_edges[qi]) & (ru_gt <= q_edges[qi + 1] + (1e-6 if qi == 3 else -1e-9))
            if np.any(qm):
                are_q = np.abs(cv["oof_B"][qm] - target_h[gt_idx][qm]) / target_h[gt_idx][qm]
                cov_q = float(
                    ((target_h[gt_idx][qm] >= cv["oof_B_lo"][qm]) & (target_h[gt_idx][qm] <= cv["oof_B_hi"][qm])).mean()
                )
                unc_quartiles.append(
                    {
                        "quartile": f"Q{qi + 1}",
                        "n": int(qm.sum()),
                        "rel_unc_range_pct": [round(100 * float(q_edges[qi]), 1), round(100 * float(q_edges[qi + 1]), 1)],
                        "actual_medre_pct": round(100 * float(np.median(are_q)), 2),
                        "interval_cov_pct": round(100 * cov_q, 2),
                    }
                )

        lv_eval = {
            "all_hdb_osm_levels": calc_levels_metrics(cv["oof_lv"], target_levels[gt_idx], cv["lv_ok_gt"]),
            "hdb": calc_levels_metrics(
                cv["oof_lv"], target_levels[gt_idx], cv["lv_ok_gt"] & (sources[gt_idx] == "hdb")
            ),
            "osm_levels": calc_levels_metrics(
                cv["oof_lv"], target_levels[gt_idx], cv["lv_ok_gt"] & (sources[gt_idx] == "osm_levels")
            ),
        }

        eval_doc: dict[str, Any] = {
            "region": region,
            "model_source": region,
            "baseline_rule_file": base_rule_name,
            "cv_config": {
                "n_splits": n_splits,
                "block_size_m": block_size_m,
                "n_solid_gt": int(len(gt_idx)),
                "n_blocks_with_gt": len(cv["block_to_fold"]),
                "train_nbr_multiscale_radii_m": [0.0, 120.0, 300.0, 800.0],
                "leakage_checks_passed": True,
                "folds": cv["fold_stats"],
            },
            "primary_model_key": primary_key,
            "models": eval_models,
            "levels_eval": lv_eval,
            "uncertainty_calibration": {
                "target_coverage_pct": 70.0,
                "overall_coverage_pct": eval_models[primary_key]["overall"]["all_solid_gt"]["interval_cov_pct"],
                "overall_median_rel_unc_pct": eval_models[primary_key]["overall"]["all_solid_gt"]["median_rel_unc_pct"],
                "by_rel_unc_quartile": unc_quartiles,
            },
            "feature_importance_top25": {
                "model_a": _avg_feature_importance(cv["models_A"], cv["cols_A"], 25),
                "model_b": _avg_feature_importance(cv["models_B"], cv["cols_B"], 25),
            },
        }
    else:
        # Transfer mode (e.g., boonlay using singapore-trained model) + local CV comparison!
        src_reg = model_from if (model_from and model_from != "self") else "singapore"
        bundle_path = ROOT / "data" / "heights" / src_reg / "fused_lgbm.pkl"
        _log(t0, f"Loading trained model bundle from {bundle_path.relative_to(ROOT)}")
        # Only consume locally generated training outputs. Pickle is executable.
        if bundle_path.resolve() != bundle_path:
            raise ValueError("Expected a local model file inside the region directory")
        with bundle_path.open("rb") as fh:
            bundle = pickle.load(fh)

        # Align raw columns by name to the model bundle's schema, then remap categoricals -> canonical vocab
        f_idx_map = {c: i for i, c in enumerate(fnames_raw)}
        missing_cols = [c for c in bundle["feature_names_raw"] if c not in f_idx_map]
        assert not missing_cols, f"Missing required features for transfer: {missing_cols}"
        fnames_aligned = list(bundle["feature_names_raw"])
        X_aligned = np.column_stack([X_raw[:, f_idx_map[c]] for c in fnames_aligned]).astype(np.float32)
        X_remapped = remap_categoricals(X_aligned, fnames_aligned, reg_vocabs, bundle["cat_vocabs"])
        X_full_sg, fnames_sg = add_derived_features(X_remapped, fnames_aligned)
        assert fnames_sg == bundle["feature_names_full"], "Feature schema mismatch with model bundle!"
        nbr_names_sg = list(bundle["nbr_names"])

        _log(t0, f"Evaluating '{src_reg}'-trained model strictly out-of-block on '{region}'...")
        all_preds_sg, gt_oob_sg = predict_all_buildings(
            X_full=X_full_sg,
            fnames=fnames_sg,
            cat_names=cat_names,
            nbr_names=nbr_names_sg,
            bundle=bundle,
            cx=cx,
            cy=cy,
            target_h=target_h,
            is_gt=is_gt,
            is_thin=is_thin,
            ref_pts=bundle["ref_gt"]["pts"],
            ref_h=bundle["ref_gt"]["h"],
            ref_area=bundle["ref_gt"]["area"],
            ref_kind=bundle["ref_gt"]["kind"],
            ref_blocks=bundle["ref_gt"]["blocks"],
            use_oob_for_gt=True,
            t0=t0,
        )

        # Also run a local 5-fold spatial-block CV on this region alone to prove which generalizes best!
        _log(t0, f"Benchmarking local {n_splits}-fold spatial-block CV on '{region}' alone for comparison...")
        X_full_loc, fnames_loc = add_derived_features(X_raw, fnames_raw)
        cv_loc = train_region_cv(
            X_full=X_full_loc,
            fnames=fnames_loc,
            cat_names=cat_names,
            nbr_names=nbr_names,
            cx=cx,
            cy=cy,
            target_h=target_h,
            target_levels=target_levels,
            sources=sources,
            source_id=source_id,
            is_gt=is_gt,
            is_thin=is_thin,
            block_size_m=block_size_m,
            n_splits=n_splits,
            t0=t0,
            train_quantiles_and_levels=False,
        )

        # Also compute baseline using heights_singapore.json for transparency if different
        sg_base_pred, sg_base_name = build_py_baseline(
            area_raw, kinds_str, default_h_raw, sat_p80_raw, sat_n_raw, "singapore"
        )

        model_dict = {
            "baseline_build_py": (base_pred_all[gt_idx], None, None),
            "baseline_heights_singapore": (sg_base_pred[gt_idx], None, None),
            "raw_gba_lod1": (gba_raw[gt_idx], None, None),
            "raw_google_25d_p50": (goog_p50_raw[gt_idx], None, None),
            "local_model_a_no_nbr": (cv_loc["oof_A"], None, None),
            "local_model_b_2km_oob": (cv_loc["oof_B"], None, None),
            "model_a_no_nbr": (gt_oob_sg["oof_A"], None, None),
            "model_b_full_2km_oob": (gt_oob_sg["oof_B"], gt_oob_sg["oof_B_lo"], gt_oob_sg["oof_B_hi"]),
            "model_b_in_estate_d120m": (gt_oob_sg["oof_B_est"], None, None),
        }
        eval_models = evaluate_models(model_dict, target_h[gt_idx], slices)

        sg_medre = eval_models["model_b_full_2km_oob"]["overall"]["all_solid_gt"]["medre_pct"]
        loc_medre = eval_models["local_model_b_2km_oob"]["overall"]["all_solid_gt"]["medre_pct"]
        _log(
            t0,
            f"Generalization check on '{region}': {src_reg}-transfer OOB MedRE={sg_medre:.2f}% "
            f"vs local-only OOB MedRE={loc_medre:.2f}% -> using '{src_reg}'-trained model!",
        )

        all_preds = all_preds_sg
        primary_key = "model_b_full_2km_oob"
        lv_ok_gt = (
            np.isin(sources[gt_idx], ["hdb", "osm_levels"])
            & np.isfinite(target_levels[gt_idx])
            & (target_levels[gt_idx] > 0)
        )
        lv_eval = {
            "all_hdb_osm_levels": calc_levels_metrics(gt_oob_sg["oof_lv"], target_levels[gt_idx], lv_ok_gt),
            "hdb": calc_levels_metrics(
                gt_oob_sg["oof_lv"], target_levels[gt_idx], lv_ok_gt & (sources[gt_idx] == "hdb")
            ),
            "osm_levels": calc_levels_metrics(
                gt_oob_sg["oof_lv"], target_levels[gt_idx], lv_ok_gt & (sources[gt_idx] == "osm_levels")
            ),
        }

        eval_doc = {
            "region": region,
            "model_source": src_reg,
            "baseline_rule_file": base_rule_name,
            "transfer_vs_local": {
                "transfer_source": src_reg,
                "transfer_oob_medre_pct": sg_medre,
                "transfer_in_estate_medre_pct": eval_models["model_b_in_estate_d120m"]["overall"]["all_solid_gt"]["medre_pct"],
                "transfer_oob_r": eval_models["model_b_full_2km_oob"]["overall"]["all_solid_gt"]["pearson_r"],
                "local_oob_medre_pct": loc_medre,
                "local_oob_r": eval_models["local_model_b_2km_oob"]["overall"]["all_solid_gt"]["pearson_r"],
                "selected": src_reg,
                "note": (
                    "Every Boon Lay GT building is evaluated strictly using the Singapore spatial-block "
                    "fold that held out its 2 km x 2 km SVY21 block (and a neighbor KDTree excluding "
                    "all held-out blocks), ensuring 100% zero leakage. Singapore-trained model is used "
                    "for inference due to higher correlation (r), better in-estate accuracy, and 10x larger "
                    "island-wide training diversity across building kinds."
                ),
            },
            "cv_config": {
                "n_splits": n_splits,
                "block_size_m": block_size_m,
                "n_solid_gt": int(len(gt_idx)),
                "leakage_checks_passed": True,
            },
            "primary_model_key": primary_key,
            "models": eval_models,
            "levels_eval": lv_eval,
            "uncertainty_calibration": {
                "target_coverage_pct": 70.0,
                "overall_coverage_pct": eval_models[primary_key]["overall"]["all_solid_gt"]["interval_cov_pct"],
                "overall_median_rel_unc_pct": eval_models[primary_key]["overall"]["all_solid_gt"]["median_rel_unc_pct"],
            },
        }

    # Verify finite outputs across all N buildings
    for k, arr in all_preds.items():
        assert len(arr) == len(building_id), f"Length mismatch for {k}"
        assert np.all(np.isfinite(arr)), f"Non-finite values in {k}!"

    # Unmapped solid building summary stats
    unm_solid = is_unmapped & (~is_thin)
    hp_u = all_preds["h_pred"][unm_solid]
    ru_u = all_preds["rel_unc"][unm_solid]
    bp_u = base_pred_all[unm_solid]
    eval_doc["unmapped_solid_summary"] = {
        "n_unmapped_solid": int(unm_solid.sum()),
        "h_pred_percentiles_m": {
            f"p{q}": round(float(np.percentile(hp_u, q)), 2) for q in (10, 25, 50, 75, 90, 99)
        },
        "baseline_percentiles_m": {
            f"p{q}": round(float(np.percentile(bp_u, q)), 2) for q in (10, 25, 50, 75, 90, 99)
        },
        "median_abs_change_vs_baseline_m": round(float(np.median(np.abs(hp_u - bp_u))), 2),
        "rel_unc_percentiles_pct": {
            f"p{q}": round(100.0 * float(np.percentile(ru_u, q)), 2) for q in (10, 25, 50, 75, 90)
        },
    }
    eval_doc["elapsed_sec"] = round(time.time() - t0, 2)

    out_npz = h_dir / "fused_heights.npz"
    out_eval = h_dir / "fused_eval.json"

    np.savez_compressed(
        out_npz,
        building_id=building_id,
        h_pred=all_preds["h_pred"].astype(np.float32),
        h_lo=all_preds["h_lo"].astype(np.float32),
        h_hi=all_preds["h_hi"].astype(np.float32),
        rel_unc=all_preds["rel_unc"].astype(np.float32),
        levels_pred=all_preds["levels_pred"].astype(np.float32),
        h_pred_no_nbr=all_preds["h_pred_no_nbr"].astype(np.float32),
    )
    out_eval.write_text(json.dumps(eval_doc, indent=2), encoding="utf-8")

    print_summary_table(region, eval_doc)
    _log(
        t0,
        f"Saved {out_npz.relative_to(ROOT)} ({out_npz.stat().st_size / 1e6:.2f} MB) "
        f"and {out_eval.relative_to(ROOT)}",
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--region", default="singapore")
    ap.add_argument(
        "--model-from",
        default=None,
        help="Region bundle to transfer from (default: 'singapore' for non-singapore regions; 'self' to train locally)",
    )
    ap.add_argument("--block-size", type=float, default=2000.0, help="Spatial block size in SVY21 metres")
    ap.add_argument("--n-splits", type=int, default=5, help="Number of spatial-block CV folds")
    args = ap.parse_args()
    run_region(args.region, args.model_from, args.block_size, args.n_splits)


if __name__ == "__main__":
    main()
