"""Security keys and passkeys as a second factor (WebAuthn, D99 step 2), through Duo's
py_webauthn.

A key is tied to the app's name (the relying party ID): ``public_url``'s host when it's
set, otherwise the host the browser used. Browsers offer WebAuthn only on https (or
localhost), and a key set up under one name doesn't work under another, so
``public_url`` is worth setting before anyone adds one.

The key is a second factor after the password, so user verification (the key's own PIN
or fingerprint) is preferred but not required, and keys are "discouraged" from storing a
discoverable credential (no passkey slot used up on a YubiKey). Attestation isn't asked
for: which make of key it is doesn't matter here.
"""

from __future__ import annotations

import ipaddress
import json
import logging
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

log = logging.getLogger(__name__)
RP_NAME = "microcloud-ui"
TIMEOUT_MS = 120_000
MAX_KEYS = 10
CREDENTIAL_BYTES = 64 * 1024  # a credential's JSON, as sent


class KeyRefused(ValueError):
    """A key's answer that doesn't check out; the message says why, for the user."""


@dataclass(frozen=True)
class Relying:
    rp_id: str
    origin: str


def relying(public_url: str | None, base_url: str) -> Relying:
    """The name keys are tied to, and the origin the browser must report."""
    u = urlsplit(public_url or base_url)
    origin = f"{u.scheme}://{u.netloc}"
    return Relying(u.hostname or "", origin)


def unusable(rp: Relying) -> str | None:
    """Why keys can't work at this address: WebAuthn takes a name, not an IP address
    (browsers refuse it), D99 review."""
    try:
        ipaddress.ip_address(rp.rp_id.strip("[]"))
    except ValueError:
        return None
    return (
        "security keys need the app at a name, not an IP address: set [server] public_url "
        "to its name (with a certificate the browser trusts)"
    )


def _descriptors(keys: list[dict[str, Any]]) -> list[PublicKeyCredentialDescriptor]:
    return [PublicKeyCredentialDescriptor(id=base64url_to_bytes(k["credential_id"])) for k in keys]


def registration(
    rp: Relying, user_id: int, username: str, keys: list[dict[str, Any]]
) -> tuple[dict[str, Any], bytes]:
    """Options for ``navigator.credentials.create``, and the challenge to keep."""
    options = generate_registration_options(
        rp_id=rp.rp_id,
        rp_name=RP_NAME,
        user_name=username,
        user_id=f"mcui-{user_id}".encode(),
        timeout=TIMEOUT_MS,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.DISCOURAGED,
            user_verification=UserVerificationRequirement.PREFERRED,
        ),
        exclude_credentials=_descriptors(keys),  # the same key can't be added twice
    )
    parsed: dict[str, Any] = json.loads(options_to_json(options))
    return parsed, options.challenge


def verify_registration(
    rp: Relying, credential: dict[str, Any], challenge: bytes
) -> tuple[str, bytes, int]:
    """The new key's ID, public key and signature count."""
    try:
        v = verify_registration_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=rp.rp_id,
            expected_origin=rp.origin,
        )
    except (WebAuthnException, ValueError, TypeError, KeyError) as e:
        # the library's words name the server's own address: logged, not sent (D99 review)
        log.info("security key refused at registration: %s", e)
        raise KeyRefused("the key's answer didn't check out") from e
    return bytes_to_base64url(v.credential_id), v.credential_public_key, v.sign_count


def authentication(rp: Relying, keys: list[dict[str, Any]]) -> tuple[dict[str, Any], bytes]:
    """Options for ``navigator.credentials.get`` with the user's keys."""
    options = generate_authentication_options(
        rp_id=rp.rp_id,
        timeout=TIMEOUT_MS,
        allow_credentials=_descriptors(keys),
        user_verification=UserVerificationRequirement.PREFERRED,
    )
    parsed: dict[str, Any] = json.loads(options_to_json(options))
    return parsed, options.challenge


def verify_authentication(
    rp: Relying, credential: dict[str, Any], challenge: bytes, keys: list[dict[str, Any]]
) -> tuple[int, int]:
    """Which of ``keys`` answered (its row id) and its new signature count. A count that
    didn't go up (when the key keeps one) means a cloned key: refused."""
    key = next((k for k in keys if k["credential_id"] == credential.get("id")), None)
    if key is None:
        raise KeyRefused("that key isn't one of this account's")
    try:
        v = verify_authentication_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=rp.rp_id,
            expected_origin=rp.origin,
            credential_public_key=bytes(key["public_key"]),
            credential_current_sign_count=int(key["sign_count"]),
        )
    except (WebAuthnException, ValueError, TypeError, KeyError) as e:
        log.info("security key refused: %s", e)
        raise KeyRefused("the key's answer didn't check out") from e
    return int(key["id"]), int(v.new_sign_count)
