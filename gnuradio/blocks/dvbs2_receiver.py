"""DVB-S2 receiver for the planner's tests: frame sync, channel estimate, equaliser, soft demapping and LDPC decoding (EN 302 307-1).

GNU Radio ships the transmitter only. Instead of copying the standard's tables, this reads them out of that transmitter: known bits go in,
and what comes out gives the parity-check matrix, the bit order, the constellation, the scrambling and the pilots.
Not included: BCH decoding (see `Result`), carrier and clock recovery (the channel block adds neither offset), short dummy frames, VCM."""
import numpy as np, numba as nb, pmt
from gnuradio import gr, blocks, dtv, filter as grf
from gnuradio.filter import firdes

RATE = dict(zip(("1/4", "1/3", "2/5", "1/2", "3/5", "2/3", "3/4", "4/5", "5/6", "8/9", "9/10"), range(11)))
MODCOD = [None] + [("QPSK", r) for r in RATE] + [("8PSK", r) for r in ("3/5", "2/3", "3/4", "5/6", "8/9", "9/10")] + [("16APSK", r) for r in ("2/3", "3/4", "4/5", "5/6", "8/9", "9/10")] + [("32APSK", r) for r in ("3/4", "4/5", "5/6", "8/9", "9/10")]
KBCH = {"1/4": 16008, "1/3": 21408, "2/5": 25728, "1/2": 32208, "3/5": 38688, "2/3": 43040, "3/4": 48408, "4/5": 51648, "5/6": 53840, "8/9": 57472, "9/10": 58192}
TBCH = {"2/3": 10, "5/6": 10, "8/9": 8, "9/10": 8}  # bits the outer code repairs; 12 for the others
ROLL = {0.35: dtv.RO_0_35, 0.25: dtv.RO_0_25, 0.2: dtv.RO_0_20}
N = 64800  # normal frames only


def pump(x, *chain):
    """Run an array through GNU Radio blocks"""
    x = np.asarray(x); tb = gr.top_block(); s = (blocks.vector_source_c if x.dtype.kind == "c" else blocks.vector_source_b)(x.astype("c8") if x.dtype.kind == "c" else x.astype("u1"))
    o = blocks.vector_sink_c() if chain[-1].output_signature().sizeof_stream_item(0) == 8 else blocks.vector_sink_b(); tb.connect(s, *chain, o); tb.run(); return np.array(o.data())


def tx_blocks(modcod, rolloff=0.2, ts_rate=1000000):
    """The standard's transmitter from GNU Radio, from transport stream bytes to symbols, one block per step"""
    m, r = MODCOD[modcod]; R = getattr(dtv, "C" + r.replace("/", "_")); M = getattr(dtv, "MOD_" + m); F = dtv.FECFRAME_NORMAL
    return [dtv.dvb_bbheader_bb(dtv.STANDARD_DVBS2, F, R, ROLL[round(rolloff, 2)], dtv.INPUTMODE_NORMAL, dtv.INBAND_OFF, 168, ts_rate), dtv.dvb_bbscrambler_bb(dtv.STANDARD_DVBS2, F, R), dtv.dvb_bch_bb(dtv.STANDARD_DVBS2, F, R),
            dtv.dvb_ldpc_bb(dtv.STANDARD_DVBS2, F, R, dtv.MOD_OTHER), dtv.dvbs2_interleaver_bb(F, R, M), dtv.dvbs2_modulator_bc(F, R, M, dtv.INTERPOLATION_OFF), dtv.dvbs2_physical_cc(F, R, M, dtv.PILOTS_ON, 0)]


def rrc(sps, rolloff, shift=0.0, span=20):
    """Root raised cosine with unit energy, delayed by `shift` samples"""
    t = (np.arange(-span * sps, span * sps + 1) - shift) / sps; a = rolloff
    with np.errstate(divide="ignore", invalid="ignore"): h = (np.sin(np.pi * t * (1 - a)) + 4 * a * t * np.cos(np.pi * t * (1 + a))) / (np.pi * t * (1 - (4 * a * t) ** 2))
    h = np.where(abs(t) < 1e-9, 1 - a + 4 * a / np.pi, np.where(abs(abs(4 * a * t) - 1) < 1e-7, a / np.sqrt(2) * ((1 + 2 / np.pi) * np.sin(np.pi / (4 * a)) + (1 - 2 / np.pi) * np.cos(np.pi / (4 * a))), h))
    return h / np.sqrt((h ** 2).sum())


@nb.njit(cache=True, fastmath=True, parallel=True)
def ldpc(llr, start, var, iters):
    """Layered normalised min-sum, one row of the matrix at a time. Positive = 0. Returns hard bits and iterations used (-1 = parity never satisfied)"""
    nf = llr.shape[0]; m = len(start) - 1; bits = np.zeros(llr.shape, np.uint8); used = np.full(nf, -1, np.int32)
    for f in nb.prange(nf):
        L = llr[f].copy(); R = np.zeros(len(var), np.float32); q = np.zeros(64, np.float32)
        for it in range(iters):
            for c in range(m):
                a, b = start[c], start[c + 1]; m1 = np.float32(1e9); m2 = np.float32(1e9); at = -1; neg = False
                for e in range(a, b):
                    v = L[var[e]] - R[e]; q[e - a] = v; w = abs(v); neg ^= v < 0
                    if w < m1: m2 = m1; m1 = w; at = e
                    elif w < m2: m2 = w
                for e in range(a, b):
                    v = q[e - a]; w = np.float32(0.8) * (m2 if e == at else m1); r = -w if neg ^ (v < 0) else w; R[e] = r; L[var[e]] = v + r
            good = True
            for c in range(m):
                p = 0
                for e in range(start[c], start[c + 1]): p ^= L[var[e]] < 0
                if p: good = False; break
            if good: used[f] = it + 1; break
        for i in range(llr.shape[1]): bits[f, i] = L[i] < 0
    return bits, used


class Result:
    """One received frame. ok = LDPC parity satisfied. bits = the K information bits (BBFRAME plus BCH parity)"""
    def __init__(s, **k): s.__dict__.update(k)


class Dvbs2:
    def __init__(self, modcod):
        self.modcod, (m, r) = modcod, MODCOD[modcod]; t = tx_blocks(modcod); a, b = map(int, r.split("/")); K = self.K = N * a // b; P = N - K; q = P // 360
        self.kbch, self.t, self.name = KBCH[r], TBCH.get(r, 12), f"{m} {r}"
        # Parity-check matrix: one 1-bit at the start of every group of 360; the encoder runs a sum along the parity bits, so take it apart
        x = np.zeros((K // 360, K), "u1"); x[np.arange(K // 360), np.arange(K // 360) * 360] = 1
        p = pump(x.ravel(), t[3]).reshape(-1, N)[:, K:]; d = p.copy(); d[:, 1:] ^= p[:, :-1]; g, row = np.nonzero(d); k = np.arange(360)
        rows = np.concatenate([((row[:, None] + k * q) % P).ravel(), np.arange(P), np.arange(1, P)]); cols = np.concatenate([(g[:, None] * 360 + k).ravel(), K + np.arange(P), K + np.arange(P - 1)])
        o = np.lexsort((cols, rows)); self.var = cols[o].astype("i4"); self.start = np.searchsorted(rows[o], np.arange(P + 1)).astype("i4")
        # Which code bit sits at which place of which symbol: send the bit numbers themselves, one binary digit per frame
        t = tx_blocks(modcod); idx = np.arange(N); s = pump(np.concatenate([(idx >> i & 1) for i in range(16)]), t[4]).reshape(16, -1).astype("i8"); self.m = N // s.shape[1]
        self.order = np.stack([sum((s[i] >> (self.m - 1 - j) & 1) << i for i in range(16)) for j in range(self.m)], 1)
        n = N // self.m; self.points = pump(np.resize(np.arange(2 ** self.m), n), t[5])[:2 ** self.m]
        # Physical frame: header, pilots every 1440 symbols, and the scrambling, from a frame of ones
        two = pump(np.ones(n * 2, complex), t[6]); assert not two[1::2].any(); self.ref = two[::2]  # the block puts a zero after every symbol
        L = self.L = len(self.ref) // 2; self.ref = self.ref[:L]
        k = np.arange(L - 90); block = k % 1476; self.known = np.concatenate([np.ones(90, bool), block >= 1440]); self.data = np.flatnonzero(~self.known); assert len(self.data) == n, (len(self.data), n)
        self.first = [0] + [90 + 1440 + 1476 * i for i in range((self.known.sum() - 90) // 36)]  # where each known stretch starts

    def efficiency(self): return (self.kbch - 80) / self.L  # user bits per symbol, with pilots and the frame header taken off

    def samples(self, frames, sps=2, rolloff=0.2, seed=1):
        """Transmit whole frames of a random transport stream: baseband samples of mean power 1, and the true K bits of every frame"""
        n = (frames + 1) * self.kbch // 8 // 188 + 2; ts = np.random.default_rng(seed).integers(0, 256, (n, 188), "u1"); ts[:, 0] = 0x47
        t = tx_blocks(self.modcod, rolloff); info = pump(ts.ravel(), *t[:3]); info = info[:len(info) // self.K * self.K].reshape(-1, self.K)[:frames]; t = tx_blocks(self.modcod, rolloff)
        s = pump(info.ravel(), *t[3:])[::2]; h = rrc(sps, rolloff) * np.sqrt(sps); s = np.concatenate([s, np.zeros(200)])
        return pump(s, grf.interp_fir_filter_ccf(sps, h.tolist())), info

    def frames(self, x, sps=2, rolloff=0.2, iters=50, equalise=True, moving=False, start=None):
        """Find and decode every whole frame in the samples. Returns a list of Result"""
        ref, L = self.ref, self.L; head = np.conj(ref[:90]); best = None; X = None
        for ph in range(sps):
            for frac in (0, .25, .5, .75):  # matched filter at quarter-sample steps
                n = len(x); f = np.fft.fft(rrc(sps, rolloff, frac), n + 40 * sps); X = np.fft.fft(x, n + 40 * sps) if X is None else X; y = np.fft.ifft(X * f)[20 * sps + ph:20 * sps + n:sps] / np.sqrt(sps)
                c = abs(np.correlate(y[:min(len(y), 4 * L)], np.conj(head), "valid")) ** 2; z = c[:len(c) // L * L].reshape(-1, L).sum(0) if len(c) >= L else c; i = int(z.argmax())
                if best is None or z[i] > best[0]: best = (z[i], i, y)
        if best is None: return []
        _, i, y = best; out = []; llr = []
        while i + L <= len(y):
            s, var = self._equalise(y, i, equalise, moving); r = s[self.data] * np.conj(ref[self.data]) / abs(ref[self.data]) ** 2
            d = -abs(r[:, None] - self.points) ** 2 / var; l = np.empty(N, "f4"); lab = np.arange(2 ** self.m)
            for j in range(self.m): one = (lab >> (self.m - 1 - j) & 1).astype(bool); l[self.order[:, j]] = np.logaddexp.reduce(d[:, ~one], 1) - np.logaddexp.reduce(d[:, one], 1)
            llr.append(np.clip(l, -30, 30)); near = self.points[abs(r[:, None] - self.points).argmin(1)]; out.append(Result(at=i, mer=-10 * np.log10(var), mer_blind=-10 * np.log10((abs(r - near) ** 2).mean()), symbols=r)); i += L
        if not out: return []
        llr = np.array(llr); bits, used = ldpc(llr, self.start, self.var, iters)
        for o, b, u, l in zip(out, bits, used, llr): o.bits, o.ok, o.iters, o.raw = b[:self.K], u > 0, int(u), (l < 0)[:self.K].astype("u1")
        return out

    def _equalise(self, y, i, equalise, moving):
        """Known symbols (header and pilots) give the channel. Returns the frame's symbols scaled to the constellation, and the noise per symbol"""
        ref, L, kn = self.ref, self.L, self.known; pre, post = (4, 10) if equalise else (0, 0)
        if equalise and not moving:
            rows = np.concatenate([np.arange(a + post, a + (90 if a == 0 else 36) - pre) for a in self.first]); A = ref[rows[:, None] - np.arange(-pre, post + 1)]; b = np.take(y, i + rows, mode="clip")
            h, *_ = np.linalg.lstsq(A, b, rcond=None); s2 = max(1e-6, (abs(b - A @ h) ** 2).sum() / max(1, len(b) - len(h))); keep = abs(h) ** 2 > 6 * s2 / len(b); keep[pre] = True; h = np.where(keep, h, 0)
            pad = 256; z = np.zeros(L + 2 * pad, complex); a, e = max(0, i - pad), min(len(y), i + L + pad); z[a - i + pad:e - i + pad] = y[a:e]; k = np.zeros(len(z), complex); k[np.arange(-pre, post + 1)] = h; H = np.fft.fft(k)
            W = np.conj(H) / (abs(H) ** 2 + s2); g = (W * H).real.mean(); return np.fft.ifft(np.fft.fft(z) * W)[pad:pad + L] / g, max(1e-4, (1 - g) / g)
        s = y[i:i + L]; spans = [(a, a + (90 if a == 0 else 36)) for a in self.first]
        if moving: mid = [(a + b) / 2 for a, b in spans]; g = np.array([(s[a:b] * np.conj(ref[a:b])).mean() for a, b in spans]); t = np.arange(L); g = np.interp(t, mid, g.real) + 1j * np.interp(t, mid, g.imag)
        else: g = np.full(L, (s[kn] * np.conj(ref[kn])).mean())
        n0 = (abs(s[kn] - g[kn] * ref[kn]) ** 2).mean() * (1.0 if moving else kn.sum() / (kn.sum() - 1)); return s / g, np.maximum(1e-4, n0 / np.maximum(abs(g[self.data]) ** 2, 1e-9))[:, None] if moving else max(1e-4, n0 / abs(g[0]) ** 2)


def score(results, info, t):
    """Compare with what was sent. A frame counts as good if at most t bits are wrong after LDPC: that is what the BCH code (not run here) would repair"""
    bad = np.array([min(int((r.bits ^ f).sum()) for f in info) for r in results]); raw = np.array([min(int((r.raw ^ f).sum()) for f in info) for r in results]); K = info.shape[1]
    return {"frames": len(results), "lost": int((bad > t).sum()), "ber": float(bad[bad > t].sum() / (K * max(1, len(bad)))), "raw_ber": float(raw.mean() / K), "bch_used": int(((bad > 0) & (bad <= t)).sum())}


class dvbs2_receiver(gr.sync_block):
    """Receiver for GNU Radio Companion. Needs whole samples per symbol. Every `every` frames it reports on the message port `stats`, and sends the symbols of the last frame to `symbols`."""
    def __init__(self, modcod=4, samp_per_sym=2, rolloff=0.2, symbol_rate=1666667.0, equalise=True, moving=False, every=8):
        gr.sync_block.__init__(self, "DVB-S2 receiver", [np.complex64], None); self.c = Dvbs2(modcod); self.a = (samp_per_sym, rolloff, 50, equalise, moving); self.rate, self.every = symbol_rate, every
        self.buf, self.size, self.total, self.good = [], 0, 0, 0; self.need = int((every + 1.1) * self.c.L) * samp_per_sym
        for p in ("stats", "symbols"): self.message_port_register_out(pmt.intern(p))

    def work(self, input_items, output_items):
        x = input_items[0]; self.buf.append(x.copy()); self.size += len(x)
        if self.size >= self.need:
            b = np.concatenate(self.buf); r = self.c.frames(b, *self.a); used = (r[-1].at + self.c.L - 8) * self.a[0] if r else len(b) // 2; self.buf = [b[max(0, used):]]; self.size = len(self.buf[0])
            if r:
                g = int(sum(q.ok for q in r)); self.total += len(r); self.good += g; now = g / len(r) * self.rate * self.c.efficiency() / 1e6
                m = {"modcod": self.c.name, "mer_db": round(float(np.mean([np.mean(q.mer) for q in r])), 1), "frames_ok": f"{g}/{len(r)}", "frame_error_rate": round(float(1 - self.good / self.total), 4), "throughput_mbps": round(float(now), 3)}
                print(m, flush=True); self.message_port_pub(pmt.intern("stats"), pmt.to_pmt(m)); s = r[-1].symbols[:2000].astype("c8"); self.message_port_pub(pmt.intern("symbols"), pmt.cons(pmt.PMT_NIL, pmt.init_c32vector(len(s), s.tolist())))
        return len(x)


class dvbs2_source(gr.hier_block2):
    """Test transmitter: an endless random transport stream through GNU Radio's DVB-S2 blocks, 2 samples per symbol, mean power 1"""
    def __init__(self, modcod=4, rolloff=0.2):
        gr.hier_block2.__init__(self, "DVB-S2 test source", gr.io_signature(0, 0, 0), gr.io_signature(1, 1, 8)); ts = np.random.default_rng(1).integers(0, 256, (4000, 188), "u1"); ts[:, 0] = 0x47
        self.connect(blocks.vector_source_b(ts.ravel(), True), *tx_blocks(modcod, rolloff), grf.fft_filter_ccc(1, (rrc(2, rolloff) * np.sqrt(2)).astype("c8").tolist()), self)
