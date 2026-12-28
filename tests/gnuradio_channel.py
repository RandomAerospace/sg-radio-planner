"""Is the Planner channel block right? Impulse and frequency response, SNR, fading, and QPSK errors against theory.   gnuradio/run.sh python tests/gnuradio_channel.py"""
import sys, pathlib, math; import numpy as np
R = pathlib.Path(__file__).resolve().parents[1] / "gnuradio"; sys.path.insert(0, str(R / "blocks"))
from gnuradio import gr, blocks
from planner_channel import planner_channel, load_channel, HALF
bad = 0
def check(name, got, want, tol):
    global bad; ok = abs(got - want) <= tol; bad += not ok; print(f"{'ok  ' if ok else 'FAIL'} {name}: {got:.4g}, expected {want:.4g} +- {tol:.2g}")
def run(x, **k):
    tb = gr.top_block(); s = blocks.vector_source_c(x.astype("c8")); c = planner_channel(**k); o = blocks.vector_sink_c(); tb.connect(s, c, o); tb.run(); return np.array(o.data()), c
for name, fs in (("dvbs2_town", 8e6), ("wifi_street", 40e6)):
    f = str(R / f"examples/{name}.json"); ch = load_channel(f); N = 4096; x = np.zeros(N, complex); x[100] = 1; h, c = run(x, samp_rate=fs, source=f, snr=200)
    d = np.array([p["delay_ns"] for p in ch["paths"]]) * 1e-9; g = np.array([10 ** (p["gain_db"] / 20) * np.exp(1j * p["phase_rad"]) for p in ch["paths"]])
    q = np.fft.fftfreq(N, 1 / fs); m = abs(q) < .4 * fs; want = np.exp(-2j * np.pi * q[:, None] * (d + (100 + HALF) / fs)) @ g; got = np.fft.fft(h)
    band = abs(q) <= ch["bw_hz"] / 2; want /= np.sqrt((abs(want[band]) ** 2).mean()); check(f"{name}: worst response error over 80% of the sample rate, dB (45 below the signal or better)", max(-45, 20 * math.log10(abs(got - want)[m].max())), -45, 0)
    n = 400000; r = np.random.default_rng(3); X = np.fft.fft(r.standard_normal(n) + 1j * r.standard_normal(n)); w = np.fft.fftfreq(n, 1 / fs); X[abs(w) > ch["bw_hz"] / 2] = 0; s = np.fft.ifft(X); s /= np.sqrt((abs(s) ** 2).mean())
    for off in (0, -10):
        y, _ = run(s, samp_rate=fs, source=f, snr_offset=off); clean, _ = run(s, samp_rate=fs, source=f, snr=200); e = np.fft.fft(y - clean); e[abs(w) > ch["bw_hz"] / 2] = 0
        check(f"{name}: SNR in {ch['bw_hz'] / 1e6:g} MHz, dB", 10 * math.log10((abs(clean) ** 2).sum() / (abs(np.fft.ifft(e)) ** 2).sum()), ch["snr_db"] + off, .2)
f = str(R / "examples/dvbs2_town.json"); y, c = run(np.ones(800000, complex), samp_rate=2e5, source=f, snr=200, speed=60); fd = 60 / 3.6 / 299792458 * 1.28e9
S = abs(np.fft.fft(y[1000:] * np.hanning(len(y) - 1000))) ** 2; w = np.fft.fftfreq(len(y) - 1000, 1 / 2e5); check("fading at 60 km/h: share of power within the largest Doppler shift", S[abs(w) <= fd + 2].sum() / S.sum(), 1, .001); check("fading: mean power, dB", 10 * math.log10((abs(y[1000:]) ** 2).mean()), 0, .6)
r = np.random.default_rng(1)
for snr in (4, 7, 9.5):
    b = r.integers(0, 2, (2, 2000000)); s = ((1 - 2 * b[0]) + 1j * (1 - 2 * b[1])) / math.sqrt(2); y, _ = run(s, samp_rate=2e6, source=str(R / "examples/dvbs2_clear.json"), snr=snr, use_paths=False); y = y[HALF:]; k = len(y)
    ber = ((y.real < 0) != b[0][:k]).mean() / 2 + ((y.imag < 0) != b[1][:k]).mean() / 2; th = math.erfc(math.sqrt(10 ** (snr / 10) / 2)) / 2; check(f"QPSK bit errors at {snr} dB", ber, th, max(.03 * th, 4 * math.sqrt(th / 4e6)))
print("channel block:", "all passed" if not bad else f"{bad} FAILED"); sys.exit(bool(bad))
