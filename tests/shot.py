"""Screens of each band after the spinner clears.  uv run python tests/shot.py OUTDIR [band ...]"""
import sys, time, pathlib, os
from playwright.sync_api import sync_playwright
URL = os.environ.get("PLANNER_URL", "http://localhost:8317/")
out = pathlib.Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True); bands = sys.argv[2:] or ["vhf", "hf", "c"]
with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-angle=d3d11", "--enable-gpu"]); pg = b.new_page(viewport={"width": 1440, "height": 900})
    pg.on("console", lambda m: m.type == "error" and print("console", m.text[:300])); pg.on("pageerror", lambda e: print("PAGEERROR", e))
    pg.goto(URL); pg.wait_for_function("window.planner", timeout=30000); pg.wait_for_selector("#spinner:not([hidden])"); pg.wait_for_timeout(900); pg.screenshot(path=out / "spinner.png"); pg.click("[data-fit=stations]")
    for k in bands:
        t = time.time(); k != "vhf" and (pg.click(f"#band [data-k={k}]"), pg.click("#apply .primary")); pg.wait_for_timeout(300)
        pg.wait_for_selector("#spinner", state="hidden", timeout=90000); print(k, round(time.time() - t, 1), "s", pg.inner_text("#engine")); pg.wait_for_timeout(1200); pg.screenshot(path=out / f"{k}.png")
    b.close()
