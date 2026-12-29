"""POST and GET /api/channel, on a spare port and without starting the ray tracer.   uv run python tests/gnuradio_api.py"""
import sys, pathlib, json, threading, tempfile, copy; ROOT = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT))
import requests, server
server.CHANNEL = pathlib.Path(tempfile.mkdtemp()) / "channel/latest.json"; h = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler); threading.Thread(target=h.serve_forever, daemon=True).start(); U = f"http://127.0.0.1:{h.server_port}/api/channel"
origin = f"http://127.0.0.1:{h.server_port}"
assert requests.get(origin + "/api/status").json()["service"] == "sg-radio-planner"
assert requests.get(U, headers={"Origin": origin}).status_code == 404
assert requests.get(U, headers={"Host": "other.invalid"}).status_code == 403
assert requests.post(U, json={}, headers={"Origin": "https://other.invalid"}).status_code == 403
assert requests.post(U, json={"x": "a" * 400000}).status_code == 413
good = json.load(open(ROOT / "gnuradio/examples/dvbs2_town.json")); assert requests.get(U).status_code == 404; r = requests.post(U, json={**good, "extra": "<x>"}); assert r.ok, r.text; back = requests.get(U).json(); assert back == good, back
def bad(**k): q = copy.deepcopy(good); q.update(k); r = requests.post(U, json=q); assert r.status_code == 400, (k, r.status_code, r.text)
bad(version=2); bad(snr_db="NaN"); bad(paths=[good["paths"][0]] * 501); bad(paths=[{"delay_ns": -1, "gain_db": 0, "phase_rad": 0}]); bad(bw_hz=0); bad(paths="x"); bad(phy={"mcs": "inf"})
assert requests.post(U, data="{}").status_code == 415; assert requests.get(U).json() == good; print("channel api: all passed")
