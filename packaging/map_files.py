"""Allowlisted release map files shared by the offline installer and map ZIP."""
import gzip
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGIONS = ("singapore", "boonlay")
APP_FILES = ("boundary.geojson", "buildings.json", "meta.json", "names.json", "sentinel1.jpg", "sentinel2.jpg")
RT_FILES = ("buildings.npz", "trees.npy", "trees_idx.json", *(
    f"{layer}{suffix}.npy" for layer in ("bid", "bld", "can", "cb", "dtm") for suffix in ("", "10")
))
SOURCE_FILES = ("footprints.jsonl", "treecheck.npy")


def checked(path):
    if not path.is_file() or path.resolve() != path.absolute() or not path.stat().st_size:
        raise ValueError(f"Missing, linked or empty map file: {path}")
    return path


def map_files(src, *, source):
    src = src.resolve()
    regions = json.loads((ROOT / "pipeline/regions.json").read_text(encoding="utf-8"))
    files = []
    for region in REGIONS:
        app, rt = src / "app/data" / region, src / "data/rt" / region
        files.extend(checked(app / name) for name in APP_FILES)
        files.extend(checked(rt / name) for name in RT_FILES)
        if source:
            files.extend(checked(rt / name) for name in SOURCE_FILES)
        meta = json.loads((app / "meta.json").read_text(encoding="utf-8"))
        buildings = json.loads((app / "buildings.json").read_text(encoding="utf-8"))
        with gzip.open(ROOT / f"pipeline/heights_cv_{region}.json.gz") as stream:
            table = json.load(stream)["buildings"]
        confirmed = {key for key, item in table.items() if item.get("c")}
        for patch in (ROOT / "pipeline").glob("checked_*.json"):
            confirmed.update(json.loads(patch.read_text(encoding="utf-8")))
        total = meta["qa"]["buildings"]
        if (len(buildings["c"]) != total or sum(buildings["c"]) != meta["qa"]["checked"]
                or buildings["checked"] != meta["qa"]["checked"]):
            raise ValueError(f"Inconsistent building counts for {region}")
        with checked(rt / "footprints.jsonl").open(encoding="utf-8") as footprints:
            for line, flag in zip(footprints, buildings["c"], strict=True):
                item = json.loads(line.split("\t", 1)[0])
                expected = item["o"] in confirmed
                if (bool(item.get("c")) != expected or bool(flag) != expected
                        or (item["s"] in ("cv_levels", "cv_fused") and not expected and item.get("l"))):
                    raise ValueError(f"Stale photo flags or floors in {region} at {item['o']}")
        bounds = regions[region]["svy21"]
        cell = regions[region]["cell"]
        e0, n0, e1, n1 = bounds
        if (meta["id"], meta["cell"], meta["e0"], meta["n1"], meta["w"], meta["h"]) != (
            region, cell, e0, n1, (e1-e0)//cell, (n1-n0)//cell
        ):
            raise ValueError(f"Wrong region or grid for {region}")
        index = json.loads((rt / "trees_idx.json").read_text(encoding="utf-8"))
        count = meta["qa"]["forest"]["street_trees"]
        if count <= 0 or (index["e0"], index["n1"], index["start"][-1]) != (e0, n1, count):
            raise ValueError(f"Missing or inconsistent street trees for {region}")
        low, high = meta["tiles"]["minzoom"], meta["tiles"]["maxzoom"]
        if not 0 <= low <= high <= 22:
            raise ValueError(f"Invalid zoom range for {region}")
        for zoom in range(low, high + 1):
            tiles = []
            folder = app / "tiles" / str(zoom)
            for tile in sorted(folder.glob("*/*.pbf")):
                if not re.fullmatch(r"[0-9]+/[0-9]+[.]pbf", tile.relative_to(folder).as_posix()):
                    continue
                if max(int(tile.parent.name), int(tile.stem)) >= 2**zoom:
                    raise ValueError(f"Invalid tile coordinates: {tile}")
                tiles.append(checked(tile))
            stats = meta["qa"]["tiles"][str(zoom)]
            if not tiles or (len(tiles), sum(t.stat().st_size for t in tiles)) != (stats["tiles"], stats["bytes"]):
                raise ValueError(f"Tile count or size mismatch for {region} at zoom {zoom}")
            files.extend(tiles)
    return [(path, path.relative_to(src)) for path in files]


if __name__ == "__main__":
    src, app = map(Path, sys.argv[1:])
    for path, relative in map_files(src, source=False):
        destination = app / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)
