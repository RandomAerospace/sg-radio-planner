// Link budget and link quality: turns a path loss into what an operator hears, sees or downloads.
import { bandwidth, need } from './phy.js';
export const BANDS = {
  hf: { f: 7.1, label: 'HF', name: 'HF, 3 to 30 MHz', modes: ['ssb'] },
  vhf: { f: 145.5, label: 'VHF', name: 'VHF, 145 MHz', modes: ['fm', 'nfm'] },
  uhf: { f: 433.5, label: 'UHF', name: 'UHF, 433 MHz', modes: ['fm', 'nfm', 'ctl', 'dvbs2'] },
  l: { f: 1280, label: '1.28', name: '1280 MHz', modes: ['fm', 'avid', 'dvbs2'] },
  s: { f: 2437, label: '2.4', name: '2.4 GHz', modes: ['wifi', 'avid', 'dvid', 'ctl', 'dvbs2'] },
  c: { f: 5800, label: '5.8', name: '5.8 GHz', modes: ['wifi', 'avid', 'dvid', 'dvbs2'] },
};
export const bandOf = f => f < 50 ? 'hf' : f < 300 ? 'vhf' : f < 900 ? 'uhf' : f < 2000 ? 'l' : f < 4000 ? 's' : 'c';

const G = (names, says, mins) => names.map((name, i) => ({ r: 5 - i, min: mins[i], name, say: says[i] }));
const VOICE = G(['Clear', 'Readable', 'Noisy', 'Broken'], ['Every word, no effort', 'Slight hiss, no repeats', 'Some repeats needed', 'Odd words only'], [12, 6, 0, -5]);
/** bw noise bandwidth kHz; nf receiver noise figure dB; snr needed for grade 3, dB; fam picks the equipment list */
export const MODES = {
  ssb: { label: 'SSB voice', fam: 'hf', bw: 2.4, nf: 12, snr: 6, grades: VOICE },
  fm: { label: 'FM voice, 25 kHz', fam: 'voice', bw: 15, grades: VOICE },
  nfm: { label: 'FM voice, 12.5 kHz', fam: 'voice', bw: 9, grades: VOICE },
  ctl: { label: 'Control link (LoRa)', fam: 'fpv', bw: 812, nf: 6, snr: -9, grades: G(['Solid', 'Good', 'Thin', 'Failsafe risk'], ['Full control', 'Full control, less in reserve', 'Works, turn back soon', 'Link drops in and out'], [15, 8, 0, -3]) },
  avid: { label: 'FPV video, analogue', fam: 'fpv', oneWay: true, bw: 18000, nf: 5, snr: 10, grades: G(['Clean', 'Light snow', 'Snowy', 'Breaking up'], ['Sharp picture', 'Easy to fly', 'Flyable with care', 'Not safe to fly'], [12, 6, 0, -4]) },
  dvid: { label: 'FPV video, digital HD', fam: 'fpv', oneWay: true, bw: 18000, nf: 5, snr: 5, grades: G(['Full HD', 'Good', 'Blocky', 'Freezing'], ['Full bitrate', 'Slightly soft', 'Low bitrate', 'Picture stops'], [14, 7, 0, -2]) },
  dvbs2: { label: 'DVB-S2 data link', fam: 'data', digital: 1, nf: 5, grades: G(['Solid', 'Good', 'Thin', 'No lock'], ['Locked with plenty in reserve', 'Locked, some reserve', 'Locked, but a small fade drops it', 'Just short: the receiver loses lock'], [10, 5, 0, -1]) },
  wifi: { label: 'Wi-Fi, 20 MHz', fam: 'wifi', digital: 1, nf: 6, grades: G(['Fast', 'Good', 'Slow', 'Drops out'], ['HD video and calls', 'Web and calls', 'Messages', 'Connects, then fails'], [20, 12, 0, -3]) },
};
export const COLORS = { 5: '#6f5bd0', 4: '#bd4aa2', 3: '#f0675f', 2: '#f7bd6a', 1: '#66717a' }, ALPHA = { 5: 95, 4: 170, 3: 205, 2: 220 };
export const grades = mode => MODES[mode].grades.map(g => ({ ...g, color: COLORS[g.r] }));
export const grade = (m, mode) => grades(mode).find(g => m >= g.min) || { r: 1, min: -999, name: 'No link', say: 'Nothing usable', color: COLORS[1] };

const lin = d => 10 ** (d / 10), db = x => 10 * Math.log10(x);
/** ITU-R P.372 residential man-made noise above kT0B; above 1 GHz an assumed allowance for other users of the band */
export const outside = f => f > 5000 ? 6 : f > 2300 ? 12 : Math.max(0, 72.5 - 27.7 * Math.log10(f));

/** Settings of the data links and the receiver: bandwidth MHz, roll-off, MODCOD and MCS (0 and -1 = automatic), receiver margin dB, unwanted signal dBm, speed km/h */
export const PHY = { bw: 2, ro: 0.2, mc: 0, mcs: -1, spare: 1, eq: 1, int: null, speed: 0 };
export const noiseBand = (mode, phy = PHY) => bandwidth(mode, MODES[mode].bw * 1000, phy); // Hz
/** Noise level at the receiver input in the mode's bandwidth, dBm. FM starts from the radio's quoted 12 dB SINAD sensitivity. */
export function noise(st, f, mode, phy = PHY) {
  const M = MODES[mode], kTB = -174 + db(noiseBand(mode, phy)), fm = M.fam === 'voice';
  const nf = fm ? Math.max(3, 20 * Math.log10(st.sens) - 107 - 7 - kTB) : st.nf ?? M.nf;
  // F already includes the 290 K reference. Passive losses attenuate only the excess above it.
  const passiveEfficiency = lin(Math.min(0, st.gain) - st.feeder);
  return kTB + db(lin(nf) + (lin(outside(f)) - 1) * passiveEfficiency);
}
export const withInterference = (n, phy = PHY) => phy.int == null ? n : db(lin(n) + lin(phy.int));
export const needed = (mode, phy = PHY) => MODES[mode].digital ? need(mode, phy) : MODES[mode].fam === 'voice' ? 7 : MODES[mode].snr;
/** Level needed for grade 3, dBm */
export const threshold = (st, f, mode, phy = PHY) => withInterference(noise(st, f, mode, phy), phy) + needed(mode, phy);
export const canSend = (s, mode) => s.power > 0 && !(MODES[mode].oneWay && !PRESETS[s.kit]?.camera);
export const received = (tx, rx, loss, mode) => canSend(tx, mode) ? 30 + db(tx.power) - tx.feeder + tx.gain - loss + rx.gain - rx.feeder : -Infinity;

/** Audio quality in dB for the Listen button */
export const sinad = (m, mode) => mode === 'ssb' ? Math.max(0, Math.min(40, m + 6)) : m >= 0 ? Math.min(45, 12 + 1.6 * Math.min(m, 6) + Math.max(0, m - 6)) : Math.max(0, 12 + 2.4 * m);
/** IARU S-meter: S9 = -93 dBm above 30 MHz, -73 dBm below */
export const sMeter = (dbm, f) => { const s9 = f < 30 ? -73 : -93, s = 9 + (dbm - s9) / 6; return s >= 9 ? (dbm >= s9 + 10 ? `S9+${Math.floor((dbm - s9) / 10) * 10}` : 'S9') : `S${Math.max(0, Math.floor(s))}`; };
export const SIGMA = 7, CONF = { 50: 0, 80: 0.842, 95: 1.645 };
export const fade = c => SIGMA * CONF[c];

// Lists are [VHF, UHF, 1280]. Gains are dBi toward the horizon and include the body for handhelds; `up` is toward the zenith.
// All are typical values, editable in the app. `ant` is the shape of the pattern (antenna.js): omni unless it says beam.
export const PRESETS = {
  base: { label: 'Base, vertical on mast', fam: 'voice', base: 1, power: [50, 50, 10], gain: [5, 6, 9], feeder: [1.5, 2.5, 4], sens: 0.18, height: 4 },
  yagi: { label: 'Base, Yagi on mast', fam: 'voice', base: 1, ant: 'beam', power: [50, 50, 10], gain: [10, 13, 16], feeder: [1.5, 2.5, 4], sens: 0.18, height: 4 },
  ht: { label: 'Handheld, stock antenna', fam: 'voice', power: [5, 5, 1], gain: [-6, -3, -1], feeder: 0, sens: 0.2, height: 1.5 },
  htwhip: { label: 'Handheld, long whip', fam: 'voice', power: [5, 5, 1], gain: [-2, 0, 1], feeder: 0, sens: 0.2, height: 1.5 },
  htyagi: { label: 'Handheld with small Yagi', fam: 'voice', ant: 'beam', power: [5, 5, 1], gain: [6, 9, 12], feeder: 0.5, sens: 0.2, height: 1.5 },
  manpack: { label: 'Backpack, antenna on pole', fam: 'voice', power: [20, 20, 5], gain: [1, 1, 2], feeder: 1, sens: 0.18, height: 4 },
  mobile: { label: 'Car, roof whip', fam: 'voice', power: [50, 40, 10], gain: [2, 3, 4], feeder: 1, sens: 0.18, height: 2 },
  hfdipole: { label: 'HF base, wire dipole', fam: 'hf', base: 1, power: 100, gain: -5, up: 5, feeder: 1, height: 8 },
  hfwhip: { label: 'HF backpack, 3 m whip', fam: 'hf', power: 20, gain: -12, up: -25, feeder: 0, height: 1.5 },
  hfwire: { label: 'HF field station, low wire', fam: 'hf', power: 20, gain: -10, up: 1, feeder: 1, height: 3 },
  hfcar: { label: 'HF car whip', fam: 'hf', power: 100, gain: -10, up: -22, feeder: 0.5, height: 2 },
  goggles: { label: 'Pilot, patch antenna', fam: 'fpv', base: 1, ant: 'beam', power: 0.1, gain: 8, feeder: 0.5, height: 2 },
  goggleomni: { label: 'Pilot, omni antennas', fam: 'fpv', base: 1, power: 0.1, gain: 2, feeder: 0, height: 1.7 },
  drone: { label: 'Drone, 600 mW', fam: 'fpv', camera: true, power: 0.6, gain: 1.5, feeder: 0, height: 50 },
  whoop: { label: 'Small drone, 25 mW', fam: 'fpv', camera: true, power: 0.025, gain: 1, feeder: 0, height: 5 },
  database: { label: 'Data radio, mast', fam: 'data', base: 1, power: 5, gain: 5, feeder: 1.5, nf: 3, height: 4 },
  databeam: { label: 'Data radio, Yagi on mast', fam: 'data', base: 1, ant: 'beam', power: 5, gain: 14, feeder: 1.5, nf: 3, height: 4 },
  dataport: { label: 'Data radio, portable', fam: 'data', power: 1, gain: 2, feeder: 0.5, nf: 5, height: 1.5 },
  ap: { label: 'Wi-Fi access point', fam: 'wifi', base: 1, power: 0.1, gain: 3, feeder: 0, height: 2.5 },
  client: { label: 'Phone or laptop', fam: 'wifi', power: 0.03, gain: -3, feeder: 0, height: 1.2 },
  bridge: { label: 'Wi-Fi bridge dish', fam: 'wifi', ant: 'beam', power: 0.5, gain: 19, feeder: 0.5, height: 4 },
};
export const preset = (key, band) => {
  const p = PRESETS[key], i = Math.max(0, ['vhf', 'uhf', 'l'].indexOf(band)), v = x => Array.isArray(x) ? x[i] : x;
  return { kit: key, pat: p.ant ?? 'omni', power: v(p.power), gain: v(p.gain), up: v(p.up) ?? v(p.gain), feeder: v(p.feeder), sens: p.sens ?? 0.2, nf: p.nf, height: p.height };
};
export const kitsFor = mode => Object.fromEntries(Object.entries(PRESETS).filter(([, p]) => p.fam === MODES[mode].fam).map(([k, p]) => [k, p.label]));
/** The matching piece of equipment when the kind of link changes: base stays base, portable stays portable */
export const swapKit = (kit, mode) => PRESETS[kit]?.fam === MODES[mode].fam ? kit : Object.keys(PRESETS).find(k => PRESETS[k].fam === MODES[mode].fam && !!PRESETS[k].base === !!PRESETS[kit]?.base);

/**
 * Near-vertical skywave: up to the F2 layer and back down. Works only below the critical frequency foF2.
 * Daytime absorption is the one-hop CCIR 252 form at vertical incidence. Returns loss between isotropic antennas, or Infinity.
 */
export function skywave(f, fof2, d, hour) {
  if (f >= 30 || f > fof2 * 0.95) return Infinity;
  const path = 2 * Math.hypot(300, d / 2000), chi = Math.abs(hour - 13) * 15 * Math.PI / 180, sun = Math.max(0, Math.cos(0.881 * chi));
  return 32.45 + 20 * Math.log10(f) + 20 * Math.log10(path) + 677.2 * (1 + 0.0037 * 100) * sun ** 1.3 / ((f + 1) ** 1.98 + 10.2) + 3;
}
