"""The tests that change a whole cluster, run through the app against the nested MicroCloud
(owner, 2026-12-13, D113: cluster-wide actions inside the nested clouds only; LIVE-TESTS C1,
C2, C3, C4, A3, E2).

    .venv/bin/python scripts/live/nested_cluster_tests.py --out <the nested cloud's folder>

Needs the nested cloud up (``nested_cloud.py up --out <folder>``). Starts a scratch copy
of the app on port 8014 with that folder's config and a fresh data directory, signs in as a
new admin, and drives its API as the browser does:

- **members:** three, all Online;
- **projects (C4):** create one with a limit, change its description and limit, rename it,
  delete it;
- **evacuate and restore (C1, C2):** a container on the second member; evacuate it with
  ``migrate``: the member says Evacuated and the container runs elsewhere; restore: the
  member is Online and the container back;
- **a member offline (A3):** the third member's VM stopped hard (a power cut): the app's
  ``member_status`` alert fires; started again: it clears;
- **Ceph manager failover (E2):** ``ceph mgr fail`` on the nested cloud: the app's Ceph
  status keeps answering, from the new active manager;
- **warnings (C3):** LXD's warnings listed; one acknowledged and reopened if there is one.

Each test reports OK or FAIL with what it saw; a failed one doesn't stop the others, but
the Ceph guard stops the run (the nested cloud's disks are on the outer Ceph). The app is
stopped afterwards; what the tests made inside the nested cloud goes with it
(``nested_cloud.py down``); an earlier run's project or container is cleared first.

Not covered, still the owner's (LIVE-TESTS): C1's ``stop`` mode and the toast, C3's
acknowledge, reopen and delete on a real warning (the nested cloud has none new), C4 with
a non-empty project, A3's banner, and every part that's about the page in a browser.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PROJECT, Guard, Stopped, ceph_guard  # noqa: E402
from lxd_api import exec_, req, wait  # noqa: E402
from nested_cloud import NET, STATE, VMS  # noqa: E402

PORT = 8014
B = f"http://127.0.0.1:{PORT}"
REPO = Path(__file__).resolve().parents[2]


class Fail(Exception):
    pass


def until(what: str, check: Callable[[], Any], timeout: float, every: float = 5) -> Any:
    """``check()`` until it returns something true, or Fail after ``timeout`` seconds."""
    end = time.monotonic() + timeout
    last: Any = None
    while time.monotonic() < end:
        guard.check()
        try:
            last = check()
            if last:
                return last
        except (httpx.HTTPError, ValueError, KeyError, TypeError, StopIteration):
            pass  # an answer mid-change (a member going, a manager failing over)
        time.sleep(every)
    raise Fail(f"{what}: not within {timeout:.0f} s (last: {str(last)[:200]})")


CLI: list[str] = []
ENV: dict[str, str] = {}


def mcui(*args: str, stdin: str = "") -> str:
    """The scratch app's own CLI (its config, its data directory)."""
    return subprocess.run(  # noqa: S603
        [*CLI, *args], input=stdin.encode(), env=ENV, cwd=REPO, check=True, capture_output=True
    ).stdout.decode()


def nested_only(out: Path) -> None:
    """The scratch app must manage the nested cloud and nothing else: its config pins the
    nested cluster's certificate (in ``out``), its first member's name, and the forward's
    address (review: a wrong --out would have pointed it at the real cluster)."""
    import tomllib

    lxd = tomllib.loads((out / "config.toml").read_text()).get("lxd", {})
    forwards = req("GET", f"/1.0/networks/{NET}/forwards")["metadata"]
    listen = {f.split("?")[0].rsplit("/", 1)[1] for f in forwards}
    hosts = {e.split("//", 1)[-1].rsplit(":", 1)[0] for e in lxd.get("endpoints", [])}
    cert = Path(lxd.get("server_cert", "/")).resolve()
    if (
        lxd.get("server_name") != VMS[0]
        or not hosts
        or not hosts <= listen
        or not cert.is_relative_to(out.resolve())
    ):
        raise SystemExit(f"{out}/config.toml isn't the nested cloud's: not starting")


def app(out: Path) -> tuple[subprocess.Popen[bytes], httpx.Client]:
    """A scratch app on the nested cloud, with a fresh data directory and admin."""
    nested_only(out)
    with socket.socket() as s:  # someone else's (an earlier run's?) app on the port
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            raise SystemExit(f"port {PORT} is in use: stop whatever is on it first")
    data = out / "app-data"
    shutil.rmtree(data, ignore_errors=True)
    data.mkdir(mode=0o700)
    # none of the caller's MCUI_* settings: they'd beat the nested config (review)
    clean = {k: v for k, v in os.environ.items() if not k.startswith("MCUI_")}
    ENV.clear()
    ENV.update(clean | {"MCUI_SERVER__DATA_DIR": str(data)})
    CLI[:] = [sys.executable, "-m", "mcui", "--config", str(out / "config.toml")]
    pw = f"nested-{secrets.token_hex(8)}"
    mcui("user", "add", "tester", "--role", "admin", "--password-stdin", stdin=pw)
    log = (out / "app.log").open("wb")
    proc = subprocess.Popen(  # noqa: S603
        [*CLI, "serve", "--port", str(PORT)], env=ENV, cwd=REPO, stdout=log, stderr=log
    )
    log.close()  # the child has its own copy
    try:
        c = httpx.Client(base_url=B, timeout=60)

        def answering() -> bool:
            if proc.poll() is not None:
                raise Fail(f"the app exited ({proc.returncode}): see {out}/app.log")
            return c.get("/api/health").status_code == 200

        until("the app answering", answering, 60, 1)
        r = c.post("/api/auth/login", json={"username": "tester", "password": pw})
        r.raise_for_status()
        c.headers["X-CSRF-Token"] = r.json().get("csrf", "")
    except BaseException:
        stop_app(proc)
        raise
    return proc, c


def stop_app(proc: subprocess.Popen[bytes]) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=10)


def members(c: httpx.Client) -> dict[str, str]:
    return {m["name"]: m["status"] for m in c.get("/api/cluster/members").json()}


def instance(c: httpx.Client, name: str) -> dict[str, Any]:
    r = c.get(f"/api/instances/default/{name}")
    r.raise_for_status()
    got: dict[str, Any] = r.json()
    return got


def ok(r: httpx.Response, what: str) -> Any:
    if r.status_code >= 300:
        raise Fail(f"{what}: HTTP {r.status_code} {r.text[:300]}")
    return r.json() if r.content else None


# --- the tests --------------------------------------------------------------------------


def t_members(c: httpx.Client) -> str:
    m = members(c)
    if sorted(m) != sorted(VMS) or set(m.values()) != {"Online"}:
        raise Fail(f"members: {m}")
    return "three members, all Online"


def t_projects(c: httpx.Client) -> str:
    for leftover in ("t-proj", "t-proj2"):  # an earlier run's, stopped halfway
        if c.get(f"/api/projects/{leftover}").status_code == 200:
            ok(c.delete(f"/api/projects/{leftover}"), f"delete the leftover {leftover}")
    ok(c.post("/api/projects", json={"name": "t-proj", "description": "a test",
                                     "config": {"limits.instances": "2"}}), "create")  # fmt: skip
    # a project user's grant must follow the rename (D88; the LXD bug below once kept it)
    if "pat\t" not in mcui("user", "list"):
        mcui(
            "user",
            "add",
            "pat",
            "--role",
            "project",
            "--password-stdin",
            stdin=secrets.token_hex(8),
        )
    mcui("user", "grant", "pat", "t-proj", "viewer")
    p = ok(c.get("/api/projects/t-proj"), "read")
    if p["config"].get("limits.instances") != "2":
        raise Fail(f"its limit: {p['config']}")
    edit = {"description": "changed", "config": {**p["config"], "limits.instances": "3"}}
    ok(c.put("/api/projects/t-proj", json=edit), "edit")
    p = ok(c.get("/api/projects/t-proj"), "read again")
    if p["description"] != "changed" or p["config"].get("limits.instances") != "3":
        raise Fail(f"after the edit: {p['description']!r}, {p['config']}")
    r = c.post("/api/projects/t-proj/rename", json={"name": "t-proj2"})
    # LXD 6.10.3 renames, then reports "Failed notifying cluster member … Not Found" (seen
    # with plain `lxc project rename` on the nested cluster): the app finishes the job and
    # answers with a warning
    got = ok(r, "rename") or {}
    lxd_bug = "warning" in got
    until("the renamed project", lambda: c.get("/api/projects/t-proj2").status_code == 200, 30, 1)
    if c.get("/api/projects/t-proj").status_code != 404:
        raise Fail("the old name is still there after the rename")
    if "t-proj2:viewer" not in mcui("user", "list"):
        raise Fail(f"pat's grant didn't follow the rename: {mcui('user', 'list')}")
    ok(c.delete("/api/projects/t-proj2"), "delete")
    names = until(
        "the project gone",
        lambda: "t-proj2" not in (n := [p["name"] for p in c.get("/api/projects").json()]) and n,
        30, 1,
    )  # fmt: skip
    note = f" (the rename's warning: {got['warning'][:80]})" if lxd_bug else ""
    return f"created, edited, renamed (the grant with it) and deleted ({len(names)} left){note}"


def t_evacuate(c: httpx.Client) -> str:
    target = VMS[1]
    if c.get("/api/instances/default/ct1").status_code == 200:  # an earlier run's
        ok(
            c.put("/api/instances/default/ct1/state", json={"action": "stop", "force": True}),
            "stop",
        )
        until("ct1 stopped", lambda: instance(c, "ct1").get("status") == "Stopped", 60, 2)
        ok(c.delete("/api/instances/default/ct1"), "delete the leftover ct1")
        until("ct1 gone", lambda: c.get("/api/instances/default/ct1").status_code == 404, 60, 2)
    body = {"name": "ct1", "project": "default", "target": target,
            "image": {"remote": "images", "alias": "alpine/3.22"}, "start": True}  # fmt: skip
    ok(c.post("/api/instances", json=body), "create ct1")
    until("ct1 running", lambda: instance(c, "ct1").get("status") == "Running", 300)
    if instance(c, "ct1").get("location") != target:
        raise Fail(f"ct1 isn't on {target}")
    ok(c.post(f"/api/cluster/members/{target}/evacuate", json={"mode": "migrate"}), "evacuate")
    try:
        until(f"{target} evacuated", lambda: members(c)[target] == "Evacuated", 300)
        moved = until(
            "ct1 running elsewhere",
            lambda: (
                (i := instance(c, "ct1"))["location"] != target and i["status"] == "Running" and i
            ),
            300,
        )
    finally:  # never leave a member evacuated, whatever happened
        ok(c.post(f"/api/cluster/members/{target}/restore", json={}), "restore")
    until(f"{target} online", lambda: members(c)[target] == "Online", 300)
    back = until(
        "ct1 back",
        lambda: (i := instance(c, "ct1"))["location"] == target and i["status"] == "Running",
        300,
    )
    stop = {"action": "stop", "force": True}
    ok(c.put("/api/instances/default/ct1/state", json=stop), "stop ct1")
    until("ct1 stopped", lambda: instance(c, "ct1").get("status") == "Stopped", 60, 2)
    ok(c.delete("/api/instances/default/ct1"), "delete ct1")
    return f"ct1 moved to {moved['location']} and back to {target}: {bool(back)}"


def t_offline(c: httpx.Client) -> str:
    vm = VMS[2]
    state = f"/1.0/instances/{vm}/state?project={PROJECT}"
    wait(req("PUT", state, json={"action": "stop", "force": True}))
    try:
        until(f"{vm} offline in the app", lambda: members(c)[vm] != "Online", 300)

        def alert() -> Any:
            return [
                a for a in c.get("/api/alerts").json()
                if a.get("rule") == "member_status" and a.get("subject") == vm
            ]  # fmt: skip

        fired = until("a member_status alert", alert, 300, 10)
        if fired[0].get("severity") != "critical":
            raise Fail(f"the alert is {fired[0].get('severity')}, not critical")
    finally:
        wait(req("PUT", state, json={"action": "start"}))
    until(f"{vm} online again", lambda: members(c)[vm] == "Online", 600, 10)
    until("the alert cleared", lambda: not alert(), 300, 10)
    title = str(fired[0].get("title", ""))[:60]
    return f'alert {fired[0].get("severity")} "{title}", cleared once back'


def active_mgr() -> str:
    rc, out, err = exec_(VMS[0], "microceph.ceph mgr stat -f json", project=PROJECT)
    if rc != 0:
        raise Fail(f"mgr stat: {err[-200:]}")
    return str(json.loads(out)["active_name"])


def t_mgr_failover(c: httpx.Client) -> str:
    before = until("Ceph status", lambda: (s := c.get("/api/ceph").json()).get("ok") and s, 120)
    active = active_mgr()
    rc, _, err = exec_(VMS[0], f"microceph.ceph mgr fail {active}", project=PROJECT)
    if rc != 0:
        raise Fail(f"mgr fail: {err[-200:]}")
    time.sleep(30)

    def fresh() -> Any:
        s = c.get("/api/ceph").json()
        return s.get("ok") and s.get("scraped_at", 0) > before.get("scraped_at", 0) + 25 and s

    after = until("Ceph status from the new manager", fresh, 240, 10)
    now = active_mgr()
    if now == active:
        raise Fail(f"the active manager didn't move ({active} → {now})")
    if after.get("mgr") == before.get("mgr"):
        raise Fail(f"the app still reads {after.get('mgr')}: not the new manager")
    return (
        f"failed {active}, now {now}; the app moved from {before.get('mgr')} to "
        f"{after.get('mgr')}, Ceph status OK ({after.get('health', {}).get('status', '')})"
    )


def t_warnings(c: httpx.Client) -> str:
    ws = ok(c.get("/api/warnings"), "list")
    new = [w for w in ws if w.get("status") == "new"]
    if not new:
        return f"{len(ws)} warnings, none new to acknowledge"
    w = new[0]
    ok(c.put(f"/api/warnings/{w['uuid']}", json={"status": "acknowledged"}), "acknowledge")
    until("acknowledged", lambda: any(
        x["uuid"] == w["uuid"] and x["status"] == "acknowledged"
        for x in c.get("/api/warnings").json()
    ), 30, 2)  # fmt: skip
    ok(c.put(f"/api/warnings/{w['uuid']}", json={"status": "new"}), "reopen")
    return f'{len(ws)} warnings; "{w.get("type", "")}" acknowledged and reopened'


TESTS = [
    ("members", t_members),
    ("projects (C4)", t_projects),
    ("evacuate and restore (C1, C2)", t_evacuate),
    ("a member offline (A3)", t_offline),
    ("Ceph manager failover (E2)", t_mgr_failover),
    ("warnings (C3)", t_warnings),
]
guard = Guard()


def main() -> int:
    global guard
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument(
        "--out", required=True, type=Path,
        help="the nested cloud's folder: private, outside the repo (keys, a config, app data)",
    )  # fmt: skip
    ap.add_argument("--only", nargs="*", help="run only these tests (by name prefix)")
    a = ap.parse_args()
    if a.out.resolve().is_relative_to(REPO) or a.out.stat().st_mode & 0o077:
        raise SystemExit("--out must be private (0700) and outside the repository")
    if STATE not in req("GET", f"/1.0/projects/{PROJECT}")["metadata"]["config"]:
        raise SystemExit("the nested cloud isn't up: `nested_cloud.py up` first")
    results: list[str] = []
    with ceph_guard() as guard:
        proc, c = app(a.out)
        try:
            for name, test in TESTS:
                if a.only and not any(name.startswith(o) for o in a.only):
                    continue
                t0 = time.monotonic()
                try:
                    guard.check()
                    line = f"OK   {name}: {test(c)}"
                except Stopped as e:  # the Ceph guard: no more tests, nothing more written
                    results.append(f"STOP {name}: {e}")
                    print(results[-1], flush=True)
                    break
                except Exception as e:  # noqa: BLE001 (one test's, said; the run goes on)
                    line = f"FAIL {name}: {type(e).__name__}: {e}"
                except SystemExit as e:
                    line = f"FAIL {name}: {e}"
                results.append(f"{line} ({time.monotonic() - t0:.0f} s)")
                print(results[-1], flush=True)
                if name == "members" and not line.startswith("OK"):
                    break  # not the nested cluster as built: nothing else runs on it
        finally:
            stop_app(proc)
    print("\n".join(results))
    return 0 if all(r.startswith("OK") for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
