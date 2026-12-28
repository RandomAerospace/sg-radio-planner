"""Do the pilot's height rules hold elsewhere? Compares the free photo reader's areas with the model, by source.
uv run python tests/area_heights.py   (after pipeline/verify_heights.py area --region singapore --name ...)"""
import json, pathlib, sys
import numpy as np
root = pathlib.Path(__file__).resolve().parent.parent; D = {f.stem[5:]: [v for v in json.load(open(f)).values() if v["read"]] for f in sorted((root / "data/heights/singapore").glob("area_*.json"))}
hdb = [v["read"] / v["model"] for L in D.values() for v in L if v["stratum"] == "hdb"]; pilot = 1.154; print(f"reader on HDB blocks, whose storeys are official: {np.median(hdb) - 1:+.0%} here (n {len(hdb)}), +15% in the pilot"); bias = float(np.median(hdb)) if len(hdb) >= 15 else pilot
print("model against reader, reader's own bias divided out: n, median bias, typical miss")
for n, L in [*D.items(), ("all", sum(D.values(), []))]:
    out = []
    for s in ("hdb", "floors", "mapped", "big", "small"):
        e = np.array([v["model"] / (v["read"] / bias) - 1 for v in L if v["stratum"] == s])
        if len(e): out.append(f"{s} {len(e)}: {np.median(e):+.0%}, {np.median(abs(e)):.0%}")
    print(f"{n:18}", " | ".join(out))
