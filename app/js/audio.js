// What the link sounds like: the same sentence, band-limited, with FM noise at the predicted SINAD.
let ctx, voice, live = [];
export function stop() { live.forEach(n => { try { n.stop(); } catch { /* already ended */ } }); live = []; }

/** One frame of FPV video at a given margin: snow for analogue, blocks and dropouts for digital */
export function picture(cv, m, digital) {
  const c = cv.getContext('2d'), w = cv.width, h = cv.height, g = c.createLinearGradient(0, 0, 0, h);
  g.addColorStop(0, '#6f9fc4'); g.addColorStop(.45, '#c9d8dc'); g.addColorStop(.46, '#4d7a52'); g.addColorStop(1, '#2f5237'); c.fillStyle = g; c.fillRect(0, 0, w, h);
  [[.08, .2, .12], [.24, .3, .09], [.62, .14, .13], [.8, .26, .1]].forEach(([x, y, b]) => { c.fillStyle = '#d8d4c8'; c.fillRect(x * w, y * h, b * w, (.5 - y) * h); c.fillStyle = '#7d8790'; for (let k = y + .03; k < .47; k += .04) c.fillRect(x * w, k * h, b * w, 2); });
  c.fillStyle = '#5d6166'; c.beginPath(); c.moveTo(w * .47, h * .46); c.lineTo(w * .53, h * .46); c.lineTo(w * .8, h); c.lineTo(w * .2, h); c.fill();
  const im = c.getImageData(0, 0, w, h), d = im.data, snow = Math.min(1, 10 ** (-(m + 4) / 14));
  if (!digital) for (let y = 0; y < h; y++) { const tear = m < 2 && Math.random() < (2 - m) / 40; for (let x = 0; x < w; x++) { const i = (y * w + x) * 4, n = Math.random() < snow * .8 || tear ? Math.random() * 255 : null; for (let k = 0; k < 3; k++) d[i + k] = n ?? d[i + k] + (Math.random() - .5) * 160 * snow; } }
  else { const b = m >= 14 ? 1 : m >= 7 ? 3 : 9; for (let y = 0; y < h; y += b) for (let x = 0; x < w; x += b) { const s = (y * w + x) * 4, lost = m < 0 && Math.random() < Math.min(.9, -m / 6); for (let v = y; v < Math.min(h, y + b); v++) for (let u = x; u < Math.min(w, x + b); u++) { const i = (v * w + u) * 4; for (let k = 0; k < 3; k++) d[i + k] = lost ? 26 : d[s + k]; } } }
  c.putImageData(im, 0, 0);
}

export async function play(sinadDb, onEnd) {
  ctx ||= new AudioContext(); await ctx.resume();
  voice ||= await ctx.decodeAudioData(await (await fetch('media/voice.wav')).arrayBuffer());
  stop();
  const d = voice.getChannelData(0); let e = 0; for (const x of d) e += x * x;
  const rms = Math.sqrt(e / d.length), lead = 0.35, len = Math.ceil((voice.duration + 2 * lead) * ctx.sampleRate);
  const noise = ctx.createBuffer(1, len, ctx.sampleRate), n = noise.getChannelData(0);
  const ratio = 10 ** (-sinadDb / 20), clicks = sinadDb < 14 ? (14 - sinadDb) * 9 / ctx.sampleRate : 0; // threshold clicks
  let k = 0; // captured voice fades as the discriminator loses lock
  for (let i = 0; i < len; i++) {
    n[i] = (Math.random() + Math.random() + Math.random() - 1.5) * 2 * rms * ratio * 1.6;
    if (Math.random() < clicks) k = (Math.random() < 0.5 ? -1 : 1) * rms * 9;
    n[i] += k; k *= 0.86;
  }
  const band = [['highpass', 300], ['lowpass', 3000]].map(([type, frequency]) => new BiquadFilterNode(ctx, { type, frequency }));
  const out = new GainNode(ctx, { gain: Math.min(1.6, 0.16 / rms) / Math.sqrt(1 + ratio * ratio) });
  const limit = new DynamicsCompressorNode(ctx, { threshold: -12, ratio: 12 });
  band[0].connect(band[1]).connect(out).connect(limit).connect(ctx.destination);
  const v = new AudioBufferSourceNode(ctx, { buffer: voice }), h = new AudioBufferSourceNode(ctx, { buffer: noise });
  const vg = new GainNode(ctx, { gain: Math.min(1, Math.max(0, sinadDb / 8)) });
  v.connect(vg).connect(band[0]); h.connect(band[0]);
  h.start(); v.start(ctx.currentTime + lead); live = [v, h]; h.onended = () => { if (live[1] === h) { live = []; onEnd?.(); } };
}
