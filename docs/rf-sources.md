# RF sources for the Singapore VHF/UHF coverage planner

Checked 2026-12-27. Marks: **R** = read in the source document; **S** = secondary source or search summary; **C** = computed here from the formula (not a measurement); **NV** = not verified.
Units: f in MHz and d in m unless stated.

## 1. Forest / foliage

| Item | Formula / value | Validity | Source | Mark |
|---|---|---|---|---|
| LITU-R (Meng, Lee, Ng 2009) | L = 0.48 f^0.43 d^0.13 dB, added to plane-earth loss | Fitted at **240 MHz only**; checked against 200 (simulation) and 300 MHz (Virginia data); VHF; depth up to 5 km; near ground, trunk level. Authors: at 500 MHz good only to <1200 m; above that it underestimates | [IEEE TAP 57(5) 1461-1468, author copy (Wayback)](http://web.archive.org/web/20240506225212/https://www3.ntu.edu.sg/home/eyhlee/Prof%20Lee/2009%20TAP-proofread.pdf) | R |
| Measurement set-up | 240 and 700 MHz, CW; Singapore palm plantation (trees 5.6 m, 7 m spacing); depth >1000 m; both antennas 2.15 m, vertical, 2.4 dBi | | same | R |
| LITU-R fit error | RMS 4.29 dB (240 MHz). FITU-R + plane earth: 5.89 dB (240), 3.07 dB (700) | | same | R |
| Plane earth (as used) | L = 40 log d - 20 log ht - 20 log hr | d >> ht, hr | standard (equation garbled in text extraction) | S |
| Early ITU-R | A = 0.2 f^0.3 d^0.6 | d < 400 m; "200 MHz-95 GHz" | [Meng review, PIER B 17](https://www.jpier.org/ac_api/download.php?id=09071901) | R (paper quoting CCIR) |
| Weissberger | f in **GHz**: 0.45 f^0.284 d (d<=14 m); 1.33 f^0.284 d^0.588 (14<d<=400 m) | 230 MHz-95 GHz; temperate dry in-leaf trees | [Wikipedia](https://en.wikipedia.org/wiki/Weissberger%27s_model); original DTIC report returned 403 | S |
| P.833-10 woodland, one terminal inside | Aev = Am(1 - exp(-d*g/Am)) | 30 MHz-30 GHz | [P.833-10](https://www.itu.int/dms_pubrec/itu-r/rec/p/R-REC-P.833-10-202109-I!!PDF-E.pdf) | R |
| P.833 constants (mixed forest, St Petersburg, 16 m trees) | 105.9 MHz: g=0.04 dB/m, Am=9.4 dB; 466.475 MHz: g=0.12, Am=18.0 dB | temperate, not tropical | same | R |

### Test values

| Case | Value (excess loss) | Mark |
|---|---|---|
| LITU-R 145 MHz, 100 / 500 / 1000 m | 7.4 / 9.2 / 10.0 dB | C |
| LITU-R 240 MHz, 100 / 1000 m | 9.2 / 12.4 dB (plus plane earth at 2.15 m antennas, 1000 m: 119.1 dB total) | C |
| LITU-R 435 MHz, 100 / 500 m | 11.9 / 14.7 dB | C |
| Early ITU-R 145 MHz, 100 m; 435 MHz, 100 m | 14.1; 19.6 dB | C |
| P.833 105.9 MHz, 100 / 500 m | 3.3 / 8.3 dB | C from R constants |
| P.833 466 MHz, 100 / 500 m | 8.8 / 17.4 dB | C from R constants |
| Measured, Singapore plantation 240 MHz, ~1000 m | Weissberger and early ITU-R (+plane earth) overestimate by **up to 40 dB** | R |

No tabulated measured tropical-jungle loss points at 100-500 MHz were obtained: the TAP paper gives them only as plots (Figs. 4, 6). A [2010 follow-up](https://www.jpier.org/ac_api/download.php?id=10040905) (rainforest + palm, 40-630 MHz, 31-114 m; R) also plots only; model-to-measurement std. dev. 1.4-3.3 dB, and it found ITU-R best for rainforest, COST235 best for dense palm.

## 2. ITU-R P.1411-13 s.4.3.1 (low terminals, site-general)

[P.1411-13](https://www.itu.int/dms_pubrec/itu-r/rec/p/R-REC-P.1411-13-202509-I!!PDF-E.pdf), all **R**.

| Item | Formula |
|---|---|
| NLoS median | L = 9.5 + 45 log f + 40 log(d/1000) + Lurban; suburban 0, urban 6.8, dense urban/high-rise 2.3 dB |
| LoS median | 32.45 + 20 log f + 20 log(d/1000) |
| Location variability | sigma = 7 dB (both) |
| Validity | **300-3000 MHz**, antenna heights 1.9-3.0 m, d up to 3000 m. 2 m band is outside the range |

## 3. Diffraction

| Item | Formula | Source | Mark |
|---|---|---|---|
| Knife edge | J(v) = 6.9 + 20 log(sqrt((v-0.1)^2+1) + v - 0.1), v > -0.78 (else 0) | [P.526-16 eq.31](https://www.itu.int/dms_pubrec/itu-r/rec/p/R-REC-P.526-16-202511-I!!PDF-E.pdf) | R |
| 3-edge Deygout-type | L = J(vp) + T [J(vt) + J(vr) + C] if vp > -0.78 else 0; T = 1 - exp(-J(vp)/6); C = 10.0 + 0.04 D (D = total path, **km**) | [P.526-8 s.4.5](https://www.itu.int/dms_pubrec/itu-r/rec/p/R-REC-P.526-8-200304-S!!PDF-E.pdf) (**superseded**) | R |
| Current general method (Bullington) | L = Luc + [1 - exp(-Luc/6)] (10 + 0.02 d), d in km | P.526-16 eq.57 | R |

## 4. Man-made noise, P.372-18 Table 1

Fam = c - d log f (dB above kT0B). [P.372-18](https://www.itu.int/dms_pubrec/itu-r/rec/p/R-REC-P.372-18-202609-I!!PDF-E.pdf), **R**.

| Environment | c | d | Fam at 145 MHz (C) |
|---|---|---|---|
| City | 76.8 | 27.7 | 16.9 dB |
| Residential | 72.5 | 27.7 | 12.6 dB |
| Rural | 67.2 | 27.7 | 7.3 dB |
| Quiet rural | 53.6 | 28.6 | |

**Validity 0.3-250 MHz** (curves A-C). 70 cm is outside it: do not extrapolate without flagging.

## 5. Building entry loss, P.2109-2 (traditional)

[P.2109-2](https://www.itu.int/dms_pubrec/itu-r/rec/p/R-REC-P.2109-2-202308-I!!PDF-E.pdf), **R**. f in **GHz**, log base 10. Range 80 MHz-100 GHz.

- Horizontal-path term: Lh = 12.64 + 3.72 log f + 0.96 (log f)^2; elevation term Le = 0.212 |theta_deg|.
- Loss not exceeded with probability P: 10 log(10^(0.1A) + 10^(0.1B) + 10^(-0.3)), A = F^-1(P) s1 + Lh + Le, B = F^-1(P) s2 + m2, m2 = 9.1 - 3.0 log f, s1 = 9.6 + 2.0 log f, s2 = 4.5 - 2.0 log f.
- **Lh alone is not the median of the total.** At P=0.5: 145 MHz Lh=10.2, total about 14.1 dB; 435 MHz Lh=11.4, total about 13.9 dB (C). The app uses the total since version 1.0.1.

## 6. Singapore regulation

[IMDA Amateur Radio Handbook, 5th ed., 21 Nov 2025](https://www.imda.gov.sg/assets/6fa2854c-62de-4c2b-be80-fe4f25113ced.pdf) (**R**); power column cross-checked with [SARTS summary](https://www.sarts.org.sg/frequency-bands-power-and-classes-of-emission/) (**S**) because text extraction loses the table alignment.

| Item | Value | Mark |
|---|---|---|
| 2 m | 144-146 MHz, 25 W PEP | band R; power R+S |
| 70 cm | 430-440 MHz, 10 W ERP (ERP relative to half-wave dipole) | band R; power R+S |
| Restricted Class | VHF/UHF only; max 10 W ERP (so 2 m is also capped at 10 W ERP) | R |
| General Class | all amateur bands per Appendix 1 | R |
| Portable/mobile (/P, /M) | portable station max 10 W ERP | R |
| Antennas | approval of **all relevant authorities** before erecting any mast or antenna (4.6.1f); IMDA approval before changing location/equipment/antenna (4.6.1e); premises owner approval if required (4.13.1e) | R |
| HDB rooftops | Handbook does not mention HDB. Inference: HDB/Town Council permission needed; process **NV** | NV |
| Licence-free walkie-talkie | 446.00-446.10 MHz, 500 mW ERP (also listed: 446.325-446.475 and 477.00-477.25 MHz multi-channel, 500 mW ERP) | R in [2014 exemption amendment](https://www.imda.gov.sg/-/media/imda/files/industry-development/acts-and-regulations/telecomsens7262014.pdf); current consolidated text **NV** (sso.agc.gov.sg 403). Licence status of the multi-channel entries vs the separate Localised Private Network licence: check |

### SARTS repeaters ([sarts.org.sg](https://www.sarts.org.sg/), R; operating status NV, page may be old)

| Call | TX (listen) | RX (transmit) | Tone | Location |
|---|---|---|---|---|
| 9V1RS VHF "West" | 145.625 | 145.025 | 156.7 Hz | member's home, locator OJ11vh |
| 9V1RMP UHF "East" | 438.425 | 433.425 (S) | 156.7 Hz (S) | member's home, locator OJ11wh (RepeaterBook: Marine Parade, S) |

A third listing (9V1RSE, 145.675, Bedok Reservoir) appears on RepeaterBook as off-air (S).

## 7. Equipment and reception

| Radio | 12 dB SINAD | TX power | Source | Mark |
|---|---|---|---|---|
| FT-65 | 0.2 uV (2 m, 70 cm) | 5 W | [RigPix](https://www.rigpix.com/yaesu/ft65r.htm) | S |
| FT-60 | 0.16 uV (140-150), 0.2 uV (420-470) | 5 W | [RigPix](https://www.rigpix.com/yaesu/ft60r.htm) | S |
| FT-7900 | 0.2 uV | 50 W 2 m / 45 W 70 cm | [RigPix](https://www.rigpix.com/yaesu/ft7900r.htm) | S |
| IC-2730 | 0.18 uV | 50 W both (some versions lower) | [Icom](https://www.icomamerica.com/lineup/products/IC-2730A/) | S |

0.2 uV into 50 ohm = -121 dBm; 0.16 uV = -122.9 dBm; 0.18 uV = -121.9 dBm (C).

| Item | Value | Mark |
|---|---|---|
| S9 above 30 MHz | -93 dBm (5 uV/50 ohm), 6 dB per S-unit (IARU R1 Rec. R.1) | S ([Wikipedia](https://en.wikipedia.org/wiki/S_meter)) |
| HT rubber-duck gain | **No measured source found.** Vendor claims of 2.15 dBi are for long aftermarket whips. Any stock-duck value (e.g. -3 to -6 dBi at 2 m, -2 to 0 dBi at 70 cm) is an unsourced engineering assumption; make it configurable | NV |
| Body / posture loss | Informal field test, spread between best and worst orientation (not absolute body loss): at waist 146 MHz 5-12 dB, 446 MHz 20-27 dB; at mouth 45 deg typical ~17-18 dB | S ([SoftWright](https://www.softwright.com/faq/engineering/Building%20and%20Body%20Losses%20Measured%20at%204th%20Annual%20TAP%20Seminar.html)) |
