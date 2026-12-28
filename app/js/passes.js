// Amateur satellite passes against the station's real skyline. Uses satellite.js (SGP4), loaded as a global.
import { crownLoss, leafAt } from './engine.js';
export const WORKABLE = 3; // dB of leaves that still count as workable
const R2D = 180 / Math.PI, C = 299792.458;

export function look(rec, gd, t) {
  const S = window.satellite, pv = S.propagate(rec, t);
  if (!pv?.position) return null;
  const g = S.gstime(t), p = S.eciToEcf(pv.position, g), a = S.ecfToLookAngles(gd, p);
  return { t: +t, az: (a.azimuth * R2D + 360) % 360, el: a.elevation * R2D, range: a.rangeSat, geo: S.eciToGeodetic(pv.position, g) };
}
/** state at one look: 0 below horizon, 1 behind buildings or hills, 2 too many leaves, 3 workable. Leaves are charged at frequency f, MHz */
export const view = (l, sky, f) => {
  l.leaf = leafAt(sky, l.az, l.el); l.loss = crownLoss(f, l.leaf);
  return l.el <= 0 ? 0 : l.el < sky.hard[Math.floor(l.az) % 360] ? 1 : l.loss > WORKABLE ? 2 : 3;
};

export function predict(sats, st, sky, from, hours = 24) {
  const S = window.satellite, out = [];
  const gd = { latitude: st.lat / R2D, longitude: st.lon / R2D, height: st.z / 1000 };
  for (const s of sats) {
    const fm = Math.max(...s.trx.slice(0, 1).flatMap(t => [t.up, t.down]), 145e6) / 1e6; // the higher band suffers most
    const rec = S.twoline2satrec(s.l1, s.l2), el = t => look(rec, gd, new Date(t))?.el ?? -90;
    const edge = (a, b) => { const up = el(b) > 0; for (let i = 0; i < 14; i++) { const m = (a + b) / 2; (el(m) > 0) === up ? b = m : a = m; } return (a + b) / 2; };
    let prev = +from, on = el(prev) > 0 ? prev : null;
    for (let t = prev + 30e3; t <= +from + hours * 36e5; t += 30e3) {
      const up = el(t) > 0;
      if (up && on === null) on = edge(prev, t);
      if (!up && on !== null) {
        const off = edge(prev, t), track = [];
        for (let q = on; q < off; q += 10e3) { const l = look(rec, gd, new Date(q)); if (l) { l.view = view(l, sky, fm); track.push(l); } }
        if (track.length > 5) {
          const top = track.reduce((a, b) => b.el > a.el ? b : a);
          const clear = track.filter(l => l.view === 3).length * 10, trees = track.filter(l => l.view === 2).length * 10;
          for (let i = 0; i < track.length; i++) { const a = track[Math.max(0, i - 1)], b = track[Math.min(track.length - 1, i + 1)]; track[i].rate = (b.range - a.range) / ((b.t - a.t) / 1000); }
          out.push({ sat: s, on, off, top, track, clear, trees });
        }
        on = null;
      }
      prev = t;
    }
  }
  return out.sort((a, b) => a.on - b.on);
}
/** Frequency to set on the radio: downlink heard shifted, uplink pre-corrected */
export const heard = (f, rate) => f * (1 - rate / C);
export const sendOn = (f, rate) => f * (1 + rate / C);
