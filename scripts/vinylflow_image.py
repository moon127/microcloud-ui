"""Our build of VinylFlow's image, for the app template (upstream publishes none).

    python scripts/vinylflow_image.py version TAG
    python scripts/vinylflow_image.py plan TAG SHA [--rebuild] [--built REVISION] < tags
    python scripts/vinylflow_image.py pin IMAGE_TAG

``version`` prints the version of upstream's release tag (``v0.2.0-beta19`` →
``0.2.0-beta19``), or fails: the tag comes from someone else's repository, so only a
plain version goes further, and never one ending ``-rN`` (our rebuilds' suffix).

``plan`` takes that tag, the commit it points at, the image tags already published (one
a line, on stdin) and, when the version is published, the commit it was built from
(``--built``); it prints the tag to build, or nothing: the version when it hasn't been
built; with ``--rebuild`` (Mondays, for fixes in Ubuntu's packages) the next ``-rN`` of
it (``-r2`` first), so an image that's running never changes under its tag. It fails if
upstream's tag now points at another commit than the one built (moved or re-released:
that's new code, never to be passed off as a rebuild).

``pin`` points the template at that tag, bumps its version and moves the tag in the
users' guide's list of images (the workflow then opens a pull request: nothing reaches
users until it's merged). It prints ``unchanged`` when the template already has it.
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "backend/mcui/kubernetes/templates/vinylflow.yaml"
GUIDE = ROOT / "docs/kubernetes/templates.md"
IMAGE = "ghcr.io/moon127/vinylflow"
UPSTREAM_TAG = re.compile(  # [0-9], not \d: that matches other scripts' digits (review)
    r"v?([0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}(?:-[A-Za-z0-9]{1,20}(?:\.[A-Za-z0-9]{1,20})?)?)"
)
IMAGE_TAG = re.compile(UPSTREAM_TAG.pattern[2:] + r"(?:-r[0-9]{1,4})?")  # no leading v
REBUILD = re.compile(r"-r[0-9]+$")
SHA = re.compile(r"[0-9a-f]{40}")


def version(tag: str) -> str:
    m = UPSTREAM_TAG.fullmatch(tag)
    if not m or REBUILD.search(m.group(1)):  # 1.0.0-r2 would be our rebuild's tag (review)
        raise ValueError(f"not a release tag: {tag!r}")
    return m.group(1)


def plan(tag: str, sha: str, existing: set[str], rebuild: bool = False, built: str = "") -> str:
    v = version(tag)
    if not SHA.fullmatch(sha) or (built and not SHA.fullmatch(built)):
        raise ValueError(f"not a commit: {sha!r} {built!r}")
    if v not in existing:
        return v
    if built and built != sha:
        raise ValueError(f"upstream's {tag} moved: {v} was built from {built}, it's now {sha}")
    if not rebuild:
        return ""
    if not built:  # nothing to compare with: never rebuild blind (review)
        raise ValueError(f"{v} is published but its commit isn't known")
    runs = [int(m.group(1)) for t in existing if (m := re.fullmatch(re.escape(v) + r"-r(\d+)", t))]
    return f"{v}-r{max(runs, default=1) + 1}"


def _replace(path: Path, text: str) -> Path:
    """A temporary file beside ``path`` holding ``text``, to os.replace() it with."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(fd, "w") as f:
        f.write(text)
    return Path(tmp)


def pin(tag: str, path: Path = TEMPLATE, guide: Path = GUIDE) -> bool:
    if not IMAGE_TAG.fullmatch(tag):
        raise ValueError(f"not an image tag: {tag!r}")
    text = path.read_text()
    image = re.compile(rf"^(\s+image: ){re.escape(IMAGE)}:(\S+)$", re.M)
    found = image.findall(text)
    if len(found) != 1:
        raise ValueError(f"{path.name}: expected one {IMAGE} image, found {len(found)}")
    old = found[0][1]
    if old == tag:
        return False
    doc = guide.read_text()
    listed = f"`{IMAGE}:{old}`"
    if doc.count(listed) != 1:
        raise ValueError(f"{guide.name}: expected {listed} once, found {doc.count(listed)}")
    text = image.sub(lambda m: f"{m.group(1)}{IMAGE}:{tag}", text)
    text, n = re.subn(
        r"^version: (\d+)$", lambda m: f"version: {int(m.group(1)) + 1}", text, flags=re.M
    )
    if n != 1:
        raise ValueError(f"{path.name}: no top-level version to bump")
    # both written aside first, then swapped in: never one moved without the other (review)
    new_doc, new_text = _replace(guide, doc.replace(listed, f"`{IMAGE}:{tag}`")), None
    try:
        new_text = _replace(path, text)
    except BaseException:
        new_doc.unlink()
        raise
    os.replace(new_doc, guide)
    os.replace(new_text, path)
    return True


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "version":
        print(version(argv[1]))
        return 0
    if len(argv) >= 3 and argv[0] == "plan":
        rest, rebuild, built = argv[3:], False, ""
        while rest:
            if rest[0] == "--rebuild":
                rebuild, rest = True, rest[1:]
            elif rest[0] == "--built" and len(rest) > 1:
                built, rest = rest[1], rest[2:]
            else:
                print(__doc__, file=sys.stderr)
                return 2
        existing = {t.strip() for t in sys.stdin if t.strip()}
        print(plan(argv[1], argv[2], existing, rebuild, built))
        return 0
    if len(argv) == 2 and argv[0] == "pin":
        print("pinned" if pin(argv[1]) else "unchanged")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
