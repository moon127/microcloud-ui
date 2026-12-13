"""Disaster recovery between two MicroClouds, through the app (owner, 2026-12-13: "yes to
all 3", D113): back up on cloud A, lose A, restore on cloud B, and check the data.

    .venv/bin/python scripts/live/nested_cloud.py up --cloud dr --listen <address> --out <dir>
    .venv/bin/python scripts/live/dr_tests.py --out <dir>
    .venv/bin/python scripts/live/nested_cloud.py down --cloud dr

Two scratch copies of the app, one per cloud (A on port 8015, B on 8016), each refusing a
config that isn't its nested cloud's. On A, through A's app: a container ``dr1`` with a
2 MiB random file, and a custom volume ``drvol`` attached to it with another; a backup of
each, downloaded from the app as a browser would. Then **A is lost** (its VM stopped hard),
and on B, through B's app: both backups imported, the volume attached to the restored
container, the container started, and both files read back and compared by SHA-256. The
time from losing A to the data checked on B is reported. A is started again at the end,
for ``down``.

The reported time runs from A's loss to the data checked on B: starting B's app and
waiting for B to be online included, moving the backups off site not (they travel over the
Mac's loopback).

Each step reports OK or FAIL with what it saw; the Ceph guard stops the run (both clouds'
disks are on the outer Ceph). What the test makes goes with ``nested_cloud.py down``; an
earlier run's leftovers on either cloud are removed first.

Not covered (D113's other parts, or the owner's): Kubernetes recovery across clouds (etcd
snapshots, claims); LXD's cluster links and replicators; a real two-site loss (A and B share
the outer cluster, its Ceph and network: "losing A" is a hard stop of its VM); Ceph-backed
clouds (both use ``local``); VMs (an Alpine container only); snapshots in a backup,
optimized storage, compression choices; big data (2 + 2 MiB); a target whose pool, network
or profiles differ (B is made by the same preseed); other roles than a cluster admin; the
page in a browser (the file dialog, upload progress, the toast).
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PROJECT, Guard, Stopped, ceph_guard  # noqa: E402
from lxd_api import exec_, req, wait  # noqa: E402
from nested_cloud import DR  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
POOL = "local"  # MicroCloud's local pool on each one-VM cloud
STREAMS = "/var/snap/lxd/common/lxd/cache"  # in the nested VM: LXD's image index cache
guard = Guard()


class Fail(Exception):
    pass


def until(what: str, check: Callable[[], Any], timeout: float, every: float = 3) -> Any:
    end = time.monotonic() + timeout
    last: Any = None
    while time.monotonic() < end:
        guard.check()
        try:
            last = check()
            if last:
                return last
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            pass
        time.sleep(every)
    raise Fail(f"{what}: not within {timeout:.0f} s (last: {str(last)[:200]})")


def ok(r: httpx.Response, what: str) -> Any:
    if r.status_code >= 300:
        raise Fail(f"{what}: HTTP {r.status_code} {r.text[:300]}")
    return r.json() if r.content and "json" in r.headers.get("content-type", "") else None


class App:
    """A scratch app on one of the DR clouds: its config checked, its own data directory,
    an admin signed in."""

    def __init__(self, folder: Path, port: int, vm: str, env: dict[str, str] | None = None) -> None:
        """``env``: settings for this run (``MCUI_…``), e.g. TLS and the public address;
        https is used when it names a certificate."""
        self.folder, self.port, self.vm = folder, port, vm
        lxd = tomllib.loads((folder / "config.toml").read_text()).get("lxd", {})
        forwards = req("GET", f"/1.0/networks/{DR.net}/forwards")["metadata"]
        listen = {f.split("?")[0].rsplit("/", 1)[1] for f in forwards}
        hosts = {e.split("//", 1)[-1].rsplit(":", 1)[0] for e in lxd.get("endpoints", [])}
        cert = Path(lxd.get("server_cert", "/")).resolve()
        if (
            lxd.get("server_name") != vm
            or not hosts
            or not hosts <= listen
            or not cert.is_relative_to(folder.resolve())
        ):
            raise SystemExit(f"{folder}/config.toml isn't {vm}'s cloud: not starting")
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                raise SystemExit(f"port {port} is in use: stop whatever is on it first")
        data = folder / "app-data"
        shutil.rmtree(data, ignore_errors=True)
        data.mkdir(mode=0o700)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("MCUI_")}
        self.env["MCUI_SERVER__DATA_DIR"] = str(data)
        self.env.update(env or {})
        scheme = "https" if "MCUI_SERVER__TLS_CERT" in self.env else "http"
        self.cli = [sys.executable, "-m", "mcui", "--config", str(folder / "config.toml")]
        pw = f"dr-{secrets.token_hex(8)}"
        subprocess.run(  # noqa: S603
            [*self.cli, "user", "add", "tester", "--role", "admin", "--password-stdin"],
            input=pw.encode(), env=self.env, cwd=REPO, check=True, capture_output=True,
        )  # fmt: skip
        log = (folder / "app.log").open("wb")
        self.proc = subprocess.Popen(  # noqa: S603
            [*self.cli, "serve", "--port", str(port)],
            env=self.env, cwd=REPO, stdout=log, stderr=log,
        )  # fmt: skip
        log.close()
        try:
            # https: its own certificate (made for the run) is the one trusted
            trust = self.env.get("MCUI_SERVER__TLS_CERT")
            self.c = httpx.Client(
                base_url=f"{scheme}://127.0.0.1:{port}", timeout=600, verify=trust or True
            )

            def answering() -> bool:
                if self.proc.poll() is not None:
                    raise Fail(f"the app exited: see {folder}/app.log")
                return self.c.get("/api/health").status_code == 200

            until(f"{vm}'s app answering", answering, 60, 1)
            r = self.c.post("/api/auth/login", json={"username": "tester", "password": pw})
            r.raise_for_status()
            self.c.headers["X-CSRF-Token"] = r.json().get("csrf", "")

            def online() -> bool:  # a cloud just restarted takes a minute or two (live)
                got = self.c.get("/api/cluster/members").json()
                return bool(got) and all(m["status"] == "Online" for m in got)

            until(f"{vm}'s cloud online", online, 600, 10)
        except BaseException:
            self.stop()
            raise

    def stop(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=10)

    def instance(self, name: str) -> dict[str, Any]:
        r = self.c.get(f"/api/instances/default/{name}")
        r.raise_for_status()
        got: dict[str, Any] = r.json()
        return got

    def gone(self, name: str) -> None:
        """An earlier run's ``name`` and ``drvol``, removed."""
        if self.c.get(f"/api/instances/default/{name}").status_code == 200:
            stop = {"action": "stop", "force": True}
            self.c.put(f"/api/instances/default/{name}/state", json=stop)
            until("stopped", lambda: self.instance(name)["status"] == "Stopped", 60)
            ok(self.c.delete(f"/api/instances/default/{name}"), f"delete the leftover {name}")
            path = f"/api/instances/default/{name}"
            until(f"{name} gone", lambda: self.c.get(path).status_code == 404, 60)
        drvol = f"/api/volumes/default/{POOL}/drvol"
        if self.c.get(drvol).status_code == 200:
            self.done(ok(self.c.delete(drvol), "delete the leftover drvol"), "delete drvol")
            until("drvol gone", lambda: self.c.get(drvol).status_code == 404, 60)

    def done(self, started: Any, what: str, timeout: float = 900) -> None:
        """Wait for the operation an app call started, as the browser does; Fail if it failed."""
        op = (started or {}).get("operation") or {}
        if not op.get("id"):
            return
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            guard.check()
            r = self.c.get(f"/api/operations/{op['id']}?wait=30")
            if r.status_code != 200:
                raise Fail(f"{what}: its operation: HTTP {r.status_code} {r.text[:200]}")
            got = r.json()
            if got.get("status") == "Success":
                return
            if got.get("status") in ("Failure", "Cancelled"):
                raise Fail(f"{what}: {got.get('err') or got.get('status')}")
            time.sleep(2)
        raise Fail(f"{what}: not done within {timeout:.0f} s")

    def upload(self, path: str, data: bytes) -> None:
        r = self.c.post(f"/api/instances/default/dr1/files/upload?path={path}", content=data)
        ok(r, f"upload {path}")

    def fetch(self, path: str) -> bytes:
        """``download`` for ``until``: empty while the file isn't readable yet."""
        try:
            return self.download(path)
        except Fail:
            return b""

    def download(self, path: str) -> bytes:
        r = self.c.get(f"/api/instances/default/dr1/files/download?path={path}")
        if r.status_code != 200:
            raise Fail(f"download {path}: HTTP {r.status_code}")
        return r.content

    def backup(self, base: str, name: str, out: Path) -> Path:
        """A backup made and downloaded through the app (``base``: the object's API path)."""
        # finished first: listed at once, a backup still being written downloads empty (live)
        self.done(ok(self.c.post(f"{base}/backups", json={"name": name}), "backup"), "backup")

        def listed() -> bool:
            got = self.c.get(f"{base}/backups").json()
            return any(str(b.get("name") if isinstance(b, dict) else b).endswith(name) for b in got)

        until(f"{name} listed", listed, 300, 3)
        path = out / f"{name}.tar.gz"
        with self.c.stream("GET", f"{base}/backups/{name}/export") as r, path.open("wb") as f:
            if r.status_code != 200:
                raise Fail(f"download {name}: HTTP {r.status_code}")
            for chunk in r.iter_bytes():
                f.write(chunk)
        return path


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def run(out: Path) -> list[str]:
    log: list[str] = []

    def step(line: str) -> None:
        log.append(line)
        print(line, flush=True)

    a_vm, b_vm = DR.clusters[0][0], DR.clusters[1][0]
    backups = out / "backups"
    shutil.rmtree(backups, ignore_errors=True)
    backups.mkdir(mode=0o700)
    a = App(DR.folder(out, DR.clusters[0]), 8015, a_vm)
    b: App | None = None
    try:
        a.gone("dr1")
        body = {"name": "dr1", "project": "default", "start": True,
                "image": {"remote": "images", "alias": "alpine/3.22"}}  # fmt: skip
        for attempt in range(3):
            try:
                a.done(ok(a.c.post("/api/instances", json=body), "create dr1 on A"), "create dr1")
                break
            except Fail as e:
                if "Failed getting image" not in str(e) or attempt == 2:
                    raise
                # LXD caches an empty image index it got while its network was down (a
                # restart, the test network's DNS dropping out) and keeps failing on it
                # (live, LXD 6.10.3): cleared, and said
                exec_(a_vm, f"find {STREAMS} -name '*.json' -size -10c -delete")
                step("OK   note: LXD's cached image index on A was empty: cleared, tried again")
                a.gone("dr1")
                time.sleep(10)
        until("dr1 running on A", lambda: a.instance("dr1")["status"] == "Running", 300)
        vol = {"name": "drvol", "pool": POOL, "project": "default"}
        a.done(ok(a.c.post("/api/volumes", json=vol), "create drvol on A"), "create drvol on A")
        attach = {"instance": "dr1", "device": "drvol", "path": "/mnt/vol"}
        att = a.c.post(f"/api/volumes/default/{POOL}/drvol/attach", json=attach)
        a.done(ok(att, "attach drvol"), "attach drvol")
        mnt = "/api/instances/default/dr1/files?path=/mnt/vol"
        until("drvol mounted", lambda: a.c.get(mnt).status_code == 200, 60)
        root, extra = secrets.token_bytes(2 << 20), secrets.token_bytes(2 << 20)
        a.upload("/root/data.bin", root)
        a.upload("/mnt/vol/data.bin", extra)
        if sha(a.download("/root/data.bin")) != sha(root):
            raise Fail("the file on A doesn't read back as written")
        if sha(a.download("/mnt/vol/data.bin")) != sha(extra):
            raise Fail("the volume's file on A doesn't read back as written")
        step(
            f"OK   on A: dr1, 2 MiB in /root and 2 MiB on drvol ({sha(root)[:8]}, {sha(extra)[:8]})"
        )
        t0 = time.monotonic()
        inst = a.backup("/api/instances/default/dr1", "drb1", backups)
        vbak = a.backup(f"/api/volumes/default/{POOL}/drvol", "drvb1", backups)
        sizes = f"{inst.stat().st_size >> 20} and {vbak.stat().st_size >> 20} MiB"
        step(f"OK   backed up, downloaded through A's app: {sizes} ({time.monotonic() - t0:.0f} s)")
        a.stop()
        wait(req("PUT", f"/1.0/instances/{a_vm}/state?project={PROJECT}",
                 json={"action": "stop", "force": True}))  # fmt: skip
        lost = time.monotonic()
        step("OK   A lost (its VM stopped hard)")
        b = App(DR.folder(out, DR.clusters[1]), 8016, b_vm)
        b.gone("dr1")
        url = f"/api/volumes/import?pool={POOL}&project=default&name=drvol"
        b.done(ok(b.c.post(url, content=vbak.read_bytes()), "import drvol"), "import drvol")
        drvol = f"/api/volumes/default/{POOL}/drvol"
        until("drvol on B", lambda: b.c.get(drvol).status_code == 200, 300)
        url = f"/api/instances/import?project=default&pool={POOL}"
        b.done(ok(b.c.post(url, content=inst.read_bytes()), "import dr1"), "import dr1")
        until("dr1 on B", lambda: b.c.get("/api/instances/default/dr1").status_code == 200, 300)
        devices = b.instance("dr1").get("devices", {})
        if "drvol" in devices:
            step("OK   the instance backup kept drvol's device: the imported volume is attached")
        else:  # said: it would be a change in what LXD's instance backups keep
            att = b.c.post(f"/api/volumes/default/{POOL}/drvol/attach", json=attach)
            b.done(ok(att, "attach on B"), "attach on B")
            step("OK   the instance backup lost drvol's device: attached again")
        start = ok(b.c.put("/api/instances/default/dr1/state", json={"action": "start"}), "start")
        b.done(start, "start dr1 on B")
        until("dr1 running on B", lambda: b.instance("dr1")["status"] == "Running", 300)
        got_root = until("the /root file on B", lambda: b.fetch("/root/data.bin"), 120)
        got_extra = until("the volume's file on B", lambda: b.fetch("/mnt/vol/data.bin"), 120)
        if sha(got_root) != sha(root) or sha(got_extra) != sha(extra):
            raise Fail("the data on B isn't what A had")
        took = time.monotonic() - lost
        step(f"OK   restored on B through its app, files identical; lost to checked {took:.0f} s")
    except (Fail, Stopped, httpx.HTTPError) as e:
        step(f"FAIL {type(e).__name__}: {e}")
    finally:
        a.stop()
        if b is not None:
            b.stop()
        with contextlib.suppress(SystemExit):  # A back, for ``down``
            start = {"action": "start"}
            wait(req("PUT", f"/1.0/instances/{a_vm}/state?project={PROJECT}", json=start))
        shutil.rmtree(backups, ignore_errors=True)
    return log


def main() -> int:
    global guard
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--out", required=True, type=Path, help="the DR clouds' folder")
    a = ap.parse_args()
    if not a.out.is_dir() or a.out.resolve().is_relative_to(REPO) or a.out.stat().st_mode & 0o077:
        raise SystemExit("--out must be private (0700) and outside the repository")
    if DR.state not in req("GET", f"/1.0/projects/{PROJECT}")["metadata"]["config"]:
        raise SystemExit("the DR clouds aren't up: `nested_cloud.py up --cloud dr` first")
    with ceph_guard() as guard:
        log = run(a.out)
    return 0 if log and all(line.startswith("OK") for line in log) else 1


if __name__ == "__main__":
    sys.exit(main())
