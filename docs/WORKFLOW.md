# SG Radio Planner: workflow and verification

The desktop app and local site open Singapore by default. Select **Map layers → Map data → Boon Lay pilot** to revisit the original 7.8 × 7.2 km area. On first use Singapore copies saved pilot stations from the same browser profile. Each map then saves independently.

## Run it
```
uv sync
uv run python server.py          # then open http://localhost:8317
```
The map is not in the repository. Unpack `sg-radio-planner-map-1.1.0.zip` from the release page here first, or build it as described in [base-map.md](base-map.md).
Needs an NVIDIA GPU for ray tracing. Without one the app still works on the path-profile engine and says so.
Internet is needed for OneMap tiles and satellite orbits (orbits are cached in data/cache).

## Build an area
```
uv run python pipeline/fetch_vector.py --region boonlay   # OSM, HDB, electoral boundary
uv run python pipeline/fetch_raster.py --region boonlay   # terrain, canopy, Sentinel-1/2
uv run python pipeline/fetch_heights.py --region boonlay  # satellite building heights
uv run python pipeline/fetch_foliage.py --region boonlay  # extra tree layers
uv run python pipeline/build.py --region boonlay          # grid, vectors, 3D mesh, QA numbers in meta.json
bash tests/run.sh                                         # checks (server must be running)
```
For an island rebuild, replace `boonlay` with `singapore` in the five pipeline commands. Stop tracing while replacing the data. Restart the server and reload the app afterward. The server's `--region` sets which scene warms up. The map selector supports Singapore and Boon Lay.

| File | Job |
|---|---|
| pipeline/regions.json | the only place an area is defined |
| pipeline/build.py | heights, forest correction, grid, mesh |
| pipeline/height_features.py, height_fusion.py | multi-source geospatial features and 5-fold 2 km spatial-block LightGBM height fusion |
| pipeline/cv_harvest.py, cv_levels.py, cv_confirm.py | KartaView 5-channel tilt-shift facade harvesting, 2-arch GPU floor-counting ensemble, held-out calibration and confirmation |
| app/js/engine.js | path-profile physics, skyline, coordinates (no browser code, tested in Node) |
| app/js/radio.js | link budget, noise, grades for voice, video and Wi-Fi, equipment presets |
| raytrace.py | Sionna RT scene, coverage map, single links |
| app/js/antenna.js | omni and beam patterns from gain alone (ITU-R F.1336-5) |
| app/js/phy.js | SNR, error rates, throughput, echoes for Wi-Fi and DVB-S2 (tables built from data/phy) |
| gnuradio/ | GNU Radio channel block, DVB-S2 and Wi-Fi links; see gnuradio/README.md |
| pipeline/check_patch.py, impact.mjs | photo check of every building in a patch; which buildings decide results |
| app/js/passes.js | satellite passes against the skyline |
| server.py | static files, /api/rt/*, /api/satellites, /api/channel (last exported link) |

## Data

| Layer | Source | Date |
|---|---|---|
| Building shapes | OpenStreetMap; HDB footprints fill gaps | Dec 2026 |
| Building heights | HDB floor count, else OSM height, else OSM floors, else calibrated street-level CV + multi-source LightGBM fusion (`cv_levels`, `cv_fused`, `fused`; GBA CC BY-NC 4.0, Google 2.5D, Overture semantics, GLO-30/GEDTM30, KartaView CV); fallback satellite rule or default | Dec 2026 |
| Bare ground | GEDTM30, smoothed over 30 m | 2006-2015 |
| Tree height | Meta/WRI canopy v2, then v1 | 2017-2019 imagery |
| Trees or not (votes) | canopy v1, canopy v2, Singapore ecosystem map 0.3 m (Gaw 2019); ties: ESA WorldCover, Impact Observatory 2023 | 2017-2023 |
| Street trees | NParks Trees.sg inventory (455,530 used on the island, 38,868 in the pilot; © Trees.sg / NParks, mirror reuse terms unverified) | Oct 2021 |
| Forest still there? | Sentinel-2 greenness (8 scenes, Feb 2025 to Mar 2026) and Sentinel-1 VH radar (12 scenes, Oct to Dec 2026) | |
| Orbits, transponders | CelesTrak, SatNOGS DB | live |

### Forest rule
A 5 m cell has trees if two of the three fine maps agree, or one does and both coarse maps back it with NDVI > 0.6. Stands are dropped where recent satellites show clearing (NDVI < 0.45, or VH < -18 dB, or Hansen loss since 2020 with NDVI < 0.6). Recorded street trees fill the gaps.
Test: `tests/foliage_check.py`, 144 blind points on aerial photos (124 usable), labels in data/foliage (not in this repository). Finds 85% of trees (canopy model alone: 67%) and agrees on 87% of area (84%; the 90% ranges overlap, so the gain in trees found is the solid part). Street View was not used.

## Building-height loop
```
for s in hdb big small; do uv run python pipeline/verify_heights.py auto --only $s & done; wait   # free
uv run python pipeline/verify_heights.py sample --round N   # contact sheets -> read into roundN/readings.csv
uv run python pipeline/verify_heights.py learn              # then build.py, then a new round
uv run python pipeline/verify_heights.py score --round N
```
1. **Free reader.** A program aims KartaView 360 photos at a building and finds the sky-to-roof edge. No model tokens.
2. **Control.** HDB storeys are official, so HDB blocks show how wrong the reader is (+15% here). That bias is divided out.
3. **Blind ruler.** A vision model reads tick numbers without seeing the modelled height. It judges rules; it does not make them.
4. **Keep a rule only if it wins** on readings it never saw, then test it again on fresh buildings.

| Round | Tiles | Readable | Outcome |
|---|---|---|---|
| 1 (first 32 tiles read) | 60 | 11 of 32 (34%) | mostly trees and blur: led to the free roofline filter |
| 2 | 60 | 40 (67%) | HDB control shows one photo is only good to 15-20%, some far worse: no single-building fixes |
| free | 1,140 buildings tried | 312 | 7 minutes, no tokens |
| 3 (large buildings) | 12 | 7 (58%) | typical miss 20% -> 10%, bias -18% -> -4%. PASS |

In v1.0 the pilot used 6.5 m + 0.35 × satellite height for 759 unmapped buildings over 1,200 m².
In v1.0, 3,207 pilot buildings kept a default because satellite height correlated poorly with street photos for small buildings (r = 0.04). In v1.1.0 only 164 thin structures in the pilot retain defaults. Round 2 found a typical error of 31% for mapped heights and left the HDB rule of 2.8 m per floor plus 2 m unresolved.

### Check every building in a patch
`uv run python pipeline/check_patch.py sheets`, read the sheets into `readings.csv`, then `learn` and `build.py`.
Patch: 600 x 600 m of flats round Boon Lay Place, 53 buildings. 40 had a clear photo, 12 heights were replaced, 32 are marked checked. About 930 image tokens per building.
- HDB floor-count rule (2.8 m x floors + 2.0 m): typical miss 8%, bias -3%, over 21 blocks seen in several photos. It stays.
- KartaView returns only about 11 photos per question. Asking on a 50 m grid found 1,001 photos where one question found about 160.
- 13 buildings, mostly sheds, had no usable photo.

### Token cost (estimates from image size, except the measured Haiku run)
| Way | Tokens per usable height |
|---|---|
| Free reader | 0 |
| Contact sheet, read by the main model, rounds 2-3 | about 400 (10 sheets x 1,800 / 47) |
| Haiku agent, round 1 | 6,900 (68,604 for 10 answers). It refused tiles that were readable and misplaced roofs |
| Google Street View page | about 15,000 |

### Whole island
Cost follows the number of building types, not buildings: rules are fitted per type, then applied for free. With 5 regions x 2 rounds x 8 sheets that is about 150,000 tokens. Reading one tile for every building (at most 230,000 at pilot density) would be about 90 million.
**Check by influence, not everywhere.** `node pipeline/impact.mjs` puts 120 random stations on the map and counts the undecided spots each building controls: 4% of buildings hold 50%, 14% hold 80%, 30% hold 95%. A ranking from half the stations covers 77% for the other half. The app shows the same thing for your own stations (Map layers, "Buildings that decide the map").
Photo-checking 14% of buildings at 930 tokens each is about 1.1 million tokens for the pilot; for the island (at most 230,000 buildings) about 30 million, so rules per type still come first.
Free reader: allow 3 GB of photo cache per 1,100 buildings tried; three processes side by side need about 5 GB of memory. Do not run it alongside the browser tests.

## Radio model
Bands: HF, VHF, UHF, 1.28, 2.4 and 5.8 GHz. Links: SSB and FM voice, RC control, analogue and digital FPV video, Wi-Fi. No power limits.
**HF (below 50 MHz)** uses no rays: hills only, ground wave, and near-vertical skywave from foF2 (nearest live ionosonde, which may be as far as Darwin, or your own number).
**2.4 and 5.8 GHz** allow 12 and 6 dB for other people's signals. That is an assumption.

Loss = the smaller of two answers per spot:
1. **Path profile** (every 5 m along the line): the larger of free space and plane earth, plus Deygout 3-edge diffraction over real roofs and hills, plus foliage, plus wall loss.
2. **Ray tracing** on the GPU, plus the same ground, foliage and wall terms:
   - Direct paths and single bends are solved exactly for every building edge the station can see, with the Luebbers wedge formula.
   - Reflections come from Sionna RT, with rays aimed at the horizon. 8 bounces below 1 GHz, 4 above (assumed).
   - Quick pass 50 million rays, then 800 million once you stop editing.
   - Paths that need two or more bends are left to the path profile.

Foliage = min(0.2 f^0.3 d^0.6, 0.48 f^0.43 d^0.13). The second is LITU-R, measured in Singapore at 240 MHz (a palm plantation, not jungle).
**Antennas** (ITU-R F.1336-5): omnis lose gain above and below the horizon, beams (Yagi, patch, dish) off their axis, in each path's own direction. The standard covers omnis from 400 MHz and beams from 1 to 3 GHz; elsewhere the same shapes are assumed.
**Trees**: 455,530 street trees on the island (38,868 in the pilot) are single crowns on clear trunks. Rain tree and royal palm sizes come from NParks; other crown shapes and the clear trunk (35% of height) are assumed. For satellites, leaves cost 1.3 dB per metre of crown at 870 MHz, scaled by frequency; 145 and 435 MHz are extrapolated. Up to 3 dB counts as workable.
**Buildings**: plain footprints with every corner. Boxes were wrong at a quarter to 40% of spots and saved no time. Coarser outlines moved 7-38% of undecided spots by over 3 dB.
Voice grade comes from margin over the 12 dB SINAD level: 5 at +12 dB, 4 at +6, 3 at 0, 2 at -5. These cut-offs are my choice.
Sources, validity ranges and what could not be verified: [rf-sources.md](rf-sources.md).

### Data links (Performance tab)
SNR, Es/N0, Eb/N0, bit errors before correction, frames lost, net speed, Shannon limit, delay spread, K-factor, coherence bandwidth. DVB-S2 thresholds are EN 302 307-1 table 13; Wi-Fi ones are ns-3 simulations. Sources: data/phy/sources.md.
Echoes are charged on links, not on the map colours: Wi-Fi by averaging bit errors over the 52 subcarriers (Halperin et al., SIGCOMM 2010), DVB-S2 by the ideal linear equaliser, or as self-noise without one.
Assumed: 1 dB receiver loss (about 5 dB suits the GNU Radio Wi-Fi receiver), Wi-Fi packets sent in bursts of 32 on a quiet channel. Not modelled: MIMO, wider Wi-Fi channels, interference from named transmitters.

### Test a link in GNU Radio
Press Export channel, then `gnuradio\run.cmd python gnuradio\dvbs2_link.py --best` or `...\wifi_link.py --all`. `tests/end_to_end.py` does the export by itself.

### Traps already solved
- **Flat ground was counted twice** (plane earth and a knife edge, 5-6 dB for low antennas). The flat-ground part is now subtracted.
- KartaView: use api.kartaview.org and `imageProcUrl`; the older hosts fail. Photos are masked above about 40 degrees.
- **Sionna 2.2.1 diffraction is not used.** It loses most of it on terrain-following maps, gives single rays impossible weights, and its wedge formula differs from the Luebbers form (2-6 dB too strong in shadow for low stations, often too weak for roof edges; see [sionna-modifications.md](sionna-modifications.md)). Exact edges replace it. `raytrace._load_solver` stops with a message if a new Sionna version no longer fits the patches.
- **Sionna radio maps add power without phase**, so ground reflection would add 3 dB where low antennas really lose tens. Ground is made non-reflecting and plane-earth loss is added.
- **Sionna's ITU materials start at 1 GHz.** Concrete constants are set by hand.
- **Walls are treated as endless mirrors.** At 2 m a 9 m building 4 km away gave a false S9+10. Single links apply a finite-wall loss. The coverage map cannot.
- **Random seeds do not add rays** (the ray lattice is fixed). Raise `samples_per_tx`.
- **Surface minus ground elevation (`DSM - DTM`) does not give building heights directly**: `r = 0.028` across 46,330 Singapore GT buildings (median relative error 94.6%), worse than a default. In v1.1.0 it is used only as a weak auxiliary feature inside multi-source LightGBM fusion alongside Google 2.5D and GBA.
- Street-level Street View needs a visible browser tab; the headless browser found no imagery.

## Verification results (pilot, 27 Dec 2026)
| Check | Result |
|---|---|
| Engine physics (36 tests), link numbers (21 tests) | see tests/engine.test.mjs, all pass |
| Bent paths vs a separate reference (`tests/ray_truth.py`), 4 bands | within 0.2 dB for single bends and street canyons; two blocks in a row read 4 dB weak. Solver and reference share the wedge formula, which itself is within 1.3 dB rms of a full-wave simulation at 145.5 MHz in shadow |
| Quick / dense pass, undecided spots within 3 dB of 1.6 billion rays (`tests/rays.py`) | A 87 / 97%, B 97 / 98%, C 98 / 100%, in 1.3-3.0 s / 5-10 s. Shows convergence, not truth |
| Antenna patterns | total power within 2.5 dB of the stated gain; 12 dBi beam 20 dB down behind |
| HDB floors vs OSM floors, 1,245 blocks | 97.8% within one floor |
| Coverage map vs single links (`tests/ray_bias.py`), 145.5 / 2437 / 5800 MHz | median -0.9 / -0.1 / -0.2 dB where direct or bent, strongest tenth under 1 dB. Reflections: +1.6 / +1.2 / +3.0 dB, strongest tenth 10 to 18 dB. 47-56 cells each, 28 Dec 2026 |
| DVB-S2 end to end, 1280 MHz, 2 MHz | A to B: app 7.42 Mbit/s, GNU Radio 7.26 with 0 of 24 frames lost. A to C: both say no lock |
| Echo loss, example town link | with equaliser 6.0 dB predicted, 5.4 measured; without 2.7 and 2.8 |
| Wi-Fi end to end, 60 and 300 m of street | with 5 dB receiver loss the app picks 16QAM 1/2; GNU Radio managed 16QAM 3/4 on both |
| Satellite passes vs Skyfield, 32 passes | start within 0.1 s, peak within 0.07 degrees |
| Forest map, building heights | see the two sections above |
| UI | tests/ui.py, draft.py, antenna.py, phy_ui.py: no errors |

**Not verified:** no on-air measurement has been compared with the model. Treat grades as planning guidance until you do the field check below.

### Weak spots, worst first
1. No field calibration.
1. Mostly reflected spots read too strong on the map, about 3 dB at 5.8 GHz in the middle case and over 18 dB in one of ten: walls count as endless there.
1. The GNU Radio Wi-Fi script stalled twice, cause unknown. Stop it and run it again.
2. Only thin roofs and bridges keep class defaults (977 of 132,740 in Singapore; 164 of 8,527 in Boon Lay). Unmapped solid buildings now use multi-source LightGBM fusion (`fused`) or CV-blended heights (`cv_levels`, `cv_fused`), which still carry ~13–15% typical relative error on held-out blocks and under-read towers >= 50 m.
3. Mapped heights and floor counts miss single buildings by about 20-30%.
4. Handheld antenna gains (-6 dBi on 2 m, -3 dBi on 70 cm, with body) are assumptions.
5. GEDTM30 keeps some canopy height, so forest may stand a few metres too high.

### Field check that would fix most of this
Put a base on one known roof. At 20 spots (8 street, 6 behind blocks, 6 under trees) note position and S-meter or, better, dBm from an SDR. Compare with the Links panel. Shift `SIGMA`, HDB storey height and handheld gain until the median error is under 3 dB.

## Singapore verification, 27 December 2026

The 50 × 30 km rectangle covers the mainland. Eastern Pulau Tekong and parts of the southern islands fall outside it. The build contains 132,740 buildings, 455,530 street trees, 273 vector tiles and both Sentinel images. The v1.0 map used 64,800 defaults. In v1.1.0 only 977 thin structures retain defaults. The four photo areas yielded 244 readable examples across the CBD, East Coast, Serangoon Gardens and Yishun. These include calibration data. Changi has no separate photo check.

Run from the project root, one GPU test at a time. Start the server before the UI test.

```powershell
.venv/Scripts/python.exe tests/build_check.py boonlay
.venv/Scripts/python.exe tests/build_check.py singapore
.venv/Scripts/python.exe tests/area_heights.py
.venv/Scripts/python.exe tests/window.py http
.venv/Scripts/python.exe tests/island.py
.venv/Scripts/python.exe tests/far.py island vhf 5e7 8e8
```

The original building grids differ by over a metre in 3.75% of pilot cells. To check alignment separately, the test paints the pilot footprints again with island heights. The residual rounds to 0.00%. Of 8,527 pilot records, four are absent. Height changes include 179 new HDB matches, 100 new storey conversions and 1,857 estimates. Inspect the raw difference as well as the alignment check after a rebuild.

The browser test covered pilot migration, applying edits, local Wi-Fi, island VHF/UHF/HF, satellite passes, search and phone layout. The Tuas–Changi example spans 40.13 km and predicts no usable link. The island grid used 180 MB and nine cached coverage results used 574 MB. The test cancels dense passes to isolate interaction time.

At 145.5 MHz for one 82 m transmitter, the quick and dense traces took 3.5 and 11.9 seconds excluding scene load. The dense pass agreed within 3 dB at 93% of 2–5 km samples, 87% at 5–10 km and 76% at 10–20 km. The reference uses every visible single edge and five reflection passes on the same geometry. This measures numerical agreement only. Confirm marginal links on air.

## Three-round verification, 27 December 2026

1. Capture the current code and a reference coverage array before editing. Run the engine, PHY and window tests. Reproduce the reported problems independently. This run started with 64 passing JavaScript checks, despite missing cases for noise, high-SNR Wi-Fi and interrupted refinement.
2. Have another reviewer check each proposed fix against the original. Test compact diffraction accumulation against a full-grid implementation with repeated hits, ties, empty blocks and randomized inputs. Compare decoded grid lengths and checksums with and without gzip.
3. Restart the server with the edited Python code. Repeat the same coverage request, compare finite masks and absolute loss differences, then test the browser and simulated outages. Run the channel API and GNU Radio block separately. The runner now reports a nonzero exit status if any check fails.

### Repeatable checks

Run `bash tests/run.sh` in Git Bash with the project virtual environment installed and the local server running. For the optional GNU Radio environment use `gnuradio\run.cmd python tests\gnuradio_channel.py`. The browser outage check in `tests/retrace.py` intercepts requests inside its own browser context. It compares every cell of the changed station with the saved street estimate after a failed retrace on each map.

For the GPU comparison send this JSON to `POST /api/rt/coverage` before and after a change. Interpret each body as 3,750,000 little-endian float32 losses and compare only finite pairs after checking the masks.

```json
{"region":"singapore","f":145.5,"rx":1.5,"tx":{"e":14522.5,"n":36457.5,"z":94},"rays":50000000,"win":{"c0":0,"r0":0,"w":5000,"h":3000,"step":2}}
```

Both runs reached 1,917,684 cells. The masks matched exactly, the 99th percentile difference was zero and the maximum was 0.0000153 dB. This checks propagation losses. The receiver noise correction can change margins and grades even when those losses agree.

### Performance and tradeoffs

For the full island building-ID request, peak allocations recorded by Python tracemalloc during gzip response preparation fell from 120.00 to 7.46 MB. The equivalent tree request fell from 54.72 to 18.08 MB. These figures exclude mapped files, browser memory and the GPU. A local benchmark of 20,000 64-QAM BER evaluations took a median 143 ms before and 67 ms after precomputing the quadrature terms, using five runs after warm-up. The summed BER was identical.

Coverage now retains one additional float per cell to restore a street estimate after a failed retrace. During a rough pass this space holds the raw rays instead. An island station can therefore use 78.75 MB for coverage arrays. Eight cached stations can reach 630 MB before temporary work buffers. The server allocation savings above are separate.

## Desktop app

`desktop.pyw` opens the planner in its own window (pywebview on Windows' WebView2) and starts `server.py` hidden when none is running; it stops only a server it started. Shortcut: `powershell -ExecutionPolicy Bypass -File desktop-shortcut.ps1`. Saved stations: `data/desktop`. Log: `data/desktop-server.log`. Test on another port with `PLANNER_PORT`.
Checked by hand: start with and without a running server, second start brings back the same window, closing stops only its own server, saved settings survive a restart.

## CV level-counting & multi-source 3D map upgrade, 28 December 2026

v1.1.0 replaces all non-thin default and satellite heights with calibrated multi-source LightGBM fusion and street-level CV floor-counting, and includes the NParks street-tree layer in the candidate maps. GlobalBuildingAtlas LoD1 carries a [CC BY-NC 4.0 restriction](https://github.com/zhu-xlab/GlobalBuildingAtlas) that conflicts with the [ODbL 1.0 terms](https://opendatacommons.org/licenses/odbl/1-0/) for the combined building database. Redistribution permission for the Trees.sg mirror is also unverified. Both inputs remain in this candidate. See [Data sources](data-sources.md) for outstanding permissions. Full methodology, feature counts, calibration equations and caveats are in [cv-height-model.md](cv-height-model.md).

- **Multi-source LightGBM fusion (`height_features.py`, `height_fusion.py`):** 114 extracted features (GBA LoD1 CC BY-NC 4.0, Google 2.5D, Overture semantics with OSM-sourced heights/floors strictly excluded, GLO-30 minus GEDTM30, OSM land use, footprint geometry, spatial context) expanded to 101 (Model A) / 120 (Model B) features under 5-fold 2 km x 2 km SVY21 spatial-block CV (`45,377` solid GT, `168` blocks). Singapore OOB MedAE fell from `4.20 m` to `2.50 m` (MedRE `21.62%` -> `13.16%`, `<=15%` `27.97%` -> `53.95%`, `r` `0.676` -> `0.827`); Boon Lay transfer OOB MedAE fell from `11.94 m` to `3.03 m` (MedRE `49.65%` -> `14.60%`, `r` `0.363` -> `0.897`).
- **Street-level CV ensemble (`cv_harvest.py`, `cv_levels.py`):** 89,075 leak-free 5-channel zero-pitch tilt-shift crops (`256 x 384`, `48°` HFOV, `-6°..+46°` elev) across 57,740 buildings from 4,625 KartaView SPHERE panos across 20 districts (275.6 km2). `ConvNeXt-Tiny` (best ep 14) + `ResNet-34` (best ep 10) + horizontal-flip TTA on strict 2 km splits (`85/18/18` blocks; `11,920/2,528/2,592` buildings) reached test MAE `4.090` floors, MedAE `1.719` floors, within `+/-1` int floor `46.53%`, Spearman `rho = 0.4365` (lowest-uncertainty quartile Q1: MAE `1.968` fl, MedAE `0.733` fl, `+/-1` fl `58.18%`, MedRE `15.69%`).
- The CV calibration used Singapore validation labels (2,528 buildings). For the 2,592 test buildings, median relative error (MedRE) was 21.62% in v1.0, 15.72% with fusion and 15.69% with the final blend. Median absolute error (MedAE) was 3.47, 2.86 and 2.80 m respectively. The overall CV change was statistically inconclusive (95% block-bootstrap interval of −0.86 to +0.26 percentage points for MedRE). On the high-confidence subset, MedRE fell from 21.62% to 11.31% while MedAE rose from 2.20 to 2.60 m.
- Both CV blends require agreement within 25% of the fused estimate before displaying a photo confirmation and floor count. Of 14,793 mapped CV confirmations in Singapore, 11,194 used CV training labels. The other 3,599 include 1,858 in held-out test blocks, 1,502 in validation blocks and 239 in training blocks. Validation data helped select checkpoints and calibrate the model.
- **Shipped v1.1.0 map totals (`meta.json`):**
  - **Singapore (132,740 buildings, 3,901,091 faces):** `fused` 48,754 (36.7%), `cv_levels` 31,349 (23.6%), `osm_levels` 28,642 (21.6%), `hdb` 13,943 (10.5%), `cv_fused` 5,330 (4.0%), `osm_height` 3,733 (2.8%), `guess` 977 (0.7%, thin roofs/bridges only), `photo` 12 (0.01%). Confirmed (`c = 1`): **37,590** (28.3%), including 22,791 unmapped buildings, 14,793 mapped CV confirmations and six additional manual checks. Discrepancies logged for visual audit (kept untouched): **112**. Street trees: **455,530** (`18,894 ha` total tree area).
  - **Boon Lay (8,527 buildings, 395,436 faces):** `osm_levels` 2,654 (31.1%), `cv_levels` 2,098 (24.6%), `hdb` 1,809 (21.2%), `fused` 1,429 (16.8%), `cv_fused` 275 (3.2%), `guess` 164 (1.9%, thin roofs/bridges only), `osm_height` 86 (1.0%), `photo` 12 (0.1%). Confirmed (`c = 1`): **3,555** (41.7%), including 1,319 unmapped buildings, 2,230 mapped CV confirmations and six additional manual checks. Discrepancies logged (kept untouched): **44**. Street trees: **38,868** (`1,542 ha` total tree area).
