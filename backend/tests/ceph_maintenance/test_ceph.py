"""Ceph maintenance (D110): running ``ceph`` with the app's own key, and the status page's API.

A fake ``ceph`` (a Python script, through ``MCUI_CEPH_COMMAND``) stands in for
ceph-common, so the real subprocess path is what's tested."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from mcui.ceph_maintenance import ceph as cc
from mcui.ceph_maintenance.ceph import Ceph, CephError, NotSetUp
from mcui.config import Settings
from mcui.main import create_app
from mcui.metrics.prom import parse
from mcui.services import build_services
from tests.conftest import fast_store
from tests.test_api import login

FAKE = r"""
import json, os, sys, time
from pathlib import Path
here = Path(__file__).parent  # settings beside it: the app passes ceph no environment of ours
args = sys.argv[1:]
with open(here / "calls.log", "a") as f:
    f.write(json.dumps(args) + "\n")
(here / "pid").write_text(str(os.getpid()))
leaked = sorted(k for k in os.environ if k.startswith(("MCUI_", "CEPH_", "FAKE")))
if leaked:
    print(f"leaked {leaked}", file=sys.stderr); sys.exit(9)
mode = (here / "mode").read_text() if (here / "mode").exists() else "ok"
if args == ["--version"]:
    print("ceph version 20.2.0 (69f84cc2651aa259a15bc192ddaabd3baba07489) tentacle (stable)")
    sys.exit(0)
if mode == "denied":
    print("Error EACCES: access denied", file=sys.stderr); sys.exit(13)
if mode == "unreachable":
    print("timed out", file=sys.stderr); sys.exit(1)
if mode == "garbage":
    print("not json"); sys.exit(0)
if mode == "slow":
    time.sleep(30)
if "--format" not in args:  # a change (C4): Ceph answers in words, on stderr
    cmd = args[args.index("--connect-timeout") + 2 :]
    said = here / ("do_" + "_".join(cmd).replace("/", "_") + ".txt")
    if said.exists() and said.read_text() == "FAIL":
        print("Error EACCES: access denied", file=sys.stderr); sys.exit(13)
    print("done " + " ".join(cmd), file=sys.stderr); sys.exit(0)
cmd = args[args.index("--connect-timeout") + 2 : args.index("--format")]
recorded = here / ("_".join(cmd).replace("/", "_") + ".json")  # a recorded answer, if any
if recorded.exists() and recorded.read_text() == "FAIL":
    print(f"Error EINVAL: {cmd} failed", file=sys.stderr); sys.exit(22)
elif recorded.exists() and recorded.read_text() == "HANG":
    time.sleep(60)
elif recorded.exists():
    print(recorded.read_text())
elif cmd == ["status"]:
    print(json.dumps({"fsid": "f-1", "health": {"status": "HEALTH_WARN"}}))
elif cmd == ["versions"]:
    print(json.dumps({"overall": {"ceph version 20.2.1 (x) tentacle (stable)": 9}}))
elif cmd == ["quiet"]:
    pass
else:
    print(f"Error EINVAL: unknown {cmd}", file=sys.stderr); sys.exit(22)
"""

KEY = "[client.mcui]\n\tkey = AQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA==\n"
MONS = (
    'ceph_mon_metadata{ceph_daemon="mon.b",public_addr="192.0.2.12",rank="1"} 1\n'
    'ceph_mon_metadata{ceph_daemon="mon.a",public_addr="192.0.2.11",rank="0"} 1\n'
    'ceph_mon_metadata{ceph_daemon="mon.c",public_addr="-o /tmp/x",rank="2"} 1\n'
)


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """A config dir with a private key, and the fake ceph on MCUI_CEPH_COMMAND."""
    script = tmp_path / "fake_ceph.py"
    script.write_text(FAKE)
    log = tmp_path / "calls.log"
    monkeypatch.setenv(cc.COMMAND_ENV, f"{sys.executable} {script}")
    cfg = tmp_path / "etc" / "config.toml"
    (cfg.parent / "ceph").mkdir(parents=True)
    cfg.write_text("")
    key = cfg.parent / "ceph" / "mcui.keyring"
    key.write_text(KEY)
    key.chmod(0o600)
    monkeypatch.setenv("MCUI_CONFIG", str(cfg))
    return SimpleNamespace(
        key=key,
        log=log,
        calls=lambda: _calls(log),
        mode=lambda m: (tmp_path / "mode").write_text(m),
        pid=lambda: int((tmp_path / "pid").read_text()),
    )


def _calls(log: Path) -> list[list[str]]:
    return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []


def mons() -> list[str]:
    return ["192.0.2.11", "192.0.2.12"]


def test_key_checked(tmp_path, monkeypatch):
    with pytest.raises(NotSetUp, match="without a config file"):
        cc.read_key(None)
    key = tmp_path / "mcui.keyring"
    with pytest.raises(NotSetUp, match="no key at"):
        cc.read_key(key)
    key.write_text(KEY)
    key.chmod(0o644)
    with pytest.raises(NotSetUp, match="chmod 600"):
        cc.read_key(key)
    key.chmod(0o600)
    assert cc.read_key(key).client == "client.mcui"
    key.write_text("[mon.]\n\tkey = x\n")
    with pytest.raises(NotSetUp, match=r"no \[client.<name>\]"):
        cc.read_key(key)
    # where it's looked for: beside the config in use, nowhere without one
    assert cc.keyring_path() is None
    monkeypatch.setenv("MCUI_CONFIG", "/etc/mcui/config.toml")
    assert cc.keyring_path() == Path("/etc/mcui/ceph/mcui.keyring")


def test_monitors_from_the_mgr_metrics():
    labels = [s.labels for s in parse(MONS).by_name("ceph_mon_metadata")]
    # rank order; an address that could pass as an option is dropped, never run
    assert cc.mon_addresses(labels) == ["192.0.2.11", "192.0.2.12"]
    assert cc.mon_addresses([{"public_addr": "[v2:192.0.2.1:3300/0,v1:192.0.2.1:6789/0]"}]) == [
        "[v2:192.0.2.1:3300/0,v1:192.0.2.1:6789/0]"
    ]


def test_command(monkeypatch):
    monkeypatch.delenv(cc.COMMAND_ENV, raising=False)
    assert cc.command() == ["ceph"]
    monkeypatch.setenv(cc.COMMAND_ENV, "limactl shell --workdir / ceph ceph")
    assert cc.command() == ["limactl", "shell", "--workdir", "/", "ceph", "ceph"]


async def test_runs_with_its_own_key_and_no_config(fake):
    c = Ceph(mons)
    assert await c.version() == "20.2.0 tentacle"
    assert (await c.run("status"))["fsid"] == "f-1"
    assert await c.run("quiet") is None
    argv = fake.calls()[-1]
    assert argv == [
        "-c", "/dev/null", "-n", "client.mcui", "-k", str(fake.key),
        "-m", "192.0.2.11,192.0.2.12", "--connect-timeout", "15", "quiet", "--format", "json",
    ]  # fmt: skip


async def test_failures(fake, monkeypatch):
    c = Ceph(mons)
    with pytest.raises(CephError, match="unknown") as e:
        await c.run("nope")
    assert e.value.code == "EINVAL"
    fake.mode("denied")
    with pytest.raises(CephError) as e:
        await c.run("status")
    assert e.value.code == "EACCES" and "access denied" in str(e.value)
    fake.mode("unreachable")
    with pytest.raises(CephError, match="couldn't reach the Ceph monitors within 15 s") as e:
        await c.run("status")
    assert e.value.code == "ETIMEDOUT"
    fake.mode("garbage")
    with pytest.raises(CephError, match="not JSON"):
        await c.run("status")
    with pytest.raises(NotSetUp, match="monitors' addresses"):
        await Ceph(lambda: []).run("status")
    monkeypatch.setenv(cc.COMMAND_ENV, "/nonexistent/ceph")
    with pytest.raises(NotSetUp, match="install ceph-common"):
        await c.version()
    monkeypatch.setenv(cc.COMMAND_ENV, "false")
    with pytest.raises(CephError, match="failed"):
        await c.version()


async def test_a_hung_ceph_is_killed(fake, monkeypatch):
    fake.mode("slow")
    c = Ceph(mons, timeout=-9)  # waits 1 s
    with pytest.raises(CephError, match="didn't answer"):
        await c.run("status")


def _app(tmp_path, exposition: str | None = MONS, on: bool = True, features=(), store=None):
    """The app with Ceph maintenance switched on (its Settings switch, D111), unless not."""
    store = store or fast_store()
    store.add_user("admin", "adminpw", "admin")
    store.add_user("pat", "patpw", "project")
    if on:
        store.set_setting("ceph_maintenance.enabled", True)
    settings = Settings(
        server={"data_dir": str(tmp_path), "secure_cookies": False},
        experimental={"features": list(features)},
    )
    services = build_services(settings, store=store)
    last = SimpleNamespace(ok=True, exposition=parse(exposition)) if exposition else None
    services.collector = SimpleNamespace(ceph_last=last)
    return create_app(services=services, static_dir=None)


async def _status(app, user="admin", pw="adminpw"):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        await login(c, user, pw)
        return await c.get("/api/ceph/maintenance/status")


async def test_status_connected(fake, tmp_path):
    r = (await _status(_app(tmp_path))).json()
    assert r["connected"] and r["error"] == ""
    assert r["keyring"] == {
        "path": str(fake.key),
        "ok": True,
        "client": "client.mcui",
        "problem": "",
    }
    assert r["client_version"] == "20.2.0 tentacle" and r["mons"] == 2
    assert r["cluster"] == {
        "fsid": "f-1",
        "health": "HEALTH_WARN",
        "versions": ["ceph version 20.2.1 (x) tentacle (stable)"],
    }
    assert "AQAA" not in json.dumps(r)  # the secret never leaves the server


async def test_status_says_whats_missing(fake, tmp_path, monkeypatch):
    fake.key.chmod(0o640)
    r = (await _status(_app(tmp_path))).json()
    assert not r["connected"] and "chmod 600" in r["keyring"]["problem"]
    assert r["client_version"]  # the command is checked even without a key
    fake.key.chmod(0o600)
    r = (await _status(_app(tmp_path, exposition=None))).json()
    assert not r["connected"] and "monitors' addresses" in r["error"] and r["mons"] == 0
    monkeypatch.setenv(cc.COMMAND_ENV, "/nonexistent/ceph")
    r = (await _status(_app(tmp_path))).json()
    assert "install ceph-common" in r["error"]


async def test_status_needs_a_cluster_role(fake, tmp_path):
    assert (await _status(_app(tmp_path), "pat", "patpw")).status_code == 403


def test_key_problems_named(tmp_path):
    """Review: an unreadable folder says so (not "no key", nor a 500 on Python 3.12); a
    link to some other key, or something too big, isn't used."""
    folder = tmp_path / "ceph"
    folder.mkdir()
    key = folder / "mcui.keyring"
    key.write_text(KEY)
    key.chmod(0o600)
    folder.chmod(0o000)
    try:
        with pytest.raises(NotSetUp, match="cannot read key file .*Permission denied"):
            cc.read_key(key)
    finally:
        folder.chmod(0o700)
    other = tmp_path / "admin.keyring"
    other.write_text(KEY)
    other.chmod(0o600)
    link = tmp_path / "link.keyring"
    link.symlink_to(other)
    with pytest.raises(NotSetUp, match="isn't a plain file"):
        cc.read_key(link)
    key.write_text(KEY + "#" * cc.MAX_KEYRING)
    with pytest.raises(NotSetUp, match="too big"):
        cc.read_key(key)


def test_a_bad_dev_command_is_named(monkeypatch):
    monkeypatch.setenv(cc.COMMAND_ENV, '"unbalanced')
    with pytest.raises(NotSetUp, match="doesn't parse"):
        cc.command()
    monkeypatch.setenv(cc.COMMAND_ENV, " ")
    with pytest.raises(NotSetUp, match="empty"):
        cc.command()


def test_hostnames_from_the_mgr_are_dropped():
    assert cc.mon_addresses(
        [{"public_addr": "mon.example.org"}, {"public_addr": "2001:db8::1"}]
    ) == ["2001:db8::1"]


async def test_ceph_gets_none_of_the_apps_environment(fake, monkeypatch):
    """Review: CEPH_ARGS would change what runs; MCUI_* may carry secrets."""
    monkeypatch.setenv("CEPH_ARGS", "--id admin")
    monkeypatch.setenv("MCUI_NOTIFY__SMTP_PASSWORD", "s3cret")
    assert (await Ceph(mons).run("status"))["fsid"] == "f-1"  # the fake exits 9 on a leak


async def test_a_cancelled_request_leaves_no_ceph_running(fake):
    """Review: a cancelled run kills its process, not only a timed-out one."""
    import asyncio
    import os

    fake.mode("slow")
    task = asyncio.create_task(Ceph(mons).run("status"))
    for _ in range(100):
        await asyncio.sleep(0.05)
        if (fake.log.parent / "pid").exists():
            break
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    with pytest.raises(ProcessLookupError):
        os.kill(fake.pid(), 0)


async def test_at_most_two_ceph_at_once(fake):
    import asyncio

    c = Ceph(mons)
    running = peak = 0
    real = c._exec_one

    async def counted(argv):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        try:
            return await real(argv)
        finally:
            running -= 1

    c._exec_one = counted  # type: ignore[method-assign]
    await asyncio.gather(*(c.run("status") for _ in range(6)))
    assert peak == cc.PARALLEL


async def test_status_is_shared_between_readers(fake, tmp_path):
    """Review: many readers (tabs, scripts) start one round of ceph, not one each."""
    import asyncio

    app = _app(tmp_path)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        await login(c, "admin", "adminpw")
        rs = await asyncio.gather(*(c.get("/api/ceph/maintenance/status") for _ in range(5)))
    assert all(r.json()["connected"] for r in rs)
    assert len(fake.calls()) == 3  # --version, status, versions: once
    assert rs[0].json()["command"] == "ceph (replaced for development)"


async def test_the_read_only_keys_rights_cover_every_read(fake, tmp_path):
    """`mgr 'allow r'` would also let the key apply balancer plans (lab, 2026-12-08), so
    the key names its manager commands one by one. Every command the pages run must be a
    known monitor read or a named manager read: a new one fails here until it's sorted
    (review)."""
    from tests.ceph_maintenance.test_capacity import _recorded

    _recorded(tmp_path, "real")
    app = _app(tmp_path)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        await login(c, "admin", "adminpw")
        r = (await c.get("/api/ceph/maintenance/status")).json()
        await c.get("/api/ceph/maintenance/health")
        await c.get("/api/ceph/maintenance/capacity")
    assert r["caps"] == cc.CAPS
    known = (*cc.MON_READS, *cc.MGR_READS)
    ran = set()
    for args in fake.calls():
        if args == ["--version"]:
            continue
        cmd = args[args.index("--connect-timeout") + 2 : args.index("--format")]
        ran.add(" ".join(cmd))
    assert len(ran) == 11 and "pg ls-by-pool lxd_remote" in ran  # all three pages' reads
    unsorted = [c for c in ran if not any(c == k or c.startswith(k + " ") for k in known)]
    assert unsorted == []
    assert cc.CAPS.startswith("mon 'allow r' mgr 'allow command \"osd df\", ")
    assert "allow r'" not in cc.CAPS.split("mgr")[1]  # never mgr 'allow r'


def test_the_guide_and_the_demo_give_the_same_rights():
    """The guide's commands and the demo are typed out: they must match the code (review)."""
    root = Path(__file__).parents[3]
    guide = (root / "docs/CEPH-MAINTENANCE.md").read_text()
    assert guide.count(cc.CAPS) == 2  # making the key, narrowing it
    assert guide.count(cc.ACT_CAPS) == 2  # the actions' key (C4): making it, updating it
    assert "allow r'" not in cc.ACT_CAPS.split("mgr")[1]  # its manager rights named too
    demo = (root / "frontend/src/pages/ceph/demo.ts").read_text()
    assert json.dumps(cc.CAPS)[1:-1] in demo
