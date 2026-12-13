"""LXD's cluster links and replicators, seen through the app's Disaster recovery page (D114,
phase R1, read-only): what LXD does when the standby lacks what a copy needs, and whether
the page and its readiness check say so.

    .venv/bin/python scripts/live/nested_cloud.py up --cloud dr --listen <address> --out <dir>
    .venv/bin/python scripts/live/dr_replicators.py --out <dir>
    .venv/bin/python scripts/live/nested_cloud.py down --cloud dr

Set up with LXD's own commands in the two clouds (the app's R2 will do it): a link both ways
(``site-b`` on A, ``site-a`` on B) with its own auth group, a project ``drp`` on each with
its own profiles, A's the leader with a replicator ``r1`` (hourly), B's the standby. On A
only: a profile ``extra``, a bridge network ``drnet`` and a storage pool ``drpool``. Four
containers on A: ``c1`` (needing nothing B lacks), ``c2`` (a NIC on ``drnet`` with a fixed
address), ``c3`` (a volume on ``drpool``), ``c4`` (profile ``extra``). Then:

1. a copy with B lacking all three: what LXD copies and what it says (the open question of
   docs/dev/DR-DESIGN.md 2a), and what each app's page shows;
2. B given ``drnet`` (another subnet), ``drpool`` and ``extra``: a second copy;
3. B's ``drnet`` on A's subnet: a third copy, everything there and B's page "ready";
4. a new instance on A with a profile B lacks: A's alert ``replication`` for the failing
   copies.

Two scratch apps (A on 8015, B on 8016) as ``dr_tests.py``'s, each refusing a config that
isn't its nested cloud's. Each step reports OK, FAIL or SEEN (what LXD did, recorded, not
judged). What the script makes is removed at the end, pass or fail, and goes anyway with
``nested_cloud.py down``. The Ceph guard stops the run (both clouds' disks are on the
outer Ceph).

Not covered: linking, protecting, failover and failback through the app (R2, R3); a
least-privilege group for the link (``server admin`` here, as LXD's how-to); Ceph-backed
clouds (``ceph.replicator``); VMs; a schedule actually firing (run by hand here).
"""

from __future__ import annotations

import argparse
import contextlib
import sys
import time
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dr_tests  # noqa: E402
from common import PROJECT, Stopped, ceph_guard  # noqa: E402
from dr_tests import REPO, STREAMS, App, Fail, until  # noqa: E402
from lxd_api import exec_, req  # noqa: E402
from nested_cloud import DR  # noqa: E402

P = "drp"
GROUP = "mcui-dr-test"
IMAGE = "images:alpine/3.22"


def sh(vm: str, cmd: str, ok: bool = True) -> tuple[int, str]:
    """LXD's CLI in a nested cloud: (exit code, what it said)."""
    rc, out, err = exec_(vm, cmd + " </dev/null")
    said = (out + err).strip()
    if ok and rc != 0:
        raise Fail(f"{vm}: {cmd}: {said[-400:]}")
    return rc, said


def launch(vm: str, name: str, extra: str = "") -> None:
    """A container from images:, past LXD's empty cached index (dr_tests.py, live)."""
    for attempt in range(3):
        rc, said = sh(vm, f"lxc init {IMAGE} {name} --project {P} {extra}", ok=False)
        if rc == 0:
            return
        if "Failed getting image" not in said or attempt == 2:
            raise Fail(f"{vm}: init {name}: {said[-400:]}")
        exec_(vm, f"find {STREAMS} -name '*.json' -size -10c -delete")
        time.sleep(10)


def teardown(vm: str, peer: str) -> None:
    """Everything this script makes in one cloud, removed, whatever state it's in."""
    for cmd in (
        f"lxc replicator delete r1 --project {P}",
        f"lxc project promote-replica {P} --force",
        f"lxc delete --force $(lxc list --project {P} -c n -f csv) --project {P}",
        f"lxc storage volume delete drpool v3 --project {P}",
        f"lxc profile delete extra --project {P}",
        f"lxc profile delete extra2 --project {P}",
        f"lxc profile device remove default root --project {P}",
        f"lxc project delete {P}",
        "lxc storage delete drpool",
        "lxc network delete drnet",
        f"lxc cluster link delete {peer}",
        f"lxc auth group delete {GROUP}",
    ):
        sh(vm, cmd, ok=False)


def in_cluster(vm: str, kind: str, name: str, driver: str, config: str) -> None:
    """A network or pool in a (one-member) cluster: on the member, then for the cluster.
    The member's name is its VM's (nested_cloud.py)."""
    sh(vm, f"lxc {kind} create {name} {driver} --target {vm}".replace("  ", " "))
    sh(vm, f"lxc {kind} create {name} {driver} {config}".rstrip())


def on_b(vm: str) -> list[str]:
    return sorted(sh(vm, f"lxc list --project {P} -c n -f csv")[1].split())


def names(p: dict[str, Any]) -> list[str]:
    return sorted(f"{c['kind']}:{c['name']}" for c in p["checks"])


def page(app: App) -> dict[str, Any]:
    r = app.c.get("/api/replication")
    if r.status_code != 200:
        raise Fail(f"{app.vm}'s page: HTTP {r.status_code} {r.text[:200]}")
    got: dict[str, Any] = r.json()
    return got


def project(view: dict[str, Any]) -> dict[str, Any]:
    for p in view["projects"]:
        if p["project"] == P:
            return p
    raise Fail(f"{P} isn't on the page: {[p['project'] for p in view['projects']]}")


def run(out: Path) -> list[str]:
    log: list[str] = []

    def step(line: str) -> None:
        log.append(line)
        print(line, flush=True)

    a_vm, b_vm = DR.clusters[0][0], DR.clusters[1][0]
    a: App | None = None
    b: App | None = None
    try:
        teardown(a_vm, "site-b")
        teardown(b_vm, "site-a")
        # the link, both ways, each side's identity in a group of its own
        for vm in (a_vm, b_vm):
            sh(vm, f"lxc auth group create {GROUP}")
            sh(vm, f"lxc auth group permission add {GROUP} server admin")
        _, said = sh(a_vm, f"lxc cluster link create site-b --auth-group {GROUP}")
        token = [w for w in said.split() if len(w) > 80][-1]
        rc, _ = sh(b_vm, f"lxc cluster link create site-a --token {token} --auth-group {GROUP}",
                   ok=False)  # fmt: skip
        if rc:  # not said: the message would carry the token (review)
            raise Fail("B's side of the link wasn't made")
        for vm, peer in ((a_vm, "site-b"), (b_vm, "site-a")):
            sh(vm, f"lxc project create {P} -c replica.cluster={peer} -c features.profiles=true "
                   "-c features.images=false -c features.storage.volumes=true")  # fmt: skip
            sh(vm, f"lxc profile device add default root disk path=/ pool=local --project {P}")
        sh(a_vm, f"lxc replicator create r1 cluster=site-b schedule=@hourly --project {P}")
        sh(b_vm, f"lxc project demote-replica {P}")
        sh(a_vm, f"lxc project promote-replica {P}")
        step("OK   linked both ways; drp the leader on A (replicator r1, hourly), standby on B")
        # what A has and B doesn't
        sh(a_vm, f"lxc profile create extra --project {P}")
        sh(a_vm, f"lxc profile set extra user.drtest=yes --project {P}")
        in_cluster(a_vm, "network", "drnet", "", "ipv4.address=10.77.0.1/24 ipv6.address=none")
        in_cluster(a_vm, "storage", "drpool", "dir", "")
        sh(a_vm, f"lxc storage volume create drpool v3 size=64MiB --project {P}")
        launch(a_vm, "c1")
        launch(a_vm, "c2")
        sh(a_vm, f"lxc config device add c2 eth0 nic network=drnet ipv4.address=10.77.0.50 "
                 f"--project {P}")  # fmt: skip
        launch(a_vm, "c3")
        sh(a_vm, f"lxc storage volume attach drpool v3 c3 /mnt/v --project {P}")
        launch(a_vm, "c4", "--profile default --profile extra")
        step("OK   on A: c1 (plain), c2 (drnet, 10.77.0.50), c3 (a volume on drpool), c4 (extra)")

        # 1. copied with B lacking all three: LXD refuses those instances (seen live,
        # 2026-12-13), copies the rest, and says how many failed in a warning on A
        rc, said = sh(a_vm, f"lxc replicator run r1 --project {P}", ok=False)
        copied = on_b(b_vm)
        step(f"SEEN the first copy: exit {rc}; on B: {', '.join(copied) or 'nothing'}")
        if rc:
            step(f"SEEN LXD said: {' '.join(said.split())[-300:]}")
        a = App(DR.folder(out, DR.clusters[0]), 8015, a_vm)
        b = App(DR.folder(out, DR.clusters[1]), 8016, b_vm)
        for app in (a, b):
            r = app.c.put("/api/settings/replication", json={"enabled": True})
            if r.status_code != 200 or not r.json().get("enabled"):
                raise Fail(f"{app.vm}: switching it on: HTTP {r.status_code} {r.text[:200]}")
        va, vb = page(a), page(b)
        links = {ln["name"]: ln for ln in va["links"]}
        if "site-b" not in links or P not in links["site-b"]["projects"]:
            raise Fail(f"A's page lists the links as {va['links']}")
        pa, pb = project(va), project(vb)
        if pa["role"] != "leader" or [r["name"] for r in pa["replicators"]] != ["r1"]:
            raise Fail(f"A's page: role {pa['role']}, replicators {pa['replicators']}")
        if pa["interval"] != 3600:
            raise Fail(f"A's page: r1's schedule read as {pa['interval']} s, not hourly")
        r1 = pa["replicators"][0]
        if (pa["state"] == "failing") != bool(rc):
            raise Fail(f"A's page says {pa['state']}, but the copy's exit was {rc}")
        if rc and "out of" not in r1["warning"]:
            raise Fail(f"A's page shows no LXD warning for the failed run: {r1}")
        step(f"OK   A's page: site-b linked, drp the leader, r1 hourly; {pa['state']}, "
             f"{r1['last_run_status']!r}, {r1['warning']!r}")  # fmt: skip
        if pb["role"] != "standby" or pb["copies"] != len(copied):
            raise Fail(f"B's page: role {pb['role']}, {pb['copies']} copies, not {len(copied)}")
        step(f"OK   B's page: drp the standby, {pb['copies']} copies, checks {names(pb)}")

        # 2. B given drnet (another subnet), drpool and extra: copied again
        in_cluster(b_vm, "network", "drnet", "", "ipv4.address=10.78.0.1/24 ipv6.address=none")
        in_cluster(b_vm, "storage", "drpool", "dir", "")
        rc_p, said_p = sh(b_vm, f"lxc profile create extra --project {P}", ok=False)
        step("SEEN a profile can be made in a standby project" if rc_p == 0 else
             f"SEEN a profile in a standby: {' '.join(said_p.split())[-200:]}")  # fmt: skip
        if rc_p:
            raise Fail("can't give the standby the profile")
        rc, said = sh(a_vm, f"lxc replicator run r1 --project {P}", ok=False)
        copied = on_b(b_vm)
        step(f"SEEN the second copy: exit {rc}; on B: {', '.join(copied)}")

        # 3. drnet on B with A's subnet: the fixed address fits, everything copies
        sh(b_vm, "lxc network set drnet ipv4.address=10.77.0.1/24")
        rc, said = sh(a_vm, f"lxc replicator run r1 --project {P}", ok=False)
        copied = on_b(b_vm)
        step(f"SEEN the third copy (same subnet): exit {rc}; on B: {', '.join(copied)}")
        time.sleep(16)  # the page's read is shared for 15 s
        pa, pb = project(page(a)), project(page(b))
        if rc == 0 and pa["state"] != "ok":
            raise Fail(f"A's page after a good copy: {pa['state']}")
        if pb["copies"] != len(copied) or any(c["blocking"] for c in pb["checks"]):
            raise Fail(f"B's page after the fix: {pb['copies']} copies, checks {names(pb)}")
        step(f"OK   after: A's page {pa['state']}; B's {pb['copies']} copies, ready ({names(pb)})")

        # 4. the alert for a failing copy, on A: a new instance with a profile B lacks
        sh(a_vm, f"lxc profile create extra2 --project {P}")
        launch(a_vm, "c5", "--profile default --profile extra2")
        sh(a_vm, f"lxc replicator run r1 --project {P}", ok=False)

        def alert() -> Any:
            rows = a.c.get("/api/alerts").json()
            return [x for x in rows if x.get("rule") == "replication"] or None

        rows = until("A's replication alert", alert, 120, 5)
        step(f"OK   A's alerts: {[(x['severity'], x['title'], x['link']) for x in rows]}")
    except (Fail, Stopped, httpx.HTTPError, SystemExit) as e:
        step(f"FAIL {type(e).__name__}: {e}")
    finally:
        for started in (a, b):
            if started is not None:
                started.stop()
        for vm, peer in ((a_vm, "site-b"), (b_vm, "site-a")):
            with contextlib.suppress(Exception):  # each side on its own (review)
                teardown(vm, peer)
                if P in sh(vm, "lxc project list -f csv -c n")[1].split():
                    step(f"FAIL {P} left on {vm} after the teardown")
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
        dr_tests.guard = guard  # its App waits on operations under the guard
        log = run(a.out)
    return 0 if log and all(line.startswith(("OK", "SEEN")) for line in log) else 1


if __name__ == "__main__":
    sys.exit(main())
