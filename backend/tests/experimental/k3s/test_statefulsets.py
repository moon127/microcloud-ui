"""StatefulSets and the local storage class (D102, K5a)."""

import pytest

from mcui.experimental.k3s import apps, nodes
from mcui.experimental.k3s.apps import AppSpec, Port, Volume
from mcui.experimental.k3s.stacks import Problem
from tests.experimental.k3s.test_k3s import svc  # noqa: F401
from tests.experimental.k3s.test_lbs import cluster  # noqa: F401
from tests.experimental.k3s.test_stacks import k8s  # noqa: F401

STS = "/apis/apps/v1/namespaces/db/statefulsets/pg"
PVCS = "/api/v1/namespaces/db/persistentvolumeclaims"


def pg(**kw):
    base = dict(
        stack="db",
        name="pg",
        image="postgres:17",
        replicas=3,
        ports=[Port(5432)],
        volume=Volume(10, "/var/lib/postgresql/data", "local"),
        kind="statefulset",
    )
    return AppSpec(**{**base, **kw})


def test_a_statefulset():
    s = apps.deployment(pg())
    assert s["kind"] == "StatefulSet" and s["spec"]["serviceName"] == "pg-peers"
    [tmpl] = s["spec"]["volumeClaimTemplates"]
    assert tmpl["spec"] == {
        "accessModes": ["ReadWriteOnce"],
        "storageClassName": "local",
        "resources": {"requests": {"storage": "10Gi"}},
    }
    pod = s["spec"]["template"]["spec"]
    assert "volumes" not in pod  # from the template, one per replica
    assert pod["containers"][0]["volumeMounts"] == [
        {"name": "data", "mountPath": "/var/lib/postgresql/data"}
    ]
    [spread] = pod["topologySpreadConstraints"]
    assert spread["whenUnsatisfiable"] == "DoNotSchedule"  # local: one per member, required
    assert s["spec"]["persistentVolumeClaimRetentionPolicy"] == {
        "whenDeleted": "Retain",
        "whenScaled": "Retain",
    }
    soft = apps.deployment(pg(volume=Volume(10, "/d", "ceph")))
    assert (
        soft["spec"]["template"]["spec"]["topologySpreadConstraints"][0]["whenUnsatisfiable"]
        == "ScheduleAnyway"
    )
    # clients: <app>, ready replicas only; replicas' names: <app>-peers, headless (review)
    assert "clusterIP" not in apps.service(pg())["spec"]
    peers = apps.peers_service(pg())
    assert peers["metadata"]["name"] == "pg-peers"
    assert peers["spec"]["clusterIP"] == "None" and peers["spec"]["publishNotReadyAddresses"]
    assert apps.service(pg(ports=[])) is None
    assert apps.peers_service(pg(ports=[]))["spec"]["ports"] == []  # names, even without ports
    assert apps.peers_service(pg(kind="deployment", replicas=1)) is None
    assert apps.claim(pg()) is None
    # files kept, the data volume dropped from the pod
    with_files = apps.deployment(pg(files=[apps.File("/etc/x.conf", "x")]))
    assert [v["name"] for v in with_files["spec"]["template"]["spec"]["volumes"]] == ["files"]
    # the form round-trips its kind
    assert apps.spec_of("db", apps.form_of(apps.deployment(pg()))).kind == "statefulset"
    assert apps.workload_path("db", "pg", "StatefulSet").endswith("/statefulsets/pg")


@pytest.mark.parametrize(
    "spec, says",
    [
        (pg(volume=None), "give it one"),
        (pg(volume=Volume(10, "/d", "ceph", claim="old")), "not an existing claim"),
        (pg(kind="daemonset"), "is a deployment or a statefulset"),
        (pg(kind="deployment"), "local volume takes one replica"),
    ],
)
def test_refused(spec, says):
    with pytest.raises(ValueError, match=says):
        apps.check(spec, {})


def test_its_events():
    from mcui.experimental.k3s.stacks import Owned, _about

    def ev(kind, n):
        return {"involvedObject": {"kind": kind, "name": n}}

    pg = Owned("StatefulSet", "pg", {"StatefulSet": {"pg"}})
    mine = [
        ("StatefulSet", "pg"),
        ("Pod", "pg-0"),
        ("Pod", "pg-12"),
        ("PersistentVolumeClaim", "data-pg-1"),
    ]
    assert all(_about(ev(k, n), pg) for k, n in mine)
    others = [
        ("Pod", "pg-db-0"),
        ("PersistentVolumeClaim", "data-pg-db-0"),
        ("PersistentVolumeClaim", "data-pgx-0"),
        ("Deployment", "pg-2"),  # another app named pg-2, not a pod of pg's
        ("StatefulSet", "pg-2"),
    ]
    assert not any(_about(ev(k, n), pg) for k, n in others)


def test_the_local_class():
    c = nodes.local_class("local-zfs")
    assert c["parameters"] == {"storagePool": "local-zfs"}
    assert c["volumeBindingMode"] == "WaitForFirstConsumer"


async def test_deployed_edited_and_deleted(cluster, k8s):  # noqa: F811
    k, _ = cluster
    await k.stacks.deploy("web", pg(), {}, "admin")
    assert k8s.objects[STS]["kind"] == "StatefulSet"
    peers = "/api/v1/namespaces/db/services/pg-peers"
    assert k8s.objects[peers]["spec"]["clusterIP"] == "None"
    assert "/apis/apps/v1/namespaces/db/deployments/pg" not in k8s.objects
    got = await k.stacks.app("web", "db", "pg")
    assert got["kind"] == "StatefulSet" and got["form"]["kind"] == "statefulset"
    assert [a["kind"] for a in await k.stacks.apps("web")] == ["StatefulSet"]
    with pytest.raises(Problem, match="has an app pg already"):
        await k.stacks.deploy("web", pg(), {}, "admin")
    # edits: not its kind, nor its volumes' size or class
    with pytest.raises(Problem, match="kind can't change"):
        await k.stacks.update("web", pg(kind="deployment", replicas=1), {}, "admin")
    with pytest.raises(Problem, match="can't change size or class"):
        await k.stacks.update(
            "web", pg(volume=Volume(20, "/var/lib/postgresql/data", "local")), {}, "admin"
        )
    await k.stacks.update("web", pg(image="postgres:18"), {}, "admin")
    assert k8s.objects[STS]["spec"]["template"]["spec"]["containers"][0]["image"] == "postgres:18"
    await k.stacks.scale("web", "db", "pg", 5, "admin")
    assert k8s.objects[STS]["spec"]["replicas"] == 5
    await k.stacks.restart("web", "db", "pg", "admin")
    assert (
        "kubectl.kubernetes.io/restartedAt"
        in k8s.objects[STS]["spec"]["template"]["metadata"]["annotations"]
    )
    y = await k.stacks.yaml("web", "db", "pg")
    assert y["kind"] == "StatefulSet"
    with pytest.raises(Problem, match="the YAML is a Deployment"):
        await k.stacks.set_yaml("web", "db", "pg", {**y, "kind": "Deployment"}, "admin")
    await k.stacks.set_yaml("web", "db", "pg", y, "admin")
    # its replicas' claims, as Kubernetes makes them; deleted with it when asked
    lab = {"app.kubernetes.io/name": "pg", "app.kubernetes.io/managed-by": "microcloud-ui"}
    for i in range(2):
        k8s.objects[f"{PVCS}/data-pg-{i}"] = {
            "metadata": {"name": f"data-pg-{i}", "namespace": "db", "labels": lab}
        }
    k8s.objects[f"{PVCS}/other"] = {
        "metadata": {"name": "other", "namespace": "db", "labels": lab}
    }  # not a replica's
    # its replicas' claims are in use: not offered to another app (review)
    st = {s["name"]: s for s in await k.stacks.stacks("web")}["db"]
    assert "data-pg-0" not in st["free_claims"] and "other" in st["free_claims"]
    other = AppSpec(
        stack="db", name="b", image="busybox", volume=Volume(1, "/d", "ceph", "data-pg-0")
    )
    with pytest.raises(Problem, match="pg uses claim data-pg-0"):
        await k.stacks.deploy("web", other, {}, "admin")
    await k.stacks.delete("web", "db", "pg", False, "admin")
    assert STS not in k8s.objects and peers not in k8s.objects
    assert f"{PVCS}/data-pg-0" not in k8s.objects and f"{PVCS}/other" in k8s.objects
    # kept when asked
    await k.stacks.deploy("web", pg(), {}, "admin")
    k8s.objects[f"{PVCS}/data-pg-0"] = {"metadata": {"name": "data-pg-0", "labels": lab}}
    await k.stacks.delete("web", "db", "pg", True, "admin")
    assert f"{PVCS}/data-pg-0" in k8s.objects


async def test_the_local_pool(cluster, k8s, monkeypatch):  # noqa: F811
    k, ops = cluster

    async def pools():
        return [("remote", "ceph"), ("local-zfs", "zfs"), ("local-lvm", "lvm")]

    ops.pools = pools
    assert await k.local_pools() == ["local-lvm", "local-zfs"]
    cls = "/apis/storage.k8s.io/v1/storageclasses/local"
    with pytest.raises(Exception, match="no LXD storage pool nope"):
        await k.set_local_pool("web", "nope", "admin")
    with pytest.raises(Exception, match="remote is ceph, not local"):
        await k.set_local_pool("web", "remote", "admin")
    await k.set_local_pool("web", "local-zfs", "admin")
    assert k8s.objects[cls]["parameters"]["storagePool"] == "local-zfs"
    assert k.row("web")["local_pool"] == "local-zfs"
    k8s.objects[f"{PVCS}/data-pg-0"] = {
        "metadata": {"name": "data-pg-0", "namespace": "db"},
        "spec": {"storageClassName": "local"},
    }
    with pytest.raises(Exception, match="in use: claim db/data-pg-0"):
        await k.set_local_pool("web", "", "admin")
    del k8s.objects[f"{PVCS}/data-pg-0"]
    await k.set_local_pool("web", "", "admin")
    assert cls not in k8s.objects and k.row("web")["local_pool"] == ""
    # another pool: the class remade (a StorageClass can't change), unless in use
    await k.set_local_pool("web", "local-zfs", "admin")
    sts = "/apis/apps/v1/namespaces/db/statefulsets/pg"
    k8s.objects[sts] = {
        "metadata": {"name": "pg", "namespace": "db"},
        "spec": {"volumeClaimTemplates": [{"spec": {"storageClassName": "local"}}]},
    }
    with pytest.raises(Exception, match="in use: StatefulSet db/pg"):
        await k.set_local_pool("web", "local-lvm", "admin")
    del k8s.objects[sts]
    await k.set_local_pool("web", "local-lvm", "admin")
    assert k8s.objects[cls]["parameters"]["storagePool"] == "local-lvm"
    await k.set_local_pool("web", "local-lvm", "admin")  # the same: kept as it is
    # a local class made otherwise is never touched
    k8s.objects[cls] = {"metadata": {"name": "local"}, "parameters": {"storagePool": "x"}}
    with pytest.raises(Exception, match="didn't make"):
        await k.set_local_pool("web", "", "admin")
    del k8s.objects[cls]
    k._set("web", state="creating")
    with pytest.raises(Exception, match="storage waits"):
        await k.set_local_pool("web", "local-zfs", "admin")
    with pytest.raises(Exception, match="has no cluster"):
        await k.set_local_pool("nope", "", "admin")


async def test_routes(svc, k8s):  # noqa: F811
    from mcui.api.deps import CSRF_HEADER
    from mcui.main import create_app
    from tests.experimental.k3s.test_k3s import FakeOps, finish, spec
    from tests.experimental.k3s.test_stacks import KUBECONFIG
    from tests.test_api import client, login

    app = create_app(services=svc, static_dir=None)
    ops = FakeOps()

    async def pools():
        return [("remote", "ceph"), ("local-zfs", "zfs")]

    ops.pools = pools
    k = svc.experimental["k3s"]
    k.ops = lambda: ops
    k.poll = 0
    base = "/api/experimental/k3s/projects/web"
    body = {
        "stack": "db",
        "name": "pg",
        "image": "postgres:17",
        "replicas": 3,
        "kind": "statefulset",
        "volume": {"size_gib": 10, "mount_path": "/data", "storage_class": "local"},
    }
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        await k.create("web", spec(1), "admin")
        await finish(k)
        k._set("web", kubeconfig=KUBECONFIG)
        r = await c.post(f"{base}/apps", json=body, headers=h)
        assert r.status_code == 400 and "no local storage" in r.text
        got = await c.get(f"{base}/cluster/storage")
        assert got.json() == {"local_pool": "", "choices": ["local-zfs"]}
        nope = "/api/experimental/k3s/projects/nope/cluster/storage"
        assert (await c.get(nope)).status_code == 404
        assert (
            await c.put(f"{base}/cluster/storage", json={"local_pool": "nope"}, headers=h)
        ).status_code == 400
        assert (
            await c.put(f"{base}/cluster/storage", json={"local_pool": "local-zfs"}, headers=h)
        ).status_code == 200
        r = await c.post(f"{base}/apps", json=body, headers=h)
        assert r.status_code == 200, r.text
        k8s.down = True
        assert (
            await c.put(f"{base}/cluster/storage", json={"local_pool": ""}, headers=h)
        ).status_code == 502
        k8s.down = False
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        assert (
            await c.put(f"{base}/cluster/storage", json={"local_pool": ""}, headers=h)
        ).status_code == 403
        assert (await c.get(f"{base}/cluster/storage")).status_code == 403
    from mcui.lxd.client import LXDError

    async def down():
        raise LXDError("gone", 503)

    ops.pools = down
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        assert (await c.get(f"{base}/cluster/storage")).status_code == 502
        body = {"local_pool": "x"}
        assert (await c.put(f"{base}/cluster/storage", json=body, headers=h)).status_code == 502
