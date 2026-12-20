"""Signing in with OIDC (D98) against a fake provider: discovery, keys and a token
endpoint that signs ID tokens with a real RSA key, so the checks run on real signatures."""

import base64
import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import respx
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa

from mcui.api.deps import CSRF_HEADER
from mcui.auth import oidc
from tests.test_api import app, client, login, services  # noqa: F401

ISSUER = "https://id.example.org"
GUID = "11111111-2222-3333-4444-555555555555"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class FakeProvider:
    """An OpenID provider: answers discovery, JWKS and the token endpoint."""

    def __init__(self, issuer=ISSUER, discovery_at=None):
        self.issuer = issuer
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.kid = "k1"
        self.claims: dict = {}
        self.base = discovery_at or issuer
        self.token_reply: httpx.Response | None = None
        self.last_form: dict = {}

    def jwk(self):
        n = self.key.public_key().public_numbers()
        return {
            "kty": "RSA",
            "kid": self.kid,
            "alg": "RS256",
            "n": b64(n.n.to_bytes(256, "big")),
            "e": b64(n.e.to_bytes(3, "big")),
        }

    def sign(self, claims, alg="RS256", kid=None, key=None):
        head = {"alg": alg, "kid": kid or self.kid, "typ": "JWT"}
        signed = f"{b64(json.dumps(head).encode())}.{b64(json.dumps(claims).encode())}"
        if alg == "none":
            return signed + "."
        sig = (key or self.key).sign(signed.encode(), padding.PKCS1v15(), hashes.SHA256())
        return f"{signed}.{b64(sig)}"

    def mount(self):
        respx.get(f"{self.base}/.well-known/openid-configuration").mock(
            return_value=httpx.Response(
                200,
                json={
                    "issuer": self.issuer,
                    "authorization_endpoint": f"{self.base}/authorize",
                    "token_endpoint": f"{self.base}/token",
                    "jwks_uri": f"{self.base}/jwks",
                },
            )
        )
        respx.get(f"{self.base}/jwks").mock(
            side_effect=lambda r: httpx.Response(200, json={"keys": [self.jwk()]})
        )
        respx.post(f"{self.base}/token").mock(side_effect=self._token)

    def _token(self, request):
        self.last_form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if self.token_reply is not None:
            return self.token_reply
        claims = {
            "iss": self.issuer,
            "aud": self.client_id,
            "exp": time.time() + 300,
            "iat": time.time(),
            "nonce": self.nonce,
            **self.claims,
        }
        return httpx.Response(200, json={"id_token": self.sign(claims), "access_token": "a"})


@pytest.fixture(autouse=True)
def fresh_caches():
    oidc._discovery.clear()
    oidc._jwks.clear()
    oidc._failed.clear()


async def add_provider(c, h, **over):
    body = {
        "name": "Example SSO",
        "kind": "generic",
        "issuer": ISSUER,
        "client_id": "mcui",
        "client_secret": "s3cret",
        "domains": ["example.org"],
        "slug": f"slug{len(str(over))}x{abs(hash(str(over))) % 10**6:06d}",
        **over,
    }
    r = await c.post("/api/settings/sign-in/providers", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


async def sign_in(c, fake, provider_id):
    """Start, as the browser follows it; then the provider's redirect back."""
    r = await c.get(f"/api/auth/oidc/{provider_id}/start")
    assert r.status_code == 303, r.text
    url = urlsplit(r.headers["location"])
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    fake.nonce, fake.client_id = q["nonce"], q["client_id"]
    fake.query = q
    return await c.get(urlsplit(q["redirect_uri"]).path, params={"state": q["state"], "code": "c1"})


# --- the rules --------------------------------------------------------------------------


def test_providers_need_a_rule():
    def p(**over):
        base = {"id": 0, "name": "x", "kind": "generic", "client_id": "c", "client_secret": "s"}
        return oidc.Provider(**{**base, **over})

    oidc.check(p(issuer=ISSUER, domains=["example.org"]))
    oidc.check(p(issuer=ISSUER, anyone=True))
    oidc.check(p(kind="google", domains=["example.org"]))
    oidc.check(p(kind="entra", tenant=GUID))
    oidc.check(p(kind="entra", tenant="contoso.example"))
    for bad, why in [
        (p(kind="other"), "kind"),
        (p(name=" ", issuer=ISSUER, anyone=True), "name"),
        (p(client_secret="", issuer=ISSUER, anyone=True), "secret"),
        (p(issuer=ISSUER), "who may sign in"),
        (p(issuer="http://id.example.org", anyone=True), "https"),
        (p(kind="google"), "Workspace domains"),
        (p(kind="google", domains=["example.org"], anyone=True), "can't allow anyone"),
        (p(kind="entra", tenant="common"), "not common"),
        (p(kind="entra", tenant="organizations"), "not common"),
        (p(issuer=ISSUER, domains=["not a domain"]), "a domain"),
        (p(issuer=ISSUER, emails=["nope"]), "an email address"),
    ]:
        with pytest.raises(ValueError, match=why):
            oidc.check(bad)


def test_who_gets_in():
    d = oidc.Discovery(ISSUER, "", "", "", 0)
    g = oidc.Provider(0, "g", "google", "c", "s", domains=["example.org"])
    gd = oidc.Discovery(oidc.GOOGLE_ISSUER, "", "", "", 0)
    work = {"sub": "1", "hd": "example.org", "email": "a@example.org", "email_verified": True}
    assert oidc.allowed(g, gd, work).subject == "1"
    gmail = {"sub": "2", "email": "me@gmail.com", "email_verified": True}
    with pytest.raises(oidc.SignInRefused, match="Workspace"):
        oidc.allowed(g, gd, gmail)  # a personal account has no hd
    with pytest.raises(oidc.SignInRefused):
        oidc.allowed(g, gd, {**work, "hd": "other.org"})
    listed = oidc.Provider(0, "g", "google", "c", "s", emails=["me@gmail.com"])
    assert oidc.allowed(listed, gd, gmail).email == "me@gmail.com"
    with pytest.raises(oidc.SignInRefused, match="not listed"):
        oidc.allowed(listed, gd, {**gmail, "email_verified": False})
    e = oidc.Provider(0, "e", "entra", "c", "s", tenant=GUID)
    ed = oidc.Discovery(f"https://login.microsoftonline.com/{GUID}/v2.0", "", "", "", 0)
    person = oidc.allowed(e, ed, {"tid": GUID, "oid": "o1", "sub": "pairwise", "email": "x"})
    assert person.subject == f"{GUID}:o1" and person.email is None  # Entra's email names only
    with pytest.raises(oidc.SignInRefused, match="tenant"):
        oidc.allowed(e, ed, {"tid": "99999999-2222-3333-4444-555555555555", "oid": "o1"})
    gen = oidc.Provider(0, "x", "generic", "c", "s", issuer=ISSUER, domains=["example.org"])
    assert oidc.allowed(gen, d, {"sub": "s", "email": "B@Example.org", "email_verified": True})
    with pytest.raises(oidc.SignInRefused, match="not verified"):
        oidc.allowed(gen, d, {"sub": "s", "email": "b@example.org"})
    with pytest.raises(oidc.SignInRefused):
        oidc.allowed(gen, d, {"sub": "s", "email": "b@evil.org", "email_verified": True})
    with pytest.raises(oidc.SignInRefused, match="no subject"):
        oidc.allowed(gen, d, {"email": "b@example.org", "email_verified": True})
    anyone = oidc.Provider(0, "x", "generic", "c", "s", issuer=ISSUER, anyone=True)
    # no verified address: not named by what the provider says (D98 review)
    assert oidc.allowed(anyone, d, {"sub": "s", "preferred_username": "bob"}).name.startswith("x-")


# --- the flow ---------------------------------------------------------------------------


@respx.mock
async def test_sign_in_end_to_end(app, services):  # noqa: F811
    fake = FakeProvider()
    fake.mount()
    store = services.store
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        p = await add_provider(c, h)
        listed = (await c.get("/api/settings/sign-in/providers")).json()
        assert listed["redirect_uri"] == "http://test/api/auth/oidc/callback/"
        assert listed["providers"][0]["slug"] == p["slug"]
        assert (
            listed["providers"][0]["secret_set"] and "client_secret" not in listed["providers"][0]
        )
    async with client(app) as c:
        assert (await c.get("/api/auth/providers")).json() == [
            {"id": p["id"], "name": "Example SSO", "kind": "generic"}
        ]
        fake.claims = {"sub": "u-1", "email": "Ann@Example.org", "email_verified": True}
        r = await sign_in(c, fake, p["id"])
        assert r.status_code == 303 and r.headers["location"] == "/"
        q = fake.query
        assert q["code_challenge_method"] == "S256" and q["scope"] == "openid email profile"
        assert q["redirect_uri"] == f"http://test/api/auth/oidc/callback/{p['slug']}"
        # PKCE: the verifier sent at the swap is the challenge's
        import hashlib

        verifier = fake.last_form["code_verifier"]
        assert oidc.b64url(hashlib.sha256(verifier.encode()).digest()) == q["code_challenge"]
        assert fake.last_form["client_secret"] == "s3cret"  # noqa: S105
        me = (await c.get("/api/auth/me")).json()
        assert (
            me["user"]["username"] == "ann@example.org" and me["user"]["provider"] == "Example SSO"
        )
        assert me["user"]["role"] == "project" and me["user"]["grants"] == {}  # no access yet
        # again: the same account, found by the provider's ID, not the address
        fake.claims["email"] = "renamed@example.org"
        await sign_in(c, fake, p["id"])
        assert [u.username for u in store.list_users() if u.provider] == ["ann@example.org"]
    login_entry = store.audit_entries(limit=1)[0]
    assert (
        login_entry["action"] == "auth.login" and login_entry["detail"]["provider"] == "Example SSO"
    )


@respx.mock
async def test_refusals(app, services):  # noqa: F811
    fake = FakeProvider()
    fake.mount()
    store = services.store
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        p = await add_provider(c, h)
    ok = {"sub": "u", "email": "a@example.org", "email_verified": True}
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    cases = [
        ({**ok, "email": "a@evil.org"}, None, "refused"),  # the rule
        ({**ok, "iss": "https://evil.example"}, None, "refused"),
        ({**ok, "aud": "someone-else"}, None, "refused"),
        ({**ok, "aud": ["mcui", "x"]}, None, "refused"),  # several audiences, no azp
        ({**ok, "exp": time.time() - 3600}, None, "refused"),
        ({**ok, "nonce": "wrong"}, None, "refused"),
        (ok, lambda claims: fake.sign(claims, key=other_key), "refused"),  # forged
        (ok, lambda claims: fake.sign(claims, alg="none"), "refused"),
        (ok, lambda claims: fake.sign(claims, kid="unknown"), "refused"),
        (ok, lambda claims: "not.a.jwt.at.all", "refused"),
    ]
    for claims, signer, reason in cases:
        async with client(app) as c:
            r = await c.get(f"/api/auth/oidc/{p['id']}/start")
            q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
            full = {
                "iss": ISSUER,
                "aud": "mcui",
                "exp": time.time() + 300,
                "iat": time.time(),
                "nonce": q["nonce"],
                **claims,
            }
            token = signer(full) if signer else fake.sign(full)
            fake.token_reply = httpx.Response(200, json={"id_token": token})
            r = await c.get(
                urlsplit(q["redirect_uri"]).path, params={"state": q["state"], "code": "c"}
            )
            assert r.headers["location"] == f"/?sign_in={reason}", claims
            assert (await c.get("/api/auth/me")).status_code == 401
    assert not [u for u in store.list_users() if u.provider]
    # the token endpoint says no; no ID token
    for reply in (
        httpx.Response(400, json={"error": "invalid_grant"}),
        httpx.Response(200, json={}),
    ):
        fake.token_reply = reply
        async with client(app) as c:
            r = await c.get(f"/api/auth/oidc/{p['id']}/start")
            q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
            r = await c.get(
                urlsplit(q["redirect_uri"]).path, params={"state": q["state"], "code": "c"}
            )
            assert r.headers["location"] == "/?sign_in=failed"  # the provider, not the person
    why = [e["detail"]["why"] for e in store.audit_entries(limit=12) if not e["ok"]]
    assert any("invalid_grant" in w for w in why) and any("signature" in w for w in why)


@respx.mock
async def test_bound_to_the_browser(app, services):  # noqa: F811
    """A callback in another browser (no binding cookie), a replay, a provider's error,
    an unknown state: home with a reason, nobody signed in."""
    fake = FakeProvider()
    fake.mount()
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        p = await add_provider(c, h)
    async with client(app) as attacker:
        r = await attacker.get(f"/api/auth/oidc/{p['id']}/start")
        assert (
            "mcui_oidc" in r.headers["set-cookie"]
            and "samesite=lax" in r.headers["set-cookie"].lower()
        )
        q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
    async with client(app) as victim:
        r = await victim.get(
            urlsplit(q["redirect_uri"]).path, params={"state": q["state"], "code": "c"}
        )
        assert r.headers["location"] == "/?sign_in=expired"
    async with client(app) as c:
        r = await c.get(f"/api/auth/oidc/{p['id']}/start")
        q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
        back = urlsplit(q["redirect_uri"]).path
        r = await c.get(back, params={"state": q["state"], "error": "access_denied"})
        assert r.headers["location"] == "/?sign_in=refused"
        r = await c.get(back, params={"state": q["state"], "code": "c"})
        assert r.headers["location"] == "/?sign_in=expired"  # used
        assert (await c.get("/api/auth/oidc/99/start")).headers["location"] == "/?sign_in=failed"


@respx.mock
async def test_entra_by_domain_and_google(app, services):  # noqa: F811
    """Entra asked by domain answers with its tenant ID as issuer; Google's account
    picker hint; discovery failures."""
    entra = FakeProvider(
        issuer=f"https://login.microsoftonline.com/{GUID}/v2.0",
        discovery_at="https://login.microsoftonline.com/contoso.example/v2.0",
    )
    entra.mount()
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        e = await add_provider(
            c, h, name="Entra", kind="entra", issuer="", tenant="contoso.example", domains=[]
        )
        entra.claims = {
            "sub": "pairwise",
            "oid": "o-1",
            "tid": GUID,
            "preferred_username": "ann@contoso.example",
        }
        r = await sign_in(c, entra, e["id"])
        assert r.headers["location"] == "/"
        assert (await c.get("/api/auth/me")).json()["user"]["username"] == "ann@contoso.example"
    # a discovery document naming a shared issuer: refused
    oidc._discovery.clear()
    respx.get(
        "https://login.microsoftonline.com/contoso.example/v2.0/.well-known/openid-configuration"
    ).mock(
        return_value=httpx.Response(
            200, json={"issuer": "https://login.microsoftonline.com/{tenantid}/v2.0"}
        )
    )
    async with client(app) as c:
        r = await c.get(f"/api/auth/oidc/{e['id']}/start")
        assert r.headers["location"] == "/?sign_in=failed"
    respx.get("https://accounts.google.com/.well-known/openid-configuration").mock(
        return_value=httpx.Response(
            200,
            json={
                "issuer": "https://accounts.google.com",
                "authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth",
                "token_endpoint": "https://oauth2.googleapis.com/token",
                "jwks_uri": "https://www.googleapis.com/oauth2/v3/certs",
            },
        )
    )
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        g = await add_provider(
            c, h, name="Google", kind="google", issuer="", domains=["Example.ORG"]
        )
        r = await c.get(f"/api/auth/oidc/{g['id']}/start")
        q = parse_qs(urlsplit(r.headers["location"]).query)
        assert q["hd"] == ["example.org"] and r.headers["location"].startswith(
            "https://accounts.google.com/"
        )


async def test_provider_settings_and_password_sign_in(app, services):  # noqa: F811
    store = services.store
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        # password sign-in can't go off before there's another way in
        r = await c.put("/api/settings/sign-in", json={"password_signin": "off"}, headers=h)
        assert r.status_code == 409
        r = await c.post(
            "/api/settings/sign-in/providers",
            json={
                "name": "x",
                "kind": "generic",
                "issuer": ISSUER,
                "client_id": "c",
                "slug": "abcdefgh",
            },
            headers=h,
        )
        assert r.status_code == 400 and "secret" in r.text
        r = await c.post(
            "/api/settings/sign-in/providers",
            json={
                "name": "x",
                "kind": "google",
                "client_id": "c",
                "client_secret": "s",
                "slug": "abcdefgh",
            },
            headers=h,
        )
        assert r.status_code == 400 and "Workspace" in r.text
        p = await add_provider(c, h)
        url = f"/api/settings/sign-in/providers/{p['id']}"
        body = {
            "name": "Renamed",
            "kind": "generic",
            "issuer": ISSUER,
            "client_id": "mcui",
            "domains": ["example.org"],
        }
        r = await c.put(url, json=body, headers=h)
        assert r.json().get("name") == "Renamed", r.text  # the secret kept
        r = await c.put(url, json={**body, "issuer": "https://other.example.org"}, headers=h)
        assert r.status_code == 400 and "secret again" in r.text
        r = await c.put(url, json={**body, "kind": "google"}, headers=h)
        assert r.status_code == 400
        assert (
            await c.put("/api/settings/sign-in/providers/99", json=body, headers=h)
        ).status_code == 404
        # password sign-in off: the break-glass account and the named ones still may
        r = await c.put(
            "/api/settings/sign-in",
            json={"password_signin": "off", "password_users": ["viewer"]},
            headers=h,
        )
        assert r.json()["password_users"] == ["viewer"]
        assert r.json()["password_signin"] == "off"  # noqa: S105
        r = await c.put("/api/settings/sign-in", json={"password_users": ["nobody"]}, headers=h)
        assert r.status_code == 400
    store.add_user("carol", "carolpw", "viewer")
    async with client(app) as c:
        await login(c, "admin", "adminpw")  # break-glass
        await login(c, "viewer", "viewerpw")  # named
        r = await c.post("/api/auth/login", json={"username": "carol", "password": "carolpw"})
        # the same answer as a wrong password (D98 review)
        assert r.status_code == 401 and r.json()["detail"] == "invalid username or password"
    # a provider's user: no password, no app two-factor, never break-glass, not required
    pid = p["id"]
    u = store.add_oidc_user(pid, ISSUER, "s1", "d@example.org", "d@example.org")
    assert u.provider == "Renamed"
    r = None
    async with client(app) as c:
        r = await c.post("/api/auth/login", json={"username": "d@example.org", "password": "!oidc"})
        assert r.status_code == 401
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        r = await c.patch(
            "/api/users/d@example.org",
            json={"password": "x", "confirm_password": "adminpw"},
            headers=h,
        )
        assert r.status_code == 409 and "signs in through Renamed" in r.text
        store.set_role("d@example.org", "admin")
        await c.put("/api/settings/sign-in", json={"require_2fa": "all"}, headers=h)
        users = {x["username"]: x for x in (await c.get("/api/users")).json()}
        assert users["d@example.org"]["provider"] == "Renamed"
        assert "d@example.org" not in (await c.get("/api/settings/sign-in")).json()["without_2fa"]
        assert (
            await c.delete(f"/api/settings/sign-in/providers/{pid}", headers=h)
        ).status_code == 204
        assert (
            await c.delete(f"/api/settings/sign-in/providers/{pid}", headers=h)
        ).status_code == 404
    from mcui.auth.store import AuthError

    # the provider went, so its link did: the account has no password, so it can't break glass
    with pytest.raises(AuthError, match="with a password"):
        store.set_break_glass("d@example.org")
    s = store.create_session(store.get_user("d@example.org"), 60)
    assert s.needs_2fa is False


def test_signature_algorithms():
    """EC and EdDSA keys sign too; a key of the wrong type is refused."""
    from cryptography.hazmat.primitives.asymmetric import ed25519
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

    signed = b"head.body"
    eck = ec.generate_private_key(ec.SECP256R1())
    r_, s_ = decode_dss_signature(eck.sign(signed, ec.ECDSA(hashes.SHA256())))
    sig = r_.to_bytes(32, "big") + s_.to_bytes(32, "big")
    n = eck.public_key().public_numbers()
    jwk = {"kty": "EC", "x": b64(n.x.to_bytes(32, "big")), "y": b64(n.y.to_bytes(32, "big"))}
    oidc._verify_signature("ES256", jwk, signed, sig)
    with pytest.raises(oidc.SignInRefused):
        oidc._verify_signature("ES256", jwk, b"other", sig)
    with pytest.raises(oidc.SignInRefused):
        oidc._verify_signature("RS256", jwk, signed, sig)
    edk = ed25519.Ed25519PrivateKey.generate()
    from cryptography.hazmat.primitives import serialization

    raw = edk.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    oidc._verify_signature(
        "EdDSA", {"kty": "OKP", "crv": "Ed25519", "x": b64(raw)}, signed, edk.sign(signed)
    )
    with pytest.raises(oidc.SignInRefused, match="signed with"):
        oidc._verify_signature("HS256", jwk, signed, sig)
    rk = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pn = rk.public_key().public_numbers()
    rjwk = {"kty": "RSA", "n": b64(pn.n.to_bytes(256, "big")), "e": b64(pn.e.to_bytes(3, "big"))}
    pss = rk.sign(signed, padding.PSS(padding.MGF1(hashes.SHA256()), 32), hashes.SHA256())
    oidc._verify_signature("PS256", rjwk, signed, pss)


# --- review fixes (D98) -----------------------------------------------------------------


@respx.mock
async def test_mix_up_issuers_and_names(app, services):  # noqa: F811
    """A code back at another provider's address is refused; a provider pointed at
    another issuer finds none of the old accounts; unverified names aren't used; names
    are made addressable; RFC 9207's iss is checked."""
    store = services.store
    fake = FakeProvider()
    fake.mount()
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        p = await add_provider(c, h, anyone=True, domains=[])
        other = await add_provider(c, h, name="Other", anyone=True, domains=[], slug="otherslug1")
    async with client(app) as c:
        r = await c.get(f"/api/auth/oidc/{p['id']}/start")
        q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
        cookie = r.headers["set-cookie"].lower()
        assert "httponly" in cookie and "path=/api/auth/oidc" in cookie
        r = await c.get(
            f"/api/auth/oidc/callback/{other['slug']}", params={"state": q["state"], "code": "c"}
        )
        assert r.headers["location"] == "/?sign_in=refused"
    async with client(app) as c:
        fake.claims = {"sub": "a/b\nc", "email": "x@evil.example"}  # not verified
        await sign_in(c, fake, p["id"])
        name = (await c.get("/api/auth/me")).json()["user"]["username"]
        assert name.startswith("example-sso-") and "/" not in name
        store.set_role(name, "admin")
    # an iss in the answer that isn't the provider's
    async with client(app) as c:
        r = await c.get(f"/api/auth/oidc/{p['id']}/start")
        q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
        r = await c.get(
            urlsplit(q["redirect_uri"]).path,
            params={"state": q["state"], "code": "c", "iss": "https://evil.example"},
        )
        assert r.headers["location"] == "/?sign_in=refused"
    # the same provider, another issuer (with a trailing slash, as Auth0's): a new account
    second = FakeProvider(
        issuer="https://other-idp.example/", discovery_at="https://other-idp.example"
    )
    second.mount()
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        body = {
            "name": "Example SSO",
            "kind": "generic",
            "issuer": "https://other-idp.example/",
            "client_id": "mcui",
            "client_secret": "new",
            "anyone": True,
        }
        r = await c.put(f"/api/settings/sign-in/providers/{p['id']}", json=body, headers=h)
        assert r.status_code == 200, r.text
    async with client(app) as c:
        second.claims = {"sub": "a/b\nc"}
        r = await sign_in(c, second, p["id"])
        assert r.headers["location"] == "/"
        me = (await c.get("/api/auth/me")).json()["user"]
        assert me["username"] != name and me["role"] == "project"  # not the old admin


@respx.mock
async def test_limits_and_session_ends(app, services):  # noqa: F811
    from mcui.auth import store as store_mod

    store = services.store
    fake = FakeProvider()
    fake.mount()
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        p = await add_provider(c, h)
    # sign-ins under way: capped per address
    async with client(app) as c:
        for _ in range(store_mod.PENDING_PER_ADDRESS):
            r = await c.get(f"/api/auth/oidc/{p['id']}/start")
            assert r.headers["location"].startswith(f"{ISSUER}/authorize")
        r = await c.get(f"/api/auth/oidc/{p['id']}/start")
        assert r.headers["location"] == "/?sign_in=busy"
    store.db.execute("DELETE FROM oidc_pending")
    # a provider's people are signed out when it's switched off, changed or removed
    async with client(app) as c:
        fake.claims = {"sub": "u9", "email": "z@example.org", "email_verified": True}
        await sign_in(c, fake, p["id"])
        assert (await c.get("/api/auth/me")).status_code == 200
        async with client(app) as a:
            h = {CSRF_HEADER: await login(a, "admin", "adminpw")}
            body = {
                "name": "Example SSO",
                "kind": "generic",
                "issuer": ISSUER,
                "client_id": "mcui",
                "domains": ["example.org"],
                "enabled": False,
            }
            r = await a.put(f"/api/settings/sign-in/providers/{p['id']}", json=body, headers=h)
            assert r.status_code == 200
        assert (await c.get("/api/auth/me")).status_code == 401
    # a provider's admin can't pass a password check, so is told how instead
    user = store.add_oidc_user(p["id"], ISSUER, "adm", "adm@example.org", "adm@example.org")
    store.set_role(user.username, "admin")
    s = store.create_session(store.get_user(user.username), 600)
    async with client(app) as c:
        c.cookies.set("mcui_session", s.token)
        h = {CSRF_HEADER: s.csrf}
        r = await c.post("/api/users/viewer/2fa/reset", json={}, headers=h)
        assert r.status_code == 409 and "local account" in r.text
        r = await c.post("/api/auth/2fa/keys/options", json={}, headers=h)
        assert r.status_code == 409
    # no password through the host either; and no hash work told apart by time
    from mcui.auth.store import AuthError

    with pytest.raises(AuthError, match="no password here"):
        store.set_password(user.username, "pw")
    _, stored = store.login_lookup(user.username)
    assert stored.startswith("$argon2")


def test_malformed_provider_answers_refuse():
    d = oidc.Discovery(ISSUER, "", "", "", 0)
    p = oidc.Provider(0, "x", "generic", "mcui", "s", issuer=ISSUER, anyone=True)
    for jwk in ({"kty": "RSA", "n": 5, "e": "AQAB"}, {"kty": "EC", "x": None, "y": "a"}):
        with pytest.raises(oidc.SignInRefused):
            oidc._verify_signature(
                "RS256" if jwk["kty"] == "RSA" else "ES256", jwk, b"x", b"y" * 64
            )
    e = oidc.Provider(0, "e", "entra", "c", "s", tenant=GUID)
    ed = oidc.Discovery(f"https://login.microsoftonline.com/{GUID}/v2.0", "", "", "", 0)
    with pytest.raises(oidc.SignInRefused, match="object ID"):
        oidc.allowed(e, ed, {"tid": GUID, "sub": "x"})
    del d, p


@respx.mock
async def test_odd_token_values(app, services):  # noqa: F811
    fake = FakeProvider()
    fake.mount()
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        p = await add_provider(c, h)
    for over in ({"exp": "9999999999"}, {"exp": float("inf")}, {"nonce": "ü"}):
        async with client(app) as c:
            r = await c.get(f"/api/auth/oidc/{p['id']}/start")
            q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
            claims = {
                "iss": ISSUER,
                "aud": "mcui",
                "exp": time.time() + 300,
                "iat": time.time(),
                "nonce": q["nonce"],
                "sub": "u",
                "email": "a@example.org",
                "email_verified": True,
                **over,
            }
            body = json.dumps(claims, allow_nan=True)
            head = b64(json.dumps({"alg": "RS256", "kid": "k1"}).encode())
            signed = f"{head}.{b64(body.encode())}"
            sig = fake.key.sign(signed.encode(), padding.PKCS1v15(), hashes.SHA256())
            fake.token_reply = httpx.Response(200, json={"id_token": f"{signed}.{b64(sig)}"})
            r = await c.get(
                urlsplit(q["redirect_uri"]).path, params={"state": q["state"], "code": "c"}
            )
            assert r.headers["location"] == "/?sign_in=refused", over
    # the JWKS isn't a list
    oidc._jwks.clear()
    respx.get(f"{ISSUER}/jwks").mock(return_value=httpx.Response(200, json={"keys": 5}))
    fake.token_reply = None
    async with client(app) as c:
        fake.claims = {"sub": "u", "email": "a@example.org", "email_verified": True}
        r = await sign_in(c, fake, p["id"])
        assert r.headers["location"] == "/?sign_in=refused"


def test_redirect_warnings():
    from mcui.api.oidc import redirect_warning

    assert redirect_warning("https://mcui.example.org/api/auth/oidc/callback/") is None
    assert redirect_warning("http://localhost:8000/x") is None
    assert "https" in redirect_warning("http://mcui.example.org/x")
    assert "IP address" in redirect_warning("https://192.0.2.10:8443/x")
    assert "public domain" in redirect_warning("https://mcui.lan/x")
    assert "public domain" in redirect_warning("https://mcui/x")


async def test_setup_says_only_whether_its_a_first_run(app, services):  # noqa: F811
    """The sign-in page's first-run hint (D115): a boolean, no sign-in, true until there's
    an account."""
    store = services.store
    async with client(app) as c:
        assert (await c.get("/api/auth/setup")).json() == {"first_run": False}  # admin exists
        store.db.execute("DELETE FROM users")  # a fresh install (the break-glass one included)
        assert not store.has_users()
        assert (await c.get("/api/auth/setup")).json() == {"first_run": True}
        store.add_user("first", "pw", "admin")
        assert (await c.get("/api/auth/setup")).json() == {"first_run": False}
