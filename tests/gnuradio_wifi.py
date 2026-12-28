"""802.11 packet loss against SNR through the real gr-ieee802-11 receiver, in noise alone and down an example street.   gnuradio/run.sh python tests/gnuradio_wifi.py"""
import sys, pathlib, time; R = pathlib.Path(__file__).resolve().parents[1] / "gnuradio"; sys.path.insert(0, str(R))
from wifi_link import packets, link, RATES, load_channel; import numpy as np
IDEAL = {0: 0.86, 2: 3.89, 3: 6.37, 4: 9.63, 5: 12.72, 6: 17.02, 7: 18.31}  # ideal receiver, 1458 bytes, from data/phy/tables.json
street = load_channel(str(R / "examples/wifi_street.json")); bad = 0; t = time.time(); prev = -99
print("SNR in 20 MHz where 1 packet in 10 is lost, 1000-byte packets, dB")
for r, a in zip((0, 2, 3, 4, 5, 6, 7), (2, 4, 7, 10, 14, 18, 20)):
    sent = packets(r, 50, 1000); line = []
    for paths in (False, True):
        last = None; at = None
        for snr in np.arange(a, a + 21, 2.0):
            p = link(street, r, snr=float(snr), use_paths=paths, sent=sent)["per"]
            if p <= .1: at = snr if last is None or last[1] <= p else last[0] + 2 * (last[1] - .1) / (last[1] - p); break
            last = (snr, p)
        line.append(at)
    ok = line[0] is not None and line[0] > prev - .3 and -1 < line[0] - IDEAL[r] < 6.5; prev = line[0] or prev; bad += not ok; f = lambda v: "never" if v is None else f"{v:.1f}"; print("ok  " if ok else "FAIL", f"{RATES[r][0]:11} {RATES[r][2]:3} Mbit/s: noise only {f(line[0])}, street {f(line[1])}, ideal receiver {IDEAL[r]}", flush=True)
print(f"{time.time() - t:.0f} s,", "all passed" if not bad else f"{bad} FAILED"); sys.exit(bool(bad))
