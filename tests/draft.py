"""Changes wait for Apply: nothing on the map moves until then, and Apply always traces the station again."""
import sys, pathlib, os
from playwright.sync_api import sync_playwright
URL = os.environ.get("PLANNER_URL", "http://localhost:8317/")
out = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "data/test-shots"); out.mkdir(parents=True, exist_ok=True); errs = []
with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-angle=d3d11", "--enable-gpu"]); pg = b.new_page(viewport={"width": 1440, "height": 900}); calls = []
    pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("console", lambda m: m.type == "error" and errs.append(m.text)); pg.on("request", lambda r: "/api/rt/" in r.url and calls.append(r.url.split("/")[-1]))
    def done(): pg.wait_for_timeout(300); pg.wait_for_selector("#spinner", state="hidden", timeout=90000)
    rays = []; pg.on("request", lambda r: r.url.endswith("rt/coverage") and rays.append(r.post_data_json["rays"])); dense = lambda: sum(n > min(rays) for n in rays)
    answered = []; pg.on("requestfinished", lambda r: r.url.endswith("rt/coverage") and answered.append(r.post_data_json["rays"]))
    pg.goto(URL); pg.wait_for_function("window.planner && document.querySelector('#engine').textContent.startsWith('Ray traced') && planner.cover.size>2", timeout=90000); done(); pg.click("[data-fit=stations]"); pg.wait_for_timeout(1200)
    area = lambda: pg.inner_text("#legend li:first-child .muted"); margin = lambda: pg.inner_text("#budget .sum:last-of-type")
    pg.click("#dir >> text=Sends"); pg.click("#apply .primary"); done(); pg.wait_for_timeout(500)
    a0, m0 = area(), margin(); calls.clear()
    pg.fill("[data-p=power]", "5"); pg.keyboard.press("Tab"); pg.wait_for_timeout(500)
    assert pg.is_visible("#apply") and "power 50 to 5 W" in pg.inner_text("#apply"), pg.inner_text("#apply")
    assert (area(), margin()) == (a0, m0) and not calls, ("nothing changes before Apply", a0, m0, area(), margin(), calls); pg.screenshot(path=out / "draft.png")
    pg.click("#apply .quiet"); assert pg.input_value("[data-p=power]") == "50" and not pg.is_visible("#apply"), "undo"
    pg.fill("[data-p=power]", "5"); pg.keyboard.press("Tab"); pg.click("#apply .primary"); pg.wait_for_selector("#spinner:not([hidden])"); done()
    assert "coverage" in calls and "link" in calls, calls; assert area() != a0 and margin() != m0 and not pg.is_visible("#apply"); print("power 50 to 5 W:", a0, "to", area(), "| calls", calls)
    calls.clear(); pg.click("#band [data-k=uhf]"); pg.wait_for_timeout(300); assert not calls and pg.evaluate("planner.S.band") == "vhf" and pg.evaluate("planner.D.band") == "uhf"; pg.click("#apply .quiet"); assert pg.input_value("#freq") == "145.5"
    pg.click("#add"); pg.mouse.click(1000, 330); pg.wait_for_timeout(300); assert pg.locator(".pin[data-draft=true]").count() == 1 and pg.evaluate("planner.S.stations.length") == 3
    pg.keyboard.press("Control+Enter"); pg.wait_for_selector("#spinner:not([hidden])"); done(); assert pg.evaluate("planner.S.stations.length") == 4 and pg.locator(".pin[data-draft=true]").count() == 0
    pg.fill("[data-p=name]", "Hill"); pg.keyboard.press("Tab"); assert not pg.is_visible("#apply"), "a name needs no Apply"
    pg.click("[data-act=del]"); assert "Remove D" in pg.inner_text("#apply") or "remove D" in pg.inner_text("#apply"); pg.click("#apply .quiet"); assert pg.locator(".st").count() == 4
    # The dense pass: waits while something is being changed, starts once left alone, and arrives
    pg.wait_for_function("document.querySelector('#engine').textContent.startsWith('Ray traced')", timeout=60000); pg.fill("[data-p=height]", "9"); pg.keyboard.press("Tab"); pg.click("#apply .primary"); pg.wait_for_selector("#spinner:not([hidden])"); done()
    before = dense(); pg.fill("[data-p=height]", "7"); pg.keyboard.press("Tab"); pg.wait_for_timeout(5000); assert dense() == before and pg.is_visible("#apply"), "an unapplied change must hold back the dense pass"
    pg.click("#apply .quiet"); n = len(answered); pg.wait_for_function("document.querySelector('#engine').textContent.includes('Sharpening')"); assert dense() == before, "still quiet right after input"
    for _ in range(80):
        if any(x > min(rays) for x in answered[n:]): break
        pg.wait_for_timeout(500)
    else: raise AssertionError("dense pass never arrived")
    print("dense pass: held during an edit, then arrived")
    b.close()
print("draft errors:", errs or "none"); sys.exit(bool(errs))
