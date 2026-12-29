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


# Bounds apply to decompressed downloads and existing files alike. Serialize each feed
# independently so concurrent API calls share a successful refresh.
FEED_LIMITS = {"amateur.tle": 512 * 1024, "transmitters.json": 4 * 1024 * 1024, "ionosondes.json": 512 * 1024}
FEED_LOCKS = {name: threading.Lock() for name in FEED_LIMITS}


def cached(name, url, hours, parse):
    """Return validated data and its fetch time, or the last usable copy on failure."""
    import os, tempfile

    path, limit = CACHE / name, FEED_LIMITS[name]
    with FEED_LOCKS[name]:
        fallback = None, None
        try:
            with path.open("rb") as fh:
                stamp = os.fstat(fh.fileno()).st_mtime
                raw = fh.read(limit + 1)
            age = time.time() - stamp
            if len(raw) <= limit and 0 <= age:
                fallback = parse(raw), int(stamp)
                if age < hours * 3600:
                    return fallback
        except (OSError, ValueError, OverflowError, RecursionError):
            pass  # Missing or corrupt cache. Try the feed before returning empty data.

        try:
            raw = bytearray()
            deadline = time.monotonic() + 25
            with requests.get(url, stream=True, timeout=(5, 15), allow_redirects=False,
                              headers={"User-Agent": "radio-planner/1.1", "Accept-Encoding": "identity"}) as response:
                if response.status_code != 200:
                    raise ValueError("unexpected feed status")
                for chunk in response.iter_content(32768):
                    if len(raw) + len(chunk) > limit or time.monotonic() > deadline:
                        raise ValueError("feed exceeds size or time limit")
                    raw.extend(chunk)
            result = parse(raw)
            fh = tempfile.NamedTemporaryFile(dir=CACHE, delete=False)
            tmp = pathlib.Path(fh.name)
            try:
                with fh:
                    fh.write(raw)
                tmp.replace(path)
            finally:
                tmp.unlink(missing_ok=True)
            return result, int(time.time())
        except (OSError, ValueError, OverflowError, RecursionError, requests.RequestException) as exc:
            print(f"{name}: refresh failed ({type(exc).__name__})")
            return fallback


def parse_orbits(raw):
    """Accept complete CelesTrak name and TLE triples with matching IDs and checksums."""
    lines = [line.rstrip() for line in raw.decode("ascii").splitlines() if line.strip()]
    if not lines or len(lines) % 3 or len(lines) > 9000:
        raise ValueError("incomplete orbit feed")
    orbits = {}
    for name, a, b in zip(lines[::3], lines[1::3], lines[2::3]):
        if len(name) > 100 or a[2:7] != b[2:7] or not a[2:7].strip().isdigit() or int(a[2:7]) == 0:
            raise ValueError("invalid satellite identity")
        for n, line in enumerate((a, b), 1):
            if len(line) != 69 or not line.startswith(f"{n} "):
                raise ValueError("invalid TLE line")
            if sum(int(c) if c.isdigit() else int(c == "-") for c in line[:68]) % 10 != int(line[68]):
                raise ValueError("invalid TLE checksum")
        if not re.fullmatch(r"\d{5}\.\d{8}", a[18:32]) or not re.fullmatch(r"[ +\-]\d{5}[+\-]\d", a[53:61]):
            raise ValueError("invalid TLE epoch or drag term")
        year, day = int(a[18:20]), float(a[20:32])
        if not 1 <= day < 367 or not 0 <= float(b[8:16]) <= 180 or not 0 < float(b[52:63]) <= 20:
            raise ValueError("invalid orbit")
        if not b[26:33].isdigit() or any(not 0 <= float(b[i:i+8]) <= 360 for i in (17, 34, 43)):
            raise ValueError("invalid orbital angle")
        epoch = datetime.datetime(2000 + year if year < 57 else 1900 + year, 1, 1, tzinfo=datetime.timezone.utc)
        epoch += datetime.timedelta(days=day - 1)
        # Ignore outdated or future elements even if the file itself was just fetched.
        if -3600 <= time.time() - epoch.timestamp() <= 14 * 86400:
            orbits[int(a[2:7])] = name.strip(), a, b
    if not orbits:
        raise ValueError("no current orbits")
    return orbits


def feed_rows(raw):
    rows = json.loads(raw.decode("utf-8"))
    if not isinstance(rows, list) or not 0 < len(rows) <= 10000 or not all(isinstance(r, dict) for r in rows):
        raise ValueError("invalid feed rows")
    return rows


def parse_transmitters(raw):
    """Index active amateur voice links by NORAD catalogue number."""
    by = {}
    for t in feed_rows(raw):
        if t.get("type") not in ("Transponder", "Transceiver") or t.get("status") != "active":
            continue
        mode, desc, cat = t.get("mode"), t.get("description") or "", t.get("norad_cat_id")
        if mode not in ("FM", "FMN", "USB", "LSB", "SSB") or type(cat) is not int or not 0 < cat < 100000:
            continue
        if not isinstance(desc, str) or len(desc) > 512 or re.search(r"command|telemetry|beacon", desc, re.I):
            continue
        up, down = t.get("uplink_low"), t.get("downlink_low")
        up2, down2 = t.get("uplink_high"), t.get("downlink_high")
        if any(type(v) not in (int, float) or not 28e6 < v < 1.3e9 for v in (up, down, up2, down2) if v is not None):
            continue
        if up is None or down is None or type(t.get("invert")) is not bool or not isinstance(t.get("updated"), str):
            continue
        try:
            checked = datetime.datetime.fromisoformat(t["updated"]).date().isoformat()
        except ValueError:
            continue
        by.setdefault(cat, []).append({"desc": desc, "mode": "FM" if "FM" in mode else "SSB",
            "up": up, "up2": up2, "down": down, "down2": down2, "invert": t["invert"], "checked": checked})
    if not by:
        raise ValueError("no valid voice transmitters")
    return by


def satellites():
    orbits, fetched = cached("amateur.tle", "https://celestrak.org/NORAD/elements/gp.php?GROUP=amateur&FORMAT=tle", 6, parse_orbits)
    if not orbits:
        return {"sats": [], "fetched": None}
    by, _ = cached("transmitters.json", "https://db.satnogs.org/api/transmitters/?format=json&alive=true&service=Amateur", 24, parse_transmitters)
    out = [{"id": k, "name": n, "l1": a, "l2": b, "trx": sorted(by[k], key=lambda t: t["mode"])}
           for k, (n, a, b) in orbits.items() if by and k in by]
    return {"sats": out, "fetched": fetched}


def parse_ionosondes(raw):
    best = None
    for s in feed_rows(raw):
        try:
            station, freq = s["station"], s["fof2"]
            la, lo, name = float(station["latitude"]), float(station["longitude"]), station["name"]
            if not -90 <= la <= 90 or not -180 <= lo <= 360 or not isinstance(name, str) or not 0 < len(name) <= 160:
                continue
            if type(freq) not in (int, float) or not 0 < freq <= 50:
                continue
            stamp = datetime.datetime.fromisoformat(s["time"])
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=datetime.timezone.utc)
            age = time.time() - stamp.timestamp()
            d = math.hypot(la - 1.35, (lo + 180) % 360 - 180 - 103.8)
            if 0 <= age < 3 * 3600 and d < 45 and (best is None or d < best["d"]):
                best = {"d": d, "fof2": freq, "name": name, "age_min": round(age / 60)}
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            continue
    if best is None:
        raise ValueError("no recent nearby ionosonde")
    return best


def ionosphere():
    """Critical frequency foF2 from the nearest ionosonde that reported in the last 3 hours."""
    best, _ = cached("ionosondes.json", "https://prop.kc2g.com/api/stations.json", 0.5, parse_ionosondes)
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

    def parse_request(self):
        if not super().parse_request():
            return False
        port = self.server.server_port
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            hosts.update({"localhost", "127.0.0.1"})
        # Native clients omit Origin. Browser requests must stay on the same origin.
        host = self.headers.get("Host", "").lower()
        origins = self.headers.get_all("Origin", [])
        if (len(self.headers.get_all("Host", [])) != 1 or host not in hosts
                or (origins and origins != [f"http://{host}"])
                or self.headers.get("Sec-Fetch-Site") == "cross-site"):
            self.send_error(403, "Local planner requests only")
            return False
        return True

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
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
        if self.path == "/api/status": return self.reply({"service": "sg-radio-planner", "api": 1, "state": rt["state"], "detail": rt["detail"]})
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
            if "Transfer-Encoding" in self.headers or len(self.headers.get_all("Content-Length", [])) != 1:
                return self.reply({"error": "one content length required"}, code=400)
            length = int(self.headers["Content-Length"])
            if length > 400000: return self.reply({"error": "body too large"}, code=413)
            if length <= 0: return self.reply({"error": "empty body"}, code=400)
            q = json.loads(self.rfile.read(length))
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
        except Exception as e: traceback.print_exc(); self.reply({"error": "Request failed. See the local server log."}, code=500)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--port", type=int, default=8317); ap.add_argument("--region", default="boonlay")
    a = ap.parse_args()
    threading.Thread(target=warm, args=(a.region,), daemon=True).start()
    print(f"Radio planner: http://localhost:{a.port}")
    PlannerServer(("127.0.0.1", a.port), Handler).serve_forever()
