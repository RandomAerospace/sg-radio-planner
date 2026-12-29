# Radio model references {#rf_references}

Every standard, paper and dataset behind the radio model and the data-link numbers, followed by the numbers that have no source.

**Status** is what the project's own notes say:

| Status | Meaning |
|---|---|
| read in source | marked **R** in `rf-sources.md`, or cited in `phy/sources.md` to the original document |
| secondary source | marked **S**, or called secondary in `phy/sources.md` |
| not verified | marked **NV** |
| not marked | named in a code comment or `WORKFLOW.md` with no mark |

**Check** is what was confirmed on 2026-12-28 for this list: **V** = title, edition and link confirmed on the web; **N** = the number used by the code was also compared with the document; **–** = not verified.

`engine.js`, `radio.js`, `phy.js`, `antenna.js` and `passes.js` are in `app/js`.

## ITU, ETSI and regulator documents

| Body, year | Title and version | Link | Used for (file, function) | Status | Check |
|---|---|---|---|---|---|
| ITU-R, 2025 | P.526-16, Propagation by diffraction (eq. 31 knife edge; eq. 57 Bullington, not used) | https://www.itu.int/rec/R-REC-P.526 | `engine.js` `J`, `evalPath`, `sweep` | read in source | V N |
| ITU-R, 2003 (superseded) | P.526-8, s. 4.5, three-edge Deygout form | https://www.itu.int/dms_pubrec/itu-r/rec/p/R-REC-P.526-8-200304-S!!PDF-E.pdf | `engine.js` `evalPath`, `sweep` | read in source | V N |
| ITU-R, 2025 | P.1411-13, short-range outdoor propagation, s. 4.3.1 | https://www.itu.int/rec/R-REC-P.1411 | `engine.js` `street1411` (path round buildings without ray tracing); `radio.js` `SIGMA` = 7 dB | read in source | V N |
| ITU-R, 2021 | P.833-10, Attenuation in vegetation | https://www.itu.int/rec/R-REC-P.833 | `engine.js` `foliage` (limit below 100 MHz) | read in source | V N |
| ITU-R, 2026 | P.372-18, Radio noise (Table 1, man-made noise) | https://www.itu.int/rec/R-REC-P.372 | `radio.js` `outside`, `noise` | read in source | V N |
| ITU-R, 2023 | P.2109-2, Building entry loss | https://www.itu.int/rec/R-REC-P.2109 | `engine.js` `entryLoss` (median, traditional building) | read in source | V N |
| ITU-R, 2025 | P.2040-4, Effects of building materials (concrete constants) | https://www.itu.int/rec/R-REC-P.2040 | `raytrace.py` wall material, `wedge_field` | not marked | V N |
| ITU-R, 2019 | F.1336-5, Reference antenna patterns (recommends 2.1 and 4.1) | https://www.itu.int/rec/R-REC-F.1336 | `antenna.js` `omniLoss`, `beamLoss`; `raytrace.py` `pattern_loss` | not marked | V N |
| ITU-R, 2019 (superseded by P.1407-8, 2021) | P.1407-7, Multipath parameters (mean delay, delay spread) | https://www.itu.int/dms_pubrec/itu-r/rec/p/R-REC-P.1407-7-201908-S!!PDF-E.pdf ; current: https://www.itu.int/rec/R-REC-P.1407 | `phy.js` `channel` | read in source | V |
| CCIR, 1970s | Report 252 sky-wave method (George and Bradley absorption form) | https://itu.int/dms_pub/itu-r/opb/rep/R-REP-P.252-2-1970-PDF-E.pdf (edition containing the formula not verified) | `radio.js` `skywave` | not marked | – |
| IARU Region 1 | Recommendation R.1, S-meter (S9 = -93 dBm above 30 MHz) | https://en.wikipedia.org/wiki/S_meter | `radio.js` `sMeter` | secondary source | V (page reachable; original not read) |
| ETSI, 2014 | EN 302 307-1 V1.4.1, DVB-S2 (Tables 5a, 9, 10, 12, 13; clauses 5.5, 5.6) | https://www.etsi.org/deliver/etsi_en/302300_302399/30230701/01.04.01_60/en_30230701v010401p.pdf | `phy.js` `MODCODS`, `modcod`, `R16`, `R32`, `symbolRate` | read in source | V N (all 28 rows of Table 13) |
| IEEE, 2016/2020 | 802.11 (paywalled; values taken from the works below) | https://standards.ieee.org/ieee/802.11/7028/ | `phy.js` rates, timing, frame sizes | secondary source | – |
| IMDA, 2025 | Amateur Radio Handbook, 5th ed., 21 November 2025 | https://www.imda.gov.sg/assets/6fa2854c-62de-4c2b-be80-fe4f25113ced.pdf | Operating rules (the app sets no power limit) | read in source | V N |
| Singapore, 2014 | Telecommunications (Exemption) Amendment No. 2 Notification 2014 (S 726) | https://www.imda.gov.sg/-/media/imda/files/industry-development/acts-and-regulations/telecomsens7262014.pdf | Licence-free walkie-talkie note | read in source; current consolidated text not verified | V |

## Papers, books and technical reports

| Authors, year | Title | DOI or link | Used for (file, function) | Status | Check |
|---|---|---|---|---|---|
| Y. S. Meng, Y. H. Lee, B. C. Ng, 2009 | Empirical near ground path loss modeling in a forest at VHF and UHF bands. IEEE Trans. Antennas Propag. 57(5), 1461-1468 (LITU-R) | https://doi.org/10.1109/TAP.2009.2016703 ; author copy: http://web.archive.org/web/20240506225212/https://www3.ntu.edu.sg/home/eyhlee/Prof%20Lee/2009%20TAP-proofread.pdf | `engine.js` `foliage`, `crownLoss` (cap) | read in source | V N |
| Y. S. Meng, Y. H. Lee, B. C. Ng, 2009 | Study of propagation loss prediction in forest environment. Prog. Electromagn. Res. B 17, 117-133 (quotes the early ITU-R and Weissberger laws) | https://doi.org/10.2528/PIERB09071901 | `engine.js` `foliage` (0.2 f^0.3 d^0.6) | read in source (of a paper quoting CCIR) | V N |
| Y. S. Meng, Y. H. Lee, B. C. Ng, 2010 | Path loss modeling for near-ground VHF radio-wave propagation through forests with tree-canopy reflection effect. Prog. Electromagn. Res. M 12, 131-141 | https://doi.org/10.2528/PIERM10040905 | Background check of foliage laws | read in source | V |
| M. A. Weissberger, 1982 | An initial critical summary of models for predicting the attenuation of radio waves by trees (ECAC-TR-81-101, report number not verified) | https://doi.org/10.21236/ADA118343 ; summary: https://en.wikipedia.org/wiki/Weissberger%27s_model | Comparison only | secondary source | V |
| J. Goldhirsh, W. J. Vogel, 1998 | Handbook of propagation effects for vehicular and personal mobile satellite systems (Johns Hopkins APL A2A-98-U-0-021): 1.3 dB/m at UHF (Table 2-1), frequency scaling with b = 1.5 (UHF to 20 GHz) | https://courses.ece.ubc.ca/571s/MobSatSysHandbook.pdf | `engine.js` `crownLoss`; `passes.js` `view` | not marked | V N |
| J. Deygout, 1966 | Multiple knife-edge diffraction of microwaves. IEEE Trans. Antennas Propag. 14(4), 480-489 | https://doi.org/10.1109/TAP.1966.1138719 | `engine.js` `evalPath` (construction, via P.526-8) | not marked | V |
| R. J. Luebbers, 1984 | Finite conductivity uniform GTD versus knife edge diffraction in prediction of propagation path loss. IEEE Trans. Antennas Propag. 32(1), 70-76 | https://doi.org/10.1109/TAP.1984.1143189 | `raytrace.py` `wedge_field` | not marked | V (formula not compared) |
| J. Hoydis and others, 2023 | Sionna RT: differentiable ray tracing for radio propagation modeling. IEEE Globecom Workshops | https://doi.org/10.1109/GCWkshps58843.2023.10465179 | `raytrace.py` (the ray tracer) | not marked | V |
| M. K. Simon, M.-S. Alouini, 2005 | Digital communication over fading channels, 2nd ed. | https://doi.org/10.1002/0471715220 | `phy.js` `ber` (fading average) | not marked | V |
| K. Cho, D. Yoon, 2002 | On the general BER expression of one- and two-dimensional amplitude modulations. IEEE Trans. Commun. 50(7), 1074-1080 (read through MathWorks) | https://doi.org/10.1109/TCOMM.2002.800818 | `phy.js` `qam`, `ber` | secondary source | V |
| MathWorks | BER expressions for AWGN and fading; AWGN channel SNR relations | https://www.mathworks.com/help/comm/ug/analytical-expressions-used-in-berawgn-function-and-bit-error-rate-analysis-app.html ; https://www.mathworks.com/help/comm/ug/analytical-expressions-used-in-berfading-function-and-bit-error-rate-analysis-app.html ; https://www.mathworks.com/help/comm/ug/awgn-channel.html | `phy.js` `ber`, `esn0`, `ebn0` | read in source | – (site refuses automated requests) |
| D. A. Guimarães, 2018 | Two-radii 8APSK and two-radii 16APSK modulations as alternatives to 8PSK and 16QAM. J. Commun. Inf. Syst. 33 (union bound, eq. 4) | https://jcis.sbrt.org.br/jcis/article/download/574/429/2245 | `phy.js` `rings` (a simpler nearest-neighbour form is used) | read in source | V |
| D. Halperin, W. Hu, A. Sheth, D. Wetherall, 2010 | Predictable 802.11 packet delivery from wireless channel measurements. ACM SIGCOMM | https://doi.org/10.1145/1851182.1851203 | `phy.js` `ofdmSnr` (effective SNR) | not marked | V (equations not compared) |
| R. Patidar, S. Roy, T. R. Henderson, 2017 | Technical report on validation of error models for 802.11n, University of Washington (rate table) | https://wp.ece.uw.edu/wp-content/uploads/sites/36/2017/05/Technical-report-on-validation-of-error-models-for-802.11n.pdf | `phy.js` `MCS` | secondary source | V |
| ns-3 project | `error-rate-tables.cc` (SNR against packet error rate), with `wifi-design.rst` for the method | https://gitlab.com/nsnam/ns-3-dev/-/blob/master/src/wifi/model/reference/error-rate-tables.cc | `phy.js` `wifiPer`, `mcsSnr` | read in source | V (values not compared; link follows the moving `master` branch) |
| ns-3 project | `wifi-standard-constants.h`, `wifi-mac.cc`, `ofdm-phy.cc`, `ht-phy.cc`, `wifi-mac-header.cc`, `llc-snap-header.h`, `nist-error-rate-model.cc` | https://gitlab.com/nsnam/ns-3-dev | `phy.js` `wifiGoodput`, `per` | secondary source | – |
| Mango Communications (WARP project) | 802.11 receiver characterisation (minimum sensitivity, quoting 802.11-2016) | https://warpproject.org/trac/wiki/802.11/Benchmarks/Rx_Char | Sensitivity cross-check | secondary source | V N |
| MathWorks | 802.11ac receiver minimum input sensitivity test (quoting 802.11-2020 Table 21-25) | https://www.mathworks.com/help/wlan/ug/802-11ac-receiver-minimum-input-sensitivity-test.html | Sensitivity cross-check | secondary source | – |
| E. Kocan, B. Domazetovic, M. Pejanovic-Djurisic | Range extension in IEEE 802.11ah systems through relaying (arXiv 1812.06731) | https://arxiv.org/abs/1812.06731 | 802.11ah figures; not used by the code | secondary source | V |
| S. Ullah and others, 2008 | Throughput limits of IEEE 802.11 and IEEE 802.15.3 (arXiv 0911.1504) | https://doi.org/10.1109/WiCom.2008.731 ; https://arxiv.org/abs/0911.1504 | `phy.js` `wifiGoodput` (timing, delay formula) | secondary source | V |
| J. Jun, P. Peddabachagari, M. Sichitiu, 2003 | Theoretical maximum throughput of IEEE 802.11 and its applications. IEEE NCA | https://doi.org/10.1109/NCA.2003.1201163 | Original of the throughput formula | not verified (not retrieved) | V (record only) |
| IETF, 1980 and 1981 | RFC 768 (UDP), RFC 791 (IPv4) | https://www.rfc-editor.org/rfc/rfc768 ; https://www.rfc-editor.org/rfc/rfc791 | Header sizes | read in source | – |
| C. Tepedelenlioglu, A. Abdi, G. B. Giannakis, M. Kaveh, 2001 | Performance analysis of moment-based estimators for the K parameter of the Rice fading distribution. IEEE ICASSP | https://doi.org/10.1109/ICASSP.2001.940514 | K-factor background; `phy.js` `channel` uses strongest path over the rest | read in source | V |
| R. van Nee, 1997 | OFDM for high speed wireless networks, IEEE P802.11-97/123 | https://www.ieee802.org/11/Documents/DocumentArchives/1997_docs/71232.pdf | `phy.js` `echoes` (guard time) | read in source | V |
| S. Loyka | ELG4179 lecture 5, frequency-selective and time-varying channels | https://www.site.uottawa.ca/~sloyka/elg4179/Lec_5_ELG4179.pdf | `phy.js` `channel` (1/(5 S)), `echoes` (10 % rule) | secondary source | V |
| US patent 7627056 | Source of the 90 % coherence bandwidth rule 1/(50 S) | https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/7627056 | Not used by the code | secondary source (weak) | V (link only) |
| Wikipedia | Coherence time; Guard interval | https://en.wikipedia.org/wiki/Coherence_time_(communications_systems) ; https://en.wikipedia.org/wiki/Guard_interval | `phy.js` `motion` (0.423 / shift), `GUARD` | secondary source | V |
| Remcom | Wireless InSite communication systems analysis (vendor pages, feature comparison only) | https://www.remcom.com/wireless-insite-em-propagation-software/communication-systems-analysis | None | secondary source | V |

## Equipment and local figures

| Source | What | Link | Used for | Status | Check |
|---|---|---|---|---|---|
| RigPix | Yaesu FT-65, FT-60, FT-7900 data | https://www.rigpix.com/yaesu/ft65r.htm ; https://www.rigpix.com/yaesu/ft60r.htm ; https://www.rigpix.com/yaesu/ft7900r.htm | `radio.js` `PRESETS` sensitivity | secondary source | V (links) |
| Icom America | IC-2730A | https://www.icomamerica.com/lineup/products/IC-2730A/ | `radio.js` `PRESETS` sensitivity | secondary source | V (link) |
| SoftWright | Building and body losses, 4th annual TAP seminar | https://www.softwright.com/faq/engineering/Building%20and%20Body%20Losses%20Measured%20at%204th%20Annual%20TAP%20Seminar.html | Background for handheld gain | secondary source | V (link) |
| SARTS | Repeaters; bands and power summary | https://www.sarts.org.sg/ ; https://www.sarts.org.sg/frequency-bands-power-and-classes-of-emission/ | Reference only | repeaters read in source, operating status not verified; power summary secondary | V (links) |

## Datasets and live feeds

`WORKFLOW.md` lists these without R/S marks. For full citations, licences and redistribution notes see [data-sources.md](data-sources.md). Redistribution questions remain open for GlobalBuildingAtlas LoD1 features in the ODbL database and the mirrored NParks tree inventory.

| Provider, year | Dataset and version | DOI or link | Used by | Status | Check |
|---|---|---|---|---|---|
| OpenStreetMap contributors | Buildings, land use, trees, via Overpass API (ODbL 1.0) | https://www.openstreetmap.org/copyright | `pipeline/fetch_vector.py`, `height_features.py`, `build.py` | not marked | V |
| HDB via data.gov.sg | Property information `d_17f5382f26140b1fdae0ba2ef6239d2f`; existing buildings `d_16b157c52ed637edd6ba1232e026258d` | https://data.gov.sg/datasets/d_16b157c52ed637edd6ba1232e026258d/view | `pipeline/fetch_vector.py`, `build.py` | not marked | V |
| Elections Department via data.gov.sg, 2025 | Electoral boundary 2025 `d_7ddf956dfc1c59080bf95bba1c58a5d2` | https://data.gov.sg | `pipeline/fetch_vector.py` | not marked | – |
| Google, 2023 layer | Open Buildings 2.5D Temporal v1 (CC BY 4.0 or ODbL 1.0; used under ODbL 1.0) | https://sites.research.google/gr/open-buildings/temporal/ | `pipeline/fetch_heights.py`, `height_features.py`, `height_fusion.py`, `build.py` | not marked | V |
| Ho and others, 2025 | GEDTM30, bare ground, file version v20250611 (CC BY 4.0) | https://doi.org/10.7717/peerj.19673 | `pipeline/fetch_raster.py` `fetch_gedtm`, `height_features.py` | not marked | V |
| Meta / WRI, 2024 | Canopy height version 1 (Tolan and others, Remote Sens. Environ. 300, 113888) | https://doi.org/10.1016/j.rse.2023.113888 | `pipeline/fetch_raster.py` `fetch_canopy` | not marked | V |
| Meta / WRI | Canopy height version 2 (DINOv3) | https://registry.opendata.aws/dataforgood-fb-forestsv2/ | `pipeline/fetch_foliage.py` `fetch_chm2` | not marked | V (registry page only) |
| Gaw, Yee, Richards, 2019 | A high-resolution map of Singapore's terrestrial ecosystems. Data 4(3), 116 | https://doi.org/10.3390/data4030116 ; https://figshare.com/articles/8267510 | `pipeline/fetch_foliage.py` | not marked | V |
| ESA, 2021 | WorldCover 10 m, v200 | https://doi.org/10.5281/zenodo.7254221 (not verified) | `pipeline/fetch_raster.py` | not marked | – |
| Impact Observatory, 2023 | 10 m annual land cover, `io-lulc-annual-v02` (method: Karra and others, IGARSS 2021) | https://doi.org/10.1109/IGARSS47720.2021.9553499 | `pipeline/fetch_foliage.py` | not marked | V (method paper) |
| Hansen and others, 2013; release GFC-2025-v1.13 | Global forest change | https://doi.org/10.1126/science.1244693 ; https://storage.googleapis.com/earthenginepartners-hansen/GFC-2025-v1.13/download.html | `pipeline/fetch_foliage.py` | not marked | V |
| Copernicus / ESA | Sentinel-2 L2A and Sentinel-1 RTC; Copernicus DEM GLO-30 elevation (used in v1.1.0 height fusion) | https://earth-search.aws.element84.com/v1 ; https://planetarycomputer.microsoft.com/ ; https://registry.opendata.aws/copernicus-dem/ | `pipeline/fetch_raster.py`, `height_features.py`, `height_fusion.py` | not marked | V (GLO-30 notice) |
| NParks Trees.sg via cheeaun (`sgtreesdata`) | Managed street and park trees (455,530 in Singapore, 38,868 in Boon Lay; snapshot 2021-10-22), included in v1.1.0 map (© Trees.sg / NParks, mirror states no reuse licence, redistribution unverified) | https://github.com/cheeaun/sgtreesdata | `pipeline/fetch_foliage.py`, `build.py` | not marked | – |
| GlobalBuildingAtlas (TUM), 2025 | LoD1 buildings (Zhu et al., 2025, **CC BY-NC 4.0 — non-commercial**), used in v1.1.0 height fusion | https://doi.org/10.5194/essd-17-6647-2025 | `pipeline/fetch_heights.py`, `height_features.py`, `height_fusion.py` | not marked | V |
| Overture Maps | Buildings release 2026-12-16.0 (ODbL 1.0), semantic tags and attributes used in v1.1.0 height fusion | https://overturemaps.org/ | `pipeline/fetch_heights.py`, `height_features.py`, `height_fusion.py` | not marked | V |
| KartaView | Street photos (CC BY-SA 4.0): 89,075 tilt-shift facade crops across 57,740 buildings for CV floor counting and precision-weighted height confirmation (37,590 photo-confirmed in Singapore; no photos shipped) | https://kartaview.org | `pipeline/cv_harvest.py`, `cv_levels.py`, `cv_confirm.py`, `verify_heights.py`, `check_patch.py` | not marked | V |
| Singapore Land Authority | OneMap map tiles | https://www.onemap.gov.sg/ | `app/js/main.js` | not marked | – |
| CelesTrak | Amateur satellite orbital elements | https://celestrak.org/ | `server.py`, `passes.js` `predict` | not marked | V |
| SatNOGS DB | Amateur transmitter list | https://db.satnogs.org/ | `server.py`, `passes.js` | not marked | V |
| KC2G | Ionosonde foF2 readings | https://prop.kc2g.com/ | `server.py`, `radio.js` `skywave` | not marked | V |

## Numbers with no source (assumptions)

These are choices made in the code. No document listed above gives them.

### Radios and antennas (`radio.js`)

| Number | Where |
|---|---|
| Handheld stock antenna gain -6, -3, -1 dBi (2 m, 70 cm, 23 cm) including body; long whip -2, 0, 1; small Yagi 6, 9, 12 | `PRESETS` |
| All other preset gains, powers, feeder losses, antenna heights; sensitivity of 0.18 or 0.2 uV applied to every preset of a kind | `PRESETS` (the code comment calls them "typical values") |
| Noise bandwidths 2.4, 15, 9, 812 and 18 000 kHz; noise figures 5, 6 and 12 dB; SNR needed for SSB 6, LoRa -9, analogue video 10, digital video 5 dB | `MODES` |
| 7 dB signal-to-noise at 12 dB SINAD, used to turn a sensitivity into a noise figure and as the FM threshold | `noise`, `needed` |
| Interference allowance 12 dB above 2.3 GHz and 6 dB above 5 GHz | `outside` |
| All grade cut-offs: voice +12, +6, 0, -5 dB; control, video, DVB-S2 and Wi-Fi sets | `MODES`, `VOICE` |
| SINAD curve behind the Listen button | `sinad` |
| S9 = -73 dBm below 30 MHz (common convention, not in the project's sources) | `sMeter` |
| HF: sunspot number 100, reflection height 300 km, gyro frequency 1 MHz, 3 dB fixed loss, noon at 13:00, use up to 0.95 foF2; HF antenna gains | `skywave`, `PRESETS` |

### Propagation (`engine.js`, `antenna.js`, `raytrace.py`, `pipeline`)

| Number | Where |
|---|---|
| Ground permittivity 15 and conductivity 0.005 S/m, and the minimum-height formula they feed | `minHeight` |
| 4/3 earth radius (usual convention) | `RE` |
| Below 50 MHz buildings cast no shadow | `evalPath`, `sweep` |
| Taking the smallest of the foliage laws; the 0.04 dB/m and frequency exponent 0.74 fitted from two P.833 points | `foliage` |
| Scaling crown loss below 870 MHz (outside the measured range); 3 dB of leaves still workable | `crownLoss`, `WORKABLE` in `passes.js` |
| P.1411 used at all frequencies, outside its 300-3000 MHz range; distance floor 20 m | `street1411` |
| P.372 noise formula used above its 250 MHz limit | `outside` |
| Antenna pattern shapes used outside F.1336's frequency ranges | `antenna.js` |
| 8 reflections below 1 GHz, 4 above; wall thickness 0.25 m; non-reflecting ground; concrete constants below 1 GHz | `raytrace.py` |
| Building heights: HDB storeys (2.8 m per floor + 2.0 m), OSM storeys by use (+ 1.0 m roof allowance), and defaults by use (v1.1.0 uses LightGBM multi-source fusion plus `ConvNeXt-Tiny`/`ResNet-34` CV confirmation for unmapped solid buildings, leaving 977 thin roofs/bridges = 0.7% on defaults; 0% of solid buildings; see [cv-height-model.md](cv-height-model.md)); tree crown 0.3 h and bare trunk 0.35 h | `pipeline/build.py`, `height_features.py`, `height_fusion.py`, `cv_levels.py`, `cv_confirm.py`, `WORKFLOW.md` |

### Data links (`phy.js`, `radio.js`)

| Number | Where |
|---|---|
| 1 dB receiver loss (about 5 dB suits the GNU Radio Wi-Fi receiver) | `PHY.spare` |
| DVB-S2 error rate falls tenfold every 0.07 dB; link counts as on below a frame error rate of 1e-4 | `LDPC_CLIFF`, `deliver` |
| Wi-Fi: 32 packets per burst, 32-byte block acknowledgement, 5484 us longest frame, acknowledgement at 24 Mbit/s | `wifiGoodput` |
| Echoes weaker than 20 dB below the strongest are ignored when judging the guard time | `channel`, `echoes` |
| Ring constellations: nearest neighbours only, within 1.45 times the minimum distance; rate 3/4 ring ratio by default | `rings`, `shape` |
| Default link: 2 MHz bandwidth, 0.2 roll-off | `PHY` |

## Known gaps between the sources and the code

- `entryLoss` takes the elevation angle of the straight line between the stations. For signals that arrive over a roof or by a reflection the true angle differs. Below 80 MHz, outside the range of P.2109, the 80 MHz value is used.
- `evalPath` adds the two side edges only when the main edge's v is above 0; the P.526-8 rule quoted in `rf-sources.md` uses v above -0.78.
- `WORKFLOW.md` gives foliage as the smaller of two laws; `foliage` has a third limit below 100 MHz.
