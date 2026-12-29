"""Verify the offline switch using the same local server as the UI tests."""
import os
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright

url = os.environ.get("PLANNER_URL", "http://localhost:8317/").split("?")[0]
unexpected = []
errors = []


def route(request_route):
    dest = urlsplit(request_route.request.url)
    if dest.scheme in ("http", "https") and (
        dest.netloc != urlsplit(url).netloc or dest.path in ("/api/satellites", "/api/ionosphere")
    ):
        unexpected.append(dest.geturl())
        request_route.abort()
    else:
        request_route.continue_()


with sync_playwright() as p:
    browser = p.chromium.launch(args=["--use-angle=d3d11", "--enable-gpu"])
    page = browser.new_page()
    page.route("**/*", route)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(url + "?offline=1&region=boonlay")
    page.wait_for_function("window.planner && planner.cover.size > 0", timeout=60000)
    assert "offline" in page.inner_text("#region")
    assert page.locator('input[name="base"][value="street"]').count() == 0
    page.eval_on_selector("#mapdata", """e => { e.value = 'singapore';
        e.dispatchEvent(new Event('change', {bubbles: true})); }""")
    page.wait_for_url("**region=singapore*")
    page.wait_for_function("window.planner && planner.cover.size > 0", timeout=60000)
    assert "offline=1" in page.url and "offline" in page.inner_text("#region")
    browser.close()
assert not errors and not unexpected, (errors, unexpected)
print("Offline mode passed in both regions")
