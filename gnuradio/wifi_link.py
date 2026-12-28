"""802.11 over the link the planner predicts, with the gr-ieee802-11 transceiver: real frames, real decoding, checked by their own CRC.
  run.cmd python gnuradio\\wifi_link.py                       the channel last sent by the planner
  ... --channel gnuradio/examples/wifi_street.json --all       every data rate
  ... --sweep -4 -2 0 2                                        change the SNR by these dB
This module speaks 802.11a/g/p. Its eight rates use the same modulation as 802.11n one-stream rates, but no 5/6 code: n's MCS 7 is tried as 64-QAM 3/4."""
import argparse, pathlib, sys, time, zlib, struct
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "blocks"))
import numpy as np, pmt
from gnuradio import gr, blocks
import ieee802_11 as w
from wifi_phy_hier import wifi_phy_hier
from planner_channel import planner_channel, load_channel

RATES = [("BPSK 1/2", w.BPSK_1_2, 6), ("BPSK 3/4", w.BPSK_3_4, 9), ("QPSK 1/2", w.QPSK_1_2, 12), ("QPSK 3/4", w.QPSK_3_4, 18), ("16-QAM 1/2", w.QAM16_1_2, 24), ("16-QAM 3/4", w.QAM16_3_4, 36), ("64-QAM 2/3", w.QAM64_2_3, 48), ("64-QAM 3/4", w.QAM64_3_4, 54)]
FROM_MCS = [0, 2, 3, 4, 5, 6, 7, 7]  # 802.11n MCS to the rate with the same modulation and code


class collect(gr.basic_block):
    def __init__(self): gr.basic_block.__init__(self, "collect", None, None); self.got = []; self.message_port_register_in(pmt.intern("in")); self.set_msg_handler(pmt.intern("in"), self.take); self.message_port_register_out(pmt.intern("out"))
    def take(self, m): self.got.append(bytes(pmt.u8vector_elements(pmt.cdr(m))))


def packets(rate, n, size, seed=1):
    """n numbered frames as samples at one sample per hertz: list of arrays, and the frames themselves"""
    while -(22 + 8 * size) % (RATES[rate][2] * 4) < 16: size -= 1  # gr-ieee802-11 garbles the last bits of a frame that ends almost flush with a symbol
    r = np.random.default_rng(seed); out = []
    for i in range(n): b = bytes([0x08, 0, 0, 0]) + b"\x42" * 18 + struct.pack("<H", (i % 4096) << 4) + r.integers(0, 256, size - 28, "u1").tobytes(); out.append(b + struct.pack("<I", zlib.crc32(b)))
    tb = gr.top_block(); p = wifi_phy_hier(bandwidth=20e6, encoding=RATES[rate][1]); z = blocks.null_source(8); h = blocks.head(8, 1); s = blocks.vector_sink_c(); c = collect(); tb.connect(z, h, p, s); tb.msg_connect(c, "out", p, "mac_in"); tb.start(); seen = 0; t0 = time.time()
    for b in out: c.message_port_pub(pmt.intern("out"), pmt.cons(pmt.PMT_NIL, pmt.init_u8vector(len(b), list(b))))
    while len([t for t in s.tags() if pmt.symbol_to_string(t.key) == "packet_len"]) < n and time.time() - t0 < 60: time.sleep(.05)
    last = -1
    while len(s.data()) != last: last = len(s.data()); time.sleep(.3)
    tb.stop(); tb.wait(); x = np.array(s.data()); T = sorted((t.offset, pmt.to_long(t.value)) for t in s.tags() if pmt.symbol_to_string(t.key) == "packet_len"); return [x[a:a + k] for a, k in T], out


def link(ch, rate=None, n=100, size=1000, offset=0.0, snr=None, use_paths=True, sent=None, seed=1, chan_est=w.LS):
    if rate is None: rate = FROM_MCS[min(7, max(0, ch.get("phy", {}).get("mcs", 0)))]
    X, frames = sent or packets(rate, n, size); fs = ch["bw_hz"]; gap = np.zeros(400, complex); power = np.mean([(abs(x) ** 2).mean() for x in X]); x = np.concatenate([np.zeros(2000)] + [q for p in X for q in (p, gap)] + [np.zeros(60000)])
    tb = gr.top_block(); src = blocks.vector_source_c(x.astype("c8")); pc = planner_channel(fs, ch, offset, power, use_paths, -1, snr, seed); rx = wifi_phy_hier(bandwidth=fs, frequency=ch["f_hz"], chan_est=chan_est); sink = blocks.null_sink(8); c = collect()
    tb.connect(src, pc, rx, sink); tb.msg_connect(rx, "mac_out", c, "in"); tb.start(); last = None; still = 0
    while still < 4:  # finished when neither samples nor frames have moved for a second
        time.sleep(.25); now = (pc.nitems_written(0), len(c.got)); still = still + 1 if now == last else 0; last = now
    tb.stop(); tb.wait(); ok = len({f[:-4] for f in frames} & {g[:len(f) - 4] for g in c.got for f in frames[:1]}); per = 1 - ok / len(frames); air = np.mean([len(p) for p in X]) / fs
    return {"rate": RATES[rate][0], "snr_db": round(pc.snr_db, 2), "sent": len(frames), "ok": ok, "per": per, "phy_mbps": RATES[rate][2] * fs / 20e6, "mbps": round(ok / len(frames) * (len(frames[0]) - 28) * 8 / (air + 101.5e-6 * 20e6 / fs) / 1e6, 2)}


def show(r): print(f"{r['rate']:11} SNR {r['snr_db']:5.1f} dB | {r['sent'] - r['ok']} of {r['sent']} packets lost ({r['per']:.0%}) | {r['phy_mbps']:g} Mbit/s on air, about {r['mbps']:.1f} Mbit/s of data", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); ap.add_argument("--channel", default="http://localhost:8317/api/channel"); ap.add_argument("--rate", type=int, help="0 to 7"); ap.add_argument("--all", action="store_true"); ap.add_argument("--packets", type=int, default=100); ap.add_argument("--size", type=int, default=1000); ap.add_argument("--sweep", type=float, nargs="*", default=[0.0]); ap.add_argument("--noise-only", action="store_true"); a = ap.parse_args()
    ch = load_channel(a.channel); print(f"{ch['from']} to {ch['to']}, {ch['f_hz'] / 1e6:g} MHz, {ch['bw_hz'] / 1e6:g} MHz wide, SNR {ch['snr_db']} dB, {len(ch['paths'])} paths")
    for rate in range(8) if a.all else [a.rate if a.rate is not None else FROM_MCS[min(7, ch.get("phy", {}).get("mcs", 0))]]:
        sent = packets(rate, a.packets, a.size)
        for o in a.sweep: show(link(ch, rate, offset=o, use_paths=not a.noise_only, sent=sent))
