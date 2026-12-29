"""Windows of the map (docs/ISLAND.md): same answers as the whole pilot, step 2 against step 1, checks on the input, requests at the same time.
  uv run python tests/window.py [scenes | http]"""
import concurrent.futures as cf, gzip, http.client, json, pathlib, subprocess, sys, time; ROOT = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT))
import numpy as np
bad = 0; TX = dict(e=14522.5, n=36457.5, z=94.0); PORT = 8319
def check(name, ok, note=""):
    global bad; bad += not ok; print("ok  " if ok else "FAIL", name, note, flush=True)

def scenes():
    import raytrace as R
    share = lambda d, x: float(np.mean(abs(d) < x)); A = R.RayScene("boonlay"); win = dict(c0=304, r0=200, w=1040, h=1040, step=1); B = R.RayScene("boonlay", win); C = R.RayScene("boonlay", dict(c0=0, r0=0, w=780, h=720, step=2))
    def full(s): keep = R.SKIP, R.FEW; R.SKIP, R.FEW = 0, 1e99; g = s.coverage(145.5, TX, reflect=False)[0].astype("f8"); R.SKIP, R.FEW = keep; return g  # every edge at every point
    edge = 180; cut = np.s_[win["r0"] // 2 + edge:(win["r0"] + win["h"]) // 2 - edge, win["c0"] // 2 + edge:(win["c0"] + win["w"]) // 2 - edge]
    x, y = full(A)[cut], full(B)[edge:-edge, edge:-edge]; m = np.isfinite(x) & np.isfinite(y) & (np.minimum(x, y) < 140); d = y[m] - x[m]
    check("every edge worked out: window against whole pilot, 1.8 km from its edges", share(d, .5) > .98 and (np.isfinite(x) == np.isfinite(y)).mean() > .97, f"within 0.5 dB {share(d, .5):.1%}, within 3 dB {share(d, 3):.1%}, {m.sum():,} spots")
    for f in sys.argv[2:] and map(float, sys.argv[2:]) or (145.5, 2437.0):
        for name, k in (("direct and bent", dict(reflect=False, samples=8e8)), ("with reflections", dict(samples=8e8))):
            a, b, c = (s.coverage(f, TX, **k)[0].astype("f8") for s in (A, B, C)); lim = 100 + 20 * np.log10(f / 145.5) + 40
            x, y = a[cut], b[edge:-edge, edge:-edge]; m = (np.minimum(x, y) < lim) & np.isfinite(x) & np.isfinite(y); d = y[m] - x[m]
            check(f"{f:g} MHz, {name}: window against whole pilot, 1.8 km from its edges", share(d, 3) > .9, f"within 1 dB {share(d, 1):.1%}, within 3 dB {share(d, 3):.1%}, mean {d.mean():+.2f} dB, {m.sum():,} spots")
            p = 10 ** (-a / 10); q = -10 * np.log10(np.maximum(p.reshape(360, 2, 390, 2).mean((1, 3)), 1e-30)); m = (np.minimum(q, c) < lim) & np.isfinite(c) & (q < 250); d = (c - q)[m]
            check(f"{f:g} MHz, {name}: step 2 against step 1", share(d, 6) > .75 and abs(np.median(d)) < 1.5, f"within 3 dB {share(d, 3):.0%}, within 6 dB {share(d, 6):.0%}, median {np.median(d):+.1f} dB")
    # earth curvature: a scene centred elsewhere must bend the ground by the same amount between any two points
    p = [np.array([[14522.5 - s.e0, 36457.5 - s.n0, 94], [17000 - s.e0, 34000 - s.n0, 5.]]) for s in (A, B)]; L = [np.linalg.norm(np.diff(s.bow(x), axis=0)) for s, x in zip((A, B), p)]; check("same distance on the curved earth from any window", abs(L[0] - L[1]) < .01, f"{abs(L[0] - L[1]) * 1000:.2f} mm"); check("curved earth undone", np.abs(A.unbow(A.bow(p[0])) - p[0]).max() < 1e-3)
    for s in (A, B, C): s.close()

def ask(method, path, body=None, **head):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=200); c.request(method, path, None if body is None else json.dumps(body), {"Content-Type": "application/json", **head}); r = c.getresponse(); d = r.read(); c.close(); return r.status, r.headers, d

def web():
    p = subprocess.Popen([sys.executable, "server.py", "--port", str(PORT)], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        for _ in range(120):
            time.sleep(.5)
            try:
                if json.loads(ask("GET", "/api/status")[2])["state"] != "loading": break
            except OSError: pass
        q = "region=boonlay&c0=640&r0=600&w=400&h=320&step={}"; W = dict(c0=640, r0=600, w=400, h=320, step=1)
        for n in ("dtm", "bld", "can", "cb", "bid"):
            for k in (1, 2):
                a = np.load(ROOT / "data/rt/boonlay" / f"{n}{'' if k == 1 else 10}.npy")[600 // k:600 // k + 320, 640 // k:640 // k + 400]; s, h, d = ask("GET", f"/api/grid/{n}?" + q.format(k), **{"Accept-Encoding": "gzip"})
                check(f"grid {n} step {k}", s == 200 and gzip.decompress(d) == a.astype("<i4" if n == "bid" else "<i2").tobytes())
                status, head, raw = ask("GET", f"/api/grid/{n}?" + q.format(k), **{"Accept-Encoding": "identity"})
                check(f"raw {n} step {k}", status == 200 and raw == gzip.decompress(d)
                      and int(head["Content-Length"]) == len(raw) and head["Vary"] == "Accept-Encoding"
                      and head["ETag"] == h["ETag"])
        empty = "/api/trees?region=singapore&c0=0&r0=0&w=40&h=40&step=1"
        for enc in ("identity", "gzip"):
            status, head, raw = ask("GET", empty, **{"Accept-Encoding": enc})
            check(f"empty trees {enc}", status == 200 and (gzip.decompress(raw) if enc == "gzip" else raw) == b"")
        check("unchanged grid is not sent again", ask("GET", "/api/grid/bid?" + q.format(2), **{"If-None-Match": h["ETag"]})[0] == 304)
        t = np.load(ROOT / "data/rt/boonlay/trees.npy").astype("f8"); x, y = t[:, 0] - 10400 - 3200, 40200 - 3000 - t[:, 1]; want = np.stack([x, y, *t[:, 2:].T], 1)[(x >= 0) & (x < 2000) & (y >= 0) & (y < 1600)]; got = np.frombuffer(ask("GET", "/api/trees?" + q.format(1))[2], "<f4").reshape(-1, 5); order = lambda a: a[np.lexsort(a.T.round(1))]
        check("trees of the window", len(got) == len(want) and len(got) > 0 and abs(order(got.astype("f8")).sum(0) - want.sum(0)).max() < 5, f"{len(got)} trees")
        C = dict(region="boonlay", f=145.5, rx=1.5, tx=TX, rays=1e6, win=W); w = lambda **k: {**C, "win": {**W, **k}}; good = ask("POST", "/api/rt/coverage", C); check("coverage of a window", good[0] == 200 and len(good[2]) == 200 * 160 * 4, good[1].get("X-Ms", "") + " ms")
        wrong = {"window outside": w(c0=1400), "odd corner": w(c0=641), "odd size": w(w=398), "negative": w(c0=-8), "step 3": w(step=3), "too large": w(w=5000), "text": w(w="x"), "missing": {**C, "win": {}}, "list": {**C, "win": [1]}, "true as a number": w(step=True), "decimals": w(w=400.5), "station outside": {**C, "tx": {**TX, "e": 11000.0}}, "not a number": {**C, "tx": {**TX, "z": float("nan")}}, "no region": {**C, "region": "../x"}, "region as list": {**C, "region": []}, "rays": {**C, "rays": "many"}, "not an object": [1]}
        check("refused: receiver outside", ask("POST", "/api/rt/link", dict(C, rx=dict(TX, e=11000.0)))[0] == 400)
        for n, b in wrong.items(): s = ask("POST", "/api/rt/coverage", b)[0]; check(f"refused: {n}", s == 400, str(s))
        for n, u, code in (("layer", "/api/grid/../../server.py?" + q.format(1), 400), ("layer name", "/api/grid/edges?" + q.format(1), 400), ("region path", "/api/grid/dtm?" + q.format(1).replace("boonlay", "..%2F..%2Fapp"), 400), ("grid without numbers", "/api/grid/dtm?region=boonlay", 400), ("trees outside", "/api/trees?" + q.format(1).replace("640&r0", "3200&r0"), 400), ("missing tile", "/data/boonlay/tiles/14/1/1.pbf", 204)): s = ask("GET", u)[0]; check(f"refused: {n}", s == code, str(s))
        jobs = [dict(C, win=dict(c0=8 * i, r0=80, w=840 + 40 * i, h=720, step=1), rays=5e6, f=[145.5, 433.5][i % 2]) for i in range(6)]; run = lambda b: ask("POST", "/api/rt/coverage", b); grid = lambda i: ask("GET", "/api/grid/dtm?" + q.format(1 + i % 2))[0]
        one = [run(b) for b in jobs]; t0 = time.time()
        with cf.ThreadPoolExecutor(18) as ex: many = list(ex.map(run, jobs + jobs)); grids = list(ex.map(grid, range(12)))
        check("12 maps of 6 windows and 12 grids at once", all(a[0] == 200 for a in many) and set(grids) == {200}, f"{time.time() - t0:.1f} s")
        def same(a, b):
            a, b = (np.frombuffer(x[2], "<f4").astype("f8") for x in (a, b)); m = np.isfinite(a) & np.isfinite(b); return a.size == b.size and (np.isfinite(a) == np.isfinite(b)).mean() > .999 and np.percentile(abs(a[m] - b[m]), 99) < .1
        check("same maps as one at a time", all(same(a, b) for a, b in zip(one + one, many)))
        s, _, d = ask("POST", "/api/rt/link", dict(C, rx=dict(e=14560.0, n=36457.5, z=94.0))); L = json.loads(d); check("link in a window", s == 200 and len(L["paths"]) > 0 and abs(L["paths"][0]["pts"][0][2] - 94) < .11, f"{len(L.get('paths', []))} paths")
    finally: p.kill()

if __name__ == "__main__":
    what = sys.argv[1:] or ["scenes", "http"]
    if "http" in what: web()
    if "scenes" in what: scenes()
    print(bad, "failed"); sys.exit(bool(bad))
