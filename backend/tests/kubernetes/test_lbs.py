"""MicroCloud addresses for Services (D102, K4a): the controller against a fake LXD and a
small in-memory Kubernetes API."""

import pytest

from mcui.kubernetes import lbs
from mcui.kubernetes.apps import AppSpec, Port
from mcui.lxd.client import LXDError
from tests.kubernetes.test_k3s import FakeOps, k3s_with, spec, svc  # noqa: F401
from tests.kubernetes.test_stacks import KUBECONFIG, k8s  # noqa: F401

SVC = "/api/v1/namespaces/shop/services"


def node(name, ip, ready=True, cordoned=False):
    return {
        "metadata": {"name": name},
        "spec": {"unschedulable": True} if cordoned else {},
        "status": {
            "conditions": [{"type": "Ready", "status": "True" if ready else "False"}],
            "addresses": [{"type": "InternalIP", "address": ip}],
        },
    }


def lb_service(name, uid, ports=((80, 30080),), annotations=None, protocol="TCP"):
    return {
        "metadata": {
            "name": name,
            "namespace": "shop",
            "uid": uid,
            "annotations": annotations or {},
        },
        "spec": {
            "type": "LoadBalancer",
            "ports": [
                {"port": p, "nodePort": n, "protocol": protocol, "targetPort": p} for p, n in ports
            ],
        },
    }


@pytest.fixture
def cluster(k8s):  # noqa: F811
    ops = FakeOps()
    k, _ = k3s_with(ops)
    k._insert("web", spec(), "admin", 0)
    k._set("web", state="ready")
    k.stacks.kubeconfig = lambda project: KUBECONFIG
    k8s.objects["/api/v1/nodes/dev-1"] = node("dev-1", "10.0.0.11")
    k8s.objects["/api/v1/nodes/dev-2"] = node("dev-2", "10.0.0.12")
    k8s.objects["/api/v1/nodes/dev-3"] = node("dev-3", "10.0.0.13", ready=False)
    return k, ops


async def test_a_service_gets_an_address_and_keeps_it(cluster, k8s):  # noqa: F811
    k, ops = cluster
    # no services pool yet: said, nothing made
    k8s.objects[f"{SVC}/web-public"] = lb_service("web-public", "u1", ((80, 30080), (443, 30443)))
    state = await k.lbs.sync("web")
    assert ops.svc_lbs == {}
    assert "has no services pool" in state.services["shop/web-public"]["error"]
    await k.add_pool("UP", "203.0.113.16/29", "services", "", "admin")
    state = await k.lbs.sync("web")
    [(address, lb)] = ops.svc_lbs.items()
    assert address == "203.0.113.17" and state.services["shop/web-public"]["address"] == address
    # a backend per ready node and port, each to its NodePort; the not-ready node left out
    assert sorted((b["name"], b["target_address"], b["target_port"]) for b in lb["backends"]) == [
        ("dev-1-0", "10.0.0.11", "30080"),
        ("dev-1-1", "10.0.0.11", "30443"),
        ("dev-2-0", "10.0.0.12", "30080"),
        ("dev-2-1", "10.0.0.12", "30443"),
    ]
    assert [(p["listen_port"], p["target_backend"]) for p in lb["ports"]] == [
        ("80", ["dev-1-0", "dev-2-0"]),
        ("443", ["dev-1-1", "dev-2-1"]),
    ]
    assert lb["config"] == {
        lbs.TAG_CLUSTER: "web",
        lbs.TAG_SERVICE: "shop/web-public",
        lbs.TAG_UID: "u1",
    }
    service = k8s.objects[f"{SVC}/web-public"]
    assert service["status"]["loadBalancer"]["ingress"] == [{"ip": address}]
    # nothing changed: nothing written
    patches = len(k8s.status_patches)
    await k.lbs.sync("web")
    assert ("put-lb", address) not in ops.calls and len(k8s.status_patches) == patches
    # a node cordoned (an upgrade's drain): out; back when uncordoned
    k8s.objects["/api/v1/nodes/dev-2"]["spec"]["unschedulable"] = True
    await k.lbs.sync("web")
    assert {b["name"] for b in ops.svc_lbs[address]["backends"]} == {"dev-1-0", "dev-1-1"}
    del k8s.objects["/api/v1/nodes/dev-2"]["spec"]["unschedulable"]
    await k.lbs.sync("web")
    assert len(ops.svc_lbs[address]["backends"]) == 4
    # the cluster unreachable: nothing removed
    ops.fail_lbs_list = True
    state = await k.lbs.sync("web")
    assert "LXD is busy" in state.error and address in ops.svc_lbs
    ops.fail_lbs_list = False
    # the Service gone: its load balancer too
    del k8s.objects[f"{SVC}/web-public"]
    state = await k.lbs.sync("web")
    assert ops.svc_lbs == {} and state.services == {}


async def test_an_asked_for_address_others_and_what_isnt_ours(cluster, k8s):  # noqa: F811
    k, ops = cluster
    await k.add_pool("UP", "203.0.113.16/29", "services", "", "admin")
    ask = {"microcloud-ui/address": "203.0.113.20"}
    k8s.objects[f"{SVC}/a"] = lb_service("a", "ua", annotations=ask)
    k8s.objects[f"{SVC}/b"] = lb_service(
        "b", "ub", annotations={"microcloud-ui/address": "198.51.100.9"}
    )
    dns = lb_service("dns", "ud", ((53, 30053),), protocol="UDP")
    k8s.objects[f"{SVC}/dns"] = dns
    k8s.objects[f"{SVC}/sctp"] = lb_service("sctp", "us", protocol="SCTP")
    other = lb_service("metal", "um")
    other["spec"]["loadBalancerClass"] = "example.com/other"
    k8s.objects[f"{SVC}/metal"] = other
    k8s.objects["/api/v1/namespaces/kube-system/services/traefik"] = {
        **lb_service("traefik", "ut"),
        "metadata": {"name": "traefik", "namespace": "kube-system", "uid": "ut"},
    }
    plain = lb_service("inside", "ui")
    plain["spec"]["type"] = "ClusterIP"
    k8s.objects[f"{SVC}/inside"] = plain
    # someone else's load balancer on the network: never touched
    ops.svc_lbs["203.0.113.30"] = {"config": {}, "backends": [], "ports": []}
    state = await k.lbs.sync("web")
    seen = state.services
    assert seen["shop/a"]["address"] == "203.0.113.20"
    assert "isn't in a services pool" in seen["shop/b"]["error"]
    assert seen["shop/dns"]["address"] == "203.0.113.17"
    assert ops.svc_lbs["203.0.113.17"]["ports"][0]["protocol"] == "udp"
    assert seen["shop/sctp"]["error"] == "no TCP or UDP ports"
    assert set(seen) == {"shop/a", "shop/b", "shop/dns", "shop/sctp"}  # not metal, traefik, inside
    assert "203.0.113.30" in ops.svc_lbs
    # asking for another address: moved
    k8s.objects[f"{SVC}/a"]["metadata"]["annotations"] = {"microcloud-ui/address": "203.0.113.21"}
    await k.lbs.sync("web")
    assert "203.0.113.20" not in ops.svc_lbs and "203.0.113.21" in ops.svc_lbs
    # one taken by something else after the pick: the next
    ops.lb_taken.add("203.0.113.18")
    k8s.objects[f"{SVC}/c"] = lb_service("c", "uc")
    state = await k.lbs.sync("web")
    assert state.services["shop/c"]["address"] == "203.0.113.19"
    # no node ready: kept as it is, and said
    for n in ("dev-1", "dev-2"):
        k8s.objects[f"/api/v1/nodes/{n}"]["status"]["conditions"][0]["status"] = "False"
    state = await k.lbs.sync("web")
    assert state.services["shop/c"] == {
        "namespace": "shop",
        "name": "c",
        "ports": ["80/TCP"],
        "address": "203.0.113.19",
        "error": "no node is ready to take its traffic",
    }
    # the cluster deleted: each of its Services' load balancers too, others' kept
    await k.lbs.remove_all(ops, "web", "ovn1")
    assert list(ops.svc_lbs) == ["203.0.113.30"]


async def test_an_apps_public_ports(cluster, k8s):  # noqa: F811
    k, ops = cluster
    kicked = []
    k.stacks.changed = lambda: kicked.append(1)
    app = AppSpec(
        "shop", "kuma", "louislam/uptime-kuma:2", ports=[Port(3001, public=True), Port(9000)]
    )
    await k.stacks.deploy("web", app, {}, "admin")
    pub = k8s.objects[f"{SVC}/kuma-public"]
    assert pub["spec"]["type"] == "LoadBalancer"
    assert [p["port"] for p in pub["spec"]["ports"]] == [3001]
    assert [p["port"] for p in k8s.objects[f"{SVC}/kuma"]["spec"]["ports"]] == [3001, 9000]
    assert kicked
    pub["status"] = {"loadBalancer": {"ingress": [{"ip": "203.0.113.17"}]}}
    got = await k.stacks.app("web", "shop", "kuma")
    assert got["public"] == {
        "service": "kuma-public",
        "address": "203.0.113.17",
        "ports": ["3001/TCP"],
    }
    # asked for an address, then no public port: the Service goes
    app.address = "203.0.113.20"
    await k.stacks.update("web", app, {}, "admin")
    assert k8s.objects[f"{SVC}/kuma-public"]["metadata"]["annotations"] == {
        "microcloud-ui/address": "203.0.113.20"
    }
    app.address = ""
    app.ports = [Port(3001)]
    await k.stacks.update("web", app, {}, "admin")
    assert f"{SVC}/kuma-public" not in k8s.objects
    assert (await k.stacks.app("web", "shop", "kuma"))["public"] == {}
    app.ports = [Port(3001, public=True)]
    await k.stacks.update("web", app, {}, "admin")
    await k.stacks.delete("web", "shop", "kuma", False, "admin")
    assert f"{SVC}/kuma-public" not in k8s.objects


async def test_the_loop_runs_and_stops(cluster, k8s):  # noqa: F811
    import asyncio

    k, ops = cluster
    await k.add_pool("UP", "203.0.113.16/29", "services", "", "admin")
    k8s.objects[f"{SVC}/web-public"] = lb_service("web-public", "u1")
    k.lbs.interval = 0.01
    await k.start()
    for _ in range(100):
        if ops.svc_lbs:
            break
        await asyncio.sleep(0.01)
    assert ops.svc_lbs
    k.lbs.kick()
    await k.aclose()
    assert k._lbs_task.done()


async def test_routes_and_the_app_starting(svc, k8s):  # noqa: F811
    from mcui.api.deps import CSRF_HEADER
    from mcui.main import create_app
    from tests.kubernetes.test_k3s import finish
    from tests.test_api import client, login

    app = create_app(services=svc, static_dir=None)
    ops = FakeOps()
    k = svc.kubernetes
    k.ops = lambda: ops
    k.poll = 0
    base = "/api/kubernetes/projects/web"
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        assert (await c.get(f"{base}/addresses")).status_code == 404
        await k.create("web", spec(1), "admin")
        await finish(k)
        k._set("web", kubeconfig=KUBECONFIG)
        k8s.objects["/api/v1/nodes/dev-1"] = node("dev-1", "10.0.0.11")
        r = (await c.get(f"{base}/addresses")).json()
        assert r["next"] is None and "no services pool" in r["why"] and r["services"] == []
        await k.add_pool("UP", "203.0.113.16/29", "services", "", "admin")
        body = {"stack": "shop", "name": "kuma", "image": "louislam/uptime-kuma:2"}
        body["ports"] = [{"port": 3001, "public": True}]
        body["address"] = "198.51.100.200"  # not in a pool: said at once (review)
        r = await c.post(f"{base}/apps", json=body, headers=h)
        assert r.status_code == 400 and "isn't in a services pool" in r.text
        r = await c.put(f"{base}/apps/shop/kuma", json=body, headers=h)
        assert r.status_code == 400
        body["address"] = ""
        r = await c.post(f"{base}/apps", json=body, headers=h)
        assert r.status_code == 200, r.text
        # asked for otherwise (kubectl): said on the app's page
        pub = k8s.objects["/api/v1/namespaces/shop/services/kuma-public"]["metadata"]
        pub["annotations"] = {"microcloud-ui/address": "198.51.100.200"}
        k8s.objects["/api/v1/namespaces/shop/services/kuma-public"].setdefault("metadata", {})[
            "uid"
        ] = "u1"
        for p in k8s.objects["/api/v1/namespaces/shop/services/kuma-public"]["spec"]["ports"]:
            p["nodePort"] = 31001
        await k.lbs.sync("web")
        got = (await c.get(f"{base}/apps/shop/kuma")).json()
        assert "isn't in a services pool" in got["public"]["error"]
        r = (await c.get(f"{base}/addresses")).json()
        assert r["next"] == "203.0.113.17"
        assert [s["name"] for s in r["services"]] == ["kuma-public"]

        async def down():
            raise LXDError("LXD is busy", 503)

        ops.uplinks = down  # LXD can't be asked: said, not a failure
        k.lbs._next.clear()  # (asked at most every 30 s)
        r = (await c.get(f"{base}/addresses")).json()
        assert r["next"] is None and r["why"]


async def test_features_start_and_stop_with_the_app(svc):  # noqa: F811
    from mcui.main import create_app

    create_app(services=svc, static_dir=None)  # mounts the feature
    k = svc.kubernetes
    started = []

    async def boom():
        started.append(1)
        raise RuntimeError("no")

    k.start = boom  # a feature that won't start never stops the app
    await svc.start()
    assert started
    await svc.aclose()


def test_an_address_is_for_public_ports():
    from mcui.kubernetes import apps

    app = AppSpec("shop", "kuma", "x", ports=[Port(3001)], address="203.0.113.20")
    with pytest.raises(ValueError, match="tick one"):
        apps.check(app, {})
    app.ports = [Port(3001, public=True)]
    apps.check(app, {})
    for bad in ("203.0.113", "203.0.113.256", "x"):
        app.address = bad
        with pytest.raises(ValueError, match="isn't an IPv4 address"):
            apps.check(app, {})
    # kept with the app's form, and read back
    form = apps.form_of(
        apps.deployment(
            AppSpec("shop", "kuma", "x", ports=[Port(1, public=True)], address="203.0.113.20")
        )
    )
    assert apps.spec_of("shop", form).ports[0].public


async def test_an_asked_for_address_in_use(cluster, k8s):  # noqa: F811
    k, ops = cluster
    await k.add_pool("UP", "203.0.113.16/29", "services", "", "admin")
    ops.lb_taken.add("203.0.113.20")
    ask = {"microcloud-ui/address": "203.0.113.20"}
    k8s.objects[f"{SVC}/a"] = lb_service("a", "ua", annotations=ask)
    state = await k.lbs.sync("web")
    assert state.services["shop/a"]["error"] == "203.0.113.20 is in use"


async def test_review_cases(cluster, k8s, caplog):  # noqa: F811
    k, ops = cluster
    await k.add_pool("UP", "203.0.113.16/29", "services", "", "admin")
    # a Service that can't have one: said; an existing load balancer of it goes
    k8s.objects[f"{SVC}/a"] = lb_service("a", "ua")
    await k.lbs.sync("web")
    assert "203.0.113.17" in ops.svc_lbs
    k8s.objects[f"{SVC}/a"]["spec"]["allocateLoadBalancerNodePorts"] = False
    state = await k.lbs.sync("web")
    assert "needs NodePorts" in state.services["shop/a"]["error"] and ops.svc_lbs == {}
    six = lb_service("six", "u6")
    six["spec"]["ipFamilies"] = ["IPv6"]
    k8s.objects[f"{SVC}/six"] = six
    state = await k.lbs.sync("web")
    assert state.services["shop/six"]["error"].startswith("IPv6 only")
    # externalTrafficPolicy Local: only the nodes with its ready pods
    local = lb_service("local", "ul")
    local["spec"]["externalTrafficPolicy"] = "Local"
    k8s.objects[f"{SVC}/local"] = local
    state = await k.lbs.sync("web")
    assert "no node has its pods ready" in state.services["shop/local"]["error"]
    k8s.objects["/apis/discovery.k8s.io/v1/namespaces/shop/endpointslices/local-x"] = {
        "metadata": {"namespace": "shop", "labels": {"kubernetes.io/service-name": "local"}},
        "endpoints": [
            {"nodeName": "dev-2", "conditions": {"ready": True}},
            {"nodeName": "dev-1", "conditions": {"ready": False}},
        ],
    }
    k8s.objects["/apis/discovery.k8s.io/v1/namespaces/shop/endpointslices/nameless"] = {
        "metadata": {"namespace": "shop"}
    }
    state = await k.lbs.sync("web")
    address = state.services["shop/local"]["address"]
    assert {b["name"] for b in ops.svc_lbs[address]["backends"]} == {"dev-2-0"}
    # moving to an address it can't have: the old one kept, and said
    local["metadata"]["annotations"] = {"microcloud-ui/address": "198.51.100.9"}
    state = await k.lbs.sync("web")
    assert state.services["shop/local"]["address"] == address
    assert state.services["shop/local"]["error"].startswith(f"kept on {address}:")
    # re-made (a new uid) asking for its old address: free again in the same pass
    local["metadata"]["annotations"] = {"microcloud-ui/address": address}
    local["metadata"]["uid"] = "ul2"
    state = await k.lbs.sync("web")
    assert state.services["shop/local"] == {
        **state.services["shop/local"],
        "address": address,
        "error": "",
    }
    assert ops.svc_lbs[address]["config"][lbs.TAG_UID] == "ul2"
    # a cluster's share of the pools
    k.lbs_max = None
    old = lbs.MAX_PER_CLUSTER
    lbs.MAX_PER_CLUSTER = 1
    try:
        k8s.objects[f"{SVC}/more"] = lb_service("more", "um")
        state = await k.lbs.sync("web")
        assert "at most 1 Services" in state.services["shop/more"]["error"]
    finally:
        lbs.MAX_PER_CLUSTER = old
    # being deleted: hands off; then remove_all, and a network that's gone
    k._set("web", state="deleting")
    del k8s.objects[f"{SVC}/local"]
    await k.lbs.sync("web")
    assert address in ops.svc_lbs  # not touched by a pass
    await k.lbs.remove_all(ops, "web", "ovn1")
    assert ops.svc_lbs == {}
    ops.fail_lbs_list = True

    async def gone(project, network):
        from mcui.lxd.client import LXDError

        raise LXDError("network not found", 404)

    ops.load_balancers = gone
    await k.lbs.remove_all(ops, "web", "ovn1")  # nothing to remove


async def test_the_loop_survives_and_the_next_address_is_cached(cluster, k8s):  # noqa: F811
    import asyncio

    k, ops = cluster
    calls = []

    def rows():
        calls.append(1)
        raise RuntimeError("database is locked")

    k.rows = rows
    k.lbs.interval = 0.01
    task = asyncio.create_task(k.lbs.run())
    for _ in range(100):
        if len(calls) > 1:
            break
        await asyncio.sleep(0.01)
    task.cancel()
    assert len(calls) > 1  # carried on
    await k.add_pool("UP", "203.0.113.16/29", "services", "", "admin")
    assert (await k.lbs.next_free("web", "ovn1"))[0] == "203.0.113.17"
    ops.used.append(__import__("ipaddress").ip_network("203.0.113.17/32"))
    assert (await k.lbs.next_free("web", "ovn1"))[0] == "203.0.113.17"  # cached
    # review: one just chosen for a deploy isn't offered on the pages
    k.lbs._next.clear()
    ops.used.clear()
    k.lbs._held["web"] = {"203.0.113.17": __import__("time").monotonic()}
    assert (await k.lbs.next_free("web", "ovn1"))[0] == "203.0.113.18"


def test_names_and_addresses_refused():
    from mcui.kubernetes import apps

    with pytest.raises(ValueError, match="can't end in -public"):
        apps.check(AppSpec("shop", "web-public", "x"), {})
    app = AppSpec("shop", "kuma", "x", ports=[Port(1, public=True)], address="01.2.3.4")
    with pytest.raises(ValueError, match="isn't an IPv4 address"):
        apps.check(app, {})


async def test_a_public_service_not_its_own(cluster, k8s):  # noqa: F811
    from mcui.kubernetes.stacks import Problem

    k, _ = cluster
    k8s.objects["/api/v1/namespaces/shop"] = {
        "metadata": {"name": "shop", "labels": {"app.kubernetes.io/managed-by": "microcloud-ui"}}
    }
    k8s.objects[f"{SVC}/web-public"] = {
        "metadata": {
            "name": "web-public",
            "namespace": "shop",
            "labels": {"app.kubernetes.io/name": "other"},
        }
    }
    app = AppSpec("shop", "web", "nginx", ports=[Port(80, public=True)])
    with pytest.raises(Problem, match="isn't this app's"):
        await k.stacks.deploy("web", app, {}, "admin")
    app.ports = [Port(80)]
    await k.stacks.deploy("web", app, {}, "admin")
    assert (await k.stacks.app("web", "shop", "web"))["public"] == {}  # not shown as its own
    await k.stacks.delete("web", "shop", "web", False, "admin")
    assert f"{SVC}/web-public" in k8s.objects  # not deleted with it


async def test_network_pools_first_on_a_routed_network(cluster, k8s):  # noqa: F811
    """K4c: a routed OVN network's own pools before the uplink's; not on a NAT'd one."""
    k, ops = cluster
    routed = {
        "ipv4.address": "10.1.0.1/24",
        "ipv4.nat": "false",
        "ipv4.dhcp.ranges": "10.1.0.100-10.1.0.199",
        "network": "UP",
    }
    ops.ovn = [("default", "ovn1", dict(routed))]
    await k.add_pool("UP", "203.0.113.16/29", "services", "", "admin")
    with pytest.raises(Exception, match="overlaps the network's DHCP range"):
        await k.add_network_pool("default", "ovn1", "10.1.0.150-", "services", "", "admin")
    with pytest.raises(Exception, match="no OVN network"):
        await k.add_network_pool("default", "nope", "10.1.0.10-", "services", "", "admin")
    with pytest.raises(Exception, match="a pool is for"):
        await k.add_network_pool("default", "ovn1", "10.1.0.10-", "magic", "", "admin")
    ops.features_networks = "true"  # web's clusters use its own networks, not default's
    with pytest.raises(Exception, match="can't use ovn1: their networks are web's"):
        await k.add_network_pool("default", "ovn1", "10.1.0.10-", "services", "web", "admin")
    ops.features_networks = "false"
    added = await k.add_network_pool(
        "default", "ovn1", "10.1.0.10-10.1.0.11", "services", "web", "admin"
    )
    assert added["network"] == "default/ovn1" and added["pool"] == "10.1.0.10-10.1.0.11"
    assert [n["suggest"] for n in await k.networks()] == ["10.1.0.2"]
    # uplink pools don't list it; the network's do, with its next free address
    assert all(p["network"] == "" for p in k.pools("UP"))
    [n] = await k.networks()
    assert (n["subnet"], n["nat"], n["dhcp_ranges"]) == (
        "10.1.0.0/24",
        False,
        "10.1.0.100-10.1.0.199",
    )
    assert [(p["next"], p["error"]) for p in n["pools"]] == [("10.1.0.10", "")]
    # Services take the network's first, then the uplink's when it's full
    k8s.objects[f"{SVC}/a"] = lb_service("a", "ua")
    k8s.objects[f"{SVC}/b"] = lb_service("b", "ub")
    k8s.objects[f"{SVC}/c"] = lb_service("c", "uc")
    state = await k.lbs.sync("web")
    assert [state.services[f"shop/{x}"]["address"] for x in "abc"] == [
        "10.1.0.10",
        "10.1.0.11",
        "203.0.113.17",
    ]
    # an asked-for address in the network's pool is allowed
    assert await k.in_pool("web", "ovn1", "services", "10.1.0.11") == ""
    # NAT'd: its pools aren't used, and said
    ops.ovn = [("default", "ovn1", {**routed, "ipv4.nat": "true"})]
    got, why = await k.next_address(
        "web",
        "ovn1",
        "services",
        [
            "203.0.113.17",
            "203.0.113.18",
            "203.0.113.19",
            "203.0.113.20",
            "203.0.113.21",
            "203.0.113.22",
        ],
    )
    assert got is None and "it's NAT'd" in why
    assert "isn't in a services pool" in await k.in_pool("web", "ovn1", "services", "10.1.0.11")
    # full: said; a network changed since: its pool shown with why
    ops.ovn = [("default", "ovn1", dict(routed))]
    ops.net_used = [__import__("ipaddress").ip_network("10.1.0.10/31")]
    got, why = await k.next_address(
        "web",
        "ovn1",
        "services",
        [
            "203.0.113.17",
            "203.0.113.18",
            "203.0.113.19",
            "203.0.113.20",
            "203.0.113.21",
            "203.0.113.22",
        ],
    )
    assert got is None and "own services pools have no free address" in why
    ops.ovn = [("default", "ovn1", {**routed, "ipv4.dhcp.ranges": "10.1.0.5-10.1.0.199"})]
    [n] = await k.networks()
    assert "overlaps the network's DHCP range" in n["pools"][0]["error"]
    got, _ = await k.next_address("web", "ovn1", "services")
    assert got is not None and got.startswith("203.0.113.")  # skipped: the uplink's
    # odd settings: said, not a crash
    ops.ovn = [("default", "ovn1", {"ipv4.address": "nonsense"})]
    [n] = await k.networks()
    assert "can't be read" in n["error"]
    assert await k.in_pool("web", "ovn1", "services", "10.1.0.11") != ""
    with pytest.raises(Exception, match="can't be read"):
        await k.add_network_pool("default", "ovn1", "10.1.0.12", "services", "", "admin")
    # the pool goes, audited with its network
    k.delete_pool(added["id"], "admin")
    assert k.pools(network=("default", "ovn1")) == []


async def test_network_pool_routes(svc):  # noqa: F811
    from mcui.api.deps import CSRF_HEADER
    from mcui.main import create_app
    from tests.test_api import client, login

    app = create_app(services=svc, static_dir=None)
    ops = FakeOps()
    ops.ovn = [
        (
            "default",
            "blue",
            {
                "ipv4.address": "10.1.0.1/24",
                "ipv4.dhcp": "false",
                "ipv4.dhcp.ranges": "10.1.0.200-10.1.0.254",
                "network": "UP",
            },
        )
    ]
    k = svc.kubernetes
    k.ops = lambda: ops
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        r = await c.post(
            "/api/kubernetes/networks/default/blue/pools",
            json={"addresses": "10.1.0.10-", "use": "api"},
            headers=h,
        )
        assert r.status_code == 200, r.text
        r = await c.post(
            "/api/kubernetes/networks/default/blue/pools",
            json={"addresses": "10.1.0.0", "use": "api"},
            headers=h,
        )
        assert r.status_code == 400
        [n] = (await c.get("/api/kubernetes/networks")).json()
        assert n["pools"][0]["first"] == "10.1.0.10" and n["pools"][0]["last"] == "10.1.0.199"

        async def down():
            raise LXDError("busy", 503)

        ops.ovn_networks = down
        assert (await c.get("/api/kubernetes/networks")).status_code == 502
        r = await c.post(
            "/api/kubernetes/networks/default/blue/pools",
            json={"addresses": "10.1.0.5", "use": "api"},
            headers=h,
        )
        assert r.status_code == 502
    async with client(app) as c:
        await login(c, "viewer", "viewerpw")
        assert (await c.get("/api/kubernetes/networks")).status_code == 403
    k.ops = lambda: None
    async with client(app) as c:
        await login(c, "admin", "adminpw")
        assert (await c.get("/api/kubernetes/networks")).status_code == 503


async def test_network_pools_review_cases(cluster, k8s):  # noqa: F811
    k, ops = cluster
    routed = {
        "ipv4.address": "10.1.0.1/24",
        "ipv4.dhcp.ranges": "10.1.0.100-10.1.0.199",
        "network": "UP",
    }
    ops.ovn = [("default", "ovn1", dict(routed))]
    await k.add_network_pool("default", "ovn1", "10.1.0.10-10.1.0.19", "services", "other", "admin")
    # another project's pool isn't this cluster's
    got, _ = await k.next_address("web", "ovn1", "services")
    assert got is None
    assert "isn't in a services pool" in await k.in_pool("web", "ovn1", "services", "10.1.0.11")
    mine = await k.add_network_pool(
        "default", "ovn1", "10.1.0.20-10.1.0.29", "services", "web", "admin"
    )
    assert await k.in_pool("web", "ovn1", "services", "10.1.0.21") == ""
    # the DHCP ranges grew over it: no longer offered, nor accepted when asked for
    ops.ovn = [("default", "ovn1", {**routed, "ipv4.dhcp.ranges": "10.1.0.5-10.1.0.199"})]
    got, why = await k.next_address("web", "ovn1", "services")
    assert got is None and "1 of ovn1's own services pools no longer fit it" in why
    assert "no longer fits ovn1" in await k.in_pool("web", "ovn1", "services", "10.1.0.21")
    # the network deleted: its pools still listed, to be deleted
    ops.ovn = []
    gone = [n for n in await k.networks() if n["name"] == "ovn1"]
    assert gone[0]["error"] == "this network is gone" and len(gone[0]["pools"]) == 2
    k.delete_pool(mine["id"], "admin")


async def test_an_address_chosen_for_a_deploy_is_held():
    """D116 review: a template's address is chosen before its Service exists; two quick
    deploys never get the same one, nor one another Service asks for."""
    import asyncio
    from types import SimpleNamespace

    from mcui.kubernetes.apps import ADDRESS_ANNOTATION

    skips = []
    pool = ["192.0.2.10", "192.0.2.11", "192.0.2.12", "192.0.2.13"]

    async def next_address(project, network, use, skip=()):
        skips.append(sorted(skip))
        taken = {s.split("/")[0] for s in skip}
        return next((a for a in pool if a not in taken), None), ""

    class Client:
        async def get(self, path):
            return {
                "items": [
                    {
                        "metadata": {
                            "namespace": "web",
                            "name": "shop",
                            "uid": "u1",
                            "annotations": {ADDRESS_ANNOTATION: "192.0.2.10"},
                        },
                        "spec": {
                            "type": "LoadBalancer",
                            "ports": [{"port": 80, "nodePort": 30080}],
                        },
                    }
                ]
            }

    k3s = SimpleNamespace(
        _pick_lock=asyncio.Lock(),
        next_address=next_address,
        stacks=SimpleNamespace(client=lambda p: Client()),
    )
    ctl = lbs.Controller(k3s)
    ctl._next["web"] = (0.0, ("stale", ""))
    assert await ctl.choose("web", "ovn1") == "192.0.2.11"  # .10 is asked for
    assert await ctl.choose("web", "ovn1") == "192.0.2.12"  # .11 is held
    assert skips[-1] == ["192.0.2.10/32", "192.0.2.11/32"]
    assert "web" not in ctl._next  # the pages' cached next free moved on
    # a preview only looks: its deploy, straight after, gets the same one (live, D116)
    assert await ctl.choose("web", "ovn1", hold=False) == "192.0.2.13"
    assert await ctl.choose("web", "ovn1") == "192.0.2.13"
    live = ctl._held["web"]  # the record itself, not a copy put back (review)
    await ctl.choose("web", "ovn1", hold=False)
    assert ctl._held["web"] is live
    # a template's other addresses are skipped (review: TeslaMate's two apps)
    assert await ctl.choose("web", "ovn1", hold=False, skip=["192.0.2.13"]) is None  # none left
    ctl.release("web", "192.0.2.13")  # its deploy made nothing: free again
    assert await ctl.choose("web", "ovn1") == "192.0.2.13"


async def test_a_typed_address_is_checked():
    """Owner, 2026-12-21: an address a deploy names is refused when another Service asks
    for it or has it, or another deploy just chose it; the app's own Service and the
    deploy's own choice are fine."""
    import asyncio
    from types import SimpleNamespace

    from mcui.kubernetes.apps import ADDRESS_ANNOTATION

    def service(ns, name, asked="", has=""):
        return {
            "metadata": {
                "namespace": ns,
                "name": name,
                "uid": name,
                "annotations": {ADDRESS_ANNOTATION: asked} if asked else {},
            },
            "spec": {"type": "LoadBalancer", "ports": [{"port": 80, "nodePort": 30080}]},
            "status": {"loadBalancer": {"ingress": [{"ip": has}] if has else []}},
        }

    items = [
        service("shop", "web-public", asked="192.0.2.10"),
        service("blog", "wp-public", has="192.0.2.11"),
    ]

    class Client:
        async def get(self, path):
            return {"items": items}

    k3s = SimpleNamespace(
        _pick_lock=asyncio.Lock(), stacks=SimpleNamespace(client=lambda p: Client())
    )
    ctl = lbs.Controller(k3s)
    new = ("games", "mc-public")
    assert "another app's (shop/web): choose another, or leave it empty" in await ctl.taken(
        "web", "192.0.2.10", new
    )
    assert "(blog/wp)" in await ctl.taken("web", "192.0.2.11", new)  # has it already
    assert await ctl.taken("web", "192.0.2.10", ("shop", "web-public")) == ""  # its own
    assert await ctl.taken("web", "192.0.2.12", new) == ""
    ctl._held["web"] = {"192.0.2.12": __import__("time").monotonic()}
    assert "just chosen for another deploy" in await ctl.taken("web", "192.0.2.12", new)
    assert await ctl.taken("web", "192.0.2.12", new, ["192.0.2.12"]) == ""  # its own choice
    # review: the cluster's web address (Traefik's) is taken too
    assert "web address" in await ctl.taken("web", "192.0.2.20", new, web="192.0.2.20")
    # the web address on, chosen for it (none asked for): Traefik's own address counts
    from mcui.kubernetes import web

    items.append(service(web.SYSTEM, web.TRAEFIK, has="192.0.2.21"))
    assert f"({web.SYSTEM}/{web.TRAEFIK})" in await ctl.taken("web", "192.0.2.21", new, web="")
    assert await ctl.taken("web", "192.0.2.21", new) == ""  # the web address off
    # review: an edit soon after a template's deploy keeps its address; the hold is over
    ctl._held["web"] = {"192.0.2.10": __import__("time").monotonic()}
    assert await ctl.taken("web", "192.0.2.10", ("shop", "web-public")) == ""
    assert "192.0.2.10" not in ctl._held["web"]


async def test_a_hold_ends_when_its_service_asks(cluster, k8s):  # noqa: F811
    """A deploy's chosen address is held only until its Service asks for it: deleted
    after, the address is free at once (review, D116 T3: one-address pools)."""
    from mcui.kubernetes.apps import ADDRESS_ANNOTATION

    k, ops = cluster
    await k.add_pool("UP", "203.0.113.16/29", "services", "", "admin")
    k.lbs._held["web"] = {"203.0.113.17": __import__("time").monotonic()}
    ann = {ADDRESS_ANNOTATION: "203.0.113.17"}
    k8s.objects[f"{SVC}/web-public"] = lb_service("web-public", "u1", annotations=ann)
    await k.lbs.sync("web")
    assert "203.0.113.17" not in k.lbs._held["web"]
