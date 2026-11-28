"""Security keys and passkeys as a second factor (WebAuthn, D99 step 2), against a
software key: a P-256 key pair that answers challenges as a real authenticator does, so
py_webauthn checks real signatures."""

import base64
import hashlib
import json
import os
import struct

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from mcui.api.deps import CSRF_HEADER
from mcui.auth import keys
from tests.test_api import app, client, login, services  # noqa: F401
from tests.test_twofactor import Clock, code, two_factor_for

RP = keys.Relying("test", "http://test")


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class SoftKey:
    """A FIDO2 authenticator in software: ES256, attestation "none"."""

    def __init__(self, rp_id="test", origin="http://test"):
        self.private = ec.generate_private_key(ec.SECP256R1())
        self.id = os.urandom(32)
        self.count = 0
        self.rp_id, self.origin = rp_id, origin

    def _client_data(self, kind, challenge):
        return json.dumps(
            {"type": kind, "challenge": challenge, "origin": self.origin, "crossOrigin": False}
        ).encode()

    def create(self, options):
        nums = self.private.public_key().public_numbers()
        cose = {1: 2, 3: -7, -1: 1, -2: nums.x.to_bytes(32, "big"), -3: nums.y.to_bytes(32, "big")}
        attested = bytes(16) + struct.pack(">H", len(self.id)) + self.id + cbor2.dumps(cose)
        auth_data = hashlib.sha256(self.rp_id.encode()).digest() + bytes([0x41])
        auth_data += struct.pack(">I", self.count) + attested
        client = self._client_data("webauthn.create", options["challenge"])
        att = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth_data})
        return {
            "id": b64(self.id),
            "rawId": b64(self.id),
            "type": "public-key",
            "response": {"clientDataJSON": b64(client), "attestationObject": b64(att)},
            "clientExtensionResults": {},
        }

    def get(self, options, count_up=True):
        if count_up:
            self.count += 1
        auth_data = hashlib.sha256(self.rp_id.encode()).digest() + bytes([0x01])
        auth_data += struct.pack(">I", self.count)
        client = self._client_data("webauthn.get", options["challenge"])
        signature = self.private.sign(
            auth_data + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256())
        )
        return {
            "id": b64(self.id),
            "rawId": b64(self.id),
            "type": "public-key",
            "response": {
                "clientDataJSON": b64(client),
                "authenticatorData": b64(auth_data),
                "signature": b64(signature),
            },
            "clientExtensionResults": {},
        }


# --- the wrapper ------------------------------------------------------------------------


def test_relying_party():
    assert keys.relying("https://mcui.example.org", "http://10.0.0.1:8000/") == keys.Relying(
        "mcui.example.org", "https://mcui.example.org"
    )
    assert keys.relying(None, "https://192.0.2.10:8443/") == keys.Relying(
        "192.0.2.10", "https://192.0.2.10:8443"
    )


def test_register_and_authenticate():
    key = SoftKey()
    options, challenge = keys.registration(RP, 7, "alice", [])
    assert options["rp"] == {"id": "test", "name": "microcloud-ui"}
    assert options["authenticatorSelection"]["residentKey"] == "discouraged"
    assert unb64(options["challenge"]) == challenge
    cred_id, public_key, count = keys.verify_registration(RP, key.create(options), challenge)
    assert cred_id == b64(key.id) and count == 0
    stored = [{"id": 1, "credential_id": cred_id, "public_key": public_key, "sign_count": 0}]
    # the same key can't be added twice
    again, _ = keys.registration(RP, 7, "alice", stored)
    assert again["excludeCredentials"][0]["id"] == cred_id
    options, challenge = keys.authentication(RP, stored)
    assert options["allowCredentials"][0]["id"] == cred_id
    assert keys.verify_authentication(RP, key.get(options), challenge, stored) == (1, 1)

    # the same key, refused for the right reason each time (D99 review): the library's
    # words go to the log, the user gets a plain message
    def refused(answer, why, chal=challenge):
        with pytest.raises(keys.KeyRefused, match="didn't check out$"):
            keys.verify_authentication(RP, answer, chal, stored)

    import logging

    log = logging.getLogger("mcui.auth.keys")
    seen: list[str] = []
    handler = logging.Handler()
    handler.emit = lambda record: seen.append(record.getMessage())  # type: ignore[method-assign]
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    refused(key.get(options), "challenge", chal=b"other")
    key.origin = "https://evil.example"
    refused(key.get(options), "origin")
    key.origin, key.rp_id = "http://test", "evil.example"
    refused(key.get(options), "RP ID")
    key.rp_id = "test"
    bad = key.get(options)
    sig = bytearray(unb64(bad["response"]["signature"]))
    sig[-1] ^= 1
    bad["response"]["signature"] = b64(bytes(sig))
    refused(bad, "signature")
    stored[0]["sign_count"] = 50
    refused(key.get(options, count_up=False), "sign count")  # a cloned key's old count
    log.removeHandler(handler)
    reasons = " | ".join(seen)
    for why in ("challenge", "origin", "RP ID", "signature", "sign count"):
        assert why.lower() in reasons.lower(), why
    with pytest.raises(keys.KeyRefused, match="isn't one of this account's"):
        keys.verify_authentication(RP, SoftKey().get(options), challenge, stored)
    with pytest.raises(keys.KeyRefused, match="didn't check out$"):
        keys.verify_registration(RP, {"id": "x"}, challenge)
    assert keys.unusable(keys.Relying("192.0.2.10", "https://192.0.2.10:8443"))
    assert keys.unusable(keys.Relying("[2001:db8::1]", "https://[2001:db8::1]"))
    assert keys.unusable(RP) is None


# --- through the API --------------------------------------------------------------------


@pytest.fixture
def clocked(services):  # noqa: F811
    services.store.clock = Clock()
    return services


async def proof(c, h, key):
    """A key's answer to a "confirm" challenge: a second factor for an action."""
    options = (await c.post("/api/auth/2fa/keys/assert", headers=h)).json()
    return key.get(options)


async def add(c, h, new, name="YubiKey 5", password=None, **factor):
    body = {"password": password, **factor}
    r = await c.post("/api/auth/2fa/keys/options", json=body, headers=h)
    assert r.status_code == 200, r.text
    r = await c.post(
        "/api/auth/2fa/keys", json={"credential": new.create(r.json()), "name": name}, headers=h
    )
    return r


async def test_adding_keys_and_signing_in_with_one(app, clocked):  # noqa: F811
    store = clocked.store
    key = SoftKey()
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        # without an earlier challenge: refused
        r = await c.post(
            "/api/auth/2fa/keys",
            json={"credential": key.create({"challenge": "x"}), "name": "k"},
            headers=h,
        )
        assert r.status_code == 409
        r = await add(c, h, key)
        assert len(r.json()["recovery_codes"]) == 10  # the first second factor
        status = (await c.get("/api/auth/2fa")).json()
        assert status["enabled"] and status["keys"][0]["name"] == "YubiKey 5"
        assert not status["totp"]
        # a second key needs the password (two-factor is on): a session alone can't
        r = await c.post("/api/auth/2fa/keys/options", json={}, headers=h)
        assert r.status_code == 403
        # nor a password alone: a current second factor too (D99 review)
        r = await c.post("/api/auth/2fa/keys/options", json={"password": "viewerpw"}, headers=h)
        assert r.status_code == 403 and "code or your security key" in r.text
        r = await add(
            c,
            h,
            SoftKey(),
            "phone",
            password="viewerpw",  # noqa: S106
            key=await proof(c, h, key),
        )
        assert r.json()["recovery_codes"] is None
        # the same key again: refused
        r = await add(
            c,
            h,
            key,
            "again",
            password="viewerpw",  # noqa: S106
            key=await proof(c, h, key),
        )
        assert r.status_code == 400 and r.json()["detail"] == "that key is set up already"
    async with client(app) as c:
        r = await c.post("/api/auth/login", json={"username": "viewer", "password": "viewerpw"})
        assert r.json()["methods"] == ["key", "recovery"]
        ticket = r.json()["ticket"]
        options = (await c.post("/api/auth/login/key", json={"ticket": ticket})).json()
        assert len(options["allowCredentials"]) == 2
        # an answer to another challenge isn't accepted
        stale = key.get({"challenge": b64(b"x" * 32)})
        r = await c.post("/api/auth/login/second", json={"ticket": ticket, "key": stale})
        assert r.status_code == 401
        options = (await c.post("/api/auth/login/key", json={"ticket": ticket})).json()
        r = await c.post("/api/auth/login/second", json={"ticket": ticket, "key": key.get(options)})
        assert r.status_code == 200 and r.json()["user"]["two_factor"]
        assert (await c.post("/api/auth/login/key", json={"ticket": ticket})).status_code == 401
    entries = store.audit_entries()
    assert (
        next(e for e in entries if e["action"] == "auth.login" and e["ok"])["detail"][
            "second_factor"
        ]
        == "key"
    )
    assert store.keys(store.get_user("viewer"))[0]["sign_count"] == 4  # each use counted


async def test_keys_confirm_actions_and_come_off(app, clocked):  # noqa: F811
    store = clocked.store
    key = SoftKey()
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        await add(c, h, key)
        # new recovery codes with the key instead of a code
        options = (await c.post("/api/auth/2fa/keys/assert", headers=h)).json()
        r = await c.post("/api/auth/2fa/recovery-codes", json={"key": key.get(options)}, headers=h)
        assert len(r.json()["recovery_codes"]) == 10
        r = await c.post("/api/auth/2fa/recovery-codes", json={}, headers=h)
        assert r.status_code == 403
        # an admin's confirmation with the key
        two_factor_for(store, "viewer")
        options = (await c.post("/api/auth/2fa/keys/assert", headers=h)).json()
        step = {"confirm_password": "adminpw", "confirm_key": key.get(options)}
        r = await c.post("/api/users/viewer/2fa/reset", json=step, headers=h)
        assert r.status_code == 204
        # a replayed answer: the challenge is gone
        r = await c.post("/api/users/viewer/2fa/reset", json=step, headers=h)
        assert r.status_code == 400 and "didn't check out" in r.text
        # removing a key needs the password; the last one while required doesn't come off
        kid = (await c.get("/api/auth/2fa")).json()["keys"][0]["id"]
        wrong = {"password": "x", "key": await proof(c, h, key)}
        r = await c.post(f"/api/auth/2fa/keys/{kid}/remove", json=wrong, headers=h)
        assert r.status_code == 403
        # the password alone isn't enough: removing the last key turns two-factor off
        r = await c.post(
            f"/api/auth/2fa/keys/{kid}/remove", json={"password": "adminpw"}, headers=h
        )
        assert r.status_code == 403 and "code or your security key" in r.text
        store.set_setting("auth.require_2fa", "admins")
        r = await c.post(
            f"/api/auth/2fa/keys/{kid}/remove", json={"password": "adminpw"}, headers=h
        )
        assert r.status_code == 409 and "required" in r.text
        store.set_setting("auth.require_2fa", None)
        r = await c.post("/api/auth/2fa/keys/99/remove", json={"password": "adminpw"}, headers=h)
        assert r.status_code == 404
        r = await c.post(
            f"/api/auth/2fa/keys/{kid}/remove",
            json={"password": "adminpw", "key": await proof(c, h, key)},
            headers=h,
        )
        assert r.status_code == 204
        actions = [e["action"] for e in store.audit_entries(limit=2)]
        assert actions == ["user.2fa_off", "user.key_remove"]
        status = (await c.get("/api/auth/2fa")).json()
        assert not status["enabled"] and status["recovery_left"] == 0  # the codes went too
        assert (await c.post("/api/auth/2fa/keys/assert", headers=h)).status_code == 409


async def test_an_app_and_a_key_together(app, clocked):  # noqa: F811
    store = clocked.store
    secret, codes = two_factor_for(store, "admin")
    key = SoftKey()
    async with client(app) as c:
        r = await c.post("/api/auth/login", json={"username": "admin", "password": "adminpw"})
        store.clock.t += 30
        r = await c.post(
            "/api/auth/login/second",
            json={"ticket": r.json()["ticket"], "code": code(secret, store.clock.t)},
        )
        h = {CSRF_HEADER: r.json()["csrf"]}
        store.clock.t += 30
        await add(c, h, key, password="adminpw", code=code(secret, store.clock.t))  # noqa: S106
        r = await c.post("/api/auth/login", json={"username": "admin", "password": "adminpw"})
        assert r.json()["methods"] == ["totp", "key", "recovery"]
        # no key set up for an account: no key challenge
        two_factor_for(store, "viewer")
        r = await c.post("/api/auth/login", json={"username": "viewer", "password": "viewerpw"})
        assert (
            await c.post("/api/auth/login/key", json={"ticket": r.json()["ticket"]})
        ).status_code == 409
        # a key's answer that's too big
        huge = {"id": "x", "pad": "y" * 70_000}
        r = await c.post("/api/auth/2fa/recovery-codes", json={"key": huge}, headers=h)
        assert r.status_code == 413
    # an admin reset takes the keys too
    store.remove_two_factor(store.get_user("admin"))
    assert store.keys(store.get_user("admin")) == []
    del codes


def test_key_limit(clocked):
    store = clocked.store
    user = store.get_user("viewer")
    for i in range(keys.MAX_KEYS):
        store.add_key(user, f"k{i}", b"pk", 0, "k")
    assert len(store.keys(user)) == keys.MAX_KEYS
    assert store.take_challenge(user, "none") is None
    store.set_challenge(user, "x", b"c")
    store.clock.t += 301
    assert store.take_challenge(user, "x") is None  # expired


def client_at(app, base):  # noqa: F811
    import httpx

    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=base)


async def test_keys_need_a_name_and_stay_with_theirs(app, clocked):  # noqa: F811
    """Not at an IP address (browsers refuse); a key made under one name isn't offered or
    accepted under another (D99 review)."""
    store = clocked.store
    key = SoftKey()
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        await add(c, h, key)
    async with client_at(app, "https://192.0.2.10:8443") as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        r = await c.post("/api/auth/2fa/keys/options", json={}, headers=h)
        assert r.status_code == 409 and "not an IP address" in r.text
    async with client_at(app, "http://other") as c:
        r = await c.post("/api/auth/login", json={"username": "viewer", "password": "viewerpw"})
        r = await c.post("/api/auth/login/key", json={"ticket": r.json()["ticket"]})
        assert r.status_code == 409  # its key was made under "test"
    assert store.keys(store.get_user("viewer"))[0]["rp_id"] == "test"


async def test_removing_just_the_app(app, clocked):  # noqa: F811
    store = clocked.store
    secret, _ = two_factor_for(store, "admin")
    key = SoftKey()
    async with client(app) as c:
        h = {CSRF_HEADER: await login_2fa(c, store, secret)}
        store.clock.t += 30
        await add(c, h, key, password="adminpw", code=code(secret, store.clock.t))  # noqa: S106
        store.set_setting("auth.require_2fa", "admins")
        r = await c.post(
            "/api/auth/2fa/totp/remove", json={"key": await proof(c, h, key)}, headers=h
        )
        assert r.status_code == 204  # the key stays, so it may go
        assert not store.has_totp(store.get_user("admin")) and store.get_user("admin").two_factor
        r = await c.post("/api/auth/2fa/totp/remove", json={}, headers=h)
        assert r.status_code == 409
    store.set_setting("auth.require_2fa", None)


async def login_2fa(c, store, secret):
    r = await c.post("/api/auth/login", json={"username": "admin", "password": "adminpw"})
    store.clock.t += 30
    r = await c.post(
        "/api/auth/login/second",
        json={"ticket": r.json()["ticket"], "code": code(secret, store.clock.t)},
    )
    return r.json()["csrf"]


def test_challenges_tidy_up_and_newer_databases_are_refused(tmp_path, clocked):
    store = clocked.store
    user = store.get_user("viewer")
    store.set_challenge(user, "a", b"1")
    store.clock.t += 301
    store.set_challenge(user, "b", b"2")
    assert store.db.execute("SELECT COUNT(*) FROM webauthn_challenges").fetchone()[0] == 1
    from tests.conftest import fast_store

    path = tmp_path / "mcui.db"
    fast_store(path).close()
    import sqlite3

    db = sqlite3.connect(path)
    db.execute("PRAGMA user_version = 99")
    db.close()
    with pytest.raises(RuntimeError, match="from a newer microcloud-ui"):
        fast_store(path)


def test_public_url_default_port():
    from mcui.config import ServerSettings

    assert ServerSettings(public_url="https://mcui.example.org:443").public_url == (
        "https://mcui.example.org"
    )
    assert ServerSettings(public_url="http://x.example:80/").public_url == "http://x.example"
    assert ServerSettings(public_url="https://x.example:8443").public_url == (
        "https://x.example:8443"
    )
