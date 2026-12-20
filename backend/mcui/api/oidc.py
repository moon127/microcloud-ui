"""Signing in with OIDC (Phase 11b, D98): the providers on the sign-in page, the flow's two
ends, and a cluster admin's settings for them.

The flow starts signed out, so it's tied to the browser by a short-lived cookie of its
own (``mcui_oidc``, SameSite=Lax so the provider's redirect back brings it; HttpOnly; only
sent to ``/api/auth/oidc``): a sign-in link sent to someone else doesn't finish in their
browser. The callback swaps the code, checks the ID token and the provider's rule, finds
or makes the person's account, and sets the session cookie, then sends the browser home.
Failures go home too, with a plain reason (``?sign_in=``); the detail is in the audit log.
"""

from __future__ import annotations

import ipaddress
import secrets
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Path, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from mcui.api.deps import COOKIE, AdminDep, ServicesDep
from mcui.auth import oidc
from mcui.auth.limit import address_key
from mcui.services import Services

router = APIRouter(prefix="/api")
BINDING_COOKIE = "mcui_oidc"
BINDING_PATH = "/api/auth/oidc"
ProviderId = Annotated[int, Path(ge=1)]
# what the sign-in page says for each failure; the audit log has the detail
REASONS = {
    "busy": "too many sign-ins are under way: wait a few minutes",
    "expired": "the sign-in took too long, or was started in another browser: try again",
    "refused": "the provider said no, or this account isn't allowed here",
    "failed": "the sign-in didn't work: try again, or ask a cluster admin",
}


SLUG = r"^[a-z0-9]{8,32}$"


def _redirect_uri(services: Services, request: Request, slug: str) -> str:
    """Each provider has its own: a code meant for one can't be redeemed at another (the
    "mix-up" attack, D98 review)."""
    base = services.settings.server.public_url or str(request.base_url).rstrip("/")
    return f"{base}{BINDING_PATH}/callback/{slug}"


# names Google refuses in a redirect URI: not on the public suffix list (D98 review)
PRIVATE_SUFFIXES = (".lan", ".local", ".internal", ".home.arpa", ".localdomain", ".corp", ".home")


def redirect_warning(uri: str) -> str | None:
    """Why providers may refuse this redirect URI (Google is the strictest)."""
    host = (urlsplit(uri).hostname or "").lower()
    if host in ("localhost", "127.0.0.1", "::1"):
        return None
    if not uri.startswith("https://"):
        return "providers take only https redirect URIs (or localhost): set [server] public_url"
    try:
        ipaddress.ip_address(host)
        return "Google and others don't take an IP address: set [server] public_url to a name"
    except ValueError:
        pass
    if host.endswith(PRIVATE_SUFFIXES) or "." not in host:
        return (
            "Google takes only names under a public domain (not .lan, .local, .internal): "
            "a private DNS name under your real domain works"
        )
    return None


def provider(row: dict[str, Any]) -> oidc.Provider:
    c = row["config"]
    return oidc.Provider(
        id=row["id"],
        name=row["name"],
        kind=row["kind"],
        client_id=str(c.get("client_id", "")),
        client_secret=row["client_secret"],
        issuer=str(c.get("issuer", "")),
        tenant=str(c.get("tenant", "")),
        domains=list(c.get("domains", [])),
        emails=list(c.get("emails", [])),
        anyone=bool(c.get("anyone", False)),
        enabled=bool(row["enabled"]),
    )


@router.get("/auth/providers")
async def sign_in_providers(services: ServicesDep) -> list[dict[str, Any]]:
    """The sign-in page's buttons (no sign-in needed: it's shown before one)."""
    return [
        {"id": p["id"], "name": p["name"], "kind": p["kind"]}
        for p in services.store.oidc_providers()
        if p["enabled"]
    ]


@router.get("/auth/setup")
async def setup_state(services: ServicesDep) -> dict[str, bool]:
    """Whether this is a fresh install with no account yet, so the sign-in page can say how
    the first admin is made (D115 review). No sign-in needed; it says only that, and only
    until the first account exists, which nobody can make from the web anyway."""
    return {"first_run": not services.store.has_users()}


@router.get("/auth/oidc/{provider_id}/start")
async def start_sign_in(
    provider_id: ProviderId, services: ServicesDep, request: Request
) -> Response:
    row = services.store.oidc_provider(provider_id)
    if row is None or not row["enabled"]:
        return RedirectResponse("/?sign_in=failed", status_code=303)
    p = provider(row)
    try:
        d = await oidc.discover(services.oidc_http, p, oidc.now())
    except (oidc.SignInRefused, httpx.HTTPError) as e:
        services.store.audit(
            None, "auth.login", ok=False, detail={"provider": p.name, "why": str(e)[:200]}
        )
        return RedirectResponse("/?sign_in=failed", status_code=303)
    redirect_uri = _redirect_uri(services, request, row["config"]["slug"])
    pending = oidc.start(p, d, redirect_uri)
    binding = secrets.token_urlsafe(32)
    address = address_key(request.client.host if request.client else "")
    if not services.store.add_pending(
        pending.state, p.id, pending.nonce, pending.verifier, binding, redirect_uri, address
    ):
        return RedirectResponse("/?sign_in=busy", status_code=303)
    response = RedirectResponse(pending.url, status_code=303)
    response.set_cookie(
        BINDING_COOKIE,
        binding,
        max_age=600,
        httponly=True,
        samesite="lax",
        secure=services.settings.server.secure_cookies,
        path=BINDING_PATH,
    )
    return response


def _home(reason: str | None = None) -> RedirectResponse:
    response = RedirectResponse("/" + (f"?sign_in={reason}" if reason else ""), status_code=303)
    response.delete_cookie(BINDING_COOKIE, path=BINDING_PATH)
    return response


@router.get("/auth/oidc/callback/{slug}")
async def finish_sign_in(
    slug: Annotated[str, Path(pattern=SLUG)],
    request: Request,
    services: ServicesDep,
    state: Annotated[str, Field(max_length=200)] = "",
    code: Annotated[str, Field(max_length=4000)] = "",
    error: Annotated[str, Field(max_length=200)] = "",
    iss: Annotated[str, Field(max_length=500)] = "",
) -> Response:
    from mcui.api.auth import signed_in_cookie

    store = services.store
    binding = request.cookies.get(BINDING_COOKIE, "")
    pending = store.take_pending(state, binding) if state and binding else None
    if pending is None:
        return _home("expired")
    row = store.oidc_provider(pending["provider_id"])
    if row is None or not row["enabled"]:
        return _home("failed")
    if row["config"].get("slug") != slug:
        # back at another provider's address than the one this sign-in went to
        store.audit(
            None,
            "auth.login",
            ok=False,
            detail={"provider": row["name"], "why": "callback of another provider"},
        )
        return _home("refused")
    p = provider(row)
    if error or not code:
        store.audit(
            None,
            "auth.login",
            ok=False,
            detail={"provider": p.name, "why": error[:60] or "no code"},
        )
        return _home("refused")
    now = oidc.now()
    try:
        d = await oidc.discover(services.oidc_http, p, now)
        if iss and iss != d.issuer:  # RFC 9207: the provider says who answered
            raise oidc.SignInRefused(f"the answer came from {iss[:100]!r}")
        token = await oidc.exchange(
            services.oidc_http, p, d, code, pending["verifier"], pending["redirect_uri"]
        )
        claims = await oidc.claims(services.oidc_http, p, d, token, pending["nonce"], now)
        person = oidc.allowed(p, d, claims)
    except oidc.ProviderTrouble as e:
        # the provider or its settings, not the person (an expired client secret, say)
        store.audit(None, "auth.login", ok=False, detail={"provider": p.name, "why": str(e)[:200]})
        return _home("failed")
    except oidc.SignInRefused as e:
        store.audit(None, "auth.login", ok=False, detail={"provider": p.name, "why": str(e)[:200]})
        return _home("refused")
    except httpx.HTTPError as e:
        store.audit(
            None, "auth.login", ok=False, detail={"provider": p.name, "why": type(e).__name__}
        )
        return _home("failed")
    user = store.identity_user(p.id, d.issuer, person.subject)
    if user is None:
        user = store.add_oidc_user(p.id, d.issuer, person.subject, person.email, person.name)
        store.audit(
            user.username, "user.create", user.username, detail={"provider": p.name, "via": "oidc"}
        )
    response = _home()
    signed_in_cookie(services, request, response, user, {"provider": p.name})
    return response


# --- a cluster admin's settings ---------------------------------------------------------


class ProviderIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    # its own callback address (/api/auth/oidc/callback/<slug>): made in the form, so the
    # redirect URI can be registered with the provider before this is saved
    slug: str | None = Field(default=None, pattern=SLUG)  # needed when adding one
    kind: Literal["google", "entra", "generic"]
    client_id: str = Field(min_length=1, max_length=500)
    # absent on an edit: keep the saved one (write-only)
    client_secret: str | None = Field(default=None, max_length=2000)
    issuer: str = Field(default="", max_length=500)
    tenant: str = Field(default="", max_length=253)
    domains: list[str] = Field(default_factory=list, max_length=50)
    emails: list[str] = Field(default_factory=list, max_length=200)
    anyone: bool = False
    enabled: bool = True


def _view(services: Services, row: dict[str, Any]) -> dict[str, Any]:
    c = row["config"]
    users = services.store.db.execute(
        "SELECT COUNT(*) FROM identities WHERE provider_id = ?", (row["id"],)
    ).fetchone()[0]
    return {
        "id": row["id"],
        "name": row["name"],
        "kind": row["kind"],
        "enabled": row["enabled"],
        "client_id": c.get("client_id", ""),
        "issuer": c.get("issuer", ""),
        "tenant": c.get("tenant", ""),
        "domains": c.get("domains", []),
        "emails": c.get("emails", []),
        "anyone": c.get("anyone", False),
        "slug": c.get("slug", ""),
        "secret_set": bool(row["client_secret"]),
        "users": users,
    }


def _save(
    services: Services, session_user: str, provider_id: int | None, body: ProviderIn
) -> dict[str, Any]:
    store = services.store
    saved = store.oidc_provider(provider_id) if provider_id else None
    if provider_id and saved is None:
        raise HTTPException(404, "no such provider")
    if saved and saved["kind"] != body.kind:
        raise HTTPException(400, "a provider's kind can't change: add a new one")
    secret = body.client_secret or (saved["client_secret"] if saved else "")
    slug = saved["config"]["slug"] if saved else body.slug  # it can't move once registered
    if not slug:
        raise HTTPException(400, "a callback address (slug) is needed")
    clash = [
        r
        for r in store.oidc_providers()
        if r["config"].get("slug") == slug and r["id"] != provider_id
    ]
    if clash:
        raise HTTPException(409, "that callback address is another provider's: reopen the form")
    config: dict[str, Any] = {
        "slug": slug,
        "client_id": body.client_id.strip(),
        "issuer": body.issuer.strip(),  # as typed: some end with "/" (D98 review)
        "tenant": body.tenant.strip().lower(),
        "domains": sorted({d.strip().lower() for d in body.domains if d.strip()}),
        "emails": sorted({e.strip().lower() for e in body.emails if e.strip()}),
        "anyone": body.anyone,
    }
    if saved and body.client_secret is None:
        # the secret goes only where it was meant for: another issuer, tenant or client
        # needs it typed again (as notification secrets, D94)
        before = saved["config"]
        moved = any(before.get(k) != config[k] for k in ("client_id", "issuer", "tenant"))
        if moved:
            raise HTTPException(400, "the provider changed: enter the client secret again")
    p = oidc.Provider(
        id=provider_id or 0,
        name=body.name.strip(),
        kind=body.kind,
        client_id=config["client_id"],
        client_secret=secret,
        issuer=config["issuer"],
        tenant=config["tenant"],
        domains=config["domains"],
        emails=config["emails"],
        anyone=body.anyone,
    )
    try:
        oidc.check(p)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    pid = store.save_oidc_provider(provider_id, p.name, body.kind, config, secret, body.enabled)
    if saved and (saved["config"] != config or not body.enabled):
        # its people sign in again, under the new settings (D98 review)
        store.end_provider_sessions(pid)
    store.audit(
        session_user,
        "settings.oidc",
        p.name,
        detail={"kind": body.kind, "secret_changed": body.client_secret is not None},
    )
    row = store.oidc_provider(pid)
    assert row is not None  # noqa: S101 - just saved
    return _view(services, row)


@router.get("/settings/sign-in/providers")
async def list_providers(_: AdminDep, services: ServicesDep, request: Request) -> dict[str, Any]:
    base = _redirect_uri(services, request, "SLUG").removesuffix("SLUG")
    return {
        # with <slug> to fill in: each provider's own
        "redirect_uri": base,
        "warning": redirect_warning(base),
        "providers": [_view(services, r) for r in services.store.oidc_providers()],
    }


@router.post("/settings/sign-in/providers", status_code=201)
async def add_provider(
    body: ProviderIn, session: AdminDep, services: ServicesDep
) -> dict[str, Any]:
    if not body.client_secret:
        raise HTTPException(400, "the client secret is needed")
    return _save(services, session.user.username, None, body)


@router.put("/settings/sign-in/providers/{provider_id}")
async def change_provider(
    provider_id: ProviderId, body: ProviderIn, session: AdminDep, services: ServicesDep
) -> dict[str, Any]:
    return _save(services, session.user.username, provider_id, body)


@router.delete("/settings/sign-in/providers/{provider_id}", status_code=204)
async def remove_provider(
    provider_id: ProviderId, session: AdminDep, services: ServicesDep
) -> None:
    row = services.store.oidc_provider(provider_id)
    if row is None:
        raise HTTPException(404, "no such provider")
    services.store.delete_oidc_provider(provider_id)
    services.store.audit(session.user.username, "settings.oidc_remove", row["name"])


__all__ = ["COOKIE", "router"]
