"""Planner channel: what the radio planner predicts between two stations, as a GNU Radio block (complex in, complex out)."""
import json, pathlib, urllib.request
import numpy as np
from gnuradio import gr

HALF = 16  # samples each side of the band-limited delay; also the block's fixed latency
C = 299792458.0


def load_channel(source):
    """source: a file name, an http address, or an already loaded channel"""
    if isinstance(source, dict): ch = source
    elif str(source).startswith("http"):
        with urllib.request.urlopen(source, timeout=5) as r: ch = json.load(r)
    else:
        f = pathlib.Path(source); f = f if f.exists() else pathlib.Path(__file__).resolve().parents[2] / source  # Companion may start elsewhere
        with open(f, encoding="utf-8") as f: ch = json.load(f)
    if ch.get("version") != 1: raise ValueError("not a version 1 planner channel")
    if not ch.get("paths"): raise ValueError("this channel has no traced paths: the link is dead, or rays were not traced")
    return ch


class planner_channel(gr.sync_block):
    """
    samp_rate      samples per second
    source         file, or http://localhost:8317/api/channel
    snr_offset     dB added to the predicted SNR, for sweeps
    input_power    mean power of the incoming signal while it is transmitting
    use_paths      False = noise only (no echoes), to separate the two effects
    speed          km/h for fading; negative = take speed_kmh from the channel
    snr            fixes the SNR in dB; None = the planner's
    Noise is white over samp_rate and set so that the SNR inside bw_hz is the predicted one. Without motion the echoes are scaled so
    that their combined gain averaged over bw_hz is exactly 1. With motion the path powers add to 1, so the SNR holds as an average over fades.
    """
    def __init__(self, samp_rate=2e6, source="http://localhost:8317/api/channel", snr_offset=0.0, input_power=1.0, use_paths=True, speed=-1.0, snr=None, seed=1):
        gr.sync_block.__init__(self, "Planner channel", [np.complex64], [np.complex64])
        self.fs, self.source, self.offset, self.power, self.use_paths, self.speed, self.fixed = float(samp_rate), source, float(snr_offset), float(input_power), use_paths, speed, snr
        self.rng, self.seed, self.t = np.random.default_rng(seed), seed, 0
        self.reload()

    # ----- settings that can change while running -----
    def reload(self, *_):
        self.ch = load_channel(self.source); self._design()
    def set_snr_offset(self, v): self.offset = float(v); self._noise()
    def set_snr(self, v): self.fixed = v; self._noise()
    def set_input_power(self, v): self.power = float(v); self._noise()
    def set_speed(self, v): self.speed = v; self._design()
    def set_use_paths(self, v): self.use_paths = v; self._design()
    def set_source(self, v): self.source = v; self.reload()

    @property
    def snr_db(self): return (self.ch["snr_db"] if self.fixed is None else self.fixed) + self.offset

    def _noise(self):
        self.sigma = np.sqrt(self.power * 10 ** (-self.snr_db / 10) * self.fs / self.ch["bw_hz"] / 2)  # per real and imaginary part

    def _design(self):
        P = self.ch["paths"] if self.use_paths else [{"delay_ns": 0, "gain_db": 0, "phase_rad": 0}]
        d = np.array([p["delay_ns"] for p in P], float) * 1e-9 * self.fs; d -= d.min()
        if d.max() > 20000: raise ValueError("echoes too late for this sample rate")
        g = np.array([10 ** (p["gain_db"] / 20) * np.exp(1j * p["phase_rad"]) for p in P]); g /= np.sqrt((abs(g) ** 2).sum())
        n = np.arange(2 * HALF + 1 + int(np.ceil(d.max()))); x = n[None] - HALF - d[:, None]
        w = np.where(abs(x) <= HALF, np.i0(8.0 * np.sqrt(np.clip(1 - (x / HALF) ** 2, 0, 1))) / np.i0(8.0), 0)
        self.each = np.sinc(x) * w * g[:, None]  # one row of filter taps per path
        v = (self.speed if self.speed >= 0 else self.ch.get("speed_kmh", 0)) / 3.6; fd = v / C * self.ch["f_hz"]
        # The planner sends no arrival angles, so each path gets its own at random, evenly round the circle
        self.dop = fd * np.cos(np.random.default_rng(self.seed + 100).uniform(0, 2 * np.pi, len(P))) if fd and self.use_paths else None
        if self.dop is None:
            f = np.linspace(-.5, .5, 257) * min(self.ch["bw_hz"], self.fs); h = self.each.sum(0)
            H = np.exp(-2j * np.pi * f[:, None] / self.fs * n) @ h; self.each = self.each / np.sqrt((abs(H) ** 2).mean())
        self.taps = self.each.sum(0); self.step = max(64, int(self.fs / (64 * fd))) if self.dop is not None else 0
        self.set_history(len(n)); self._noise()

    def work(self, input_items, output_items):
        x, y = input_items[0], output_items[0]; n = len(y); L = self.each.shape[1]
        if len(x) < n + L - 1: x = np.concatenate([np.zeros(n + L - 1 - len(x), "c8"), x])  # the filter grew after a reload
        x = x[-(n + L - 1):]
        if self.dop is None: y[:] = np.convolve(x, self.taps, "valid")
        else:
            for a in range(0, n, self.step):
                # Echo phases at both ends of a short stretch, faded across it: stepping them would leave spurs
                b = min(n, a + self.step); h = np.exp(2j * np.pi * self.dop[None] * (np.array([[self.t + a], [self.t + b]]) / self.fs)) @ self.each; u = np.arange(b - a) / (b - a)
                y[a:b] = np.convolve(x[a:b + L - 1], h[0], "valid") * (1 - u) + np.convolve(x[a:b + L - 1], h[1], "valid") * u
        self.t += n; y += (self.rng.standard_normal((n, 2)) * self.sigma).astype("f4").view("c8")[:, 0]
        return n
