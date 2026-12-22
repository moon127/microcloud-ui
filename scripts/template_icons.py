"""The app templates' icons (D116): each template's `icon:` file, fetched from
dashboard-icons (homarr-labs, Apache-2.0) at a pinned commit into
frontend/public/template-icons/, which the app serves from its own origin.

    .venv/bin/python scripts/template_icons.py          # fetch what's missing
    .venv/bin/python scripts/template_icons.py --check  # only check (CI-safe, no network)

Served from the app's own origin, an SVG opened on its own could run script as the app.
What protects against that is the policy the app sends with these files (no script,
nothing fetched, sandboxed) and cards showing them in <img>, where SVG runs nothing. The
check here is a tripwire, not a sanitiser: a file with a script, an event handler,
entities, an encoded or javascript: link or anything external is refused, and so is
anything over 200 KiB. Moving to a newer icon set is
changing ``COMMIT`` and running it again; files no template names are removed.
"""

from __future__ import annotations

import argparse
import re
import sys
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "backend/mcui/kubernetes/templates"
OUT = ROOT / "frontend/public/template-icons"
COMMIT = "a3b1928ca23eb004d33577c7473474aeb0d58bef"  # homarr-labs/dashboard-icons, 2026-12-02
SOURCE = "https://raw.githubusercontent.com/homarr-labs/dashboard-icons/{commit}/{kind}/{name}"
MAX_BYTES = 200 * 1024
UNSAFE = re.compile(  # links only within the file (#id): never out of it (review)
    rb"<[a-z]*:?script|[\s/\"']on[a-z]+\s*=|javascript|<!DOCTYPE|<!ENTITY|&#|<foreignObject"
    rb"|<iframe|<embed|href\s*=\s*[\"']?[^#\"'\s]|url\(\s*[\"']?[^#\"'\s)]|@import",
    re.I,
)


def wanted() -> set[str]:
    out = set()
    for f in sorted(TEMPLATES.glob("*.yaml")):
        icon = (yaml.safe_load(f.read_text()) or {}).get("icon")
        if icon:
            out.add(str(icon))
    return out


def safe(name: str, data: bytes) -> str:
    """Why ``data`` can't be served ("" if it can)."""
    if len(data) > MAX_BYTES:
        return f"{name}: {len(data)} bytes, over {MAX_BYTES}"
    if name.endswith(".svg"):
        if b"<svg" not in data[:2048].lower():
            return f"{name}: not an SVG"
        if UNSAFE.search(data):
            return f"{name}: has script or active content"
    elif not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return f"{name}: not a PNG"
    return ""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true", help="check only, fetch nothing")
    args = ap.parse_args()
    names = wanted()
    OUT.mkdir(parents=True, exist_ok=True)
    problems = []
    for name in sorted(names):
        path = OUT / name
        if not path.exists() and not args.check:
            kind = name.rsplit(".", 1)[1]
            url = SOURCE.format(commit=COMMIT, kind=kind, name=name)
            with urllib.request.urlopen(url, timeout=30) as r:  # noqa: S310 (a fixed https URL)
                data = r.read(MAX_BYTES + 1)
            if why := safe(name, data):
                problems.append(why)
                continue
            path.write_bytes(data)
            print("fetched", name)
        if not path.exists():
            problems.append(f"{name}: missing (run without --check)")
        elif why := safe(name, path.read_bytes()):
            problems.append(why)
    for extra in sorted({p.name for p in OUT.iterdir()} - names):
        if args.check:
            problems.append(f"{extra}: no template uses it")
        else:
            (OUT / extra).unlink()
            print("removed", extra)
    for p in problems:
        print("PROBLEM", p, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
