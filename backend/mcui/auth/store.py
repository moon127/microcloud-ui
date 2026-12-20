"""SQLite-backed users, project grants, sessions and audit log (AU-1/2/3, D13, D81)."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, cast, get_args

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from mcui.auth import twofactor
from mcui.files import private_db

# global roles; "project" has none: access only through its project grants (D81)
Role = Literal["admin", "viewer", "project"]
ROLES: tuple[str, ...] = get_args(Role)
ProjectRole = Literal["viewer", "operator", "admin"]
PROJECT_ROLES: tuple[str, ...] = get_args(ProjectRole)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'viewer', 'project')),
    created_at REAL NOT NULL,
    break_glass INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS grants (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    project TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('viewer', 'operator', 'admin')),
    host_devices INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, project)
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    csrf TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    needs_2fa INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS two_factor (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    totp_secret TEXT,
    totp_last_step INTEGER,
    pending_secret TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS recovery_codes (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    code_hash TEXT NOT NULL,
    salt TEXT NOT NULL,
    used_at REAL
);
CREATE TABLE IF NOT EXISTS login_tickets (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS webauthn_keys (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    credential_id TEXT NOT NULL UNIQUE,
    public_key BLOB NOT NULL,
    sign_count INTEGER NOT NULL DEFAULT 0,
    name TEXT NOT NULL,
    created_at REAL NOT NULL,
    last_used_at REAL,
    rp_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS oidc_providers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    config TEXT NOT NULL,
    client_secret TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS identities (
    provider_id INTEGER NOT NULL REFERENCES oidc_providers(id) ON DELETE CASCADE,
    issuer TEXT NOT NULL,
    subject TEXT NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    email TEXT,
    created_at REAL NOT NULL,
    PRIMARY KEY (provider_id, issuer, subject)
);
CREATE TABLE IF NOT EXISTS oidc_pending (
    state_hash TEXT PRIMARY KEY,
    provider_id INTEGER NOT NULL,
    nonce TEXT NOT NULL,
    verifier TEXT NOT NULL,
    binding_hash TEXT NOT NULL,
    redirect_uri TEXT NOT NULL,
    address TEXT NOT NULL DEFAULT '',
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS webauthn_challenges (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    purpose TEXT NOT NULL,
    challenge BLOB NOT NULL,
    expires_at REAL NOT NULL,
    PRIMARY KEY (user_id, purpose)
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    username TEXT,
    action TEXT NOT NULL,
    target TEXT,
    ok INTEGER NOT NULL,
    detail TEXT,
    operation_id TEXT
);
CREATE INDEX IF NOT EXISTS audit_ts ON audit(ts);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""
# 4: security keys (D99 step 2); 5: OIDC (D98); new tables only; 6: Kubernetes adopted
# (D105): its tables renamed to kube_* by its own module, so an older app refuses this one;
# 7: Ceph maintenance adopted (D111): exp_cephcare_actions renamed to ceph_actions, the same
SCHEMA_VERSION = 7


class TooNew(RuntimeError):
    """The database is from a newer microcloud-ui: refused, with exit 2 from the command
    line, so systemd doesn't restart into it again and again (review)."""


def _too_new(version: int, path: Path | str | None = None) -> TooNew:
    where = f" ({path})" if path and str(path) != ":memory:" else ""
    return TooNew(
        f"the database{where} (schema {version}) is from a newer microcloud-ui than this "
        f"one ({SCHEMA_VERSION}): install the newer version again, or restore the database "
        "from a backup made before upgrading"
    )


def check_version(data_dir: Path) -> None:
    """Refuse a database from a newer microcloud-ui before anything starts. Read only,
    and nothing is made if there's no database yet (a WAL database may get its empty
    -wal and -shm files, owned as the database is, which the app uses next; review)."""
    path = data_dir / "mcui.db"
    if not path.is_file():
        return
    db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        version = int(db.execute("PRAGMA user_version").fetchone()[0])
    finally:
        db.close()
    if version > SCHEMA_VERSION:
        raise _too_new(version, path)


# 0 -> 1 (D81): the users.role CHECK gains 'project'. SQLite can't alter a CHECK, so the
# table is rebuilt; sessions reference it, so foreign keys are off meanwhile.
MIGRATE_1 = """
PRAGMA foreign_keys = OFF;
BEGIN;
CREATE TABLE users_new (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'viewer', 'project')),
    created_at REAL NOT NULL
);
INSERT INTO users_new SELECT id, username, password_hash, role, created_at FROM users;
DROP TABLE users;
ALTER TABLE users_new RENAME TO users;
PRAGMA user_version = 1;
COMMIT;
PRAGMA foreign_keys = ON;
"""
# 1 -> 2 (D86): an admin grant can carry the host-devices right
MIGRATE_2 = "ALTER TABLE grants ADD COLUMN host_devices INTEGER NOT NULL DEFAULT 0"
# 2 -> 3 (D99): the break-glass account, and sessions that may only set up two-factor; the
# oldest cluster admin, the one made on the host at setup, becomes the break-glass account
MIGRATE_3 = {
    ("users", "break_glass"): "ALTER TABLE users ADD COLUMN break_glass INTEGER NOT NULL DEFAULT 0",
    (
        "sessions",
        "needs_2fa",
    ): "ALTER TABLE sessions ADD COLUMN needs_2fa INTEGER NOT NULL DEFAULT 0",
}
FIRST_ADMIN = (
    "UPDATE users SET break_glass = 1 WHERE id = (SELECT MIN(id) FROM users WHERE role = 'admin') "
    "AND NOT EXISTS (SELECT 1 FROM users WHERE break_glass = 1)"
)
# a user has two-factor: an authenticator app, or a security key (D99)
HAS_2FA = (
    "(EXISTS (SELECT 1 FROM two_factor t WHERE t.user_id = :uid AND t.totp_secret IS NOT NULL) "
    "OR EXISTS (SELECT 1 FROM webauthn_keys k WHERE k.user_id = :uid))"
)
PENDING_PER_ADDRESS, PENDING_TOTAL = 20, 2000  # OIDC sign-ins under way (D98)
FROM_PROVIDER = "EXISTS (SELECT 1 FROM identities i WHERE i.user_id = u.id)"
CHALLENGE_SECONDS = 300
# no argon2 hash matches this: a user from a provider has no password (D98)
OIDC_PASSWORD = "!oidc"  # noqa: S105 - a marker, not a password
TICKET_SECONDS = 300  # to give the second factor after the password
TICKET_ATTEMPTS = 5


class AuthError(Exception):
    pass


@dataclass(frozen=True)
class User:
    id: int
    username: str
    role: Role
    # project -> role; only used when ``role`` is "project"
    grants: dict[str, ProjectRole] = field(default_factory=dict)
    # projects whose admin grant also allows host paths and USB devices (D86)
    host_devices: frozenset[str] = frozenset()
    # the one local cluster admin that can't be removed or demoted in the app (D99)
    break_glass: bool = False
    two_factor: bool = False
    # signs in through this OIDC provider (D98); None: a local account
    provider: str | None = None

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


@dataclass(frozen=True)
class Session:
    token: str
    csrf: str
    user: User
    expires_at: float
    # signed in, but two-factor is required and not set up: only that is allowed (D99)
    needs_2fa: bool = False


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Store:
    def __init__(
        self,
        path: Path | str,
        *,
        hasher: PasswordHasher | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.path = path
        if path != ":memory:":
            private_db(Path(path))
        self.db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        if path != ":memory:":
            self.db.execute("PRAGMA journal_mode = WAL")
        self._migrate()
        self.hasher = hasher or PasswordHasher()
        self.clock = clock
        self._dummy_hash = self.hasher.hash(secrets.token_hex(8))

    def _migrate(self) -> None:
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            # an older app on a newer database could miss newer sign-in rules (a key-only
            # user would sign in by password alone): refused (D99 review)
            raise _too_new(version, self.path)
        fresh = not self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'users'"
        ).fetchone()
        if version < 1 and not fresh:
            self.db.executescript(MIGRATE_1)
        if version == 1:  # before 1 there was no grants table: SCHEMA makes it whole
            self.db.execute(MIGRATE_2)
        if version < 3 and not fresh:
            for (table, column), sql in MIGRATE_3.items():
                have = {r[1] for r in self.db.execute(f"PRAGMA table_info({table})")}
                if column not in have:
                    self.db.execute(sql)
        self.db.executescript(SCHEMA)
        if version < 3 and not fresh:
            self.db.execute(FIRST_ADMIN)
        self.db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    @classmethod
    def open(cls, data_dir: Path) -> Store:
        return cls(data_dir / "mcui.db")

    def close(self) -> None:
        self.db.close()

    # --- settings a cluster admin changes in the app (D87) --------------------

    def get_setting(self, key: str) -> Any:
        """The saved value, or ``None`` when the app hasn't saved one."""
        row = self.db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def set_setting(self, key: str, value: Any) -> None:
        """Save ``value``; ``None`` removes it (back to the config file)."""
        if value is None:
            self.db.execute("DELETE FROM settings WHERE key = ?", (key,))
            return
        self.db.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value)),
        )

    # --- users -------------------------------------------------------------

    def add_user(self, username: str, password: str, role: str = "viewer") -> User:
        _check_role(role)
        if not username or not password:
            raise AuthError("username and password are required")
        # the first cluster admin (made on the host at setup) is the break-glass account
        glass = role == "admin" and self.break_glass() is None
        try:
            cur = self.db.execute(
                "INSERT INTO users (username, password_hash, role, created_at, break_glass) "
                "VALUES (?,?,?,?,?)",
                (username, self.hasher.hash(password), role, self.clock(), int(glass)),
            )
        except sqlite3.IntegrityError as e:
            raise AuthError(f"user {username!r} already exists") from e
        return User(cast(int, cur.lastrowid), username, cast(Role, role), break_glass=glass)

    def add_user_with_grants(
        self, username: str, password: str, role: str, grants: Mapping[str, tuple[str, bool]]
    ) -> User:
        """A project user and their first grants (``project: (role, host_devices)``), all or
        nothing (D115 U3.15 review): a grant that fails leaves no user behind."""
        self.db.execute("BEGIN")
        try:
            self.add_user(username, password, role)
            for project, (grant_role, host_devices) in grants.items():
                self.set_grant(username, project, grant_role, host_devices)
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        return cast(User, self.get_user(username))

    def break_glass(self) -> str | None:
        row = self.db.execute("SELECT username FROM users WHERE break_glass = 1").fetchone()
        return str(row[0]) if row else None

    def set_break_glass(self, username: str) -> None:
        """Make ``username``, a cluster admin, the break-glass account (there's one)."""
        user = self.get_user(username)
        if user is None:
            raise AuthError(f"no such user {username!r}")
        if not user.is_admin:
            raise AuthError("the break-glass account must be a cluster admin")
        row = self.db.execute("SELECT password_hash FROM users WHERE id = ?", (user.id,)).fetchone()
        if user.provider or row["password_hash"] == OIDC_PASSWORD:
            # one from a provider (or left without one) has no password to break glass with
            raise AuthError(
                "the break-glass account must be a local account with a password "
                "(set one with mcui user passwd first)"
            )
        self.db.execute("BEGIN")
        self.db.execute("UPDATE users SET break_glass = 0")
        self.db.execute("UPDATE users SET break_glass = 1 WHERE id = ?", (user.id,))
        self.db.execute("COMMIT")

    def _user(self, row: sqlite3.Row) -> User:
        rows = self.db.execute(
            "SELECT project, role, host_devices FROM grants WHERE user_id = ? ORDER BY project",
            (row["id"],),
        ).fetchall()
        grants = {g["project"]: g["role"] for g in rows}
        host = frozenset(g["project"] for g in rows if g["host_devices"])
        two = self.db.execute(f"SELECT {HAS_2FA}", {"uid": row["id"]}).fetchone()[0]
        glass = bool(row["break_glass"])
        via = self.db.execute(
            "SELECT p.name FROM identities i JOIN oidc_providers p ON p.id = i.provider_id "
            "WHERE i.user_id = ? LIMIT 1",
            (row["id"],),
        ).fetchone()
        return User(
            row["id"],
            row["username"],
            row["role"],
            grants,
            host,
            glass,
            bool(two),
            str(via[0]) if via else None,
        )

    def get_user(self, username: str) -> User | None:
        row = self.db.execute(
            "SELECT id, username, role, break_glass FROM users WHERE username = ?", (username,)
        ).fetchone()
        return self._user(row) if row else None

    def has_users(self) -> bool:
        """Whether anyone can sign in yet (the sign-in page's first-run hint, D115)."""
        return self.db.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None

    def list_users(self) -> list[User]:
        rows = self.db.execute(
            "SELECT id, username, role, break_glass FROM users ORDER BY username"
        )
        return [self._user(r) for r in rows.fetchall()]

    def set_password(self, username: str, password: str, *, hashed: str | None = None) -> None:
        """A new password (``hashed`` if the caller hashed it off the event loop); every
        session and half-finished sign-in of the user ends."""
        if not password:
            raise AuthError("password is required")
        found = self.get_user(username)
        if found is not None and found.provider:
            # a password would let them past the provider, and its rules (D98 review)
            raise AuthError(f"{username} signs in through {found.provider}: no password here")
        cur = self.db.execute(
            "UPDATE users SET password_hash = ? WHERE username = ?",
            (hashed or self.hasher.hash(password), username),
        )
        if cur.rowcount == 0:
            raise AuthError(f"no such user {username!r}")
        for table in ("sessions", "login_tickets"):
            self.db.execute(
                f"DELETE FROM {table} WHERE user_id = (SELECT id FROM users WHERE username = ?)",  # noqa: S608 - fixed names
                (username,),
            )

    def set_role(self, username: str, role: str) -> None:
        _check_role(role)
        if role != "admin" and self.break_glass() == username:
            raise AuthError(f"{username} is the break-glass account: it stays a cluster admin")
        cur = self.db.execute("UPDATE users SET role = ? WHERE username = ?", (role, username))
        if cur.rowcount == 0:
            raise AuthError(f"no such user {username!r}")

    def set_grant(self, username: str, project: str, role: str, host_devices: bool = False) -> None:
        """Give ``username`` ``role`` in ``project`` (replacing any it had there);
        ``host_devices``: an admin grant may also add host paths and USB devices (D86)."""
        if role not in PROJECT_ROLES:
            raise AuthError(f"project role must be one of {', '.join(PROJECT_ROLES)}")
        if host_devices and role != "admin":
            raise AuthError("only an admin grant can carry the host-devices right")
        if not project:
            raise AuthError("project is required")
        user = self.get_user(username)
        if user is None:
            raise AuthError(f"no such user {username!r}")
        self.db.execute(
            "INSERT INTO grants (user_id, project, role, host_devices) VALUES (?,?,?,?) "
            "ON CONFLICT (user_id, project) "
            "DO UPDATE SET role = excluded.role, host_devices = excluded.host_devices",
            (user.id, project, role, int(host_devices)),
        )

    def remove_grant(self, username: str, project: str) -> None:
        cur = self.db.execute(
            "DELETE FROM grants WHERE project = ? "
            "AND user_id = (SELECT id FROM users WHERE username = ?)",
            (project, username),
        )
        if cur.rowcount == 0:
            raise AuthError(f"{username!r} has no grant on {project!r}")

    def rename_project_grants(self, old: str, new: str) -> int:
        """Grants follow a renamed project (D88): left behind, a later project reusing the
        old name would inherit them. Returns how many moved."""
        # grants left on the new name (a project deleted outside the app) would clash with
        # the primary key and, worse, come back to life: the old project's grants win (D90)
        self.db.execute("BEGIN")
        try:
            self.db.execute("DELETE FROM grants WHERE project = ?", (new,))
            cur = self.db.execute("UPDATE grants SET project = ? WHERE project = ?", (new, old))
            self.db.execute("COMMIT")
        except Exception:
            self.db.execute("ROLLBACK")
            raise
        return cur.rowcount

    def drop_project_grants(self, project: str) -> int:
        """Grants go with a deleted project (D88). Returns how many went."""
        return self.db.execute("DELETE FROM grants WHERE project = ?", (project,)).rowcount

    def delete_user(self, username: str) -> None:
        if self.break_glass() == username:
            raise AuthError(
                f"{username} is the break-glass account: make another admin the break-glass "
                "account first (mcui user break-glass NAME, on the host)"
            )
        cur = self.db.execute("DELETE FROM users WHERE username = ?", (username,))
        if cur.rowcount == 0:
            raise AuthError(f"no such user {username!r}")

    def count_admins(self) -> int:
        row = self.db.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'").fetchone()
        return int(row[0])

    def authenticate(self, username: str, password: str) -> User | None:
        """Check a password; constant work whether or not the user exists."""
        row, stored = self.login_lookup(username)
        return self.login_finish(row, password) if self.verify(stored, password) else None

    def login_lookup(self, username: str) -> tuple[sqlite3.Row | None, str]:
        """The user's row and stored hash, or none and a dummy hash (same work either way).
        The login route verifies in a worker thread, off the event loop (D88)."""
        row = self.db.execute(
            "SELECT id, username, role, break_glass, password_hash FROM users WHERE username = ?",
            (username,),
        ).fetchone()
        # no hash to check (a provider's user): the dummy's work, so the time doesn't tell
        stored = row["password_hash"] if row else ""
        return row, (stored if stored.startswith("$argon2") else self._dummy_hash)

    def verify(self, stored: str, password: str) -> bool:
        """The argon2 check alone: no database, so it may run in another thread."""
        try:
            self.hasher.verify(stored, password)
        except (VerificationError, InvalidHashError):
            return False
        return True

    def login_finish(self, row: sqlite3.Row | None, password: str) -> User | None:
        """After a matching password: rehash if the parameters changed, and the user."""
        if row is None:  # pragma: no cover - the password matched the random dummy
            return None
        stored = row["password_hash"]
        if self.hasher.check_needs_rehash(stored):
            self.db.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?",
                (self.hasher.hash(password), row["id"]),
            )
        return self._user(row)

    # --- sessions ----------------------------------------------------------

    def create_session(self, user: User, ttl_seconds: float, *, needs_2fa: bool = False) -> Session:
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        now = self.clock()
        self.db.execute(
            "INSERT INTO sessions (token_hash, user_id, csrf, created_at, expires_at, needs_2fa) "
            "VALUES (?,?,?,?,?,?)",
            (_hash_token(token), user.id, csrf, now, now + ttl_seconds, int(needs_2fa)),
        )
        return Session(token, csrf, user, now + ttl_seconds, needs_2fa)

    def apply_requirement(self, mode: str, keep: str | None = None) -> None:
        """Sessions follow the two-factor requirement (D99 review): those of users now
        required without two-factor can only set it up; those no longer required are whole
        again. ``keep`` (the admin changing it) carries on as it is until it signs in again."""
        required = {
            "all": "1",
            "admins": "u.role = 'admin'",
        }.get(mode, "0")
        # a provider's users: two-factor is the provider's (D98)
        without = f"NOT {HAS_2FA.replace(':uid', 'u.id')} AND NOT {FROM_PROVIDER}"
        self.db.execute(
            f"UPDATE sessions SET needs_2fa = CASE WHEN user_id IN (SELECT u.id FROM users u "  # noqa: S608 - fixed SQL
            f"WHERE ({required}) AND {without}) THEN 1 ELSE 0 END WHERE token_hash != ?",
            (_hash_token(keep) if keep else "",),
        )

    def end_sessions(self, user: User, keep: str | None = None) -> int:
        """Sign ``user`` out everywhere (but the session ``keep``)."""
        self.db.execute("DELETE FROM login_tickets WHERE user_id = ?", (user.id,))
        if keep is None:
            cur = self.db.execute("DELETE FROM sessions WHERE user_id = ?", (user.id,))
        else:
            cur = self.db.execute(
                "DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
                (user.id, _hash_token(keep)),
            )
        return cur.rowcount

    def get_session(self, token: str, *, partial: bool = False) -> Session | None:
        """The session, if it's valid. One still waiting for two-factor to be set up counts
        only where ``partial`` says so (the routes that set it up, D99): streams and
        everything else see none."""
        now = self.clock()
        self.db.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
        row = self.db.execute(
            "SELECT s.csrf, s.expires_at, s.needs_2fa, u.id, u.username, u.role, u.break_glass "
            "FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = ?",
            (_hash_token(token),),
        ).fetchone()
        if row is None or (row["needs_2fa"] and not partial):
            return None
        return Session(
            token, row["csrf"], self._user(row), row["expires_at"], bool(row["needs_2fa"])
        )

    def delete_session(self, token: str) -> None:
        self.db.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash_token(token),))

    @staticmethod
    def csrf_ok(session: Session, presented: str | None) -> bool:
        return presented is not None and hmac.compare_digest(session.csrf, presented)

    # --- two-factor (D99) ------------------------------------------------------

    def begin_totp(self, user: User) -> str:
        """A new authenticator key, kept as pending until a first code confirms it. One
        already pending is given again: a reload of the page mustn't orphan a QR code
        that was scanned (D99 review)."""
        row = self.db.execute(
            "SELECT pending_secret FROM two_factor WHERE user_id = ?", (user.id,)
        ).fetchone()
        if row is not None and row["pending_secret"]:
            return str(row["pending_secret"])
        secret = twofactor.new_secret()
        self.db.execute(
            "INSERT INTO two_factor (user_id, pending_secret, created_at) VALUES (?,?,?) "
            "ON CONFLICT (user_id) DO UPDATE SET pending_secret = excluded.pending_secret",
            (user.id, secret, self.clock()),
        )
        return secret

    def confirm_totp(self, user: User, code: str) -> list[str] | None:
        """The pending key, confirmed by ``code``: it becomes the user's (replacing any
        earlier one), with new recovery codes (returned, shown once). ``None``: wrong code."""
        row = self.db.execute(
            "SELECT pending_secret FROM two_factor WHERE user_id = ?", (user.id,)
        ).fetchone()
        if row is None or not row["pending_secret"]:
            raise AuthError("start setting up an authenticator first")
        step = twofactor.check(row["pending_secret"], code, self.clock(), None)
        if step is None:
            return None
        self.db.execute(
            "UPDATE two_factor SET totp_secret = pending_secret, pending_secret = NULL, "
            "totp_last_step = ?, created_at = ? WHERE user_id = ?",
            (step, self.clock(), user.id),
        )
        self.db.execute("UPDATE sessions SET needs_2fa = 0 WHERE user_id = ?", (user.id,))
        return self.new_recovery_codes(user)

    def new_recovery_codes(self, user: User) -> list[str]:
        """Ten new recovery codes; the old ones stop working."""
        codes = twofactor.new_recovery_codes()
        self.db.execute("DELETE FROM recovery_codes WHERE user_id = ?", (user.id,))
        for c in codes:
            salt = secrets.token_hex(8)
            self.db.execute(
                "INSERT INTO recovery_codes (user_id, code_hash, salt) VALUES (?,?,?)",
                (user.id, twofactor.hash_recovery(c, salt), salt),
            )
        return codes

    def recovery_left(self, user: User) -> int:
        row = self.db.execute(
            "SELECT COUNT(*) FROM recovery_codes WHERE user_id = ? AND used_at IS NULL",
            (user.id,),
        ).fetchone()
        return int(row[0])

    def check_second_factor(self, user: User, code: str) -> str | None:
        """An authenticator code or an unused recovery code (used up): which it was."""
        row = self.db.execute(
            "SELECT totp_secret, totp_last_step FROM two_factor WHERE user_id = ?", (user.id,)
        ).fetchone()
        if twofactor.looks_like_recovery(code):
            for r in self.db.execute(
                "SELECT rowid, code_hash, salt FROM recovery_codes "
                "WHERE user_id = ? AND used_at IS NULL",
                (user.id,),
            ).fetchall():
                if hmac.compare_digest(twofactor.hash_recovery(code, r["salt"]), r["code_hash"]):
                    self.db.execute(
                        "UPDATE recovery_codes SET used_at = ? WHERE rowid = ?",
                        (self.clock(), r["rowid"]),
                    )
                    return "recovery"
            return None
        if row is None or not row["totp_secret"]:
            return None
        step = twofactor.check(row["totp_secret"], code, self.clock(), row["totp_last_step"])
        if step is None:
            return None
        self.db.execute(
            "UPDATE two_factor SET totp_last_step = ? WHERE user_id = ?", (step, user.id)
        )
        return "totp"

    def remove_two_factor(self, user: User) -> bool:
        """Two-factor off for ``user`` (they or a cluster admin chose to; or reset)."""
        had = self.get_user(user.username)
        self.db.execute("DELETE FROM two_factor WHERE user_id = ?", (user.id,))
        for table in ("webauthn_keys", "webauthn_challenges", "recovery_codes", "login_tickets"):
            self.db.execute(f"DELETE FROM {table} WHERE user_id = ?", (user.id,))  # noqa: S608 - fixed names
        return bool(had and had.two_factor)

    # --- security keys and passkeys (WebAuthn, D99 step 2) ------------------------

    def keys(self, user: User, rp_id: str | None = None) -> list[dict[str, Any]]:
        """The user's keys; with ``rp_id``, only those made under that name (D99 review)."""
        rows = self.db.execute(
            "SELECT id, credential_id, public_key, sign_count, name, created_at, last_used_at, "
            "rp_id FROM webauthn_keys WHERE user_id = ? ORDER BY id",
            (user.id,),
        ).fetchall()
        return [dict(r) for r in rows if rp_id is None or r["rp_id"] == rp_id]

    def add_key(
        self,
        user: User,
        credential_id: str,
        public_key: bytes,
        sign_count: int,
        name: str,
        rp_id: str = "",
    ) -> list[str] | None:
        """A confirmed key. Recovery codes (returned, shown once) when it's the user's first
        second factor; ``None`` when they had one already."""
        first = not (self.get_user(user.username) or user).two_factor
        try:
            self.db.execute(
                "INSERT INTO webauthn_keys (user_id, credential_id, public_key, sign_count, "
                "name, created_at, rp_id) VALUES (?,?,?,?,?,?,?)",
                (user.id, credential_id, public_key, sign_count, name, self.clock(), rp_id),
            )
        except sqlite3.IntegrityError as e:
            raise AuthError("that key is set up already") from e
        self.db.execute("UPDATE sessions SET needs_2fa = 0 WHERE user_id = ?", (user.id,))
        return self.new_recovery_codes(user) if first else None

    def used_key(self, key_id: int, sign_count: int) -> None:
        self.db.execute(
            # never backwards, should two sign-ins with the key race (D99 review)
            "UPDATE webauthn_keys SET sign_count = MAX(sign_count, ?), last_used_at = ? "
            "WHERE id = ?",
            (sign_count, self.clock(), key_id),
        )

    def remove_key(self, user: User, key_id: int) -> bool:
        cur = self.db.execute(
            "DELETE FROM webauthn_keys WHERE id = ? AND user_id = ?", (key_id, user.id)
        )
        if not (self.get_user(user.username) or user).two_factor:
            self.db.execute("DELETE FROM recovery_codes WHERE user_id = ?", (user.id,))
        return cur.rowcount > 0

    def remove_totp(self, user: User) -> None:
        """The authenticator app alone (keys stay)."""
        self.db.execute("DELETE FROM two_factor WHERE user_id = ?", (user.id,))
        if not (self.get_user(user.username) or user).two_factor:
            self.db.execute("DELETE FROM recovery_codes WHERE user_id = ?", (user.id,))

    def has_totp(self, user: User) -> bool:
        row = self.db.execute(
            "SELECT 1 FROM two_factor WHERE user_id = ? AND totp_secret IS NOT NULL", (user.id,)
        ).fetchone()
        return row is not None

    def set_challenge(self, user: User, purpose: str, challenge: bytes) -> None:
        self.db.execute("DELETE FROM webauthn_challenges WHERE expires_at <= ?", (self.clock(),))
        self.db.execute(
            "INSERT INTO webauthn_challenges (user_id, purpose, challenge, expires_at) "
            "VALUES (?,?,?,?) ON CONFLICT (user_id, purpose) DO UPDATE SET "
            "challenge = excluded.challenge, expires_at = excluded.expires_at",
            (user.id, purpose, challenge, self.clock() + CHALLENGE_SECONDS),
        )

    def take_challenge(self, user: User, purpose: str) -> bytes | None:
        """The challenge, once: a response can't be replayed against it."""
        row = self.db.execute(
            "SELECT challenge, expires_at FROM webauthn_challenges "
            "WHERE user_id = ? AND purpose = ?",
            (user.id, purpose),
        ).fetchone()
        self.db.execute(
            "DELETE FROM webauthn_challenges WHERE user_id = ? AND purpose = ?",
            (user.id, purpose),
        )
        if row is None or row["expires_at"] <= self.clock():
            return None
        return bytes(row["challenge"])

    # --- OIDC (D98) --------------------------------------------------------------

    def oidc_providers(self) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT id, name, kind, config, client_secret, enabled, created_at "
            "FROM oidc_providers ORDER BY id"
        ).fetchall()
        return [
            {**dict(r), "config": json.loads(r["config"]), "enabled": bool(r["enabled"])}
            for r in rows
        ]

    def oidc_provider(self, provider_id: int) -> dict[str, Any] | None:
        return next((p for p in self.oidc_providers() if p["id"] == provider_id), None)

    def save_oidc_provider(
        self,
        provider_id: int | None,
        name: str,
        kind: str,
        config: dict[str, Any],
        client_secret: str,
        enabled: bool,
    ) -> int:
        if provider_id is None:
            cur = self.db.execute(
                "INSERT INTO oidc_providers (name, kind, config, client_secret, enabled, "
                "created_at) VALUES (?,?,?,?,?,?)",
                (name, kind, json.dumps(config), client_secret, int(enabled), self.clock()),
            )
            return cast(int, cur.lastrowid)
        self.db.execute(
            "UPDATE oidc_providers SET name = ?, config = ?, client_secret = ?, enabled = ? "
            "WHERE id = ?",
            (name, json.dumps(config), client_secret, int(enabled), provider_id),
        )
        return provider_id

    def delete_oidc_provider(self, provider_id: int) -> None:
        """The provider goes, its people signed out; so do its links to them (who then can't
        sign in: a cluster admin removes them, or gives them a password)."""
        self.end_provider_sessions(provider_id)
        self.db.execute("DELETE FROM oidc_providers WHERE id = ?", (provider_id,))

    def add_pending(
        self,
        state: str,
        provider_id: int,
        nonce: str,
        verifier: str,
        binding: str,
        redirect_uri: str,
        address: str = "",
    ) -> bool:
        """A sign-in under way; ``False`` when too many are already, from this address or
        in all (anyone can start one: D98 review)."""
        now = self.clock()
        self.db.execute("DELETE FROM oidc_pending WHERE expires_at <= ?", (now,))
        mine = self.db.execute(
            "SELECT COUNT(*) FROM oidc_pending WHERE address = ?", (address,)
        ).fetchone()[0]
        total = self.db.execute("SELECT COUNT(*) FROM oidc_pending").fetchone()[0]
        if mine >= PENDING_PER_ADDRESS or total >= PENDING_TOTAL:
            return False
        self.db.execute(
            "INSERT INTO oidc_pending (state_hash, provider_id, nonce, verifier, binding_hash, "
            "redirect_uri, address, expires_at) VALUES (?,?,?,?,?,?,?,?)",
            (
                _hash_token(state),
                provider_id,
                nonce,
                verifier,
                _hash_token(binding),
                redirect_uri,
                address,
                now + 600,
            ),
        )
        return True

    def take_pending(self, state: str, binding: str) -> dict[str, Any] | None:
        """A sign-in under way, once, if it's this browser's (its binding cookie) and not
        expired."""
        row = self.db.execute(
            "SELECT * FROM oidc_pending WHERE state_hash = ?", (_hash_token(state),)
        ).fetchone()
        if row is None:
            return None
        self.db.execute("DELETE FROM oidc_pending WHERE state_hash = ?", (_hash_token(state),))
        if row["expires_at"] <= self.clock() or not hmac.compare_digest(
            row["binding_hash"], _hash_token(binding)
        ):
            return None
        return dict(row)

    def identity_user(self, provider_id: int, issuer: str, subject: str) -> User | None:
        """Who ``subject`` at ``issuer`` is: a subject is only unique within its issuer, so a
        provider pointed at another issuer finds nobody old (D98 review)."""
        row = self.db.execute(
            "SELECT u.id, u.username, u.role, u.break_glass FROM identities i "
            "JOIN users u ON u.id = i.user_id "
            "WHERE i.provider_id = ? AND i.issuer = ? AND i.subject = ?",
            (provider_id, issuer, subject),
        ).fetchone()
        return self._user(row) if row else None

    def provider_users(self, provider_id: int) -> list[int]:
        rows = self.db.execute(
            "SELECT DISTINCT user_id FROM identities WHERE provider_id = ?", (provider_id,)
        ).fetchall()
        return [int(r[0]) for r in rows]

    def end_provider_sessions(self, provider_id: int) -> int:
        """Sign out everyone who signed in through the provider (removed, switched off, or
        its rules changed: they sign in again under the new ones)."""
        cur = self.db.execute(
            "DELETE FROM sessions WHERE user_id IN "
            "(SELECT user_id FROM identities WHERE provider_id = ?)",
            (provider_id,),
        )
        return cur.rowcount

    def add_oidc_user(
        self, provider_id: int, issuer: str, subject: str, email: str | None, shown: str
    ) -> User:
        """A new person from a provider: a project user with no grants (no access until a
        cluster admin gives some), and no usable password."""
        # a name the Users page can address: no "/", spaces or control characters
        base = re.sub(r"[^A-Za-z0-9._@+-]+", "-", shown or subject).strip("-")[:100] or "oidc"
        name, n = base, 1
        while self.get_user(name) is not None:
            n += 1
            name = f"{base}-{n}"
        cur = self.db.execute(
            "INSERT INTO users (username, password_hash, role, created_at) VALUES (?,?,?,?)",
            (name, OIDC_PASSWORD, "project", self.clock()),
        )
        uid = cast(int, cur.lastrowid)
        self.db.execute(
            "INSERT INTO identities (provider_id, issuer, subject, user_id, email, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (provider_id, issuer, subject, uid, email, self.clock()),
        )
        user = self.get_user(name)
        assert user is not None  # noqa: S101 - just made
        return user

    # --- the second step of signing in -----------------------------------------

    def new_ticket(self, user: User) -> str:
        """The password was right: a ticket for the second factor, for a few minutes."""
        token = secrets.token_urlsafe(32)
        now = self.clock()
        self.db.execute("DELETE FROM login_tickets WHERE expires_at <= ?", (now,))
        self.db.execute(
            "INSERT INTO login_tickets (token_hash, user_id, expires_at) VALUES (?,?,?)",
            (_hash_token(token), user.id, now + TICKET_SECONDS),
        )
        return token

    def ticket_user(self, token: str, *, count: bool = True) -> User | None:
        """The ticket's user, counting the attempt; ``None`` if it's gone, expired or
        used up. A right code then calls ``end_ticket``."""
        now = self.clock()
        row = self.db.execute(
            "SELECT t.user_id, t.attempts, u.id, u.username, u.role, u.break_glass "
            "FROM login_tickets t JOIN users u ON u.id = t.user_id "
            "WHERE t.token_hash = ? AND t.expires_at > ?",
            (_hash_token(token), now),
        ).fetchone()
        if row is None or row["attempts"] >= TICKET_ATTEMPTS:
            return None
        if not count:  # asking for a key's challenge isn't a try
            return self._user(row)
        self.db.execute(
            "UPDATE login_tickets SET attempts = attempts + 1 WHERE token_hash = ?",
            (_hash_token(token),),
        )
        return self._user(row)

    def end_ticket(self, token: str) -> None:
        self.db.execute("DELETE FROM login_tickets WHERE token_hash = ?", (_hash_token(token),))

    def wrong_codes(self, since: float) -> dict[str, int]:
        """Wrong two-factor codes after the right password since ``since``, by user."""
        rows = self.db.execute(
            "SELECT username, COUNT(*) FROM audit WHERE action = 'auth.login' AND ok = 0 "
            'AND ts >= ? AND detail LIKE \'%"second_factor": "wrong"%\' GROUP BY username',
            (since,),
        ).fetchall()
        return {str(r[0]): int(r[1]) for r in rows if r[0]}

    def last_login(self, username: str, since: float) -> dict[str, Any] | None:
        """``username``'s latest successful sign-in since ``since``, from the audit log."""
        row = self.db.execute(
            "SELECT id, ts, detail FROM audit WHERE action = 'auth.login' AND ok = 1 "
            "AND username = ? AND ts >= ? ORDER BY id DESC LIMIT 1",
            (username, since),
        ).fetchone()
        if row is None:
            return None
        detail = json.loads(row["detail"]) if row["detail"] else None
        return {"id": row["id"], "ts": row["ts"], "detail": detail}

    # --- audit -------------------------------------------------------------

    def audit(
        self,
        username: str | None,
        action: str,
        target: str | None = None,
        *,
        ok: bool = True,
        detail: dict[str, Any] | None = None,
        operation_id: str | None = None,
    ) -> None:
        self.db.execute(
            "INSERT INTO audit (ts, username, action, target, ok, detail, operation_id) "
            "VALUES (?,?,?,?,?,?,?)",
            (
                self.clock(),
                username,
                action,
                target,
                int(ok),
                json.dumps(detail) if detail else None,
                operation_id,
            ),
        )

    def audit_entries(self, limit: int = 100, before_id: int | None = None) -> list[dict[str, Any]]:
        q = "SELECT * FROM audit"
        args: list[Any] = []
        if before_id is not None:
            q += " WHERE id < ?"
            args.append(before_id)
        q += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return [
            {
                "id": r["id"],
                "ts": r["ts"],
                "username": r["username"],
                "action": r["action"],
                "target": r["target"],
                "ok": bool(r["ok"]),
                "detail": json.loads(r["detail"]) if r["detail"] else None,
                "operation_id": r["operation_id"],
            }
            for r in self.db.execute(q, args)
        ]


def _check_role(role: str) -> None:
    if role not in ROLES:
        raise AuthError(f"role must be one of {', '.join(ROLES)}")
