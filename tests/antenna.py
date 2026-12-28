"""Aimed antennas in the app: choose a Yagi, point it, see the pattern and the map follow after Apply.   uv run python tests/antenna.py [real]
Without `real` the ray tracer is replaced by "no ray arrived", so only the path model answers and no GPU is used."""
import sys, struct, pathlib, os
from playwright.sync_api import sync_playwright
URL = os.environ.get("PLANNER_URL", "http://localhost:8317/")
real = "real" in sys.argv; out = pathlib.Path("data/test-shots"); errs = []; sent = []
with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-angle=d3d11", "--enable-gpu"]); pg = b.new_page(viewport={"width": 1440, "height": 900})
    pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("request", lambda r: r.url.endswith("rt/coverage") and sent.append(r.post_data_json))
    if not real: pg.route("**/api/rt/coverage", lambda r: r.fulfill(body=struct.pack("<f", float("inf")) * (r.request.post_data_json["win"]["w"] * r.request.post_data_json["win"]["h"] // 4))); pg.route("**/api/rt/link", lambda r: r.fulfill(json={"paths": [], "ms": 0}))
    def done(): pg.wait_for_timeout(400); pg.wait_for_selector("#spinner", state="hidden", timeout=90000)
    def apply(): pg.click("#apply .primary"); done()
    side = lambda: pg.evaluate("""()=>{const P=planner,c=[...P.cover.values()].at(-1),W=780,A=P.solve(P.byId('A'),P.byId('B'));return {ab:A.ab.m,ba:A.ba.m,ac:P.solve(P.byId('A'),P.byId('C')).ab.m,pat:A.o.pat}}""")
    pg.goto(URL); pg.wait_for_function("window.planner && planner.cover.size>2", timeout=90000); done(); pg.click("[data-fit=stations]"); pg.wait_for_timeout(1200); omni = side()
    pg.select_option("[data-p=kit]", "yagi"); assert pg.input_value("[data-p=aim]") == "B" and "Yagi" in pg.inner_text("#apply"); pg.wait_for_timeout(600); pg.screenshot(path=out / "antenna-draft.png"); apply(); at = side()
    pg.wait_for_timeout(900); pg.screenshot(path=out / "antenna-yagi.png"); ant = next(q["tx"]["ant"] for q in sent[::-1] if q["tx"]["ant"]["kind"] == "beam"); print("sent:", ant)
    pg.select_option("[data-p=aim]", ""); pg.fill("[data-p=az]", str(round(ant["az"] + 180) % 360)); pg.keyboard.press("Tab"); assert "points" in pg.inner_text("#apply"); print(pg.inner_text("#apply b")); apply(); away = side()
    print("omni", omni, "\naimed", at, "\naway", away); assert at["ab"] > omni["ab"] + 3 and at["ab"] - away["ab"] > (8 if real else 17)
    pg.screenshot(path=out / "antenna-away.png"); pg.click("#band [data-k=hf]"); assert not pg.locator("[data-p=aim]").count(); pg.click("#apply .quiet")
    pg.set_viewport_size({"width": 390, "height": 844}); pg.wait_for_timeout(700); assert pg.evaluate("document.documentElement.scrollWidth") <= 390; pg.locator(".st[data-on=true]").screenshot(path=out / "antenna-phone.png"); b.close()
print("antenna errors:", errs or "none"); sys.exit(bool(errs))
