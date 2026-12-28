"""Drive the app like a person.   uv run python tests/ui.py OUTDIR [bands|flow]
bands: apply and try every link type on all six bands. flow: add, move, edit, remove, search, listen, satellites, map views, phone."""
import sys, time, pathlib, os
from playwright.sync_api import sync_playwright
URL = os.environ.get("PLANNER_URL", "http://localhost:8317/")
out = pathlib.Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True); errs = []; part = (sys.argv[2:] or [""])[0]; t0 = time.time()
def step(t): print(f"{time.time() - t0:5.0f} s  {t}", flush=True)
with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-angle=d3d11", "--enable-gpu", "--autoplay-policy=no-user-gesture-required"]); pg = b.new_page(viewport={"width": 1440, "height": 900})
    pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("console", lambda m: m.type == "error" and "ERR_FAILED" not in m.text and errs.append(m.text))
    pg.route("**/api/rt/coverage", lambda r: r.abort() if r.request.post_data_json["rays"] > 1e8 else r.continue_())  # the dense pass is tested in draft.py
    pg.goto(URL); pg.wait_for_function("window.planner && planner.cover.size>=3", timeout=40000); pg.wait_for_timeout(800)
    def done(p=pg):
        if p.is_visible("#apply .primary"): p.click("#apply .primary")
        p.wait_for_timeout(350); p.wait_for_selector("#spinner", state="hidden", timeout=90000)
    pg.wait_for_timeout(300); done(); pg.click("[data-fit=stations]"); pg.wait_for_timeout(1200); assert "Ray traced" in pg.inner_text("#engine"), pg.inner_text("#engine")
    assert pg.evaluate("getComputedStyle(document.body).colorScheme + getComputedStyle(document.querySelector('#panel')).backgroundColor"), "styled"
    lum = pg.evaluate("getComputedStyle(document.querySelector('#panel')).backgroundColor.match(/[0-9.]+/g).slice(0,3).reduce((a,b)=>a+ +b,0)/3"); assert lum < 60, f"dark theme {lum}"; area = lambda: pg.inner_text("#legend li:first-child .muted")
    step("start")
    if part != "flow":
        # two stations and one map keep this short; every band and link type is still applied and traced
        pg.click(".st[data-id=C] > button"); pg.click("[data-act=del]"); pg.click(".st[data-id=A] > button"); pg.click("#scope >> text=Only A"); done()
        seen = set()
        for k in ("hf", "uhf", "l", "s", "c", "vhf"):
            pg.click(f"#band [data-k={k}]"); pg.click("#apply .primary"); pg.wait_for_timeout(120); spun = pg.locator("#spinner:not([hidden])").count(); done(); f = float(pg.input_value("#freq")); seen.add(round(f)); step(f"{k} {f} MHz, {pg.inner_text('#engine')}"); assert spun, "spinner while computing"
            for m in pg.eval_on_selector_all("#mode option", "o=>o.map(x=>x.value)"): pg.select_option("#mode", m); pg.wait_for_timeout(100); assert "NaN" not in pg.inner_text("body") and "undefined" not in pg.inner_text("body"), (k, m)
            done(); pg.screenshot(path=out / f"ui-{k}.png")
        assert len(seen) == 6, seen
    if part != "bands":
        if part != "flow": pg.evaluate("localStorage.clear()"); pg.reload(); pg.wait_for_function("window.planner && planner.cover.size>=3", timeout=40000); done(); pg.click("[data-fit=stations]"); pg.wait_for_timeout(1200)
        a0 = area(); pg.click("#dir >> text=Sends"); done(); assert area() != a0, "direction changes coverage"; pg.click("#dir >> text=Both ways"); done()
        pg.click("#add"); pg.mouse.click(1000, 330); pg.wait_for_timeout(300); assert pg.locator(".st").count() == 4, "station added"
        pg.fill("[data-p=name]", "<b>Test</b>"); pg.keyboard.press("Tab"); assert pg.locator(".st b:has-text('<b>Test</b>')").count() == 1, "name is escaped"
        pg.fill("[data-p=power]", "50"); pg.keyboard.press("Tab"); assert "limit" not in pg.inner_text("#panel").lower(), "no power limits"; done()
        step("direction, add, name, power")
        pg.click("#band [data-k=uhf]"); done(); pg.wait_for_timeout(800); pg.screenshot(path=out / "ui-70cm.png")
        pg.click(".st[data-id=A] > button"); pg.click("text=Inside"); pg.fill("[data-p=floor]", "10"); pg.keyboard.press("Tab"); assert "floor 10" in pg.inner_text(".st[data-id=A] small"); done()
        assert "Walls" in pg.inner_text("#budget") or pg.locator("#matrix button[data-pair='A,B']").click() or "Walls" in pg.inner_text("#budget"), "entry loss shown"
        pg.click("text=On the roof"); done(); step("indoors, walls"); pg.fill("#q", "221 boon lay"); pg.click("#hits button"); pg.wait_for_timeout(1500); pg.screenshot(path=out / "ui-close.png")
        pg.click("#play"); pg.wait_for_timeout(600); assert pg.inner_text("#play") == "Stop"; pg.click("#play")
        pg.click("[data-tab=sat]"); pg.click(".st[data-id=C] > button"); pg.wait_for_timeout(1200); pg.screenshot(path=out / "ui-street-sat.png")
        pg.click("[data-tab=link]"); step("satellite tab")
        pg.click("#layers summary"); pg.click("#lod"); pg.wait_for_timeout(400); key = pg.inner_text("#legend .key"); n = pg.evaluate("planner.key.size"); assert "decide this map" in key and 0 < n < 20000, (key, n); pg.wait_for_timeout(1200); pg.screenshot(path=out / "ui-deciding.png")
        pg.click("#lod"); assert pg.locator("#legend .key").count() == 0; pg.click("#layers summary"); step(f"deciding buildings: {n}")
        pg.evaluate("()=>{const s=planner.S.stations[3];planner.map.jumpTo({center:[s.lon,s.lat],zoom:14,pitch:0})}"); pg.wait_for_timeout(500); x = pg.locator(".pin").nth(3).bounding_box(); old = pg.evaluate("planner.S.stations[3].lon"); pg.mouse.move(x["x"] + 15, x["y"] + 15); pg.mouse.down(); pg.mouse.move(x["x"] + 75, x["y"] + 45, steps=5); pg.mouse.up(); pg.wait_for_timeout(200)
        assert "ove D" in pg.inner_text("#apply") and pg.evaluate("planner.S.stations[3].lon") == old, "a move waits too"; done(); assert pg.evaluate("planner.S.stations[3].lon") != old; step("move")
        for i in "BCD": pg.click(f".st[data-id={i}] > button"); pg.click("[data-act=del]")
        done(); pg.wait_for_timeout(400); assert "second station" in pg.inner_text("#matrix"); pg.click("[data-act=del]"); done(); pg.wait_for_timeout(500); assert pg.locator(".st").count() == 0
        pg.reload(); pg.wait_for_function("window.planner"); pg.wait_for_timeout(1500); pg.screenshot(path=out / "ui-empty.png")
        ctx = b.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True); m = ctx.new_page(); m.goto(URL); m.wait_for_function("window.planner && planner.cover.size>=3"); done(m); m.wait_for_timeout(1200); m.screenshot(path=out / "ui-phone.png")
        assert m.evaluate("document.documentElement.scrollWidth") <= 390, "no sideways scroll"
        step("empty and phone")
    b.close()
print("errors:", errs or "none"); sys.exit(bool(errs))
