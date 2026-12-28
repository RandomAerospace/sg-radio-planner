"""DVB-S2 decoder against the standard's thresholds (EN 302 307-1, table 13, ideal receiver in noise), and what echoes do.   gnuradio/run.sh python tests/gnuradio_dvbs2.py"""
import sys, pathlib, time; R = pathlib.Path(__file__).resolve().parents[1] / "gnuradio"; sys.path.insert(0, str(R))
from dvbs2_link import link, show, NEED, load_channel, Dvbs2; import numpy as np
ch = load_channel(str(R / "examples/dvbs2_clear.json")); town = load_channel(str(R / "examples/dvbs2_town.json")); d = 10 * np.log10(ch["bw_hz"] / ch["phy"]["symbol_rate"]); bad = 0; t = time.time()
for m, grid in ((4, (-.4, -.1, .2, .5)), (13, (-.4, -.1, .2, .5))):
    c = Dvbs2(m); fer = []
    for g in grid: r = link(ch, m, 40, snr=NEED[m] + g - d, use_paths=False, equalise=False, code=c); show(r); fer.append(r["fer"])
    works = next((g for g, f in zip(grid, fer) if f == 0), None); ok = works is not None and works <= .5 and fer[0] > .5; bad += not ok; print("ok  " if ok else "FAIL", f"{c.name}: no frame of 40 lost from {works:+} dB relative to the standard's figure, mostly lost at {grid[0]} dB" if works is not None else "never error-free")
c = Dvbs2(4)
for eq in (False, True): r = link(town, 4, 16, equalise=eq, code=c); print("town echoes,", "with" if eq else "without", "equaliser:", end=" "); show(r)
bad += r["lost"] > 0; print(f"{time.time() - t:.0f} s,", "all passed" if not bad else f"{bad} FAILED"); sys.exit(bool(bad))
