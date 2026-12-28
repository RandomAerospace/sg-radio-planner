"""Compare the app's pass times with Skyfield (independent SGP4 and Earth rotation)."""
import json, urllib.request, os
from playwright.sync_api import sync_playwright
URL = os.environ.get("PLANNER_URL", "http://localhost:8317/")
from skyfield.api import EarthSatellite, load, wgs84
S = json.load(urllib.request.urlopen(URL + "api/satellites"))["sats"]; ts = load.timescale(builtin=True); site = wgs84.latlon(1.34598, 103.71221, 94)
with sync_playwright() as p:
    b = p.chromium.launch(); pg = b.new_page(); pg.goto(URL); pg.wait_for_function("window.planner")
    got = pg.evaluate("""async()=>{const s=(await(await fetch('api/satellites')).json()).sats;return planner.predict(s,{lon:103.71221,lat:1.34598,z:94},{hard:new Array(360).fill(0),leaf:new Float32Array(180*45)},new Date(),24).map(p=>({id:p.sat.id,on:p.on,off:p.off,el:p.top.el,az:p.top.az,range:p.top.range}))}"""); b.close()
from datetime import datetime, timezone, timedelta
worst = [0, 0, 0]; n = 0
for s in S:
    sat = EarthSatellite(s["l1"], s["l2"], s["name"], ts); mine = [g for g in got if g["id"] == s["id"]]
    if not mine: continue
    t0 = ts.from_datetime(datetime.fromtimestamp(mine[0]["on"] / 1000 - 300, timezone.utc)); t1 = ts.from_datetime(datetime.fromtimestamp(mine[-1]["off"] / 1000 + 60, timezone.utc))
    t, ev = sat.find_events(site, t0, t1, altitude_degrees=0.0); rises = [x.utc_datetime().timestamp() for x, e in zip(t, ev) if e == 0]; tops = [(sat - site).at(x).altaz()[0].degrees for x, e in zip(t, ev) if e == 1]
    for g in mine[1:]:
        dt = min((abs(r - g["on"] / 1000) for r in rises), default=999); de = min((abs(a - g["el"]) for a in tops), default=99)
        if g["el"] > 2: n += 1; worst[0] = max(worst[0], dt); worst[1] = max(worst[1], de)
print(f"{len(S)} satellites, {n} passes compared: worst start difference {worst[0]:.1f} s, worst highest-point difference {worst[1]:.2f} deg")
assert n > 20 and worst[0] < 10 and worst[1] < 1.5
