"""Load balancer address pools for k3s clusters (D102): set per uplink by a cluster admin,
the next free address picked from them."""

import asyncio
import json
from ipaddress import IPv4Address as A
from ipaddress import ip_network as N

import pytest

from mcui.api.deps import CSRF_HEADER
from mcui.experimental.k3s import addresses, nodes
from mcui.experimental.k3s.service import AUTO, Problem
from mcui.lxd.client import LXDError
from mcui.main import create_app
from tests.experimental.k3s.test_k3s import FakeOps, finish, k3s_with, spec, svc  # noqa: F401
from tests.test_api import client, login

CONFIG = {
    "ipv4.gateway": "198.51.100.1/24",
    "ipv4.ovn.ranges": "198.51.100.50-198.51.100.254",
    "ipv4.routes": "198.51.100.0/24,203.0.113.0/24",
    "bgp.peers.gw.address": "198.51.100.1",
}
UP = addresses.Uplink.of("UP", CONFIG)


def pool(text, up=UP, others=()):
    lo, hi = addresses.parse_pool(up, text)
    addresses.check_pool(up, lo, hi, others)
    return str(lo), str(hi)


def test_pools():
    assert UP.bgp and [str(r) for r in UP.routes] == ["198.51.100.0/24", "203.0.113.0/24"]
    # below the OVN range, open-ended: up to the address before it
    assert pool("198.51.100.11-") == ("198.51.100.11", "198.51.100.49")
    assert pool("198.51.100.11-198.51.100.20") == ("198.51.100.11", "198.51.100.20")
    # a subnet routed by BGP: without its network and broadcast addresses
    assert pool("203.0.113.0/28") == ("203.0.113.1", "203.0.113.14")
    assert pool("203.0.113.7/32") == ("203.0.113.7", "203.0.113.7")
    assert pool("203.0.113.9") == ("203.0.113.9", "203.0.113.9")
    for text, says in [
        ("198.51.100.40-198.51.100.60", "overlaps the OVN routers"),
        ("198.51.100.20-198.51.100.11", "before"),
        ("192.0.2.0/28", "isn't inside one of the uplink's routes"),  # LXD would refuse it
        ("198.51.100.0-198.51.100.5", "network or broadcast"),
        ("198.51.100.1-198.51.100.9", "includes the gateway"),
        ("198.51.100.250-198.51.101.5", "isn't inside one of the uplink's routes"),
        ("203.0.113.9-", "needs to start in the uplink's subnet"),
        ("2001:db8::1", "isn't an IPv4 address"),
        ("2001:db8::/64", "isn't an IPv4 subnet"),
        ("1.2.3.4; reboot", "isn't an IPv4 address"),
    ]:
        with pytest.raises(ValueError, match=says):
            pool(text)
    with pytest.raises(ValueError, match="overlaps the pool"):
        pool("203.0.113.8/29", others=[(A("203.0.113.1"), A("203.0.113.9"))])
    # outside the subnet is reached only through BGP
    no_bgp = addresses.Uplink.of("NB", {k: v for k, v in CONFIG.items() if "bgp" not in k})
    with pytest.raises(ValueError, match="no BGP peers"):
        pool("203.0.113.0/28", up=no_bgp)
    assert pool("198.51.100.11-", up=no_bgp)[0] == "198.51.100.11"
    # partly in the subnet; a routed subnet crossing it
    wide = addresses.Uplink.of("W", {**CONFIG, "ipv4.routes": "198.51.0.0/16"})
    with pytest.raises(ValueError, match="partly inside"):
        pool("198.51.99.250-198.51.100.5", up=wide)
    with pytest.raises(ValueError, match="at most"):
        pool(
            "198.50.0.0-198.51.0.0",
            up=addresses.Uplink.of(
                "X", {"ipv4.routes": "198.50.0.0/15", "bgp.peers.a.address": "x"}
            ),
        )
    # an OVN range at the bottom: an open pool above it runs to the subnet's end
    low = addresses.Uplink.of(
        "L",
        {
            "ipv4.gateway": "192.0.2.1/24",
            "ipv4.ovn.ranges": "192.0.2.2-192.0.2.99,192.0.2.7",
            "ipv4.routes": "192.0.2.0/24",
        },
    )
    assert pool("192.0.2.200-", up=low) == ("192.0.2.200", "192.0.2.254")
    # whole networks in use, not only single addresses (D102 review)
    lo, hi = A("198.51.100.8"), A("198.51.100.20")
    assert addresses.pick(lo, hi, [N("198.51.100.8/29"), N("198.51.100.17/32")]) == "198.51.100.16"
    assert addresses.pick(lo, hi, [N("198.51.100.0/27")]) is None
    assert addresses.pick(lo, hi, [N("10.0.0.0/8")]) == "198.51.100.8"


async def test_a_cluster_on_the_next_free_address():
    ops = FakeOps()
    k, store = k3s_with(ops)
    with pytest.raises(Problem, match="has no api pool"):
        await k.create("web", spec(api_address=AUTO), "admin")
    await k.add_pool("UP", "198.51.100.10-198.51.100.13", "api", "", "admin")
    # .10 is free, but someone else takes it after the pick; .11 is a forward
    ops.lb_taken = {"198.51.100.10"}
    await k.create("web", spec(api_address=AUTO), "admin")
    await finish(k)
    row = k.row("web")
    assert row["state"] == "ready", row["error"]
    assert row["api_address"] == row["lb_address"] == "198.51.100.12"
    assert [lb[1] for lb in ops.lbs] == ["198.51.100.12"]
    sans = json.loads(ops.files[("dev-1", nodes.CONFIG_FILE)][0])["tls-san"]
    assert "198.51.100.12" in sans  # in the API's certificate
    await k.delete("web", True, "admin")
    await finish(k)
    assert ops.lbs == []
    assert "k3s.pool.add" in [e["action"] for e in store.audit_entries()]


async def test_own_pools_first_and_services_apart():
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await k.add_pool("UP", "203.0.113.0/28", "api", "", "admin")
    await k.add_pool("UP", "203.0.113.16/28", "services", "", "admin")
    await k.add_pool("UP", "203.0.113.32/28", "api", "web", "admin")
    # .1-.3 are a NIC's external route: the shared API pool's first free is .4
    assert await k.next_address("other", "ovn1") == ("203.0.113.4", "")
    assert await k.next_address("web", "ovn1") == ("203.0.113.33", "")  # its own first
    assert await k.next_address("web", "ovn1", "services") == ("203.0.113.17", "")
    with pytest.raises(Problem, match="no project"):
        ops.project_config = _gone
        await k.add_pool("UP", "203.0.113.48/28", "api", "nope", "admin")
    with pytest.raises(Problem, match="a pool is for"):
        await k.add_pool("UP", "203.0.113.48/28", "web", "", "admin")


async def _gone(project):
    raise LXDError("not found", 404)


async def test_two_picks_at_once_differ():
    """LXD doesn't serialise load balancer creation (D102 review): the app does."""
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await k.add_pool("UP", "198.51.100.20-198.51.100.30", "api", "", "admin")
    got = await asyncio.gather(
        k._auto_lb(ops, "a", "ovn1", {"n": "192.0.2.1"}),
        k._auto_lb(ops, "b", "ovn1", {"n": "192.0.2.2"}),
    )
    assert sorted(got) == ["198.51.100.20", "198.51.100.21"]


async def test_when_it_runs_out_or_lxd_says_no():
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await k.add_pool("UP", "198.51.100.10", "api", "", "admin")
    ops.lb_taken = {"198.51.100.10"}
    await k.create("web", spec(api_address=AUTO), "admin")
    await finish(k)
    row = k.row("web")
    assert row["state"] == "failed" and "no free address" in row["error"]
    assert row["api_address"] == AUTO and row["lb_address"] == ""
    await k.delete("web", True, "admin")  # made none: none removed
    await finish(k)
    assert k.row("web") is None

    # an answer that isn't "in use" (a timeout, say) after LXD may have made it: the
    # address is kept, so delete removes it (D102 review)
    ops = FakeOps()
    k, _ = k3s_with(ops)
    await k.add_pool("UP", "198.51.100.12-", "api", "", "admin")

    async def made_then_failed(project, network, listen, backends, port):
        ops.lbs.append((network, listen, backends, port))
        raise LXDError("timed out", 500)

    ops.create_lb = made_then_failed
    await k.create("web", spec(api_address=AUTO), "admin")
    await finish(k)
    assert k.row("web")["error"] == "timed out"  # not retried
    await k.delete("web", True, "admin")
    await finish(k)
    assert ops.lbs == []

    ops = FakeOps()
    k, _ = k3s_with(ops)
    await k.add_pool("UP", "198.51.100.12-198.51.100.16", "api", "", "admin")
    ops.lb_taken = {f"198.51.100.{i}" for i in range(12, 17)}
    await k.create("web", spec(api_address=AUTO), "admin")
    await finish(k)
    assert "were all in use" in k.row("web")["error"]


async def test_a_typed_address_in_use_isnt_deleted():
    """Delete removes only a load balancer the cluster made (D102 review)."""
    ops = FakeOps()
    k, _ = k3s_with(ops)
    ops.lbs.append(("ovn1", "198.51.100.30", {}, 6443))  # someone else's
    await k.create("web", spec(api_address="198.51.100.30"), "admin")
    await finish(k)
    assert "in use already" in k.row("web")["error"]
    await k.delete("web", True, "admin")
    await finish(k)
    assert [lb[1] for lb in ops.lbs] == ["198.51.100.30"]


async def test_the_pools_listed_and_a_changed_uplink():
    ops = FakeOps()
    k, store = k3s_with(ops)
    with pytest.raises(Problem, match="needs an OVN network"):
        await k.create("web", spec(api_address=AUTO, network="lxdbr0"), "admin")
    with pytest.raises(Problem, match="isn't a physical uplink"):
        await k.add_pool("NOPE", "198.51.100.10", "api", "", "admin")
    p = await k.add_pool("UP", "198.51.100.10-", "api", "", "admin")
    await k.add_pool("UP", "203.0.113.16/28", "services", "web", "admin")
    [u] = await k.uplinks()
    assert u["bgp"] and u["routes"] == "198.51.100.0/24, 203.0.113.0/24"
    assert [(x["first"], x["last"], x["next"]) for x in u["pools"]] == [
        ("198.51.100.10", "198.51.100.49", "198.51.100.10"),
        ("203.0.113.17", "203.0.113.30", "203.0.113.17"),
    ]
    # the OVN range was widened down since: said, and nothing is picked from it
    ops.uplink_config["ipv4.ovn.ranges"] = "198.51.100.5-198.51.100.254"
    [u] = await k.uplinks()
    assert "overlaps the OVN routers" in u["pools"][0]["error"] and u["pools"][0]["next"] is None
    assert await k.next_address("web", "ovn1") == (
        None,
        "uplink UP's api pools have no free address",
    )
    # an uplink LXD can't parse, or one that's gone: listed, its pools removable
    ops.uplink_config["ipv4.gateway"] = "garbage"
    [u] = await k.uplinks()
    assert "can't be read" in u["error"] and len(u["pools"]) == 2
    ops.uplinks = _none
    gone = await k.uplinks()
    assert gone == [
        {"name": "UP", "missing": True, "error": "this uplink is gone", "pools": gone[0]["pools"]}
    ]
    k.delete_pool(p["id"], "admin")
    with pytest.raises(Problem, match="no pool"):
        k.delete_pool(p["id"], "admin")
    actions = [e["action"] for e in store.audit_entries()]
    assert actions.count("k3s.pool.delete") == 1


async def _none():
    return []


async def test_pool_routes(svc):  # noqa: F811
    app = create_app(services=svc, static_dir=None)
    ops = FakeOps()
    k = svc.experimental["k3s"]
    k.ops = lambda: ops
    base = "/api/experimental/k3s"
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        assert (await c.get(f"{base}/uplinks")).status_code == 403
        body = {"addresses": "198.51.100.10-"}
        assert (await c.post(f"{base}/uplinks/UP/pools", json=body, headers=h)).status_code == 403
        assert (await c.delete(f"{base}/pools/1", headers=h)).status_code == 403
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        r = await c.post(f"{base}/uplinks/UP/pools", json={"addresses": "198.51.100.99"}, headers=h)
        assert r.status_code == 400 and "overlaps" in r.text
        r = await c.post(
            f"{base}/uplinks/UP/pools", json={"addresses": "198.51.100.10-"}, headers=h
        )
        assert r.json()["pool"] == "198.51.100.10-198.51.100.49"
        pid = r.json()["id"]
        [u] = (await c.get(f"{base}/uplinks")).json()
        assert u["pools"][0]["next"] == "198.51.100.10" and u["gateway"] == "198.51.100.1"
        o = (await c.get(f"{base}/projects/web/options")).json()
        assert o["networks"][0]["next_address"] == "198.51.100.10"
        # a failure working it out leaves the form working (D102 review)
        ops.used_addresses = _broken
        o = (await c.get(f"{base}/projects/web/options")).json()
        assert (
            o["networks"][0]["next_address"] is None and "LXD down" in o["networks"][0]["next_note"]
        )
        assert (await c.delete(f"{base}/pools/{pid}", headers=h)).json() == {"status": "deleted"}
        assert (await c.delete(f"{base}/pools/{pid}", headers=h)).status_code == 404
        ops.uplinks = _broken
        assert (await c.get(f"{base}/uplinks")).status_code == 502
        k.ops = lambda: None
        assert (await c.get(f"{base}/uplinks")).status_code == 503


async def _broken(*a):
    raise LXDError("LXD down", 500)


# --- network pools (K4c) ------------------------------------------------------------------


def _net(**config):
    base = {"ipv4.address": "198.51.100.1/24", "ipv4.dhcp.ranges": "198.51.100.100-198.51.100.199"}
    return addresses.Network.of("blue", "default", {**base, **config})


def test_a_network_pool():
    net = _net()
    assert net.router == addresses.IPv4("198.51.100.1") and not net.nat and net.dhcp
    a = addresses.address
    assert addresses.parse_network_pool(net, "198.51.100.10-") == (
        a("198.51.100.10"),
        a("198.51.100.99"),
    )
    assert addresses.parse_network_pool(net, "198.51.100.200-") == (
        a("198.51.100.200"),
        a("198.51.100.254"),
    )
    assert addresses.parse_network_pool(net, "198.51.100.20-198.51.100.29") == (
        a("198.51.100.20"),
        a("198.51.100.29"),
    )
    with pytest.raises(ValueError, match="start in the network's subnet"):
        addresses.parse_network_pool(net, "203.0.113.5-")
    addresses.check_network_pool(net, a("198.51.100.10"), a("198.51.100.20"))
    for lo, hi, says in (
        ("198.51.100.20", "198.51.100.10", "is before"),
        ("203.0.113.1", "203.0.113.9", "isn't inside blue's subnet"),
        ("198.51.100.0", "198.51.100.9", "network or broadcast"),
        ("198.51.100.1", "198.51.100.9", "the network's own address"),
        ("198.51.100.90", "198.51.100.110", "overlaps the network's DHCP range"),
    ):
        with pytest.raises(ValueError, match=says):
            addresses.check_network_pool(net, a(lo), a(hi))
    with pytest.raises(ValueError, match="overlaps the pool"):
        addresses.check_network_pool(
            net, a("198.51.100.10"), a("198.51.100.20"), [(a("198.51.100.15"), a("198.51.100.30"))]
        )
    whole = _net(**{"ipv4.dhcp.ranges": ""})
    with pytest.raises(ValueError, match="hands out its whole subnet"):
        addresses.check_network_pool(whole, a("198.51.100.10"), a("198.51.100.20"))
    # DHCP off: OVN still gives instances the whole subnet bar the ranges (review)
    off = _net(**{"ipv4.dhcp": "false", "ipv4.dhcp.ranges": ""})
    with pytest.raises(ValueError, match="hands out its whole subnet"):
        addresses.check_network_pool(off, a("198.51.100.10"), a("198.51.100.20"))
    with pytest.raises(ValueError, match="overlaps the network's DHCP range"):
        addresses.check_network_pool(
            _net(**{"ipv4.dhcp": "false"}), a("198.51.100.90"), a("198.51.100.110")
        )
    none = addresses.Network.of("x", "default", {"ipv4.address": "none"})
    with pytest.raises(ValueError, match="has no IPv4 subnet"):
        addresses.check_network_pool(none, a("198.51.100.10"), a("198.51.100.20"))
    assert _net(**{"ipv4.nat": "true"}).nat


def test_where_a_network_pool_could_start():
    assert addresses.suggest(_net()) == "198.51.100.2"
    first = _net(**{"ipv4.dhcp.ranges": "198.51.100.2-198.51.100.50,198.51.100.52-198.51.100.254"})
    assert addresses.suggest(first) == "198.51.100.51"
    assert addresses.suggest(_net(**{"ipv4.dhcp.ranges": ""})) is None  # DHCP has it all
    assert addresses.suggest(_net(**{"ipv4.dhcp": "false", "ipv4.dhcp.ranges": ""})) is None
    assert addresses.suggest(addresses.Network.of("x", "default", {})) is None
