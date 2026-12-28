# PHY sources

## 1. DVB-S2
Source for all of section 1: ETSI EN 302 307-1 V1.4.1 (2014-11), https://www.etsi.org/deliver/etsi_en/302300_302399/30230701/01.04.01_60/en_30230701v010401p.pdf (local copy: downloads/dvbs2/en302307-1.pdf)
- Es/N0 at QEF PER 1e-7, AWGN, 64800 FECFRAME, 28 MODCODs: clause 6, Table 13. Conditions: computer simulation, 50 LDPC fixed-point iterations, perfect carrier/sync recovery, no phase noise. PER counts 188-byte TS packets after FEC. These are IDEAL: real receivers need more (see section 6 / implementation margin).
- Efficiency in Table 13 is per unit symbol rate, normal frame, no pilots. It equals (Kbch-80)/(90(S+1)) (Kbch from Table 5a; the 80-bit term is the BBHEADER; identity checked for all 28 rows).
- Eb/N0 = Es/N0 - 10log10(eta_tot): clause 6, note under Table 13.
- MODCOD numbers 1..28 (QPSK 1/4 .. 32APSK 9/10, 0 = dummy PLFRAME): clause 5.5.2.2, Table 12.
- Roll-off alpha = 0.35, 0.25, 0.20 (square-root raised cosine): clause 5.6; spectrum mask Annex A.
- Occupied bandwidth: filter response is zero above fN(1+alpha), fN = Rs/2 (clause 5.6), so RF occupied bandwidth = Rs(1+alpha) (derived). C/N in the standard uses noise bandwidth = Rs (definitions clause 3).
- Short FECFRAME (16200): "additional degradation of 0,2 dB to 0,3 dB" (clause 6). No 9/10. Real LDPC rates differ from the label: 1/4->1/5, 1/2->4/9, 3/4->11/15, 4/5->7/9, 5/6->37/45; BCH t=12 (clause 5.3, Table 5b).
- PLHEADER = 1 slot = 90 symbols, pi/2 BPSK (clause 5.5.2). Pilot block = 36 symbols every 16 slots, optional (clause 5.5.3). PLFRAMING efficiency = 90S/[90(S+1)+36 int((S-1)/16)] (clause 5.5, under Table 11).
- tables.json "eff_pilots_derived" and "eff_short_derived" are calculated here from the above, not printed in the standard.

## 6. GNU Radio software: Windows / Linux availability (checked 2026-12-27; nothing installed or run)

| Item | Windows ready-made | Linux | Version |
|---|---|---|---|
| radioconda installer | yes (.exe) | yes (.sh) | 2025.03.14, ships GNU Radio 3.10.12.0 |
| GNU Radio + gr-dtv | yes (conda-forge gnuradio-core win-64) | yes (conda, Debian) | 3.10.12.0 |
| gr-ieee802-11 | yes (ryanvolz channel, in radioconda) | yes (same, linux-64/aarch64/ppc64le); or source | conda 0.0.0.20260519 (radioconda bundles 20250304) |
| gr-foo (needed by ieee802-11) | yes (ryanvolz) | yes | 0.0.0.20250304 |
| gr-dvbs2rx | NO package found | source or Docker only | 1.4.0 (2023-12-01) |
| leandvb (leansdr) | no build found | source (make) | DVB-S2 only on `work` branch (last commit 2022-12-01) |
| SDRangel DATV demod | yes (win64 .exe) | deb/flatpak/snap | v8.4.0 (2026-12-24); DVB-S2 marked experimental |

- radioconda release: https://github.com/radioconda/radioconda-installer/releases/tag/2025.03.14 ; win-64 lock file lists gnuradio 3.10.12.0, gnuradio-ieee802_11 (g761bdd9), gnuradio-foo, gnuradio-satellites, no dvbs2rx: https://github.com/radioconda/radioconda-installer/releases/download/2025.03.14/radioconda-win-64.lock ; package list: https://github.com/ryanvolz/radioconda (radioconda.yaml)
- gr-ieee802-11 conda package (latest, platforms): https://api.anaconda.org/package/ryanvolz/gnuradio-ieee802_11 ; source, branch maint-3.10 (last commit 2026-05-19), source build steps: https://github.com/bastibl/gr-ieee802-11 . 802.11 a/g/p. Not in Debian under gr-ieee802-11 (https://sources.debian.org/api/src/gr-ieee802-11/ -> 404).
- gr-dtv built on Windows: https://github.com/conda-forge/gnuradio-feedstock/blob/main/recipe/install_core.bat (installs gr-dtv). DVB-S2 TX blocks in 3.10.12.0 (https://github.com/gnuradio/gnuradio/tree/v3.10.12.0/gr-dtv/grc): dvb_bbheader, dvb_bbscrambler, dvb_bch, dvb_ldpc, dvbs2_interleaver, dvbs2_modulator, dvbs2_physical. Transmit only: no DVB-S2 receive blocks.
- gr-dvbs2rx: https://github.com/igorauad/gr-dvbs2rx ; https://github.com/igorauad/gr-dvbs2rx/blob/master/docs/installation.md ("only available installation method is by compiling from source locally or within a Docker container"; lists Fedora/Ubuntu deps, no Windows). Not found on conda-forge or ryanvolz. CI containers go up to GNU Radio 3.10.7 (.github/workflows/test.yml): 3.10.12 compatibility not verified. Limits (docs/support.md): CCM only; QPSK and 8PSK only (no 16/32APSK); works down to about 2 dB SNR in pilot mode; pilotless support limited. So it cannot exercise the low QPSK MODCODs near their Table 13 thresholds. TX app uses the gr-dtv blocks.
- leandvb: master branch says "DVB-S2 (not implemented)" (https://github.com/pabr/leansdr/blob/master/src/apps/leandvb.cc). `work` branch has --standard DVB-S2 with external --ldpc-helper decoder (https://github.com/pabr/leansdr/blob/work/src/apps/leandvb.cc). Project page pabr.org/radio/leandvb timed out.
- SDRangel: https://github.com/f4exb/sdrangel/releases/tag/v8.4.0 ; https://github.com/f4exb/sdrangel/blob/master/plugins/channelrx/demoddatv/readme.md (uses LeanSDR; "DVB-S2 support is experimental"). Not a GNU Radio module. Whether DVB-S2 decode works in the Windows build: not verified.

## 2. 802.11 OFDM
The IEEE 802.11 standard itself was not downloaded (paywalled); values below come from secondary/official-tool sources.
Rates (20 MHz, 800 ns GI): a/g 6,9,12,18,24,36,48,54; HT/VHT 1SS 6.5..65, VHT MCS8 78. VHT MCS9 is not valid at 20 MHz 1SS. Table .6/.7 of https://wp.ece.uw.edu/wp-content/uploads/sites/36/2017/05/Technical-report-on-validation-of-error-models-for-802.11n.pdf

Minimum sensitivity (PER <= 10%), 20 MHz:
- a/g and HT rows, citing 802.11-2012: https://warpproject.org/trac/wiki/802.11/Benchmarks/Rx_Char . Disagreement: that page labels 48 and 54 Mb/s "64-QAM 1/2" and "64-QAM 2/3"; correct rates are 2/3 and 3/4 (UW Table .6). Its dBm values are used.
- VHT MCS0-9 [-82 -79 -77 -74 -70 -66 -65 -64 -59 -57] dBm, 4096-byte PSDU, +3 dB per bandwidth doubling, MATLAB uses NF 6 dB; cites IEEE 802.11-2020 clause 21.3.18.1 Table 21-25: https://www.mathworks.com/help/wlan/ug/802-11ac-receiver-minimum-input-sensitivity-test.html
- Packet length for the non-HT/HT test (1000 octets) is only from a search summary of the WARP page: treat as unconfirmed.

AWGN SNR for PER 10%:
- ns-3 TableBasedErrorRateModel tables, MCS0-9 BCC (32 and 1458 byte) and LDPC (1458 byte): https://gitlab.com/nsnam/ns-3-dev/-/blob/master/src/wifi/model/reference/error-rate-tables.cc . Method (MATLAB WLAN Toolbox, ideal channel + perfect channel estimation and sync, no CFO/phase noise/PA): https://gitlab.com/nsnam/ns-3-dev/-/blob/master/src/wifi/doc/source/wifi-design.rst section "TableBasedErrorRateModel". The 10% crossings in tables.json were interpolated here.
- MCS index mapping for a/g: table-based-error-rate-model.cc GetMcsForMode (0=BPSK1/2 ... 6=64QAM3/4). No table for BPSK 3/4 (9 Mb/s): not found.
- The sources do not state clearly whether table SNR is per occupied subcarrier or over 20 MHz (difference 10log10(64/52)=0.9 dB). Real receivers need more than these ideal values; the sensitivity table is the conservative bound.

802.11ah (S1G): rates 1 MHz / 2 MHz, 40 us symbol with 8 us GI (36 us short GI), MCS10 = BPSK 1/2 with 2x repetition, 1 MHz only; sensitivity -98 (MCS10, 1 MHz), -95 (MCS0, 1 MHz), -92 dBm (MCS0, 2 MHz): https://arxiv.org/pdf/1812.06731 Table 1 and following text (secondary source). Other S1G sensitivities and S1G AWGN SNR: not found.

Timing and MAC:
- SIFS 16 us, slot 9 us (802.11-2020 Table 17-21): https://gitlab.com/nsnam/ns-3-dev/-/blob/master/src/wifi/model/wifi-standard-constants.h . 10 MHz: 32/13 us; 5 MHz: 64/21 us.
- DIFS 34 us, CWmin 15, T_PHY preamble 16 + 4 us, symbol 4 us: https://arxiv.org/pdf/0911.1504 Table 1.
- EDCA (AIFSN VO 2, VI 2, BE 3, BK 7; CW VO 3-7, VI 7-15, BE/BK 15-1023): https://gitlab.com/nsnam/ns-3-dev/-/blob/master/src/wifi/model/wifi-mac.cc ConfigureContentionWindow / ConfigureDcf (cwmax 1023 is the OFDM default). AIFS = SIFS + AIFSN*slot (standard relation; not quoted from a fetched page).
- TXTIME payload = 4 us * ceil((16 service + 8*bytes + 6 tail)/NDBPS): https://gitlab.com/nsnam/ns-3-dev/-/blob/master/src/wifi/model/non-ht/ofdm-phy.cc (cites 802.11-2016 17.3.2.4)
- HT-mixed preamble: 16 + L-SIG 4 + HT-SIG 8 + HT-STF 4 + HT-LTF 4 = 36 us for 1 stream: https://gitlab.com/nsnam/ns-3-dev/-/blob/master/src/wifi/model/ht/ht-phy.cc (HT training fields 4+4 for one stream per 802.11n; the sum is mine). VHT preamble total: not compiled.
- Header sizes: data MAC header 24 (QoS 26), ACK 10 + 4 FCS = 14: https://gitlab.com/nsnam/ns-3-dev/-/blob/master/src/wifi/model/wifi-mac-header.cc (GetSize). LLC/SNAP 8: https://gitlab.com/nsnam/ns-3-dev/-/blob/master/src/network/utils/llc-snap-header.h . UDP 8 (RFC 768, https://www.rfc-editor.org/rfc/rfc768), IPv4 20 (RFC 791, https://www.rfc-editor.org/rfc/rfc791).

Efficiency formula (single sender, no collisions, no errors): max throughput = 8x / Delay, Delay = T_DIFS + T_BO + T_DATA + T_SIFS + T_ACK (+ propagation); T_BO = mean backoff CWmin/2 slots. https://arxiv.org/pdf/0911.1504 eq. 1-2 (after Jun, Peddabachagari, Sichitiu, "Theoretical maximum throughput of IEEE 802.11", NCA 2003; original PDF not retrieved). Check value from that paper: 802.11a at 54 Mb/s -> 25 Mb/s without RTS/CTS.

## 3. BER formulas (UNCODED, coherent, ideal sync; g = linear ratio; Q(x)=0.5 erfc(x/sqrt2); gb = Eb/N0, gs = Es/N0 = k*gb, k = log2 M)
A = https://www.mathworks.com/help/comm/ug/analytical-expressions-used-in-berawgn-function-and-bit-error-rate-analysis-app.html
F = https://www.mathworks.com/help/comm/ug/analytical-expressions-used-in-berfading-function-and-bit-error-rate-analysis-app.html
(The page reader drops some radical signs; the sqrt(M) terms below were restored. The square-QAM BER was hand-checked against the known M=4 and M=16 forms. "equation numbers" are the textbook ones cited by MathWorks.)

AWGN
- BPSK, and QPSK with Gray mapping: Pb = Q(sqrt(2 gb)). Exact. [A]
- M-PSK (8-PSK): Ps ~ (1/pi) Int_0^{(M-1)pi/M} exp(-gs sin^2(pi/M)/sin^2 t) dt; Pb ~ Ps/k (Gray, high SNR; the Ps/k step is the usual approximation, exact Pb is the Hamming-weight sum on page A). [A]
- Square M-QAM, Gray, exact (Cho-Yoon), with R = sqrt(M):
  Pb = 2/(R log2 R) * Sum_{k=1}^{log2 R} Sum_{i=0}^{(1-2^-k)R-1} (-1)^floor(i 2^(k-1)/R) * (2^(k-1) - floor(i 2^(k-1)/R + 1/2)) * Q((2i+1) sqrt(3 gs/(M-1))). [A]
- Square M-QAM SER: Ps = 4a Q(sqrt(3 gs/(M-1))) - 4a^2 Q^2(same), a = 1-1/sqrt(M). [A]
- 16-APSK (and 32-APSK): no closed-form BER found. Union bound (tight at moderate/high SNR): Pb <= 1/(2 M log2 M) Sum_i Sum_{k!=i} dH(i,k) erfc(|s_i-s_k|/(2 sqrt(N0))). https://jcis.sbrt.org.br/jcis/article/download/574/429/2245 eq. 4 (it cites ref [8] p.772).
  DVB-S2 16APSK labelling: EN 302 307-1 Figure 11; ring ratio R2/R1 = 3.15 (2/3), 2.85 (3/4), 2.75 (4/5), 2.70 (5/6), 2.60 (8/9), 2.57 (9/10): Table 9.

Flat fading, average over SNR (slow, frequency-flat, receiver knows the channel; gbar = mean SNR; K = LOS/scattered power, LINEAR; K=0 is Rayleigh) [F]
- MGF: Rayleigh M(s) = 1/(1 - s gbar). Rician M(s) = (1+K)/(1+K - s gbar) * exp(K s gbar/(1+K - s gbar)).
- BPSK / Gray QPSK: Pb = (1/pi) Int_0^{pi/2} M(-gbar_b/sin^2 t) dt. Rayleigh closed form: 0.5 (1 - sqrt(gbar_b/(1+gbar_b))).
- M-PSK: Ps = (1/pi) Int_0^{(M-1)pi/M} M(-sin^2(pi/M)/sin^2 t) dt with gbar = gbar_s; Pb ~ Ps/k.
- Square M-QAM: with a = 1-1/sqrt(M), c = 3/(2(M-1)), gbar = gbar_s:
  Ps = (4a/pi) Int_0^{pi/2} M(-c/sin^2 t) dt - (4a^2/pi) Int_0^{pi/4} M(-c/sin^2 t) dt; Pb ~ Ps/k.
- 16-APSK fading: not found (average the union bound numerically: replace each Q term by its MGF integral Q(x) = (1/pi)Int_0^{pi/2} exp(-x^2/(2 sin^2 t)) dt; this step is my derivation, not sourced).
- These averages are NOT valid for coded modes (DVB-S2 LDPC, 802.11 convolutional/LDPC) or frequency-selective channels.

BER to PER
- PER = 1 - (1 - BER)^L, L = packet bits. Valid only for independent bit errors (uncoded, AWGN). ns-3 applies this form with a post-Viterbi error-event bound pe instead of raw BER: https://gitlab.com/nsnam/ns-3-dev/-/blob/master/src/wifi/model/nist-error-rate-model.cc (pms = pow(1-pe, nbits)). For coded links use the PER-vs-SNR tables (section 2) or QEF thresholds (section 1).

SNR relations
- Es/N0 = Eb/N0 + 10log10(k), k = information bits per symbol = code rate * log2 M. SNR = Es/N0 - 10log10(Tsym/Tsamp) (complex baseband, noise bandwidth = sample rate). https://www.mathworks.com/help/comm/ug/awgn-channel.html
- DVB-S2: Eb/N0 = Es/N0 - 10log10(eta_tot) (Table 13 note).
- C/N in bandwidth B: C/N (dB) = Es/N0 + 10log10(Rs/B); C/N = Es/N0 when B = Rs. (C = Es*Rs, N = N0*B: definition, derived.) C/N0 (dBHz) = Es/N0 + 10log10(Rs). Noise: N (dBm) = -174 + 10log10(B) + NF at 290 K (kT0; standard physics, not from a fetched page).

## 4. Remcom Wireless InSite "Communication Systems Analysis" (vendor web pages; no user manual, no formulas published)
CSA = https://www.remcom.com/wireless-insite-em-propagation-software/communication-systems-analysis
- Post-processes ray-traced results, per receiver point. Noise from noise power density, signal bandwidth, receiver noise figure and threshold. Interference from in-system base stations plus "neighboring base stations outside the defined system". Reports SNR, SINR, best-performing base station per point. [CSA]
- Throughput: computed from SINR using data from literature and communication standards; capacity: theoretical maximum from bandwidth and SINR (Shannon-Hartley). [CSA]
- Protocols: 5G NR FR1/FR2, LTE, 802.11n/ac/ax, user-defined table (SINR -> MCS/throughput). [CSA]. The 2017 release also lists WiMAX, RSSI/RSRP/RSRQ, BER up to 1024-QAM: https://www.remcom.com/press-releases/remcom-announces-expanded-communication-channel-outputs-for-analyzing-wifi-and-lte-performance
- BER methods: AWGN; Theoretical Fading (Rayleigh or Rician); Semi-Analytic (from the channel complex impulse response). Depends on MCS, alphabet size, SINR, bandwidth, and for some methods channel characteristics. [CSA]
- MIMO (separate licence): MRT beamforming, precoding table, SVD spatial multiplexing; receive SC/EGC/MRC. [CSA]
- Other outputs: received power/path loss, propagation paths, complex impulse response, time of arrival and delay spread, angles, H-matrix, results vs time: https://www.remcom.com/wireless-insite-em-propagation-software/outputs
- Not found: theoretical-vs-table BER/throughput option names beyond the above, semi-analytic algorithm, how K or delay spread enters BER/throughput, how interferer timing/spectral overlap is treated.

## 5. Wideband channel measures (p(tau) = power delay profile, linear power, delays from first arrival)
- Mean excess delay = Sum p*tau / Sum p. RMS delay spread S = sqrt(Sum p*(tau - mean)^2 / Sum p) (second central moment). ITU-R P.1407-7 (08/2019) clause 2.2.2 eq. 2a/2b and 2.2.3 eq. 4a/4b: https://www.itu.int/dms_pubrec/itu-r/rec/p/R-REC-P.1407-7-201908-S!!PDF-E.pdf . Same Rec.: use a noise/spur threshold (example: 15 dB minimum peak-to-spurious, 3 dB margin, 2.2.7); correlation bandwidth is reported at 50 % and 90 % (defined clause 5.2.1, eq. 19).
- Coherence bandwidth 50 % correlation: Bc ~ 1/(5 S) (c = 0.2): https://www.site.uottawa.ca/~sloyka/elg4179/Lec_5_ELG4179.pdf eq. 5.9.
- Coherence bandwidth 90 %: Bc ~ 1/(50 S): only found in a patent, https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/7627056 (from search summary; weak source). Both are rules of thumb; the constant depends on the channel (ITU: compute from the Fourier transform of p(tau) for structured profiles, eq. 19b).
- Flat fading if symbol time Ts >= 10 * delay spread, else frequency-selective (rough): Loyka eq. 5.10.
- Max Doppler fd = v*fc/c (Loyka eq. 5.22 area). Coherence time, 50 %, Clarke model: Tc = 9/(16 pi fd); popular geometric-mean rule Tc ~ 0.423/fd: https://en.wikipedia.org/wiki/Coherence_time_(communications_systems) . Note that page's two expressions differ: 9/(16 pi fd) = 0.179/fd, while sqrt(9/(16 pi fd^2)) = 0.423/fd is the geometric mean of 1/fd and 9/(16 pi fd). A search summary claiming 9/(16 pi fd) = 0.423/fd is wrong. Loyka eq. 5.18 gives another (~1/(6 fd) to 1/fd).
- Rician K = power of dominant path / power of scattered paths (linear). Moment estimator from envelope samples r (mu2 = mean r^2, mu4 = mean r^4):
  K = (mu4 - 2 mu2^2 + mu2 sqrt(2 mu2^2 - mu4)) / (mu2^2 - mu4). https://web.njit.edu/~abdi/conf%20papers%20before%202007/Kest.pdf eq. 7 (Tepedelenlioglu, Abdi, Giannakis, Kaveh). Valid when mu2^2 < mu4 <= 2 mu2^2; needs many local samples (small-scale fading), and the estimator is poor near K=0. From ray-tracing paths, K = strongest path power / sum of the others (definition applied by me).

OFDM vs delay spread
- Guard interval (cyclic extension) should be at least 2x the expected delay spread: R. van Nee, IEEE 802.11 contribution 97/123, https://www.ieee802.org/11/Documents/DocumentArchives/1997_docs/71232.pdf . "2 to 4 x RMS delay spread" rule: found only in patents/secondary pages.
- Same document: the 64-point-FFT OFDM proposal handles delay spreads up to 200 ns (that proposal's parameters, not final 802.11a).
- 802.11a/g/n GI is 0.8 us (short 0.4 us); echoes later than the GI cause inter-symbol interference: https://en.wikipedia.org/wiki/Guard_interval . 802.11ah: 8 us (4 us short), section 2.
- A quantified PER penalty versus excess delay beyond the GI: not found.

Single-carrier DVB-S2 without equaliser
- EN 302 307-1 defines no guard interval or cyclic prefix; its thresholds are AWGN only (section 1). ISI is expected once delay spread is not small against Ts = 1/Rs; by the rough rule above, treat as flat only if S <= Ts/10 (e.g. 1 Msym/s -> about 100 ns; derived).
- Same van Nee document: a single-carrier system needs an equaliser at these delay spreads (about 8 feedforward + 8 feedback taps for 100 ns at 24 Mb/s).
- Measured or simulated DVB-S2 SNR penalty against echo level/delay without an equaliser: not found. Whether gr-dvbs2rx has an equaliser: not verified.
