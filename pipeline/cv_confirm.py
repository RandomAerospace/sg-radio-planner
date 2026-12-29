## @file cv_confirm.py
#  @brief Confirm, calibrate and fuse street-photo floor predictions with multi-source fused building heights.
#
#  Fits calibration on Singapore val blocks and writes pipeline/heights_cv_REGION.json.gz, reports and optional audit sheets.

"""Confirm, calibrate and fuse street-photo floor counts (cv_levels.py) with the fused heights (height_fusion.py).

    .venv/Scripts/python.exe pipeline/cv_confirm.py --region singapore --sheets
    .venv/Scripts/python.exe pipeline/cv_confirm.py --region boonlay --sheets

Everything fitted here (direct/storey blend, error variances, weight scale) is fitted on the CV model's `val`
blocks of the singapore region and used unchanged for every region. `test` blocks are only ever scored.

Reads   data/rt/<region>/footprints.jsonl, data/heights/<region>/{fused_heights,features}.npz,
        data/heights/<region>/cv_predictions.json (singapore's when the region has none; building ids are shared)
Writes  pipeline/heights_cv_<region>.json.gz, data/heights/<region>/{cv_confirm_report,cv_discrepancies}.json,
        data/heights/<region>/cv_audit_sheets/*.jpg

Limits to keep in mind when reading the numbers:
  * osm_levels and hdb "true" heights are themselves floors x metres per storey, so the scores mostly measure floors.
  * `val` also picked the CV model's best epoch, so CV errors there are slightly optimistic.
  * CV and fused were trained on the same mapped buildings: they are not fully independent witnesses.
  * Mapped buildings in the CV model's `train` blocks were its training labels. The report splits confirmations by
    part; only the test split is held out from training and calibration.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import json
import math
import pathlib
from typing import Any

import numpy as np
from scipy.optimize import minimize

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Same table as build.py, which is not imported because .venv-cv lacks its GIS packages
STOREY = {"industrial": 5.0, "warehouse": 5.0, "commercial": 4.0, "retail": 4.0, "office": 4.0,
          "school": 3.6, "university": 3.8, "hospital": 4.2, "parking": 3.0}
# build.py adds 1 m to mapped floors, 2 m to HDB blocks. Whether a building is HDB comes from the label source, which
# an unmapped building does not have, so HDB blocks get no special treatment here and are scored that way.
ROOF_ADD = 1.0
MAPPED = {"hdb", "osm_levels", "osm_height", "photo"}
UNMAPPED = {"guess", "satellite", "cv_levels", "cv_fused", "fused"}  # the last three: footprints rebuilt with our output
LEVEL_GT = {"hdb", "osm_levels"}
TIERS = ("high", "medium", "low")
SIZES = ("small <400m2", "mid 400-1200m2", "big >=1200m2")
H_MIN, H_MAX = 2.8, 300.0
SINGLE_MEDIUM_PULL, SINGLE_MEDIUM_CAP = 0.5, 0.45  # one medium-confidence photo: half its weight, never the majority
SEED = 42


# ---------------------------------------------------------------- loading

def old_baseline(region: str, feats: Any) -> np.ndarray:
    """Heights build.py gives when it ignores mapped floors: use default, then the Google satellite rule."""
    names = [str(x) for x in feats["feature_names"]]
    X = feats["X"]
    col = lambda c: X[:, names.index(c)].astype(np.float64)
    area, h = col("geom_area"), col("osm_default_h").copy()
    sat = np.where(col("google_n_px_p40") >= 3, col("google_h_p80_p40"), np.nan)
    meta = json.loads((ROOT / f"data/heights/{region}/features_meta.json").read_text(encoding="utf-8"))
    kinds = np.array(meta["source_meta"]["geometry_and_meta"]["osm_kind_vocab"])[col("osm_kind_id").astype(int)]
    rules = json.loads((ROOT / f"pipeline/heights_{region}.json").read_text(encoding="utf-8"))["rules"]
    size = np.where(area >= 1200, "big", np.where(area >= 400, "mid", "small"))
    if rules.get("small_homes"):
        h[(size == "small") & np.isin(kinds, ["residential", "apartments", "dormitory"])] = rules["small_homes"]
    for name, r in rules["satellite"].items():
        m = (size == name) & np.isfinite(sat)
        if "curve" in r:
            xs, ys = zip(*r["curve"])
            m &= ~np.isin(kinds, ["hut", "shed", "service", "storage_tank"]) & (sat >= xs[0])
            h[m] = np.clip(np.interp(sat[m], xs, ys), 3, 120)
        else:
            h[m] = np.clip(r["a"] + r["b"] * sat[m], 3, 120)
    return np.clip(h, 2.5, 300)


def load_region(region: str, preds_path: pathlib.Path | None) -> dict[str, Any]:
    """One array per field, one row per solid building, in footprints order."""
    own = ROOT / f"data/heights/{region}/cv_predictions.json"
    path = preds_path or (own if own.exists() else ROOT / "data/heights/singapore/cv_predictions.json")
    if not path.exists():
        raise SystemExit(f"{path} does not exist yet: run cv_levels.py infer first")
    doc = json.loads(path.read_text(encoding="utf-8"))
    preds, split = doc["buildings"], doc["meta"]["split_meta"]
    block_split = {tuple(b): sp for sp in ("train", "val", "test") for b in split[f"{sp}_blocks"]}

    with open(ROOT / f"data/rt/{region}/footprints.jsonl", encoding="utf-8") as fh:
        props = [json.loads(line.split("\t", 1)[0]) for line in fh]
    ids = np.array([p["o"] for p in props])
    fused = np.load(ROOT / f"data/heights/{region}/fused_heights.npz")
    feats = np.load(ROOT / f"data/heights/{region}/features.npz", allow_pickle=False)
    for name, other in (("fused_heights", fused["building_id"]), ("features", feats["building_id"])):
        if not np.array_equal(ids, other.astype(str)):
            raise SystemExit(f"{region}: {name}.npz and footprints.jsonl list different buildings; rebuild {name}")

    cv = [preds.get(o) for o in ids]
    get = lambda key, blank: np.array([c[key] if c else blank for c in cv])
    X, names = feats["X"], [str(x) for x in feats["feature_names"]]
    cx, cy = feats["cx"].astype(float), feats["cy"].astype(float)
    d: dict[str, Any] = {
        "o": ids,
        "h": np.array([float(p["h"]) for p in props]),
        "l": np.array([float(p["l"]) if p.get("l") is not None else np.nan for p in props]),
        "s": np.array([p["s"] for p in props]),
        "k": np.array([p.get("k") or "yes" for p in props]),
        "area": X[:, names.index("geom_area")].astype(float),
        "f": fused["h_pred"].astype(float),
        "ru": fused["rel_unc"].astype(float),
        "old": old_baseline(region, feats),
        "has": np.array([c is not None for c in cv]),
        "lv": get("pred_levels", np.nan).astype(float),
        "direct": get("pred_height_m", np.nan).astype(float),
        "sig": get("sigma_log", np.nan).astype(float),
        "nv": get("n_views", 0).astype(int),
        "tier": get("conf_tier", "none").astype(str),
        # cv_levels.py takes the block from the crop's own rounded centroid, so use that where there is one
        "block": [(int((c["e"] if c else x) // split["block_size"]), int((c["n"] if c else y) // split["block_size"]))
                  for c, x, y in zip(cv, cx, cy)],
    }
    built = np.isin(d["s"], ["guess", "satellite"])  # the real old height; the reconstruction is for the others
    d["old"] = np.where(built, d["h"], d["old"])
    trainable = np.array([bool(c) and c["src"] in LEVEL_GT for c in cv])  # what cv_levels.py could have learned from
    d["split"] = np.array([block_split.get(b, "none") if t else "none" for b, t in zip(d["block"], trainable)])
    d["size"] = np.array(SIZES)[(d["area"] >= 400).astype(int) + (d["area"] >= 1200)]
    d["storey_h"] = d["lv"] * np.array([STOREY.get(k, 3.2) for k in d["k"]]) + ROOF_ADD
    solid = np.array([not p.get("thin") for p in props])
    unknown = set(d["s"][solid]) - MAPPED - UNMAPPED
    if unknown:
        raise SystemExit(f"{region}: unknown height sources {unknown}")
    d["block"] = np.array([f"{a}_{b}" for a, b in d["block"]])
    d = {k: v[solid] for k, v in d.items()}
    d["mapped"] = np.isin(d["s"], list(MAPPED))
    d["scored"] = (np.isin(d["s"], list(LEVEL_GT)) & d["has"] & (d["l"] >= 1) & (d["l"] <= 75))
    d["preds"], d["region"], d["preds_path"] = preds, region, path
    d["n_thin_skipped"] = int((~solid).sum())
    return d


# ---------------------------------------------------------------- calibration (val only)

def laplace_scale(resid: np.ndarray, feats: np.ndarray, bounds: list[tuple[float, float]]) -> np.ndarray:
    """Fit |residual| ~ Laplace(b), log b = c0 + c . feats. Laplace because the errors have heavy tails."""
    A = np.column_stack([np.ones(len(resid)), feats])
    r = np.abs(resid)

    def nll(c: np.ndarray) -> tuple[float, np.ndarray]:
        lb = A @ c
        q = r * np.exp(-lb)
        return float((lb + q).mean()), A.T @ (1 - q) / len(r)

    x0 = np.r_[math.log(max(r.mean(), 1e-3)), np.zeros(feats.shape[1])]
    return minimize(nll, x0, jac=True, method="L-BFGS-B", bounds=[(-6, 3), *bounds]).x


def cv_height(d: dict, cal: dict) -> np.ndarray:
    a = cal["direct_share"]
    return np.exp(a * np.log(d["direct"]) + (1 - a) * np.log(d["storey_h"]))


def cv_feats(d: dict, cal: dict) -> np.ndarray:
    return np.column_stack([np.log(np.clip(d["sig"], *cal["sigma_range"])), np.log(np.clip(d["nv"], 1, 6))])


def fused_feats(d: dict, cal: dict) -> np.ndarray:
    return np.log(np.clip(d["ru"], *cal["rel_unc_range"]))[:, None]


def cv_share(d: dict, cal: dict) -> np.ndarray:
    """Weight of CV in the combination, w_cv / (w_cv + w_f), with w = 1 / error variance."""
    var = lambda c, F: 2 * np.exp(2 * (c[0] + F @ np.asarray(c[1:])))
    w_cv = cal["cv_weight_scale"] / var(cal["cv_scale_coef"], cv_feats(d, cal))
    w_f = 1 / var(cal["fused_scale_coef"], fused_feats(d, cal))
    return w_cv / (w_cv + w_f)


def subset(d: dict, m: np.ndarray) -> dict:
    return {k: v[m] if isinstance(v, np.ndarray) else v for k, v in d.items()}


def calibrate(sg: dict) -> dict[str, Any]:
    v = subset(sg, sg["scored"] & (sg["split"] == "val"))
    if len(v["h"]) < 100:
        raise SystemExit(f"only {len(v['h'])} val buildings: too few to calibrate")
    y = np.log(v["h"])
    loss = lambda log_h: float(np.abs(log_h - y).mean())
    rng = lambda x: [float(q) for q in np.maximum(np.quantile(x, [0.01, 0.99]), 1e-3)]  # do not extrapolate past val
    cal: dict[str, Any] = {"n_val": len(y), "sigma_range": rng(v["sig"]), "rel_unc_range": rng(v["ru"])}

    grid = np.linspace(0, 1, 21)
    cal["direct_share"] = float(min(grid, key=lambda a: loss(np.log(cv_height(v, {"direct_share": a})))))
    lc, lf = np.log(cv_height(v, cal)), np.log(v["f"])
    # Less certain must never mean more weight, and more photos must never mean less
    cal["cv_scale_coef"] = laplace_scale(lc - y, cv_feats(v, cal), [(0, 3), (-2, 0)]).tolist()
    cal["fused_scale_coef"] = laplace_scale(lf - y, fused_feats(v, cal), [(0, 3)]).tolist()

    def combined(scale: float) -> np.ndarray:
        w = cv_share(v, cal | {"cv_weight_scale": scale})
        return w * lc + (1 - w) * lf
    # The two errors are correlated, which inverse variances ignore; one scale on the CV weight absorbs it
    cal["cv_weight_scale"] = float(min(2.0 ** np.arange(-3, 3.01, 0.25), key=lambda s: loss(combined(s))))
    cal["val_error_correlation"] = round(float(np.corrcoef(lc - y, lf - y)[0, 1]), 3)
    cal["val_mean_abs_log_error"] = {
        "cv_direct": loss(np.log(v["direct"])), "cv_storey": loss(np.log(v["storey_h"])), "cv_selected": loss(lc),
        "fused": loss(lf), "combined": loss(combined(cal["cv_weight_scale"]))}
    return cal


def policy(d: dict, cal: dict) -> dict[str, np.ndarray]:
    """What each unmapped building gets. Also run on held-out mapped buildings, to score exactly what ships."""
    cv, f = cv_height(d, cal), d["f"] * np.array([cal["fused_factor"][s] for s in d["size"]])
    share = cv_share(d, cal)
    full = (d["tier"] == "high") | ((d["tier"] == "medium") & (d["nv"] >= 2))
    gentle = (d["tier"] == "medium") & ~full
    gentle_share = np.minimum(share * SINGLE_MEDIUM_PULL, SINGLE_MEDIUM_CAP)
    w = np.where(full, share, np.where(gentle, gentle_share, 0.0))
    blend = lambda w: np.exp(w * np.log(np.where(d["has"], cv, 1.0)) + (1 - w) * np.log(f))
    agree = np.abs(cv - f) <= 0.25 * f
    h = np.where(full | gentle, np.clip(blend(w), H_MIN, H_MAX), np.clip(f, 2.5, H_MAX))
    return {"cv": cv, "fused": f, "agree": agree, "h": np.round(h, 1),
            "precision": blend(np.where(d["has"], share, 0.0)),
            "s": np.where(full, "cv_levels", np.where(gentle, "cv_fused", "fused")),
            "c": ((full | gentle) & agree).astype(int)}


# ---------------------------------------------------------------- scoring

def metrics(p: np.ndarray, y: np.ndarray) -> dict[str, float]:
    e, r = p - y, (p - y) / y
    pct = lambda x: round(100 * float(x), 2)
    return {"n": len(y), "medae_m": round(float(np.median(np.abs(e))), 2), "medre_pct": pct(np.median(np.abs(r))),
            "within_15_pct": pct((np.abs(r) <= .15).mean()), "within_25_pct": pct((np.abs(r) <= .25).mean()),
            "bias_pct": pct(np.median(r))}


def block_bootstrap(blocks: np.ndarray, stat: Any, reps: int = 500) -> np.ndarray:
    """stat(row numbers) over resampled 2 km blocks: neighbours share errors, so rows are not independent."""
    rng = np.random.default_rng(SEED)
    rows = [np.flatnonzero(blocks == b) for b in np.unique(blocks)]
    return np.array([stat(np.concatenate([rows[i] for i in rng.integers(len(rows), size=len(rows))])) for _ in range(reps)])


def evaluate(d: dict, cal: dict) -> dict[str, Any]:
    t = subset(d, d["scored"] & (d["split"] == "test"))
    y, n = t["h"], len(t["h"])
    if not n:
        return {"n": 0, "note": "no mapped building of this region lies in a test block"}
    p = policy(t, cal)
    methods = {"old_build_py": t["old"], "fused": t["f"], "cv_direct": t["direct"], "cv_storey": t["storey_h"],
               "cv_selected": p["cv"], "cv_fused_precision": p["precision"], "shipped_policy": p["h"]}
    groups = {"all": np.ones(n, bool)}
    groups |= {f"tier={x}": t["tier"] == x for x in TIERS}
    groups |= {"n_views=1": t["nv"] == 1, "n_views>=2": t["nv"] >= 2}
    groups |= {f"source={x}": t["s"] == x for x in sorted(LEVEL_GT)}
    groups |= {"height<12m": y < 12, "height 12-25m": (y >= 12) & (y < 25), "height 25-50m": (y >= 25) & (y < 50), "height>=50m": y >= 50}
    out: dict[str, Any] = {"n": n, "n_blocks": len(set(t["block"])),
                           "groups": {g: {k: metrics(v[m], y[m]) for k, v in methods.items()} for g, m in groups.items() if m.any()}}
    re = lambda x: np.abs(x - y) / y
    if out["n_blocks"] >= 5:
        for k in ("cv_fused_precision", "shipped_policy"):
            a, b = re(methods[k]), re(t["f"])
            ci = np.quantile(block_bootstrap(t["block"], lambda i: np.median(a[i]) - np.median(b[i])), [.025, .975])
            out[f"{k}_minus_fused_medre_points_ci95"] = [round(100 * float(q), 2) for q in ci]
    return out


def oof_check(d: dict) -> dict[str, Any]:
    """Rescore the stored fused heights on mapped buildings: far better than the published CV score would mean leakage."""
    m = np.isin(d["s"], ["hdb", "osm_levels", "osm_height"])
    doc = json.loads((ROOT / f"data/heights/{d['region']}/fused_eval.json").read_text(encoding="utf-8"))
    pub = doc["models"][doc["primary_model_key"]]["overall"]["all_solid_gt"]["medre_pct"]
    base = doc["models"]["baseline_build_py"]["overall"]["all_solid_gt"]["medre_pct"]
    out = {"fused_medre_pct": metrics(d["f"][m], d["h"][m])["medre_pct"], "fused_medre_published_pct": pub,
           "old_medre_pct": metrics(d["old"][m], d["h"][m])["medre_pct"], "old_medre_published_pct": base}
    out["ok"] = abs(out["fused_medre_pct"] - pub) < 0.5 and abs(out["old_medre_pct"] - base) < 0.5
    if not out["ok"]:
        print(f"WARNING: {d['region']} heights do not reproduce fused_eval.json: {out}")
    return out


# ---------------------------------------------------------------- unmapped buildings

def compare_unmapped(d: dict, cal: dict) -> dict[str, Any]:
    u = subset(d, ~d["mapped"] & d["has"])
    cv, f = cv_height(u, cal), u["f"]
    r = cv / f
    top = [k for k, _ in collections.Counter(u["k"]).most_common(10)]
    groups = {"all": np.ones(len(f), bool)} | {f"tier={x}": u["tier"] == x for x in TIERS}
    groups |= {f"size={x}": u["size"] == x for x in SIZES} | {f"kind={x}": u["k"] == x for x in top}
    groups |= {f"tier=high, size={x}": (u["tier"] == "high") & (u["size"] == x) for x in SIZES}
    groups |= {f"tier=high, kind={x}": (u["tier"] == "high") & (u["k"] == x) for x in top}
    return {g: {"n": int(m.sum()), "median_cv_over_fused": round(float(np.median(r[m])), 3),
                "median_abs_diff_m": round(float(np.median(np.abs(cv - f)[m])), 2),
                "agree_within_15_pct": round(100 * float((np.abs(r[m] - 1) <= .15).mean()), 1),
                "agree_within_25_pct": round(100 * float((np.abs(r[m] - 1) <= .25).mean()), 1)}
            for g, m in groups.items() if m.any()}


def fused_bias(sg: dict, cal: dict) -> dict[str, Any]:
    """Is fused off against high-confidence CV on unmapped buildings, beyond CV's own offset on val?"""
    out = {}
    cv = cv_height(sg, cal)
    high = sg["has"] & (sg["tier"] == "high")
    is_val = sg["scored"] & (sg["split"] == "val")
    for size in SIZES:
        u = np.flatnonzero(high & ~sg["mapped"] & (sg["size"] == size))
        v = np.flatnonzero(high & is_val & (sg["size"] == size))
        res = out[size] = {"n_unmapped_high": len(u), "n_val_high": len(v), "factor": 1.0}
        if len(u) < 50 or len(v) < 50:
            res["decision"] = "not applied: fewer than 50 high-confidence buildings"
            continue
        du, dv = np.log(cv[u] / sg["f"][u]), np.log(cv[v] / sg["h"][v])
        net = float(np.median(du) - np.median(dv))
        boot = block_bootstrap(sg["block"][u], lambda i: np.median(du[i])) - block_bootstrap(sg["block"][v], lambda i: np.median(dv[i]))
        lo, hi = np.quantile(boot, [.025, .975])
        factor = float(np.clip(math.exp(net / 2), .9, 1.1))  # half of the gap: gentle
        allv = is_val & (sg["size"] == size)
        err = lambda k: np.abs(np.log(sg["f"][allv] * k / sg["h"][allv]))
        safe = err(factor).mean() <= err(1).mean() and np.median(err(factor)) <= np.median(err(1))
        res |= {"median_cv_over_fused": round(math.exp(np.median(du)), 3), "cv_own_offset_on_val": round(math.exp(np.median(dv)), 3),
                "net_bias_ratio": round(math.exp(net), 3), "net_bias_ci95": [round(math.exp(lo), 3), round(math.exp(hi), 3)],
                "candidate_factor": round(factor, 3)}
        if lo <= 0 <= hi:
            res["decision"] = "not applied: not statistically significant"
        elif not safe:
            res["decision"] = "not applied: it makes val worse"
        else:
            res["decision"], res["factor"] = "applied", factor
    return out


# ---------------------------------------------------------------- per-building output

def confirm(d: dict, cal: dict) -> tuple[dict, list[dict], dict, dict]:
    p = policy(d, cal)
    cv, h, m = p["cv"], d["h"], d["mapped"]
    diff, ratio = np.abs(cv - h), cv / h
    clash = m & (d["tier"] == "high") & (d["nv"] >= 2) & ((ratio > 1.8) | (ratio < .55)) & (diff > 8)
    same = (diff <= np.maximum(.22 * h, 3.5)) | (np.abs(d["lv"] - d["l"]) <= np.maximum(1.5, .2 * d["l"]))
    usable = m & np.isin(d["tier"], ["high", "medium"])
    ok = usable & same & ~clash  # floors can match while the height clashes (tall halls): that needs a look, not a tick

    out: dict[str, dict] = {}
    for i in np.flatnonzero(ok):
        out[str(d["o"][i])] = {"c": 1}
    for i in np.flatnonzero(~m):
        e = out[str(d["o"][i])] = {"h": float(p["h"][i]), "s": str(p["s"][i])}
        if p["c"][i]:
            e |= {"c": 1, "l": max(1, int(round(d["lv"][i])))}

    log = []
    for i in np.flatnonzero(clash):
        q = d["preds"][d["o"][i]]
        log.append({"id": str(d["o"][i]), "source": str(d["s"][i]), "kind": str(d["k"][i]), "area_m2": round(float(d["area"][i]), 1),
                    "mapped_h": float(h[i]), "mapped_levels": None if np.isnan(d["l"][i]) else int(d["l"][i]),
                    "cv_h": round(float(cv[i]), 1), "cv_levels": round(float(d["lv"][i]), 1), "ratio": round(float(ratio[i]), 2),
                    "fused_h": round(float(d["f"][i]), 1), "sigma_log": float(d["sig"][i]), "n_views": int(d["nv"][i]),
                    "split": str(d["split"][i]), "photos": q.get("photos", [])})
    log.sort(key=lambda x: -abs(math.log(x["ratio"])))

    # How often would the CV height of some other building of the same source "agree"? Below this, a tick means nothing.
    def by_chance(rows: np.ndarray) -> float | None:
        rng, hits = np.random.default_rng(SEED), []
        for s in np.unique(d["s"][rows]):
            r = rows[d["s"][rows] == s]
            j = rng.permutation(r)
            hits.append((np.abs(cv[j] - h[r]) <= np.maximum(.22 * h[r], 3.5)) | (np.abs(d["lv"][j] - d["l"][r]) <= np.maximum(1.5, .2 * d["l"][r])))
        return round(100 * float(np.concatenate(hits).mean()), 1) if hits else None

    mapped_stats = {}
    for name, part in (("train (not independent)", d["split"] == "train"), ("val", d["split"] == "val"),
                       ("test", d["split"] == "test"), ("never trained on", d["split"] == "none")):
        r = np.flatnonzero(usable & part)
        if len(r):
            mapped_stats[name] = {"n_with_usable_cv": len(r), "confirmed": int(ok[r].sum()), "confirmed_pct": round(100 * float(ok[r].mean()), 1),
                                  "agree_by_chance_pct": by_chance(r), "strong_contradictions": int(clash[r].sum())}
    full = p["s"] == "cv_levels"
    un = ~m
    counts = {
        "solid_buildings": len(h), "thin_skipped": d["n_thin_skipped"], "mapped": int(m.sum()), "mapped_confirmed": int(ok.sum()),
        "mapped_confirmed_not_from_training_labels": int((ok & (d["split"] != "train")).sum()),
        "mapped_discrepancies": len(log), "unmapped": int(un.sum()),
        **{f"unmapped_{s}": int((un & (p["s"] == s)).sum()) for s in ("cv_levels", "cv_fused", "fused")},
        "unmapped_confirmed": int((un & (p["c"] == 1)).sum()),
        "unmapped_cv_levels_but_fused_differs_over_25_pct": int((un & full & ~p["agree"]).sum()),
        "unmapped_median_abs_change_from_old_m": round(float(np.median(np.abs(p["h"] - d["old"])[un])), 2) if un.any() else None,
    }
    return out, log, counts | {"mapped_by_cv_split": mapped_stats}, p


# ---------------------------------------------------------------- audit sheets

def draw_sheets(d: dict, p: dict, log: list[dict], out_dir: pathlib.Path) -> None:
    from PIL import Image, ImageDraw, ImageFont

    crops = d["preds_path"].parent / "cv_crops"
    if not (crops / "manifest.jsonl").exists():
        crops = ROOT / "data/heights/singapore/cv_crops"
    row = {str(o): i for i, o in enumerate(d["o"])}
    high = np.flatnonzero(~d["mapped"] & (p["s"] == "cv_levels") & (d["tier"] == "high"))

    # One random building per height band, new kinds first: a fair sample, not the best-looking cases
    rng = np.random.default_rng(SEED)
    pool, picks, kinds = rng.permutation(high), [], set()
    edges = [0, 8, 12, 18, 25, 40, 60, 90, 1e9]
    for lo, hi in zip(edges, edges[1:]):
        band = [i for i in pool if lo <= p["h"][i] < hi]
        band.sort(key=lambda i: d["k"][i] in kinds)
        for i in band[:1]:
            picks.append(i); kinds.add(d["k"][i])
    picks += [i for i in pool if i not in picks][:8 - len(picks)]
    change = p["h"] - d["old"]
    backed = high[np.sign(change[high]) == np.sign((p["cv"] - d["old"])[high])]  # CV itself moves the same way
    sheets = {"audit_confirmed_upgrades": picks,
              "audit_biggest_corrections": list(backed[np.argsort(-np.abs(change[backed]), kind="stable")][:8]),
              "audit_mapped_discrepancies": [row[x["id"]] for x in log[:8]]}

    wanted = {d["preds"][d["o"][i]]["photos"][0]["crop"] for ii in sheets.values() for i in ii}
    man = {}
    with open(crops / "manifest.jsonl", encoding="utf-8") as fh:
        for line in fh:
            if line.strip() and (r := json.loads(line))["crop"] in wanted:
                man[r["crop"]] = r

    try:
        font = ImageFont.truetype("consola.ttf", 12)
    except OSError:
        font = ImageFont.load_default()
    W, H, BAR = 256, 384, 62
    ch = H - BAR  # the crop is shrunk to sit above the caption, so the ground floors stay visible
    cw = round(W * ch / H)
    left = (W - cw) // 2
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, rows in sheets.items():
        path = out_dir / f"{name}.jpg"
        if not rows:
            path.unlink(missing_ok=True)  # never leave a sheet from an earlier run
            print(f"{name}: nothing to show")
            continue
        sheet = Image.new("RGB", (4 * W, 2 * H), (24, 24, 24))
        for n, i in enumerate(rows):
            r = man[d["preds"][d["o"][i]]["photos"][0]["crop"]]
            with Image.open(crops / r["crop"]) as im:
                tile = Image.new("RGB", (W, H))
                tile.paste(im.convert("RGB").resize((cw, ch), Image.Resampling.LANCZOS), (left, 0))
            g = ImageDraw.Draw(tile)
            half = math.tan(math.radians(r.get("hfov_deg", 48.0) / 2))
            x0, x1 = (left + float(np.clip((math.tan(a) / half + 1) * cw / 2, 1, cw - 2)) for a in sorted((r["az_lo"], r["az_hi"])))
            for y, tick in ((3, 7), (ch - 4, -7)):
                g.line([(x0, y + tick), (x0, y), (x1, y), (x1, y + tick)], fill=(0, 220, 230), width=1)
            floors = "" if np.isnan(d["l"][i]) else f" {d['l'][i]:.0f} fl"
            last = f"kept, {d['nv'][i]} photos, needs a look" if d["mapped"][i] else f"FINAL {p['h'][i]:.1f} m"
            old = (f"{d['s'][i]} {d['h'][i]:.1f} m{floors}" if d["mapped"][i] else f"old {d['old'][i]:.1f} m")
            for j, text in enumerate((f"{d['o'][i]} {d['k'][i]}", old,
                                      f"fused {d['f'][i]:.1f} m | CV {d['lv'][i]:.1f} fl = {p['cv'][i]:.1f} m", last)):
                g.text((4, ch + 2 + 14 * j), text[:36], font=font, fill=(255, 230, 90) if j == 3 else (240, 240, 240))
            sheet.paste(tile, (n % 4 * W, n // 4 * H))
        sheet.save(path, quality=92)
        print(f"{name}: {len(rows)} tiles -> {path}")


# ---------------------------------------------------------------- report

def print_eval(title: str, ev: dict) -> None:
    print(f"\n{title}: {ev['n']} buildings")
    if not ev["n"]:
        return
    print(f"  {'group':<20}{'method':<20}{'n':>6}{'MedAE m':>9}{'MedRE %':>9}{'<=15 %':>8}{'<=25 %':>8}{'bias %':>8}")
    for g, ms in ev["groups"].items():
        for k, x in ms.items():
            print(f"  {g:<20}{k:<20}{x['n']:>6}{x['medae_m']:>9}{x['medre_pct']:>9}{x['within_15_pct']:>8}{x['within_25_pct']:>8}{x['bias_pct']:>8}")
    for k, v in ev.items():
        if k.endswith("ci95"):
            print(f"  {k}: {v}")


def write_json(path: pathlib.Path, doc: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=1, allow_nan=False), encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--region", default="singapore")
    ap.add_argument("--sheets", action="store_true", help="also draw the visual audit contact sheets")
    ap.add_argument("--preds", type=pathlib.Path, help="use this cv_predictions.json instead (dry runs)")
    ap.add_argument("--out-root", type=pathlib.Path, default=ROOT, help="write outputs under this folder (dry runs)")
    a = ap.parse_args()

    sg = load_region("singapore", a.preds)
    cal = calibrate(sg)
    bias = fused_bias(sg, cal)
    cal["fused_factor"] = {s: b["factor"] for s, b in bias.items()}
    d = sg if a.region == "singapore" else load_region(a.region, a.preds)

    ev = evaluate(sg, cal)
    out, log, counts, p = confirm(d, cal)
    report = {"region": a.region, "predictions": str(d["preds_path"]), "limits": __doc__.split("reading the numbers:")[1].strip(),
              "calibration_on_singapore_val": cal, "input_check": oof_check(d), "singapore_test": ev,
              "unmapped_cv_vs_fused": compare_unmapped(d, cal), "fused_bias_check_singapore": bias, "counts": counts}
    if d is not sg:
        report["region_test"] = evaluate(d, cal)

    hd = a.out_root / f"data/heights/{a.region}"
    write_json(hd / "cv_confirm_report.json", report)
    write_json(hd / "cv_discrepancies.json", log)
    overall = {k: v for k, v in ev["groups"]["all"].items()} if ev["n"] else {}
    doc = {"meta": {"region": a.region, "counts": counts, "singapore_test": overall,
                    "note": "h, s, c, l are left out when empty; a solid building not listed keeps its mapped height, unconfirmed"},
           "buildings": out}
    gz = a.out_root / f"pipeline/heights_cv_{a.region}.json.gz"
    gz.parent.mkdir(parents=True, exist_ok=True)
    gz.write_bytes(gzip.compress(json.dumps(doc, separators=(",", ":"), allow_nan=False).encode(), 9, mtime=0))

    print("calibration (val):", json.dumps(cal))
    print("input check:", json.dumps(report["input_check"]))
    print_eval("Singapore held-out test blocks", ev)
    if d is not sg:
        print_eval(f"{a.region} buildings in test blocks", report["region_test"])
    print("\nUnmapped buildings, CV against fused")
    for g, x in report["unmapped_cv_vs_fused"].items():
        print(f"  {g:<36}{x}")
    print("\nFused bias against high-confidence CV")
    for g, x in bias.items():
        print(f"  {g:<16}{x}")
    print("\n" + json.dumps(counts, indent=1))
    print(f"\nwrote {gz} ({gz.stat().st_size / 1e6:.2f} MB), {hd / 'cv_confirm_report.json'}, {hd / 'cv_discrepancies.json'}")
    if a.sheets:
        draw_sheets(d, p, log, hd / "cv_audit_sheets")


if __name__ == "__main__":
    main()
