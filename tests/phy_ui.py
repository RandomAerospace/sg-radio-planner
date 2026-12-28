"""Data link numbers in the app: DVB-S2 at 1280 MHz, Wi-Fi, map colours, channel export.   uv run python tests/phy_ui.py [real]
Without `real`, made-up paths stand in for the ray tracer, so no GPU is used."""
import sys, struct, json, math, pathlib, os
from playwright.sync_api import sync_playwright
sys.stdout.reconfigure(encoding="utf-8"); URL = os.environ.get("PLANNER_URL", "http://localhost:8317/")
real = "real" in sys.argv; out = pathlib.Path("data/test-shots"); errs = []; posted = []
def link(r):
    q = r.request.post_data_json; a, b = q["tx"], q["rx"]; P = lambda t: [t["e"], t["n"], t["z"]]; d = math.dist(P(a), P(b)); fs = 32.45 + 20 * math.log10(q["f"]) + 20 * math.log10(d / 1000)
    r.fulfill(json={"ms": 1, "paths": [{"loss": fs + x, "phase": i, "kinds": ["reflection"] * bool(i), "len": d + m, "foliage": 0, "pts": [P(a), P(b)]} for i, (x, m) in enumerate([(0, 0), (7, 24), (11, 61), (14, 130), (19, 260)])]})
with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-angle=d3d11", "--enable-gpu"]); ctx = b.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True); pg = ctx.new_page()
    pg.on("pageerror", lambda e: errs.append(e.stack[:300])); pg.on("console", lambda m: m.type == "error" and "ERR_FAILED" not in m.text and errs.append(m.text))
    if not real: pg.route("**/api/rt/coverage", lambda r: r.fulfill(body=struct.pack("<f", float("inf")) * (r.request.post_data_json["win"]["w"] * r.request.post_data_json["win"]["h"] // 4))); pg.route("**/api/rt/link", link)
    else: pg.route("**/api/rt/coverage", lambda r: r.continue_() if r.request.post_data_json["rays"] <= 1e8 else r.abort())
    pg.route("**/api/channel", lambda r: (posted.append(r.request.post_data_json), r.fulfill(json={"ok": True})))
    def done(): pg.wait_for_timeout(400); pg.wait_for_selector("#spinner", state="hidden", timeout=90000)
    def apply(): pg.click("#apply .primary"); done()
    pg.goto(URL); pg.wait_for_function("window.planner && planner.cover.size>2", timeout=90000); done(); pg.click("[data-fit=stations]"); pg.wait_for_timeout(1200)
    pg.click("#band [data-k=l]"); pg.select_option("#mode", "dvbs2"); assert pg.input_value("[data-phy=bw]") == "2" and "DVB-S2" in pg.inner_text("#apply"); apply()
    text = lambda: pg.inner_text("#perf"); pg.click("[data-tab=perf]"); pg.wait_for_timeout(700); pg.screenshot(path=out / "phy-dvb.png"); print(text(), "\n")
    for w in ("SNR", "Es/N0", "BER", "Net bit rate", "Shannon", "Delay spread", "K-factor"): assert w in text(), w
    legend = lambda: pg.inner_text("#legend")
    for k in ("snr", "ber", "rate"): pg.select_option("#show", k); pg.wait_for_timeout(700); pg.screenshot(path=out / f"phy-map-{k}.png"); print(k, legend().split("Throughput")[1].split("Whole net")[0].split("\n"))
    pg.mouse.move(1000, 250); pg.mouse.move(1010, 255); pg.wait_for_timeout(300); tip = pg.inner_text("#tip"); print("tip:", tip); assert "SNR" in tip
    before = pg.evaluate("planner.channelFile(planner.solve(planner.byId('A'),planner.byId('B')))")
    pg.select_option("[data-phy=mc]", "28"); pg.fill("[data-phy=bw]", "4"); pg.keyboard.press("Tab"); assert "32APSK 9/10" in pg.inner_text("#apply") and "4 MHz" in pg.inner_text("#apply") and pg.evaluate("planner.S.phy.bw") == 2; apply()
    pg.click("#phy summary"); pg.fill("[data-phy=int]", "-85"); pg.keyboard.press("Tab"); pg.fill("[data-phy=speed]", "50"); pg.keyboard.press("Tab"); apply(); t = text(); assert "SINR" in t and "Doppler" in t and "4 MHz" in t; pg.screenshot(path=out / "phy-interference.png")
    pg.fill("[data-phy=int]", ""); pg.keyboard.press("Tab"); pg.select_option("[data-phy=mc]", "0"); pg.fill("[data-phy=bw]", "2"); pg.keyboard.press("Tab"); apply(); assert "SINR" not in text()
    with pg.expect_download() as dl: pg.click("#export")
    q = json.load(open(dl.value.path())); pg.wait_for_timeout(300); assert posted and posted[-1] == q and "GNU Radio can read" in pg.inner_text("#exported")
    s = 10 * math.log10(sum(10 ** (x["gain_db"] / 10) for x in q["paths"])); print("export", {k: v for k, v in q.items() if k != "paths"}, len(q["paths"]), q["paths"][:2])
    assert abs(q["tx_dbm"] + s - q["rx_dbm"]) < 1e-6 and abs(q["rx_dbm"] - q["noise_dbm"] - q["snr_db"]) < 1e-9 and min(x["delay_ns"] for x in q["paths"]) == 0 and q["bw_hz"] == 2e6 and set(q["phy"]) == {"modcod", "rolloff", "symbol_rate"}
    pg.select_option("#unit", "@A"); assert "same as A" in pg.inner_text("#apply").replace("Same", "same"); apply(); pg.select_option("#show", "signal")
    pg.click("#band [data-k=s]"); pg.select_option("#mode", "wifi"); apply(); pg.wait_for_timeout(400); pg.screenshot(path=out / "phy-wifi.png"); print("\n" + text()); assert "Throughput after overhead" in text() and ("guard time" in text() or "every echo" in text())
    pg.click("#band [data-k=vhf]"); apply(); assert "BER" not in text() and "SNR" in text() and not pg.locator("#show option[value=rate]").count()
    pg.click("#band [data-k=l]"); pg.select_option("#mode", "dvbs2"); apply(); pg.set_viewport_size({"width": 390, "height": 844}); pg.wait_for_timeout(700); assert pg.evaluate("document.documentElement.scrollWidth") <= 390
    pg.screenshot(path=out / "phy-phone.png", full_page=True); b.close()
print("phy errors:", errs or "none"); sys.exit(bool(errs))
