// General antenna patterns from peak gain alone: Recommendation ITU-R F.1336-5, recommends 2.1 (omni) and 4.1 (low-gain beam, peak side lobes).
// The omni form is given for 400 MHz to 70 GHz and the beam form for 1 to 3 GHz; other bands use the same shapes.
const R = Math.PI / 180, lg = Math.log10;

/** dB below the peak at elevation `e` degrees for an omni of directivity d dBi */
export function omniLoss(d, e, f) {
  const k = f > 3000 ? 0 : 0.7, t3 = 107.6 * 10 ** (-0.1 * d), x = Math.abs(e) / t3, x4 = Math.sqrt(1 - lg(k + 1) / 1.2);
  return x < x4 ? 12 * x * x : 12 - 10 * lg(x < 1 ? k + 1 : x ** -1.5 + k);
}
/** dB below the peak at `p` degrees off the axis of a beam (Yagi, patch, panel) of directivity d dBi */
export function beamLoss(d, p) {
  const p3 = Math.sqrt(27000 * 10 ** (-0.1 * d)), p1 = 1.9 * p3, p2 = Math.max(p1, p1 * 10 ** ((d - 6) / 32));
  return Math.max(0, p < 1.08 * p3 ? 12 * (p / p3) ** 2 : p < p1 ? 14 : p < p2 ? 14 + 32 * lg(p / p1) : d + 8);
}
/** ant = {kind:'omni'|'beam', d, az, tilt}; az clockwise from north and el upward, degrees. No antenna = same in every direction. */
export function patternLoss(ant, az, el, f) {
  if (!ant) return 0; if (ant.kind !== 'beam') return omniLoss(ant.d, el - ant.tilt, f);
  const c = Math.sin(el * R) * Math.sin(ant.tilt * R) + Math.cos(el * R) * Math.cos(ant.tilt * R) * Math.cos((az - ant.az) * R);
  return beamLoss(ant.d, Math.acos(Math.max(-1, Math.min(1, c))) / R);
}
/** Direction from one point to another, metres east, north and up: [azimuth, elevation] in degrees */
export const toward = (e, n, u) => [(Math.atan2(e, n) / R + 360) % 360, Math.atan2(u, Math.hypot(e, n)) / R];
