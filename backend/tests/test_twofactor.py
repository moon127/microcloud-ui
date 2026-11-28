"""The break-glass account and two-factor sign-in for local accounts (D99)."""

import sqlite3

import pytest

from mcui.alerts.rules import Context, break_glass
from mcui.api.deps import CSRF_HEADER
from mcui.auth import twofactor
from mcui.auth.store import SCHEMA_VERSION, TICKET_ATTEMPTS, AuthError
from tests.conftest import fast_store
from tests.test_api import app, client, login, services  # noqa: F401

# RFC 6238 appendix B, SHA-1: the key "12345678901234567890"
RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # noqa: S105


class Clock:
    t = 1_800_000_000.0

    def __call__(self):
        return self.t


def code(secret, t):
    return twofactor.code_at(secret, int(t // twofactor.STEP))


# --- the codes --------------------------------------------------------------------------


def test_rfc_6238_vectors():
    # the RFC's 8-digit values, of which apps show the last six
    for t, eight in [(59, "94287082"), (1111111109, "07081804"), (2000000000, "69279037")]:
        assert twofactor.code_at(RFC_SECRET, t // 30) == eight[-6:]


def test_check_window_and_replay():
    now = 1_000_000.0
    step = int(now // 30)
    assert twofactor.check(RFC_SECRET, code(RFC_SECRET, now), now, None) == step
    # a step either side is fine (clocks drift); two away isn't
    assert twofactor.check(RFC_SECRET, code(RFC_SECRET, now - 30), now, None) == step - 1
    assert twofactor.check(RFC_SECRET, code(RFC_SECRET, now + 30), now, None) == step + 1
    assert twofactor.check(RFC_SECRET, code(RFC_SECRET, now - 60), now, None) is None
    # each step once: a code seen over a shoulder can't be used again
    assert twofactor.check(RFC_SECRET, code(RFC_SECRET, now), now, step) is None
    assert twofactor.check(RFC_SECRET, " 12 34 56", now, None) is None
    for bad in ["", "12345", "1234567", "abcdef"]:
        assert twofactor.check(RFC_SECRET, bad, now, None) is None
    spaced = code(RFC_SECRET, now)
    assert twofactor.check(RFC_SECRET, f"{spaced[:3]} {spaced[3:]}", now, None) == step


def test_secrets_uris_and_recovery_codes():
    s = twofactor.new_secret()
    assert len(s) == 32 and s.isalnum() and s.upper() == s
    uri = twofactor.uri(s, "alice", "microcloud-ui (mcui.example.org)")
    assert uri.startswith("otpauth://totp/microcloud-ui%20%28mcui.example.org%29%3Aalice?")
    assert f"secret={s}" in uri and "issuer=microcloud-ui" in uri
    codes = twofactor.new_recovery_codes()
    assert len(codes) == 10 and len(set(codes)) == 10
    assert all(len(c) == 14 and c.count("-") == 2 for c in codes)
    assert twofactor.normalise_recovery(codes[0].upper().replace("-", " ")) == codes[0].replace(
        "-", ""
    )
    assert twofactor.looks_like_recovery(codes[0]) and not twofactor.looks_like_recovery("123456")
    assert twofactor.hash_recovery(codes[0], "a") != twofactor.hash_recovery(codes[0], "b")


# --- the store --------------------------------------------------------------------------


def test_break_glass_account():
    store = fast_store()
    viewer = store.add_user("v", "pw", "viewer")
    first = store.add_user("first", "pw", "admin")
    second = store.add_user("second", "pw", "admin")
    assert not viewer.break_glass and first.break_glass and not second.break_glass
    assert store.break_glass() == "first"
    with pytest.raises(AuthError, match="stays a cluster admin"):
        store.set_role("first", "viewer")
    with pytest.raises(AuthError, match="make another admin the break-glass account first"):
        store.delete_user("first")
    with pytest.raises(AuthError, match="must be a cluster admin"):
        store.set_break_glass("v")
    with pytest.raises(AuthError, match="no such user"):
        store.set_break_glass("nobody")
    store.set_break_glass("second")
    assert store.break_glass() == "second" and not store.get_user("first").break_glass
    store.delete_user("first")


def test_migration_marks_the_oldest_admin(tmp_path):
    path = tmp_path / "mcui.db"
    old = sqlite3.connect(path)
    old.executescript(
        """
        CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('admin', 'viewer', 'project')),
            created_at REAL NOT NULL);
        CREATE TABLE grants (user_id INTEGER NOT NULL, project TEXT NOT NULL,
            role TEXT NOT NULL, host_devices INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (user_id, project));
        CREATE TABLE sessions (token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL,
            csrf TEXT NOT NULL, created_at REAL NOT NULL, expires_at REAL NOT NULL);
        INSERT INTO users VALUES (1, 'pat', 'x', 'project', 0);
        INSERT INTO users VALUES (2, 'ops', 'x', 'admin', 0);
        INSERT INTO users VALUES (3, 'later', 'x', 'admin', 0);
        INSERT INTO sessions VALUES ('h', 2, 'c', 0, 9e12);
        PRAGMA user_version = 2;
        """
    )
    old.close()
    store = fast_store(path)
    assert store.break_glass() == "ops"
    assert store.db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    store.close()
    assert fast_store(path).break_glass() == "ops"  # opening again changes nothing


def test_setting_up_and_using_two_factor():
    clock = Clock()
    store = fast_store(clock=clock)
    alice = store.add_user("alice", "pw", "admin")
    with pytest.raises(AuthError, match="start setting up"):
        store.confirm_totp(alice, "123456")
    secret = store.begin_totp(alice)
    assert not store.get_user("alice").two_factor  # not until confirmed
    assert store.confirm_totp(alice, "000000") is None
    codes = store.confirm_totp(alice, code(secret, clock.t))
    alice = store.get_user("alice")
    assert alice.two_factor and len(codes) == 10 and store.recovery_left(alice) == 10
    # the code that confirmed it can't sign in; the next one can, once
    assert store.check_second_factor(alice, code(secret, clock.t)) is None
    clock.t += 30
    assert store.check_second_factor(alice, code(secret, clock.t)) == "totp"
    assert store.check_second_factor(alice, code(secret, clock.t)) is None
    # a recovery code, once, however it's typed
    assert store.check_second_factor(alice, codes[0].upper().replace("-", " ")) == "recovery"
    assert store.check_second_factor(alice, codes[0]) is None
    assert store.check_second_factor(alice, "abcd-efgh-jkmn") is None
    assert store.recovery_left(alice) == 9
    # new codes replace the old
    fresh = store.new_recovery_codes(alice)
    assert store.check_second_factor(alice, codes[1]) is None
    assert store.check_second_factor(alice, fresh[0]) == "recovery"
    # a new app replaces the old one once confirmed
    other = store.begin_totp(alice)
    clock.t += 30
    assert store.check_second_factor(alice, code(secret, clock.t)) == "totp"  # still the old
    clock.t += 30
    store.confirm_totp(alice, code(other, clock.t))
    clock.t += 30
    assert store.check_second_factor(alice, code(secret, clock.t)) is None
    assert store.check_second_factor(alice, code(other, clock.t)) == "totp"
    assert store.remove_two_factor(alice) and not store.get_user("alice").two_factor
    assert not store.remove_two_factor(alice)
    assert store.check_second_factor(alice, code(other, clock.t + 30)) is None


def test_tickets_and_sessions():
    clock = Clock()
    store = fast_store(clock=clock)
    alice = store.add_user("alice", "pw", "admin")
    ticket = store.new_ticket(alice)
    for _ in range(TICKET_ATTEMPTS):
        assert store.ticket_user(ticket).username == "alice"
    assert store.ticket_user(ticket) is None  # attempts used up
    ticket = store.new_ticket(alice)
    clock.t += 301
    assert store.ticket_user(ticket) is None  # expired
    ticket = store.new_ticket(alice)
    store.end_ticket(ticket)
    assert store.ticket_user(ticket) is None
    # a session waiting for two-factor counts only where asked
    partial = store.create_session(alice, 3600, needs_2fa=True)
    assert store.get_session(partial.token) is None
    assert store.get_session(partial.token, partial=True).needs_2fa
    full = store.create_session(alice, 3600)
    assert store.end_sessions(alice, keep=full.token) == 1
    assert store.get_session(full.token) is not None
    assert store.end_sessions(alice) == 1


# --- signing in -------------------------------------------------------------------------


def two_factor_for(store, username):
    user = store.get_user(username)
    secret = store.begin_totp(user)
    codes = store.confirm_totp(user, code(secret, store.clock()))
    return secret, codes


@pytest.fixture
def clocked(services):  # noqa: F811
    services.store.clock = Clock()
    return services


async def test_sign_in_with_a_second_factor(app, clocked):  # noqa: F811
    store = clocked.store
    secret, codes = two_factor_for(store, "admin")
    async with client(app) as c:
        r = await c.post("/api/auth/login", json={"username": "admin", "password": "adminpw"})
        assert r.json()["methods"] == ["totp", "recovery"] and "set-cookie" not in r.headers
        ticket = r.json()["ticket"]
        assert (await c.get("/api/auth/me")).status_code == 401  # not signed in yet
        r = await c.post("/api/auth/login/second", json={"ticket": ticket, "code": "000000"})
        assert r.status_code == 401 and r.json()["detail"] == "wrong code"
        r = await c.post("/api/auth/login/second", json={"ticket": "x" * 40, "code": "000000"})
        assert r.status_code == 401 and "expired" in r.text
        store.clock.t += 30
        right = code(secret, store.clock.t)
        r = await c.post("/api/auth/login/second", json={"ticket": ticket, "code": right})
        assert r.status_code == 200 and r.json()["user"]["two_factor"] is True
        assert (await c.get("/api/auth/me")).status_code == 200
        # the ticket is spent
        r = await c.post("/api/auth/login/second", json={"ticket": ticket, "code": right})
        assert r.status_code == 401
        # a recovery code instead
        r = await c.post("/api/auth/login", json={"username": "admin", "password": "adminpw"})
        ticket = r.json()["ticket"]
        r = await c.post("/api/auth/login/second", json={"ticket": ticket, "code": codes[3]})
        assert r.status_code == 200
    logins = [e for e in store.audit_entries() if e["action"] == "auth.login" and e["ok"]]
    assert [e["detail"]["second_factor"] for e in logins] == ["recovery", "totp"]
    assert logins[0]["detail"]["break_glass"] is True


async def test_second_factor_attempts_are_throttled(app, clocked):  # noqa: F811
    """Wrong codes count as failed sign-ins: after five, even the password is refused."""
    two_factor_for(clocked.store, "admin")
    async with client(app) as c:
        statuses = []
        for _ in range(4):
            r = await c.post("/api/auth/login", json={"username": "admin", "password": "adminpw"})
            statuses.append(r.status_code)
            if r.status_code != 200:
                continue
            for _ in range(2):
                second = {"ticket": r.json()["ticket"], "code": "000000"}
                statuses.append((await c.post("/api/auth/login/second", json=second)).status_code)
        assert statuses[-1] == 429 and 401 in statuses


async def test_required_two_factor_must_be_set_up_first(app, clocked):  # noqa: F811
    store = clocked.store
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        r = await c.put("/api/settings/sign-in", json={"require_2fa": "admins"}, headers=h)
        assert r.json() == {
            "require_2fa": "admins",
            "break_glass": "admin",
            "without_2fa": ["admin", "viewer"],
            "password_signin": "on",
            "password_users": [],
        }
        # the viewer isn't required; the admin signs in to a session that can only set it up
        r = await c.post("/api/auth/login", json={"username": "admin", "password": "adminpw"})
        assert r.json()["needs_2fa"] is True
        h = {CSRF_HEADER: r.json()["csrf"]}
        assert (await c.get("/api/settings/sign-in")).status_code == 403
        assert (await c.get("/api/auth/2fa")).json() == {
            "enabled": False,
            "recovery_left": 0,
            "required": True,
            "totp": False,
            "keys": [],
        }
        r = await c.post("/api/auth/2fa/setup", headers=h)
        secret = r.json()["secret"]
        assert r.json()["uri"].startswith("otpauth://totp/microcloud-ui%3Aadmin?")
        r = await c.post("/api/auth/2fa/confirm", json={"code": "000000"}, headers=h)
        assert r.status_code == 400
        r = await c.post(
            "/api/auth/2fa/confirm", json={"code": code(secret, store.clock.t)}, headers=h
        )
        assert len(r.json()["recovery_codes"]) == 10
        assert (await c.get("/api/settings/sign-in")).status_code == 200  # the session's whole
        # required: replacing it is fine, removing it isn't
        r = await c.post("/api/auth/2fa/remove", json={"code": "123456"}, headers=h)
        assert r.status_code == 409 and "required" in r.text
        await c.put("/api/settings/sign-in", json={"require_2fa": "off"}, headers=h)
        assert store.get_setting("auth.require_2fa") is None
        # a viewer when everyone must
        await c.put("/api/settings/sign-in", json={"require_2fa": "all"}, headers=h)
        r = await c.post("/api/auth/login", json={"username": "viewer", "password": "viewerpw"})
        assert r.json()["needs_2fa"] is True
        # streams and the like don't take a half session either
        token = r.cookies.get("mcui_session") or c.cookies.get("mcui_session")
        assert store.get_session(token) is None


async def test_managing_your_own(app, clocked):  # noqa: F811
    store = clocked.store
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        r = await c.post("/api/auth/2fa/recovery-codes", json={"code": "1"}, headers=h)
        assert r.status_code == 409  # not on
        assert (
            await c.post("/api/auth/2fa/remove", json={"code": "1"}, headers=h)
        ).status_code == 409
        assert (
            await c.post("/api/auth/2fa/confirm", json={"code": "1"}, headers=h)
        ).status_code == 409
        secret = (await c.post("/api/auth/2fa/setup", headers=h)).json()["secret"]
        await c.post("/api/auth/2fa/confirm", json={"code": code(secret, store.clock.t)}, headers=h)
        assert (await c.get("/api/auth/2fa")).json()["recovery_left"] == 10
        store.clock.t += 30
        r = await c.post("/api/auth/2fa/recovery-codes", json={"code": "999999"}, headers=h)
        assert r.status_code == 400
        r = await c.post(
            "/api/auth/2fa/recovery-codes", json={"code": code(secret, store.clock.t)}, headers=h
        )
        assert len(r.json()["recovery_codes"]) == 10
        store.clock.t += 30
        r = await c.post(
            "/api/auth/2fa/remove", json={"code": code(secret, store.clock.t)}, headers=h
        )
        assert r.status_code == 204 and not store.get_user("viewer").two_factor
        # their own password: the current one first, then every session ends
        r = await c.post(
            "/api/auth/password", json={"current": "wrong", "password": "new"}, headers=h
        )
        assert r.status_code == 403
        r = await c.post(
            "/api/auth/password", json={"current": "viewerpw", "password": "new"}, headers=h
        )
        assert r.status_code == 204
        assert (await c.get("/api/auth/me")).status_code == 401
        await login(c, "viewer", "new")
    actions = [e["action"] for e in store.audit_entries(limit=6)]
    assert "user.2fa_off" in actions and "user.2fa_recovery" in actions


async def test_confirming_ends_password_only_sessions(app, clocked):  # noqa: F811
    store = clocked.store
    other = store.create_session(store.get_user("viewer"), 3600)
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        secret = (await c.post("/api/auth/2fa/setup", headers=h)).json()["secret"]
        await c.post("/api/auth/2fa/confirm", json={"code": code(secret, store.clock.t)}, headers=h)
        assert (await c.get("/api/auth/me")).status_code == 200  # this one carries on
    assert store.get_session(other.token) is None


async def test_admin_resets_and_password_changes_ask_again(app, clocked):  # noqa: F811
    store = clocked.store
    vsecret, _ = two_factor_for(store, "viewer")
    viewer_session = store.create_session(store.get_user("viewer"), 3600)
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        url = "/api/users/viewer/2fa/reset"
        assert (await c.post(url, json={}, headers=h)).status_code == 403
        r = await c.post(url, json={"confirm_password": "wrong"}, headers=h)
        assert r.status_code == 403 and "your password" in r.text
        assert (await c.post("/api/users/nobody/2fa/reset", json={}, headers=h)).status_code == 404
        r = await c.post(url, json={"confirm_password": "adminpw"}, headers=h)
        assert r.status_code == 204
        assert not store.get_user("viewer").two_factor
        assert store.get_session(viewer_session.token) is None  # signed out
        # an admin with two-factor gives a code too
        asecret, _ = two_factor_for(store, "admin")
        two_factor_for(store, "viewer")
        r = await c.post(url, json={"confirm_password": "adminpw"}, headers=h)
        assert r.status_code == 403 and "code is needed" in r.text
        r = await c.post(url, json={"confirm_password": "adminpw", "confirm_code": "1"}, headers=h)
        assert r.status_code == 400
        store.clock.t += 30
        step = {"confirm_password": "adminpw", "confirm_code": code(asecret, store.clock.t)}
        assert (await c.post(url, json=step, headers=h)).status_code == 204
        # their own reset keeps their session
        store.clock.t += 30
        step["confirm_code"] = code(asecret, store.clock.t)
        assert (await c.post("/api/users/admin/2fa/reset", json=step, headers=h)).status_code == 204
        assert (await c.get("/api/auth/me")).status_code == 200
        # the break-glass account stays, even with another admin
        store.add_user("other", "pw", "admin")
        r = await c.patch("/api/users/admin", json={"role": "viewer"}, headers=h)
        assert r.status_code == 409 and "break-glass" in r.text
        r = await c.delete("/api/users/admin", headers=h)
        assert r.status_code == 409 and "break-glass" in r.text
        users = {u["username"]: u for u in (await c.get("/api/users")).json()}
        assert users["admin"]["break_glass"] and not users["other"]["break_glass"]
    del vsecret
    assert store.audit_entries(limit=1)[0]["action"] != "user.delete"


async def test_break_glass_alert(app, clocked):  # noqa: F811
    store = clocked.store
    ctx = Context(clocked, {}, {}, store.clock.t)
    assert await break_glass(ctx) == []
    async with client(app) as c:
        await login(c, "viewer", "viewerpw")
        assert await break_glass(Context(clocked, {}, {}, store.clock.t)) == []
        await login(c, "admin", "adminpw")
    [alert] = await break_glass(Context(clocked, {}, {}, store.clock.t + 60))
    assert alert.title == "The break-glass account admin signed in"
    assert "UTC from 127.0.0.1" in alert.detail and alert.link == "/audit"
    assert await break_glass(Context(clocked, {}, {}, store.clock.t + 3601)) == []
    store.db.execute("UPDATE users SET break_glass = 0")
    assert await break_glass(Context(clocked, {}, {}, store.clock.t)) == []


# --- review fixes (D99) -----------------------------------------------------------------


def test_codes_from_other_scripts_and_uri_parts():
    # isdigit takes Arabic-Indic digits and superscripts; compare_digest doesn't
    assert twofactor.check(RFC_SECRET, "١٢٣٤٥٦", 1e6, None) is None
    assert twofactor.check(RFC_SECRET, "²²²²²²", 1e6, None) is None
    uri = twofactor.uri("S", "a:b c", "microcloud-ui (h:8443)")
    label = uri.split("?")[0].removeprefix("otpauth://totp/")
    assert label.count("%3A") == 1 and "issuer=microcloud-ui%20%28h%208443%29" in uri


def test_pending_key_survives_a_reload():
    store = fast_store()
    u = store.add_user("u", "pw", "viewer")
    assert store.begin_totp(u) == store.begin_totp(u)


def test_password_change_cancels_half_sign_ins():
    store = fast_store()
    u = store.add_user("u", "pw", "viewer")
    ticket = store.new_ticket(u)
    store.set_password("u", "new")
    assert store.ticket_user(ticket) is None
    ticket = store.new_ticket(u)
    store.remove_two_factor(u)
    assert store.ticket_user(ticket) is None


async def test_requirement_applies_to_open_sessions(app, clocked):  # noqa: F811
    """Turning it on downgrades the open sessions of users it now covers (not the admin
    changing it); turning it off makes them whole again; so does a promotion (D99 review)."""
    store = clocked.store
    viewer = store.create_session(store.get_user("viewer"), 3600)
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        await c.put("/api/settings/sign-in", json={"require_2fa": "all"}, headers=h)
        assert store.get_session(viewer.token) is None
        assert store.get_session(viewer.token, partial=True).needs_2fa
        assert (await c.get("/api/auth/me")).json()["needs_2fa"] is False  # the admin's own
        await c.put("/api/settings/sign-in", json={"require_2fa": "admins"}, headers=h)
        assert store.get_session(viewer.token) is not None  # no longer covered
        # promoted to cluster admin while admins must: downgraded
        r = await c.patch("/api/users/viewer", json={"role": "admin"}, headers=h)
        assert r.status_code == 200
        assert store.get_session(viewer.token) is None
        # someone with two-factor isn't touched
        two_factor_for(store, "viewer")
        await c.put("/api/settings/sign-in", json={"require_2fa": "all"}, headers=h)
        assert store.get_session(viewer.token) is not None


async def test_replacing_an_app_needs_the_current_one(app, clocked):  # noqa: F811
    store = clocked.store
    old, _ = two_factor_for(store, "viewer")
    async with client(app) as c:
        r = await c.post("/api/auth/login", json={"username": "viewer", "password": "viewerpw"})
        store.clock.t += 30
        r = await c.post(
            "/api/auth/login/second",
            json={"ticket": r.json()["ticket"], "code": code(old, store.clock.t)},
        )
        h = {CSRF_HEADER: r.json()["csrf"]}
        new = (await c.post("/api/auth/2fa/setup", headers=h)).json()["secret"]
        store.clock.t += 30
        body = {"code": code(new, store.clock.t)}
        r = await c.post("/api/auth/2fa/confirm", json=body, headers=h)
        assert r.status_code == 403 and "current app" in r.text
        r = await c.post("/api/auth/2fa/confirm", json={**body, "current": "000000"}, headers=h)
        assert r.status_code == 400
        r = await c.post(
            "/api/auth/2fa/confirm",
            json={**body, "current": code(old, store.clock.t)},
            headers=h,
        )
        assert r.status_code == 200
    assert store.check_second_factor(store.get_user("viewer"), code(new, store.clock.t + 30))


async def test_wrong_codes_from_many_addresses_stop(app, clocked, monkeypatch):  # noqa: F811
    """Someone with the password, trying codes from fresh addresses: stopped after ten
    wrong codes for the user, wherever from; and an alert says so (D99 review)."""
    import itertools

    from mcui.alerts.rules import wrong_codes
    from mcui.api import auth

    store = clocked.store
    two_factor_for(store, "admin")
    addresses = (f"198.51.100.{i}" for i in itertools.count(1))
    monkeypatch.setattr(auth, "_address", lambda request: next(addresses))
    statuses = []
    async with client(app) as c:
        for _ in range(8):
            r = await c.post("/api/auth/login", json={"username": "admin", "password": "adminpw"})
            for _ in range(2):
                second = {"ticket": r.json()["ticket"], "code": "000000"}
                statuses.append((await c.post("/api/auth/login/second", json=second)).status_code)
        # non-ASCII digits are just wrong, not a crash
        r = await c.post("/api/auth/login", json={"username": "admin", "password": "adminpw"})
    assert statuses[:10] == [401] * 10 and set(statuses[10:]) == {429}
    [alert] = await wrong_codes(Context(clocked, {}, {}, store.clock.t))
    assert alert.title == "Wrong two-factor codes for admin after the right password"
    assert "10 in the last hour" in alert.detail
    failure = next(e for e in store.audit_entries() if not e["ok"])
    assert failure["detail"]["address"].startswith("198.51.100.")
    clocked.codes.succeeded("admin")
    async with client(app) as c:
        r = await c.post("/api/auth/login", json={"username": "admin", "password": "adminpw"})
        second = {"ticket": r.json()["ticket"], "code": "١٢٣٤٥٦"}
        assert (await c.post("/api/auth/login/second", json=second)).status_code == 401


async def test_two_factor_sign_ins_dont_use_up_the_address(app, clocked):  # noqa: F811
    store = clocked.store
    secret, _ = two_factor_for(store, "admin")
    async with client(app) as c:
        for _ in range(35):  # more than the 30 per address, all successful
            r = await c.post("/api/auth/login", json={"username": "admin", "password": "adminpw"})
            assert r.status_code == 200, r.text
            store.clock.t += 30
            r = await c.post(
                "/api/auth/login/second",
                json={"ticket": r.json()["ticket"], "code": code(secret, store.clock.t)},
            )
            assert r.status_code == 200, r.text


async def test_break_glass_changed_only_by_itself_or_the_host(app, clocked):  # noqa: F811
    store = clocked.store
    store.add_user("other", "otherpw", "admin")
    two_factor_for(store, "admin")
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "other", "otherpw")}
        step = {"confirm_password": "otherpw"}
        r = await c.post("/api/users/admin/2fa/reset", json=step, headers=h)
        assert r.status_code == 409 and "changed by itself, or on the host" in r.text
        r = await c.patch("/api/users/admin", json={"password": "x", **step}, headers=h)
        assert r.status_code == 409
        assert store.get_user("admin").two_factor


async def test_break_glass_alert_each_sign_in_and_always_on(app, clocked):  # noqa: F811
    from mcui.alerts.service import ALWAYS_ON

    store = clocked.store
    async with client(app) as c:
        await login(c, "admin", "adminpw")
        [first] = await break_glass(Context(clocked, {}, {}, store.clock.t))
        store.clock.t += 1800
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        [second] = await break_glass(Context(clocked, {}, {}, store.clock.t))
        assert first.subject != second.subject and second.severity == "critical"
        r = await c.put("/api/settings/alerts", json={"disabled": ["break_glass"]}, headers=h)
        assert r.status_code == 422 and "never quiet" in r.text
    # saved before (or set in the config file): still not switched off
    from mcui.alerts.service import AlertService

    store.set_setting("alerts.disabled", ["break_glass", "host_clock"])
    assert "break_glass" in ALWAYS_ON
    assert AlertService(clocked).disabled() == {"host_clock"}
