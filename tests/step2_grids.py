"""Candidate rules for turning four 5 m cells into one of 10 m, written for tests/step2.mjs.  uv run python tests/step2_grids.py <folder>"""
import pathlib, sys
import numpy as np
root = pathlib.Path(__file__).resolve().parent.parent; sys.path.insert(0, str(root / "pipeline")); import build
out = pathlib.Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True); H, W = np.load(root / "data/rt/boonlay/dtm.npy").shape
L = [np.load(root / f"data/rt/boonlay/{n}.npy").reshape(H // 2, 2, W // 2, 2).transpose(0, 2, 1, 3).reshape(H // 2, W // 2, 4) for n in ("dtm", "bld", "can", "cb", "bid")]
for b in (1, 2, 3):
    for w in (1, 2, 3):
        for top in ("mean", "max"):
            for n, a in zip(("dtm", "bld", "can", "cb"), build.coarse(*L, need=b, wood=w, top=top)): a.tofile(out / f"{b}{w}{top}.{n}")
