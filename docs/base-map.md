# How the base map was built {#base_map}

The base map is a 3D model of ground, buildings and trees. The radio model and the ray tracer both work on it.
This page says which data went in, which rules were applied, and where the result can be wrong.
Sources and licences are listed in [Data sources](data-sources.md). The file format is specified in [ISLAND.md](ISLAND.md).

**The released map has no individually recorded street trees.** The NParks tree inventory came from a repository that states no licence, so it was left out. The development map had it. The section "Street trees left out" below gives the numbers, the consequence, and how to add the trees for private use.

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
 OSM, HDB, boundary      terrain, canopy v1,       Google building      canopy v2, ecosystem map,
                         WorldCover, Sentinel      heights 2023         land cover 2023, forest loss
        |                        |                        |                        |
 fetch_vector.py         fetch_raster.py          fetch_heights.py         fetch_foliage.py
        |                        |                        |                        |
        +------------------------+-----------+------------+------------------------+
                                             |
                                    data/raw/<region>/
                                    data/raw/shared/
                                             |
   regions.json, heights_*.json, ----->  build.py
   checked_*.json                            |
                                             |  1. ground: smooth, level the water
                                             |  2. buildings: merge footprints, choose heights
                                             |  3. building grid
                                             |  4. trees: vote, veto, height, crown base
                                             |  5. 10 m grids
                                             |  6. triangle mesh
                                             |  7. names, vector tiles, boundary, satellite images
                                             |
                       +---------------------+----------------------+
                       |                                            |
              data/rt/<region>/                            app/data/<region>/
              grids and mesh for the                       tiles, lists and images
              server and ray tracer                        for the browser

   Height check, run by hand:
   street photos -> verify_heights.py, check_patch.py -> heights_*.json, checked_*.json -> build.py again
```

The build works in blocks of 2,000 x 2,000 cells. Each block is read with 40 extra cells on every side, so filters and tree crowns leave no seams.

## Download step

Everything in the released map was downloaded on 27 December 2026. "Used" means that `build.py` reads the file. This was checked in the code.

### Layers used by the build

| File in `data/raw/<region>` | Script | Content | Source detail | Date of the data | How it was resampled |
|---|---|---|---|---|---|
| `osm_buildings.json` | fetch_vector | Building outlines and parts with tags | vector | OSM as of 27 Dec 2026 | none |
| `singapore_land.geojson` (island only) | fetch_vector | Land of Singapore | vector | 27 Dec 2026 | none |
| `../shared/hdb_property.csv` | fetch_vector | HDB blocks with storey counts | table | downloaded 27 Dec 2026 | none |
| `../shared/hdb_buildings.geojson` | fetch_vector | HDB footprints | vector | downloaded 27 Dec 2026 | none |
| `../shared/ge2025_boundary.geojson` | fetch_vector | Electoral boundaries, display only | vector | 2025 | none |
| `dtm_bare.tif` | fetch_raster | GEDTM30 bare ground | 30 m | nominal 2006 to 2015 | bilinear at 30 m, then cubic to 5 m in the build |
| `canopy_height.tif` | fetch_raster | Meta/WRI canopy height v1 | 1.19 m | images 2017 to 2019 (pilot), 2015 to 2019 (island) | average to 5 m |
| `worldcover.tif` | fetch_raster | ESA WorldCover classes | 10 m | 2021 | nearest |
| `s2_red.tif`, `s2_nir.tif` | fetch_raster | Sentinel-2 red and near infrared | 10 m | see below | bilinear, then median over the days |
| `s2_rgb.tif` | fetch_raster | Sentinel-2 colour, display only | 10 m | as above | as above |
| `s1_vh.tif` | fetch_raster | Sentinel-1 VH radar, tree veto and display | 10 m | 21 Oct to 21 Dec 2026 | bilinear, then median over 12 passes |
| `s1_vv.tif` | fetch_raster | Sentinel-1 VV radar, display only | 10 m | as above | as above |
| `h_google.tif`, `p_google.tif` | fetch_heights | Google Open Buildings 2.5D: height and building presence | 0.5 m pixels | 30 June 2023 | average to 4 m, then bilinear |
| `sg_landcover.tif` | fetch_foliage | Singapore ecosystem map (Gaw, Yee and Richards) | 0.3 m | published 2019 | most common class in each 5 m cell |
| `chm_v2.tif` | fetch_foliage | Meta/WRI canopy height v2 | about 1.19 m | as canopy v1 | average to 5 m |
| `forest_loss.tif` | fetch_foliage | Hansen year of forest loss, v1.13 | 30 m | 2001 to 2025 | nearest |
| `lulc_io.tif` | fetch_foliage | Impact Observatory land cover | 10 m | 2023 | nearest |
| `osm_trees.json` | fetch_foliage | Single trees and tree rows. Its forest and orchard shapes are not used | vector | 27 Dec 2026 | none |
| `trees.csv` | fetch_foliage | NParks street and park trees. **Not in the released map** | table | Oct 2021 | none |

The date and scene list of each raster is in `raster_sources.json`, `height_sources.json` and `foliage_sources.json` beside the files. `fetch_vector.py` writes no such record. The two `foliage_sources.json` files still list the tree inventory, because it was downloaded for the development map. The released build did not read it.

**Sentinel-2.** The script looks back 24 months and found 175 scenes. It masks clouds with the scene classification layer and widens the mask by three pixels. The small pilot box uses the 8 clearest days. The large box uses the days that best fill the gaps. Both ended with 8 scenes:

- Pilot: 3 February 2025 to 25 March 2026. Every pixel has at least 6 clear looks, 8 at the median.
- Island: 8 June 2025 to 22 August 2026. Every pixel has at least 1 clear look, 7 at the median.

**Sentinel-1.** The newest six full passes in each direction: relative orbit 171 ascending and 18 descending.

### Layers downloaded but not used by the build

No other script in this repository reads these files either. You can skip them.

| File | Script | Content |
|---|---|---|
| `dem_glo30.tif` | fetch_raster | Copernicus GLO-30 surface model, 30 m, 2011 to 2015 |
| `gba.geojson` | fetch_heights | GlobalBuildingAtlas LoD1 (a non-commercial licence) |
| `overture.geojson` | fetch_heights | Overture Maps buildings, release 2026-12-16.0. Its heights here are copies of OSM |
| `palsar_hv.tif` | fetch_foliage | PALSAR-2 HV radar, 25 m, 2021 |
| `treecover2000.tif` | fetch_foliage | Hansen tree cover in 2000, 30 m |
| `nparks_parks_reserves.geojson`, `nparks_nature_ways.geojson` | fetch_foliage | NParks parks and nature ways |
| `osm_landuse.json` | fetch_vector | OSM woods, scrub, water, forest and parks |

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

The first rule that applies gives the height. Rules 5 to 7 come later and can replace it.

| Order | Condition | Height in metres | Source code in the files |
|---|---|---|---|
| 1 | HDB storey count, flats | `2.8 * n + 2.0` | `hdb` |
| 1 | HDB storey count, car park that is not residential | `3.0 * n + 1.5` | `hdb` |
| 2 | OSM `height` tag | the tag | `osm_height` |
| 3 | Island only: OSM floors of 10 or more, house number is digits plus one letter, use is apartments, residential, construction or not stated | `2.8 * n + 2.0` | `osm_levels` |
| 3 | OSM `building:levels` tag | `n * storey + 1.0` | `osm_levels` |
| 4 | Nothing known | default by use | `guess` |
| 5 | Parts replace the outline | see above | that of the outline or part |
| 6 | Still a default, not a thin roof, satellite rule exists | see below | `satellite` |
| 7 | Checked on photos and a height was adopted | the photo height | `photo` |

`n` is the number of floors. After rule 4 the height is limited to 2.5 to 300 m.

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

### Satellite heights

These rules replace defaults only. The input is Google Open Buildings 2.5D for 2023:

```
s = 80th percentile of the 4 m height pixels inside the footprint
    pixels count only where building presence > 0.4
    at least 3 such pixels are needed, otherwise there is no value
```

The raw value runs high among dense blocks, so it is never used directly. The fitted rules are in `pipeline/heights_<region>.json`.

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
- Island only: homes under 400 m2 tagged residential, apartments or dormitory get a default of 10 m instead of 25 to 36 m. Their mapped neighbours have a median of 10.6 m. They still count as `guess` unless curve B applies.
- The line for large buildings was refitted on 65 street-photo readings from four areas of the island. The curves come from the median height of mapped buildings at each satellite value.

A region without its own rule file uses the pilot's.

### Photo-checked buildings and thin roofs

`pipeline/checked_*.json` holds 32 buildings checked on street photos in one 600 x 600 m patch round Boon Lay Place. For 12 of them the photo height replaced the modelled one. HDB blocks of five storeys or more keep the official count: a storey count is better than one photo.

Shapes tagged roof, canopy, carport or bridge are **thin**. The map draws them, with a default of 4 m. They are left out of the building grid and the mesh, so they block no signals. There are 1,930 on the island and 267 in the pilot.

### Where the heights come from

These are the released maps. Buildings are identical to the development map.

| Source | Island buildings | Share | Share of built area | Pilot buildings | Share | Share of built area |
|---|---|---|---|---|---|---|
| HDB storeys | 13,943 | 10.5% | 17% | 1,809 | 21.2% | 18% |
| OSM height | 3,733 | 2.8% | 6% | 86 | 1.0% | 5% |
| OSM floors | 28,642 | 21.6% | 26% | 2,654 | 31.1% | 33% |
| Satellite rule | 21,610 | 16.3% | 36% | 759 | 8.9% | 26% |
| Photo | 12 | under 0.1% | under 0.1% | 12 | 0.1% | 0.2% |
| Default | 64,800 | 48.8% | 14% | 3,207 | 37.6% | 17% |
| **All** | **132,740** | | | **8,527** | | |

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
- The island has 3,901,091 triangles, the pilot 395,436.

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

All three fine maps agree on 65% of the final tree area, in both regions.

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

### Individually recorded trees

These rules are in the code but **did nothing in the released map**, because `trees.csv` was absent.

The tree height is the middle of its recorded height band. Trees under 4 m are ignored.

| Kind | Crown radius | Clear trunk |
|---|---|---|
| Palms (21 genera, matched by name) | 2.5 m | larger of `h - 3` and `0.6 * h` |
| Rain tree (*Samanea*), girth band starting at 1.1 m or over 1.5 m | `0.5 * h` | `0.35 * h` |
| Rain tree, thinner | `0.35 * h` | `0.35 * h` |
| Any other species | `0.3 * h` | `0.35 * h` |

A recorded tree is used if it is not in a stand, not on a building, and NDVI is over 0.2. It then overwrites the canopy height under its crown, at least 2.6 m in radius. Where crowns overlap, the tallest wins.

### Street trees left out

| | Island, released | Island, development map | Pilot, released | Pilot, development map |
|---|---|---|---|---|
| Recorded trees | **0** | 455,530 | **0** | 38,868 |
| Tree area | **18,102 ha** | 18,894 ha | **1,477 ha** | 1,542 ha |
| Tree area from canopy v1 and the clearing veto only | 18,738 ha | 18,738 ha | 1,218 ha | 1,218 ha |
| Added compared with that | 4,671 ha | 5,449 ha | 352 ha | 416 ha |
| Dropped compared with that | 5,308 ha | 5,294 ha | 94 ha | 92 ha |
| Median and 90th percentile tree height | 11.3 / 21.2 m | 11.3 / 21.1 m | 13.0 / 25.5 m | 13.0 / 25.2 m |

Ground, buildings and mesh are identical in both maps, cell by cell.

**What this changes:**

- 792 ha of the island (4% of the tree area) and 65 ha of the pilot have trees in the development map and none here. These are mostly crowns along roads and in open parks.
- On a further 442 ha of the island, both maps have trees but of a different height. There the released map keeps the height from the canopy models.
- **Under roadside trees the released map predicts less loss than the development map.** Links at street level can look better than they are. The effect grows with frequency and with the number of crowns crossed.
- Satellite passes seen from a tree-lined street can look clearer than they are.
- The map draws no single tree crowns.
- Many roadside trees are still there, because the canopy models see them.

**Add the trees for private use.** The inventory has no stated licence. Check the terms yourself and do not pass on the trees or a map built with them.

```
uv run python pipeline/fetch_foliage.py --region singapore --only trees
uv run python pipeline/build.py --region singapore
```

Do the same with `boonlay` for the pilot. The build needs the other raw layers in `data/raw` too. If they are not there, run all four download scripts first. Stop tracing during the build. Restart the server and reload the app afterwards. `street_trees` in `app/data/<region>/meta.json` must then be above 0. To go back, delete `trees.csv` from `data/raw/<region>` and build again.

## Outputs

### `data/rt/<region>/`: for the server and the ray tracer

H and W are the rows and columns of the 5 m grid. A decimetre is 0.1 m.

| File | Type and shape | Unit | Meaning |
|---|---|---|---|
| `dtm.npy` | int16, H x W | decimetres | Ground above the EGM2008 geoid |
| `bld.npy` | int16, H x W | decimetres | Building height above ground, 0 = none |
| `bid.npy` | int32, H x W | none | Building index + 1, 0 = none |
| `can.npy` | int16, H x W | decimetres | Top of the tree canopy above ground, 0 = none |
| `cb.npy` | int16, H x W | decimetres | Crown base above ground. Negative marks a recorded tree; there are none in the released map |
| `dtm10`, `bld10`, `bid10`, `can10`, `cb10` (`.npy`) | same types, H/2 x W/2 | same | The same layers at 10 m |
| `treecheck.npy` | uint8, H x W | none | Number of fine votes, plus 16 where canopy v1 with the clearing veto says tree. For checks only |
| `trees.npy` | float32, n x 5 | metres | Recorded trees: easting, northing, crown radius, clear trunk, height. 0 rows in the released map |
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
| `l` | Floors, if known |
| `s` | Height source, see the rule table |
| `k` | Use |
| `c` | 1 if checked on photos |
| `thin` | 1 for a thin roof |

Low zoom levels leave out small buildings and simplify outlines. The forest layer shows five height bands and is for display only. The radio model reads the grids.

## Checking the heights

### The loop

`pipeline/verify_heights.py` compares modelled heights with open 360 degree street photos from KartaView.

1. **Free reader (`auto`, `area`).** A program aims a photo at a building and looks for the edge between sky and roof.
2. **Control.** HDB storeys are official. The reader measured HDB blocks 15% too high, so this bias is divided out of all its readings.
3. **Blind ruler (`sample`).** A person or a vision model reads the roof against numbered ticks. They never see the modelled height.
4. **Learn (`learn`).** A rule for unmapped buildings is fitted on the free readings. It is kept only if its typical miss on blind readings is at least 20% smaller than that of the default.
5. **Score (`score`).** New buildings are read in the next round.

Results:

| Check | Result |
|---|---|
| Free reader, pilot | 312 readings from 1,140 buildings tried |
| Free reader, four island areas (CBD, East Coast, Serangoon Gardens, Yishun) | 244 readings from 985 buildings tried. Some of them were used to fit the island rule |
| HDB storeys against OSM floors, island | 98.3% within one floor, 11,196 buildings, worst 39 floors |
| HDB storeys against OSM floors, pilot | 97.8% within one floor, 1,245 buildings, worst 13 floors |
| HDB height rule against photos | typical miss 8%, bias -3%, 21 blocks seen in several photos |
| Large unmapped buildings, pilot rule | typical miss fell from 20% to 10%, bias from -18% to -4%, on only 7 new readings |
| Buildings with OSM height or floors | typical miss 31% in one round. Not settled |
| Small unmapped buildings, pilot | satellite height shows no relation to photos (r = 0.04) |
| One single photo | good to 15 to 20%, sometimes far worse |

"Typical miss" is the median absolute error. The photo results were taken before this release. They are quoted from [WORKFLOW.md](WORKFLOW.md) and still apply, because the buildings did not change.

### Checking one patch

`pipeline/check_patch.py` looks at every building in a small patch, with up to three photos from different directions. In the 53-building patch, 40 had a clear photo, 32 are marked checked and 12 heights were replaced. `pipeline/impact.mjs` shows where such a check pays off: in the pilot, 14% of the buildings decide 80% of the doubtful spots.

### Checking the trees

`tests/foliage_check.py` compares the pilot's tree map with 124 usable points labelled blind on aerial photos.

| Map | Agrees on area (90% range) | Trees found |
|---|---|---|
| Released | 89% (83 to 95%) | about 85% |
| Development, with recorded trees | 87% (81 to 93%) | about 85% |
| Canopy v1 with the clearing veto | 84% (78 to 89%) | 67% |

The first two rows do not differ in a meaningful way. The points were not aimed at roadside trees, so this test does **not** show that leaving them out is harmless. There is no such test for the rest of the island.

## Assumptions

1. **Unknown buildings have a typical height for their use.** Consequence: 48.8% of the island's buildings, 14% of the built area, can be far off. The map shows them in a sand colour.
2. **Satellite rules fitted on some buildings hold for others.** Consequence: errors of the same sign over whole estates are possible, above all where no photos were read.
3. **Every floor of one use has the same height, and roofs add a fixed amount.** Consequence: buildings with high lobbies, plant rooms or masts are too low.
4. **An OSM `height` tag is in metres.** The unit is ignored. Consequence: a height given in feet would come out about three times too high.
5. **OSM and HDB data are current and complete.** Consequence: new or demolished buildings may be wrong or missing.
6. **Buildings are solid blocks from the ground to a flat roof.** Consequence: void decks, arches and raised parts block signals in the model but not in reality. Pitched roofs and stepped towers are only as good as their mapped parts.
7. **Courtyards are closed in the mesh.** Consequence: traced rays cannot enter or cross them below roof height.
8. **Thin roofs and bridges do not block signals.** Consequence: spots under metal canopies or flyovers look too good.
9. **GEDTM30 smoothed over 30 m is good enough for the ground.** Consequence: cuttings, retaining walls and small ridges are lost. The model keeps some tree height, so forest ground can be a few metres too high.
10. **EGM2008 heights serve as heights above sea level.** Consequence: do not compare them with survey levels. Height differences inside the map matter for radio, and they are hardly affected.
11. **Water is level, and the sea is at 0 m.** Consequence: tides are ignored.
12. **A cell has trees where two of three maps agree.** Consequence: lone and young trees are missed, and some lawns next to trees count as trees.
13. **Low NDVI or weak radar inside a stand means it was cleared.** Consequence: a dry or sparse stand can vanish. Clearing after the image dates is not seen.
14. **Trees have not grown since the canopy images of 2015 to 2019.** Consequence: young stands are too low.
15. **Trees known only from class maps are 10.2 m tall.** Consequence: a rough average stands in for the real height.
16. **Leaves reach the ground in a stand, and start at 30% of the height elsewhere.** Consequence: loss at street level depends on a guess.
17. **Leaving out the street-tree inventory is acceptable.** Consequence: too little loss under many roadside trees, see "Street trees left out" above.
18. **Johor needs only its terrain.** Its buildings and trees are removed. Consequence: links into or across Johor look too good.
19. **Recorded trees have crowns in proportion to their height.** This matters only if you add them. Consequence: single crowns can be wrong by several metres.

## Known errors and limits

- No radio measurement on air has been compared with a prediction made on this map.
- Photo checks cover the pilot and four other areas. All 32 buildings marked as checked are in one patch of the pilot.
- The two regions differ on purpose. The island uses newer height rules. For the same building the pilot and the island can give different heights.
- OSM floors and HDB storeys differ by up to 39 floors for single buildings. HDB wins.
- `building:min_level` and `min_height` are ignored, so a bridge between two towers becomes a solid block, unless it is tagged as a roof or bridge.
- An OSM tree can reappear on a cell that the veto cleared, if NDVI is over 0.3.
- Narrow buildings have some grid cells with a height but no building number.
- Links that leave the box have no terrain, buildings or trees outside it.

## Rebuild, or add a region

### Rebuild

```
uv sync
uv run python pipeline/fetch_vector.py --region singapore
uv run python pipeline/fetch_raster.py --region singapore --only dtm_bare canopy_height worldcover sentinel2 sentinel1
uv run python pipeline/fetch_heights.py --region singapore --only google_25d
uv run python pipeline/fetch_foliage.py --region singapore --only sg_landcover chm_v2 forest lulc_io osm_trees
uv run python pipeline/build.py --region singapore
uv run python tests/build_check.py singapore
```

- `fetch_foliage.py` skips the street-tree inventory unless you ask for it with `--only trees`. Once `trees.csv` is in `data/raw/<region>`, every later build uses it.
- Files that exist are skipped. `--force` downloads them again.
- `build.py` alone took about 4 minutes for the island and half a minute for the pilot on the development computer, with four processes. Set the number with `--workers`.
- **You will not get exactly the released map.** OSM, HDB and the Sentinel search give newer data each time.
- The island check compares with the pilot, so build `boonlay` too.
- `verify_heights.py learn` overwrites `heights_<region>.json`. The island's file holds curves that this command cannot make. Keep a copy.

### Add a region

1. Add an entry to `pipeline/regions.json`: `title`, `svy21` as `[e0, n0, e1, n1]`, `cell`, and `home` with a centre and zoom. Keep the cell at 5 m and make both sides multiples of 40 m. Add `"flat_water": true` if there is sea or a reservoir.
2. Run the commands above with the new name.
3. If the box reaches into Johor, supply `singapore_land.geojson`. `fetch_vector.py` makes this file only for the region named `singapore`.
4. The region uses the pilot's height rules until you add `pipeline/heights_<region>.json`.
5. Add the region to the map list in `app/js/main.js`. It names only `singapore` and `boonlay`.

The build needs the OSM, HDB, boundary, terrain, canopy v1 and Sentinel-2 files. With `flat_water` it also needs `lulc_io.tif`. It can do without the other layers, with a poorer result. If canopy v2 is missing, canopy v1 counts as two votes. The rules, default heights and data sources are made for Singapore.
