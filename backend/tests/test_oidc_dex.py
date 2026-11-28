"""Signing in through a real OpenID provider (D98): Dex, started by CI's ``oidc-dex`` job
(``DEX_ISSUER`` and ``DEX_CA`` set); skipped elsewhere. Drives the whole flow as a
browser would: the app's start, Dex's login form, the redirect back, the session."""

import os
import re
from urllib.parse import urljoin

import httpx
import pytest

from mcui.api.deps import CSRF_HEADER
from tests.test_api import app, client, login, services  # noqa: F401

ISSUER = os.environ.get("DEX_ISSUER")
pytestmark = pytest.mark.skipif(not ISSUER, reason="needs Dex (CI job oidc-dex)")


async def dex_sign_in(c, dex, provider_id, email):
    """Start in the app, sign in at Dex, come back: the app's final answer."""
    r = await c.get(f"/api/auth/oidc/{provider_id}/start")
    url = r.headers["location"]
    for _ in range(10):  # Dex: /auth -> /auth/local -> the login form
        r = await dex.get(url)
        if r.status_code in (302, 303):
            url = urljoin(url, r.headers["location"])
            continue
        break
    form = re.search(r'<form[^>]*action="([^"]+)"', r.text)
    action = urljoin(url, form.group(1).replace("&amp;", "&")) if form else url
    r = await dex.post(action, data={"login": email, "password": "password"})
    url = urljoin(action, r.headers["location"])
    for _ in range(10):  # Dex's approval (skipped), then back to us
        if url.startswith("http://test/"):
            break
        r = await dex.get(url)
        url = urljoin(url, r.headers["location"])
    return await c.get(url.removeprefix("http://test"))


async def test_sign_in_through_dex(app, services):  # noqa: F811
    services.oidc_http = httpx.AsyncClient(verify=os.environ["DEX_CA"], timeout=15)
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        r = await c.post(
            "/api/settings/sign-in/providers",
            json={
                "name": "Dex",
                "kind": "generic",
                "issuer": ISSUER,
                "client_id": "mcui",
                "client_secret": "dex-test-secret",
                "domains": ["example.org"],
                "slug": "dexci0001",
            },
            headers=h,
        )
        assert r.status_code == 201, r.text
        pid = r.json()["id"]
    async with (
        client(app) as c,
        httpx.AsyncClient(verify=os.environ["DEX_CA"], follow_redirects=False) as dex,
    ):
        r = await dex_sign_in(c, dex, pid, "ann@example.org")
        assert r.status_code == 303 and r.headers["location"] == "/", r.headers
        me = (await c.get("/api/auth/me")).json()
        assert me["user"]["username"] == "ann@example.org" and me["user"]["provider"] == "Dex"
    async with (
        client(app) as c,
        httpx.AsyncClient(verify=os.environ["DEX_CA"], follow_redirects=False) as dex,
    ):
        # Dex signs her in, but her domain isn't allowed here
        r = await dex_sign_in(c, dex, pid, "eve@elsewhere.example")
        assert r.headers["location"] == "/?sign_in=refused"
        assert (await c.get("/api/auth/me")).status_code == 401
    await services.oidc_http.aclose()
