"""Disaster recovery from the app (D114, R2): two microcloud-ui, one per DR cloud, linked by
a link code and paired over https, then a project protected, accepted as a standby, made
the leader and copied, all through the apps' API.

    .venv/bin/python scripts/live/nested_cloud.py up --cloud dr --listen <address> --out <dir>
    .venv/bin/python scripts/live/dr_link_tests.py --out <dir>
    .venv/bin/python scripts/live/nested_cloud.py down --cloud dr

Two scratch apps (A on 8015, B on 8016, as ``dr_tests.py``'s), each serving https with a
self-signed certificate made for the run (so the pairing pins it) and its own
``public_url``. Through A's and B's API: link (A's code, joined on B) and check LXD has the
link both ways with empty groups; on A, with LXD's CLI, a project ``drp`` with its own
profiles, a container ``c1`` and a container ``c2`` with a fixed address on a bridge
``drnet`` B lacks; protect it (A's group then has ``can_view`` and ``operator`` on it
only); B is offered it and accepts it (a standby with A's profiles); A finishes (the
leader, the first copy); A's page names ``c2`` as not copied because ``drnet`` doesn't
exist on B; ``drnet`` made on B with A's subnet, Copy now, nothing missing; the schedule
changed; both sides stop protecting and unlink, and LXD has nothing left of it.

Each step reports OK or FAIL; what the script makes is removed at the end, pass or fail
(and goes anyway with ``nested_cloud.py down``). The Ceph guard stops the run.

Not covered: failover and failback from the app (R3); Ceph-backed clouds; VMs; a peer
behind a reverse proxy with a CA-signed certificate (the pin is the self-signed path);
the pages in a browser.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dr_tests  # noqa: E402
from common import PROJECT, Stopped, ceph_guard  # noqa: E402
from dr_replicators import P, in_cluster, launch, sh, teardown  # noqa: E402
from dr_tests import REPO, App, Fail, until  # noqa: E402
from lxd_api import req  # noqa: E402
from nested_cloud import DR  # noqa: E402


def cert(folder: Path, name: str) -> tuple[Path, Path]:
    """A self-signed certificate for 127.0.0.1, private to the run's folder."""
    crt, key = folder / f"{name}-tls.crt", folder / f"{name}-tls.key"
    subprocess.run(  # noqa: S603
        [  # noqa: S607 - openssl from the PATH
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:P-256",
            "-nodes",
            "-days",
            "2",
            "-subj",
            f"/CN=mcui-{name}",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            str(key),
            "-out",
            str(crt),
        ],
        check=True,
        capture_output=True,
    )
    key.chmod(0o600)
    return crt, key


def tls_env(folder: Path, name: str, port: int) -> dict[str, str]:
    crt, key = cert(folder, name)
    return {
        "MCUI_SERVER__TLS_CERT": str(crt),
        "MCUI_SERVER__TLS_KEY": str(key),
        "MCUI_SERVER__PUBLIC_URL": f"https://127.0.0.1:{port}",
    }


def ok(r: httpx.Response, what: str) -> Any:
    if r.status_code >= 400:
        raise Fail(f"{what}: HTTP {r.status_code} {r.text[:300]}")
    return r.json()


def groups(vm: str) -> dict[str, Any]:
    out = {}
    for g in ("mcui-dr-site-a", "mcui-dr-site-b"):
        rc, said = sh(vm, f"lxc query /1.0/auth/groups/{g}", ok=False)
        if rc == 0:
            out[g] = json.loads(said)
    return out


def clean(vm: str, peer: str) -> None:
    # the app's replicators first (named for the link): a project with one can't go
    rc, rows = sh(vm, f"lxc replicator list --project {P} -f csv", ok=False)
    for name in [r.split(",")[0] for r in rows.splitlines() if rc == 0 and r.strip()]:
        sh(vm, f"lxc replicator delete {name} --project {P}", ok=False)
    teardown(vm, peer)
    for g in ("mcui-dr-site-a", "mcui-dr-site-b"):
        sh(vm, f"lxc auth group delete {g}", ok=False)


def project_of(app: App, name: str) -> dict[str, Any]:
    r = app.c.get(f"/api/replication/projects/{name}")
    got: dict[str, Any] = ok(r, f"{app.vm}: its {name}")
    return got


def run(out: Path) -> list[str]:  # noqa: PLR0915
    log: list[str] = []

    def step(line: str) -> None:
        log.append(line)
        print(line, flush=True)

    a_vm, b_vm = DR.clusters[0][0], DR.clusters[1][0]
    a = b = None
    try:
        clean(a_vm, "site-b")
        clean(b_vm, "site-a")
        a = App(DR.folder(out, DR.clusters[0]), 8015, a_vm, tls_env(out, "a", 8015))
        b = App(DR.folder(out, DR.clusters[1]), 8016, b_vm, tls_env(out, "b", 8016))
        for app in (a, b):
            ok(app.c.put("/api/settings/replication", json={"enabled": True}), "switch on")

        # 1. link, from the apps
        made = ok(a.c.post("/api/replication/links", json={"name": "site-b"}), "A: link")
        if not made["code"].startswith("mcui-link:"):
            raise Fail("A's link code isn't one")
        r = b.c.post("/api/replication/links/join", json={"name": "site-a", "code": made["code"]})
        if r.status_code >= 400:  # not said whole: the code is a secret
            raise Fail(f"B: join: HTTP {r.status_code} {r.json().get('detail', '')[:200]}")
        la = sh(a_vm, "lxc cluster link list -f csv")[1]
        lb = sh(b_vm, "lxc cluster link list -f csv")[1]
        if "site-b" not in la or "ACTIVE" not in la or "site-a" not in lb or "ACTIVE" not in lb:
            raise Fail(f"LXD's links: A {la!r}, B {lb!r}")
        ga, gb = groups(a_vm), groups(b_vm)
        if ga["mcui-dr-site-b"]["permissions"] or gb["mcui-dr-site-a"]["permissions"]:
            raise Fail(f"the link's groups have rights before anything is protected: {ga} {gb}")
        pairs = ok(a.c.get("/api/replication/links"), "A: links")
        pin = next(p["pairing"] for p in pairs if p["name"] == "site-b")
        if not pin or pin["state"] != "active" or not pin["pinned"]:
            raise Fail(f"A's pairing: {pin}")
        step(
            "OK   linked from the apps: LXD's link active both ways, groups with no rights, "
            "the pairing active and its certificate pinned"
        )

        # 2. a project on A, one container B can't hold
        sh(
            a_vm,
            f"lxc project create {P} -c features.profiles=true -c features.images=true "
            "-c features.storage.volumes=true",
        )
        sh(a_vm, f"lxc profile device add default root disk path=/ pool=local --project {P}")
        in_cluster(a_vm, "network", "drnet", "", "ipv4.address=10.77.0.1/24 ipv6.address=none")
        launch(a_vm, "c1")
        launch(a_vm, "c2")
        sh(
            a_vm,
            f"lxc config device add c2 eth0 nic network=drnet ipv4.address=10.77.0.50 "
            f"--project {P}",
        )
        r = a.c.post(
            f"/api/replication/projects/{P}/protect",
            json={"link": "site-b", "schedule": "@hourly", "restrict": True},
        )
        ok(r, "A: protect")
        conf_a = sh(a_vm, f"lxc query /1.0/projects/{P}")[1]
        if '"restricted": "true"' not in conf_a or '"restricted.snapshots": "allow"' not in conf_a:
            raise Fail(f"A's drp wasn't restricted with snapshots allowed: {conf_a[:300]}")
        perms = sorted(p["entitlement"] for p in groups(a_vm)["mcui-dr-site-b"]["permissions"])
        if perms != ["can_view", "operator"]:
            raise Fail(f"A's group for B after protecting: {perms}")
        step(
            "OK   A: drp restricted (snapshots allowed) and protected (replicator to-site-b, "
            "hourly); B's group there: can_view, operator on drp only"
        )

        # 3. B accepts it
        b.c.get("/api/replication")  # a fresh read for the offers
        time.sleep(16)
        offers = ok(b.c.get("/api/replication/offers"), "B: offers")
        if not any(o["project"] == P and o["link"] == "site-a" for o in offers):
            raise Fail(f"B isn't offered {P}: {offers}")
        got = ok(
            b.c.post(
                "/api/replication/offers/accept",
                json={"link": "site-a", "project": P},
            ),
            "B: accept",
        )
        mode = sh(b_vm, f"lxc query /1.0/projects/{P}")[1]
        if '"standby"' not in mode or got["problems"]:
            raise Fail(f"B's drp after accepting: {mode[:300]} problems {got['problems']}")
        step("OK   B was offered drp and accepted it: a standby (unrestricted), with A's profiles")

        # 4. A finishes: the leader, the first copy (c2 can't be copied)
        try:  # c2 can't be copied: LXD fails the run, having copied c1
            a.done(ok(a.c.post(f"/api/replication/projects/{P}/activate"), "A: finish"), "copy")
            raise Fail("the first copy succeeded, though B lacks drnet")
        except Fail as e:
            if "child operations failed" not in str(e):
                raise
        time.sleep(16)

        def missing() -> Any:
            p = project_of(a, P)
            return p if p.get("missing") is not None and p["role"] == "leader" else None

        pa = until("A's page saying what's missing", missing, 120, 8)
        want = [{"instance": "c2", "reasons": ["network drnet doesn't exist there"]}]
        if pa["missing"] != want:
            raise Fail(f"A's page: missing {pa['missing']}")
        step(
            f"OK   A finished: the leader, first copy run; its page: {pa['state']}, "
            f"c2 not copied: {pa['missing'][0]['reasons'][0]}"
        )

        # 5. drnet on B with A's subnet: copy now, nothing missing
        in_cluster(b_vm, "network", "drnet", "", "ipv4.address=10.77.0.1/24 ipv6.address=none")
        a.done(ok(a.c.post(f"/api/replication/projects/{P}/copy"), "A: copy now"), "copy now")

        def fixed() -> Any:  # the other side is read in the background, every minute
            p = project_of(a, P)
            return p if p.get("missing") == [] and p["state"] == "ok" else None

        pa = until("A's page after the fix", fixed, 150, 10)
        there = sh(b_vm, f"lxc list --project {P} -c n -f csv")[1].split()
        step(f"OK   drnet made on B; Copy now: {pa['state']}, nothing missing; on B: {there}")

        # 6. the schedule
        r = a.c.put(
            f"/api/replication/projects/{P}/schedule",
            json={"replicator": "to-site-b", "schedule": "@daily"},
        )
        ok(r, "A: schedule")
        shown = sh(a_vm, f"lxc replicator show to-site-b --project {P}")[1]
        if "schedule: '@daily'" not in shown and 'schedule: "@daily"' not in shown:
            raise Fail(f"A's replicator after the change: {shown}")
        step("OK   the schedule changed to @daily")

        # 7. stop on both sides, unlink: nothing left in LXD
        ok(a.c.post(f"/api/replication/projects/{P}/unprotect"), "A: unprotect")
        ok(b.c.post(f"/api/replication/projects/{P}/unprotect"), "B: unprotect")
        ok(a.c.delete("/api/replication/links/site-b"), "A: unlink")
        ok(b.c.delete("/api/replication/links/site-a"), "B: unlink")
        left = {
            "A links": sh(a_vm, "lxc cluster link list -f csv")[1],
            "B links": sh(b_vm, "lxc cluster link list -f csv")[1],
            "A groups": list(groups(a_vm)),
            "B groups": list(groups(b_vm)),
            "A drp": sh(a_vm, f"lxc query /1.0/projects/{P}")[1],
            "B drp": sh(b_vm, f"lxc query /1.0/projects/{P}")[1],
        }
        if left["A links"] or left["B links"] or left["A groups"] or left["B groups"]:
            raise Fail(f"left in LXD: {left}")
        for side in ("A drp", "B drp"):
            if "replica.cluster" in left[side] or '"replica_mode": "' in left[side].replace(
                '"replica_mode": ""', ""
            ):
                raise Fail(f"{side} still takes part: {left[side][:300]}")
        step("OK   both stopped protecting and unlinked: no link, group or replica mode left")
    except (Fail, Stopped, httpx.HTTPError, SystemExit, subprocess.CalledProcessError) as e:
        step(f"FAIL {type(e).__name__}: {e}")
    finally:
        for started in (a, b):
            if started is not None:
                started.stop()
        for vm, peer in ((a_vm, "site-b"), (b_vm, "site-a")):
            with contextlib.suppress(Exception):
                clean(vm, peer)
        for f in out.glob("*-tls.*"):
            f.unlink()
    return log


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--out", required=True, type=Path, help="the DR clouds' folder")
    a = ap.parse_args()
    if not a.out.is_dir() or a.out.resolve().is_relative_to(REPO) or a.out.stat().st_mode & 0o077:
        raise SystemExit("--out must be private (0700) and outside the repository")
    if DR.state not in req("GET", f"/1.0/projects/{PROJECT}")["metadata"]["config"]:
        raise SystemExit("the DR clouds aren't up: `nested_cloud.py up --cloud dr` first")
    with ceph_guard() as guard:
        dr_tests.guard = guard
        log = run(a.out)
    return 0 if log and all(line.startswith("OK") for line in log) else 1


if __name__ == "__main__":
    sys.exit(main())
