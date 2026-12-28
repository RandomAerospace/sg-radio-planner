"""DVB-S2 over the link the planner predicts: how many frames survive, and how much data gets through.
  run.cmd python gnuradio\\dvbs2_link.py                          the channel last sent by the planner
  ... --channel gnuradio/examples/dvbs2_town.json                  a saved channel
  ... --best                                                       try MODCODs from fast to slow until one works
  ... --sweep -1 0 1                                               change the SNR by these dB
  ... --noise-only | --no-equaliser                                leave out the echoes, or the receiver's cure for them"""
import argparse, json, pathlib, sys, time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "blocks"))
import numpy as np
from gnuradio import gr, blocks
from planner_channel import planner_channel, load_channel
from dvbs2_receiver import Dvbs2, MODCOD, score

TABLE = pathlib.Path(__file__).resolve().parents[1] / "data/phy/tables.json"
NEED = {r["modcod"]: r["esn0_db"] for r in json.load(open(TABLE, encoding="utf-8"))["dvbs2"]} if TABLE.exists() else {}


def link(ch, modcod=None, frames=24, snr=None, offset=0.0, use_paths=True, equalise=True, seed=1, sps=2, code=None):
    phy = ch.get("phy", {}); modcod = modcod or phy.get("modcod", 4); roll = phy.get("rolloff", 0.2); rs = phy.get("symbol_rate") or ch["bw_hz"] / (1 + roll)
    c = code or Dvbs2(modcod); x, info = c.samples(frames, sps, roll, seed); tb = gr.top_block(); src = blocks.vector_source_c(x)
    pc = planner_channel(rs * sps, ch, offset, 1.0, use_paths, -1, snr, seed); out = blocks.vector_sink_c(); tb.connect(src, pc, out); tb.run()
    res = c.frames(np.array(out.data()), sps, roll, equalise=equalise, moving=ch.get("speed_kmh", 0) > 0 and use_paths); s = score(res, info, c.t); s["frames"] = frames; s["lost"] += frames - len(res)  # a frame never found is lost too
    fer = s["lost"] / frames; es = pc.snr_db + 10 * np.log10(ch["bw_hz"] / rs)
    return {"modcod": c.name, "esn0_db": round(float(es), 2), "needs_db": NEED.get(modcod), "mer_db": round(float(np.mean([np.mean(r.mer) for r in res])), 1) if res else None, **s, "fer": fer, "mbps": round(rs * c.efficiency() * (1 - fer) / 1e6, 3)}


def show(r): print(f"{r['modcod']:12} Es/N0 {r['esn0_db']:5.1f} dB (standard needs {r['needs_db']}) | after receiver {r['mer_db']} dB | bit errors before decoding {r['raw_ber']:.1e}, after {r['ber']:.1e} | lost {r['lost']} of {r['frames']} frames | {r['mbps']:.2f} Mbit/s", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); ap.add_argument("--channel", default="http://localhost:8317/api/channel"); ap.add_argument("--modcod", type=int); ap.add_argument("--frames", type=int, default=24)
    ap.add_argument("--sweep", type=float, nargs="*", default=[0.0]); ap.add_argument("--best", action="store_true"); ap.add_argument("--noise-only", action="store_true"); ap.add_argument("--no-equaliser", action="store_true"); a = ap.parse_args()
    ch = load_channel(a.channel); k = dict(frames=a.frames, use_paths=not a.noise_only, equalise=not a.no_equaliser); print(f"{ch['from']} to {ch['to']}, {ch['f_hz'] / 1e6:g} MHz, {ch['bw_hz'] / 1e6:g} MHz wide, SNR {ch['snr_db']} dB, {len(ch['paths'])} paths")
    if a.best:
        rs = ch["phy"].get("symbol_rate") or ch["bw_hz"] / (1 + ch["phy"].get("rolloff", 0.2)); es = ch["snr_db"] + 10 * np.log10(ch["bw_hz"] / rs)
        for m in sorted((m for m in range(1, len(MODCOD)) if NEED.get(m, 99) < es), key=lambda m: -NEED[m]):
            r = link(ch, m, **k); show(r)
            if r["lost"] == 0: break
        else: print("No MODCOD gets through")
    else:
        for o in a.sweep: show(link(ch, a.modcod, offset=o, **k))
