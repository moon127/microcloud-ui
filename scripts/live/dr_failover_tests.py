"""Disaster recovery's failover and failback from the app (D114, R3), through two scratch
microcloud-ui on the DR clouds, with a marker file following the data.

    .venv/bin/python scripts/live/nested_cloud.py up --cloud dr --listen <address> --out <dir>
    .venv/bin/python scripts/live/dr_failover_tests.py --out <dir>
    .venv/bin/python scripts/live/nested_cloud.py down --cloud dr

As ``dr_link_tests.py``: two apps over https, linked from the apps, a project ``drp`` with
a running container ``c1`` protected on A, accepted on B, finished. Then, through the
apps' API only:

1. **a planned switchover:** A stands down (stopped, a last copy, demoted), B takes over
   and starts: c1 on B has A's marker;
2. **a failback:** written on B; B stops for hand-back, A copies back, B stands down, A
   takes over: c1 on A has B's marker;
3. **a loss:** written on A and copied; A's VM stopped hard; B takes over (no force: A
   doesn't answer): B has the marker. A comes back running its stale copy, still live:
   A's alert says it's live on both. A stands down (no last copy, force-stopped), then the
   failback of 2. brings B's changes home.

Each step reports OK or FAIL; what it makes is removed at the end, pass or fail, and A's
VM is started again. The Ceph guard stops the run.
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
from dr_link_tests import clean, ok, project_of, tls_env  # noqa: E402
from dr_replicators import P, launch, sh  # noqa: E402
from dr_tests import REPO, App, Fail, until  # noqa: E402
from lxd_api import req, wait  # noqa: E402
from nested_cloud import DR  # noqa: E402


def write(vm: str, text: str) -> None:
    sh(vm, f"lxc exec c1 --project {P} -- sh -c 'echo {text} > /root/m; sync'")


def read(vm: str) -> str:
    return sh(vm, f"lxc exec c1 --project {P} -- cat /root/m", ok=False)[1].strip()


def act(app: App, path: str, what: str, **body: Any) -> Any:
    """An app's step, its operation (if any) waited for."""
    got = ok(app.c.post(f"/api/replication/projects/{P}/{path}", json=body), what)
    app.done(got, what, timeout=1800)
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
        code = ok(a.c.post("/api/replication/links", json={"name": "site-b"}), "link")["code"]
        r = b.c.post("/api/replication/links/join", json={"name": "site-a", "code": code})
        if r.status_code >= 400:
            raise Fail(f"B: join: HTTP {r.status_code}")
        sh(
            a_vm,
            f"lxc project create {P} -c features.profiles=true -c features.images=true "
            "-c features.storage.volumes=true",
        )
        sh(a_vm, f"lxc profile device add default root disk path=/ pool=local --project {P}")
        launch(a_vm, "c1")
        sh(a_vm, f"lxc start c1 --project {P}")
        write(a_vm, "one")
        ok(a.c.post(f"/api/replication/projects/{P}/protect", json={"link": "site-b"}), "protect")
        ok(
            b.c.post("/api/replication/offers/accept", json={"link": "site-a", "project": P}),
            "accept",
        )
        act(a, "activate", "finish")
        step("OK   set up from the apps: drp live on A (c1 'one'), a standby on B, copied")

        # 1. a planned switchover
        got = act(a, "stand-down", "A: stand down", last_copy=True)
        if not got.get("copied"):
            raise Fail(f"A stood down without its last copy: {got}")
        act(b, "take-over", "B: take over", start=True)
        if read(b_vm) != "one":
            raise Fail(f"B after the switchover: {read(b_vm)!r}")
        step("OK   planned switchover: A stood down (last copy), B took over: 'one' on B")

        # 2. a failback
        write(b_vm, "two")
        time.sleep(16)
        r = b.c.post(f"/api/replication/projects/{P}/take-over", json={})
        if r.status_code != 409:
            raise Fail(f"B's take-over while live: HTTP {r.status_code}")
        act(b, "stop-for-hand-back", "B: stop for hand-back")

        def stopped_there() -> Any:  # A sees B stopped (the inventory, in the background)
            p = project_of(a, P)
            return p if (p.get("peer") or {}).get("running") == 0 else None

        until("A seeing B stopped", stopped_there, 150, 10)
        act(a, "copy-back", "A: copy back")
        act(b, "stand-down", "B: stand down", last_copy=False, copied_back=True)
        act(a, "take-over", "A: take over", start=True)
        if read(a_vm) != "two":
            raise Fail(f"A after failing back: {read(a_vm)!r}")
        step(
            "OK   failback: B stopped for hand-back, A copied back, B stood down, A took "
            "over: 'two' on A"
        )

        # 3. a loss of A
        write(a_vm, "three")
        act(a, "copy", "A: copy now")
        wait(
            req(
                "PUT",
                f"/1.0/instances/{a_vm}/state?project={PROJECT}",
                json={"action": "stop", "force": True},
            )
        )
        step("OK   A lost (its VM stopped hard), after copying 'three'")
        act(b, "take-over", "B: take over", start=True)
        if read(b_vm) != "three":
            raise Fail(f"B after the loss: {read(b_vm)!r}")
        step("OK   B took over without force (A doesn't answer): 'three' on B")
        write(b_vm, "four")
        wait(req("PUT", f"/1.0/instances/{a_vm}/state?project={PROJECT}", json={"action": "start"}))

        def both_live() -> Any:
            rows = a.c.get("/api/alerts").json()
            hit = [x for x in rows if x.get("subject", "").endswith(":both-live")]
            return hit or None

        alert = until("A's alert: live on both", both_live, 600, 15)
        step(
            f"OK   A back, still live with its old copy: {alert[0]['severity']} "
            f"{alert[0]['title']!r}"
        )
        act(a, "stand-down", "A: stand down", last_copy=False, force_stop=True)
        act(b, "stop-for-hand-back", "B: stop for hand-back")
        until("A seeing B stopped", stopped_there, 150, 10)
        act(a, "copy-back", "A: copy back")
        act(b, "stand-down", "B: stand down", last_copy=False, copied_back=True)
        act(a, "take-over", "A: take over", start=True)
        if read(a_vm) != "four":
            raise Fail(f"A after failing back from the loss: {read(a_vm)!r}")
        step("OK   A stood down, failed back: B's 'four' on A, live again")
    except (Fail, Stopped, httpx.HTTPError, SystemExit) as e:
        step(f"FAIL {type(e).__name__}: {e}")
    finally:
        for started in (a, b):
            if started is not None:
                started.stop()
        # B first (A's agent may still be starting); each part on its own: nothing
        # escapes, so the certificates still go (review)
        with contextlib.suppress(Exception, SystemExit):
            clean(b_vm, "site-a")
        with contextlib.suppress(Exception, SystemExit):  # A back, whatever happened
            start = {"action": "start"}
            wait(req("PUT", f"/1.0/instances/{a_vm}/state?project={PROJECT}", json=start))
        with contextlib.suppress(Exception, SystemExit):
            until("A's agent", lambda: sh(a_vm, "true", ok=False)[0] == 0, 300, 10)
            clean(a_vm, "site-b")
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
