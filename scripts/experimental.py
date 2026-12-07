"""Experimental features (D101): list them, or take one out of the codebase for good.

    python scripts/experimental.py list
    python scripts/experimental.py remove NAME     # its code, tests, pages and guide
    python scripts/experimental.py remove --all    # every one (CI checks the app without)

A feature lives in its own folders (backend/mcui/experimental/NAME,
backend/tests/experimental/NAME, frontend/src/experimental/NAME, docs/experimental/NAME.md),
and the rest of the app reaches it only through lines marked "experimental: NAME" (in a
comment: #, // or <!-- -->). Removing it deletes those folders and lines, and adds its name
to WITHDRAWN in backend/mcui/experimental/__init__.py, so its tables (exp_NAME_*) are
dropped at the next start. Then: mark its D-row Withdrawn, and run make lint test.
"""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = Path("backend/mcui/experimental/__init__.py")
NAME = re.compile(r"[a-z][a-z0-9]{1,30}")
# where marked lines may be: the app's code, tests, screenshots and docs, the build files
SCANNED = (
    "backend/mcui",
    "backend/tests",
    "backend/pyproject.toml",
    "frontend/src",
    "frontend/screenshots",
    "frontend/eslint.config.js",
    "frontend/vite.config.ts",
    "docs",
    ".github/workflows",
    "Makefile",
    "README.md",
)
TEXT = {".py", ".ts", ".tsx", ".js", ".md", ".css", ".toml", ".yml", ".yaml"}
WITHDRAWN_HERE = "# withdrawn features go here"


def marker(name: str) -> re.Pattern[str]:
    return re.compile(rf"(#|//|<!--|\{{/\*)\s*experimental: {re.escape(name)}\b")


def features(root: Path = ROOT) -> list[str]:
    """The features listed: marked lines in the registry that aren't comments themselves."""
    found = []
    for line in (root / REGISTRY).read_text().splitlines():
        m = re.search(r"#\s*experimental: ([a-z0-9]+)", line)
        if m and not line.lstrip().startswith("#"):
            found.append(m.group(1))
    return found


def _files(root: Path) -> list[Path]:
    out = []
    for top in SCANNED:
        base = root / top
        if base.is_dir():
            out += [
                p
                for p in base.rglob("*")
                if p.is_file() and p.suffix in TEXT and "node_modules" not in p.parts
            ]
        elif base.is_file():
            out.append(base)
    return out


def adopted(root: Path = ROOT) -> list[str]:
    """The features now part of the app (the registry's ``ADOPTED`` list)."""
    m = re.search(r"^ADOPTED\b[^=]*=\s*\[([^\]]*)\]", (root / REGISTRY).read_text(), re.MULTILINE)
    return re.findall(r'"([a-z0-9]+)"', m.group(1)) if m else []


def remove(name: str, root: Path = ROOT) -> list[str]:
    """Take ``name`` out; returns what changed (paths relative to ``root``)."""
    if not NAME.fullmatch(name):
        raise ValueError(f"not a feature name: {name}")
    if name in adopted(root):  # part of the app: withdrawing it would drop its tables
        raise ValueError(f"{name} is part of the app now (ADOPTED), not an experiment")
    changed = []
    for folder in (
        f"backend/mcui/experimental/{name}",
        f"backend/tests/experimental/{name}",
        f"frontend/src/experimental/{name}",
    ):
        if (root / folder).is_dir():
            shutil.rmtree(root / folder)
            changed.append(folder + "/")
    for doc in [
        *(root / "docs/experimental").glob(f"{name}.md"),
        *(root / "docs/screenshots").glob(f"{name}-*.png"),  # its screenshots
    ]:
        doc.unlink()
        changed.append(str(doc.relative_to(root)))
    mark = marker(name)
    for path in _files(root):
        text = path.read_text()
        if not mark.search(text):
            continue
        lines = text.splitlines(keepends=True)
        path.write_text("".join(line for line in lines if not mark.search(line)))
        changed.append(str(path.relative_to(root)))
    registry = root / REGISTRY
    text = registry.read_text()
    if f'"{name}",' not in text:
        if WITHDRAWN_HERE not in text:
            raise ValueError(f"no '{WITHDRAWN_HERE}' line in {REGISTRY}")
        text = text.replace(WITHDRAWN_HERE, f'{WITHDRAWN_HERE}\n    "{name}",', 1)
        registry.write_text(text)
        if str(REGISTRY) not in changed:
            changed.append(str(REGISTRY))
    return changed


def main(argv: list[str]) -> int:
    if argv[:1] == ["list"]:
        print("\n".join(features()) or "(none)")
        return 0
    if len(argv) == 2 and argv[0] == "remove":
        names = features() if argv[1] == "--all" else [argv[1]]
        for name in names:
            for path in remove(name):
                print(f"{name}: {path}")
        if argv[1] != "--all":
            print("Now mark its D-row in agents.md Withdrawn, and run make lint test.")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
