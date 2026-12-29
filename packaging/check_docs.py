"""Check generated documentation before copying it into the installer and ZIP."""
import re
import sys
from pathlib import Path
from urllib.parse import unquote


def check_docs(html):
    if not (html / "index.html").is_file():
        raise SystemExit("Missing Doxygen home page")
    # Doxygen 1.18 puts underscore-prefixed names on the first page but
    # generates links to a missing file. This also shifts the A link.
    first = html / "functions.html"
    if first.is_file() and 'id="index__5F"' in first.read_text(encoding="utf-8"):
        for page in html.glob("functions*.html"):
            data = page.read_bytes()
            fixed = data.replace(b'href="functions__.html#index__"', b'href="functions.html#index__5F"')
            fixed = fixed.replace(b'href="#index__"', b'href="#index__5F"')
            if (html / "functions_a.html").is_file():
                fixed = fixed.replace(b'href="functions.html#index_a"', b'href="functions_a.html#index_a"')
            if fixed != data:
                page.write_bytes(fixed)

    root = Path(__file__).resolve().parents[1].as_posix().casefold()
    for page in html.rglob("*"):
        if page.suffix not in {".html", ".js", ".css"}:
            continue
        text = unquote(page.read_text(encoding="utf-8")).replace("\\", "/").casefold()
        if root in text or re.search(r"[a-z]:/(?:program files|users)/", text):
            raise SystemExit(f"Local build path found in {page.name}")


if __name__ == "__main__":
    check_docs(Path(sys.argv[1]))
