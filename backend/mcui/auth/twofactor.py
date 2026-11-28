"""Two-factor sign-in for local accounts (D99): authenticator-app codes and recovery codes.

Authenticator apps use TOTP (RFC 6238): HMAC-SHA1 over the 30-second step since the
epoch, six digits; what Google Authenticator, Microsoft Authenticator, 1Password,
Bitwarden, Aegis and Yubico Authenticator all speak. A code is accepted for the step
before and after too (clocks drift), and each step only once (a code seen over someone's
shoulder can't be used again).

Recovery codes are ten random codes of 60 bits each, shown once. They're stored as
salted SHA-256: at 60 bits nobody can try them all, even with the database, so the slow
hash passwords need isn't needed (and checking ten argon2 hashes per attempt would be).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
from urllib.parse import quote, urlencode

STEP = 30
DIGITS = 6
WINDOW = 1  # steps either side
RECOVERY_CODES = 10
_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i: easy to type from paper


def new_secret() -> str:
    """160 random bits, base32 without padding, as apps take it."""
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def uri(secret: str, account: str, issuer: str) -> str:
    """The ``otpauth://`` URI a QR code carries."""
    # neither part may hold a colon (the label's separator); spaces as %20, not "+",
    # which some apps show as it is (D99 review)
    issuer, account = issuer.replace(":", " "), account.replace(":", " ")
    label = quote(f"{issuer}:{account}", safe="")
    query = urlencode(
        {"secret": secret, "issuer": issuer, "digits": DIGITS, "period": STEP}, quote_via=quote
    )
    return f"otpauth://totp/{label}?{query}"


def code_at(secret: str, step: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    mac = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    value = struct.unpack(">I", mac[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**DIGITS).zfill(DIGITS)


def check(secret: str, code: str, now: float, last_step: int | None) -> int | None:
    """The step ``code`` belongs to, if it's right and newer than ``last_step``."""
    code = "".join(c for c in code if not c.isspace())
    # ASCII digits only: Python's isdigit takes other scripts' digits, which compare_digest
    # refuses (D99 review)
    if len(code) != DIGITS or not (code.isascii() and code.isdigit()):
        return None
    current = int(now // STEP)
    for step in range(current - WINDOW, current + WINDOW + 1):
        if last_step is not None and step <= last_step:
            continue
        if hmac.compare_digest(code_at(secret, step), code):
            return step
    return None


def new_recovery_codes() -> list[str]:
    """Twelve characters from 31, in three groups: ``abcd-efgh-jkmn`` (about 60 bits)."""
    out = []
    for _ in range(RECOVERY_CODES):
        raw = "".join(secrets.choice(_ALPHABET) for _ in range(12))
        out.append(f"{raw[:4]}-{raw[4:8]}-{raw[8:]}")
    return out


def normalise_recovery(code: str) -> str:
    return "".join(c for c in code.lower() if c in _ALPHABET)


def hash_recovery(code: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}:{normalise_recovery(code)}".encode()).hexdigest()


def looks_like_recovery(code: str) -> bool:
    return len(normalise_recovery(code)) == 12
