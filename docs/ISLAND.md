# Whole island: shared format (contract between build, server and app)

Region `singapore`: SVY21 metres e 2000-52000, n 21000-51000, 5 m base cells, W 10000 x H 6000, row 0 = north. `boonlay` must work through the same path.

**Idea.** The full map stays on disk. App and ray tracer work on one rectangular *window* of it.
Window = {c0, r0, w, h, step}: c0, r0 = base cell of its north-west corner; w, h = size in window cells; step = 1 (5 m cells) or 2 (10 m cells).
Rules: c0, r0 multiples of 8; w, h multiples of 4; inside the region. Limits: step 1 up to 3200 x 3200 (16 km); step 2 up to 5000 x 3000 (whole island).
Coverage output is always one value per 2 x 2 window cells (10 m or 20 m), as in the pilot.

## On disk, written by pipeline/build.py
`data/rt/<region>/`, opened with mmap, uncompressed:
- `dtm.npy bld.npy can.npy cb.npy` int16 decimetres, H x W; `bid.npy` int32, building number = index + 1, 0 = none.
- `dtm10.npy bld10.npy can10.npy cb10.npy bid10.npy`: the same at step 2, H/2 x W/2. Average terrain over four cells. Require at least two occupied cells for a building or canopy, give buildings priority and average occupied heights. Use the tallest contributor for the building ID or clear trunk height.
- To repeat the comparison, run `python tests/step2_grids.py data/check-step2` then `node tests/step2.mjs data/check-step2`. For 16 pilot stations at 145.5 and 433.5 MHz, mean occupied height gave +0.09 dB bias and 2.69 dB mean absolute difference from the fine grid. Maximum height gave +0.57 dB and 2.66 dB respectively. The lower bias justified the small increase in absolute difference.
- The rectangle covers mainland Singapore. It clips eastern Pulau Tekong and the southern islands below N 21000, including part of Semakau. A basemap beyond the rectangle does not imply simulated coverage.
- `trees.npy` float32 n x 5: SVY21 e, n, crown radius, clear trunk, height; sorted by 1 km tile, with `trees_idx.json` {"tile_m":1000, "e0":…, "n1":…, "cols":…, "rows":…, "start":[…]}.
- `buildings.npz`: `v` float32 (metres from the region's south-west corner e0, n0, as now), `f` uint32, plus per building `vs`, `fs` (first vertex and face, length n+1) and `box` float32 n x 4 (e_min, n_min, e_max, n_max relative to e0, n0). Uncompressed.

`app/data/<region>/`:
- `meta.json` as now, plus `"tiles": {"minzoom":…, "maxzoom":…}` and qa.
- `tiles/{z}/{x}/{y}.pbf` vector tiles, layers `buildings` (feature id = building index, props `o h n l s k c thin`, `i` = id; height source `s` is one of `hdb`, `osm_height`, `osm_levels`, `cv_levels`, `cv_fused`, `fused`, `satellite`, `guess`, `photo`; `c = 1` marks photo-confirmed buildings) and `forest` (prop `h`).
- `buildings.json`: columns by building index, compact: `{"src":[...],"h":[...],"s":[...indices],"c":[...]}` plus totals, for counts without geometry (`src` holds the active subset of `hdb`, `osm_height`, `osm_levels`, `cv_levels`, `cv_fused`, `fused`, `satellite`, `guess`, `photo`; `c = 1` marks photo-confirmed buildings).
- `names.json`: [[name, lon, lat], …] for search. `boundary.geojson`, `sentinel1.jpg`, `sentinel2.jpg` (at most 4096 px wide).

## Server
- `GET /api/grid/<dtm|bld|can|cb|bid>?region=&c0=&r0=&w=&h=&step=` raw little-endian int16 (bid int32), gzip Content-Encoding.
- `GET /api/trees?region=&c0=&r0=&w=&h=&step=` float32 x 5: metres east and south of the window's north-west corner, radius, clear trunk, height.
- `POST /api/rt/coverage` as now plus `win`: returns float32 (h/2) x (w/2) for that window. `POST /api/rt/link` takes `win` too.
- The scene for a window is built on demand; keep the last few within memory limits.

## App
Loads one window that holds all stations, rebuilt when stations move out of it or the user asks for island view. engine.js keeps working on a plain contiguous grid: {e0, n1, cell, w, h, dtm, bld, can, cb, bid, trees} with cell = 5 or 10.
