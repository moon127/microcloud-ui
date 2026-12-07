"""Adding and removing nodes (D102, K5g): workers, and one server to three."""

import pytest

from mcui.kubernetes import nodes
from mcui.kubernetes.service import Problem, servers
from tests.kubernetes.test_k3s import FakeOps, finish, k3s_with, spec


async def ready(n=1, **ops_kw):
    ops = FakeOps(**ops_kw)
    k, store = k3s_with(ops)
    await k.create("web", spec(n, api_address="198.51.100.20"), "admin")
    await finish(k)
    assert k.row("web")["state"] == "ready", k.row("web")["error"]
    return k, ops, store


def test_scripts():
    cfg = nodes.agent_config("dev-2", "tok", "192.0.2.10", own_dns=True)
    assert '"server": "https://192.0.2.10:6443"' in cfg and "cluster-init" not in cfg
    assert nodes.RESOLV_FILE in cfg
    assert "resolv-conf" not in nodes.agent_config("dev-2", "tok", "192.0.2.10")
    agent = nodes.install_script(nodes.DEFAULT_VERSION, agent=True)
    assert "ExecStart=/usr/local/bin/k3s agent" in agent and "Type=exec" in agent
    assert "k3s server" not in agent
    assert "ExecStart=/usr/local/bin/k3s server" in nodes.install_script(nodes.DEFAULT_VERSION)
    assert nodes.delete_node_script("dev-2; rm") == (
        "set -eu; k3s kubectl delete node 'dev-2; rm' --ignore-not-found --wait=true --timeout=120s"
    )


async def test_a_worker_added_and_removed():
    k, ops, store = await ready(1)
    await k.add_nodes("web", "agent", "admin")
    assert k.row("web")["state"] == "growing"
    with pytest.raises(Problem, match="busy"):
        await k.add_nodes("web", "agent", "admin")
    await finish(k)
    row = k.row("web")
    assert row["state"] == "ready", row["error"]
    assert row["node_names"] == ["dev-1", "dev-2"] and row["agent_names"] == ["dev-2"]
    assert row["nodes"] == 1 and servers(row) == ["dev-1"]
    assert row["note"] == "Added worker dev-2."
    # on another member than the first; joined as an agent to the first server
    assert ops.vms["dev-2"]["target"] != ops.vms["dev-1"]["target"]
    cfg, mode = ops.files[("dev-2", nodes.CONFIG_FILE)]
    assert '"server": "https://192.0.2.10:6443"' in cfg and mode == "0600"
    # the workers' own token: never the servers' (review); the servers know it
    secrets = k.row("web", with_secrets=True)
    assert secrets["agent_token"] in cfg and secrets["token"] not in cfg
    assert secrets["agent_token"] in ops.files[("dev-1", nodes.CONFIG_FILE)][0]
    assert "agent_token" not in k.row("web") and k.row("web")["agent_token_set"]
    assert any(n == "dev-2" and "k3s agent" in sc for n, sc in ops.ran)
    # removed: drained, out of Kubernetes, its VM gone
    with pytest.raises(Problem, match="isn't one of the cluster's workers"):
        await k.remove_node("web", "dev-1", "admin")
    await k.remove_node("web", "dev-2", "admin")
    await finish(k)
    row = k.row("web")
    assert row["state"] == "ready" and row["node_names"] == ["dev-1"]
    assert row["agent_names"] == [] and "dev-2" not in ops.vms
    ran = [sc for n, sc in ops.ran if n == "dev-1"]
    assert any("drain dev-2" in sc for sc in ran) and any("delete node dev-2" in sc for sc in ran)
    actions = [r[0] for r in store.db.execute("SELECT action FROM audit").fetchall()]
    assert "k3s.nodes.add" in actions and "k3s.nodes.remove" in actions


async def test_high_availability_from_one():
    k, ops, _ = await ready(1)
    await k.add_nodes("web", "servers", "admin")
    await finish(k)
    row = k.row("web")
    assert row["state"] == "ready", row["error"]
    assert row["nodes"] == 3 and servers(row) == ["dev-1", "dev-2", "dev-3"]
    assert row["note"] == "Added servers dev-2, dev-3."
    # each joins the first, its address in its certificate; the API's LB has all three
    for n in ("dev-2", "dev-3"):
        cfg = ops.files[(n, nodes.CONFIG_FILE)][0]
        assert '"server": "https://192.0.2.10:6443"' in cfg and "198.51.100.20" in cfg
    assert ops.lb_history[-1] == ["dev-1", "dev-2", "dev-3"]
    assert len({v["target"] for v in ops.vms.values()}) == 3  # spread
    with pytest.raises(Problem, match="has them already"):
        await k.add_nodes("web", "servers", "admin")
    # a worker after: the next free number
    ops.versions["dev-4"] = nodes.DEFAULT_VERSION
    await k.add_nodes("web", "agent", "admin")
    await finish(k)
    assert k.row("web")["agent_names"] == ["dev-4"]
    # an upgrade: servers in turn, then the worker, as an agent
    ops.ran.clear()
    ops.lb_history.clear()
    k._channels.update(at=10**12, data={"stable": "v1.38.2+k3s1"})
    await k.upgrade("web", "v1.38.2+k3s1", "admin")
    await finish(k)
    assert k.row("web")["version"] == "v1.38.2+k3s1", k.row("web")["error"]
    order = [n for n, sc in ops.ran if "systemctl restart k3s" in sc]
    assert order == ["dev-1", "dev-2", "dev-3", "dev-4"]
    agent_script = next(sc for n, sc in ops.ran if n == "dev-4" and "restart k3s" in sc)
    assert "k3s agent" in agent_script
    assert all("dev-4" not in h for h in ops.lb_history)  # never behind the API


async def test_refusals_and_failures():
    k, ops, _ = await ready(1, members=("m1", "m2"))
    with pytest.raises(Problem, match="three cluster members"):
        await k.add_nodes("web", "servers", "admin")
    with pytest.raises(Problem, match="add a worker, or servers to make three"):
        await k.add_nodes("web", "many", "admin")
    with pytest.raises(Problem, match="no cluster"):
        await k.add_nodes("nope", "agent", "admin")
    with pytest.raises(Problem, match="no cluster"):
        await k.remove_node("nope", "x", "admin")
    k._set("web", node_names=",".join(f"dev-{i}" for i in range(1, 11)))
    with pytest.raises(Problem, match="at most 10"):
        await k.add_nodes("web", "agent", "admin")
    k._set("web", node_names="dev-1")
    # its install fails: said, the cluster still ready, the node kept to remove
    ops.fail_install = True
    await k.add_nodes("web", "agent", "admin")
    await finish(k)
    row = k.row("web")
    assert row["state"] == "ready" and "adding dev-2 failed" in row["error"]
    assert "remove the worker and add it again" in row["error"]
    assert row["agent_names"] == ["dev-2"]
    ops.fail_install = False
    # a server that fails says so, differently
    k2, ops2, _ = await ready(1)
    ops2.fail_install = True
    await k2.add_nodes("web", "servers", "admin")
    await finish(k2)
    assert "add them again (Make it highly available)" in k2.row("web")["error"]
    assert k2.row("web")["node_names"] == ["dev-1"]  # never joined: gone
    # a removal that fails (its drain refused): said, the node kept
    ops.fail_drain.add("dev-1")  # drained from the first server: its exec fails
    await k.remove_node("web", "dev-2", "admin")
    await finish(k)
    row = k.row("web")
    assert row["state"] == "ready" and "removing dev-2 failed" in row["error"]
    assert "dev-2" in row["agent_names"]


async def test_interrupted_by_a_restart():
    k, ops, store = await ready(1)
    k._set("web", state="growing", step="removing dev-2")
    from mcui.kubernetes.service import K3s

    again = K3s(store, lambda: ops, poll=0)
    row = again.row("web")
    assert row["state"] == "ready" and row["step"] == ""
    assert "changing its nodes (removing dev-2) was interrupted" in row["error"]


async def test_review_fixes():
    from mcui.kubernetes.tables import EXPERIMENTAL_STEPS as TABLES

    # steps only ever go on the end: agent_names after K5f's kubeconfigs
    assert "agent_names" in TABLES[-2] and "exp_k3s_kubeconfigs" in TABLES[-3]
    # a worker, then HA: servers on three members, never two on one
    k, ops, _ = await ready(1, members=("m1", "m2", "m3"))
    ops.vms["dev-1"]["target"] = "m1"
    await k.add_nodes("web", "agent", "admin")
    await finish(k)
    assert ops.vms["dev-2"]["target"] == "m2"
    ops.no_kube.add("dev-2")  # a worker answers no kubectl
    ops.versions["dev-4"] = nodes.DEFAULT_VERSION
    await k.add_nodes("web", "servers", "admin")
    await finish(k)
    row = k.row("web")
    assert row["state"] == "ready", row["error"]
    assert sorted(ops.vms[n]["target"] for n in servers(row)) == ["m1", "m2", "m3"]
    assert row["nodes"] == 3
    # the new servers made backends of the API's load balancer, then its targets
    assert ("lb-backends", ["dev-3", "dev-4"]) in ops.calls
    assert ops.lb_history[-1] == ["dev-1", "dev-3", "dev-4"]
    # an upgrade: the worker drained, waited for and uncordoned through a server
    ops.versions.update({"dev-2": nodes.DEFAULT_VERSION, "dev-4": nodes.DEFAULT_VERSION})
    ops.ran.clear()
    k._channels.update(at=10**12, data={"stable": "v1.38.2+k3s1"})
    await k.upgrade("web", "v1.38.2+k3s1", "admin")
    await finish(k)
    assert k.row("web")["version"] == "v1.38.2+k3s1", k.row("web")["error"]
    assert [n for n, sc in ops.ran if "drain dev-2" in sc] == ["dev-1"]
    assert [n for n, sc in ops.ran if "uncordon dev-2" in sc] == ["dev-1"]
    # the nodes table asks a server, not the worker
    assert (await k._live("web", k.row("web")))["nodes_live"]


async def test_one_server_and_a_worker_upgrade():
    k, ops, _ = await ready(1)
    await k.add_nodes("web", "agent", "admin")
    await finish(k)
    ops.no_kube.add("dev-2")
    ops.lb_history.clear()
    k._channels.update(at=10**12, data={"stable": "v1.38.2+k3s1"})
    await k.upgrade("web", "v1.38.2+k3s1", "admin")
    await finish(k)
    assert k.row("web")["version"] == "v1.38.2+k3s1", k.row("web")["error"]
    assert [] not in ops.lb_history  # its only server never taken out


async def test_failed_adds_leave_nothing_stuck():
    # a worker LXD refuses: not kept (nothing could remove it)
    k, ops, _ = await ready(1)
    ops.fail_vm.add("dev-2")
    await k.add_nodes("web", "agent", "admin")
    await finish(k)
    row = k.row("web")
    assert "limits.virtual-machines exceeded" in row["error"]
    assert row["node_names"] == ["dev-1"] and row["agent_names"] == []
    # one made but never joined: removed though Kubernetes doesn't know it
    ops.fail_vm.clear()
    ops.fail_install = True
    ops.versions.pop("dev-2")
    await k.add_nodes("web", "agent", "admin")
    await finish(k)
    assert k.row("web")["agent_names"] == ["dev-2"]
    ops.fail_install = False
    await k.remove_node("web", "dev-2", "admin")
    await finish(k)
    row = k.row("web")
    assert row["state"] == "ready" and row["agent_names"] == [], row["error"]
    assert not any("drain dev-2" in sc for _, sc in ops.ran)  # not registered: no drain
    # its VM gone already: removed all the same
    ops.versions["dev-2"] = nodes.DEFAULT_VERSION
    await k.add_nodes("web", "agent", "admin")
    await finish(k)
    ops.vms.pop("dev-2")
    await k.remove_node("web", "dev-2", "admin")
    await finish(k)
    assert k.row("web")["agent_names"] == [], k.row("web")["error"]
    # a drain that fails: the node uncordoned, said
    await k.add_nodes("web", "agent", "admin")
    await finish(k)
    ops.fail_drain.add("dev-1")
    await k.remove_node("web", "dev-2", "admin")
    await finish(k)
    err = k.row("web")["error"]
    assert "removing dev-2 failed" in err and "schedulable again" in err
    assert any(n == "dev-1" and "uncordon dev-2" in sc for n, sc in ops.ran)
    # servers: the second refused; the one that never joined is deleted, said as two
    k2, ops2, _ = await ready(1)
    ops2.fail_vm.add("dev-3")
    await k2.add_nodes("web", "servers", "admin")
    await finish(k2)
    # dev-2 made, dev-3 refused: neither joined, both gone (dev-2's VM deleted)
    assert k2.row("web")["node_names"] == ["dev-1"] and "dev-2" not in ops2.vms
    # one joined, one failed: two servers, said, and the third can be added
    k3, ops3, _ = await ready(1)
    real_exec = ops3.exec

    async def flaky(project, name, script, timeout=900):
        if name == "dev-3" and "k3s.service" in script:
            return 1, "", "curl: (6) Could not resolve host: github.com"
        return await real_exec(project, name, script, timeout)

    ops3.exec = flaky
    await k3.add_nodes("web", "servers", "admin")
    await finish(k3)
    row = k3.row("web")
    assert row["nodes"] == 2 and servers(row) == ["dev-1", "dev-2"]
    assert "two servers are less safe than one" in row["error"] and "dev-3" not in ops3.vms
    ops3.exec = real_exec
    await k3.add_nodes("web", "servers", "admin")
    await finish(k3)
    row = k3.row("web")
    assert row["nodes"] == 3 and servers(row) == ["dev-1", "dev-2", "dev-3"], row["error"]


async def test_two_members_for_three_servers():
    k, ops, _ = await ready(1, members=("m1", "m2", "m3"))
    ops.vms["dev-1"]["target"] = "m1"
    k._set("web", node_names="dev-1,dev-9")  # a server recorded on m2 already
    ops.vms["dev-9"] = {"body": {}, "target": "m2", "ip": "192.0.2.99"}
    ops.versions["dev-9"] = nodes.DEFAULT_VERSION
    await k.add_nodes("web", "servers", "admin")  # one more: m3
    await finish(k)
    assert k.row("web")["state"] == "ready", k.row("web")["error"]
    assert ops.vms["dev-2"]["target"] == "m3"


async def test_an_older_cluster_without_an_agent_token():
    k, ops, _ = await ready(1)
    k._set("web", agent_token="")
    await k.add_nodes("web", "agent", "admin")
    await finish(k)
    cfg = ops.files[("dev-2", nodes.CONFIG_FILE)][0]
    assert k.row("web", with_secrets=True)["token"] in cfg  # what its servers accept


def test_a_database_from_k5f_upgrades():
    """K5f's released steps run first, then the rest: steps only go on the end (review)."""
    import sqlite3

    from mcui import experimental
    from mcui.kubernetes.tables import EXPERIMENTAL_STEPS as TABLES

    db = sqlite3.connect(":memory:")
    k5f = [t for t in TABLES if "agent_names" not in t and "agent_token" not in t]
    assert experimental.tables(db, "k3s", k5f) == len(k5f)
    assert experimental.tables(db, "k3s", TABLES) == len(TABLES)
    cols = [r[1] for r in db.execute("PRAGMA table_info(exp_k3s_clusters)")]
    assert "agent_names" in cols and "agent_token" in cols


def test_a_nodes_own_address():
    """Never k3s's pod network (live: a worker joined 10.42.0.1, cni0's)."""
    from mcui.kubernetes.ops import lan_ipv4

    def iface(a, scope="global", family="inet"):
        return {"addresses": [{"family": family, "scope": scope, "address": a}]}

    net = {
        "cni0": iface("10.42.0.1"),
        "flannel.1": iface("10.42.0.0"),
        "lo": iface("127.0.0.1", "local"),
        "eth0": iface("192.0.2.10"),
        "vethabc": iface("169.254.1.1", "link"),
    }
    assert lan_ipv4(net) == "192.0.2.10"
    del net["eth0"]
    net["enp5s0"] = {
        "addresses": [
            iface("fe80::1", "link", "inet6")["addresses"][0],
            iface("192.0.2.11")["addresses"][0],
        ]
    }
    assert lan_ipv4(net) == "192.0.2.11"
    assert lan_ipv4({"cni0": iface("10.42.0.1")}) == ""
