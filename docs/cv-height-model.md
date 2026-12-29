# Multi-source 3D height fusion and street-level CV {#cv_height_model}

This page documents the v1.1.0 building-height pipeline: multi-source geospatial feature fusion (`height_features.py`, `height_fusion.py`), street-level computer vision floor-counting (`cv_harvest.py`, `cv_levels.py`), and held-out precision-weighted calibration and confirmation (`cv_confirm.py`).
Accuracy estimates come from spatial evaluation on 2 km × 2 km SVY21 blocks. Agreement counts also include training and validation examples. The saved reports are `fused_eval.json`, `cv_eval_*.json` and `cv_confirm_report.json`.

## 1. Problem and overview

In v1.0.x, 64,800 of Singapore's 132,740 buildings (48.8%) had no mapped height or floor count and fell back to coarse class defaults (for example 9 m for untagged buildings, 30 to 36 m for residential). Another 21,610 (16.3%) used a single-source Google Open Buildings 2.5D lookup. In Boon Lay, 3,207 of 8,527 buildings (37.6%) sat on defaults and 759 (8.9%) on a linear rule for large footprints only.

v1.1.0 replaces all non-thin unmapped (`guess` and `satellite`) heights with a three-stage pipeline:

```text
  8 raw geospatial sources           4,625 KartaView 360 panos
  (GBA, Google 2.5D, Overture,       (20 districts, 275.6 km2)
   GLO-30, GEDTM30, OSM, HDB)                    |
              |                            cv_harvest.py
      height_features.py              89,075 leak-free 5-ch crops
      114 base features                 across 57,740 buildings
              |                                  |
      height_fusion.py                      cv_levels.py
  5-fold 2 km spatial-block          ConvNeXt-Tiny + ResNet-34 + TTA
  LightGBM (median + q15/q85)        heteroscedastic Laplace head
              |                                  |
              +----------------+-----------------+
                               |
                         cv_confirm.py
             fitted strictly on Singapore val (n = 2,528)
             scored on held-out test (n = 2,592, 18 blocks)
                               |
              pipeline/heights_cv_<region>.json.gz
                               |
                           build.py
         replaces non-thin guess/satellite; sets c=1 confirmations
```

Mapped buildings (`hdb`, `osm_height`, `osm_levels`, `photo`) keep their mapped heights. Street-level CV either confirms them (`c = 1`) or logs strong contradictions for visual audit without overwriting them.

## 2. Data sources and feature engineering (`height_features.py`)

`pipeline/height_features.py` reads 8 local inputs per region:

1. `data/rt/<region>/footprints.jsonl` (OSM + HDB merged building footprints, areas, tags and mapped heights)
2. `data/raw/<region>/gba.geojson` (GlobalBuildingAtlas LoD1 polygons, heights and variances; CC BY-NC 4.0)
3. `data/raw/<region>/overture.geojson` (Overture Maps 2026-12-16.0 semantic `subtype` and `class` only)
4. `data/raw/<region>/h_google.tif` and `p_google.tif` (Google Open Buildings 2.5D Temporal v1, 4 m height and presence rasters)
5. `data/raw/<region>/dem_glo30.tif` (Copernicus GLO-30 30 m digital surface model)
6. `data/raw/<region>/dtm_bare.tif` (GEDTM30 30 m bare-earth terrain model)
7. `data/raw/<region>/osm_landuse.json` (OSM park, forest, scrub and water polygons)
8. `pipeline/heights_<region>.json` (used only to reproduce the exact v1.0 baseline during evaluation)

### Leak-free Overture handling

All 2,944 Overture height values and all 36,060 Overture floor values in Singapore carry `dataset == "OpenStreetMap"`. They are copies of OSM, not independent measurements. `height_features.py` stores them only in auxiliary arrays outside the feature matrix `X` so models trained on `osm_height` and `osm_levels` never see them. Only Overture's semantic `subtype` (13 categories), `class` (62 categories), and footprint overlap metrics enter `X`.

### Feature inventory

`height_features.py` extracts **114** base features in 10 groups (`features.npz`):

| Group | Count | Content |
|---|---|---|
| `gba` | 12 | Best-IoU height, variance, std, CV, area-weighted mean/max height, IoU, footprint overlap, total coverage, source ID (`osm`/`google`/`ms`), valid flag, match count |
| `overture_semantic` | 5 | Subtype ID, class ID, IoU, footprint overlap, match flag (no height or floors) |
| `google_25d` | 17 | All-pixel and `p > 0.4` height percentiles (`p50`, `p80`, `p90`, `max`, `mean`, `std`, `spread`), presence stats, pixel counts, `p > 0.4` pixel fraction |
| `dsm_dtm` | 8 | GLO-30 minus GEDTM30 at centroid, footprint mean/max/p90, 90 m local max/mean, raw DTM and DSM elevations |
| `osm_landuse` | 7 | Inside park/forest/scrub/water flags and distances to nearest park, forest and water |
| `geometry_and_meta` | 23 | Area, log area, perimeter, compactness, minimum rotated rectangle width/length/aspect, elongation, rectangularity, convexity, vertices, parts, holes, OSM kind/defaults/storey height, thin flag, name/block flags, SVY21 coordinates, distance to CBD |
| `spatial_density_and_source_nbr` | 10 | Nearest building distance, k=10 distance and median area, counts and coverage within 50/150/300 m, k=10 neighbor median GBA and Google heights |
| `spatial_known_height_nbr_loo` | 19 | Nearest k=1, k=5, k=15 known-height neighbor distances, medians, means, stds, IQRs, IDW heights, similar-area neighbor median/count, same-kind k=5 distance/median (strictly recomputed per fold at train time) |
| `spatial_known_height_nbr_block_oof` | 7 | Precomputed 1 km Latin-square block-OOF neighbors (dropped in `height_fusion.py`) |
| `cross_source` | 6 | GBA vs Google diffs/ratios/means, GBA/Google vs DSM-DTM diffs, available source count |

Before training, `height_fusion.py` drops the 7 precomputed block-OOF neighbor columns (so fold-clean runtime recomputation is the only source of known-height neighbors) and appends **13** derived physical features (GBA vs Google `p50` ratios/diffs, Google `p80/p50` and `p90-p50` spreads, self-vs-neighbor height and area ratios, DSM vs local 90 m max). This yields **101 features** for Model A (no known-height neighbors) and **120 features** for Model B (full).

### Coverage on unmapped solid buildings (Singapore, n = 85,433)

| Raw height source | Coverage on unmapped solid | Raw GT MedRE (Singapore) | Raw GT bias | Raw GT Pearson r |
|---|---|---|---|---|
| GBA LoD1 (best IoU) | 92.36% | 40.05% | -24.59% | 0.527 |
| Google 2.5D `p50` (`p > 0.4`) | 93.86% | 27.29% | +16.79% | 0.809 |
| GBA OR Google (`p > 0.4`) | **98.72%** | — | — | — |
| GBA AND Google (`p > 0.4`) | **87.50%** | — | — | — |
| DSM minus DTM (GLO-30 - GEDTM30) | **100.00%** | 94.59% (center) | -94.53% | 0.028 |

GBA underestimates tall Singapore blocks by roughly 25%, Google 2.5D overestimates dense blocks by roughly 17%, and raw 30 m DSM minus DTM is nearly uncorrelated with building height (`r = 0.028`). None is usable raw; combining them with footprint geometry and spatial context fixes both bias and dispersion.

## 3. Spatial-block LightGBM height fusion (`height_fusion.py`)

### Validation design and multi-scale neighbor masking

Training and out-of-fold evaluation use strict 5-fold `StratifiedGroupKFold` grouped by **2 km x 2 km** SVY21 blocks and stratified by ground-truth source (`hdb`, `osm_levels`, `osm_height`, `photo`), covering **45,377** solid GT buildings across **168** blocks. Hard assertions verify that validation block IDs are strictly disjoint from both the training set and the neighbor KDTree reference pool.

During training of Model B, each training building's known-height neighbor features are recomputed against the training pool with a randomly sampled minimum exclusion radius from `{0, 120, 300, 800}` m (probabilities `0.20, 0.30, 0.25, 0.25`). This prevents the tree ensemble from over-relying on immediate next-door blocks and teaches distance-aware weighting across both in-estate fill-in (`d >= 120 m`, matching unmapped buildings' 117.5 m median neighbor distance) and out-of-block generalization.

### Targets and models

All height models predict `log1p(h)` (`clip(expm1(pred), 2.5, 300)`):

- **Median point estimate** (`regression_l1`): Model A (101 features, no GT neighbors) and Model B (120 features, primary).
- **Uncertainty bounds** (`quantile`, `alpha = 0.15` and `alpha = 0.85`): per-building `[h_lo, h_hi]` and relative half-width `rel_unc = (h_hi - h_lo) / (2 * h_pred)`.
- **Auxiliary floor model** (`regression_l1` on `log1p(levels)`): trained on `hdb` + `osm_levels` (`n = 41,750`), achieving OOB MedAE **0.73** floors, MAE `1.67` floors, within +/-1 floor `59.92%`, within +/-2 floors `78.01%`.

### Spatial-block accuracy: Singapore OOB and Boon Lay transfer

For Boon Lay (`n = 4,458` solid GT), every building is evaluated strictly with the Singapore fold that held out its 2 km x 2 km SVY21 block (and a neighbor KDTree excluding all held-out blocks). The Singapore transfer model is selected over a Boon Lay local model because it achieves higher correlation (`r = 0.897` vs `0.884`), slightly better in-estate accuracy (`14.20%` MedRE), and 10x larger island-wide training diversity.

| Region and model | N eval | MedAE (m) | MedRE (%) | Within 15% | Within 25% | Bias (%) | Pearson r |
|---|---|---|---|---|---|---|---|
| **Singapore (2 km OOB)** `baseline_build_py` (v1.0) | 45,377 | 4.20 | 21.62 | 27.97% | 56.82% | -2.02 | 0.676 |
| Singapore `raw_gba_lod1` | 40,073 | 6.42 | 40.05 | 17.58% | 30.26% | -24.59 | 0.527 |
| Singapore `raw_google_25d_p50` | 41,281 | 4.84 | 27.29 | 29.24% | 46.48% | +16.79 | 0.809 |
| Singapore `model_a_no_nbr` (101 features) | 45,377 | 2.58 | 13.50 | 53.30% | 68.82% | +0.93 | 0.832 |
| **Singapore `model_b_full_2km_oob` (primary)** | **45,377** | **2.50** | **13.16** | **53.95%** | **69.38%** | **+0.71** | **0.827** |
| Singapore `model_b_in_estate_d120m` | 45,377 | 2.41 | 12.45 | 55.13% | 70.02% | +0.54 | 0.835 |
| **Boon Lay (transfer OOB)** `baseline_build_py` (v1.0) | 4,458 | 11.94 | 49.65 | 6.98% | 20.68% | -27.18 | 0.363 |
| Boon Lay `baseline_heights_singapore` | 4,458 | 5.18 | 26.37 | 29.74% | 47.96% | -5.26 | 0.763 |
| Boon Lay `model_a_no_nbr` | 4,458 | 3.13 | 16.00 | 48.07% | 65.95% | -0.74 | 0.893 |
| **Boon Lay `model_b_full_2km_oob` (primary)** | **4,458** | **3.03** | **14.60** | **51.08%** | **69.09%** | **-0.59** | **0.897** |
| Boon Lay `local_model_b_2km_oob` | 4,458 | 2.97 | 14.22 | 52.42% | 68.98% | -0.29 | 0.884 |

Top gain features in Model B are `google_h_p80` (16.88%), `google_h_p90` (10.10%), `overture_class_id` (3.29%), `nbr_sim_area_h_med` (2.22%), `nbr_same_kind_k5_h_med` (1.83%), `google_h_p80_p40` (1.77%), and `dist_cbd_km` (1.75%).

### Uncertainty calibration (Singapore OOB, target 70% interval)

Overall `[q15, q85]` interval coverage is **59.38%** (slightly under-dispersed relative to the nominal 70%, which `cv_confirm.py` later re-calibrates on held-out `val`), with overall median `rel_unc = 20.23%`. Quartile ordering is strictly monotonic:

| `rel_unc` quartile | N | `rel_unc` range (%) | Actual MedRE (%) | Interval coverage (%) |
|---|---|---|---|---|
| Q1 (most certain) | 11,344 | 0.0 to 11.7 | **4.98** | 56.30 |
| Q2 | 11,344 | 11.7 to 20.2 | **10.70** | 56.51 |
| Q3 | 11,344 | 20.2 to 34.6 | **17.75** | 61.26 |
| Q4 (least certain) | 11,345 | 34.6 to 372.1 | **31.11** | 63.45 |

## 4. Street-level CV harvesting and 5-channel tilt-shift projection (`cv_harvest.py`)

`pipeline/cv_harvest.py` extracts facade crops from open KartaView 360 SPHERE panoramas across **20 non-overlapping districts** spanning **275.6 km2** (`0.0 km2` pairwise overlap). The harvested Singapore corpus contains **89,075 crops** across **57,740 non-thin buildings** (`>= 25 m2`) drawn from **4,625** distinct panoramas (mean 1.54 views per building, capped at 3 views per building across distinct distance bands `<55 m`, `55 to 110 m`, `110 to 175 m` with at least 15 degrees azimuth separation).

### Fixed zero-pitch tilt-shift geometry (zero height leakage)

Every crop uses the exact same camera parameters regardless of the target building's modelled height `h`:

- Resolution: **256 x 384** px (width x height)
- Horizontal field of view: **48 degrees** (`-24` to `+24` deg), aimed at the footprint's azimuth midpoint (or nearest wall when angular width exceeds 44 deg)
- Vertical elevation span: **-6 to +46 degrees** (asymmetric zero-pitch rectilinear)
- Distance window: **16 to 175 m** from camera to nearest footprint wall; minimum angular width **3.5 degrees**
- Camera height: **`CAM_H = 2.5 m`** above road DTM (`zc = dtm_cam + 2.5`)

Pixel mapping uses exact floor-modulo wrap-around `floor(((A / 2pi) + 0.5) * W) % W` to prevent single-pixel seam artefacts at `+/-pi`. Because camera pitch is fixed at zero, vertical building edges stay parallel (no keystoning) and physical elevation above ground is strictly linear in image row.

### Quality and occlusion filters (all independent of prior height `h`)

1. **Zenith-tilt and dark-frame filter:** rejects panoramas whose middle strip has mean luminance `< 22`, or whose black zenith cap varies by more than **12 degrees** peak-to-peak across 24 columns (98.3% of KartaView panoramas carry a black zenith cap around `42.7` deg median).
2. **Leak-free ray-occlusion filter:** marches at 3.5 m steps from camera to target wall and rejects views where any other building subtends **> 10 degrees** elevation, or where tree canopy subtends **> 12 degrees** elevation on **> 55%** of ray steps.
3. **Crop RGB quality filter:** checks the target azimuth columns in rows `90..350` (~0 to 35 deg elevation, below the zenith cap) and rejects crops with `> 55%` dark pixels (`lum < 18`), `> 62%` green pixels (`2G - R - B > 18`), or horizontal edge sharpness `< 2.0`.

### 5-channel tensor and 3-float geometric vector

Each crop is packed into a `(5, 384, 256)` float32 tensor plus a 3-float vector fed into the MLP fusion head:

- **Channels 0..2:** ImageNet-normalized RGB.
- **Channel 3 (`target_mask`):** `1.0` for pixel columns inside `[az_lo, az_hi]` of the target footprint, decaying outside as `exp(-0.5 * (dist_rad / 0.04)^2)`.
- **Channel 4 (`z_rel_map`):** exact height above the target building's ground elevation `zq`, scaled by 50 m and clipped to `[-0.5, 4.0]`:
  ```text
  v(row)       = tan(46 deg) - ((row + 0.5) / 384) * (tan(46 deg) - tan(-6 deg))
  z_rel(row)   = (zc + dist * v(row) - zq) / 50.0
  ```
- **Geometric vector `geo`:** `[log(max(dist, 5)) / 5, (zc - zq) / 10, min(az_hi - az_lo, 1.5)]`.

No prior height `h`, footprint area, land use, or OSM tag enters the harvester, the tensor, or the neural network.

## 5. Two-architecture GPU CV ensemble (`cv_levels.py`)

### Architecture, loss and spatial split

`LevelCounterNet` expands the first convolution of an ImageNet-pretrained backbone from 3 to 5 channels (preserving RGB weights and zero-initializing channels 3 and 4), concatenates its pooled visual features with a 32-dim MLP over `geo`, and projects to a 256-dim shared representation with three heads:

1. **Primary head:** heteroscedastic Laplace parameters `[mu, log_b]` for `log1p(gt_levels)`, with scale `b = softplus(log_b) + 0.03` and loss `|y - mu| / b + log(b)`.
2. **Auxiliary height head:** `SmoothL1` (`beta = 0.15`, weight `0.5`) on `log1p(gt_height)`.
3. **Auxiliary bucket head:** 8-class CrossEntropy (weight `0.25`) over floor buckets `1`, `2`, `3-4`, `5-8`, `9-12`, `13-18`, `19-25`, `26+`.

Training uses inverse-frequency bucket sample weights (capped at `4.0`), horizontal-flip augmentation (negating `[az_lo, az_hi]`), color jitter, and Gaussian RGB noise. Two diverse backbones share the exact same **2 km x 2 km** SVY21 spatial split (`seed = 42`): **85 train / 18 val / 18 test** blocks (**11,920 / 2,528 / 2,592** GT buildings from `hdb` and `osm_levels`, `1 <= floors <= 75`):

- **`ConvNeXt-Tiny`:** trained 14 epochs (35.5 min), best checkpoint at **epoch 14** (val MAE `3.5223` floors).
- **`ResNet-34`:** trained 12 epochs (21.7 min, `--split-from` ConvNeXt), best checkpoint at **epoch 10** (val MAE `3.4244` floors).

At inference (`--tta`), each model runs original and horizontally flipped passes. Predictions across TTA passes, across both architectures, and across multiple views of each building are merged by inverse-variance weighting `w = 1 / (b^2 + 1e-4)`, adding both aleatoric variance and epistemic (between-pass / between-model / between-view) disagreement into `sigma_log`. Confidence tiers are calibrated at the 45th and 80th percentiles of held-out `sigma_log`: `high <= 0.17562`, `medium <= 0.34381`, `low > 0.34381`.

### Held-out Singapore test-set metrics (`n = 2,592` buildings, `4,136` views)

| Model / slice | N | MAE (fl) | MedAE (fl) | Within +/-1 fl | Within +/-1 int fl | Within +/-2 int fl | MedRE (%) | Spearman rho |
|---|---|---|---|---|---|---|---|---|
| `ConvNeXt-Tiny` (single arch) | 2,592 | 4.211 | 1.749 | 35.76% | 45.37% | 59.57% | 33.29 | 0.3321 |
| `ResNet-34` (single arch) | 2,592 | 4.240 | 1.823 | 35.07% | 44.06% | 57.56% | 35.43 | 0.3790 |
| **2-arch ensemble + TTA (all)** | **2,592** | **4.090** | **1.719** | **35.92%** | **46.53%** | **59.88%** | **32.04** | **0.4365** |
| Ensemble Q1 (lowest `sigma_log`) | 648 | **1.968** | **0.733** | **58.18%** | 67.75% | 75.93% (cont. +/-2 fl) | **15.69** | — |
| Ensemble Q2 | 648 | 3.862 | 1.445 | 36.88% | 50.77% | 58.33% (cont. +/-2 fl) | 26.60 | — |
| Ensemble Q3 | 648 | 4.840 | 1.994 | 30.40% | 41.98% | 50.15% (cont. +/-2 fl) | 37.67 | — |
| Ensemble Q4 (highest `sigma_log`) | 648 | 5.691 | 3.730 | 18.21% | 25.62% | 33.80% (cont. +/-2 fl) | 70.50 | — |

The ensemble improves both floor accuracy and uncertainty ranking (`rho` rises from `0.332` / `0.379` to `0.4365`), separating clean front-facing facades (`Q1`: `0.733` fl MedAE, `15.69%` MedRE) from occluded or distant views (`Q4`: `3.730` fl MedAE, `70.50%` MedRE).

## 6. Calibration, precision-weighted confirmation and shipped policy (`cv_confirm.py`)

### Held-out calibration on Singapore `val` (`n = 2,528`)

Every calibration constant in `pipeline/cv_confirm.py` is fitted strictly on Singapore `val` and applied unchanged to every region. `test` blocks are only ever scored.

1. **CV height combination:** `log h_cv = 0.75 * log h_direct + 0.25 * log h_storey` (`direct_share = 0.75`), where `h_storey = pred_levels * storey(kind) + 1.0`.
2. **Heteroscedastic error variances:** heavy-tailed Laplace scale models fitted to `|log pred - log y|` on `val` (`var = 2 * b^2`):
   ```text
   log b_cv =  0.434 + 0.741 * log(clip(sigma_log)) - 0.345 * log(clip(n_views, 1, 6))
   log b_f  = -0.403 + 0.816 * log(clip(rel_unc))
   ```
3. **Correlated-error weight discount:** CV and fused log-errors have Pearson correlation **`0.454`** on `val`. A single scale factor **`cv_weight_scale = 0.125`** absorbs this correlation:
   ```text
   w_cv  = 0.125 / var_cv
   w_f   = 1.0   / var_f
   share = w_cv / (w_cv + w_f)
   ```
4. **Global fused bias check:** tested high-confidence CV against `fused` across unmapped size bands (`<400`, `400-1200`, `>=1200 m2`). Candidate shifts made `val` error worse in all three bands, so **`fused_factor = 1.0`** everywhere.

### Shipped unmapped policy

For each solid unmapped building (`guess` or `satellite`), `cv_confirm.py` blends in log space `exp(w * log h_cv + (1 - w) * log h_fused)` and rounds to 0.1 m. For both blends, agreement means `abs(h_cv - h_fused) <= 0.25 * h_fused` before blending and rounding. A disagreement leaves the blended height in place and suppresses both the confirmation and the CV floor count. An omitted flag means false.

| Source code | Condition | CV weight `w` | Confirmed (`c`) | Floor count (`l`) |
|---|---|---|---|---|
| `cv_levels` | `tier == high` OR (`tier == medium` AND `n_views >= 2`) | `share` | Only on agreement | `max(1, round(pred_levels))` on agreement |
| `cv_fused` | `tier == medium` AND `n_views == 1` | `min(0.5 * share, 0.45)` | Only on agreement | `max(1, round(pred_levels))` on agreement |
| `fused` | `tier == low` OR no CV view | `0` | `0` | none |

### Held-out test-set results (Singapore `test`, `n = 2,592`, 18 blocks)

| Slice | N | `old_build_py` MedRE | `fused` MedRE | `shipped_policy` MedRE | `shipped` MedAE (m) | `shipped` within 15% | `shipped` bias (%) |
|---|---|---|---|---|---|---|---|
| **All test buildings** | 2,592 | 21.62% | 15.72% | **15.69%** | 2.80 | 48.96% | +1.53 |
| **`tier = high`** | 1,166 | 21.62% | 12.08% | **11.31%** | 2.60 | 56.00% | **0.00** |
| `tier = medium` | 907 | 21.62% | 18.21% | 18.49% | 3.10 | 44.43% | +3.41 |
| `tier = low` | 519 | 21.62% | 21.08% | 21.21% | 3.00 | 41.04% | +5.33 |
| `n_views = 1` | 1,504 | 21.62% | 13.40% | 13.51% | 2.60 | 52.93% | 0.00 |
| **`n_views >= 2`** | 1,088 | 21.62% | 19.53% | **18.92%** | 3.10 | 43.47% | +6.16 |
| `source = hdb` | 679 | 20.61% | 10.91% | **10.42%** | 3.30 | 61.27% | -0.70 |
| `source = osm_levels` | 1,913 | 21.62% | 19.22% | **18.92%** | 2.60 | 44.59% | +2.70 |
| `height 25-50 m` | 588 | 22.89% | 11.73% | **11.27%** | 4.30 | 59.35% | -0.47 |
| `height >= 50 m` | 356 | 24.05% | 18.18% | **17.65%** | 12.35 | 44.10% | -16.23 |

The overall change in median relative error (MedRE) from adding CV to fusion is statistically inconclusive. A 500-replicate bootstrap over 2 km blocks gives a 95% interval of **−0.86 to +0.26 percentage points** for the blend minus fusion. The medium-confidence and single-view groups had slightly higher MedRE with the blend.

Median absolute error (MedAE) measures the typical miss in metres. A lower MedRE can coincide with a higher MedAE. Each row below follows the same order, from v1.0 to fusion alone to the final blend.

| Test subset | MedAE in metres | MedRE | Share within 25% |
|---|---|---|---|
| Singapore, all 2,592 buildings | 3.47 → 2.86 → 2.80 | 21.62% → 15.72% → 15.69% | 62.77% → 63.08% → 63.54% |
| Singapore, 1,166 high-confidence buildings | 2.20 → 2.59 → 2.60 | 21.62% → 12.08% → 11.31% | 70.15% → 68.70% → 69.47% |
| Singapore, 1,088 buildings with two or more views | 2.18 → 3.19 → 3.10 | 21.62% → 19.53% → 18.92% | 65.99% → 57.08% → 58.64% |
| Boon Lay, 543 buildings in three blocks | 14.40 → 3.62 → 3.60 | 47.06% → 13.96% → 14.32% | 16.39% → 72.56% → 72.56% |
| Boon Lay, 242 high-confidence buildings | 16.50 → 3.58 → 3.50 | 48.81% → 12.53% → 11.95% | 15.70% → 80.99% → 80.58% |

### Unmapped agreement, mapped confirmations and discrepancy audit

- **Unmapped CV vs fusion agreement (Singapore, `n = 39,156`):** overall `59.6%` agree within 25% (median absolute difference `1.58 m`); on `tier = high` (`n = 27,794`), **`67.9%`** agree within 25% with median absolute difference **`1.30 m`**.
- For mapped buildings with high or medium confidence, the height must agree within the greater of 22% or 3.5 m, or the floor count within the greater of 20% or 1.5 floors. A strong height contradiction overrides floor agreement. The following table groups the 14,793 mapped confirmations by the role each building played in CV fitting and evaluation.

| CV split (Singapore mapped buildings with usable CV) | N | Confirmed | Confirmed (%) | Agree by chance (%) | Strong contradictions |
|---|---|---|---|---|---|
| `train` (**not independent** — CV training labels) | 11,456 | 11,194 | 97.7% | 37.4% | 12 |
| `val` (checkpoint selection and calibration) | 2,149 | 1,492 | 69.4% | 44.2% | 39 |
| `test` (held-out labels) | 2,073 | 1,337 | 64.5% | 36.2% | 37 |
| No CV label, e.g. `osm_height` (any block) | 1,229 | 770 | 62.7% | 44.2% | 24 |

Of the **3,599** mapped confirmations in Singapore that were outside the CV training labels, **1,858** were in test blocks, 1,502 in validation blocks and 239 in training blocks. The test-block total includes 1,337 held-out labels and 521 buildings without CV labels. In Boon Lay, 350 mapped confirmations did not use CV training labels.

| Map | Mapped CV confirmations | Unmapped CV confirmations | Additional hand checks | Total with `c = 1` |
|---|---|---|---|---|
| Singapore | 14,793 | 22,791 | 6 | **37,590** |
| Boon Lay | 2,230 | 1,319 | 6 | **3,555** |

The 25% agreement rule removes the confirmation and floor count from 10,655 `cv_levels` buildings in Singapore and 849 in Boon Lay compared with the first candidate. The pilot overlaps the island map.

- **Mapped discrepancies:** **112** Singapore and **44** Boon Lay mapped buildings have high-confidence multi-view CV (`tier = high`, `n_views >= 2`) strongly contradicting the mapped height (`ratio > 1.8` or `< 0.55` AND `|diff| > 8 m`). They are **left untouched** in the map and logged to `data/heights/<region>/cv_discrepancies.json` with contact sheets in `data/heights/<region>/cv_audit_sheets/*.jpg` for manual review.

## 7. Reproducing the pipeline

Use only model bundles generated in your own trusted workspace. The transfer stage loads a Python pickle, which can execute code. The distributed map and desktop application do not require these bundles.

For a map rebuild with the supplied height tables, follow [the base map guide](base-map.md). No model training or photo harvest is required. To regenerate confirmation flags from existing feature matrices, fused heights, evaluation reports and CV predictions, start at stage 3. Omit `--sheets` if the local crop cache is unavailable.

For a full research run, prepare the raw layers and first-pass footprints for **both** regions as described in the base map guide. Run these commands in PowerShell from the repository root. The GIS tools use `.venv`. The separate `.venv-cv` environment below matches the development machine’s Python version and direct ML dependencies, including NVIDIA CUDA 12.4 wheels.

```powershell
uv sync --frozen
uv venv .venv-cv --python 3.12.16
uv pip install --python .venv-cv/Scripts/python.exe numpy==2.5.5 scipy==1.18.1 scikit-learn==1.10.0 lightgbm==4.7.0 pillow==13.0.0 tqdm==4.70.2
uv pip install --python .venv-cv/Scripts/python.exe --index-url https://download.pytorch.org/whl/cu124 torch==2.6.0+cu124 torchvision==0.21.0+cu124
```

Stage 2 reads the bundled Singapore plan in `pipeline/swarm_plan.json`. Use `--plan` to select another file. The cache step reuses local panoramas when available. The swarm command below visits all priorities and caps new downloads at 180 per zone. Live imagery, local caches and training stochasticity can change both coverage and scores. The original KartaView harvest ran through 28 December 2026.

```powershell
# Stage 1: Multi-source feature extraction & 5-fold 2 km spatial-block LightGBM
.venv\Scripts\python.exe pipeline/height_features.py --region singapore
.venv\Scripts\python.exe pipeline/height_features.py --region boonlay
.venv-cv\Scripts\python.exe pipeline/height_fusion.py --region singapore
.venv-cv\Scripts\python.exe pipeline/height_fusion.py --region boonlay

# Stage 2: KartaView facade harvesting, 2-arch GPU training & TTA ensemble inference
.venv\Scripts\python.exe pipeline/cv_harvest.py cache --region singapore
.venv\Scripts\python.exe pipeline/cv_harvest.py swarm --region singapore --plan pipeline/swarm_plan.json --priority 0 --budget 180
.venv-cv\Scripts\python.exe pipeline/cv_levels.py train --region singapore --arch convnext_tiny --epochs 14 --out data/heights/singapore/cv_model_convnext.pt
.venv-cv\Scripts\python.exe pipeline/cv_levels.py train --region singapore --arch resnet34 --epochs 12 --split-from data/heights/singapore/cv_model_convnext.pt --out data/heights/singapore/cv_model_resnet34.pt
.venv-cv\Scripts\python.exe pipeline/cv_levels.py infer --region singapore --models data/heights/singapore/cv_model_convnext.pt data/heights/singapore/cv_model_resnet34.pt --tta --out data/heights/singapore/cv_predictions.json
.venv-cv\Scripts\python.exe pipeline/cv_levels.py eval --region singapore --preds data/heights/singapore/cv_predictions.json --split test

# Stage 3: Held-out calibration, confirmation, audit sheets & map rebuild
.venv\Scripts\python.exe pipeline/cv_confirm.py --region singapore --sheets
.venv\Scripts\python.exe pipeline/cv_confirm.py --region boonlay --sheets
.venv\Scripts\python.exe pipeline/build.py --region singapore
.venv\Scripts\python.exe pipeline/build.py --region boonlay
```

## 8. Explicit limits and caveats

- **Shared training labels:** both LightGBM fusion and the street-level CV models were trained on the same mapped HDB and OSM buildings (`val_error_correlation = 0.454`). They are not fully independent witnesses.
- **Floors vs true roof height:** `hdb` and `osm_levels` ground-truth heights are themselves `floors * assumed_storey_height + roof_add`. Held-out scores therefore measure floor accuracy more than true parapet, penthouse or mechanical-room height.
- **Validation early-stopping optimism:** Singapore `val` (`n = 2,528`) selected the best epoch of each CNN checkpoint and fitted `cv_confirm.py`'s calibration parameters, so CV errors on `val` are slightly optimistic. All headline shipped metrics are taken from the untouched 18-block `test` split.
- **Training-label overlap.** Agreement was 97.7% on training labels and 64.5% on test labels. Agreement with a label used by the model provides limited evidence of accuracy on new buildings.
- **Tall-tower ceiling:** buildings `>= 50 m` still read low in both `fused` (`-12.98%` OOB bias) and CV (`-23.98%` test bias) because KartaView's black zenith mask cuts off elevations above ~42.7 degrees, hiding upper storeys at short street distances.
- **Unresolved redistribution terms.** The [GlobalBuildingAtlas LoD1](https://github.com/zhu-xlab/GlobalBuildingAtlas) features used in all three estimated height types carry CC BY-NC 4.0 terms. Applying a non-commercial restriction to the combined database conflicts with [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). The candidate retains the features and the Trees.sg inventory, whose mirror reuse terms are unverified. See [Data sources](data-sources.md).
- **No field RF verification yet:** no on-air radio measurement has been compared with path-loss predictions on the v1.1.0 map.
