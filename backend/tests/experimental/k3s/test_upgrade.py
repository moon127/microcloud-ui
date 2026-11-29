"""Upgrading a k3s cluster (D102, K2): what's offered, and the rolling upgrade after an
etcd snapshot (against a fake LXD and k3s)."""

import asyncio

import httpx
import pytest

from mcui.api.deps import CSRF_HEADER
from mcui.experimental.k3s import nodes
from mcui.experimental.k3s.service import K3s, Problem
from mcui.lxd.client import LXDError
from mcui.main import create_app
from tests.conftest import fast_store
from tests.experimental.k3s.test_k3s import FakeOps, finish, spec, svc  # noqa: F401
from tests.test_api import client, login

CHANNELS = {
    "stable": "v1.37.4+k3s1",
    "latest": "v1.39.0+k3s1",
    "v1.36": "v1.36.9+k3s1",
    "v1.37": "v1.37.4+k3s1",
    "v1.38": "v1.38.2+k3s1",
    "v1.39": "v1.39.0+k3s1",
    "v1.30": "v1.30.9+k3s1",
}


class FakeHttp:
    def __init__(self, channels=CHANNELS):
        self.channels, self.calls = channels, 0

    async def get(self, url, timeout=None):
        self.calls += 1
        data = [{"name": k, "latest": v} for k, v in self.channels.items()]
        return httpx.Response(200, json={"data": data})


def k3s_with(ops, http=None):
    store = fast_store()
    return K3s(store, lambda: ops, poll=0, http=http or FakeHttp()), store


async def ready(k, n=3):
    await k.create("web", spec(n), "admin")
    await finish(k)
    assert k.row("web")["state"] == "ready"


def test_what_is_offered():
    rel = [*CHANNELS.values(), "v1.37.2+k3s2", "nope", "v1.38.1+k3s1"]
    # the newest of its own minor, and of the next: never skipping one
    assert nodes.upgrades("v1.37.2+k3s1", rel) == ["v1.37.4+k3s1", "v1.38.2+k3s1"]
    assert nodes.upgrades("v1.37.4+k3s1", rel) == ["v1.38.2+k3s1"]
    assert nodes.upgrades("v1.39.0+k3s1", rel) == []
    assert nodes.upgrades("v1.37.2+k3s1", ["v1.37.2+k3s2"]) == ["v1.37.2+k3s2"]
    assert nodes.upgrades("odd", rel) == []
    assert nodes.version_key("v1.38.2+k3s1") == (38, 2, 1)
    assert nodes.snapshot_name("v1.38.2+k3s1") == "mcui-before-v1-38-2-k3s1"
    script = nodes.install_script("v1.38.2+k3s1", upgrade=True)
    assert "systemctl restart k3s" in script and "enable --now" not in script
    assert "sha256sum -c" in script
    assert nodes.drain_script("dev-1; reboot") == (
        "k3s kubectl drain 'dev-1; reboot' --ignore-daemonsets --delete-emptydir-data "
        "--timeout=300s"
    )


async def test_rolling_upgrade_of_three():
    ops = FakeOps()
    k, store = k3s_with(ops)
    await ready(k)
    st = await k.status("web")
    assert st["upgrades"] == []  # the channels are asked in the background, not waited on
    await k._refresh
    k._status.clear()
    st = await k.status("web")
    assert st["upgrades"] == ["v1.37.4+k3s1", "v1.38.2+k3s1"]
    ops.scripts.clear()
    await k.upgrade("web", "v1.38.2+k3s1", "alice")
    assert k.row("web")["state"] == "upgrading"
    assert (await k.status("web"))["upgrades"] == []  # none while one runs
    with pytest.raises(Problem, match="busy"):
        await k.upgrade("web", "v1.38.2+k3s1", "alice")
    with pytest.raises(Problem, match="upgrading: wait"):
        await k.delete("web", True, "alice")
    await finish(k)
    row = k.row("web")
    assert row["state"] == "ready" and row["error"] == "" and row["version"] == "v1.38.2+k3s1"
    assert "mcui-before-v1-38-2-k3s1" in row["note"]
    assert ops.versions == {n: "v1.38.2+k3s1" for n in ("dev-1", "dev-2", "dev-3")}
    order = []
    for sc in ops.scripts:
        words = sc.split()
        if "etcd-snapshot save" in sc:
            order.append("snapshot")
        elif words[:3] in (["k3s", "kubectl", "drain"], ["k3s", "kubectl", "uncordon"]):
            order.append(f"{words[2]} {words[3]}")
        elif "systemctl restart k3s" in sc:
            order.append("upgrade")
    # the snapshot first; then each node: drained, upgraded, uncordoned
    assert order == ["snapshot"] + [
        x for n in ("dev-1", "dev-2", "dev-3") for x in (f"drain {n}", "upgrade", f"uncordon {n}")
    ]
    detail = [e for e in store.audit_entries() if e["action"] == "k3s.upgrade"][0]
    assert detail["username"] == "alice"


async def test_one_node_isnt_drained_and_bad_versions_are_refused():
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await ready(k, 1)
    for bad, says in [
        ("v1.39.0+k3s1", "isn't an upgrade"),  # skips a minor
        ("v1.36.9+k3s1", "isn't an upgrade"),  # older
        ("v1.37.2+k3s1; reboot", "isn't an upgrade"),
    ]:
        with pytest.raises(Problem, match=says):
            await k.upgrade("web", bad, "alice")
    with pytest.raises(Problem, match="no cluster"):
        await k.upgrade("nope", "v1.37.4+k3s1", "alice")
    await k.upgrade("web", "v1.37.4+k3s1", "alice")
    await finish(k)
    assert k.row("web")["version"] == "v1.37.4+k3s1"
    assert not [s for s in ops.scripts if "drain" in s or "uncordon" in s]


async def test_a_node_that_fails_stops_it_and_a_rerun_carries_on():
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await ready(k)
    ops.fail_upgrade = {"dev-2"}
    await k.upgrade("web", "v1.38.2+k3s1", "alice")
    await finish(k)
    row = k.row("web")
    assert row["state"] == "ready" and row["version"] == "v1.37.2+k3s1"
    assert "stopped at dev-2" in row["error"] and "checksum" in row["error"]
    assert ops.versions == {
        "dev-1": "v1.38.2+k3s1",
        "dev-2": "v1.37.2+k3s1",
        "dev-3": "v1.37.2+k3s1",
    }
    # again: dev-1 is done already, so it isn't drained or upgraded again
    ops.fail_upgrade = set()
    ops.scripts.clear()
    await k.upgrade("web", "v1.38.2+k3s1", "alice")
    await finish(k)
    assert k.row("web")["version"] == "v1.38.2+k3s1" and k.row("web")["error"] == ""
    assert not [s for s in ops.scripts if "dev-1" in s and "drain" in s]


async def test_a_drain_that_fails_is_undone():
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await ready(k)
    ops.fail_drain = {"dev-1"}
    await k.upgrade("web", "v1.37.4+k3s1", "alice")
    await finish(k)
    assert "disruption budget" in k.row("web")["error"]
    assert ops.scripts[-1] == nodes.uncordon_script("dev-1")
    assert ops.versions["dev-1"] == "v1.37.2+k3s1"


async def test_a_node_not_back_in_time():
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await ready(k, 1)
    k.deadlines["ready"] = -1
    real = ops.exec

    async def stuck(project, name, script, timeout=900):
        rc, out, err = await real(project, name, script, timeout)
        if "systemctl restart k3s" in script:
            ops.versions[name] = "v1.37.2+k3s1"  # still the old one
        return rc, out, err

    ops.exec = stuck
    await k.upgrade("web", "v1.37.4+k3s1", "alice")
    await finish(k)
    assert "not Ready on v1.37.4+k3s1 in time: dev-1" in k.row("web")["error"]


async def test_a_restart_mid_upgrade_and_channels_offline():
    ops = FakeOps()
    k, store = k3s_with(ops)
    await ready(k, 1)
    k._set("web", state="upgrading")
    k2 = K3s(store, lambda: ops, poll=0)  # the app started again
    row = k2.row("web")
    assert row["state"] == "ready" and "interrupted by a restart" in row["error"]
    # without the channels: the default only, nothing offered
    assert await k2.channels() == {"stable": nodes.DEFAULT_VERSION}
    assert (await k2.status("web"))["upgrades"] == []

    class Offline:
        calls = 0

        async def get(self, url, timeout=None):
            Offline.calls += 1
            raise httpx.ConnectError("offline")

    k3 = K3s(store, lambda: ops, poll=0, http=Offline())
    for _ in range(3):
        assert await k3.channels() == {"stable": nodes.DEFAULT_VERSION}
    assert Offline.calls == 1


async def test_upgrade_route(svc):  # noqa: F811
    app = create_app(services=svc, static_dir=None)
    ops = FakeOps()
    k = svc.experimental["k3s"]
    k.ops = lambda: ops
    k.poll = 0
    k.http = FakeHttp()
    await k.create("web", spec(1), "admin")
    await finish(k)
    await k.channels()
    url = "/api/experimental/k3s/projects/web/cluster/upgrade"
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        got = (await c.get("/api/experimental/k3s/projects/web/cluster")).json()["cluster"]
        assert got["upgrades"] == ["v1.37.4+k3s1", "v1.38.2+k3s1"]
        r = await c.post(url, json={"version": "v1.37.4+k3s1"}, headers=h)
        assert r.status_code == 403
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        r = await c.post(url, json={"version": "v1.39.0+k3s1"}, headers=h)
        assert r.status_code == 409 and "one minor at a time" in r.text
        r = await c.post(url, json={"version": "v1.37.4+k3s1"}, headers=h)
        assert r.json() == {"status": "upgrading"}
        await finish(k)
        v = (await c.get("/api/experimental/k3s/versions")).json()
        assert v["default"] == "v1.37.4+k3s1" and "v1.30" not in v["channels"]
    assert k.row("web")["version"] == "v1.37.4+k3s1"


# --- the review's cases (D102, K2) -------------------------------------------------------


async def test_after_a_partial_upgrade_only_its_target_never_back():
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await ready(k)
    await k.channels()
    ops.fail_upgrade = {"dev-2"}
    await k.upgrade("web", "v1.38.2+k3s1", "alice")
    await finish(k)
    row = k.row("web")
    assert "upgrade to v1.38.2+k3s1 again to carry on" in row["error"]
    # the older patch would take dev-1 back a minor: not offered, refused
    assert (await k.status("web"))["upgrades"] == ["v1.38.2+k3s1"]
    ops.ran.clear()
    with pytest.raises(Problem, match="isn't an upgrade"):
        await k.upgrade("web", "v1.37.4+k3s1", "alice")
    assert not [s for n, s in ops.ran if "restart k3s" in s]
    # and even if offered (a row edited by hand), a node newer than it refuses it
    k._set("web", upgrade_to="")
    with pytest.raises(Problem, match="dev-1 runs v1.38.2\\+k3s1 already"):
        await k.upgrade("web", "v1.37.4+k3s1", "alice")
    k._set("web", upgrade_to="v1.38.2+k3s1")
    ops.fail_upgrade = set()
    await k.upgrade("web", "v1.38.2+k3s1", "alice")
    await finish(k)
    row = k.row("web")
    assert row["version"] == "v1.38.2+k3s1" and row["upgrade_to"] == "" and not row["error"]
    k._status.clear()
    assert (await k.status("web"))["upgrades"] == ["v1.39.0+k3s1"]  # the next minor now


async def test_no_node_left_cordoned():
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await ready(k)
    await k.channels()
    ops.fail_upgrade = {"dev-2"}
    await k.upgrade("web", "v1.38.2+k3s1", "alice")
    await finish(k)
    assert ops.cordoned == set()  # dev-2 drained, failed, uncordoned
    # one done whose uncordon never happened (a restart in between): uncordoned on a rerun
    ops.fail_upgrade = set()
    ops.cordoned = {"dev-1"}
    ops.ran.clear()
    await k.upgrade("web", "v1.38.2+k3s1", "alice")
    await finish(k)
    assert ops.cordoned == set()
    assert not [s for n, s in ops.ran if n == "dev-1" and "restart k3s" in s]
    # each script on its own node, and the uncordon after the wait
    seq = [(n, s.split()[2] if s.startswith("k3s kubectl") else s[:20]) for n, s in ops.ran]
    i = seq.index(("dev-3", "drain"))
    assert [x for x in seq[i:] if x[1] != "get"] == [
        ("dev-3", "drain"),
        ("dev-3", "set -euo pipefail\nca"),
        ("dev-3", "uncordon"),
    ]


async def test_a_failed_snapshot_changes_nothing():
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await ready(k)
    await k.channels()
    ops.fail_snapshot = True
    await k.upgrade("web", "v1.37.4+k3s1", "alice")
    await finish(k)
    row = k.row("web")
    assert row["state"] == "ready" and "snapshot before the upgrade" in row["error"]
    assert "Nothing was changed" in row["error"] and "is on" not in row["error"]
    assert row["upgrade_to"] == "" and set(ops.versions.values()) == {"v1.37.2+k3s1"}


async def test_the_snapshot_named_as_k3s_names_it():
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await ready(k, 1)
    await k.channels()
    await k.upgrade("web", "v1.37.4+k3s1", "alice")
    await finish(k)
    assert "mcui-before-v1-37-4-k3s1-dev-1-1795934298 on dev-1" in k.row("web")["note"]


async def test_two_at_once_and_with_a_delete():
    """The checks and the start with no await between them (D102 review)."""
    gate = asyncio.Event()

    class Slow(FakeHttp):
        async def get(self, url, timeout=None):
            await gate.wait()
            return await super().get(url, timeout)

    ops = FakeOps()
    k, store = k3s_with(ops, http=Slow())
    await ready(k, 1)
    tries = [
        asyncio.create_task(k.upgrade("web", "v1.37.4+k3s1", "a")),
        asyncio.create_task(k.upgrade("web", "v1.37.4+k3s1", "b")),
    ]
    await asyncio.sleep(0)
    gate.set()
    got = await asyncio.gather(*tries, return_exceptions=True)
    assert sum(isinstance(g, Problem) for g in got) == 1
    await finish(k)
    assert k.row("web")["version"] == "v1.37.4+k3s1"
    assert [e["action"] for e in store.audit_entries()].count("k3s.upgrade") == 1
    # a delete while an upgrade waits on the channels: the upgrade then refuses
    gate.clear()
    k._channels["at"] = None
    up = asyncio.create_task(k.upgrade("web", "v1.38.2+k3s1", "a"))
    await asyncio.sleep(0)
    await k.delete("web", True, "c")
    gate.set()
    with pytest.raises(Problem, match="busy|no cluster"):  # never alongside it
        await up
    await finish(k)
    assert k.row("web") is None


async def test_something_unexpected_leaves_it_ready():
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await ready(k, 1)
    await k.channels()
    real = ops.exec

    async def broken(project, name, script, timeout=900):
        if "restart k3s" in script:
            raise httpx.ReadError("connection reset")
        return await real(project, name, script, timeout)

    ops.exec = broken
    await k.upgrade("web", "v1.37.4+k3s1", "alice")
    await finish(k)
    row = k.row("web")
    assert row["state"] == "ready" and "connection reset" in row["error"]
    # LXD gone: refused at once, not a job that fails the cluster
    k.ops = lambda: None
    with pytest.raises(Problem, match="not configured"):
        await k.upgrade("web", "v1.37.4+k3s1", "alice")


async def test_channels_asked_once_at_a_time_and_backed_off():
    class Counting(FakeHttp):
        async def get(self, url, timeout=None):
            await asyncio.sleep(0)
            return await super().get(url, timeout)

    http = Counting()
    k, _ = k3s_with(FakeOps(), http=http)
    await asyncio.gather(*(k.channels() for _ in range(5)))
    assert http.calls == 1

    class Odd:
        def __init__(self, answer):
            self.answer, self.calls = answer, 0

        async def get(self, url, timeout=None):
            self.calls += 1
            if self.answer is None:
                return httpx.Response(503, text="busy")
            return httpx.Response(200, json=self.answer)

    for answer in ({"data": []}, {}, None):
        odd = Odd(answer)
        k2, _ = k3s_with(FakeOps(), http=odd)
        for _ in range(3):
            assert await k2.channels() == {"stable": nodes.DEFAULT_VERSION}
        assert odd.calls == 1  # backed off, not asked on every page load


async def test_each_node_out_of_the_api_load_balancer_while_it_restarts():
    """LXD's OVN load balancers have no health checks: 6 s of refusals live, before."""
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await k.create("web", spec(3, api_address="198.51.100.20"), "admin")
    await finish(k)
    await k.channels()
    real = ops.exec
    seen = []

    async def watch(project, name, script, timeout=900):
        if "restart k3s" in script:
            seen.append((name, ops.lb_history[-1]))  # what the LB sent to, as it restarted
        return await real(project, name, script, timeout)

    ops.exec = watch
    await k.upgrade("web", "v1.37.4+k3s1", "alice")
    await finish(k)
    assert seen == [
        ("dev-1", ["dev-2", "dev-3"]),
        ("dev-2", ["dev-1", "dev-3"]),
        ("dev-3", ["dev-1", "dev-2"]),
    ]
    assert ops.lb_history[-1] == ["dev-1", "dev-2", "dev-3"]  # all back at the end
    # a node that fails: back in the load balancer too, like its uncordon
    ops.lb_history.clear()
    ops.fail_upgrade = {"dev-2"}
    await k.upgrade("web", "v1.38.2+k3s1", "alice")
    await finish(k)
    assert ops.lb_history[-1] == ["dev-1", "dev-2", "dev-3"]
    # one node, or no load balancer: left alone
    ops2 = FakeOps()
    k2, _ = k3s_with(ops2)
    await ready(k2)  # three nodes, no API address
    await k2.channels()
    await k2.upgrade("web", "v1.37.4+k3s1", "alice")
    await finish(k2)
    assert ops2.lb_history == []


async def test_taking_a_node_out_of_the_load_balancer_failing():
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await k.create("web", spec(3, api_address="198.51.100.20"), "admin")
    await finish(k)
    await k.channels()
    ops.fail_lb_update = True
    await k.upgrade("web", "v1.37.4+k3s1", "alice")
    await finish(k)
    row = k.row("web")
    # taking the first out failed: stopped there, nothing upgraded, nothing cordoned
    assert "load balancer busy" in row["error"] and set(ops.versions.values()) == {"v1.37.2+k3s1"}
    assert ops.cordoned == set()


async def test_an_info_alert_while_an_upgrade_is_available():
    http = FakeHttp()
    ops = FakeOps()
    k, _ = k3s_with(ops, http=http)
    assert await k.alerts(None) == [] and http.calls == 0  # no cluster: not even asked
    await ready(k, 1)
    assert await k.alerts(None) == []  # the releases asked for in the background
    await k._refresh
    [a] = await k.alerts(None)
    assert a.key == "experimental:k3s:web" and a.severity == "info"
    assert a.title == "k3s v1.38.2+k3s1 available for web's cluster"
    assert a.project == "web" and a.link == "/kubernetes/web"
    assert "v1.37.4+k3s1, v1.38.2+k3s1" in a.detail
    # through the upgrade it stays open (no "resolved" then "fired" again, D102 review)
    await k.upgrade("web", "v1.38.2+k3s1", "alice")
    [during] = await k.alerts(None)
    assert during.key == a.key and during.title == "k3s v1.38.2+k3s1 available for web's cluster"
    await finish(k)
    [after] = await k.alerts(None)  # the next minor now
    assert after.title == "k3s v1.39.0+k3s1 available for web's cluster"
    k._set("web", version="v1.39.0+k3s1")
    assert await k.alerts(None) == []  # the newest: it clears


async def test_a_warning_when_an_upgrade_stopped_part_way():
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await ready(k)
    await k.channels()
    ops.fail_upgrade = {"dev-2"}
    await k.upgrade("web", "v1.38.2+k3s1", "alice")
    await finish(k)
    got = {a.key: a for a in await k.alerts(None)}
    assert set(got) == {"experimental:k3s:web", "experimental:k3s:upgrade-stopped:web"}
    stopped = got["experimental:k3s:upgrade-stopped:web"]
    assert stopped.severity == "warning" and "upgrade to v1.38.2+k3s1 again" in stopped.detail
    assert got["experimental:k3s:web"].title == "k3s v1.38.2+k3s1 available for web's cluster"
    ops.fail_upgrade = set()
    await k.upgrade("web", "v1.38.2+k3s1", "alice")
    await finish(k)
    assert [a.key for a in await k.alerts(None)] == ["experimental:k3s:web"]  # 1.39 now


async def test_a_load_balancer_not_put_back_is_said():
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await k.create("web", spec(3, api_address="198.51.100.20"), "admin")
    await finish(k)
    await k.channels()
    real = ops.lb_targets

    async def no_put_back(project, network, listen, port, names):
        if len(names) == 3:
            raise LXDError("load balancer busy", 500)
        await real(project, network, listen, port, names)

    ops.lb_targets = no_put_back
    await k.upgrade("web", "v1.37.4+k3s1", "alice")
    await finish(k)
    row = k.row("web")
    assert row["version"] == "v1.37.4+k3s1"
    assert "couldn't be set back to every node" in row["note"]
