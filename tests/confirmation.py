"""No model weights or live imagery needed. Run with python tests/confirmation.py."""
import gzip
import json
import pathlib
import sys
from unittest.mock import patch

import numpy as np

root = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "pipeline"))
import cv_confirm as cv

# Full and gentle blends both require agreement, including the exact boundary.
data = dict(f=np.full(7, 20.), size=["mid"] * 7, has=np.ones(7, bool),
            tier=np.array(["high", "high", "medium", "medium", "medium", "medium", "low"]),
            nv=np.array([2, 2, 2, 2, 1, 1, 2]))
with patch.object(cv, "cv_height", return_value=np.array([25., 25.1, 15., 14.9, 25., 27., 20.])), \
     patch.object(cv, "cv_share", return_value=np.full(7, .1)):
    result = cv.policy(data, {"fused_factor": {"mid": 1.}})
    assert result["c"].tolist() == [1, 0, 1, 0, 1, 0, 0]

for region in ("singapore", "boonlay"):
    with gzip.open(root / f"pipeline/heights_cv_{region}.json.gz") as stream:
        data = json.load(stream)
    entries = data["buildings"]
    estimates = [e for e in entries.values() if "h" in e]
    assert all(("l" in e) == bool(e.get("c")) for e in estimates)
    assert sum(bool(e.get("c")) for e in estimates) == data["meta"]["counts"]["unmapped_confirmed"]
    if region == "singapore":
        for key in ("w453940563", "w543805458"):
            assert "c" not in entries[key] and "l" not in entries[key]
    print(region, "confirmation checks passed")
