"""The whole island in the app: windows, a 40 km link, bands, and the time each takes.   uv run python tests/island.py [stub]
With `stub` no ray reaches any spot, so only the path model answers and no GPU is used."""
import sys, os, time, json, struct, pathlib
from playwright.sync_api import sync_playwright
URL = os.environ.get("PLANNER_URL", "http://localhost:8317/"); stub = "stub" in sys.argv; out = pathlib.Path("data/test-shots"); out.mkdir(parents=True, exist_ok=True); errs = []
WHERE = {"A": ("Tuas", 103.6300, 1.3050), "B": ("Woodlands", 103.7865, 1.4370), "C": ("City", 103.8510, 1.2835), "D": ("Changi", 103.9870, 1.3560)}
with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-angle=d3d11", "--enable-gpu"]); pg = b.new_page(viewport={"width": 1440, "height": 900})
    pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("console", lambda m: m.type == "error" and "ERR_FAILED" not in m.text and errs.append(m.text))
    pg.route("**/api/rt/coverage", lambda r: r.fulfill(body=struct.pack("<f", float("inf")) * (r.request.post_data_json["win"]["w"] * r.request.post_data_json["win"]["h"] // 4)) if stub else r.abort() if r.request.post_data_json["rays"] > 1e8 else r.continue_())
    if stub: pg.route("**/api/rt/link", lambda r: r.fulfill(json={"paths": [], "ms": 0}))
    def done(): pg.wait_for_timeout(400); pg.wait_for_selector("#spinner", state="hidden", timeout=240000)
    def apply(what):
        t = time.time(); pg.click("#apply .primary"); done(); w = win(); print(f"{what}: {time.time() - t:.1f} s, {w['w'] * w['step'] * 5 / 1000:g} x {w['h'] * w['step'] * 5 / 1000:g} km at {w['step'] * 5} m | {pg.inner_text('#engine')}", flush=True); assert "Ray traced" in pg.inner_text("#engine") or "HF" in pg.inner_text("#engine"), pg.inner_text("#engine")
    win = lambda: pg.evaluate("planner.win"); inside = lambda: pg.evaluate("planner.S.stations.every(planner.here)"); shot = lambda n: (pg.wait_for_timeout(1800), pg.screenshot(path=out / f"island-{n}.png"))
    def put(ids): pg.evaluate("""l=>{const D=planner.D;D.stations=l.map(([id,name,lon,lat])=>({...D.stations[0],kit:'base',mount:'ground',height:15,pat:'omni',aim:undefined,id,name,lon,lat}));planner.edit()}""", [[i, *WHERE[i]] for i in ids]); pg.wait_for_timeout(200)
    # stations saved in the pilot must appear on the island
    pg.goto(URL); pg.evaluate("""()=>{localStorage.clear();localStorage.setItem('radio-planner-2:boonlay',JSON.stringify({band:'vhf',f:145.5,mode:'fm',stations:[{id:'A',name:'From the pilot',lon:103.7122,lat:1.346,mount:'roof',kit:'base',pat:'omni',power:50,gain:5,up:5,feeder:1.5,sens:.18,height:4}]}))}""")
    t = time.time(); pg.goto(URL + "?region=singapore"); pg.wait_for_function("window.planner?.cover.size", timeout=240000); done(); pg.wait_for_timeout(50); print(f"open to finished map: {time.time() - t:.1f} s"); assert "From the pilot" in pg.inner_text("#stations"), "stations carry over"; w = win(); assert w["step"] == 1 and max(w["w"], w["h"]) == 3200, w; shot("open")
    pg.mouse.move(1300, 200); pg.mouse.move(1290, 210); pg.wait_for_timeout(200); assert "Not worked out here" in pg.inner_text("#tip"), pg.inner_text("#tip")
    # add one by hand far outside the window: the window follows only on Apply
    pg.click("#add"); x = pg.evaluate("(()=>{const q=planner.map.project([103.94,1.35]);const r=planner.map.getCanvas().getBoundingClientRect();return [q.x+r.x,q.y+r.y]})()"); pg.mouse.click(*x); pg.wait_for_timeout(1200); assert pg.evaluate("planner.D.stations.length") == 2 and win() == w, "waits for Apply"; assert "Reading" not in pg.inner_text("#stations"); apply("second station 25 km away"); assert win()["step"] == 2 and inside(); 
    put("D"); apply("Changi alone"); assert win()["step"] == 1 and inside(); pg.click("[data-fit=stations]"); shot("changi")
    keep = win(); pg.fill("[data-p=power]", "20"); pg.keyboard.press("Tab"); apply("power only"); assert win() == keep, "same window for a change of power"
    for i in "BC": put(i); apply(WHERE[i][0] + " alone"); assert win()["step"] == 1 and inside()
    pg.click("[data-fit=stations]"); shot("city"); pg.click("#band [data-k=s]"); pg.select_option("#mode", "wifi"); apply("Wi-Fi in the city"); assert win()["w"] < 2400, win(); shot("city-wifi"); pg.click("#band [data-k=vhf]"); apply("back to VHF"); assert win()["w"] == 3200
    put("AD"); apply("Tuas to Changi"); r = pg.evaluate("(()=>{const r=planner.solve(planner.byId('A'),planner.byId('D'));return {km:r.o.d/1000,loss:r.loss,n:r.o.n}})()"); print("long link", r); assert 38 < r["km"] < 42 and r["loss"] > 100 and inside() and win()["step"] == 2; shot("long-link")
    put("ABCD"); pg.click("#area [data-k=island]"); assert "whole island" in pg.inner_text("#apply").lower(); apply("whole island, 4 stations"); assert (win()["w"], win()["h"]) == (5000, 3000); pg.click("[data-fit=all]"); shot("whole")
    pg.click("[data-tab=sat]"); pg.wait_for_timeout(4000); assert "From" in pg.inner_text("#passes") or "No orbit" in pg.inner_text("#passes"), pg.inner_text("#passes"); pg.click("[data-tab=link]")
    for k in ("uhf", "hf"): pg.click(f"#band [data-k={k}]"); apply(f"whole island, {k}")
    pg.click("#band [data-k=vhf]"); apply("whole island, vhf"); mem = pg.evaluate("(()=>{const g=planner.grid,b=['dtm','bld','can','cb','bid'].reduce((s,k)=>s+g[k].byteLength,0),c=[...planner.cover.values()].reduce((s,c)=>s+['loss','best','adders','cause','edge','raw','pathBest'].reduce((q,k)=>q+(c[k]?.byteLength??0),0),0);return {map_MB:Math.round(b/1e6),results_MB:Math.round(c/1e6),results:planner.cover.size,heap_MB:Math.round(performance.memory.usedJSHeapSize/1e6)}})()"); print("memory", mem)
    pg.fill("#q", "changi"); pg.wait_for_timeout(800); print("search:", pg.inner_text("#hits").replace("\n", " | ")); ms = pg.evaluate("(async()=>{const q=document.querySelector('#q');const t=performance.now();q.value='blk 1';await q.oninput();return performance.now()-t})()"); print(f"search takes {ms:.0f} ms"); assert ms < 150
    ctx = b.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True); m = ctx.new_page(); m.goto(URL + "?region=singapore"); m.wait_for_function("window.planner?.cover.size>=3 && document.querySelector('#spinner').hidden", timeout=240000); m.wait_for_timeout(1500); m.screenshot(path=out / "island-phone.png"); assert m.evaluate("document.documentElement.scrollWidth") <= 390; b.close()
print("island errors:", errs or "none"); sys.exit(bool(errs))
