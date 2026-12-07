"""The LXD calls behind k3s clusters (D102), against a mocked LXD API."""

import json
import ssl

import httpx
import pytest
import respx

from mcui.kubernetes.ops import Ops, csi_identity
from mcui.lxd.client import LXDClient, LXDError
from tests.conftest import EP1, lxd_err, lxd_ok

INST = f"{EP1}/1.0/instances/dev-1"


def op(metadata=None, status="Success", err=""):
    return {"id": "op1", "status": status, "err": err, "metadata": metadata}


def async_resp():
    return httpx.Response(202, json={"type": "async", "metadata": op(status="Running")})


def wait_with(metadata=None, status="Success", err=""):
    return respx.get(f"{EP1}/1.0/operations/op1/wait").mock(
        return_value=lxd_ok(op(metadata, status, err))
    )


@pytest.fixture
def ops():
    return Ops(LXDClient([EP1], verify=ssl.create_default_context()))


@respx.mock
async def test_project_and_cluster(ops):
    respx.get(f"{EP1}/1.0/projects/web").mock(
        return_value=lxd_ok({"config": {"limits.cpu": "4"}, "description": "d"})
    )
    put = respx.put(f"{EP1}/1.0/projects/web").mock(return_value=lxd_ok(None))
    assert await ops.project_config("web") == {"limits.cpu": "4"}
    await ops.set_project_key("web", "x", "1")
    assert json.loads(put.calls.last.request.content) == {
        "config": {"limits.cpu": "4", "x": "1"},
        "description": "d",
    }
    await ops.set_project_key("web", "limits.cpu", None)
    assert json.loads(put.calls.last.request.content)["config"] == {}
    respx.get(f"{EP1}/1.0/cluster/members").mock(
        return_value=lxd_ok(
            [{"server_name": "m1", "status": "Online"}, {"server_name": "m2", "status": "Offline"}]
        )
    )
    assert await ops.members() == ["m1"]
    respx.get(f"{EP1}/1.0/cluster/members").mock(return_value=lxd_err("not clustered", 400))
    assert await ops.members() == []
    respx.get(f"{EP1}/1.0/storage-pools").mock(
        return_value=lxd_ok([{"name": "remote", "driver": "ceph"}])
    )
    assert await ops.pools() == [("remote", "ceph")]
    respx.get(f"{EP1}/1.0/networks").mock(
        return_value=lxd_ok(
            [
                {"name": "ovn1", "type": "ovn", "managed": True},
                {"name": "eth0", "type": "physical", "managed": False},
            ]
        )
    )
    assert await ops.networks("web") == [("ovn1", "ovn")]


@respx.mock
async def test_vms(ops):
    create = respx.post(f"{EP1}/1.0/instances").mock(return_value=async_resp())
    wait_with()
    await ops.create_vm("web", {"name": "dev-1"}, "m2")
    assert create.calls.last.request.url.params["target"] == "m2"
    await ops.create_vm("web", {"name": "dev-1"}, None)
    assert "target" not in create.calls.last.request.url.params
    respx.put(f"{INST}/state").mock(return_value=lxd_err("already stopped", 400))
    gone = respx.delete(INST).mock(return_value=async_resp())
    await ops.delete_vm("web", "dev-1")
    assert gone.called
    # a stop still going after one wait is waited for to its end before the delete
    respx.put(f"{INST}/state").mock(return_value=async_resp())
    waits = respx.get(f"{EP1}/1.0/operations/op1/wait").mock(
        side_effect=[
            lxd_ok(op(None, "Running", "")),
            lxd_ok(op(None, "Success", "")),
            lxd_ok(op(None, "Success", "")),
        ]
    )
    before = waits.call_count
    await ops.delete_vm("web", "dev-1")
    assert waits.call_count - before == 3  # the stop twice, then the delete
    wait_with()
    respx.get(f"{INST}/state").mock(
        return_value=lxd_ok(
            {
                "network": {
                    "lo": {
                        "addresses": [{"family": "inet", "scope": "local", "address": "127.0.0.1"}]
                    },
                    "enp5s0": {
                        "addresses": [
                            {"family": "inet6", "scope": "global", "address": "2001:db8::5"},
                            {"family": "inet", "scope": "global", "address": "192.0.2.5"},
                        ]
                    },
                }
            }
        )
    )
    assert await ops.address("web", "dev-1") == "192.0.2.5"
    respx.get(f"{INST}/state").mock(return_value=lxd_ok({"network": None}))
    assert await ops.address("web", "dev-1") is None
    respx.get(f"{EP1}/1.0/instances").mock(
        return_value=lxd_ok(
            [
                {"name": "dev-1", "config": {"user.mcui.k3s": "dev"}},
                {"name": "other", "config": {}},
            ]
        )
    )
    assert [i["name"] for i in await ops.nodes("web", "dev")] == ["dev-1"]


@respx.mock
async def test_exec_push_pull(ops):
    respx.post(f"{INST}/exec").mock(return_value=async_resp())
    out = "/1.0/instances/dev-1/logs/exec-output/o.stdout"
    wait_with({"output": {"1": out}, "return": 3})
    respx.get(f"{EP1}{out}").mock(return_value=httpx.Response(200, text="x" * 300_000))
    deleted = respx.delete(f"{EP1}{out}").mock(return_value=lxd_ok(None))
    rc, stdout, stderr = await ops.exec("web", "dev-1", "echo hi")
    assert rc == 3 and len(stdout) == 256 * 1024 and stderr == "" and deleted.called
    body = json.loads(respx.calls[0].request.content)
    assert body["command"] == ["bash", "-c", "echo hi"] and body["environment"] == {}
    pushed = respx.post(f"{INST}/files").mock(return_value=lxd_ok(None))
    await ops.push("web", "dev-1", "/etc/x", "secret", "0600")
    req = pushed.calls.last.request
    assert req.content == b"secret" and req.headers["x-lxd-mode"] == "0600"
    assert req.url.params["path"] == "/etc/x"
    respx.post(f"{INST}/files").mock(return_value=lxd_err("no", 404))
    with pytest.raises(LXDError, match="writing /etc/x"):
        await ops.push("web", "dev-1", "/etc/x", "s", "0600")
    respx.get(f"{INST}/files").mock(return_value=httpx.Response(200, text="kube"))
    assert await ops.pull("web", "dev-1", "/k") == "kube"
    respx.get(f"{INST}/files").mock(return_value=lxd_err("no", 404))
    with pytest.raises(LXDError, match="reading /k"):
        await ops.pull("web", "dev-1", "/k")


@respx.mock
async def test_wait_agent(ops, monkeypatch):
    import mcui.kubernetes.ops as mod

    async def no_sleep(_):
        return None

    monkeypatch.setattr(mod.asyncio, "sleep", no_sleep)
    respx.post(f"{INST}/exec").mock(
        side_effect=[lxd_err("VM agent isn't running", 400), async_resp()]
    )
    wait_with({"output": {}, "return": 0})
    await ops.wait_agent("web", "dev-1")
    respx.post(f"{INST}/exec").mock(return_value=lxd_err("VM agent isn't running", 400))
    with pytest.raises(LXDError, match="didn't come up"):
        await ops.wait_agent("web", "dev-1", timeout=0)


@respx.mock
async def test_csi_identity_volumes_and_lb(ops):
    name = csi_identity("web")
    assert name == "mcui-k3s-web"
    respx.delete(f"{EP1}/1.0/auth/identities/bearer/{name}").mock(
        return_value=lxd_err("not found", 404)
    )
    respx.delete(f"{EP1}/1.0/auth/groups/{name}").mock(return_value=lxd_err("not found", 404))
    group = respx.post(f"{EP1}/1.0/auth/groups").mock(return_value=lxd_ok(None))
    ident = respx.post(f"{EP1}/1.0/auth/identities/bearer").mock(return_value=lxd_ok(None))
    respx.post(f"{EP1}/1.0/auth/identities/bearer/{name}/token").mock(
        return_value=lxd_ok({"token": "T"})
    )
    assert await ops.csi_token("web") == "T"
    g = json.loads(group.calls.last.request.content)
    assert {p["entitlement"] for p in g["permissions"]} == {
        "can_view",
        "storage_volume_manager",
        "can_edit_instances",
    }
    assert {p["url"] for p in g["permissions"]} == {"/1.0/projects/web"}
    assert json.loads(ident.calls.last.request.content) == {
        "type": "DevLXD token bearer",
        "name": name,
        "groups": [name],
    }
    respx.delete(f"{EP1}/1.0/auth/groups/{name}").mock(return_value=lxd_err("boom", 500))
    with pytest.raises(LXDError):
        await ops.delete_csi_identity("web")
    respx.get(f"{EP1}/1.0/storage-pools").mock(
        return_value=lxd_ok(
            [{"name": "remote", "driver": "ceph"}, {"name": "local", "driver": "zfs"}]
        )
    )
    respx.get(f"{EP1}/1.0/storage-pools/remote/volumes/custom").mock(
        return_value=lxd_ok([{"name": "csi-1"}, {"name": "data"}])
    )
    respx.get(f"{EP1}/1.0/storage-pools/local/volumes/custom").mock(
        return_value=lxd_ok([{"name": "csi-2", "location": "m2"}])
    )
    assert await ops.csi_volumes("web") == [("remote", "csi-1", ""), ("local", "csi-2", "m2")]
    gone = respx.delete(f"{EP1}/1.0/storage-pools/remote/volumes/custom/csi-1").mock(
        return_value=lxd_ok(None)
    )
    await ops.delete_volume("web", "remote", "csi-1")
    assert gone.called and "target" not in str(gone.calls.last.request.url)
    gone = respx.delete(f"{EP1}/1.0/storage-pools/local/volumes/custom/csi-2").mock(
        return_value=lxd_ok(None)
    )
    await ops.delete_volume("web", "local", "csi-2", "m2")
    assert "target=m2" in str(gone.calls.last.request.url)
    lb = respx.post(f"{EP1}/1.0/networks/ovn1/load-balancers").mock(return_value=lxd_ok(None))
    await ops.create_lb("web", "ovn1", "192.0.2.200", {"dev-1": "192.0.2.10"}, 6443)
    b = json.loads(lb.calls.last.request.content)
    assert b["backends"] == [
        {"name": "dev-1", "target_address": "192.0.2.10", "target_port": "6443"}
    ]
    assert b["ports"] == [{"protocol": "tcp", "listen_port": "6443", "target_backend": ["dev-1"]}]
    respx.delete(f"{EP1}/1.0/networks/ovn1/load-balancers/192.0.2.200").mock(
        return_value=lxd_err("not found", 404)
    )
    await ops.delete_lb("web", "ovn1", "192.0.2.200")
    respx.delete(f"{EP1}/1.0/networks/ovn1/load-balancers/192.0.2.200").mock(
        return_value=lxd_err("boom", 500)
    )
    with pytest.raises(LXDError):
        await ops.delete_lb("web", "ovn1", "192.0.2.200")


@respx.mock
async def test_uplinks_and_used_addresses(ops):
    respx.get(f"{EP1}/1.0/networks/ovn1").mock(return_value=lxd_ok({"config": {"network": "UP"}}))
    assert await ops.uplink_of("web", "ovn1") == "UP"
    nets = respx.get(f"{EP1}/1.0/networks").mock(
        return_value=lxd_ok(
            [
                {"name": "UP", "type": "physical", "managed": True, "config": {"a": "1"}},
                {"name": "eno1", "type": "physical", "managed": False},
                {
                    "name": "ovn1",
                    "type": "ovn",
                    "managed": True,
                    "config": {
                        "network": "UP",
                        "volatile.network.ipv4.address": "198.51.100.50",
                        "ipv4.nat.address": "198.51.100.51",
                    },
                },
                {
                    "name": "ovn2",
                    "type": "ovn",
                    "config": {"network": "OTHER", "volatile.network.ipv4.address": "192.0.2.50"},
                },
                {"name": "ovn3", "type": "ovn", "config": {"network": "UP"}},  # none yet
            ]
        )
    )
    assert await ops.uplinks() == [("UP", {"a": "1"})]
    alloc = respx.get(f"{EP1}/1.0/network-allocations").mock(
        return_value=lxd_ok(
            [
                {"addresses": "198.51.100.11/32", "type": "network-forward"},
                {"addresses": "198.51.100.64/28", "type": "network", "nat": False},
                {"addresses": "2001:db8::1/128", "type": "network-forward"},
                {"addresses": "", "type": "instance"},
            ]
        )
    )
    insts = respx.get(f"{EP1}/1.0/instances").mock(
        return_value=lxd_ok(
            [
                {
                    "expanded_devices": {
                        "eth0": {"type": "nic", "ipv4.routes.external": "203.0.113.8/29, x"},
                        "root": {"type": "disk"},
                    }
                },
                {},
            ]
        )
    )
    used = {str(n) for n in await ops.used_addresses("UP")}
    # the allocations, the router's uplink address and SNAT address, a NIC's external
    # route: what LXD counts as in use (D102 review)
    assert used == {
        "198.51.100.11/32",
        "198.51.100.64/28",
        "198.51.100.50/32",
        "198.51.100.51/32",
        "203.0.113.8/29",
    }
    for route in (alloc, nets, insts):
        assert route.calls.last.request.url.params["all-projects"] == "true"


@respx.mock
async def test_lb_targets(ops):
    path = f"{EP1}/1.0/networks/ovn1/load-balancers/198.51.100.20"
    ports = [
        {"protocol": "tcp", "listen_port": "6443", "target_backend": ["a", "b"]},
        {"protocol": "tcp", "listen_port": "80", "target_backend": ["ing"]},  # a user's
        {"protocol": "tcp", "listen_port": "6443", "target_pool": "p"},  # LXD 6.10 pools
        {"protocol": "udp", "listen_port": "6443", "target_backend": ["a"]},
    ]
    respx.get(path).mock(
        return_value=lxd_ok(
            {
                "listen_address": "198.51.100.20",
                "description": "k3s API (microcloud-ui)",
                "config": {},
                "backends": [{"name": n, "target_address": "192.0.2.1"} for n in ("a", "b", "ing")],
                "ports": ports,
            }
        )
    )
    put = respx.put(path).mock(return_value=async_resp())
    wait_with()
    await ops.lb_targets("web", "ovn1", "198.51.100.20", 6443, ["b", "gone"])
    body = json.loads(put.calls.last.request.content)
    # the API port to b only; both still defined, to put a back later; the rest as it was
    assert body["ports"][0]["target_backend"] == ["b"]
    assert body["ports"][1:] == ports[1:]
    assert [b["name"] for b in body["backends"]] == ["a", "b", "ing"]
    assert body["description"] == "k3s API (microcloud-ui)"
    assert put.calls.last.request.url.params["project"] == "web"


@respx.mock
async def test_lb_operations_are_waited_for(ops):
    """LXD 6.10 makes, changes and deletes load balancers in operations, checking the
    address there: a refusal comes as a failed operation (D102 review)."""
    respx.post(f"{EP1}/1.0/networks/ovn1/load-balancers").mock(return_value=async_resp())
    wait_with(
        status="Failure",
        err='Listen address "198.51.100.20" overlaps with another network or NIC',
    )
    with pytest.raises(LXDError, match="overlaps with another network or NIC"):
        await ops.create_lb("web", "ovn1", "198.51.100.20", {"dev-1": "192.0.2.10"}, 6443)
    respx.delete(f"{EP1}/1.0/networks/ovn1/load-balancers/198.51.100.20").mock(
        return_value=async_resp()
    )
    wait_with(status="Failure", err="OVN busy")
    with pytest.raises(LXDError, match="OVN busy"):
        await ops.delete_lb("web", "ovn1", "198.51.100.20")


@respx.mock
async def test_what_a_network_holds(ops):
    """K4c: allocations on the network (not the subnet itself), and fixed NIC addresses,
    stopped instances' too (review)."""
    respx.get(f"{EP1}/1.0/network-allocations").mock(
        return_value=lxd_ok(
            [
                {"addresses": "10.1.0.1/24", "type": "network", "network": "blue"},
                {"addresses": "10.1.0.150/32", "type": "instance", "network": "blue"},
                {
                    "addresses": "10.1.0.20/32,2001:db8::1/128",
                    "type": "network-load-balancer",
                    "network": "blue",
                },
                {"addresses": "10.9.0.5/32", "type": "instance", "network": "green"},
            ]
        )
    )
    respx.get(f"{EP1}/1.0/instances").mock(
        return_value=lxd_ok(
            [
                {
                    "expanded_devices": {
                        "e": {"type": "nic", "network": "blue", "ipv4.address": "10.1.0.10"}
                    }
                },
                {
                    "expanded_devices": {
                        "e": {"type": "nic", "network": "green", "ipv4.address": "10.9.0.9"}
                    }
                },
                {},
            ]
        )
    )
    respx.get(f"{EP1}/1.0/networks").mock(
        return_value=lxd_ok(
            [
                {"name": "blue", "type": "ovn", "project": "lab", "config": {"a": "1"}},
                {"name": "UP", "type": "physical"},
            ]
        )
    )
    respx.get(f"{EP1}/1.0/projects/lab").mock(
        return_value=lxd_ok({"config": {"features.networks": "true"}})
    )
    respx.get(f"{EP1}/1.0/projects/web").mock(return_value=lxd_ok({"config": {}}))
    used = {str(n) for n in await ops.network_used("blue")}
    assert used == {"10.1.0.150/32", "10.1.0.20/32", "10.1.0.10/32"}
    assert await ops.ovn_networks() == [("lab", "blue", {"a": "1"})]
    assert await ops.network_home("lab") == "lab" and await ops.network_home("web") == "default"


@respx.mock
async def test_missing_extensions(ops):
    """What a cluster needs of LXD: 6.6's volumes through /dev/lxd (D108)."""
    route = respx.get(f"{EP1}/1.0").mock(
        return_value=lxd_ok({"api_extensions": ["devlxd_events", "auth_bearer_devlxd"]})
    )
    assert await ops.missing_extensions() == ["devlxd_volume_management"]
    route.mock(
        return_value=lxd_ok({"api_extensions": ["devlxd_volume_management", "auth_bearer_devlxd"]})
    )
    assert await ops.missing_extensions() == []
    route.mock(return_value=lxd_ok({}))  # none listed at all
    assert await ops.missing_extensions() == ["devlxd_volume_management", "auth_bearer_devlxd"]
