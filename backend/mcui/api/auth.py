"""Login, logout, current user (AU-1) and user management with project grants (AU-2, D81).

Two-factor sign-in for local accounts (D99): after the right password, a user with
two-factor gets a short-lived ticket instead of a session, and signs in with a code from
their authenticator app or a recovery code. A user who must have two-factor (Settings →
Sign-in) but hasn't set it up gets a session that can only set it up. The break-glass
account can't be removed or demoted here, and its sign-ins raise an alert.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from typing import Annotated, Any
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from mcui import instance
from mcui.api.deps import (
    COOKIE,
    AdminDep,
    LXDDep,
    ScopeDep,
    ServicesDep,
    SessionDep,
    StoreDep,
    get_lxd,
)
from mcui.api.instances import ProjectName
from mcui.auth import keys, twofactor
from mcui.auth.store import AuthError, ProjectRole, Role, Session, Store, User
from mcui.lxd.client import LXDClient
from mcui.lxd.projects import NoSuchProject, is_restricted
from mcui.services import Services

router = APIRouter(prefix="/api")


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=1024)


class Grant(BaseModel):
    role: ProjectRole
    # an admin grant may also add host paths and USB devices (D86)
    host_devices: bool = False


class NewUser(LoginBody):
    role: Role = "viewer"
    # a project user's first projects, granted with the user (D115 U3.15)
    grants: dict[ProjectName, Grant] = Field(default_factory=dict, max_length=64)


Code = Annotated[str, Field(min_length=1, max_length=64)]
KeyAnswer = dict[str, Any]  # PublicKeyCredential.toJSON(); size checked in _key_answer
REQUIRE_KEY = "auth.require_2fa"  # "off", "admins" or "all" (D99)


class StepUp(BaseModel):
    """A cluster admin's own password, and code if they have two-factor, asked again before
    changing someone else's password or two-factor (D99)."""

    confirm_password: str | None = Field(default=None, max_length=1024)
    confirm_code: Code | None = None
    confirm_key: KeyAnswer | None = None  # or one of their security keys (D99 step 2)


class UserChange(StepUp):
    role: Role | None = None
    password: str | None = Field(default=None, min_length=1, max_length=1024)


class SecondFactor(BaseModel):
    ticket: str = Field(min_length=20, max_length=100)
    code: Code | None = None
    key: KeyAnswer | None = None  # a security key's answer instead (D99 step 2)


class CodeBody(BaseModel):
    """One of the user's own second factors: a code, or a key's answer."""

    code: Code | None = None
    key: KeyAnswer | None = None


class Confirm(BaseModel):
    code: Code
    # replacing an authenticator: proof from the current second factor too
    current: Code | None = None
    current_key: KeyAnswer | None = None


class NewPassword(BaseModel):
    current: str = Field(min_length=1, max_length=1024)
    password: str = Field(min_length=1, max_length=1024)


def _user(u: User) -> dict[str, Any]:
    return {
        "username": u.username,
        "role": u.role,
        "grants": u.grants,
        "host_devices": sorted(u.host_devices),
        "break_glass": u.break_glass,
        "two_factor": u.two_factor,
        "provider": u.provider,
    }


def _me(s: Session) -> dict[str, Any]:
    return {"user": _user(s.user), "csrf": s.csrf, "needs_2fa": s.needs_2fa}


SIGNIN_MODE_KEY = "auth.password_signin"  # "on" (default) or "off" (D98)
LOCAL_USERS_KEY = "auth.password_users"  # who still may, with it off


def password_allowed(store: Store, user: User) -> bool:
    """With password sign-in off, only the break-glass account and the local accounts a
    cluster admin names may still use one (D98)."""
    if (store.get_setting(SIGNIN_MODE_KEY) or "on") == "on" or user.break_glass:
        return True
    return user.username in (store.get_setting(LOCAL_USERS_KEY) or [])


def _methods(store: Store, user: User) -> list[str]:
    """How ``user`` can give the second factor: an app's code, a key, a recovery code."""
    return (
        (["totp"] if store.has_totp(user) else [])
        + (["key"] if store.keys(user) else [])
        + ["recovery"]
    )


def _rp(services: Services, request: Request) -> keys.Relying:
    return keys.relying(services.settings.server.public_url, str(request.base_url))


def _key_answer(answer: KeyAnswer) -> KeyAnswer:
    if len(json.dumps(answer)) > keys.CREDENTIAL_BYTES:
        raise HTTPException(status_code=413, detail="the key's answer is too big")
    return answer


def _verify_key(
    services: Services, request: Request, user: User, purpose: str, answer: KeyAnswer
) -> str | None:
    """A key's answer to the challenge kept for ``purpose``: "key" if it's right."""
    store = services.store
    answer = _key_answer(answer)
    challenge = store.take_challenge(user, purpose)
    if challenge is None:
        return None
    rp = _rp(services, request)
    try:
        # only keys made under this name: one added at another address doesn't count here
        key_id, count = keys.verify_authentication(
            rp, answer, challenge, store.keys(user, rp.rp_id)
        )
    except keys.KeyRefused:
        return None
    store.used_key(key_id, count)
    return "key"


def required(store: Store, user: User) -> bool:
    """Must ``user`` sign in with two-factor (Settings → Sign-in)? Not one from a
    provider: that's the provider's (D98)."""
    if user.provider:
        return False
    mode = store.get_setting(REQUIRE_KEY) or "off"
    return mode == "all" or (mode == "admins" and user.is_admin)


def _address(request: Request) -> str:
    return request.client.host if request.client else ""


def _throttled(wait: float) -> HTTPException:
    return HTTPException(
        status_code=429,
        detail="too many failed sign-ins: wait a few minutes",
        headers={"Retry-After": str(int(wait) + 1)},
    )


def _signed_in(
    services: Services, request: Request, response: Response, user: User, how: str | None
) -> dict[str, Any]:
    """The session, its cookie and the audit entry, once every factor is right."""
    return _me(
        signed_in_cookie(services, request, response, user, {"second_factor": how} if how else {})
    )


def signed_in_cookie(
    services: Services,
    request: Request,
    response: Response,
    user: User,
    extra: dict[str, Any],
) -> Session:
    """A new session and its cookie, audited (local or OIDC sign-in, D98)."""
    store = services.store
    ttl = services.settings.server.session_hours * 3600
    needs = required(store, user) and not user.two_factor
    session = store.create_session(user, ttl, needs_2fa=needs)
    response.set_cookie(
        COOKIE,
        session.token,
        max_age=ttl,
        httponly=True,
        samesite="strict",
        secure=services.settings.server.secure_cookies,
        path="/",
    )
    detail: dict[str, Any] = {"address": _address(request), **extra}
    if user.break_glass:
        detail["break_glass"] = True
    store.audit(user.username, "auth.login", detail=detail)
    return session


@router.post("/auth/login")
async def login(
    body: LoginBody, request: Request, response: Response, services: ServicesDep
) -> dict[str, Any]:
    store, limiter = services.store, services.logins
    address = _address(request)
    # counted before the hash, so parallel attempts can't all slip past the limit (D90)
    wait = limiter.attempt(address, body.username)
    if wait > 0:
        raise _throttled(wait)
    row, stored = store.login_lookup(body.username)
    # argon2 in a worker thread, two at a time: each takes tens of ms of CPU and 64 MiB,
    # and on the event loop a handful of sign-ins stalled every page and stream (D88)
    async with services.hashing:
        ok = await asyncio.to_thread(store.verify, stored, body.password)
    user = store.login_finish(row, body.password) if ok else None
    if user is None:
        # what was typed as a username is sometimes a password: keep only real usernames
        known = row is not None
        store.audit(
            body.username if known else None,
            "auth.login",
            ok=False,
            detail=None if known else {"username": "(unknown)"},
        )
        raise HTTPException(status_code=401, detail="invalid username or password")
    if not password_allowed(store, user):
        # the same answer as a wrong password: a right one isn't confirmed (D98 review)
        store.audit(user.username, "auth.login", ok=False, detail={"why": "password sign-in off"})
        raise HTTPException(status_code=401, detail="invalid username or password")
    if user.two_factor:
        # the password alone isn't enough: the failure count stays until the code is right
        return {
            "second_factor": True,
            "ticket": store.new_ticket(user),
            "methods": _methods(store, user),
        }
    limiter.succeeded(address, body.username)
    return _signed_in(services, request, response, user, None)


def _login_purpose(ticket: str) -> str:
    return "login:" + hashlib.sha256(ticket.encode()).hexdigest()[:16]


class Ticket(BaseModel):
    ticket: str = Field(min_length=20, max_length=100)


@router.post("/auth/login/key")
async def login_key_options(
    body: Ticket, services: ServicesDep, request: Request
) -> dict[str, Any]:
    """The second step with a security key: what to ask the browser for."""
    store = services.store
    user = store.ticket_user(body.ticket, count=False)
    if user is None:
        raise HTTPException(status_code=401, detail="sign-in expired: enter your password again")
    rp = _rp(services, request)
    user_keys = store.keys(user, rp.rp_id)
    if not user_keys:
        raise HTTPException(status_code=409, detail="no security key is set up for this account")
    options, challenge = keys.authentication(rp, user_keys)
    store.set_challenge(user, _login_purpose(body.ticket), challenge)
    return options


@router.post("/auth/login/second")
async def login_second(
    body: SecondFactor, request: Request, response: Response, services: ServicesDep
) -> dict[str, Any]:
    """The second step: a code from the authenticator app, or a recovery code."""
    store, limiter = services.store, services.logins
    user = store.ticket_user(body.ticket)
    if user is None:
        raise HTTPException(status_code=401, detail="sign-in expired: enter your password again")
    address = _address(request)
    # wrong codes per user from anywhere, as well as per address (D99 review)
    wait = max(limiter.attempt(address, user.username), services.codes.wait(user.username))
    if wait > 0:
        raise _throttled(wait)
    how = None
    if body.key is not None:
        how = _verify_key(services, request, user, _login_purpose(body.ticket), body.key)
    elif body.code:
        how = store.check_second_factor(user, body.code)
    if how is None:
        services.codes.failed(user.username)
        store.audit(
            user.username,
            "auth.login",
            ok=False,
            detail={"second_factor": "wrong", "address": address},
        )
        raise HTTPException(status_code=401, detail="wrong code")
    store.end_ticket(body.ticket)
    # both steps' attempts are given back: a sign-in isn't a failure (D99 review)
    limiter.succeeded(address, user.username)
    limiter.succeeded(address, user.username)
    services.codes.succeeded(user.username)
    return _signed_in(services, request, response, user, how)


@router.post("/auth/logout", status_code=204)
async def logout(session: SessionDep, store: StoreDep, response: Response) -> None:
    store.delete_session(session.token)
    store.audit(session.user.username, "auth.logout")
    response.delete_cookie(COOKIE, path="/")


@router.get("/auth/me")
async def me(session: SessionDep) -> dict[str, Any]:
    return _me(session)


# --- one's own two-factor and password (D99) --------------------------------------------


def _issuer(services: Services) -> str:
    """The name authenticator apps show: the app, and which copy of it (its name, D100,
    or else where it runs)."""
    # apps split the label at the first colon (a port's, an IPv6 address's), so there's
    # none in it (D99 review)
    named = instance.name(services.store)
    if named != instance.DEFAULT:
        return f"microcloud-ui ({named.replace(':', ' ')})"
    host = urlsplit(services.settings.server.public_url or "").hostname
    return f"microcloud-ui ({host})" if host and ":" not in host else "microcloud-ui"


@router.get("/auth/2fa")
async def my_two_factor(session: SessionDep, store: StoreDep) -> dict[str, Any]:
    user = store.get_user(session.user.username) or session.user
    return {
        "enabled": user.two_factor,
        "recovery_left": store.recovery_left(user) if user.two_factor else 0,
        "required": required(store, user),
        "totp": store.has_totp(user),
        "keys": [
            {k: key[k] for k in ("id", "name", "created_at", "last_used_at")}
            for key in store.keys(user)
        ],
    }


@router.post("/auth/2fa/setup")
async def setup_two_factor(
    session: SessionDep, store: StoreDep, services: ServicesDep
) -> dict[str, Any]:
    """A new authenticator key (and its QR code's URI), until a first code confirms it.
    With two-factor on already, setting up a new app replaces the old one when confirmed."""
    if session.user.provider:
        raise HTTPException(status_code=409, detail="your provider looks after two-factor")
    secret = store.begin_totp(session.user)
    return {
        "secret": secret,
        "uri": twofactor.uri(secret, session.user.username, _issuer(services)),
    }


@router.post("/auth/2fa/confirm")
async def confirm_two_factor(
    body: Confirm, session: SessionDep, store: StoreDep, services: ServicesDep, request: Request
) -> dict[str, Any]:
    user = store.get_user(session.user.username) or session.user
    if user.two_factor:
        # replacing it: a session alone mustn't swap in someone else's app (D99 review)
        if not body.current and body.current_key is None:
            raise HTTPException(
                status_code=403,
                detail="a code from your current app (or a recovery code) is needed",
            )
        await _check_code(services, request, user, body.current, body.current_key)
    wait = services.logins.attempt(_address(request), user.username)
    if wait > 0:
        raise _throttled(wait)
    try:
        codes = store.confirm_totp(user, body.code)
    except AuthError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    if codes is None:
        raise HTTPException(
            status_code=400, detail="wrong code: check the app's clock and try again"
        )
    services.logins.succeeded(_address(request), user.username)
    # sessions signed in by password alone end; this one carries on
    store.end_sessions(user, keep=session.token)
    store.audit(user.username, "user.2fa_on", user.username)
    return {"recovery_codes": codes}


# --- security keys and passkeys (WebAuthn, D99 step 2) ------------------------------------


class KeyOptions(BaseModel):
    # adding a key when two-factor is on already: the password and a current second
    # factor, so neither a session nor a password alone can put someone else's key on the
    # account (D99 review)
    password: str | None = Field(default=None, max_length=1024)
    code: Code | None = None
    key: KeyAnswer | None = None


class NewKey(BaseModel):
    credential: KeyAnswer
    name: str = Field(min_length=1, max_length=64)


class RemoveKey(BaseModel):
    # the password and a second factor (the key itself will do): removing the last key
    # turns two-factor off, which needs as much as /2fa/remove (D99 review)
    password: str = Field(min_length=1, max_length=1024)
    code: Code | None = None
    key: KeyAnswer | None = None


@router.post("/auth/2fa/keys/options")
async def key_options(
    body: KeyOptions, session: SessionDep, services: ServicesDep, request: Request
) -> dict[str, Any]:
    """What to ask the browser for, to add a security key or passkey."""
    store = services.store
    user = store.get_user(session.user.username) or session.user
    if user.provider:
        raise HTTPException(status_code=409, detail="your provider looks after two-factor")
    if user.two_factor:
        await _confirm_password(services, request, user, body.password)
        await _check_code(services, request, user, body.code, body.key)
    rp = _rp(services, request)
    if why := keys.unusable(rp):
        raise HTTPException(status_code=409, detail=why)
    user_keys = store.keys(user)
    if len(user_keys) >= keys.MAX_KEYS:
        raise HTTPException(status_code=409, detail=f"at most {keys.MAX_KEYS} keys")
    options, challenge = keys.registration(rp, user.id, user.username, user_keys)
    store.set_challenge(user, "register", challenge)
    return options


@router.post("/auth/2fa/keys")
async def add_key(
    body: NewKey, session: SessionDep, services: ServicesDep, request: Request
) -> dict[str, Any]:
    """The browser's answer: the key is added. The first second factor comes with
    recovery codes (shown once), and ends the user's password-only sessions."""
    store = services.store
    user = store.get_user(session.user.username) or session.user
    challenge = store.take_challenge(user, "register")
    if challenge is None:
        raise HTTPException(status_code=409, detail="start adding a key again (it took too long)")
    rp = _rp(services, request)
    try:
        cred_id, public_key, count = keys.verify_registration(
            rp, _key_answer(body.credential), challenge
        )
        codes = store.add_key(user, cred_id, public_key, count, body.name.strip(), rp.rp_id)
    except (keys.KeyRefused, AuthError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if codes is not None:
        store.end_sessions(user, keep=session.token)
    store.audit(user.username, "user.key_add", user.username, detail={"name": body.name.strip()})
    return {"recovery_codes": codes}


@router.post("/auth/2fa/keys/assert")
async def key_assert_options(
    session: SessionDep, services: ServicesDep, request: Request
) -> dict[str, Any]:
    """A challenge for one's own keys, to confirm an action with a key instead of a code
    (new recovery codes, turning two-factor off, an admin's confirmation)."""
    store = services.store
    rp = _rp(services, request)
    user_keys = store.keys(session.user, rp.rp_id)
    if not user_keys:
        raise HTTPException(status_code=409, detail="no security key is set up")
    options, challenge = keys.authentication(rp, user_keys)
    store.set_challenge(session.user, "confirm", challenge)
    return options


@router.post("/auth/2fa/keys/{key_id}/remove", status_code=204)
async def remove_key(
    key_id: int, body: RemoveKey, session: SessionDep, services: ServicesDep, request: Request
) -> None:
    store = services.store
    user = store.get_user(session.user.username) or session.user
    mine = [k for k in store.keys(user) if k["id"] == key_id]
    if not mine:
        raise HTTPException(status_code=404, detail="no such key")
    last = len(store.keys(user)) == 1 and not store.has_totp(user)
    if last and required(store, user):
        raise HTTPException(
            status_code=409,
            detail="two-factor is required for your account: add another key or an app first",
        )
    await _confirm_password(services, request, user, body.password)
    await _check_code(services, request, user, body.code, body.key)
    store.remove_key(user, key_id)
    store.audit(user.username, "user.key_remove", user.username, detail={"name": mine[0]["name"]})
    if last:
        store.audit(user.username, "user.2fa_off", user.username)


async def _check_code(
    services: Services,
    request: Request,
    user: User,
    code: str | None,
    key: KeyAnswer | None = None,
) -> None:
    """One of the user's own second factors (a code, or a key's answer to the "confirm"
    challenge), throttled as sign-ins are."""
    if not code and key is None:
        raise HTTPException(status_code=403, detail="a code or your security key is needed")
    wait = max(
        services.logins.attempt(_address(request), user.username),
        services.codes.wait(user.username),
    )
    if wait > 0:
        raise _throttled(wait)
    if key is not None:
        ok = _verify_key(services, request, user, "confirm", key)
    else:
        ok = services.store.check_second_factor(user, code or "")
    if ok is None:
        services.codes.failed(user.username)
        raise HTTPException(
            status_code=400, detail="wrong code" if key is None else "the key didn't check out"
        )
    services.logins.succeeded(_address(request), user.username)
    services.codes.succeeded(user.username)


@router.post("/auth/2fa/recovery-codes")
async def new_recovery_codes(
    body: CodeBody, session: SessionDep, services: ServicesDep, request: Request
) -> dict[str, Any]:
    store, user = services.store, services.store.get_user(session.user.username) or session.user
    if not user.two_factor:
        raise HTTPException(status_code=409, detail="two-factor isn't on")
    await _check_code(services, request, user, body.code, body.key)
    codes = store.new_recovery_codes(user)
    store.audit(user.username, "user.2fa_recovery", user.username)
    return {"recovery_codes": codes}


@router.post("/auth/2fa/remove", status_code=204)
async def remove_two_factor(
    body: CodeBody, session: SessionDep, services: ServicesDep, request: Request
) -> None:
    store, user = services.store, services.store.get_user(session.user.username) or session.user
    if not user.two_factor:
        raise HTTPException(status_code=409, detail="two-factor isn't on")
    if required(store, user):
        raise HTTPException(
            status_code=409,
            detail="two-factor is required for your account: set up a new app instead",
        )
    await _check_code(services, request, user, body.code, body.key)
    store.remove_two_factor(user)
    store.audit(user.username, "user.2fa_off", user.username)


@router.post("/auth/2fa/totp/remove", status_code=204)
async def remove_app(
    body: CodeBody, session: SessionDep, services: ServicesDep, request: Request
) -> None:
    """The authenticator app alone, keeping the keys (D99 review)."""
    store = services.store
    user = store.get_user(session.user.username) or session.user
    if not store.has_totp(user):
        raise HTTPException(status_code=409, detail="no authenticator app is set up")
    if not store.keys(user) and required(store, user):
        raise HTTPException(
            status_code=409, detail="two-factor is required for your account: add a key first"
        )
    await _check_code(services, request, user, body.code, body.key)
    store.remove_totp(user)
    store.audit(user.username, "user.totp_off", user.username)


@router.post("/auth/password", status_code=204)
async def change_my_password(
    body: NewPassword, session: SessionDep, services: ServicesDep, request: Request
) -> None:
    """A user's own new password, with the current one; every session ends (sign in
    again with the new one)."""
    await _confirm_password(services, request, session.user, body.current)
    hashed = await _hash(services, body.password)
    services.store.set_password(session.user.username, body.password, hashed=hashed)
    services.store.audit(
        session.user.username,
        "user.update",
        session.user.username,
        detail={"password": True, "self": True},
    )


async def _hash(services: Services, password: str) -> str:
    """argon2 off the event loop, as at sign-in (D88)."""
    async with services.hashing:
        return await asyncio.to_thread(services.store.hasher.hash, password)


def _not_break_glass(target: User, admin: User) -> None:
    """The break-glass account's password and two-factor change only by itself, or on the
    host: another admin can't take it over in the app (D99 review)."""
    if target.break_glass and target.username != admin.username:
        raise HTTPException(
            status_code=409,
            detail=f"{target.username} is the break-glass account: its password and two-factor "
            "are changed by itself, or on the host (mcui user passwd / reset-2fa)",
        )


async def _confirm_password(
    services: Services, request: Request, user: User, password: str | None
) -> None:
    store, limiter = services.store, services.logins
    address = _address(request)
    wait = limiter.attempt(address, user.username)
    if wait > 0:
        raise _throttled(wait)
    _, stored = store.login_lookup(user.username)
    async with services.hashing:
        ok = bool(password) and await asyncio.to_thread(store.verify, stored, password or "")
    if not ok:
        raise HTTPException(status_code=403, detail="your password isn't right")
    limiter.succeeded(address, user.username)


async def _step_up(services: Services, request: Request, admin: User, body: StepUp) -> None:
    """A cluster admin's own password, and code if they have two-factor, again (D99)."""
    if admin.provider:
        # no password here to ask for (D98 review)
        raise HTTPException(
            status_code=409,
            detail="this needs a cluster admin with a local account (or the host: mcui user "
            "passwd / reset-2fa); you sign in through " + admin.provider,
        )
    await _confirm_password(services, request, admin, body.confirm_password)
    fresh = services.store.get_user(admin.username) or admin
    if fresh.two_factor:
        if not body.confirm_code and body.confirm_key is None:
            raise HTTPException(status_code=403, detail="your two-factor code is needed too")
        await _check_code(services, request, fresh, body.confirm_code, body.confirm_key)


@router.post("/users/{username}/2fa/reset", status_code=204)
async def reset_two_factor(
    username: str,
    body: StepUp,
    session: AdminDep,
    services: ServicesDep,
    request: Request,
) -> None:
    """Remove someone's two-factor (a lost phone): they're signed out, and set it up again
    at their next sign-in if it's required."""
    store = services.store
    user = _existing(store, username)
    _not_break_glass(user, session.user)
    await _step_up(services, request, session.user, body)
    store.remove_two_factor(user)
    store.end_sessions(user, keep=session.token if user.username == session.user.username else None)
    store.audit(session.user.username, "user.reset_2fa", username)


@router.get("/users")
async def list_users(_: AdminDep, store: StoreDep) -> list[dict[str, Any]]:
    return [_user(u) for u in store.list_users()]


@router.post("/users", status_code=201)
async def create_user(body: NewUser, session: AdminDep, services: ServicesDep) -> dict[str, Any]:
    store = services.store
    if body.grants and body.role != "project":
        raise HTTPException(
            status_code=409, detail="grants are for project users, not a global role"
        )
    if body.grants:
        # LXD only when there are grants to check: a user alone needs none (review)
        lxd = await get_lxd(services)
        # every grant checked before the user exists, so a refused one leaves nothing behind
        for project, grant in body.grants.items():
            await _check_grant(lxd, project, grant)
    grants = {p: (g.role, g.host_devices) for p, g in body.grants.items()}
    try:
        user = store.add_user_with_grants(body.username, body.password, body.role, grants)
    except AuthError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    store.audit(session.user.username, "user.create", body.username, detail={"role": body.role})
    for project, grant in body.grants.items():
        store.audit(
            session.user.username,
            "user.grant",
            body.username,
            detail={"project": project, "role": grant.role, "host_devices": grant.host_devices},
        )
    return _user(user)


def _existing(store: StoreDep, username: str) -> User:
    user = store.get_user(username)
    if user is None:
        raise HTTPException(status_code=404, detail="no such user")
    return user


def _keep_an_admin(store: StoreDep, user: User) -> None:
    if user.is_admin and store.count_admins() <= 1:
        raise HTTPException(status_code=409, detail="cannot remove the last admin")


@router.patch("/users/{username}")
async def change_user(
    username: str,
    body: UserChange,
    session: AdminDep,
    services: ServicesDep,
    request: Request,
) -> dict[str, Any]:
    store = services.store
    user = _existing(store, username)
    changed: dict[str, Any] = {}
    if body.password is not None:
        if user.provider:
            raise HTTPException(
                status_code=409,
                detail=f"{username} signs in through {user.provider}: no password here",
            )
        # setting someone's password hands over their account: the admin proves it's them
        _not_break_glass(user, session.user)
        await _step_up(services, request, session.user, body)
    if body.role is not None and body.role != user.role:
        _keep_an_admin(store, user)
        try:
            store.set_role(username, body.role)
        except AuthError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        changed["role"] = body.role
        # a new cluster admin may now need two-factor (D99 review)
        store.apply_requirement(store.get_setting(REQUIRE_KEY) or "off", keep=session.token)
    if body.password is not None:
        store.set_password(username, body.password, hashed=await _hash(services, body.password))
        changed["password"] = True
    store.audit(session.user.username, "user.update", username, detail=changed)
    return _user(_existing(store, username))


async def _check_grant(lxd: LXDClient, project: str, body: Grant) -> None:
    try:
        restricted = await is_restricted(lxd, project)
    except NoSuchProject as e:
        raise HTTPException(status_code=404, detail=f"no project {project!r}") from e
    if body.role != "viewer" and not restricted:
        raise HTTPException(
            status_code=409,
            detail=f"project {project!r} isn't restricted (restricted=true), so only a viewer "
            "grant is allowed: without it a project operator or admin could reach the host",
        )
    if body.host_devices and body.role != "admin":
        raise HTTPException(
            status_code=409, detail="only an admin grant can carry the host-devices right"
        )


@router.put("/users/{username}/grants/{project}")
async def set_grant(
    username: str,
    project: ProjectName,
    body: Grant,
    session: AdminDep,
    store: StoreDep,
    lxd: LXDDep,
) -> dict[str, Any]:
    user = _existing(store, username)
    if user.role != "project":
        raise HTTPException(
            status_code=409,
            detail=f"{username} has the global {user.role} role; grants are for project users",
        )
    await _check_grant(lxd, project, body)
    store.set_grant(username, project, body.role, body.host_devices)
    store.audit(
        session.user.username,
        "user.grant",
        username,
        detail={"project": project, "role": body.role, "host_devices": body.host_devices},
    )
    return _user(_existing(store, username))


@router.delete("/users/{username}/grants/{project}")
async def remove_grant(
    username: str, project: ProjectName, session: AdminDep, store: StoreDep
) -> dict[str, Any]:
    _existing(store, username)
    try:
        store.remove_grant(username, project)
    except AuthError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    store.audit(session.user.username, "user.revoke", username, detail={"project": project})
    return _user(_existing(store, username))


@router.delete("/users/{username}", status_code=204)
async def delete_user(username: str, session: AdminDep, store: StoreDep) -> None:
    user = _existing(store, username)
    _keep_an_admin(store, user)
    try:
        store.delete_user(username)
    except AuthError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    store.audit(session.user.username, "user.delete", username)


@router.get("/audit")
async def audit(
    scope: ScopeDep, store: StoreDep, limit: int = 100, before: int | None = None
) -> list[dict[str, Any]]:
    """Cluster admins and viewers see everything (a viewer reads all, owner 2026-11-13);
    project users only changes to their projects' objects (targets are ``project/...``),
    never user or login entries."""
    limit = max(1, min(limit, 1000))
    if scope.everything:
        return store.audit_entries(limit=limit, before_id=before)
    mine = [
        e
        for e in store.audit_entries(limit=5000, before_id=before)
        if not e["action"].startswith(("user.", "auth."))
        and str(e["target"] or "").split("/", 1)[0] in (scope.projects or ())
        and "/" in str(e["target"] or "")
    ]
    return mine[:limit]
