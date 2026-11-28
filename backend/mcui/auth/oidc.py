"""Signing in with OpenID Connect (Phase 11b, D98): Google Workspace, Microsoft Entra ID,
or any standards-based provider.

The authorization code flow with PKCE (S256), ``state`` and ``nonce``. The ID token comes
straight from the token endpoint over checked TLS, and its signature is checked too,
against the provider's published keys (JWKS: RS256/384/512, PS256, ES256/384, EdDSA).
Then its ``iss`` (the discovery document's, exactly), ``aud`` (and ``azp``), ``exp``,
``iat`` and ``nonce``.

Who may sign in is each provider's rule, and a provider doesn't save without one:

- **google:** Workspace domains: the ``hd`` claim must be one of them (personal Gmail
  accounts have none). Or listed addresses (verified).
- **entra:** the organisation's tenant: its issuer, never the shared ``common`` or
  ``organizations`` endpoints; ``tid`` must match.
- **generic:** allowed email domains or addresses (verified), or explicitly anyone the
  provider signs in (its own assignment of users to the app decides).

A person is known by the provider and its permanent ID (``sub``; Entra's ``oid``), never
by email address, which can be reassigned (and on Entra has been spoofable, "nOAuth").
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import math
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa

KINDS = ("google", "entra", "generic")
GOOGLE_ISSUER = "https://accounts.google.com"
ENTRA_ISSUER = "https://login.microsoftonline.com/{tenant}/v2.0"
SHARED_TENANTS = ("common", "organizations", "consumers")
DISCOVERY_SECONDS = 3600
REPLY_BYTES = 256 * 1024
FETCH_SECONDS = 20.0
SKEW = 120  # seconds of clock difference allowed
PENDING_SECONDS = 600
DOMAIN = re.compile(
    r"(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+"
)
EMAIL = re.compile(r"[^@\s]{1,64}@[a-z0-9.-]{1,253}")
TENANT = re.compile(r"[0-9a-f-]{36}|[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?")
TENANT_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
ENTRA_TENANT_ISSUER = re.compile(
    r"https://login\.microsoftonline\.com/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/v2\.0"
)


class SignInRefused(Exception):
    """The provider's answer doesn't let this person in; the message is for the log and
    the audit, the user sees a plain one."""


class ProviderTrouble(SignInRefused):
    """The provider (or how it's set up) failed, not the person: unreachable, an error
    answer such as a wrong or expired client secret (D98 review)."""


@dataclass
class Provider:
    id: int
    name: str  # on the sign-in button
    kind: str
    client_id: str
    client_secret: str
    issuer: str = ""  # generic
    tenant: str = ""  # entra
    domains: list[str] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)
    anyone: bool = False  # generic: anyone the provider signs in
    enabled: bool = True

    @property
    def discovery_issuer(self) -> str:
        if self.kind == "google":
            return GOOGLE_ISSUER
        if self.kind == "entra":
            return ENTRA_ISSUER.format(tenant=self.tenant)
        # exactly as configured: some issuers end with "/" (Auth0), and iss must match (D98 review)
        return self.issuer


def check(p: Provider) -> None:
    """Refuse settings that can't be safe; the message is for the form."""
    if p.kind not in KINDS:
        raise ValueError("kind: google, entra or generic")
    if not p.name.strip() or len(p.name) > 64:
        raise ValueError("name: what the sign-in button says (up to 64 characters)")
    if not p.client_id or not p.client_secret:
        raise ValueError("the client ID and secret are both needed")
    for d in p.domains:
        if not DOMAIN.fullmatch(d):
            raise ValueError(f"{d}: a domain such as example.com")
    for e in p.emails:
        if not EMAIL.fullmatch(e):
            raise ValueError(f"{e}: an email address")
    if p.kind == "google":
        if not (p.domains or p.emails):
            raise ValueError(
                "Google: Workspace domains (or listed addresses): without them anyone with "
                "a Google account could sign in"
            )
        if p.anyone:
            raise ValueError("Google can't allow anyone: list Workspace domains")
    if p.kind == "entra" and (not TENANT.fullmatch(p.tenant) or p.tenant in SHARED_TENANTS):
        raise ValueError(
            "tenant: your directory (tenant) ID or domain, not common, organizations or "
            "consumers (any Microsoft tenant could sign in)"
        )
    if p.kind == "generic":
        u = urlsplit(p.issuer)
        if u.scheme != "https" or not u.hostname or u.query or u.fragment:
            raise ValueError("issuer: the provider's https:// issuer URL")
        if not (p.domains or p.emails or p.anyone):
            raise ValueError(
                "who may sign in: email domains, addresses, or anyone the provider signs in"
            )


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64url(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


# --- talking to the provider ------------------------------------------------------------


@dataclass
class Discovery:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    fetched: float


_discovery: dict[str, Discovery] = {}
_jwks: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_failed: dict[str, float] = {}
FAILED_SECONDS = 60


async def _get_json(http: httpx.AsyncClient, url: str, **kw: Any) -> dict[str, Any]:
    """With a deadline for the whole answer: a provider can't hold a sign-in open by
    sending slowly (D98 review)."""
    try:
        return await asyncio.wait_for(_fetch_json(http, url, **kw), FETCH_SECONDS)
    except TimeoutError as e:
        raise ProviderTrouble(f"{url}: no answer in {FETCH_SECONDS:.0f} s") from e


async def _fetch_json(http: httpx.AsyncClient, url: str, **kw: Any) -> dict[str, Any]:
    if not url.startswith("https://"):
        raise SignInRefused(f"{url}: not https")
    method = "POST" if "data" in kw else "GET"
    async with http.stream(method, url, **kw) as r:
        data = b""
        async for chunk in r.aiter_bytes():
            data += chunk
            if len(data) > REPLY_BYTES:
                raise ProviderTrouble(f"{url}: the answer is too big")
        if r.status_code != 200:
            text = data[:200].decode("utf-8", "replace")
            m = re.search(r'"error"\s*:\s*"([^"]{1,60})"', text)
            raise ProviderTrouble(f"{url}: HTTP {r.status_code}" + (f" {m.group(1)}" if m else ""))
    try:
        out = json.loads(data)
    except ValueError as e:
        raise ProviderTrouble(f"{url}: not JSON") from e
    if not isinstance(out, dict):
        raise SignInRefused(f"{url}: not a JSON object")
    return out


async def discover(http: httpx.AsyncClient, p: Provider, now: float) -> Discovery:
    """The provider's endpoints, from its discovery document (kept for an hour). Its
    ``issuer`` must be the one expected: a tenant-specific one for Entra."""
    issuer = p.discovery_issuer
    hit = _discovery.get(issuer)
    if hit and now - hit.fetched < DISCOVERY_SECONDS:
        return hit
    if now - _failed.get(issuer, -FAILED_SECONDS) < FAILED_SECONDS:
        # a broken provider isn't asked again for every anonymous click (D98 review)
        raise ProviderTrouble("discovery failed a moment ago")
    try:
        return await _discover(http, p, issuer, now)
    except (SignInRefused, httpx.HTTPError):
        _failed[issuer] = now
        raise


async def _discover(http: httpx.AsyncClient, p: Provider, issuer: str, now: float) -> Discovery:
    doc = await _get_json(http, f"{issuer.rstrip('/')}/.well-known/openid-configuration")
    found = str(doc.get("issuer", ""))
    if p.kind == "entra":
        # asked by domain, Entra answers with the tenant's ID: a tenant-specific issuer,
        # never a shared one, and the tenant asked for when given as an ID
        m = ENTRA_TENANT_ISSUER.fullmatch(found)
        if not m or (TENANT_ID.fullmatch(p.tenant) and m.group(1) != p.tenant):
            raise SignInRefused(f"discovery: issuer {found!r} isn't tenant {p.tenant!r}'s")
    elif found != issuer:
        raise SignInRefused(f"discovery: issuer {found!r}, expected {issuer!r}")
    try:
        d = Discovery(
            found,
            str(doc["authorization_endpoint"]),
            str(doc["token_endpoint"]),
            str(doc["jwks_uri"]),
            now,
        )
    except KeyError as e:
        raise SignInRefused(f"discovery: no {e}") from e
    for url in (d.authorization_endpoint, d.token_endpoint, d.jwks_uri):
        if not url.startswith("https://"):
            raise SignInRefused(f"discovery: {url} isn't https")
    _discovery[issuer] = d
    return d


@dataclass
class Pending:
    state: str
    nonce: str
    verifier: str
    url: str  # where to send the browser


def start(p: Provider, d: Discovery, redirect_uri: str) -> Pending:
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    params = {
        "client_id": p.client_id,
        "response_type": "code",
        "scope": "openid email profile",
        "redirect_uri": redirect_uri,
        "state": state,
        "nonce": nonce,
        "code_challenge": b64url(hashlib.sha256(verifier.encode()).digest()),
        "code_challenge_method": "S256",
    }
    if p.kind == "google" and len(p.domains) == 1:
        params["hd"] = p.domains[0]  # only the account picker's hint; the claim decides
    if p.kind == "entra":
        params["prompt"] = "select_account"
    sep = "&" if "?" in d.authorization_endpoint else "?"
    return Pending(state, nonce, verifier, f"{d.authorization_endpoint}{sep}{urlencode(params)}")


async def exchange(
    http: httpx.AsyncClient, p: Provider, d: Discovery, code: str, verifier: str, redirect_uri: str
) -> str:
    """The code for tokens; the ID token."""
    reply = await _get_json(
        http,
        d.token_endpoint,
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": p.client_id,
            "client_secret": p.client_secret,
            "code_verifier": verifier,
        },
        headers={"accept": "application/json"},
    )
    token = reply.get("id_token")
    if not isinstance(token, str):
        raise ProviderTrouble("token endpoint: no ID token")
    return token


# --- checking the ID token --------------------------------------------------------------

_Hash = type[hashes.SHA256] | type[hashes.SHA384] | type[hashes.SHA512]
_RSA: dict[str, _Hash] = {"RS256": hashes.SHA256, "RS384": hashes.SHA384, "RS512": hashes.SHA512}
_PSS: dict[str, _Hash] = {"PS256": hashes.SHA256, "PS384": hashes.SHA384, "PS512": hashes.SHA512}
_EC: dict[str, tuple[type[ec.SECP256R1] | type[ec.SECP384R1], _Hash, int]] = {
    "ES256": (ec.SECP256R1, hashes.SHA256, 32),
    "ES384": (ec.SECP384R1, hashes.SHA384, 48),
}


async def _keys(
    http: httpx.AsyncClient, d: Discovery, now: float, kid: str | None
) -> list[dict[str, Any]]:
    """The provider's signing keys; fetched again when a token names one not yet seen."""
    hit = _jwks.get(d.jwks_uri)
    if hit and now - hit[0] < DISCOVERY_SECONDS and any(k.get("kid") == kid for k in hit[1]):
        return hit[1]
    doc = await _get_json(http, d.jwks_uri)
    listed = doc.get("keys")
    found = [k for k in listed if isinstance(k, dict)] if isinstance(listed, list) else []
    _jwks[d.jwks_uri] = (now, found)
    return found


def _verify_signature(alg: str, jwk: dict[str, Any], signed: bytes, sig: bytes) -> None:
    try:
        if alg in _RSA or alg in _PSS:
            if jwk.get("kty") != "RSA":
                raise SignInRefused("key type")
            pub = rsa.RSAPublicNumbers(
                int.from_bytes(unb64url(jwk["e"]), "big"), int.from_bytes(unb64url(jwk["n"]), "big")
            ).public_key()
            if alg in _RSA:
                pub.verify(sig, signed, padding.PKCS1v15(), _RSA[alg]())
            else:
                pss = _PSS[alg]()
                pub.verify(sig, signed, padding.PSS(padding.MGF1(pss), pss.digest_size), pss)
        elif alg in _EC:
            curve, digest, size = _EC[alg]
            if jwk.get("kty") != "EC" or len(sig) != 2 * size:
                raise SignInRefused("key type")
            pub_ec = ec.EllipticCurvePublicNumbers(
                int.from_bytes(unb64url(jwk["x"]), "big"),
                int.from_bytes(unb64url(jwk["y"]), "big"),
                curve(),
            ).public_key()
            from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

            der = encode_dss_signature(
                int.from_bytes(sig[:size], "big"), int.from_bytes(sig[size:], "big")
            )
            pub_ec.verify(der, signed, ec.ECDSA(digest()))
        elif alg == "EdDSA":
            if jwk.get("kty") != "OKP" or jwk.get("crv") != "Ed25519":
                raise SignInRefused("key type")
            ed25519.Ed25519PublicKey.from_public_bytes(unb64url(jwk["x"])).verify(sig, signed)
        else:
            raise SignInRefused(f"token signed with {alg!r}")
    except (InvalidSignature, KeyError, ValueError, TypeError) as e:
        raise SignInRefused("the ID token's signature doesn't check out") from e


async def claims(
    http: httpx.AsyncClient, p: Provider, d: Discovery, token: str, nonce: str, now: float
) -> dict[str, Any]:
    """The ID token's claims, once its signature, issuer, audience, times and nonce
    check out."""
    try:
        head_b64, body_b64, sig_b64 = token.split(".")
        head = json.loads(unb64url(head_b64))
        body = json.loads(unb64url(body_b64))
        sig = unb64url(sig_b64)
    except (ValueError, TypeError) as e:
        raise SignInRefused("the ID token isn't a JWT") from e
    if not isinstance(head, dict) or not isinstance(body, dict):
        raise SignInRefused("the ID token isn't a JWT")
    alg, kid = head.get("alg"), head.get("kid")
    if alg in (None, "none") or not isinstance(alg, str):
        raise SignInRefused("an unsigned ID token")
    jwks = [k for k in await _keys(http, d, now, kid) if kid is None or k.get("kid") == kid]
    if not jwks:
        raise SignInRefused("the ID token's key isn't one the provider publishes")
    signed = f"{head_b64}.{body_b64}".encode()
    errors = []
    for jwk in jwks:
        try:
            _verify_signature(alg, jwk, signed, sig)
            break
        except SignInRefused as e:
            errors.append(str(e))
    else:
        raise SignInRefused(errors[-1])
    iss = body.get("iss")
    # Google documents its iss as either form
    google_bare = p.kind == "google" and iss == "accounts.google.com"
    if iss != d.issuer and not google_bare:
        raise SignInRefused(f"issuer {iss!r}")
    aud = body.get("aud")
    auds = aud if isinstance(aud, list) else [aud]
    if p.client_id not in auds or (len(auds) > 1 and body.get("azp") != p.client_id):
        raise SignInRefused("the ID token is for another app")
    exp, iat = body.get("exp"), body.get("iat", now)
    # numbers, finite: not strings, NaN or infinity (D98 review)
    if not all(
        isinstance(t, int | float) and not isinstance(t, bool) and math.isfinite(t)
        for t in (exp, iat)
    ):
        raise SignInRefused("the ID token has no valid expiry")
    assert isinstance(exp, int | float) and isinstance(iat, int | float)  # noqa: S101 - typing
    if exp < now - SKEW or iat > now + SKEW:
        raise SignInRefused("the ID token has expired (or the clocks disagree)")
    got = body.get("nonce")
    if not isinstance(got, str) or not secrets.compare_digest(got.encode(), nonce.encode()):
        raise SignInRefused("the ID token's nonce doesn't match")
    return body


@dataclass
class Person:
    subject: str  # the provider's permanent ID for them
    email: str | None
    name: str


def allowed(p: Provider, d: Discovery, c: dict[str, Any]) -> Person:
    """The person, if this provider's rule lets them in."""
    verified = c.get("email_verified") in (True, "true")
    email = str(c["email"]).lower() if isinstance(c.get("email"), str) else None
    if p.kind == "entra":
        tid = c.get("tid")
        m = ENTRA_TENANT_ISSUER.fullmatch(d.issuer)
        if not isinstance(tid, str) or not m or tid != m.group(1):
            raise SignInRefused(f"tenant {tid!r}")
        oid = c.get("oid")
        if not isinstance(oid, str) or not oid:
            raise SignInRefused("no object ID (oid) in the token")
        shown = c.get("preferred_username") or c.get("email") or oid
        # Entra's email claim isn't verified: it names, it doesn't admit (nOAuth)
        return Person(f"{tid}:{oid}", None, str(shown))
    subject = c.get("sub")
    if not isinstance(subject, str) or not subject:
        raise SignInRefused("no subject")
    if p.kind == "google":
        hd = c.get("hd")
        in_domain = isinstance(hd, str) and hd.lower() in p.domains
        listed = verified and email in p.emails
        if not (in_domain or listed):
            raise SignInRefused(
                f"Google account not in an allowed Workspace (hd {hd!r})"
                if p.domains
                else "Google account not listed"
            )
        named = email if verified and email else _anon(p, subject)
        return Person(subject, email if verified else None, named)
    # generic
    domain = email.rsplit("@", 1)[-1] if email else None
    if not p.anyone and (not verified or not (domain in p.domains or email in p.emails)):
        raise SignInRefused(f"{email or subject} isn't allowed (or not verified)")
    # named by the address only when the provider vouches for it: an unverified one could
    # be anyone's (D98 review)
    return Person(
        subject, email if verified else None, email if verified and email else _anon(p, subject)
    )


def _anon(p: Provider, subject: str) -> str:
    """A name for someone the provider gives no verified address for."""
    slug = re.sub(r"[^a-z0-9]+", "-", p.name.lower()).strip("-")[:20] or "oidc"
    return f"{slug}-{hashlib.sha256(subject.encode()).hexdigest()[:10]}"


def now() -> float:
    return time.time()
