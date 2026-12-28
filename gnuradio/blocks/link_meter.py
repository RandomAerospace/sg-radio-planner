"""Counts 802.11 frames sent and received, and prints packet error rate"""
import pmt
from gnuradio import gr

class link_meter(gr.basic_block):
    def __init__(self, every=50):
        gr.basic_block.__init__(self, "Link meter", None, None); self.every, self.n, self.got = every, 0, 0
        for p, h in (("sent", self.on_sent), ("received", self.on_received)): self.message_port_register_in(pmt.intern(p)); self.set_msg_handler(pmt.intern(p), h)
        self.message_port_register_out(pmt.intern("stats"))

    def on_sent(self, m):
        self.n += 1
        if self.n % self.every == 0:
            r = {"packets": self.every, "received": self.got, "packet_error_rate": round(max(0, 1 - self.got / self.every), 3)}; self.got = 0
            print(r, flush=True); self.message_port_pub(pmt.intern("stats"), pmt.to_pmt(r))
    def on_received(self, m):
        self.got += 1  # the decoder has already checked the CRC
