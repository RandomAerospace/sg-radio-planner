"""Local server: the web app, GPU ray tracing and satellite orbit data.  uv run python server.py [--port 8317]"""
import argparse, collections, datetime, gzip, json, math, pathlib, re, threading, time, traceback, urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import numpy as np
import requests

ROOT = pathlib.Path(__file__).resolve().parent
REGIONS = json.load(open(ROOT / "pipeline/regions.json"))
CACHE = ROOT / "data/cache"; CACHE.mkdir(parents=True, exist_ok=True)
rt = {"state": "loading", "detail": "Starting the ray tracer"}


# ---------- windows of the map (docs/ISLAND.md) ----------
SIDE = {1: (3200, 3200), 2: (5000, 3000)}  # largest window, in cells
LAYERS = {"dtm": "<i2", "bld": "<i2", "can": "<i2", "cb": "<i2", "bid": "<i4"}


def grid_info(region):
    if region not in REGIONS: raise ValueError("unknown region")
    e0, n0, e1, n1 = REGIONS[region]["svy21"]; cell = REGIONS[region]["cell"]; return {"e0": e0, "n1": n1, "cell": cell, "w": (e1 - e0) // cell, "h": (n1 - n0) // cell}


def window(region, q):
    """A checked window. None stands for the whole region at full detail, if it is small enough"""
    m = grid_info(region)
    if q is None: q = dict(c0=0, r0=0, w=m["w"], h=m["h"], step=1)
    if not isinstance(q, dict): raise ValueError("bad window")
    if any(isinstance(q.get(k), bool) or not re.fullmatch(r"\d{1,6}", str(q.get(k))) for k in ("c0", "r0", "w", "h", "step")): raise ValueError("a window needs whole numbers c0, r0, w, h, step")
    q = {k: int(q[k]) for k in ("c0", "r0", "w", "h", "step")}; k = q["step"]
    if k not in SIDE: raise ValueError("step must be 1 or 2")
    if q["c0"] % 8 or q["r0"] % 8 or q["w"] % 4 or q["h"] % 4: raise ValueError("c0 and r0 must be multiples of 8, w and h multiples of 4")
    if not (40 <= q["w"] <= SIDE[k][0] and 40 <= q["h"] <= SIDE[k][1]): raise ValueError(f"w and h must be 40 to {SIDE[k][0]} and 40 to {SIDE[k][1]} at step {k}")
    if q["c0"] + q["w"] * k > m["w"] or q["r0"] + q["h"] * k > m["h"]: raise ValueError("the window reaches outside the region")
    return q


def trees(region, q):
    """Trees of a window: metres east and south of its north-west corner, crown radius, clear trunk, height"""
    d = ROOT / "data/rt" / region; m = grid_info(region); i = json.loads((d / "trees_idx.json").read_text()); t = i["tile_m"]
    e, n = m["e0"] + q["c0"] * m["cell"], m["n1"] - q["r0"] * m["cell"]; w, h = (q[k] * q["step"] * m["cell"] for k in "wh"); a = np.load(d / "trees.npy", mmap_mode="r"); out = [np.zeros((0, 5), "f4")]
    c0, c1 = max(0, int((e - i["e0"]) // t)), min(i["cols"] - 1, int((e + w - i["e0"]) // t))
    for r in range(max(0, int((i["n1"] - n) // t)), min(i["rows"] - 1, int((i["n1"] - n + h) // t)) + 1):
        out.append(a[i["start"][r * i["cols"] + c0]:i["start"][r * i["cols"] + c1 + 1]])
    # Only copy once before translating. Test inclusion in the original coordinates
    # so rounding a distant tree's local offset cannot move it across the boundary.
    p = np.concatenate(out, dtype="<f4")
    x, y = p[:, 0], p[:, 1]
    keep = (x >= e) & (x < e + w) & (y <= n) & (y > n - h)
    if not keep.all(): p = p[keep]
    p[:, 0] -= e
    p[:, 1] = n - p[:, 1]
    return p


SCENES, KEEP = collections.OrderedDict(), 12e6  # last used at the end; map cells kept on the graphics card: a pilot is 2.2 million, a 16 km window 10, the island 15


def scene(region, win):
    """The ray tracing scene of a window, built when first asked for. Call it with raytrace.GPU held"""
    from raytrace import RayScene
    d = ROOT / "data/rt" / region
    files = ["buildings.npz", *(f"{layer}{suffix}.npy" for layer in ("dtm", "bld", "can", "cb") for suffix in ("", "10"))]
    stamp = tuple((d / n).stat().st_mtime_ns for n in files)
    key = region, *win.values(), stamp
    if key not in SCENES:
        for k in [k for k in SCENES if k[0] == region and k[-1] != stamp]: SCENES.pop(k).close()
        size = win["w"] * win["h"]
        while SCENES and size + sum(s.W * s.H for s in SCENES.values()) > KEEP: SCENES.popitem(last=False)[1].close()
        SCENES[key] = RayScene(region, win)
    SCENES.move_to_end(key); return SCENES[key]


def warm(region):
    """Compile the ray tracing programs on a small window, so the first map is quick"""
    try:
        import raytrace
        m = grid_info(region); q = window(region, dict(c0=m["w"] // 2 // 8 * 8 - 160, r0=m["h"] // 2 // 8 * 8 - 160, w=320, h=320, step=1))
        with raytrace.GPU: s = scene(region, q); s.coverage(433.5, {"e": s.e0 + 800, "n": s.n0 + 800, "z": 120}, samples=1e6)
        rt.update(state="ready", detail="NVIDIA Sionna RT")
    except Exception as e:
        traceback.print_exc(); rt.update(state="unavailable", detail=f"{type(e).__name__}: {e}"[:200]); return
    for r in REGIONS:  # read ahead, so the first island map does not wait for it
        try:
            if (ROOT / "data/rt" / r / "buildings.npz").exists(): raytrace.Buildings(r)
        except Exception: traceback.print_exc()  # for example while it is being built


def cached(name, url, hours):
    """Download at most every `hours`; fall back to the last good copy when offline."""
    p = CACHE / name
    if not p.exists() or time.time() - p.stat().st_mtime > hours * 3600:
        try:
            r = requests.get(url, timeout=25, headers={"User-Agent": "radio-planner/1.0"}); r.raise_for_status()
            if len(r.content) > 200: p.write_bytes(r.content)
        except requests.RequestException as e:
            print("satellite data:", e)
    return p


def satellites():
    tle = cached("amateur.tle", "https://celestrak.org/NORAD/elements/gp.php?GROUP=amateur&FORMAT=tle", 6)
    trx = cached("transmitters.json", "https://db.satnogs.org/api/transmitters/?format=json&alive=true&service=Amateur", 24)
    if not tle.exists(): return {"sats": [], "fetched": None}
    L = [x.rstrip() for x in tle.read_text().splitlines() if x.strip()]
    by = {}
    for t in json.loads(trx.read_text(encoding="utf-8")) if trx.exists() else []:
        if t["type"] in ("Transponder", "Transceiver") and t.get("uplink_low") and t.get("downlink_low") and t["status"] == "active":
            if not (28e6 < t["uplink_low"] < 1.3e9 and 28e6 < t["downlink_low"] < 1.3e9): continue
            voice = t["mode"] in ("FM", "FMN") or t["mode"] in ("USB", "LSB", "SSB")
            if voice and not re.search(r"command|telemetry|beacon", t["description"] or "", re.I):
                by.setdefault(t["norad_cat_id"], []).append({"desc": t["description"], "mode": "FM" if "FM" in t["mode"] else "SSB",
                    "up": t["uplink_low"], "up2": t["uplink_high"], "down": t["downlink_low"], "down2": t["downlink_high"], "invert": t["invert"], "checked": t["updated"][:10]})
    out = []
    for n, a, b in zip(L[::3], L[1::3], L[2::3]):
        k = int(a[2:7]) if a[2:7].strip().isdigit() else None
        if k in by: out.append({"id": k, "name": n.strip(), "l1": a, "l2": b, "trx": sorted(by[k], key=lambda t: t["mode"])})
    return {"sats": out, "fetched": int(tle.stat().st_mtime)}


def ionosphere():
    """Critical frequency foF2 from the nearest ionosonde that reported in the last 3 hours"""
    p = cached("ionosondes.json", "https://prop.kc2g.com/api/stations.json", 0.5); best = None
    for s in json.loads(p.read_text(encoding="utf-8")) if p.exists() else []:
        try:
            t, la, lo = s["station"], float(s["station"]["latitude"]), float(s["station"]["longitude"])
            age = time.time() - datetime.datetime.fromisoformat(s["time"]).replace(tzinfo=datetime.timezone.utc).timestamp()
            d = math.hypot(la - 1.35, (lo + 180) % 360 - 180 - 103.8)
            if s.get("fof2") and age < 3 * 3600 and d < 45 and (best is None or d < best["d"]): best = {"d": d, "fof2": s["fof2"], "name": t["name"], "age_min": round(age / 60)}
        except (KeyError, TypeError, ValueError): continue
    return best or {}


CHANNEL = ROOT / "data/channel/latest.json"  # the link the app sent last, for GNU Radio (gnuradio/README.md)


def clean_channel(q):
    """Keep only the known fields of a planner channel, all of them checked"""
    def num(d, k, lo, hi):
        v = float(d[k])
        if not lo <= v <= hi: raise ValueError(f"{k} is out of range")
        return v
    if q["version"] != 1: raise ValueError("unknown channel version")
    if not isinstance(q["paths"], list) or len(q["paths"]) > 500: raise ValueError("at most 500 paths")
    phy = {k: float(v) for k, v in dict(q.get("phy") or {}).items() if k in ("modcod", "rolloff", "symbol_rate", "mcs") and v is not None}
    if not all(map(math.isfinite, phy.values())): raise ValueError("bad phy")
    return {"version": 1, **{k: str(q.get(k, ""))[:60] for k in ("from", "to", "mode")}, "phy": {k: int(v) if k in ("modcod", "mcs") else v for k, v in phy.items()}, "f_hz": num(q, "f_hz", 1e6, 1e11), "bw_hz": num(q, "bw_hz", 1e2, 1e9),
            **{k: num(q, k, -400, 200) for k in ("tx_dbm", "noise_dbm", "rx_dbm", "snr_db")}, "speed_kmh": num({"speed_kmh": 0, **q}, "speed_kmh", 0, 2000),
            "paths": [{"delay_ns": num(p, "delay_ns", 0, 1e7), "gain_db": num(p, "gain_db", -400, 50), "phase_rad": num(p, "phase_rad", -1e4, 1e4), "kinds": [str(k)[:20] for k in list(p.get("kinds", []))[:10]]} for p in q["paths"]]}


class PlannerServer(ThreadingHTTPServer):
    # A window change can request five grids, trees and many tiles in one burst.
    request_queue_size = 128


class Handler(SimpleHTTPRequestHandler):
    def handle(self):
        try:
            super().handle()
        except ConnectionError:
            # Panning away or replacing a grid cancels outstanding downloads.
            pass

    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript", ".woff2": "font/woff2", ".geojson": "application/json"}

    def __init__(self, *a, **k): super().__init__(*a, directory=str(ROOT / "app"), **k)

    def end_headers(self):
        # cross-origin isolation lets workers share one copy of the height grid
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Embedder-Policy", "credentialless")
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def log_message(self, fmt, *a):
        if "/api/" in self.path: super().log_message(fmt, *a)

    def reply(self, body, kind="application/json", code=200, **head):
        body = body if isinstance(body, (bytes, memoryview)) else json.dumps(body).encode()
        self.send_response(code); self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(body)))
        for k, v in head.items(): self.send_header(k.replace("_", "-"), str(v))
        self.end_headers(); self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/status": return self.reply({k: rt[k] for k in ("state", "detail")})
        if self.path == "/api/ionosphere": return self.reply(ionosphere())
        if self.path == "/api/satellites": return self.reply(satellites())
        if self.path == "/api/channel": return self.reply(CHANNEL.read_bytes()) if CHANNEL.exists() else self.reply({"error": "no link has been sent yet"}, code=404)
        if self.path.startswith(("/api/grid/", "/api/trees?")):
            try: return self.map_data()
            except (ValueError, KeyError, TypeError) as e: return self.reply({"error": str(e)}, code=400)
            except FileNotFoundError: return self.reply({"error": "this region has not been built yet"}, code=404)
            except ConnectionError: return
        if self.path.endswith(".pbf") and "/tiles/" in self.path and not pathlib.Path(self.translate_path(self.path)).is_file(): return self.reply(b"", "application/x-protobuf", code=204)
        super().do_GET()

    def map_data(self):
        u = urllib.parse.urlsplit(self.path); a = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}; region = a.get("region"); q = window(region, a); d = ROOT / "data/rt" / region
        name = "trees" if u.path == "/api/trees" else u.path.removeprefix("/api/grid/")
        if name != "trees" and name not in LAYERS: raise ValueError("unknown layer")
        file = d / f"{name}{10 if q['step'] == 2 and name != 'trees' else ''}.npy"
        stamp = f"{file.stat().st_mtime_ns:x}"
        if name == "trees": stamp += f"-{(d / 'trees_idx.json').stat().st_mtime_ns:x}"
        tag = f'W/"{stamp}-{"-".join(map(str, q.values()))}"'
        if self.headers.get("If-None-Match") == tag:
            self.send_response(304)
            self.send_header("ETag", tag)
            self.send_header("Vary", "Accept-Encoding")
            return self.end_headers()
        if name == "trees": body = trees(region, q)
        else:
            k = q["step"]
            r, c = q["r0"] // k, q["c0"] // k
            view = np.load(file, mmap_mode="r")[r:r + q["h"], c:c + q["w"]]
            body = np.ascontiguousarray(view, dtype=LAYERS[name])
        # Flatten before casting so empty tree windows also have a valid byte view.
        raw = memoryview(body.reshape(-1)).cast("B")
        zip_ = "gzip" in self.headers.get("Accept-Encoding", "")
        self.reply(gzip.compress(raw, 1) if zip_ else raw, "application/octet-stream",
                   ETag=tag, Vary="Accept-Encoding", **({"Content-Encoding": "gzip"} if zip_ else {}))

    def do_POST(self):
        try:
            if "json" not in self.headers.get("Content-Type", ""): return self.reply({"error": "JSON only"}, code=415)
            q = json.loads(self.rfile.read(min(max(int(self.headers.get("Content-Length", 0)), 0), 400000)))
            if not isinstance(q, dict): raise ValueError("an object is needed")
            if self.path == "/api/channel":
                body = json.dumps(clean_channel(q)).encode(); CHANNEL.parent.mkdir(parents=True, exist_ok=True); part = CHANNEL.with_suffix(f".{threading.get_ident()}"); part.write_bytes(body); part.replace(CHANNEL); return self.reply({"ok": True})
            if self.path not in ("/api/rt/coverage", "/api/rt/link"): return self.reply({"error": "not found"}, code=404)
            win = window(q["region"], q.get("win"))
            f = float(q["f"])
            if not 100 <= f <= 6000: raise ValueError("ray tracing covers 100 to 6000 MHz")
            m = grid_info(q["region"])
            def point(t):
                p = {k: float(t[k]) for k in ("e", "n", "z")}
                if not all(map(math.isfinite, p.values())): raise ValueError("bad position")
                x = (p["e"] - m["e0"]) / m["cell"] - win["c0"]
                y = (m["n1"] - p["n"]) / m["cell"] - win["r0"]
                if not (0 <= x <= win["w"] * win["step"] and 0 <= y <= win["h"] * win["step"]): raise ValueError("the station is outside the window")
                return p
            def antenna(a):
                if a is None: return None
                a = {"kind": a["kind"], **{k: float(a.get(k, 0)) for k in ("d", "az", "tilt")}}
                if a["kind"] not in ("omni", "beam") or not 0 <= a["d"] <= 30 or not abs(a["tilt"]) <= 90 or not math.isfinite(a["az"]): raise ValueError("bad antenna")
                return a
            tx = point(q["tx"])
            if self.path == "/api/rt/link": rx = point(q["rx"])
            else: ant, high, rays = antenna(q["tx"].get("ant")), float(q.get("rx", 1.5)), float(q.get("rays", 5e7))
            if self.path == "/api/rt/coverage" and not (math.isfinite(high) and math.isfinite(rays)): raise ValueError("bad height or ray count")
            if rt["state"] != "ready": return self.reply({"error": rt["detail"]}, code=503)
            from raytrace import GPU
            with GPU:
                s = scene(q["region"], win)
                if self.path == "/api/rt/link": out = s.link(f, tx, rx)
                else: g, dt = s.coverage(f, tx, min(max(high, 0.5), 150), samples=min(max(rays, 1e6), 1.6e9), ant=ant); out = g.tobytes()
            if isinstance(out, dict): return self.reply(out)
            self.reply(out, "application/octet-stream", X_Ms=round(dt * 1000))
        except (ValueError, KeyError, TypeError) as e: self.reply({"error": str(e)}, code=400)
        except ConnectionError: pass
        except Exception as e: traceback.print_exc(); self.reply({"error": f"{type(e).__name__}: {e}"[:200]}, code=500)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--port", type=int, default=8317); ap.add_argument("--region", default="boonlay")
    a = ap.parse_args()
    threading.Thread(target=warm, args=(a.region,), daemon=True).start()
    print(f"Radio planner: http://localhost:{a.port}")
    PlannerServer(("127.0.0.1", a.port), Handler).serve_forever()
