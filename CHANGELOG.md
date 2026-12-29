# Changelog

All notable changes to SG Radio Planner are recorded here.

## [1.1.0] — 2026-12-29

Major 3D Singapore and Boon Lay map upgrade: eliminates 100% of solid-building default height guesses using multi-source LightGBM height fusion and a 2-model street-level CV floor-counting ensemble, and bundles the NParks managed street-tree inventory.

### 3D map

- **Zero solid-building height guesses.** Default-height (`guess`) buildings dropped from **64,800 (48.8%) → 977 (0.7%)** in Singapore and **3,207 (37.6%) → 164 (1.9%)** in Boon Lay. The remaining guesses are thin roofs and bridges only (**0%** of solid buildings).
- **Multi-source fusion + street-level CV height upgrades.** Combined multi-source LightGBM height fusion with a 2-model street-level CV floor-counting ensemble (`ConvNeXt-Tiny` + `ResNet-34`, 89,075 KartaView facade crops across 57,740 buildings). Unmapped solid buildings upgraded:
  - Singapore: **31,349** `cv_levels`, **5,330** `cv_fused`, **48,754** `fused`.
  - Boon Lay: **2,098** `cv_levels`, **275** `cv_fused`, **1,429** `fused`.
- **Photo confirmations.** Singapore has 37,590 and Boon Lay has 3,555. Among Singapore’s mapped confirmations, 3,599 were not used as CV training labels. Validation labels helped select the model and calibrate it.
- **Spatial-block holdout validation (2 km × 2 km blocks).**
  - LightGBM fusion cut Singapore MedAE **4.20 m → 2.50 m (−40.5%)** and MedRE **21.62% → 13.16%** (`r = 0.827`).
  - Boon Lay out-of-bag transfer cut MedAE **11.94 m → 3.03 m (−75%)** (`r = 0.897`).
  - For 1,166 high-confidence examples, median relative error fell from 21.62% to 11.31% while median absolute error rose from 2.20 m to 2.60 m. The overall CV improvement over fusion alone was not statistically significant.
- **Official heights protected.** Official HDB and OSM heights are never blindly overwritten; **112** strong mapped contradictions in Singapore (**44** in Boon Lay) are logged for visual audit.
- **Bundled street and park trees.** Added **455,530** trees from the NParks managed street-tree inventory across Singapore (**38,868** in Boon Lay) as individual crowns on clear trunks, raising mapped tree area from **18,102 → 18,894 ha** in Singapore (pilot **1,477 → 1,542 ha**).

### App, pipeline and docs

- Added `?offline=1`, local browser request checks, live feed validation, and checks for stale maps and local paths in packaged documentation. See the [security review](https://github.com/RandomAerospace/sg-radio-planner/blob/main/docs/release-security.md).

- **Building details.** For unmapped buildings, an estimated floor count and photo confirmation now require the photo and fusion estimates to agree within 25% of the fusion estimate. Source labels distinguish photo input from confirmation.
- **Credits:** updated data credits in the Layers panel and documentation.
- **Reproducible pipeline:** added `pipeline/height_features.py`, `pipeline/height_fusion.py`, `pipeline/cv_harvest.py`, `pipeline/cv_levels.py`, `pipeline/cv_confirm.py`, and compressed height tables `pipeline/heights_cv_singapore.json.gz` and `pipeline/heights_cv_boonlay.json.gz`.
- **Documentation:** added deep-dive reference [docs/cv-height-model.md](docs/cv-height-model.md).

### Licences

- **Code** remains **MIT**, except `gnuradio/blocks/wifi_phy_hier.*` (**GPL-3.0**).
- **Redistribution remains unresolved.** GlobalBuildingAtlas LoD1 imposes CC BY-NC 4.0 terms that conflict with ODbL 1.0 redistribution of the combined building database. The Trees.sg mirror has no verified reuse grant. Both inputs remain in this candidate. Obtain compatible permissions before distribution. See [NOTICE.txt](https://github.com/RandomAerospace/sg-radio-planner/blob/main/NOTICE.txt) and [data sources](docs/data-sources.md).

## [1.0.1] — 2026-12-28

Fixes three errors in the radio model. Map data is unchanged from 1.0.0.

### Fixed

- **Indoor building entry loss:** applied the full ITU-R P.2109 median entry loss including the elevation-angle term, rather than only the horizontal term.
- **Single-bend path phase:** stopped counting the path-length phase twice on single-bend arrivals, fixing echo patterns, delay curves, and GNU Radio channel exports.
- **Bend plus reflection on single links:** corrected Sionna's wedge matrix directly with the Luebbers form where a station sees both faces of a building corner.

## [1.0.0] — 2026-12-28

Initial public release.

### Added

- 3D Singapore radio coverage planner combining path profiles over real terrain, 132,740 buildings, and mapped trees with GPU ray tracing on a modified NVIDIA Sionna RT.
- Support for HF, VHF, UHF, 1.28, 2.4, and 5.8 GHz voice, control, video, Wi-Fi, and DVB-S2 links, including link budgets, error rates and throughput, antenna patterns, amateur satellite passes against local skylines, and GNU Radio channel export.
- Windows 10/11 (64-bit) per-user installer, bundled Doxygen documentation, and standalone map archive for running from source.

[1.1.0]: https://github.com/RandomAerospace/sg-radio-planner/compare/v1.0.1...v1.1.0
[1.0.1]: https://github.com/RandomAerospace/sg-radio-planner/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/RandomAerospace/sg-radio-planner/releases/tag/v1.0.0
