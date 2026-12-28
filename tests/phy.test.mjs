// Checks app/js/phy.js against the sourced tables and textbook points.  node tests/phy.test.mjs   (--write rebuilds app/js/phy-tables.js from data/phy)
import assert from 'node:assert/strict'; import fs from 'node:fs';
const root = new URL('../', import.meta.url), J = JSON.parse(fs.readFileSync(new URL('data/phy/tables.json', root))), out = new URL('app/js/phy-tables.js', root);
const pick = (o, ...k) => Object.fromEntries(k.map(x => [x, o[x]])), dvbs2 = J.dvbs2.map(m => pick(m, 'modcod', 'name', 'mod', 'rate', 'esn0_db', 'eff'));
const ht = J.wifi.ht_vht_20mhz_1ss.slice(0, 8).map(m => ({ mcs: m.mcs, name: `${m.mod} ${m.rate}`, mod: m.mod, rate: m.rate, mbps: m.mbps_gi800, ndbps: m.ndbps, sens: m.sens_dbm, snr10: m.snr10_bcc1458_db }));
if (process.argv.includes('--write')) {
  const src = fs.readFileSync(new URL('data/phy/downloads/wifi/error-rate-tables.cc', root), 'utf8').split('AwgnErrorTableBcc1458')[1].split('AwgnErrorTableLdpc1458')[0], curves = src.split(/\/\/ MCS-/).slice(1);
  ht.forEach((m, i) => { m.per = [...curves[i].matchAll(/dB_u\{(-?[\d.]+)\}, ([\d.]+)/g)].map(x => [+x[1], +x[2]]).filter(([, p]) => p > 0); });
  fs.writeFileSync(out, `// Built by tests/phy.test.mjs --write from data/phy/tables.json; sources in data/phy/sources.md.\n// DVB-S2: ETSI EN 302 307-1 table 13. Wi-Fi: 802.11n rates and sensitivity; per = [SNR dB, packet loss] for 1458 bytes, ns-3 AWGN tables.\nexport default ${JSON.stringify({ dvbs2, dvbs2_params: pick(J.dvbs2_params, 'rolloff'), mcs: ht, timing_us: J.wifi.timing_us, bytes: J.wifi.bytes })};\n`); console.log('wrote', out.pathname); process.exit(0);
}
const T = (await import(out)).default, P = await import('../app/js/phy.js'), R = await import('../app/js/radio.js'); let bad = 0;
const near = (a, b, tol, m) => assert.ok(Math.abs(a - b) <= tol, `${m}: ${a} vs ${b}`), base = { ...R.PHY, spare: 0 };
const C = {
  'receiver counts 290 K once and attenuates only excess external noise'() {
    const st = { nf: 0, gain: 0, feeder: 0 }, thermal = -174 + 10 * Math.log10(2e6);
    near(R.noise(st, 1280, 'dvbs2'), thermal, 1e-9, 'quiet');
    const lossy = { nf: 5, gain: -2, feeder: 4 };
    near(R.noise(lossy, 1280, 'dvbs2'), thermal + 5, 1e-9, 'quiet with losses');
    near(R.noise(lossy, 2400, 'dvbs2'), thermal + 10 * Math.log10(10 ** .5 + (10 ** 1.2 - 1) * 10 ** -.6), 1e-9, '12 dB external factor');
  },
  'OFDM at 50 dB retains the actual echo penalty when raw BER underflows'() {
    // Half a subcarrier period makes alternate tones constructive and destructive.
    const paths = loss => [{ gain: -80, ns: 0, ph: 0 }, { gain: -80 - loss, ns: 1600, ph: 0 }];
    for (const mod of ['BPSK', 'QPSK', '16QAM', '64QAM']) {
      near(P.ofdmSnr(mod, 50, paths(100)), 50, .001, mod);
      const worst = 50 + 10 * Math.log10(.9 ** 2 / 1.01);
      const effective = P.ofdmSnr(mod, 50, paths(20));
      assert.ok(effective > worst && effective < worst + .003, mod + ' ' + effective);
    }
  },
  'tables in the app equal the sourced ones'() { assert.deepEqual(T.dvbs2, dvbs2); assert.deepEqual(T.mcs.map(({ per, ...m }) => m), ht); assert.deepEqual(T.timing_us, J.wifi.timing_us); },
  'thermal noise: -114 dBm per MHz, -111 dBm in 2 MHz'() { near(P.noiseDbm(1e6), -113.98, .01, '1'); near(P.noiseDbm(2e6), -110.96, .02, '2'); near(P.noiseDbm(2e6, 5), -105.96, .02, 'nf 5'); },
  'every DVB-S2 MODCOD locks at its Table 13 threshold and not 0.6 dB below'() { for (const m of P.MODCODS) { const row = J.dvbs2[m.modcod - 1]; near(P.dvbFer(row.esn0_db, m, 0), 1e-7, 1e-12, m.name); assert.ok(P.dvbFer(row.esn0_db - .6, m, 0) === 1, m.name); const phy = { ...base, mc: m.modcod }, n = P.need('dvbs2', phy); assert.ok(P.deliver('dvbs2', n + .001, phy).on && !P.deliver('dvbs2', n - .5, phy).on, m.name); } },
  'fastest MODCOD that fits: never needs more than is there, never carries less when stronger'() { let q = 0; for (let e = -3; e < 20; e += .1) { const m = P.modcod(e, 1), r = m ? m.eff : 0; if (m) assert.ok(m.esn0_db + 1 <= e + 1e-9); assert.ok(r >= q, `${e}`); q = r; } assert.equal(P.modcod(-1.4, 1), null); assert.equal(P.modcod(20, 1).name, '32APSK 9/10'); },
  '2 MHz at roll-off 0.2: 1.667 Msymbol/s, QPSK 1/2 carries 1.648 Mbit/s'() { near(P.symbolRate(2e6, .2), 1666666.7, 1, 'rs'); const d = P.deliver('dvbs2', 20, { ...base, mc: 4 }); near(d.rate, .988858 * 1666666.7, 5, 'rate'); near(d.es, 20 + 10 * Math.log10(1.2), 1e-9, 'es'); },
  'no scheme beats Shannon'() { for (const m of P.MODCODS) assert.ok(m.eff < Math.log2(1 + 10 ** (m.esn0_db / 10)), m.name); for (const m of P.MCS) assert.ok(m.mbps * 1e6 < P.capacity(20e6, m.snr10 + .9), m.name); near(P.capacity(1e6, 0), 1e6, 1, '0 dB'); },
  'QPSK: 9.59 dB Eb/N0 for 1 error in 100,000; 16QAM 13.43 dB; 8PSK 12.97 dB'() { near(Math.log10(P.ber('QPSK', 9.59 + 3.01)), -5, .02, 'qpsk'); near(Math.log10(P.ber('BPSK', 9.59)), -5, .02, 'bpsk'); near(Math.log10(P.ber('16QAM', 13.43 + 6.02)), -5, .06, '16'); near(Math.log10(P.ber('8PSK', 12.97 + 4.77)), -5, .06, '8'); },
  'Rayleigh: BPSK matches the closed form, and Rice lies between'() { for (const g of [5, 15, 25]) { const x = 10 ** (g / 10); near(P.ber('BPSK', g, 0) / (.5 * (1 - Math.sqrt(x / (1 + x)))), 1, .002, `${g}`); assert.ok(P.ber('BPSK', g, 0) > P.ber('BPSK', g, 4) && P.ber('BPSK', g, 4) > P.ber('BPSK', g)); near(P.ber('QPSK', g, 1e6) / P.ber('QPSK', g), 1, g < 20 ? .01 : 9, 'steady limit'); } },
  'APSK error rate matches a simulation'() { let s = 1; const rnd = () => (s = s * 48271 % 2147483647) / 2147483647, gs = () => Math.sqrt(-2 * Math.log(rnd())) * Math.cos(2 * Math.PI * rnd());
    const pts = [...Array(4)].map((_, i) => [1, i * 90 + 45]).concat([...Array(12)].map((_, i) => [2.85, i * 30 + 15])).map(([r, a]) => [r * Math.cos(a * Math.PI / 180), r * Math.sin(a * Math.PI / 180)]), E = pts.reduce((t, p) => t + p[0] ** 2 + p[1] ** 2, 0) / 16, sd = Math.sqrt(E / 10 ** 1.4 / 2); let e = 0; const n = 2e5;
    for (let i = 0; i < n; i++) { const p = pts[i % 16], x = p[0] + sd * gs(), y = p[1] + sd * gs(); let b = 0, q = 1e9; pts.forEach((c, k) => { const d = (x - c[0]) ** 2 + (y - c[1]) ** 2; if (d < q) { q = d; b = k; } }); e += b !== i % 16; } near(P.ber('16APSK', 14, Infinity, '3/4') / (e / n / 4), 1, .15, 'one wrong bit per wrong symbol'); },
  'packet loss from bit errors'() { near(P.per(1e-5, 12000), .113, .001, 'per'); assert.equal(P.per(0, 1e4), 0); },
  'Wi-Fi: 1 packet in 10 lost at each sourced SNR, and longer packets lose more'() { for (const m of P.MCS) { near(P.wifiPer(m.snr10, m), .1, .004, m.name); assert.ok(P.wifiPer(m.snr10, m, 4000) > .2); } assert.equal(P.mcs(30).mcs, 7); assert.equal(P.mcs(0, 1), null); assert.equal(P.mcs(5, 1).mcs, 1); },
  'Wi-Fi receiver is better than the standard\'s minimum by 5 to 12 dB'() { for (const m of P.MCS) { const lvl = P.noiseDbm(20e6, 6) + m.snr10 + 1; assert.ok(m.sens - lvl > 5 && m.sens - lvl < 12, `${m.name} ${lvl} vs ${m.sens}`); } },
  'Wi-Fi throughput: sourced timing formula for single packets, overhead eats less with aggregation'() { const m = P.MCS[7], t = 34 + 67.5 + 36 + 4 * Math.ceil((22 + 8 * 1538) / 260) + 16 + 20 + 4 * Math.ceil((22 + 112) / 96); near(P.wifiGoodput(m, 0, 1500, 1), 12000 / t * 1e6, 1, 'one'); const g = P.wifiGoodput(m); assert.ok(g > 55e6 && g < 63e6, `${g}`); },
  'two equal echoes 100 ns apart: spread 50 ns, K 0 dB, nulls every 10 MHz'() { const h = P.impulse([{ gain: -100, len: 300, phase: 0 }, { gain: -100, len: 300 + 29.9792458, phase: 0 }], 100e6), c = P.channel(h, 20e6, 401); near(c.rms, 50, .01, 'rms'); near(c.K, 1, 1e-9, 'K'); near(c.last, 100, .01, 'last'); near(P.response(h, 0), -94, .05, 'in phase'); assert.ok(P.response(h, 5e6) < -140); assert.ok(c.dip > 40); near(c.coherence, 4e6, 2e3, 'bc'); },
  'one path is flat'() { const c = P.channel(P.impulse([{ gain: -90, len: 500, phase: 1 }], 1.28e9), 2e6); assert.equal(c.rms, 0); assert.equal(c.K, Infinity); near(c.dip, 0, 1e-9, 'dip'); },
  'interference 3 dB above the noise costs 4.8 dB'() { const p = { ...base, int: -100 }; near(R.withInterference(-103, p) + 103, 4.76, .02, 'rise'); near(R.withInterference(-103, base), -103, 0, 'none'); },
  'threshold follows bandwidth and coding'() { const s = R.preset('database', 'l'), t = p => R.threshold(s, 1280, 'dvbs2', { ...R.PHY, ...p }); near(t({ bw: 4 }) - t({}), 3.01, .01, 'twice the width'); near(t({ mc: 28 }) - t({ mc: 1 }), 18.4, .01, 'coding'); },
  'echoes: one path costs nothing, two equal ones hurt, and an equaliser helps'() { const one = [{ gain: -100, ns: 0, ph: 1 }], two = [one[0], { gain: -103, ns: 600, ph: 2 }]; near(P.ofdmSnr('16QAM', 20, one), 20, 0, 'one'); assert.ok(P.ofdmSnr('16QAM', 25, two) < 22);
    near(P.carrierSnr(12, [one[0], { gain: -200, ns: 500, ph: 0 }], 1e6, .2), 12, .01, 'flat, equaliser'); near(P.carrierSnr(12, [one[0], { gain: -200, ns: 500, ph: 0 }], 1e6, .2, false), 12, .05, 'flat, none'); assert.ok(P.carrierSnr(12, two, 1666667, .2) > P.carrierSnr(12, two, 1666667, .2, false) + 2); },
  'the example town link matches what GNU Radio measured'() { const h = JSON.parse(fs.readFileSync(new URL('gnuradio/examples/dvbs2_town.json', root))).paths.map(p => ({ gain: p.gain_db, ns: p.delay_ns, ph: p.phase_rad })); near(P.carrierSnr(8.8, h, 1666667, .2), 5.4, 1, 'with equaliser'); near(P.carrierSnr(8.8, h, 1666667, .2, false), 2.8, .5, 'without'); },
};
for (const [n, f] of Object.entries(C)) try { f(); console.log('ok  ', n); } catch (e) { bad++; console.log('FAIL', n, '\n     ', e.message.slice(0, 400)); }
process.exit(bad ? 1 : 0);
