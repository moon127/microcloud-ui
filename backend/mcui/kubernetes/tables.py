"""Kubernetes' tables (D102, D105): ``kube_*``, with their own ordered steps, versioned in
the app's ``component_versions`` table (as the metrics and notification stores keep
theirs apart from the users' schema).

Before 0.6.0 Kubernetes was an experimental feature, its tables ``exp_k3s_*`` versioned
in ``experimental_versions`` (D101). An install from then has them brought up to date
with the steps they had (``EXPERIMENTAL_STEPS``, kept as they were released), then
renamed to ``kube_*`` and marked as at the same step, in one transaction. The app's
schema version went up with it, so an older microcloud-ui refuses the database rather
than show no clusters (back up before upgrading).

Steps only ever go on the end of ``STEPS``.
"""

from __future__ import annotations

import sqlite3

from mcui import experimental

NAME = "kubernetes"
OLD_PREFIX = "exp_k3s_"
PREFIX = "kube_"
TABLES = ("clusters", "dns", "kubeconfigs", "pools", "shares")

# the steps as released while experimental (never change these)
EXPERIMENTAL_STEPS = [
    """CREATE TABLE exp_k3s_clusters (
        project TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        nodes INTEGER NOT NULL,
        cpu INTEGER NOT NULL,
        memory_gib INTEGER NOT NULL,
        disk_gib INTEGER NOT NULL,
        pool TEXT NOT NULL,
        network TEXT NOT NULL,
        version TEXT NOT NULL,
        dns TEXT NOT NULL DEFAULT '',
        api_address TEXT NOT NULL DEFAULT '',
        state TEXT NOT NULL,
        step TEXT NOT NULL DEFAULT '',
        error TEXT NOT NULL DEFAULT '',
        note TEXT NOT NULL DEFAULT '',
        token TEXT NOT NULL DEFAULT '',
        kubeconfig TEXT NOT NULL DEFAULT '',
        lowlevel_set INTEGER NOT NULL DEFAULT 0,
        node_names TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    )""",
    # load balancer address pools on uplinks (addresses.py); lb_address: the API load
    # balancer's address once it's being made, so a delete removes only its own
    """CREATE TABLE exp_k3s_pools (
        id INTEGER PRIMARY KEY,
        uplink TEXT NOT NULL,
        first TEXT NOT NULL,
        last TEXT NOT NULL,
        use TEXT NOT NULL,
        project TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL,
        created_at REAL NOT NULL
    );
    ALTER TABLE exp_k3s_clusters ADD COLUMN lb_address TEXT NOT NULL DEFAULT '';
    UPDATE exp_k3s_clusters SET lb_address = api_address""",
    # the version an upgrade is going to, until every node is on it: after a partial
    # one, only that is offered, never an older one (D102 review)
    "ALTER TABLE exp_k3s_clusters ADD COLUMN upgrade_to TEXT NOT NULL DEFAULT ''",
    # the web address (K4b): Traefik on a MicroCloud address (web_address: asked for, ''
    # the next free one), and the domain of the cluster's own CA ('' without one)
    """ALTER TABLE exp_k3s_clusters ADD COLUMN web INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE exp_k3s_clusters ADD COLUMN web_address TEXT NOT NULL DEFAULT '';
    ALTER TABLE exp_k3s_clusters ADD COLUMN ca_domain TEXT NOT NULL DEFAULT ''""",
    # network pools (K4c): inside an OVN network's own subnet (network, the project it
    # lives in); '' for uplink pools
    """ALTER TABLE exp_k3s_pools ADD COLUMN network TEXT NOT NULL DEFAULT '';
    ALTER TABLE exp_k3s_pools ADD COLUMN net_project TEXT NOT NULL DEFAULT ''""",
    # Let's Encrypt (K4b-2): the ACME account's email and server (staging, production),
    # HTTP-01 on, and DNS-01 through RFC2136 (a server, its zone, a TSIG key; the key's
    # secret write-only)
    """ALTER TABLE exp_k3s_clusters ADD COLUMN acme_email TEXT NOT NULL DEFAULT '';
    ALTER TABLE exp_k3s_clusters ADD COLUMN acme_server TEXT NOT NULL DEFAULT 'staging';
    ALTER TABLE exp_k3s_clusters ADD COLUMN acme_http INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE exp_k3s_clusters ADD COLUMN dns_server TEXT NOT NULL DEFAULT '';
    ALTER TABLE exp_k3s_clusters ADD COLUMN dns_zone TEXT NOT NULL DEFAULT '';
    ALTER TABLE exp_k3s_clusters ADD COLUMN dns_key_name TEXT NOT NULL DEFAULT '';
    ALTER TABLE exp_k3s_clusters ADD COLUMN dns_key_alg TEXT NOT NULL DEFAULT 'hmac-sha256';
    ALTER TABLE exp_k3s_clusters ADD COLUMN dns_key_secret TEXT NOT NULL DEFAULT ''""",
    # the MicroCloud's DNS zone for clusters (K4b-3): each cluster a subdomain of it, with
    # a key of its own the app makes; and a cluster's Let's Encrypt wildcard
    """CREATE TABLE exp_k3s_dns (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        server TEXT NOT NULL,
        zone TEXT NOT NULL,
        alg TEXT NOT NULL,
        updated_by TEXT NOT NULL,
        updated_at REAL NOT NULL
    );
    ALTER TABLE exp_k3s_clusters ADD COLUMN dns_shared INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE exp_k3s_clusters ADD COLUMN acme_wildcard INTEGER NOT NULL DEFAULT 0""",
    # a local LXD pool for the cluster's `local` StorageClass (K5a): one copy, on the member
    "ALTER TABLE exp_k3s_clusters ADD COLUMN local_pool TEXT NOT NULL DEFAULT ''",
    # the cluster's network shares (K5c part 3): defined once, each stack using one gets
    # its own claim of it; the SMB password write-only
    """CREATE TABLE exp_k3s_shares (
        project TEXT NOT NULL,
        name TEXT NOT NULL,
        kind TEXT NOT NULL,
        server TEXT NOT NULL,
        path TEXT NOT NULL,
        read_only INTEGER NOT NULL,
        nfs_version TEXT NOT NULL,
        uid INTEGER NOT NULL,
        gid INTEGER NOT NULL,
        username TEXT NOT NULL DEFAULT '',
        password TEXT NOT NULL DEFAULT '',
        domain TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        PRIMARY KEY (project, name)
    )""",
    # per-user kubeconfigs (K5f): whose, with what role, until when (the token isn't kept)
    """CREATE TABLE exp_k3s_kubeconfigs (
        project TEXT NOT NULL,
        username TEXT NOT NULL,
        person TEXT NOT NULL,
        role TEXT NOT NULL,
        issued_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        PRIMARY KEY (project, username)
    )""",
    # its workers (K5g): k3s agents, by name, also in node_names. Steps only ever go on
    # the end: a database runs those after the last it ran (review)
    "ALTER TABLE exp_k3s_clusters ADD COLUMN agent_names TEXT NOT NULL DEFAULT ''",
    # workers join with this, not the servers' token (K5g review): set for clusters made
    # from here on; '' for older ones, whose workers use the server token
    "ALTER TABLE exp_k3s_clusters ADD COLUMN agent_token TEXT NOT NULL DEFAULT ''",
]

# the same steps under the app's names; new ones go on the end
STEPS: list[str] = [s.replace(OLD_PREFIX, PREFIX) for s in EXPERIMENTAL_STEPS]


def _version(db: sqlite3.Connection) -> int:
    db.execute(
        "CREATE TABLE IF NOT EXISTS component_versions "
        "(name TEXT PRIMARY KEY, version INTEGER NOT NULL)"
    )
    row = db.execute("SELECT version FROM component_versions WHERE name = ?", (NAME,))
    found = row.fetchone()
    return int(found[0]) if found else 0


def _exists(db: sqlite3.Connection, table: str) -> bool:
    return bool(
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
        ).fetchone()
    )


def migrate(db: sqlite3.Connection) -> int:
    """Bring the tables up to date; returns the step they're at."""
    have = _version(db)
    if have == 0 and _exists(db, OLD_PREFIX + "clusters"):
        # from an experimental install: up to date as it was, then renamed in one go
        experimental.tables(db, "k3s", EXPERIMENTAL_STEPS)
        renames = "".join(
            f"ALTER TABLE {OLD_PREFIX}{t} RENAME TO {PREFIX}{t};\n"
            for t in TABLES
            if _exists(db, OLD_PREFIX + t)
        )
        try:
            # our own constant names and an int: no outside text in it
            done = len(EXPERIMENTAL_STEPS)
            script = (
                f"BEGIN;\n{renames}"  # noqa: S608
                "DELETE FROM experimental_versions WHERE name = 'k3s';\n"
                f"INSERT INTO component_versions (name, version) VALUES ('{NAME}', {done});\n"
                "COMMIT;"
            )
            db.executescript(script)
        except sqlite3.Error:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        have = len(EXPERIMENTAL_STEPS)
    for i, sql in enumerate(STEPS[have:], start=have):
        # the step and its version together, or neither (as experimental.tables)
        try:
            db.executescript(
                f"BEGIN;\n{sql};\n"
                "INSERT INTO component_versions (name, version) "
                f"VALUES ('{NAME}', {i + 1}) "
                "ON CONFLICT(name) DO UPDATE SET version = excluded.version;\nCOMMIT;"
            )
        except sqlite3.Error:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    return max(have, len(STEPS))
