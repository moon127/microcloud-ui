"""The name of this copy of the app (D100): set on Settings by a cluster admin, so that
messages sent out, browser tabs and authenticator apps say which cloud they're about
when someone runs one copy per MicroCloud, or shares a chat channel with other bots."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

KEY = "instance.name"
DEFAULT = "microcloud-ui"
MAX = 60
# printable, one line: it goes into mail headers, chat titles and push notifications
VALID = re.compile(r"[^\x00-\x1f\x7f-\x9f  ]+")


def name(store: Any) -> str:
    return str(store.get_setting(KEY) or DEFAULT)


def clean(value: str) -> str | None:
    """A name as saved: spaces folded; ``None`` (the default) when empty. Raises
    ``ValueError`` for what can't be a name."""
    value = " ".join(value.split())
    if not value:
        return None
    # nor invisible or direction-changing characters (format, Cf): a right-to-left
    # override would turn round the alert text after it in every message (D100 review)
    hidden = any(unicodedata.category(c) in ("Cf", "Cs", "Co", "Cn") for c in value)
    if len(value) > MAX or not VALID.fullmatch(value) or hidden:
        raise ValueError(f"a name is one line of up to {MAX} printable characters")
    return None if value == DEFAULT else value


def tag(instance: str) -> str:
    """Leads a message's first line: says where it's from in a shared channel."""
    return f"[{instance}]"


def heading(instance: str) -> str:
    return DEFAULT if instance == DEFAULT else f"{instance} · {DEFAULT}"
