"""A real link from the app, sent to GNU Radio with the Export button.   uv run python tests/end_to_end.py dvbs2 [from to]   or   ... wifi [metres]
Then run the matching script in gnuradio/ and compare it with the numbers printed here."""
import sys, json, pathlib, os
from playwright.sync_api import sync_playwright
URL = os.environ.get("PLANNER_URL", "http://localhost:8317/")
mode, a, b_ = (sys.argv[1:] + ["dvbs2", "A", "C"][len(sys.argv) - 1:])[:3]; metres = 60
if mode == "wifi": metres, a = int((sys.argv[2:] + [60])[0]), "A"
with sync_playwright() as p:
    b = p.chromium.launch(args=["--use-angle=d3d11", "--enable-gpu"]); pg = b.new_page(viewport={"width": 1440, "height": 900}); pg.route("**/api/rt/coverage", lambda r: r.continue_() if r.request.post_data_json["rays"] <= 1e8 else r.abort())
    def done(): pg.wait_for_timeout(400); pg.wait_for_selector("#spinner", state="hidden", timeout=90000)
    pg.goto(URL); pg.wait_for_function("window.planner && planner.cover.size>2", timeout=90000); done()
    pg.click(f"#band [data-k={'l' if mode == 'dvbs2' else 's'}]"); pg.select_option("#mode", mode); pg.click("#apply .primary"); done(); pg.click("[data-tab=perf]")
    if mode == "wifi":  # a small cell: two ends on an open street between blocks of flats, `metres` apart
        d = pg.evaluate("""async metres=>{const E=await import('/js/engine.js'),P=planner,g=P.grid,k=Math.round(metres/g.cell),free=(c,r)=>!g.bld[r*g.w+c]&&!g.can[r*g.w+c],near=(c,r)=>{let n=0;for(let y=-6;y<=6;y++)for(let x=-6;x<=6;x++)if(g.bld[(r+y)*g.w+c+x]>200)n++;return n};
          let best=[0];for(let r=100;r<Math.min(1000,g.h-9);r+=3)for(let c=100;c<Math.min(1300,g.w-k-9);c+=3){let ok=true;for(let i=-1;i<=k+1&&ok;i++)ok=free(c+i,r)&&free(c+i,r+1);if(ok){const q=near(c,r)+near(c+k,r);if(q>best[0])best=[q,c,r]}}
          const at=(c,r)=>E.toLonLat(g.e0+(c+.5)*g.cell,g.n1-(r+.5)*g.cell),[,c,r]=best;for(const [id,x,h] of [['A',c,4],['B',c+k,1.5]]){const s=P.D.stations.find(q=>q.id===id),[lon,lat]=at(x,r);Object.assign(s,{lon,lat,mount:'ground',height:h})}P.apply();return best}""", metres); done(); b_ = "B"; print("street spot", d)
    pg.evaluate("p=>{planner.S.pair=p}", [a, b_]); pg.click("[data-tab=link]"); pg.click("[data-tab=perf]"); pg.wait_for_timeout(500); pg.screenshot(path=f"data/test-shots/e2e-{mode}.png")
    pg.click("#export"); pg.wait_for_timeout(1200); print(pg.inner_text("#perf")); b.close()
