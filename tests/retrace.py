"""Force a failed retrace after Apply and compare every cell with the saved path model."""
import os
import struct
from playwright.sync_api import sync_playwright

url = os.environ.get("PLANNER_URL", "http://127.0.0.1:8317/").split("?")[0]
with sync_playwright() as browser:
    chromium = browser.chromium.launch(args=["--use-angle=d3d11", "--enable-gpu"])
    page = chromium.new_page(viewport={"width": 1440, "height": 900})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    offline = False

    def coverage(route):
        if offline:
            return route.fulfill(status=503, json={"error": "test outage"})
        win = route.request.post_data_json["win"]
        route.fulfill(body=struct.pack("<f", 1.0) * (win["w"] * win["h"] // 4))

    page.route("**/api/status", lambda route: route.fulfill(json={"state": "ready"}))
    page.route("**/api/rt/coverage", coverage)
    page.route("**/api/rt/link", lambda route: route.fulfill(json={"paths": [], "ms": 0}))
    for region in ("boonlay", "singapore"):
        offline = False
        page.goto(url + "?region=" + region)
        page.wait_for_function("""() => window.planner?.cover.size >= 3 &&
            [...planner.cover.values()].every(c => !c.rough && c.pathBest && c.passes === 2)""", timeout=120000)
        assert page.evaluate("""() => {
            window.savedGrids = [...planner.cover.values()].map(c => [c, c.pathBest.slice()]);
            return savedGrids.every(([c, path]) => path.some((v, i) => v !== c.best[i]));
        }""")
        offline = True
        # Singapore inherits the pilot power on first use.
        page.fill("[data-p=power]", "10" if page.input_value("[data-p=power]") == "5" else "5")
        page.keyboard.press("Tab")
        page.click("#apply .primary")
        page.wait_for_function("document.querySelector('#engine').textContent.includes('Path model only')", timeout=30000)
        restored = page.evaluate("""() => savedGrids.filter(([c]) => !c.rays).map(([c, path]) =>
            c.passes === 0 && !c.raw && !c.pathBest && path.every((v, i) => v === c.best[i]))""")
        assert restored == [True], (region, restored)
        print(region, "restored the changed station's path model")
    chromium.close()
    assert not errors, errors
