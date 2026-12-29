# Data sources {#data_sources}

The map uses downloads from **2026-12-27**, with KartaView panoramas collected through **2026-12-28**. The versions below come from the fetch scripts and their download records.

This page describes what each provider says. It is not legal advice.

"Not verified" means the provider's own page could not be read or does not say.

## At a glance

| Source | In the released map | Licence | Status |
|---|---|---|---|
| OpenStreetMap | yes | ODbL 1.0 | verified |
| HDB Property Information | yes | Singapore Open Data Licence 1.0 | verified |
| HDB Existing Building | yes | Singapore Open Data Licence 1.0 | verified |
| Electoral Boundary 2025 | yes | Singapore Open Data Licence 1.0 | verified |
| GEDTM30 | yes | CC BY 4.0 | verified |
| Meta/WRI canopy height v1 and v2 | yes | CC BY 4.0 | verified |
| Gaw, Yee & Richards 2019 | yes | CC BY 4.0 | verified in the paper; the figshare record's licence field is empty |
| ESA WorldCover 2021 v200 | yes | CC BY 4.0 | verified |
| Impact Observatory LULC 2023 | yes | CC BY 4.0 | verified |
| Hansen GFC-2025-v1.13 | yes | CC BY 4.0 | verified |
| Sentinel-2 L2A | yes | Copernicus Sentinel data terms | verified |
| Sentinel-1 RTC | yes | CC BY 4.0 | verified |
| Google Open Buildings 2.5D Temporal v1 | yes | CC BY 4.0 or ODbL 1.0 | verified |
| GlobalBuildingAtlas LoD1 | yes | CC BY-NC 4.0 | non-commercial source, ODbL compatibility unresolved |
| Overture Maps buildings | yes | ODbL 1.0 | verified |
| Copernicus DEM GLO-30 | yes | Copernicus DEM licence | verified |
| KartaView photos | heights derived from them (89,075 facade crops; no photos shipped) | CC BY-SA 4.0 | verified |
| NParks tree records via sgtreesdata | yes | No licence stated by mirror | © Trees.sg / NParks, redistribution unverified |
| JAXA PALSAR-2 mosaic | no | JAXA terms | terms specific to the mosaic not verified |
| Hansen treecover2000 | no | CC BY 4.0 | verified |
| NParks Parks and Nature Ways | no | Singapore Open Data Licence 1.0 | verified |
| OneMap basemap tiles | live | OneMap Terms of Use | verified |
| CelesTrak | live | none stated | licence not verified |
| SatNOGS DB | live | CC BY-SA 4.0 | verified |
| prop.kc2g.com / GIRO | live | GIRO: CC BY-NC-SA 4.0; KC2G: none stated | KC2G terms not verified |

## Sources in the released map

### OpenStreetMap

- **Citation:** OpenStreetMap contributors (2026). *OpenStreetMap* [data set]. OpenStreetMap Foundation. Retrieved through the Overpass API. <https://www.openstreetmap.org/>
- **Version:** database state 2026-12-27T13:54:51Z (building extract).
- **Licence:** [Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
- **Attribution asked:** "Provide credit to OpenStreetMap by displaying our attribution notice" and "Make clear that the data is available under the Open Database License" ([copyright page](https://www.openstreetmap.org/copyright)). The usual notice is "© OpenStreetMap contributors".
- **Used for:** buildings and building parts, land use, single trees and tree rows, coastline and the Singapore land boundary.
- **Restrictions:** share-alike. "If you alter or build upon our data, you may distribute the result only under the same license."
- **Access:** the public Overpass instances ask users to stay under about 10,000 requests and 1 GB a day ([Overpass manual](https://dev.overpass-api.de/overpass-doc/en/preface/commons.html)).

### data.gov.sg: HDB and electoral data

- Housing & Development Board. *HDB Property Information* [data set]. data.gov.sg, dataset `d_17f5382f26140b1fdae0ba2ef6239d2f`. Listed coverage 1937-01-01 to 2025-12-31; last updated 2026-10-08. <https://data.gov.sg/datasets/d_17f5382f26140b1fdae0ba2ef6239d2f/view>
- Housing & Development Board. *HDB Existing Building* [data set]. data.gov.sg, dataset `d_16b157c52ed637edd6ba1232e026258d`. Last updated 2026-11-06. <https://data.gov.sg/datasets/d_16b157c52ed637edd6ba1232e026258d/view>
- Elections Department. *Electoral Boundary 2025 (GEOJSON)* [data set]. data.gov.sg, dataset `d_7ddf956dfc1c59080bf95bba1c58a5d2`. Last updated 2025-03-12. <https://data.gov.sg/datasets/d_7ddf956dfc1c59080bf95bba1c58a5d2/view>

All three were accessed 2026-12-27.

- **Licence:** [Singapore Open Data Licence version 1.0](https://data.gov.sg/open-data-licence). The dataset metadata has no licence field; this is the site-wide licence.
- **Allows:** "use, access, download, copy, distribute, transmit, modify and adapt the datasets, or any derived analyses or applications, whether commercially or non-commercially".
- **Attribution asked:** "a conspicuous notice acknowledging the source of the datasets and including a link to the most recent version of this Licence", for example: "Contains information from {dataset} accessed on {date} from {source} which is made available under the terms of the Singapore Open Data Licence version 1.0 {link}".
- **Used for:** HDB block heights (from storey counts), HDB buildings missing from OpenStreetMap, electoral boundary lines.
- **Restrictions:** no rights over personal data, third-party rights, patents, trade marks or design rights. No suggestion of official status or endorsement. Sub-licences only "if this is necessary to enable users of your application and/or website ... to use your application or access your website", and no rights pass to "Downstream Sub-Licensees".

### GEDTM30 (bare-earth terrain)

- **Citation (data):** Ho, Y. & Hengl, T. (2025). *Global Ensemble Digital Terrain Model 30m (GEDTM30)*, v1.1 [data set]. OpenGeoHub / Zenodo. <https://doi.org/10.5281/zenodo.15689805>
- **Citation (paper):** Ho, Y.-F., Grohmann, C. H., Lindsay, J., Reuter, H. I., Parente, L., Witjes, M. & Hengl, T. (2025). GEDTM30: global ensemble digital terrain model at 30 m and derived multiscale terrain variables. *PeerJ* 13, e19673. <https://doi.org/10.7717/peerj.19673>
- **Version:** file `gedtm_rf_m_30m_..._v20250611.tif` from `s3.opengeohub.org`. Nominal period 2006 to 2015. The version tag v20250611 belongs to v1.1; the v1.2 files are tagged `_v1.2` ([v1.2.0 record](https://doi.org/10.5281/zenodo.18887460)). The 30 m file is hosted outside Zenodo.
- **Licence:** [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) ([project README](https://codeberg.org/openlandmap/GEDTM30)).
- **Attribution asked:** cite the data set and paper above.
- **Used for:** ground height.
- **Restrictions:** attribution; state that it was modified (resampled here).

### Meta / WRI canopy height

- **v1:** Meta and World Resources Institute (2024). *High Resolution Canopy Height Maps (CHM)* [data set, `alsgedi_global_v6_float`]. AWS Open Data. <https://registry.opendata.aws/dataforgood-fb-forests/>. Source imagery © 2016 Maxar.
- **v1 paper:** Tolan, J., Yang, H.-I., Nosarzewski, B., et al. (2024). Very high resolution canopy height maps from RGB imagery using self-supervised vision transformer and convolutional decoder trained on aerial lidar. *Remote Sensing of Environment* 300, 113888. <https://doi.org/10.1016/j.rse.2023.113888>
- **v2:** Meta and World Resources Institute (2026). *Canopy Height Maps v2* [data set, `dinov3_global_chm_v2_ml3`]. AWS Open Data. <https://registry.opendata.aws/dataforgood-fb-forestsv2/>. Source imagery credited to Vantor.
- **v2 paper:** Brandt, J., Yi, S., Tolan, J., Li, X., Potapov, P., Ertel, J., Spore, J., Vo, H. V., Ramamonjisoa, M., Labatut, P., Bojanowski, P. & Couprie, C. (2026). CHMv2: Improvements in global canopy height mapping using DINOv3. arXiv:2603.06382. <https://arxiv.org/abs/2603.06382>
- **Version:** accessed 2026-12-27. Imagery dates vary by tile and are recorded in the download metadata (from 2015).
- **Licence:** [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
- **Attribution asked:** the registry citation, with the access date and the imagery owner.
- **Used for:** where trees are and how tall.
- **Restrictions:** attribution; state that it was modified (averaged to 5 m).

### Singapore terrestrial ecosystems map

- **Citation (data):** Richards, D., Gaw, L. Y.-F. & Yee, A. T. K. (2019). *A high-resolution map of Singapore's terrestrial ecosystems*, version 4 [data set]. figshare. <https://doi.org/10.6084/m9.figshare.8267510.v4>
- **Citation (paper):** Gaw, L. Y.-F., Yee, A. T. K. & Richards, D. R. (2019). A high-resolution map of Singapore's terrestrial ecosystems. *Data* 4(3), 116. <https://doi.org/10.3390/data4030116>
- **Licence:** [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The paper states "Dataset License: CC-BY 4.0". The figshare record's own licence field is empty.
- **Attribution asked:** cite the paper when using the data set.
- **Used for:** one of the three fine-resolution tree-cover maps.
- **Restrictions:** attribution; state that it was modified (resampled to 5 m).

### ESA WorldCover 2021

- **Citation:** Zanaga, D., Van De Kerchove, R., Daems, D., De Keersmaecker, W., Brockmann, C., Kirches, G., Wevers, J., Cartus, O., Santoro, M., Fritz, S., Lesiv, M., Herold, M., Tsendbazar, N. E., Xu, P., Ramoino, F. & Arino, O. (2022). *ESA WorldCover 10 m 2021 v200*. Zenodo. <https://doi.org/10.5281/zenodo.7254221>
- **Licence:** [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) ([data access page](https://esa-worldcover.org/en/data-access)).
- **Attribution asked:** "© ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium".
- **Used for:** tree-cover check.

### Impact Observatory land use / land cover 2023

- **Citation:** Karra, K., Kontgis, C., Statman-Weil, Z., Mazzariello, J. C., Mathis, M. & Brumby, S. P. (2021). Global land use / land cover with Sentinel-2 and deep learning. *IGARSS 2021*, 4704-4707. <https://doi.org/10.1109/IGARSS47720.2021.9553499>. Data: *10 m Annual Land Use Land Cover (io-lulc-annual-v02)*, 2023, Impact Observatory, Microsoft and Esri, <https://planetarycomputer.microsoft.com/dataset/io-lulc-annual-v02>
- **Licence:** [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
- **Attribution asked:** credit Impact Observatory, Microsoft and Esri. No fixed wording found.
- **Used for:** tree-cover check and water (ground flattening).

### Hansen Global Forest Change

- **Citation:** Hansen, M. C., Potapov, P. V., Moore, R., Hancher, M., Turubanova, S. A., Tyukavina, A., Thau, D., Stehman, S. V., Goetz, S. J., Loveland, T. R., Kommareddy, A., Egorov, A., Chini, L., Justice, C. O. & Townshend, J. R. G. (2013). High-resolution global maps of 21st-century forest cover change. *Science* 342, 850-853. <https://doi.org/10.1126/science.1244693>
- **Version:** GFC-2025-v1.13 ([download page](https://storage.googleapis.com/earthenginepartners-hansen/GFC-2025-v1.13/download.html)).
- **Licence:** [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
- **Attribution asked:** "Source: Hansen/UMD/Google/USGS/NASA", with the licence link and a note of changes.
- **Used for:** the `lossyear` layer removes recently cleared stands. `treecover2000` is also downloaded but the build does not read it.

### Copernicus Sentinel-2 L2A

- **Citation:** European Union / European Space Agency. *Copernicus Sentinel-2 Level-2A*. Cloud-optimised copies by Element 84 on AWS. <https://registry.opendata.aws/sentinel-2-l2a-cogs/>
- **Version:** cloud-masked median of clear scenes from the 24 months to 2026-12-27; scene IDs are in the download metadata.
- **Licence:** [Copernicus Sentinel data terms](https://sentinel.esa.int/documents/247904/690755/Sentinel_Data_Legal_Notice). They permit reproduction, distribution, communication to the public, adaptation and combination ([licence text](https://ads.atmosphere.copernicus.eu/licences/ec-sentinel)).
- **Attribution asked:** "Contains modified Copernicus Sentinel data [Year]". Years used here: 2025 and 2026.
- **Used for:** the satellite photo background and the vegetation index.
- **Restrictions:** no warranty; no suggestion of official endorsement.

### Copernicus Sentinel-1 RTC

- **Citation:** *Sentinel-1 Radiometrically Terrain Corrected (RTC)*. Processed by Catalyst, licensed and hosted by Microsoft Planetary Computer; source data ESA. <https://planetarycomputer.microsoft.com/dataset/sentinel-1-rtc>
- **Version:** median of 12 passes, the newest 2026-12-20.
- **Licence:** [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) (collection record).
- **Attribution asked:** CC BY credit; also "Contains modified Copernicus Sentinel data 2026".
- **Used for:** the radar background and as a check that trees still stand.

### Google Open Buildings 2.5D Temporal v1

- **Citation:** Google Research. *Open Buildings 2.5D Temporal Dataset*, v1, 2023-06-30 layer. <https://sites.research.google/gr/open-buildings/temporal/>. Report the page asks to cite: Sirko, W., Brempong, E. A., Marcos, J. T. C., Annkah, A., Korme, A., Hassen, M. A., Sapkota, K., Shekel, T., Diack, A., Nevo, S., Hickey, J. & Quinn, J. A. (2023). High-resolution building and road detection from Sentinel-2. arXiv:2310.11622.
- **Licence:** the user chooses [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) **or** [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
- **Attribution asked:** credit Google. The page also notes use of Copernicus Sentinel data (2016-2023).
- **Used for:** satellite building-height and presence features in the v1.1.0 multi-source LightGBM height fusion model (`pipeline/height_features.py`, `pipeline/height_fusion.py`; see [cv-height-model.md](cv-height-model.md)).

### GlobalBuildingAtlas LoD1

- **Citation:** Zhu, X. X., Chen, S., Zhang, F., Shi, Y. & Wang, Y. (2025). GlobalBuildingAtlas: an open global and complete dataset of building polygons, heights and LoD1 3D models. *Earth System Science Data* 17, 6647-6668. <https://doi.org/10.5194/essd-17-6647-2025>
- **Version:** accessed 2026-12-27 through the Source Cooperative mirror (`tge-labs/globalbuildingatlas-lod1`). The original data page (mediaTUM 1782307) blocked automated access: not verified.
- **Licence:** [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/) (footprints from OSM and Microsoft are ODbL) per the [repository](https://github.com/zhu-xlab/GlobalBuildingAtlas). Full text in `licenses/cc-by-nc-4.0.txt`.
- **Attribution asked:** cite the paper above, link the licence, and state changes.
- **Used for:** building-height and variance features in the v1.1.0 multi-source LightGBM height fusion model (`pipeline/height_features.py`, `pipeline/height_fusion.py`).
- **Restrictions.** CC BY-NC 4.0 limits use of the licensed material to non-commercial purposes. The effect on the combined ODbL database is unresolved.

### Overture Maps buildings

- **Citation:** Overture Maps Foundation. *Overture Maps* buildings theme. <https://docs.overturemaps.org/attribution/>
- **Version:** release `2026-12-16.0`, accessed 2026-12-27 from AWS Open Data (`s3://overturemaps-us-west-2`).
- **Licence:** [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/) (buildings theme).
- **Attribution asked:** credit Overture Maps Foundation, OpenStreetMap contributors and the providers listed at <https://docs.overturemaps.org/attribution/>.
- **Used for:** building semantic tags (`subtype`, `class`) and footprint-overlap features in the v1.1.0 multi-source LightGBM height fusion model (`pipeline/height_features.py`, `pipeline/height_fusion.py`).
- **Restrictions:** share-alike under ODbL 1.0.

### Copernicus DEM GLO-30

- **Citation:** European Space Agency / Airbus. *Copernicus DEM GLO-30* (TanDEM-X 2011-2015), via AWS Open Data. <https://registry.opendata.aws/copernicus-dem/>
- **Version:** 30 m COG tiles covering Singapore, accessed 2026-12-27.
- **Licence:** [Copernicus DEM licence](https://docs.sentinel-hub.com/api/latest/static/files/data/dem/resources/license/License-COPDEM-30.pdf): free to distribute and adapt.
- **Attribution asked:** for modified data, "produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved". The wording in the download record is shorter than this.
- **Used for:** surface-minus-ground (`GLO-30 − GEDTM30`) height features in `pipeline/height_features.py` and `pipeline/height_fusion.py`.
- **Restrictions:** retain the required notice above.

### KartaView street photos

- **Citation:** Grab and KartaView contributors. *KartaView* 360° street imagery. <https://kartaview.org/>, API `api.kartaview.org`.
- **Version:** photos harvested and viewed through 2026-12-28; each has its own capture date.
- **Licence:** [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/legalcode). The [terms](https://kartaview.org/terms) say Grab licenses "the street images made available on KartaView and 3D spatial data" under it.
- **Attribution asked:** "You are free to copy, distribute, transmit and adapt data on KartaView, as long as you comply with the applicable open source license and credit Grab and the KartaView contributors. We require that you use the credit "© Grab and KartaView Contributors"."
- **Used for:** extracting **89,075** zero-pitch tilt-shift facade crops covering **57,740** Singapore buildings (`pipeline/cv_harvest.py`), training and evaluating the street-level floor-counting CNN ensemble (`ConvNeXt-Tiny` + `ResNet-34`, `pipeline/cv_levels.py`), and precision-weighted height confirmation (`pipeline/cv_confirm.py`; **37,590** photo-confirmed buildings in Singapore, **3,555** in Boon Lay), plus manual height checks (`pipeline/checked_boonlay.json`). Combined with the LightGBM fusion model, default (`guess`) heights dropped from 64,800 (48.8%) to 977 (0.7%, thin roofs and bridges only; 0% of solid buildings across 132,740 total; 164 thin-roof guesses in Boon Lay out of 8,527 buildings). **No photos are shipped.**
- **Restrictions:** attribution and share-alike. The terms do not say whether a floor count or height derived from a photo counts as adapted material. Not verified.

### NParks street and park trees (Trees.sg via sgtreesdata)

- **Citation:** National Parks Board (NParks). *Trees.sg* managed tree inventory, mirrored by cheeaun as *sgtreesdata* [data set]. <https://github.com/cheeaun/sgtreesdata>
- **Version:** snapshot 2021-10-22 (repository archive timestamp), accessed 2026-12-27. **455,530** managed street and park trees included in the Singapore map (**38,868** in Boon Lay).
- **Reuse terms.** The mirror credits © Trees.sg / National Parks Board (NParks) but states no reuse licence. The Singapore Open Data Licence for the separate parks and nature ways datasets does not establish permission for this inventory. Verify the applicable terms with NParks or obtain written permission covering the records and derived crowns before redistribution.
- **Used for:** individual street and park tree positions, species-based crown radii, clear trunk height and total height (`pipeline/fetch_foliage.py`, `pipeline/build.py`). Covers managed street and park trees only; forests and private land are represented by the canopy height and land-cover layers.

## Fetched by the scripts but not in the released map

- **JAXA ALOS PALSAR-2 25 m mosaic (HV), 2021.** © JAXA, via <https://planetarycomputer.microsoft.com/dataset/alos-palsar-mosaic> (listed there as "proprietary"). [JAXA research data terms](https://earth.jaxa.jp/en/data/policy/) allow free use and distribution with credit, and ask for notice before commercial use. Whether these are the exact terms for the mosaic was not verified.
- **Hansen treecover2000.** Same citation and licence as Hansen above.
- **NParks Parks and Nature Reserves; Nature Ways.** National Parks Board, data.gov.sg datasets `d_77d7ec97be83d44f61b85454f844382f` and `d_af948e3f29cd12bc8b0caea19ae68286`, accessed 2026-12-27. Singapore Open Data Licence 1.0.

## Live data used while the app runs

### OneMap basemap tiles

- **Citation:** Singapore Land Authority. *OneMap* basemap tiles (Night style). <https://www.onemap.gov.sg/docs/maps/>
- **Terms:** [Terms of Use](https://www.onemap.gov.sg/legal/termsofuse.html). Clause 3(a) grants a "non-transferable, non-exclusive, royalty-free, revocable licence to access, view, download, print or otherwise use the SLA Data and the SLA Material for any usage". Clause 3(b) says that except as permitted there, you shall not "store, download, archive, print, distribute, publicly display, reproduce ..." the data, or remove or alter notices and logos.
- **Attribution asked:** "by using our base map services, you MUST include the OneMap logo and attribution": "OneMap © contributors | Singapore Land Authority". The app shows this.
- **Used for:** the street background. Tiles are loaded live; none are in the installer.
- **Restrictions:** the licence is revocable. The Terms of Use also say people building web applications with the API and data complete a registration and accept a Developer Agreement. That agreement was not read, and whether plain tile display needs it is not verified. The [Open Data Licence](https://www.onemap.gov.sg/legal/opendatalicence.html) and [API terms](https://www.onemap.gov.sg/legal/apitermsofservice.html) cover "datasets"; they do not say that basemap tiles are one.

### CelesTrak

- **Citation:** Kelso, T. S. *CelesTrak*, amateur satellite GP elements. <https://celestrak.org/>
- **Version:** live, cached for 6 hours.
- **Licence:** none stated. Not verified.
- **Attribution asked:** none stated; credit anyway.
- **Restrictions:** [usage policy](https://celestrak.org/usage-policy.php): download once per update (2 hours minimum between updates), and stop on errors.

### SatNOGS DB

- **Citation:** Libre Space Foundation. *SatNOGS DB*, transmitter records. <https://db.satnogs.org/>
- **Version:** live, cached for 24 hours.
- **Licence:** [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) ([about page](https://db.satnogs.org/about/)).
- **Attribution asked:** credit SatNOGS DB / Libre Space Foundation.
- **Restrictions:** share-alike if the data is redistributed. None is shipped.

### Ionosonde data: prop.kc2g.com and GIRO

- **Service:** Andrew, KC2G. *prop.kc2g.com* station data, `/api/stations.json`. <https://prop.kc2g.com/about/>. Live, cached for 30 minutes.
- **Upstream:** Reinisch, B. W. & Galkin, I. A. (2011). Global Ionospheric Radio Observatory (GIRO). *Earth, Planets and Space* 63, 377-381. <https://doi.org/10.5047/eps.2011.03.001>. Persistent citation: <http://spase.info/SMWG/Observatory/GIRO>.
- **Licence:** KC2G states no licence or API terms: **not verified**. GIRO's [Rules of the Road](https://giro.uml.edu/didbase/RulesOfTheRoad.html) release LGDC data under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/).
- **Attribution asked:** cite the paper and persistent identifier; credit KC2G.
- **Used for:** the nearest recent foF2 reading.
- **Restrictions:** non-commercial. GIRO's rules also say "Data obtained from the LGDC are to be shared only with users who have an up-to-date LGDC account." How this applies to data passed on by KC2G is not verified.

## Access services

These deliver the data; the licence of each data set still applies.

| Service | Used for | Terms |
|---|---|---|
| [Microsoft Planetary Computer](https://planetarycomputer.microsoft.com/) | Sentinel-1, Impact Observatory, PALSAR (anonymous signed links) | terms page could not be read: not verified |
| [Element 84 Earth Search](https://element84.com/earth-search/) | Sentinel-2 search | no terms page found: not verified |
| [AWS Open Data](https://registry.opendata.aws/) | Sentinel-2, canopy height, WorldCover, Copernicus DEM, Overture | each registry entry gives the data licence |

## Developer tests only

Nothing from these is shipped.

- **Esri World Imagery** (`tests/foliage_check.py`). Esri, Vantor, Earthstar Geographics and the GIS User Community. [Item page](https://www.arcgis.com/home/item.html?id=10df2279f9684e4a9f6a7f08febac2a9). Esri Master License Agreement. The item says "This layer is not intended to be used to export tiles for offline." The test downloads and caches tiles. Whether that is allowed was not verified.
- **Google Street View** (scripts used in development, removed). © Google. Google's [geo guidelines](https://about.google/brand-resource-center/products-and-services/geo-guidelines/) say "You may not screenshot Street View imagery", and also bar extracting information from it. The scripts that did this are therefore not in this repository.

## Licence of the bundled map

The installer carries a map built by combining and processing the sources above. The providers' conditions that reach it are these.

**OpenStreetMap (ODbL).** The building database merges OSM with other sources.

- Section 4.4: a derivative database that is used publicly must be under the ODbL or a compatible licence.
- Section 4.2: include the licence or its address, and keep notices.
- Section 4.6: offer recipients the derivative database itself, or a file of the changes or the method of making them, free of charge if online. Publishing the pipeline and shipping the data in readable form are ways to address this.
- Section 4.3: pictures and map views made from the data ("Produced Works") need a notice naming OSM and the ODbL.
- Section 4.5: an independent data set placed alongside (a "Collective Database") does not take on the ODbL. Separate rasters such as the satellite pictures may be of this kind.

**CC BY 4.0 layers** (terrain, canopy height, Singapore ecosystems map, WorldCover, land use, Hansen, Sentinel-1). Each needs credit, a licence link and a note that it was changed. The [OSM Foundation](https://osmfoundation.org/wiki/Licence/Licence_Compatibility) holds that CC BY licences have terms that make them incompatible with OpenStreetMap without an explicit waiver. That statement is about adding data to OpenStreetMap; whether it affects releasing a combined database under the ODbL is not verified.

**Google Open Buildings and Overture Maps.** Choosing the ODbL option for Google Open Buildings and using Overture Maps buildings under ODbL 1.0 matches the rest of the building database.

**GlobalBuildingAtlas LoD1 and the building database.** The height model uses LoD1 features to generate estimates for individual OSM buildings. The package includes those estimates in the building database. [CC BY-NC 4.0 §2(a)(1)](https://creativecommons.org/licenses/by-nc/4.0/legalcode.en) limits reuse of licensed material to non-commercial purposes. [ODbL §§4.4 and 4.8](https://opendatacommons.org/licenses/odbl/1-0/) require compatible terms for public use of a derivative database and prohibit added restrictions. A non-commercial restriction on the combined database would conflict with those obligations. Whether the estimates themselves carry that restriction remains unresolved. Before redistribution, document why the estimates can be distributed under the ODbL or obtain compatible permission from the rights holders. Attribution and a non-commercial label alone cannot resolve this conflict.

**Copernicus DEM GLO-30.** Free to distribute and adapt with the required WorldDEM-30 notice shown in the attribution block below.

**Singapore Open Data Licence (HDB and electoral data).** Distribution and adaptation are allowed with the notice and link. The licence limits sublicensing to what users need to use the application and gives downstream sublicensees no rights. How these conditions fit with ODbL redistribution for HDB-derived heights and footprints remains **uncertain**.

**Trees.sg / NParks.** The mirror provides attribution only. Permission to redistribute the inventory or derived crowns remains unverified.

**KartaView (CC BY-SA 4.0).** Credit "© Grab and KartaView Contributors". No photos are shipped. The Singapore map marks 37,590 buildings as confirmed, including manual checks. If photo-derived floor counts or heights count as adapted material, share-alike would apply to them. CC BY-SA is not the ODbL, and the OSM Foundation lists it as incompatible with OpenStreetMap. This is **uncertain**.

**Copernicus Sentinel.** Show "Contains modified Copernicus Sentinel data" with the years.

**Not in the map:** OneMap tiles, satellite orbit data, transmitter records and ionosonde readings are fetched by the user's own copy of the app.

**App display.** OpenStreetMap and OneMap are credited on the map. The other sources are credited under Map layers, and in the `NOTICE.txt` that is installed with the app.

## Attribution block

```text
Map data

© OpenStreetMap contributors. The OpenStreetMap data is available under the Open Database License (ODbL) 1.0:
https://opendatacommons.org/licenses/odbl/1-0/  https://www.openstreetmap.org/copyright

Contains information from HDB Property Information, HDB Existing Building (Housing & Development Board) and
Electoral Boundary 2025 (Elections Department), accessed on 27 December 2026 from data.gov.sg, which is made
available under the terms of the Singapore Open Data Licence version 1.0:
https://data.gov.sg/open-data-licence

Street and park trees: © Trees.sg / National Parks Board (NParks), snapshot 2021-10-22 via
https://github.com/cheeaun/sgtreesdata. The mirror states no reuse licence. Redistribution rights are unverified.

Terrain: GEDTM30 v1.1, OpenGeoHub (Ho & Hengl 2025), CC BY 4.0, modified.
Surface elevation (height model): produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence
and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved.
Canopy height: Meta and World Resources Institute, High Resolution Canopy Height Maps v1 (2024; source imagery
(c) 2016 Maxar) and v2 (2026; source imagery Vantor), accessed 27 December 2026, CC BY 4.0, modified.
Land cover: Gaw, Yee & Richards (2019), doi:10.3390/data4030116, CC BY 4.0, modified.
(c) ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover
consortium. CC BY 4.0, modified.
Land use 2023: Impact Observatory, Microsoft and Esri, CC BY 4.0, modified.
Forest change: Source: Hansen/UMD/Google/USGS/NASA (GFC-2025-v1.13), CC BY 4.0, modified.
Building heights: Google Open Buildings 2.5D Temporal v1, used under ODbL 1.0.
Building heights: GlobalBuildingAtlas LoD1 (Zhu, Chen, Zhang, Shi & Wang 2025, doi:10.5194/essd-17-6647-2025),
CC BY-NC 4.0 (non-commercial), modified.
Building attributes: Overture Maps Foundation (release 2026-12-16.0), ODbL 1.0, © OpenStreetMap contributors and
Overture Maps providers (https://docs.overturemaps.org/attribution/).
Street-level floor counts and height checks: © Grab and KartaView Contributors, CC BY-SA 4.0.
Contains modified Copernicus Sentinel data 2025-2026. Sentinel-1 RTC: Catalyst / Microsoft, CC BY 4.0.

CC BY 4.0: https://creativecommons.org/licenses/by/4.0/
CC BY-NC 4.0: https://creativecommons.org/licenses/by-nc/4.0/
CC BY-SA 4.0: https://creativecommons.org/licenses/by-sa/4.0/

Live services
Street map: OneMap (c) contributors | Singapore Land Authority
Satellite orbits: CelesTrak. Transmitters: SatNOGS DB, Libre Space Foundation, CC BY-SA 4.0.
Ionosonde data: prop.kc2g.com (KC2G), from GIRO (Reinisch & Galkin 2011), CC BY-NC-SA 4.0.
```
