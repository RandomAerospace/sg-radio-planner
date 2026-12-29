# How the base map was built {#base_map}

The base map is a 3D model of ground, buildings and trees. The radio model and the ray tracer both work on it.
This page says which data went in, which rules were applied, and where the result can be wrong.
Sources and licences are listed in [Data sources](data-sources.md). The file format is specified in [ISLAND.md](ISLAND.md).
The v1.1.0 multi-source height fusion and street-level CV confirmation pipeline is documented in detail in [Multi-source 3D height fusion and street-level CV](cv-height-model.md).

## Overview

### Regions and grid

`pipeline/regions.json` is the only place where a region box is defined.

| Region | Easting, m | Northing, m | Size | 5 m cells (columns x rows) | 10 m cells |
|---|---|---|---|---|---|
| `singapore` | 2,000 to 52,000 | 21,000 to 51,000 | 50 x 30 km | 10,000 x 6,000 | 5,000 x 3,000 |
| `boonlay` | 10,400 to 18,200 | 33,000 to 40,200 | 7.8 x 7.2 km | 1,560 x 1,440 | 780 x 720 |

- **Coordinates:** SVY21, the Singapore plane grid in metres (EPSG:3414). Row 0 is the northern edge. Column 0 is the western edge.
- **Base grid ("step 1"):** 5 m cells.
- **Coarse grid ("step 2"):** 10 m cells, each made from four 5 m cells. The app uses it for large areas.
- **Heights of the ground:** metres above the EGM2008 geoid, close to mean sea level. No shift to the Singapore Height Datum is applied.
- **Heights of buildings and trees:** metres above the ground.
- **Downloads** cover the box plus 300 m on every side.
- **Coverage:** the island box holds the mainland. It cuts off eastern Pulau Tekong and the southern islands below northing 21,000.

### Steps

```
 OSM, HDB, boundary,     terrain, GLO-30 DSM,      Google 2.5D, GBA LoD1,  canopy v2, ecosystem map,
 OSM land use            canopy v1, WorldCover,    Overture buildings      land cover 2023, forest loss,
                         Sentinel-1/2                                      NParks street trees
        |                        |                        |                        |
 fetch_vector.py         fetch_raster.py          fetch_heights.py         fetch_foliage.py
        |                        |                        |                        |
        +------------------------+-----------+------------+------------------------+
                                             |
                                    data/raw/<region>/
                                    data/raw/shared/
                                             |
   regions.json, heights_*.json,             |
   checked_*.json,               ----->  build.py
   heights_cv_<region>.json.gz               |
                                             |  1. ground: smooth, level the water
                                             |  2. buildings: merge footprints, choose heights
                                             |  3. building grid
                                             |  4. trees: vote, veto, height, street trees, crown base
                                             |  5. 10 m grids
                                             |  6. triangle mesh
                                             |  7. names, vector tiles, boundary, satellite images
                                             |
                       +---------------------+----------------------+
                       |                                            |
              data/rt/<region>/                            app/data/<region>/
              grids and mesh for the                       tiles, lists and images
              server and ray tracer                        for the browser

   v1.1.0 height fusion and street-level CV pipeline:
   data/raw + footprints.jsonl -> height_features.py -> height_fusion.py ---+
                                                                            +-> cv_confirm.py -> heights_cv_<region>.json.gz -> build.py again
   KartaView 360 panos ---------> cv_harvest.py ------> cv_levels.py -------+

   Manual patch check (Boon Lay Place):
   street photos -> verify_heights.py, check_patch.py -> heights_*.json, checked_*.json
```

The build works in blocks of 2,000 x 2,000 cells. Each block is read with 40 extra cells on every side, so filters and tree crowns leave no seams.

## Download step

Everything in the released map was downloaded on 27 December 2026 (with KartaView 360 panoramas harvested through 28 December 2026 for the CV model). "Used" means that either `build.py` or the v1.1.0 height pipeline (`height_features.py` -> `height_fusion.py` -> `cv_confirm.py`) reads the file.

### Layers used by the build

| File in `data/raw/<region>` | Script | Content | Source detail | Date of the data | How it was resampled |
|---|---|---|---|---|---|
| `osm_buildings.json` | fetch_vector | Building outlines and parts with tags | vector | OSM as of 27 Dec 2026 | none |
| `osm_landuse.json` | fetch_vector | OSM parks, woods, scrub and water (used by `height_features.py`) | vector | 27 Dec 2026 | none |
| `singapore_land.geojson` (island only) | fetch_vector | Land of Singapore | vector | 27 Dec 2026 | none |
| `../shared/hdb_property.csv` | fetch_vector | HDB blocks with storey counts | table | downloaded 27 Dec 2026 | none |
| `../shared/hdb_buildings.geojson` | fetch_vector | HDB footprints | vector | downloaded 27 Dec 2026 | none |
| `../shared/ge2025_boundary.geojson` | fetch_vector | Electoral boundaries, display only | vector | 2025 | none |
| `dtm_bare.tif` | fetch_raster | GEDTM30 bare ground | 30 m | nominal 2006 to 2015 | bilinear at 30 m, then cubic to 5 m in the build |
| `dem_glo30.tif` | fetch_raster | Copernicus GLO-30 surface model (used by `height_features.py` for DSM minus DTM) | 30 m | 2011 to 2015 | bilinear at 30 m |
| `canopy_height.tif` | fetch_raster | Meta/WRI canopy height v1 | 1.19 m | images 2017 to 2019 (pilot), 2015 to 2019 (island) | average to 5 m |
| `worldcover.tif` | fetch_raster | ESA WorldCover classes | 10 m | 2021 | nearest |
| `s2_red.tif`, `s2_nir.tif` | fetch_raster | Sentinel-2 red and near infrared | 10 m | see below | bilinear, then median over the days |
| `s2_rgb.tif` | fetch_raster | Sentinel-2 colour, display only | 10 m | as above | as above |
| `s1_vh.tif` | fetch_raster | Sentinel-1 VH radar, tree veto and display | 10 m | 21 Oct to 21 Dec 2026 | bilinear, then median over 12 passes |
| `s1_vv.tif` | fetch_raster | Sentinel-1 VV radar, display only | 10 m | as above | as above |
| `h_google.tif`, `p_google.tif` | fetch_heights | Google Open Buildings 2.5D: height and building presence | 0.5 m pixels | 30 June 2023 | average to 4 m, then bilinear |
| `gba.geojson` | fetch_heights | GlobalBuildingAtlas LoD1 heights (CC BY-NC 4.0; used by `height_features.py`) | vector | 2025 release | spatial join by footprint IoU |
| `overture.geojson` | fetch_heights | Overture Maps buildings, semantic class and subtype only (OSM-sourced heights/floors excluded; used by `height_features.py`) | vector | release 2026-12-16.0 | spatial join by footprint IoU |
| `sg_landcover.tif` | fetch_foliage | Singapore ecosystem map (Gaw, Yee and Richards) | 0.3 m | published 2019 | most common class in each 5 m cell |
| `chm_v2.tif` | fetch_foliage | Meta/WRI canopy height v2 | about 1.19 m | as canopy v1 | average to 5 m |
| `forest_loss.tif` | fetch_foliage | Hansen year of forest loss, v1.13 | 30 m | 2001 to 2025 | nearest |
| `lulc_io.tif` | fetch_foliage | Impact Observatory land cover | 10 m | 2023 | nearest |
| `osm_trees.json` | fetch_foliage | Single trees and tree rows. Its forest and orchard shapes are not used | vector | 27 Dec 2026 | none |
| `trees.csv` | fetch_foliage | NParks street and park trees (included in v1.1.0) | table | Oct 2021 | none |

The date and scene list of each raster is in `raster_sources.json`, `height_sources.json` and `foliage_sources.json` beside the files. `fetch_vector.py` writes no such record. `build.py` reads the map layers directly; `gba.geojson`, `overture.geojson`, `dem_glo30.tif` and `osm_landuse.json` are consumed upstream by `height_features.py` to produce `pipeline/heights_cv_<region>.json.gz`, which `build.py` then applies.

**Sentinel-2.** The script looks back 24 months and found 175 scenes. It masks clouds with the scene classification layer and widens the mask by three pixels. The small pilot box uses the 8 clearest days. The large box uses the days that best fill the gaps. Both ended with 8 scenes:

- Pilot: 3 February 2025 to 25 March 2026. Every pixel has at least 6 clear looks, 8 at the median.
- Island: 8 June 2025 to 22 August 2026. Every pixel has at least 1 clear look, 7 at the median.

**Sentinel-1.** The newest six full passes in each direction: relative orbit 171 ascending and 18 descending.

### Layers downloaded but not used by the build

No script in this repository reads these files. You can skip them.

| File | Script | Content |
|---|---|---|
| `palsar_hv.tif` | fetch_foliage | PALSAR-2 HV radar, 25 m, 2021 |
| `treecover2000.tif` | fetch_foliage | Hansen tree cover in 2000, 30 m |
| `nparks_parks_reserves.geojson`, `nparks_nature_ways.geojson` | fetch_foliage | NParks parks and nature ways |

## Terrain

The ground comes from GEDTM30, a global bare-earth model estimated by machine learning.

1. Resample from 30 m to 5 m with cubic interpolation. Cells without data become 0 m. These are mostly sea.
2. Smooth with a Gaussian filter. The model has bumps of about a metre that would falsely shadow a low antenna.
3. Raise anything below 0 m to 0 m.
4. Level the water (island only, set by `flat_water` in `regions.json`).

```
ground = max(gaussian(cubic(GEDTM30), sigma = 30 m), 0)
```

For step 4, water is class 1 of the 2023 land cover map. Joined water cells form a sheet. The largest sheet is the sea and is set to 0 m. Every other sheet of at least 5 ha is set to its own median ground height. Smaller ponds stay as they are.

The highest cell is 168.3 m on the island. Bukit Timah Hill is known to be 163.6 m.

## Buildings

### Footprints

1. **Read OSM.** Take ways and relations tagged `building` or `building:part`. Drop those marked `location=underground` or `building=no`. Repair the shape and drop polygons of 6 m2 or less.
2. **Remove Johor.** The island box also covers part of Malaysia. Singapore's land is built from the OSM coastline and the national boundary, then widened by 60 m to keep jetties. A shape that does not touch it is dropped. This removed 34,362 shapes. The pilot has no such mask and needs none.
3. **Match HDB footprints.** Each HDB footprint is paired with the OSM outline that shares the most area. The pair counts if the shared area is over 40% of the smaller of the two.
4. **Add missing HDB blocks.** An HDB footprint without a partner is added as an apartment block. This added 201 buildings on the island and 10 in the pilot.

**Finding the storey count.** The HDB footprint file gives a block number and a street *code*. The HDB storey table gives a block number and a street *name*. The build learns the link: when a paired OSM outline has the same block number and a street name, it is a vote for "this code means this street". The street with the most votes wins. Names are first shortened to HDB's style, for example "Avenue" to "AVE". An OSM street name on the building itself is tried first, then the voted one.

**Parts versus outlines.** Some buildings are drawn twice: one outline and several parts with different heights. If the parts cover more than 70% of the outline, the outline is dropped and the parts stay. This happened to 2,759 outlines on the island and 521 in the pilot. A part takes over the outline's height and floor count in two cases:

- the part only has a default height;
- the outline is an HDB block and the part has at least 80% of the block's floors.

### Height rules, in order

The first rule that applies gives the height. Rules 5 to 8 come later and can replace it.

| Order | Condition | Height in metres | Source code in the files |
|---|---|---|---|
| 1 | HDB storey count, flats | `2.8 * n + 2.0` | `hdb` |
| 1 | HDB storey count, car park that is not residential | `3.0 * n + 1.5` | `hdb` |
| 2 | OSM `height` tag | the tag | `osm_height` |
| 3 | Island only: OSM floors of 10 or more, house number is digits plus one letter, use is apartments, residential, construction or not stated | `2.8 * n + 2.0` | `osm_levels` |
| 3 | OSM `building:levels` tag | `n * storey + 1.0` | `osm_levels` |
| 4 | Nothing known (or thin roof without height/floors) | default by use (4.0 m for thin roofs) | `guess` |
| 5 | Parts replace the outline | see above | that of the outline or part |
| 6 | Still `guess`, not a thin roof, satellite rule exists | see below | `satellite` |
| 7 | Still `guess` or `satellite`, not a thin roof, and listed in `pipeline/heights_cv_<region>.json.gz` | precision-weighted CV + fusion blend, or multi-source LightGBM fusion | `cv_levels`, `cv_fused`, `fused` |
| 8 | Checked by hand on street photos in `checked_*.json` and a height was adopted | the photo height | `photo` |

`n` is the number of floors. After rule 4 (and again after rule 7) the height is limited to 2.5 to 300 m.

Reason for `2.8 * n + 2.0`: the HDB precast guide gives 3.6 m for the first storey and 2.8 m above it, so the roof slab is at `2.8 * n + 0.8`. The other 1.2 m stands for the parapet. The second rule 3 covers HDB blocks newer than the HDB list. It applied to 708 shapes.

**Storey height and default height by use:**

| Use (OSM tag) | Storey, m | Default height, m |
|---|---|---|
| industrial, warehouse | 5.0 | 14 |
| commercial | 4.0 | 12 |
| retail | 4.0 | 10 |
| office | 4.0 | 9 |
| school | 3.6 | 15 |
| university | 3.8 | 18 |
| hospital | 4.2 | 9 |
| parking | 3.0 | 9 |
| apartments | 3.2 | 36 |
| residential | 3.2 | 30 |
| dormitory | 3.2 | 25 |
| train_station, storage_tank | 3.2 | 14 |
| transportation | 3.2 | 6 |
| service | 3.2 | 4 |
| hut, shed | 3.2 | 3.5 |
| house, terrace, detached, semidetached_house | 3.2 | 9 |
| anything else, or not stated | 3.2 | 9 |

### Multi-source fusion and street-level CV heights (v1.1.0)

In v1.1.0, `pipeline/heights_cv_<region>.json.gz` replaces every non-thin `guess` and `satellite` height (85,433 buildings on the island; 3,802 in the pilot). Mapped buildings (`hdb`, `osm_height`, `osm_levels`, `photo`) keep their mapped heights and receive only a confirmation flag (`c=1`) when street photos agree. Three new source codes are assigned to unmapped solid buildings:

- **`cv_levels`**: precision-weighted log-space blend of the 2-architecture street-level CV ensemble (`ConvNeXt-Tiny` + `ResNet-34`) and the multi-source LightGBM height model, applied where CV confidence is `high` or `medium` with at least two views. A confirmation flag (`c=1`) and rounded floor count (`l`) appear only when the calibrated CV height differs from the fused height by at most 25% of the fused height.
- **`cv_fused`**: gentle log-space blend (half CV weight, capped at 45%) where CV has a single `medium`-confidence view. The same 25% rule controls both the confirmation flag and the rounded floor count.
- **`fused`**: multi-source spatial-block LightGBM prediction (Google 2.5D, GlobalBuildingAtlas LoD1, Overture semantics, DSM minus DTM, footprint geometry, and spatial neighbor context) where CV has no view or `low` confidence.

Only thin roofs and bridges without mapped heights remain on `guess` (977 on the island, 164 in the pilot). See [Multi-source 3D height fusion and street-level CV](cv-height-model.md) for the feature set, spatial-block cross-validation scores, calibration formulas, and explicit caveats.

### Fallback satellite heights

When `pipeline/heights_cv_<region>.json.gz` is absent (for example on a brand-new region before running the fusion pipeline), rule 6 falls back to the v1.0 Google Open Buildings 2.5D rules in `pipeline/heights_<region>.json`:

```
s = 80th percentile of the 4 m height pixels inside the footprint
    pixels count only where building presence > 0.4
    at least 3 such pixels are needed, otherwise there is no value
```

The raw value runs high among dense blocks, so it is never used directly.

| Footprint | Pilot (`heights_boonlay.json`) | Island (`heights_singapore.json`) |
|---|---|---|
| 1,200 m2 and over | `6.5 + 0.35 * s` | `6.6 + 0.42 * s` |
| 400 to 1,200 m2 | default stays | curve A |
| under 400 m2 | default stays | curve B, only if `s` is 15 m or more |

The curves are straight lines between these points. Beyond the last point the last height is kept.

```
Curve A   s:       5    9    11.3  13.6  17.5  22.3  28.3  35.9  45.2  57.3  76.3  92.6
          height:  7.4  7.4  10.6  13.8  13.8  17    17    23.4  29.8  39.4  49    65

Curve B   s:       15   16.9  22.2  28.1  35.8  44.7  56.8  74.2  92
          height:  9    10.6  13    17    20.2  26.6  33    47.4  69
```

- Below the first point of a curve the default stays.
- The curves skip huts, sheds, service buildings and storage tanks.
- The result is limited to 3 to 120 m.
- Island only: homes under 400 m2 tagged residential, apartments or dormitory get a default of 10 m instead of 25 to 36 m.
- A region without its own rule file uses the pilot's.

### Photo-checked buildings and thin roofs

`pipeline/checked_*.json` holds 32 buildings checked by hand on street photos in one 600 x 600 m patch round Boon Lay Place. For 12 of them the photo height replaced the modelled one. HDB blocks of five storeys or more keep the official count: a storey count is better than one photo.

Shapes tagged roof, canopy, carport or bridge are **thin**. The map draws them, with a default of 4 m (unless OSM gives a height or floor count). They are left out of the building grid and the mesh, so they block no signals. There are 1,930 on the island and 267 in the pilot.

### Where the heights come from

These are the v1.1.0 released maps (from `app/data/<region>/meta.json` and `footprints.jsonl`).

| Source | Code | Island buildings | Share | Share of built area | Pilot buildings | Share | Share of built area |
|---|---|---|---|---|---|---|---|
| Multi-source fusion | `fused` | 48,754 | 36.7% | 33.6% | 1,429 | 16.8% | 17.3% |
| CV + fusion (high / multi-view) | `cv_levels` | 31,349 | 23.6% | 12.1% | 2,098 | 24.6% | 21.8% |
| OSM floors | `osm_levels` | 28,642 | 21.6% | 26.3% | 2,654 | 31.1% | 33.0% |
| HDB storeys | `hdb` | 13,943 | 10.5% | 17.3% | 1,809 | 21.2% | 18.3% |
| CV + fusion (single medium view) | `cv_fused` | 5,330 | 4.0% | 4.4% | 275 | 3.2% | 3.8% |
| OSM height | `osm_height` | 3,733 | 2.8% | 5.9% | 86 | 1.0% | 5.2% |
| Default (thin roofs/bridges only) | `guess` | 977 | 0.7% | 0.4% | 164 | 1.9% | 0.4% |
| Hand-checked photo | `photo` | 12 | 0.01% | under 0.1% | 12 | 0.1% | 0.2% |
| **All** | | **132,740** | | | **8,527** | | |

The island map marks **37,590** buildings (28.3%) as confirmed and the pilot marks **3,555** (41.7%). These totals include checks by hand. The two regions overlap.

### Building grid

Each footprint is painted on the 5 m grid. A cell belongs to a building if its centre is inside. Buildings are painted from low to high, so the tallest one wins where they overlap. For shapes with a mean side under 7.5 m, every cell they touch gets the height, so that narrow buildings do not vanish. The extra cells carry a height but no building number.

### Triangle mesh

The ray tracer uses a mesh, not the grid. Each solid building is its footprint pulled up to its height:

```
wall bottom = lowest ground at any corner - 2 m
roof        = median ground at the corners + building height
walls       = 2 triangles per side
roof cap    = constrained Delaunay triangulation of the footprint
```

- Outlines are simplified by 0.1 m only. Every corner stays.
- Roofs are flat. There is no floor.
- **Courtyards are closed in the mesh.** Only the outer ring is used. The grid keeps the opening.
- On a slope the mesh roof is level. The grid adds the height to the ground of each cell, so its roof follows the slope.
- The island has **3,901,091** triangles, the pilot **395,436**.

## Trees

### Vote

Each 5 m cell is judged by three fine maps and two coarse maps.

| Map | Says "tree" when |
|---|---|
| Canopy height v1 (fine) | height over 3 m |
| Canopy height v2 (fine) | height over 3 m |
| Singapore ecosystem map (fine) | class 4, 6, 8 or 10: tree canopy, swamp forest or mangrove |
| ESA WorldCover (coarse) | class 10, tree cover |
| Impact Observatory (coarse) | class 2, trees |

```
NDVI = (near infrared - red) / (near infrared + red)

tree = (fine votes >= 2)
       or (fine votes = 1 and both coarse maps say tree and NDVI > 0.6)
```

All three fine maps agree on 62% of the final tree area, in both regions.

### Veto

Images of recent clearing can remove trees. The veto applies only inside a stand, not to scattered trees.

```
stand   = more than 60% of the 50 x 50 m around the cell is tree
cleared = tree and stand and
          (NDVI < 0.45
           or VH radar < -18 dB, averaged over 25 x 25 m
           or (Hansen loss in 2020 or later and NDVI < 0.6))
```

This removed 1,563 ha on the island and 217 ha in the pilot.

### Height

```
height = canopy v2          if v2 > 3 m
       = else canopy v1     if v1 > 3 m
       = else 10.2 m        (0.7 x 14.54 m, the median canopy height of the pilot)
```

### Trees mapped in OSM

Single trees and tree rows get a crown 8 m wide. The height is the OSM tag, or 10.2 m. They fill only cells that are still empty and have NDVI over 0.3.

### Crown base

The crown base is the height where the leaves start. Below it a signal meets only the trunk, and the radio model charges nothing.

```
in a stand:           0      (leaves reach the ground)
outside a stand:      0.3 x canopy height
recorded tree:        its clear trunk, stored as a negative number
```

Finally, cells on a building and cells outside Singapore's land (plus 60 m) lose their trees.

### Individually recorded street trees

v1.1.0 includes the NParks Trees.sg street and park tree inventory (`trees.csv`). The tree height is the middle of its recorded height band. Trees under 4 m are ignored.

| Kind | Crown radius | Clear trunk |
|---|---|---|
| Palms (21 genera, matched by name) | 2.5 m | larger of `h - 3` and `0.6 * h` |
| Rain tree (*Samanea*), girth band starting at 1.1 m or over 1.5 m | `0.5 * h` | `0.35 * h` |
| Rain tree, thinner | `0.35 * h` | `0.35 * h` |
| Any other species | `0.3 * h` | `0.35 * h` |

A recorded tree is used if it is not in a stand, not on a building, and NDVI is over 0.2. It then overwrites the canopy height under its crown, at least 2.6 m in radius. Where crowns overlap, the tallest wins. Its clear trunk height is stored as a negative number in `cb.npy`, and its position and crown geometry are stored in `trees.npy`.

| Tree QA metric (`meta.json`) | Singapore | Boon Lay pilot |
|---|---|---|
| Recorded street trees (`trees.npy`) | **455,530** | **38,868** |
| Total tree area | **18,894 ha** | **1,542 ha** |
| Canopy v1 + clearing veto only | 18,738 ha | 1,218 ha |
| Added compared with that | 5,449 ha | 416 ha |
| Dropped compared with that | 5,294 ha | 92 ha |
| Median / 90th percentile tree height | 11.3 / 21.1 m | 13.0 / 25.2 m |

## Outputs

### `data/rt/<region>/`: for the server and the ray tracer

H and W are the rows and columns of the 5 m grid. A decimetre is 0.1 m.

| File | Type and shape | Unit | Meaning |
|---|---|---|---|
| `dtm.npy` | int16, H x W | decimetres | Ground above the EGM2008 geoid |
| `bld.npy` | int16, H x W | decimetres | Building height above ground, 0 = none |
| `bid.npy` | int32, H x W | none | Building index + 1, 0 = none |
| `can.npy` | int16, H x W | decimetres | Top of the tree canopy above ground, 0 = none |
| `cb.npy` | int16, H x W | decimetres | Crown base above ground. Negative marks a recorded street tree (populated in v1.1.0) |
| `dtm10`, `bld10`, `can10`, `cb10`, `bid10` (`.npy`) | same types, H/2 x W/2 | same | The same layers at 10 m |
| `treecheck.npy` | uint8, H x W | none | Number of fine votes, plus 16 where canopy v1 with the clearing veto says tree. For checks only |
| `trees.npy` | float32, n x 5 | metres | Recorded street trees: easting, northing, crown radius, clear trunk, height (455,530 rows on the island, 38,868 in the pilot) |
| `trees_idx.json` | JSON | none | First row of each 1 km tile in `trees.npy` |
| `buildings.npz` | see below | metres | Triangle mesh |
| `footprints.jsonl` | text | metres | One line per building: properties, a tab, the footprint in SVY21 as hexadecimal WKB |

`buildings.npz` holds five arrays:

| Array | Type | Meaning |
|---|---|---|
| `v` | float32, n x 3 | Vertices: metres east and north of the region's south-west corner, and height |
| `f` | uint32, n x 3 | Triangles as vertex numbers |
| `vs`, `fs` | int64, buildings + 1 | First vertex and first triangle of each building |
| `box` | float32, buildings x 4 | West, south, east and north limits, from the same corner |

**10 m cells.** Ground is the mean of the four cells. A 10 m cell counts as built if at least two of its four cells are. Its height is the mean of the built cells, and its number is that of the tallest. Trees follow the same rule, but a building takes priority. The crown base is that of the tallest tree cell.

### `app/data/<region>/`: for the browser

| File | Meaning |
|---|---|
| `meta.json` | Region box, grid size, map corners, zoom range, and the QA numbers quoted on this page (`qa`) |
| `tiles/{z}/{x}/{y}.pbf` | Vector tiles for zoom 10 to 14, layers `buildings` and `forest` |
| `buildings.json` | Height in metres, source code and checked flag of every building, with totals |
| `names.json` | `[name, longitude, latitude]` for the search box |
| `boundary.geojson` | Electoral boundaries of 2025 that touch the box |
| `sentinel2.jpg`, `sentinel1.jpg` | Background images, at most 4,096 pixels wide |

Properties of a building, in the tiles and in `footprints.jsonl`:

| Key | Meaning |
|---|---|
| `i` | Building index, from 0 |
| `o` | Origin: `w` or `r` plus the OSM id, or `hdb-` plus block and street code |
| `h` | Height in metres |
| `n` | Name or block address, if known |
| `l` | Floors, if known (mapped, or rounded CV floor count when confirmed) |
| `s` | Height source: `hdb`, `osm_height`, `osm_levels`, `cv_levels`, `cv_fused`, `fused`, `satellite`, `guess`, `photo` |
| `k` | Use |
| `c` | 1 if confirmed by street photos (CV confirmation or hand-checked patch) |
| `thin` | 1 for a thin roof |

Low zoom levels leave out small buildings and simplify outlines. The forest layer shows five height bands and is for display only. The radio model reads the grids.

## Checking the heights

### Multi-source fusion and CV validation (v1.1.0)

The fusion and street-level models use spatial evaluation blocks of 2 km × 2 km in SVY21. Estates may span block boundaries. See [the evaluation details](cv-height-model.md).

| Check | Result |
|---|---|
| Spatial-block LightGBM fusion, Singapore OOB (45,377 solid GT, 168 blocks) | MedAE fell from 4.20 m to 2.50 m; MedRE from 21.62% to 13.16%; within 15% rose from 27.97% to 53.95%; Pearson r from 0.676 to 0.827 |
| Spatial-block LightGBM transfer, Boon Lay OOB (4,458 solid GT) | MedAE fell from 11.94 m to 3.03 m; MedRE from 49.65% to 14.60%; Pearson r from 0.363 to 0.897 |
| 2-architecture CV ensemble, Singapore held-out test (2,592 GT, 18 blocks) | MAE 4.090 floors, MedAE 1.719 floors, within +/-1 rounded floor 46.53%, Spearman rho = 0.4365; lowest-uncertainty quartile Q1: MAE 1.968 floors, MedAE 0.733 floors, within +/-1 floor 58.18%, MedRE 15.69% |
| CV + fusion, Singapore high-confidence test subset (1,166 buildings) | Across v1.0, fusion alone and the final blend, MedRE fell from 21.62% to 12.08% to 11.31%, while MedAE rose from 2.20 to 2.59 to 2.60 m. The share within 25% went from 70.15% to 68.70% to 69.47%. |
| CV + fusion, all 2,592 Singapore test buildings | Fusion alone scored 15.72% MedRE and 2.86 m MedAE. The blend scored 15.69% and 2.80 m. The 95% interval for the MedRE change includes zero (−0.86 to +0.26 percentage points). |
| Unmapped CV vs fusion agreement (high-confidence tier, n = 27,794) | 67.9% agree within 25%, median absolute difference 1.30 m |
| Mapped discrepancies logged for visual audit | 112 Singapore and 44 Boon Lay mapped buildings contradicted by high-confidence multi-view CV; kept untouched and written to `cv_discrepancies.json` |

### Earlier v1.0 photo checks and Boon Lay Place patch

`pipeline/verify_heights.py` and `pipeline/check_patch.py` compare modelled heights with KartaView 360 street photos.

| Check | Result |
|---|---|
| Free reader, pilot | 312 readings from 1,140 buildings tried |
| Free reader, four island areas (CBD, East Coast, Serangoon Gardens, Yishun) | 244 readings from 985 buildings tried. Some were used to fit the fallback island curves |
| HDB storeys against OSM floors, island | 98.3% within one floor, 11,196 buildings, worst 39 floors |
| HDB storeys against OSM floors, pilot | 97.8% within one floor, 1,245 buildings, worst 13 floors |
| HDB height rule against photos (Boon Lay Place patch) | typical miss 8%, bias -3%, 21 blocks seen in several photos |
| Boon Lay Place 600 x 600 m patch (`check_patch.py`) | 53 buildings, 40 clear photos, 32 marked checked, 12 heights adopted (`photo`) |
| One single photo | good to 15 to 20%, sometimes far worse |

`pipeline/impact.mjs` shows where manual checks pay off most: in the pilot, 14% of the buildings decide 80% of the doubtful spots.

### Checking the trees

`tests/foliage_check.py` compares the pilot's tree map (with recorded street trees included) against 124 usable points labelled blind on aerial photos.

| Map | Agrees on area (90% range) | Trees found |
|---|---|---|
| Released v1.1.0 (multi-source + recorded street trees) | 87% (81 to 93%) | about 85% |
| Canopy v1 with the clearing veto only | 84% (78 to 89%) | 67% |

There is no equivalent blind aerial check for the rest of the island.

## Assumptions

1. **Multi-source fusion and CV models fitted on mapped buildings hold for unmapped buildings.** Consequence: 99.3% of island buildings now have mapped, CV-blended or fused heights (only 977 thin roofs and bridges remain on defaults), but unmapped heights still carry roughly 13 to 15% median relative error on held-out blocks, and larger errors on under-represented types such as industrial sheds and towers over 50 m.
2. **CV and fused predictions are calibrated on `hdb` and `osm_levels` targets, which are themselves floors times an assumed storey height.** Consequence: scores mainly measure floor counts; unusual floor-to-floor heights, lobbies, plant rooms and masts are missed.
3. **Every floor of one use has the same height, and roofs add a fixed amount.** Consequence: buildings with high lobbies, plant rooms or masts are too low.
4. **An OSM `height` tag is in metres.** The unit is ignored. Consequence: a height given in feet would come out about three times too high.
5. **OSM and HDB data are current and complete.** Consequence: new or demolished buildings may be wrong or missing.
6. **Buildings are solid blocks from the ground to a flat roof.** Consequence: void decks, arches and raised parts block signals in the model but not in reality. Pitched roofs and stepped towers are only as good as their mapped parts.
7. **Courtyards are closed in the mesh.** Consequence: traced rays cannot enter or cross them below roof height.
8. **Thin roofs and bridges do not block signals.** Consequence: spots under metal canopies or flyovers look too good.
9. **GEDTM30 smoothed over 30 m is good enough for the ground.** Consequence: cuttings, retaining walls and small ridges are lost. The model keeps some tree height, so forest ground can be a few metres too high.
10. **EGM2008 heights serve as heights above sea level.** Consequence: do not compare them with survey levels. Height differences inside the map matter for radio, and they are hardly affected.
11. **Water is level, and the sea is at 0 m.** Consequence: tides are ignored.
12. **A cell has trees where two of three fine maps agree.** Consequence: lone and young trees outside the NParks inventory are missed, and some lawns next to trees count as trees.
13. **Low NDVI or weak radar inside a stand means it was cleared.** Consequence: a dry or sparse stand can vanish. Clearing after the image dates is not seen.
14. **Trees have not grown since the canopy images of 2015 to 2019 (or the 2021 NParks snapshot).** Consequence: young stands and newly planted roadside trees are too low or missing.
15. **Trees known only from class maps are 10.2 m tall.** Consequence: a rough average stands in for the real height.
16. **Leaves reach the ground in a stand, and start at 30% of the height elsewhere.** Consequence: loss at street level depends on a guess.
17. **Recorded street trees have crowns in proportion to their height.** Consequence: single crowns can be wrong by several metres, and the 35% clear-trunk ratio is assumed for non-palms.
18. **Johor needs only its terrain.** Its buildings and trees are removed. Consequence: links into or across Johor look too good.

## Known errors and limits

- No radio measurement on air has been compared with a prediction made on this map.
- Of 14,793 mapped CV confirmations in Singapore, 11,194 used CV training labels. The other 3,599 include 1,858 in held-out test blocks, 1,502 in validation blocks and 239 in training blocks. Validation data helped select checkpoints and calibrate the model. The Boon Lay Place patch has 32 manual checks, including 12 adopted photo heights.
- Tall towers (50 m and over) tend to be underestimated by both the fusion model (-13% OOB bias) and street-level CV (-24% test bias), in part because KartaView panoramas mask the sky above about 42.7 degrees.
- GlobalBuildingAtlas LoD1 carries a [CC BY-NC 4.0 restriction](https://github.com/zhu-xlab/GlobalBuildingAtlas) that conflicts with the [ODbL 1.0 terms](https://opendatacommons.org/licenses/odbl/1-0/) for the combined building database. Redistribution permission for the Trees.sg mirror is also unverified. Both inputs remain in this candidate. See [Data sources](data-sources.md) for outstanding permissions.
- OSM floors and HDB storeys differ by up to 39 floors for single buildings. HDB wins.
- `building:min_level` and `min_height` are ignored, so a bridge between two towers becomes a solid block, unless it is tagged as a roof or bridge.
- An OSM tree can reappear on a cell that the veto cleared, if NDVI is over 0.3.
- Narrow buildings have some grid cells with a height but no building number.
- Links that leave the box have no terrain, buildings or trees outside it.

## Rebuild, or add a region

### Rebuild the map (using shipped CV/fusion heights)

`pipeline/heights_cv_singapore.json.gz` and `pipeline/heights_cv_boonlay.json.gz` are checked into the repository, so rebuilding the grids, mesh and tiles does not require retraining the ML models:

```
uv sync
uv run python pipeline/fetch_vector.py --region singapore
uv run python pipeline/fetch_raster.py --region singapore --only dtm_bare dem_glo30 canopy_height worldcover sentinel2 sentinel1
uv run python pipeline/fetch_heights.py --region singapore
uv run python pipeline/fetch_foliage.py --region singapore --only trees sg_landcover chm_v2 forest lulc_io osm_trees
uv run python pipeline/build.py --region singapore
uv run python tests/build_check.py singapore
```

- `fetch_foliage.py` fetches `trees` by default in v1.1.0 (producing `trees.csv` in `data/raw/<region>`). Once `trees.csv` is present, `build.py` includes street trees automatically.
- Files that exist are skipped. `--force` downloads them again.
- `build.py` alone took about 4 minutes for the island and half a minute for the pilot on the development computer, with four processes. Set the number with `--workers`.
- **You will not get exactly the released map.** OSM, HDB and the Sentinel search give newer data each time.
- The island check compares with the pilot, so build `boonlay` too.
- `verify_heights.py learn` overwrites `heights_<region>.json`. The island's file holds curves that this command cannot make. Keep a copy.

### Rebuild the v1.1.0 height fusion and CV models from scratch

For an optional research rebuild, first generate footprints and grids for both regions using the previous section. Follow [the environment setup and reproduction instructions](cv-height-model.md) for the pinned Python and GPU dependencies. The Singapore harvest uses the bundled `pipeline/swarm_plan.json`. The commands below replace model outputs and are unnecessary for rebuilding from the supplied height tables.

```powershell
# 1. Multi-source geospatial features & spatial-block LightGBM fusion
.venv\Scripts\python.exe pipeline/height_features.py --region singapore
.venv\Scripts\python.exe pipeline/height_features.py --region boonlay
.venv-cv\Scripts\python.exe pipeline/height_fusion.py --region singapore
.venv-cv\Scripts\python.exe pipeline/height_fusion.py --region boonlay

# 2. Street-level KartaView harvesting, 2-arch GPU training & TTA ensemble inference
.venv\Scripts\python.exe pipeline/cv_harvest.py cache --region singapore
.venv\Scripts\python.exe pipeline/cv_harvest.py swarm --region singapore --plan pipeline/swarm_plan.json --priority 0 --budget 180
.venv-cv\Scripts\python.exe pipeline/cv_levels.py train --region singapore --arch convnext_tiny --epochs 14 --out data/heights/singapore/cv_model_convnext.pt
.venv-cv\Scripts\python.exe pipeline/cv_levels.py train --region singapore --arch resnet34 --epochs 12 --split-from data/heights/singapore/cv_model_convnext.pt --out data/heights/singapore/cv_model_resnet34.pt
.venv-cv\Scripts\python.exe pipeline/cv_levels.py infer --region singapore --models data/heights/singapore/cv_model_convnext.pt data/heights/singapore/cv_model_resnet34.pt --tta --out data/heights/singapore/cv_predictions.json

# 3. Held-out calibration, confirmation & final map rebuild
.venv\Scripts\python.exe pipeline/cv_confirm.py --region singapore --sheets
.venv\Scripts\python.exe pipeline/cv_confirm.py --region boonlay --sheets
uv run python pipeline/build.py --region singapore
uv run python pipeline/build.py --region boonlay
```

### Add a region

1. Add an entry to `pipeline/regions.json`: `title`, `svy21` as `[e0, n0, e1, n1]`, `cell`, and `home` with a centre and zoom. Keep the cell at 5 m and make both sides multiples of 40 m. Add `"flat_water": true` if there is sea or a reservoir.
2. Run the download and `build.py` commands above with the new name.
3. If the box reaches into Johor, supply `singapore_land.geojson`. `fetch_vector.py` makes this file only for the region named `singapore`.
4. The region uses the pilot's fallback height rules until you add `pipeline/heights_<region>.json` or run `height_features.py` -> `height_fusion.py` -> `cv_confirm.py` to generate `pipeline/heights_cv_<region>.json.gz`.
5. Add the region to the map list in `app/js/main.js`. It names only `singapore` and `boonlay`.

The build needs the OSM, HDB, boundary, terrain, canopy v1 and Sentinel-2 files. With `flat_water` it also needs `lulc_io.tif`. It can do without the other layers, with a poorer result. If canopy v2 is missing, canopy v1 counts as two votes. The rules, default heights and data sources are made for Singapore.
