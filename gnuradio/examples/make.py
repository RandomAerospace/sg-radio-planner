"""Writes the example channels. They are invented, not measured."""
import json, pathlib, math
H = pathlib.Path(__file__).parent
def ch(name, f, bw, mode, phy, snr, paths, speed=0):
    noise = -174 + 10 * math.log10(bw) + 5; json.dump({"version": 1, "from": "A", "to": "B", "f_hz": f, "bw_hz": bw, "mode": mode, "phy": phy, "tx_dbm": 30, "noise_dbm": round(noise, 1), "rx_dbm": round(noise + snr, 1), "snr_db": snr, "speed_kmh": speed,
        "paths": [{"delay_ns": d, "gain_db": g, "phase_rad": p, "kinds": k} for d, g, p, k in paths]}, open(H / f"{name}.json", "w"), indent=1)
D = {"modcod": 4, "rolloff": 0.2, "symbol_rate": 1666667}
ch("dvbs2_clear", 1.28e9, 2e6, "dvbs2", D, 8.0, [(0, -110, 0, []), (180, -128, 1.9, ["reflection"])])
ch("dvbs2_town", 1.28e9, 2e6, "dvbs2", D, 8.0, [(0, -118, 0.3, ["diffraction"]), (350, -121, 2.1, ["reflection"]), (900, -124, -1.2, ["reflection"]), (1700, -130, 0.7, ["reflection", "reflection"])])
ch("wifi_street", 5.8e9, 2e7, "wifi", {"mcs": 3}, 22.0, [(0, -85, 0, []), (45, -93, 2.2, ["reflection"]), (130, -99, -0.6, ["reflection"]), (260, -106, 1.4, ["reflection", "reflection"])])
