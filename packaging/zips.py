"""Zip the map and the documentation for the release page. Called by build.ps1: zips.py ROOT MAP VERSION"""
import pathlib, sys, zipfile
from map_files import map_files

root, src, version = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3]


def pack(name, items):
    with zipfile.ZipFile(root / "dist" / name, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for path, arc in items: z.write(path, arc)


files = [(path, relative.as_posix()) for path, relative in map_files(src, source=True)]
pack(f"sg-radio-planner-map-{version}.zip", files + [(root / n, f"map-licence/{pathlib.Path(n).name}") for n in ("NOTICE.txt", "licenses/odbl-1.0.txt", "licenses/cc-by-nc-4.0.txt", "docs/data-sources.md", "docs/base-map.md", "docs/cv-height-model.md")])
html = root / "build/docs/html"
pack(f"sg-radio-planner-docs-{version}.zip", [(p, p.relative_to(html).as_posix()) for p in sorted(html.rglob("*")) if p.is_file()])
