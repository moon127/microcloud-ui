"""The bundle's README.md: docs/DEPLOY.md with its relative links made absolute (D108).

Inside the tarball the other docs aren't there, so a link such as ``USERS.md#roles`` or
``dev/DEVELOPMENT.md`` would point nowhere. Each becomes a link to the file on GitHub, at
the release's tag (``vX.Y.Z``), or ``main`` for a development build; an image becomes its
raw file. Links within the page (``#5-https``), to other sites, and anything inside code
(fenced blocks, inline code) are left alone. A relative link it can't rewrite (an
angle-bracketed one) stops the build rather than ship a link that points nowhere.

Usage: python3 scripts/bundle_readme.py <version> <docs/DEPLOY.md> <out/README.md>
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = "https://github.com/moon127/microcloud-ui"
# [text](target) or ![alt](target "title"); and reference definitions, [ref]: target
INLINE = re.compile(r"(!?)\[([^\]]*)\]\(([^)\s]+)((?:\s+\"[^\"]*\")?)\)")
REFERENCE = re.compile(r"^(\s{0,3}\[[^\]]+\]:\s+)(\S+)(.*)$")
SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:", re.I)


def ref(version: str) -> str:
    """The git ref the docs of ``version`` are at."""
    return "main" if "dev" in version else f"v{version}"


class Unresolvable(ValueError):
    """A relative link this script can't rewrite."""


def _target(target: str, version: str, image: bool = False) -> str:
    if target.startswith("#") or SCHEME.match(target):
        return target
    if target.startswith("<"):
        raise Unresolvable(f"angle-bracketed link {target!r}: write it without <>")
    kind = "raw" if image else "blob"
    if target.startswith("/"):  # from the repository's root
        return f"{REPO}/{kind}/{ref(version)}{target}"
    return f"{REPO}/{kind}/{ref(version)}/docs/{target}"


CODE = re.compile(r"`[^`]*`")


def _outside_code(line: str, version: str) -> str:
    """``line`` with its links rewritten, except those inside `inline code` (a link whose
    text is code, [`x`](y), is still a link)."""
    spans = [m.span() for m in CODE.finditer(line)]

    def in_code(pos: int) -> bool:
        return any(a <= pos < b for a, b in spans)

    def one(m: re.Match[str]) -> str:
        if in_code(m.start()):
            return m.group(0)
        bang, text, target, title = m.groups()
        return f"{bang}[{text}]({_target(target, version, bool(bang))}{title})"

    done = INLINE.sub(one, line)
    for m in re.finditer(r"\]\(<", line):
        if not in_code(m.start()):
            raise Unresolvable(f"angle-bracketed link in {line.strip()!r}: write it without <>")
    return done


def rewrite(text: str, version: str) -> str:
    """``text`` (docs/DEPLOY.md) with relative links pointing at GitHub, and a line on top
    saying where the rest of the docs are."""
    out: list[str] = []
    fence = ""
    for line in text.splitlines(keepends=True):
        stripped = line.lstrip()
        if fence:
            if stripped.startswith(fence):
                fence = ""
            out.append(line)
            continue
        if stripped.startswith(("```", "~~~")):
            fence = stripped[:3]
            out.append(line)
            continue
        if m := REFERENCE.match(line.rstrip("\n")):
            end = "\n" if line.endswith("\n") else ""
            out.append(f"{m.group(1)}{_target(m.group(2), version)}{m.group(3)}{end}")
            continue
        out.append(_outside_code(line, version))
    base = f"{REPO}/blob/{ref(version)}/docs/"
    head = (
        f"> This is microcloud-ui {version}'s production guide. The rest of the docs, getting "
        f"started among them, are online: <{base}README.md>.\n\n"
    )
    return head + "".join(out)


def main(argv: list[str]) -> None:
    version, src, dest = argv
    Path(dest).write_text(rewrite(Path(src).read_text(), version))


if __name__ == "__main__":
    main(sys.argv[1:])
