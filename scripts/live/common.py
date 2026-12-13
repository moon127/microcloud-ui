"""What the live checks that touch the test cloud share (D113): Ceph's fullness and a guard,
the test project's limits raised for a run and put back, and leftovers removed.

Addresses come from the dev config (``scripts/lxd_api.py`` reads it), never the repo:
Ceph's numbers from the active manager's metrics, where the app reads them (``[ceph]
mgr_endpoints``, else each member's address on ``mgr_port``). Importing this connects to
nothing; each helper does when called.
"""

from __future__ import annotations

import contextlib
import re
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lxd_api import _cfg, req, wait  # noqa: E402  (scripts/ on the path, as lxd_api says)

PROJECT = "mcui-test"
GUARD = 87.5  # % of any OSD: stop the run (ceiling 88%, CLAUDE.md)
START_BELOW = 80.0  # % of any OSD: don't start a run above this
BLIND = 6  # guard reads in a row with no answer (two minutes): stop, it can't see

# one OSD's figure, whatever other labels a Ceph release adds
_OSD = r'^{}\{{[^}}]*ceph_daemon="(osd\.\d+)"[^}}]*\}} (\S+)'


class Stopped(SystemExit):
    """The run was stopped (the Ceph guard)."""


def mgr_urls() -> list[str]:
    ceph = _cfg.ceph
    if ceph.mgr_endpoints:
        return [f"{e.rstrip('/')}/metrics" for e in ceph.mgr_endpoints]
    hosts = [urlsplit(str(m.get("url", ""))).hostname for m in members()]
    if not any(hosts) and _cfg.lxd is not None:
        hosts = [urlsplit(e).hostname for e in _cfg.lxd.endpoints]
    return [f"http://{h}:{ceph.mgr_port}/metrics" for h in hosts if h]


def osd_max() -> float:
    """The fullest OSD, in %, from the active Ceph manager's metrics."""
    for url in mgr_urls():
        try:
            text = httpx.get(url, timeout=10).text
        except httpx.HTTPError:
            continue
        used = dict(re.findall(_OSD.format("ceph_osd_stat_bytes_used"), text, re.M))
        size = dict(re.findall(_OSD.format("ceph_osd_stat_bytes"), text, re.M))
        pct = [100 * float(used[d]) / float(size[d]) for d in used if float(size.get(d, 0)) > 0]
        if pct:  # a standby manager answers with no OSD figures
            return max(pct)
    raise SystemExit("no Ceph manager answered with OSD figures")


class Guard:
    """Watches Ceph from a thread while a run goes on. ``stopped`` says why it stopped the
    run ("" while it hasn't); ``check()`` raises Stopped once it has."""

    def __init__(self) -> None:
        self.stopped = ""

    def check(self) -> None:
        if self.stopped:
            raise Stopped(f"stopped: {self.stopped}")


@contextlib.contextmanager
def ceph_guard(every: float = 20) -> Iterator[Guard]:
    """Refuse to start above START_BELOW; while running, stop the run above GUARD, or once
    the managers haven't answered for BLIND reads in a row."""
    now = osd_max()
    if now > START_BELOW:
        raise SystemExit(f"OSDs at {now:.1f}%, over {START_BELOW}%: not starting")
    print(f"Ceph: fullest OSD {now:.1f}%", flush=True)
    guard = Guard()
    done = threading.Event()

    def watch() -> None:
        missed = 0
        while not done.wait(every):
            try:
                pct = osd_max()
                missed = 0
            except SystemExit:
                missed += 1  # a manager failing over: look again, a few times
                if missed >= BLIND:
                    guard.stopped = "Ceph's metrics haven't answered for two minutes"
                    return
                continue
            if pct > GUARD:
                guard.stopped = f"an OSD at {pct:.1f}%, over {GUARD}%"
                return

    t = threading.Thread(target=watch, daemon=True)
    t.start()
    try:
        yield guard
    finally:
        done.set()
        t.join(timeout=every + 15)


def wait_guarded(j: Any, guard: Guard) -> Any:
    """``wait(j)``, a few seconds at a time: if the guard stops the run meanwhile, the
    operation is cancelled (an image pull or a create writing to Ceph) and Stopped raised."""
    if j.get("type") != "async":
        return j
    while True:
        # polled, not /wait?timeout=: LXD answers that with an error while it's running (live)
        w = req("GET", j["operation"])
        status = w["metadata"]["status"]
        if status == "Success":
            return w
        if status in ("Failure", "Cancelled"):
            raise SystemExit(f"operation failed: {w['metadata'].get('err')}")
        if guard.stopped:
            with contextlib.suppress(SystemExit):
                req("DELETE", j["operation"])
            guard.check()
        time.sleep(3)


@contextlib.contextmanager
def raised_limits(cleanup: Callable[[], None], **limits: str) -> Iterator[None]:
    """The test project's ``limits.*`` raised for the run (keys as ``virtual_machines="1"``
    for ``limits.virtual-machines``); afterwards, ``cleanup()`` first (what the run made
    still counts against the limits: live), then the old limits put back. Any failure of
    either is said loudly, with what to do by hand, rather than lost."""
    p = req("GET", f"/1.0/projects/{PROJECT}")["metadata"]
    before = dict(p["config"])
    raised = {f"limits.{k.replace('_', '-')}": v for k, v in limits.items()}
    body = {"config": before | raised, "description": p.get("description", "")}
    req("PUT", f"/1.0/projects/{PROJECT}", json=body)
    print("limits raised:", ", ".join(f"{k}={v}" for k, v in raised.items()), flush=True)
    try:
        yield
    finally:
        cleaned = True
        try:
            cleanup()
        except BaseException as e:  # noqa: BLE001 (said, then the limits all the same)
            cleaned = False
            print(f"CLEAN-UP FAILED ({type(e).__name__}: {e}): leftovers in {PROJECT}")
        try:
            now = req("GET", f"/1.0/projects/{PROJECT}")["metadata"]
            back = {"config": before, "description": now.get("description", "")}
            req("PUT", f"/1.0/projects/{PROJECT}", json=back)
            print("limits put back")
        except BaseException as e:
            old = {k: before[k] for k in raised if k in before}
            new = [k for k in raised if k not in before]
            print(
                f"LIMITS NOT PUT BACK ({type(e).__name__}: {e}): "
                + ("remove the run's leftovers, then " if not cleaned else "")
                + f"set {old}"
                + (f" and unset {new}" if new else "")
                + f" on {PROJECT} by hand"
            )
            raise


def images() -> set[str]:
    """The test project's images (fingerprints), to remove what a run pulled."""
    features = req("GET", f"/1.0/projects/{PROJECT}")["metadata"]["config"]
    if features.get("features.images") != "true":  # else this lists the default project's
        raise SystemExit(f"{PROJECT} has no image store of its own: not touching images")
    urls = req("GET", f"/1.0/images?project={PROJECT}")["metadata"]
    return {u.split("?")[0].rsplit("/", 1)[1] for u in urls}


def delete_instance(name: str) -> None:
    """Stop (forcefully) and delete ``name`` in the test project, if it's there."""
    # listed as "/1.0/instances/<name>?project=…" (live: matching the bare path missed it)
    got = {u.split("?")[0] for u in req("GET", f"/1.0/instances?project={PROJECT}")["metadata"]}
    if f"/1.0/instances/{name}" not in got:
        return
    with contextlib.suppress(SystemExit):
        stop = {"action": "stop", "force": True}
        wait(req("PUT", f"/1.0/instances/{name}/state?project={PROJECT}", json=stop))
    wait(req("DELETE", f"/1.0/instances/{name}?project={PROJECT}"))


def delete_images(keep: set[str]) -> None:
    """Every image the run pulled (not in ``keep``); each tried, failures said at the end."""
    failed = []
    for f in images() - keep:
        try:
            wait(req("DELETE", f"/1.0/images/{f}?project={PROJECT}"))
        except SystemExit as e:
            failed.append(f"{f[:12]}: {e}")
    if failed:
        raise SystemExit("images not deleted: " + "; ".join(failed))


def members() -> list[dict[str, Any]]:
    return list(req("GET", "/1.0/cluster/members?recursion=1")["metadata"])
