"""Stacks and apps in a cluster (D102, K3a), against a small in-memory Kubernetes API."""

import asyncio
import json
import re

import httpx
import pytest
import respx

from mcui.api.deps import CSRF_HEADER
from mcui.kubernetes import apps
from mcui.kubernetes.apps import AppSpec, Env, Port, Volume
from mcui.kubernetes.stacks import Problem, Stacks
from mcui.main import create_app
from tests.kubernetes.test_k3s import FakeOps, finish, spec, svc  # noqa: F401
from tests.kubernetes.test_kube import API, make_kubeconfig
from tests.test_api import client, login

KUBECONFIG = make_kubeconfig()
COLLECTIONS = {
    "namespaces",
    "deployments",
    "statefulsets",
    "replicasets",
    "jobs",
    "cronjobs",
    "helmcharts",
    "helmchartconfigs",
    "serviceaccounts",
    "clusterrolebindings",
    "rolebindings",
    "services",
    "secrets",
    "persistentvolumeclaims",
    "pods",
    "events",
    "nodes",
    "endpointslices",
    "certificates",
    "ingresses",
    "challenges",
    "orders",
    "certificaterequests",
    "volumesnapshots",
}


class FakeK8s:
    """Objects kept by URL; lists answered from them; a little of each verb's meaning."""

    def __init__(self):
        self.objects: dict[str, dict] = {
            "/api/v1/namespaces/default": {"metadata": {"name": "default", "labels": {}}},
            "/api/v1/namespaces/kube-system": {"metadata": {"name": "kube-system"}},
        }
        self.calls: list[tuple[str, str]] = []
        self.down = False
        self.fail_apply = False
        self.json_patches: list[str] = []
        self.missing: set[str] = set()
        self.stale = 0
        self.status_patches: list[
            str
        ] = []  # the next json-patches find the object changed (a controller's update)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("No route to host")
        path, method = request.url.path, request.method
        self.calls.append((method, path))
        if any(m in path for m in self.missing):  # an API the cluster doesn't have (no CRDs)
            return httpx.Response(404, json={"message": "the server could not find it"})
        body = json.loads(request.content) if request.content else None
        last = path.rsplit("/", 1)[-1]
        if method == "GET" and last == "log":
            return httpx.Response(200, text="2026-11-29T10:00:00Z listening on :8080\n")
        if method == "GET" and last in COLLECTIONS:
            return httpx.Response(200, json={"items": self._list(path, request)})
        if method == "GET":
            if path in self.objects:
                return httpx.Response(200, json=self.objects[path])
            return httpx.Response(404, json={"message": f"{last} not found"})
        if method == "POST" and last == "token":  # a TokenRequest for a ServiceAccount
            sa = path[: -len("/token")]
            if sa not in self.objects:
                return httpx.Response(404, json={"message": "serviceaccount not found"})
            n = sa.rsplit("/", 1)[1]
            return httpx.Response(201, json={"status": {"token": f"tok-{n}-{len(self.calls)}"}})
        if method == "POST":
            if "generateName" in body["metadata"]:  # a name made up, as the API server's
                body["metadata"]["name"] = body["metadata"]["generateName"] + "bcdfg"
            name = body["metadata"]["name"]
            if request.url.params.get("dryRun"):  # checked, not kept
                return httpx.Response(201, json=body)
            if f"{path}/{name}" in self.objects:
                return httpx.Response(409, json={"message": f"{name} already exists"})
            # as the API server: a create's fields owned by an Update entry
            meta = body.setdefault("metadata", {})
            manager = request.url.params.get("fieldManager", "python-httpx/0.28")
            meta.setdefault("managedFields", [{"manager": manager, "operation": "Update"}])
            meta.setdefault("resourceVersion", "1")
            strategy = (body.get("spec") or {}).get("strategy")
            if strategy and strategy.get("type") == "RollingUpdate":
                # as the API server: a RollingUpdate Deployment gets its defaults
                strategy.setdefault("rollingUpdate", {"maxSurge": "25%", "maxUnavailable": "25%"})
            self.objects[f"{path}/{name}"] = body
            return httpx.Response(201, json=body)
        if method == "PATCH":
            ctype = request.headers["content-type"]
            if ctype == "application/apply-patch+yaml":
                if self.fail_apply:
                    return httpx.Response(422, json={"message": "Deployment is invalid"})
                # as the API server: a defaulted rollingUpdate the apply doesn't clear stays,
                # and Recreate refuses it (live, 2026-12-22)
                had = ((self.objects.get(path, {}).get("spec") or {}).get("strategy")) or {}
                want = (body.get("spec") or {}).get("strategy") or {}
                if (
                    want.get("type") == "Recreate"
                    and had.get("rollingUpdate")
                    and "rollingUpdate" not in want
                ):
                    msg = "spec.strategy.rollingUpdate: Forbidden: may not be specified when "
                    return httpx.Response(
                        422, json={"message": msg + "strategy `type` is 'Recreate'"}
                    )
                kept = {
                    k: v
                    for k, v in (self.objects.get(path, {}).get("metadata") or {}).items()
                    if k in ("managedFields", "resourceVersion", "uid")
                }
                body.setdefault("metadata", {}).update(kept)  # the server keeps these
                if "status" in self.objects.get(path, {}):  # and the status (a subresource)
                    body["status"] = self.objects[path]["status"]
                strategy = (body.get("spec") or {}).get("strategy")
                if strategy and strategy.get("type") == "RollingUpdate":  # its defaults
                    strategy.setdefault(
                        "rollingUpdate", {"maxSurge": "25%", "maxUnavailable": "25%"}
                    )
                self.objects[path] = body
            elif ctype == "application/json-patch+json":  # adopt's managedFields rewrite
                obj = self.objects[path]
                if self.stale:  # the controller got there first
                    self.stale -= 1
                    obj["metadata"]["resourceVersion"] += "+"
                    msg = "the server rejected our request due to an error in our request"
                    return httpx.Response(422, json={"message": msg})
                for op in body:
                    if op["op"] == "test":
                        assert obj["metadata"].get("resourceVersion") == op["value"]
                    else:
                        obj["metadata"]["managedFields"] = op["value"]
                self.json_patches.append(path)
            elif path.endswith("/status") and path[: -len("/status")] in self.objects:
                _merge(self.objects[path[: -len("/status")]], body)  # a status subresource
                self.status_patches.append(path)
                return httpx.Response(200, json=self.objects[path[: -len("/status")]])
            else:  # merge patch
                if path not in self.objects:
                    return httpx.Response(404, json={"message": "not found"})
                _merge(self.objects[path], body)
            return httpx.Response(200, json=self.objects[path])
        if method == "DELETE":
            uid = ((body or {}).get("preconditions") or {}).get("uid")
            have = (self.objects.get(path, {}).get("metadata") or {}).get("uid")
            if uid and path in self.objects and have != uid:
                return httpx.Response(409, json={"message": "Precondition failed: UID"})
            if self.objects.pop(path, None) is None:
                return httpx.Response(404, json={"message": "not found"})
            return httpx.Response(200, json={})
        return httpx.Response(405)

    def _list(self, path, request):
        kind = path.rsplit("/", 1)[-1]
        ns = re.search(r"/namespaces/([^/]+)/", path)
        out = []
        for p, obj in self.objects.items():
            parts = p.split("/")
            if parts[-2] != kind:
                continue
            if ns and f"/namespaces/{ns.group(1)}/" not in p:
                continue
            sel = request.url.params.get("labelSelector")
            if sel:
                have = (obj.get("metadata") or {}).get("labels") or {}
                # key=value, key in (a,b), or a bare key: it's set (as the API server)
                sets = re.findall(r"([\w./-]+) in \(([^)]*)\)", sel)
                rest = re.sub(r"[\w./-]+ in \([^)]*\)", "", sel)
                terms = [x.split("=", 1) for x in rest.split(",") if x]
                if any(
                    (t[0] not in have) if len(t) == 1 else have.get(t[0]) != t[1] for t in terms
                ) or any(have.get(key) not in vals.split(",") for key, vals in sets):
                    continue
            out.append(obj)
        return out


def _merge(target, patch):
    for k, v in patch.items():
        if v is None:
            target.pop(k, None)
        elif isinstance(v, dict) and isinstance(target.get(k), dict):
            _merge(target[k], v)
        else:
            target[k] = v


@pytest.fixture
def k8s():
    fake = FakeK8s()
    with respx.mock(assert_all_called=False) as r:
        r.route(url__startswith=API).mock(side_effect=fake)
        yield fake


@pytest.fixture
def stacks():
    audits = []
    s = Stacks(lambda project: KUBECONFIG, lambda *a, **kw: audits.append((a, kw)))
    s.audits = audits
    return s


def db():
    return AppSpec(
        stack="shop",
        name="db",
        image="postgres:17",
        env=[Env("POSTGRES_PASSWORD", "", "db-password")],
        ports=[Port(5432)],
        volume=Volume(10, "/var/lib/postgresql/data"),
    )


def web():
    return AppSpec(
        stack="shop",
        name="web",
        image="ghcr.io/example/web:1.4",
        env=[Env("DB_HOST", "db:5432"), Env("DB_PASSWORD", "", "db-password")],
        secret_env=["API_KEY"],
        ports=[Port(8080)],
    )


async def test_a_stack_with_an_app_and_its_database(k8s, stacks):
    await stacks.set_stack_secrets("lab", "shop", {"db-password": "pw1"}, "admin")
    ns = k8s.objects["/api/v1/namespaces/shop"]
    assert ns["metadata"]["labels"]["pod-security.kubernetes.io/enforce"] == "baseline"
    await stacks.deploy("lab", db(), {}, "admin")
    await stacks.deploy("lab", web(), {"API_KEY": "k1"}, "admin")
    base = "/api/v1/namespaces/shop"
    assert (
        k8s.objects[f"{base}/persistentvolumeclaims/db-data"]["spec"]["storageClassName"] == "ceph"
    )
    assert k8s.objects[f"{base}/services/db"]["spec"]["ports"][0]["port"] == 5432
    assert k8s.objects[f"{base}/secrets/web-env"]["stringData"] == {"API_KEY": "k1"}
    assert [s["name"] for s in await stacks.stacks("lab")] == ["shop", "default"]
    listed = await stacks.apps("lab")
    assert [(a["stack"], a["name"], a["managed"]) for a in listed] == [
        ("shop", "db", True),
        ("shop", "web", True),
    ]
    # a stack secret changed: only that value; the others kept
    k8s.objects[f"{base}/secrets/stack-secrets"]["data"] = {"db-password": "cHcx", "other": "eA=="}
    await stacks.set_stack_secrets("lab", "shop", {"db-password": "pw2"}, "admin")
    sec = k8s.objects[f"{base}/secrets/stack-secrets"]
    assert sec["stringData"] == {"db-password": "pw2"} and "other" in sec["data"]
    assert await stacks.stack_secret_keys("lab", "shop") == ["db-password", "other"]
    with pytest.raises(Problem, match="has an app web already"):
        await stacks.deploy("lab", web(), {}, "admin")
    actions = [a[0][1] for a in stacks.audits]
    assert actions == ["k3s.stack.secrets", "k3s.app.deploy", "k3s.app.deploy", "k3s.stack.secrets"]
    assert "pw1" not in json.dumps(stacks.audits) and "k1" not in json.dumps(stacks.audits)


async def test_an_apps_page(k8s, stacks):
    await stacks.deploy("lab", web(), {"API_KEY": "k1"}, "admin")
    base = "/api/v1/namespaces/shop"
    k8s.objects[f"{base}/secrets/web-env"]["data"] = {"API_KEY": "azE="}
    k8s.objects[f"{base}/pods/web-7d4b9c6f5-x2kq9"] = {
        "metadata": {"name": "web-7d4b9c6f5-x2kq9", "labels": apps.labels(web())},
        "spec": {"nodeName": "dev-1", "containers": [{"name": "web"}]},
        "status": {
            "phase": "Pending",
            "startTime": "2026-11-29T10:00:00Z",
            "containerStatuses": [
                {
                    "ready": False,
                    "restartCount": 2,
                    "state": {"waiting": {"reason": "ImagePullBackOff"}},
                }
            ],
        },
    }
    # its ReplicaSet, owned by its Deployment; another app's whose name looks like one;
    # one left by an earlier web (deleted and made again: another UID)
    k8s.objects["/apis/apps/v1/namespaces/shop/deployments/web"]["metadata"]["uid"] = "u1"
    rs = "/apis/apps/v1/namespaces/shop/replicasets"
    owner = [{"kind": "Deployment", "name": "web", "uid": "u1"}]
    k8s.objects[f"{rs}/web-5c6b8d7f4"] = {
        "metadata": {
            "name": "web-5c6b8d7f4",
            "ownerReferences": [{"kind": "Deployment", "name": "web", "uid": "u0"}],
        },
    }
    k8s.objects[f"{rs}/web-7d4b9c6f5"] = {
        "metadata": {"name": "web-7d4b9c6f5", "ownerReferences": owner},
    }
    k8s.objects[f"{rs}/web-bcdfghj-7d4b9c"] = {
        "metadata": {
            "name": "web-bcdfghj-7d4b9c",
            "ownerReferences": [{"kind": "Deployment", "name": "web-bcdfghj"}],
        },
    }
    for i, (kind, obj, msg) in enumerate(
        [
            ("Pod", "web-7d4b9c6f5-x2kq9", "Back-off pulling image"),
            ("ReplicaSet", "web-7d4b9c6f5", "Created pod"),
            ("Deployment", "web", "Scaled up"),
            ("Deployment", "web-db", "another app's"),
            ("Deployment", "web-backup", "another app's, too"),
            # name-alike apps: web-2 (a StatefulSet's pod name), web-bcdfghj (a hash)
            ("Deployment", "web-2", "another app's, web-2"),
            ("ReplicaSet", "web-bcdfghj-7d4b9c", "another app's ReplicaSet"),
            ("Pod", "web-bcdfghj-7d4b9c-x2kq9", "another app's pod"),
            ("Pod", "web-x2kq9", "not a pod of web's"),
            ("ReplicaSet", "web-5c6b8d7f4", "an earlier web's"),
            ("Service", "web-public", "its address"),
            ("Ingress", "web-2", "another app's Ingress"),
        ]
    ):
        k8s.objects[f"{base}/events/e{i}"] = {
            "metadata": {"name": f"e{i}"},
            "involvedObject": {"kind": kind, "name": obj},
            "type": "Warning",
            "reason": "BackOff",
            "message": msg,
            "lastTimestamp": f"2026-11-29T10:0{i}:00Z",
        }
    a = await stacks.app("lab", "shop", "web")
    assert a["form"]["image"] == "ghcr.io/example/web:1.4"
    assert a["secret_keys_set"] == ["API_KEY"]  # names, never values
    [pod] = a["pods"]
    assert pod["reason"] == "ImagePullBackOff" and pod["restarts"] == 2 and pod["node"] == "dev-1"
    assert {e["message"] for e in a["events"]} == {
        "Back-off pulling image",
        "Created pod",
        "Scaled up",
        "its address",
    }
    assert "listening" in await stacks.logs(
        "lab", "shop", "web", "web-7d4b9c6f5-x2kq9", "web", 100, everywhere=True
    )
    # a viewer reads the app's pods' logs only: not another app's, not the system's
    k8s.objects[f"{base}/pods/other-1"] = {"metadata": {"name": "other-1", "labels": {}}}
    with pytest.raises(Problem, match="isn't one of web's pods") as e:
        await stacks.logs("lab", "shop", "web", "other-1", everywhere=True)
    assert e.value.status == 404
    with pytest.raises(Problem, match="the cluster's own") as e:
        await stacks.logs("lab", "kube-system", "coredns", "coredns-1", everywhere=True)
    with pytest.raises(Problem, match="the cluster's own"):
        await stacks.app("lab", "lxd-csi", "x")


async def test_restart_scale_delete(k8s, stacks):
    await stacks.deploy("lab", db(), {}, "admin")
    path = "/apis/apps/v1/namespaces/shop/deployments/db"
    await stacks.restart("lab", "shop", "db", "admin")
    tmpl = k8s.objects[path]["spec"]["template"]["metadata"]
    assert "kubectl.kubernetes.io/restartedAt" in tmpl["annotations"]
    await stacks.scale("lab", "shop", "db", 0, "admin")
    assert k8s.objects[path]["spec"]["replicas"] == 0
    with pytest.raises(Problem, match="ceph volume takes one replica"):
        await stacks.scale("lab", "shop", "db", 2, "admin")
    with pytest.raises(Problem, match="0 to 20"):
        await stacks.scale("lab", "shop", "db", 21, "admin")
    with pytest.raises(Problem, match="still has apps"):
        await stacks.delete_stack("lab", "shop", False, False, "admin")
    await stacks.delete("lab", "shop", "db", True, "admin")
    assert path not in k8s.objects
    assert "/api/v1/namespaces/shop/persistentvolumeclaims/db-data" in k8s.objects  # kept
    # the kept volume isn't lost by deleting the stack unasked (D102 review)
    [shop] = [x for x in await stacks.stacks("lab") if x["name"] == "shop"]
    assert shop["claims"] == ["db-data"]
    with pytest.raises(Problem, match=r"keeps volumes \(db-data\)"):
        await stacks.delete_stack("lab", "shop", False, False, "admin")
    assert "/api/v1/namespaces/shop" in k8s.objects
    await stacks.delete_stack("lab", "shop", False, True, "admin")
    assert "/api/v1/namespaces/shop" not in k8s.objects
    detail = {"stack": "shop", "apps": [], "volumes": ["db-data"]}
    assert stacks.audits[-1][1]["detail"] == detail


async def test_a_stack_deleted_with_its_apps(k8s, stacks):
    """Not one at a time (owner, 2026-11-29): asked for, the apps go with the stack."""
    await stacks.deploy("lab", AppSpec("blog", "web", "nginx"), {}, "admin")
    await stacks.deploy("lab", AppSpec("blog", "cache", "redis"), {}, "admin")
    with pytest.raises(Problem, match=r"still has apps \(cache, web\)"):
        await stacks.delete_stack("lab", "blog", False, False, "admin")
    await stacks.delete_stack("lab", "blog", True, False, "admin")
    assert "/api/v1/namespaces/blog" not in k8s.objects
    assert stacks.audits[-1][1]["detail"]["apps"] == ["cache", "web"]
    k8s.objects["/api/v1/namespaces/old"] = {
        "metadata": {"name": "old", "labels": {"app.kubernetes.io/managed-by": "microcloud-ui"}},
        "status": {"phase": "Terminating"},
    }
    [old] = [x for x in await stacks.stacks("lab") if x["name"] == "old"]
    assert old["terminating"] is True


async def test_a_deploy_isnt_failed_by_a_busy_deployment(k8s, stacks, caplog):
    """Right after the create, the controller changes the Deployment, and the guarded
    take-over of its fields is refused ("an error in our request", live with Compose's
    three apps): read again and tried again; a deploy that's done never fails on it."""
    dep = "/apis/apps/v1/namespaces/blog/deployments/web"
    k8s.stale = 2
    await stacks.deploy("lab", AppSpec("blog", "web", "nginx"), {}, "admin")
    assert [f["operation"] for f in k8s.objects[dep]["metadata"]["managedFields"]] == []
    k8s.stale = 99
    await stacks.deploy("lab", AppSpec("blog", "cache", "redis"), {}, "admin")
    assert "/apis/apps/v1/namespaces/blog/deployments/cache" in k8s.objects
    assert "taking over cache's fields" in caplog.text
    k8s.stale = 0
    # an edit's too (review): done, and the next edit takes the fields over
    await stacks.update("lab", AppSpec("blog", "cache", "redis:8"), {}, "admin")
    assert [
        f["operation"]
        for f in k8s.objects[dep.replace("web", "cache")]["metadata"]["managedFields"]
    ] == []


async def test_only_its_own(k8s, stacks):
    """Never into a namespace it didn't make (its Pod Security isn't ours to set), and
    apps made otherwise are only shown."""
    with pytest.raises(Problem, match="wasn't made by microcloud-ui"):
        await stacks.deploy("lab", AppSpec("default", "web", "nginx"), {}, "admin")
    assert "/apis/apps/v1/namespaces/default/deployments/web" not in k8s.objects
    k8s.objects["/apis/apps/v1/namespaces/default/deployments/theirs"] = {
        "metadata": {"name": "theirs", "namespace": "default", "labels": {}},
        "spec": {"replicas": 1, "template": {"spec": {"containers": [{"image": "nginx"}]}}},
    }
    k8s.objects["/apis/apps/v1/namespaces/kube-system/deployments/coredns"] = {
        "metadata": {"name": "coredns", "namespace": "kube-system"}
    }
    listed = await stacks.apps("lab")
    assert [(a["name"], a["managed"]) for a in listed] == [("theirs", False)]
    for change in (
        stacks.restart("lab", "default", "theirs", "admin"),
        stacks.scale("lab", "default", "theirs", 2, "admin"),
        stacks.delete("lab", "default", "theirs", False, "admin"),
    ):
        with pytest.raises(Problem, match="wasn't deployed by microcloud-ui"):
            await change
    with pytest.raises(Problem, match="wasn't made by microcloud-ui"):
        await stacks.delete_stack("lab", "default", True, True, "admin")
    with pytest.raises(Problem, match="isn't an image reference"):
        await stacks.deploy("lab", AppSpec("shop", "web", "bad image"), {}, "admin")
    assert not [c for c in k8s.calls if c[0] != "GET"]


async def test_a_cluster_out_of_reach(k8s, stacks):
    k8s.down = True
    with pytest.raises(Problem, match="can't be reached from the app") as e:
        await stacks.apps("lab")
    assert e.value.status == 502 and "API address" in str(e.value)
    k8s.down = False
    with pytest.raises(Problem, match="not found") as e:
        await stacks.app("lab", "shop", "nope")
    assert e.value.status == 404
    await stacks.aclose()


async def test_app_routes(svc, k8s):  # noqa: F811
    app = create_app(services=svc, static_dir=None)
    ops = FakeOps()
    k = svc.kubernetes
    k.ops = lambda: ops
    k.poll = 0
    await k.create("web", spec(1), "admin")
    await finish(k)
    k._set("web", kubeconfig=KUBECONFIG)
    k8s.objects["/api/v1/namespaces/shop/pods/web-1"] = {
        "metadata": {"name": "web-1", "labels": {"app.kubernetes.io/name": "web"}}
    }
    base = "/api/kubernetes/projects/web"
    body = {
        "stack": "shop",
        "name": "web",
        "image": "nginx:1.27",
        "env": [{"name": "A", "value": "1"}],
        "secret_env": {"TOKEN": "t0k"},
        "ports": [{"port": 80}],
        "volume": {"size_gib": 1, "mount_path": "/data", "storage_class": "cephfs"},
        "check": {"kind": "http", "port": 80, "path": "/"},
    }
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        r = await c.post(f"{base}/apps", json=body, headers=h)
        assert r.status_code == 403, r.text
        assert (await c.get(f"{base}/apps")).json() == []
        # Kubernetes' view of the room: anyone who sees the project (K5k)
        r = await c.get(f"{base}/capacity")
        assert r.status_code == 200 and r.json()["pending"] == []
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        r = await c.post(f"{base}/apps", json=body, headers=h)
        assert r.json() == {"status": "deployed"}, r.text
        r = await c.post(f"{base}/apps", json={**body, "image": "bad image"}, headers=h)
        assert r.status_code == 400
        got = (await c.get(f"{base}/apps/shop/web")).json()
        assert got["form"]["volume"]["storage_class"] == "cephfs"
        r = await c.post(f"{base}/apps/shop/web/scale", json={"replicas": 2}, headers=h)
        assert r.json() == {"status": "scaled"}  # cephfs is shared
        assert (await c.post(f"{base}/apps/shop/web/restart", headers=h)).status_code == 200
        r = await c.put(f"{base}/stacks/shop/secrets", json={"values": {"k": "v"}}, headers=h)
        assert r.json() == {"status": "set"}
        assert (await c.get(f"{base}/stacks/shop/secrets")).json() == {"keys": []}
        assert [s["name"] for s in (await c.get(f"{base}/stacks")).json()][0] == "shop"
        r = await c.get(f"{base}/apps/shop/web/pods/web-1/logs?tail=10")
        assert "listening" in r.text and r.headers["cache-control"] == "no-store"
        r = await c.get(f"{base}/apps/shop/web/pods/web-1/logs/follow")
        assert "listening" in r.text
        assert (await c.get(f"{base}/apps/shop/Bad")).status_code == 422
        r = await c.delete(f"{base}/apps/shop/web?keep_volume=true", headers=h)
        assert r.json() == {"status": "deleted"}
        r = await c.delete(f"{base}/stacks/shop", headers=h)
        assert r.status_code == 409 and "keeps volumes" in r.text  # web's kept claim
        r = await c.delete(f"{base}/stacks/shop?with_volumes=true", headers=h)
        assert r.json() == {"status": "deleted"}
        # a cluster that isn't ready: its apps wait
        k._set("web", state="creating")
        r = await c.get(f"{base}/apps")
        assert r.status_code == 409 and "its apps wait" in r.text
    actions = [e["action"] for e in svc.store.audit_entries()]
    assert {"k3s.app.deploy", "k3s.app.scale", "k3s.app.restart", "k3s.app.delete"} <= set(actions)
    assert "t0k" not in json.dumps(svc.store.audit_entries())


async def test_review_cases(k8s, stacks):
    """From the K3a review (D102)."""
    # names: long ones refused up front (pods' names must stay whole)
    with pytest.raises(Problem, match="at most 40"):
        await stacks.deploy("lab", AppSpec("shop", "a" * 41, "nginx"), {}, "admin")
    # amounts: CPU and memory apart
    for cpu, memory, says in (("500m", "1G", None), ("1Gi", "", "CPU"), ("", "500m", "memory")):
        spec = AppSpec("shop", "x", "nginx", cpu=cpu, memory=memory)
        if says:
            with pytest.raises(Problem, match=says):
                await stacks.deploy("lab", spec, {}, "admin")
        else:
            await stacks.deploy("lab", spec, {}, "admin")
    # a stack still being deleted
    k8s.objects["/api/v1/namespaces/shop"]["status"] = {"phase": "Terminating"}
    with pytest.raises(Problem, match="still being deleted"):
        await stacks.deploy("lab", AppSpec("shop", "y", "nginx"), {}, "admin")
    # followed logs: a few per cluster at once
    slots = [stacks.follow_slot("lab") for _ in range(6)]
    for sl in slots[:5]:
        await sl.__aenter__()
    with pytest.raises(Problem, match="being followed already") as e:
        await slots[5].__aenter__()
    assert e.value.status == 429
    for sl in slots[:5]:
        await sl.__aexit__(None, None, None)
    assert stacks._follows["lab"] == 0
    # an over-large answer is said as such, not "unreachable"
    k8s.objects["/apis/apps/v1/namespaces/shop/deployments/big"] = {"x": "y" * (9 << 20)}
    with pytest.raises(Problem, match="over") as e:
        await stacks.app("lab", "shop", "big")
    assert e.value.status == 413


async def test_a_new_kubeconfig_closes_the_old_client(stacks):
    texts = iter([KUBECONFIG, make_kubeconfig()])
    s = Stacks(lambda project: next(texts), lambda *a, **kw: None)
    first = s._kube("lab")
    s._kube("lab")
    await asyncio.gather(*s._closing)
    assert first.http.is_closed
    await s.forget("lab")
    await s.forget("lab")  # twice: fine


# --- K3b: edit, image, YAML -------------------------------------------------------------


async def test_editing_an_app(k8s, stacks):
    from dataclasses import replace

    from mcui.kubernetes.apps import File

    spec = replace(web(), secret_env=["API_KEY", "OLD"], files=[File("/etc/a.conf", "a=1")])
    await stacks.deploy("lab", spec, {"API_KEY": "k1", "OLD": "o"}, "admin")
    base = "/api/v1/namespaces/shop"
    dep = "/apis/apps/v1/namespaces/shop/deployments/web"
    k8s.objects[f"{base}/secrets/web-env"]["data"] = {"API_KEY": "azE=", "OLD": "bw=="}
    assert k8s.objects[f"{base}/configmaps/web-files"]["data"] == {"file-0": "a=1"}
    assert ("POST", "/apis/apps/v1/namespaces/shop/deployments") in k8s.calls
    # edit: a new image, OLD dropped, API_KEY kept (no value sent), no files, a volume
    edited = replace(
        spec,
        image="ghcr.io/example/web:1.5",
        secret_env=["API_KEY"],
        files=[],
        volume=Volume(2, "/up"),
    )
    assert await stacks.update("lab", edited, {}, "admin") == []
    c = k8s.objects[dep]["spec"]["template"]["spec"]["containers"][0]
    assert c["image"] == "ghcr.io/example/web:1.5"
    assert k8s.objects[f"{base}/secrets/web-env"]["data"] == {"API_KEY": "azE="}
    assert f"{base}/configmaps/web-files" not in k8s.objects
    assert k8s.objects[f"{base}/persistentvolumeclaims/web-data"]["spec"]["resources"][
        "requests"
    ] == {"storage": "2Gi"}
    # the volume: grows, never shrinks or changes storage; taken out, it's kept
    await stacks.update("lab", replace(edited, volume=Volume(4, "/up")), {}, "admin")
    with pytest.raises(Problem, match="grow, not shrink"):
        await stacks.update("lab", replace(edited, volume=Volume(1, "/up")), {}, "admin")
    with pytest.raises(Problem, match="can't change"):
        await stacks.update("lab", replace(edited, volume=Volume(4, "/up", "cephfs")), {}, "admin")
    notes = await stacks.update("lab", replace(edited, volume=None), {}, "admin")
    assert notes == ["its volume web-data is kept: delete it with the app"]
    assert f"{base}/persistentvolumeclaims/web-data" in k8s.objects
    # no secret values any more: its Secret goes
    await stacks.update("lab", replace(edited, volume=None, secret_env=[]), {}, "admin")
    assert f"{base}/secrets/web-env" not in k8s.objects
    with pytest.raises(Problem, match="wasn't deployed by microcloud-ui|not found"):
        await stacks.update("lab", replace(edited, name="nope"), {}, "admin")
    actions = [a[0][1] for a in stacks.audits]
    assert actions.count("k3s.app.edit") == 4


async def test_registries_and_existing_claims(k8s, stacks):
    from dataclasses import replace

    base = "/api/v1/namespaces/shop"
    private = replace(web(), secret_env=[], registry="ghcr.io")
    with pytest.raises(Problem, match="needs a username and password"):
        await stacks.deploy("lab", private, {}, "admin")
    await stacks.deploy("lab", private, {}, "admin", ("me", "tok"))
    pull = k8s.objects[f"{base}/secrets/web-pull"]
    assert pull["type"] == "kubernetes.io/dockerconfigjson"
    await stacks.update("lab", private, {}, "admin")  # credentials kept: none needed
    await stacks.update("lab", replace(private, registry=""), {}, "admin")
    assert f"{base}/secrets/web-pull" not in k8s.objects
    # an existing claim: it must be there; it's never deleted with the app
    shared = AppSpec("shop", "files", "nginx", volume=Volume(1, "/srv", claim="db-data"))
    with pytest.raises(Problem, match="no claim db-data in stack shop"):
        await stacks.deploy("lab", shared, {}, "admin")
    await stacks.deploy("lab", db(), {}, "admin")
    await stacks.delete("lab", "shop", "db", True, "admin")
    await stacks.deploy("lab", shared, {}, "admin")
    await stacks.delete("lab", "shop", "files", False, "admin")
    assert f"{base}/persistentvolumeclaims/db-data" in k8s.objects  # not files' own
    # D116: a volume started from another claim's files: it must be there, and not
    # another app's (a share would be anyone's)
    seeded = AppSpec("shop", "game", "nginx", volume=Volume(1, "/data", seed="old-world"))
    with pytest.raises(Problem, match="no claim old-world in stack shop"):
        await stacks.deploy("lab", seeded, {}, "admin")
    await stacks.deploy("lab", replace(shared, name="holder"), {}, "admin")  # db-data's
    with pytest.raises(Problem, match="holder uses claim db-data: one app per claim"):
        await stacks.deploy(
            "lab", replace(seeded, volume=Volume(1, "/data", seed="db-data")), {}, "admin"
        )
    await stacks.delete("lab", "shop", "holder", False, "admin")
    await stacks.deploy(
        "lab", replace(seeded, volume=Volume(1, "/data", seed="db-data")), {}, "admin"
    )
    game = k8s.objects["/apis/apps/v1/namespaces/shop/deployments/game"]
    pod = game["spec"]["template"]["spec"]
    # db-data has one writer: the game's pods are replaced, not rolled, and one at a time
    assert game["spec"]["strategy"] == {"type": "Recreate"}
    two = replace(
        seeded, name="game", replicas=2, volume=Volume(1, "/data", "cephfs", seed="db-data")
    )
    with pytest.raises(Problem, match="claim db-data takes one writer: one replica"):
        await stacks.update("lab", two, {}, "admin")
    assert pod["initContainers"][0]["image"] == apps.SEED_IMAGE
    assert {
        "name": "seed",
        "persistentVolumeClaim": {"claimName": "db-data", "readOnly": True},
    } in pod["volumes"]


async def test_image_and_yaml(k8s, stacks):
    await stacks.deploy("lab", web(), {"API_KEY": "k"}, "admin")
    dep = "/apis/apps/v1/namespaces/shop/deployments/web"
    await stacks.set_image("lab", "shop", "web", " ghcr.io/example/web:2.0 ", "admin")
    obj = k8s.objects[dep]
    assert obj["spec"]["template"]["spec"]["containers"][0]["image"] == "ghcr.io/example/web:2.0"
    assert apps.form_of(obj)["image"] == "ghcr.io/example/web:2.0"  # the form follows
    with pytest.raises(Problem, match="image reference"):
        await stacks.set_image("lab", "shop", "web", "bad image", "admin")
    # YAML: without the cluster's bookkeeping
    k8s.objects[dep]["status"] = {"readyReplicas": 1}
    k8s.objects[dep]["metadata"]["managedFields"] = [{"manager": "x"}]
    k8s.objects[dep]["metadata"]["resourceVersion"] = "42"
    k8s.objects[dep]["metadata"]["generation"] = 3
    y = await stacks.yaml("lab", "shop", "web")
    assert "status" not in y and "managedFields" not in y["metadata"]
    assert "resourceVersion" not in y["metadata"] and y["metadata"]["generation"] == 3
    k8s.objects[dep]["metadata"]["generation"] = 4  # its spec changed meanwhile
    with pytest.raises(Problem, match="changed since its YAML was shown"):
        await stacks.set_yaml("lab", "shop", "web", y, "admin")
    y = await stacks.yaml("lab", "shop", "web")
    y["spec"]["replicas"] = 3
    await stacks.set_yaml("lab", "shop", "web", y, "admin")
    assert k8s.objects[dep]["spec"]["replicas"] == 3
    for bad in (
        {**y, "kind": "Pod"},
        {**y, "metadata": {**y["metadata"], "name": "other"}},
        {**y, "metadata": {**y["metadata"], "namespace": "default"}},
        {"kind": "Deployment"},
    ):
        with pytest.raises(Problem, match="this is for app web in shop"):
            await stacks.set_yaml("lab", "shop", "web", bad, "admin")
    with pytest.raises(Problem, match="not found"):
        await stacks.set_yaml(
            "lab", "shop", "nope", {**y, "metadata": {**y["metadata"], "name": "nope"}}, "admin"
        )
    with pytest.raises(Problem, match="the cluster's own"):
        await stacks.yaml("lab", "kube-system", "coredns")
    actions = [a[0][1] for a in stacks.audits]
    assert "k3s.app.image" in actions and "k3s.app.yaml" in actions


async def test_k3b_routes(svc, k8s):  # noqa: F811
    app = create_app(services=svc, static_dir=None)
    ops = FakeOps()
    k = svc.kubernetes
    k.ops = lambda: ops
    k.poll = 0
    await k.create("web", spec(1), "admin")
    await finish(k)
    k._set("web", kubeconfig=KUBECONFIG)
    base = "/api/kubernetes/projects/web"
    body = {"stack": "shop", "name": "web", "image": "nginx:1.27", "ports": [{"port": 80}]}
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        assert (await c.post(f"{base}/apps", json=body, headers=h)).status_code == 200
        r = await c.put(f"{base}/apps/shop/web", json={**body, "image": "nginx:1.28"}, headers=h)
        assert r.json() == {"status": "updated", "notes": []}
        r = await c.put(f"{base}/apps/shop/other", json=body, headers=h)
        assert r.status_code == 400 and "can't change" in r.text
        r = await c.post(f"{base}/apps/shop/web/image", json={"image": "nginx:1.29"}, headers=h)
        assert r.json() == {"status": "updating"}
        y = (await c.get(f"{base}/apps/shop/web/yaml")).json()
        assert y["kind"] == "Deployment"
        r = await c.put(f"{base}/apps/shop/web/yaml", json=y, headers=h)
        assert r.json() == {"status": "applied"}
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        assert (await c.get(f"{base}/apps/shop/web/yaml")).status_code == 403  # manage
        assert (await c.put(f"{base}/apps/shop/web/yaml", json=y, headers=h)).status_code == 403
        assert (await c.put(f"{base}/apps/shop/web", json=body, headers=h)).status_code == 403
        r = await c.post(f"{base}/apps/shop/web/image", json={"image": "x"}, headers=h)
        assert r.status_code == 403


async def test_a_secret_value_is_needed_once(k8s, stacks):
    from dataclasses import replace

    with pytest.raises(Problem, match="API_KEY: a secret value is needed") as e:
        await stacks.deploy("lab", web(), {"API_KEY": ""}, "admin")
    assert e.value.status == 400
    await stacks.deploy("lab", web(), {"API_KEY": "k"}, "admin")
    k8s.objects["/api/v1/namespaces/shop/secrets/web-env"]["data"] = {"API_KEY": "aw=="}
    await stacks.update("lab", web(), {"API_KEY": ""}, "admin")  # empty: kept
    sec = k8s.objects["/api/v1/namespaces/shop/secrets/web-env"]
    assert sec["data"] == {"API_KEY": "aw=="}  # the value wasn't sent again
    with pytest.raises(Problem, match="NEW: a secret value is needed"):
        await stacks.update("lab", replace(web(), secret_env=["API_KEY", "NEW"]), {}, "admin")


async def test_k3b_review_cases(k8s, stacks):
    """From the K3b review (D102)."""
    from dataclasses import replace

    base = "/api/v1/namespaces/shop"
    # a refused deploy leaves nothing: its checks come before any write, and the idle
    # Deployment it made first goes again
    bad = replace(db(), registry="ghcr.io")  # no credentials
    with pytest.raises(Problem, match="needs a username and password"):
        await stacks.deploy("lab", bad, {}, "admin")
    left = [p for p in k8s.objects if p.startswith(base + "/") or "/namespaces/shop/" in p]
    assert left == []
    # the Deployment is made first, with no pods, then what it needs, then its replicas
    k8s.calls.clear()
    await stacks.deploy("lab", db(), {}, "admin")
    writes = [(m, p) for m, p in k8s.calls if m != "GET"]
    assert writes[0] == ("POST", "/apis/apps/v1/namespaces/shop/deployments")
    assert ("PATCH", "/api/v1/namespaces/shop/persistentvolumeclaims/db-data") in writes[1:]
    dep = "/apis/apps/v1/namespaces/shop/deployments/db"
    assert k8s.objects[dep]["spec"]["replicas"] == 1
    # another host for the registry: new credentials needed
    await stacks.deploy(
        "lab", replace(web(), registry="ghcr.io", ports=[]), {"API_KEY": "k"}, "admin", ("u", "p")
    )
    k8s.objects[f"{base}/secrets/web-env"]["data"] = {"API_KEY": "aw=="}
    with pytest.raises(Problem, match="quay.io needs a username"):
        await stacks.update("lab", replace(web(), registry="quay.io", ports=[]), {}, "admin")
    # existing claims: one app each; the claim's own class decides
    with pytest.raises(Problem, match="db uses claim db-data"):
        await stacks.deploy(
            "lab",
            AppSpec("shop", "x", "nginx", volume=Volume(1, "/d", claim="db-data")),
            {},
            "admin",
        )
    k8s.objects[f"{base}/persistentvolumeclaims/shared"] = {
        "metadata": {"name": "shared", "namespace": "shop"},
        "spec": {"storageClassName": "cephfs"},
    }
    two = AppSpec(
        "shop", "files", "nginx", replicas=2, volume=Volume(1, "/d", "ceph", claim="shared")
    )
    await stacks.deploy("lab", two, {}, "admin")  # cephfs: several replicas fine
    d = k8s.objects["/apis/apps/v1/namespaces/shop/deployments/files"]
    assert d["spec"]["strategy"]["type"] == "RollingUpdate"
    k8s.objects[f"{base}/persistentvolumeclaims/rbd"] = {
        "metadata": {"name": "rbd", "namespace": "shop"},
        "spec": {"storageClassName": "ceph"},
    }
    with pytest.raises(Problem, match="claim rbd takes one writer"):
        await stacks.deploy(
            "lab",
            replace(two, name="other", volume=Volume(1, "/d", "cephfs", claim="rbd")),
            {},
            "admin",
        )
    [shop] = [s for s in await stacks.stacks("lab") if s["name"] == "shop"]
    assert shop["claims"] == ["db-data", "rbd", "shared"] and shop["free_claims"] == ["rbd"]


async def test_k3b_review_cases_two(k8s, stacks):
    """Ownership, restarts, scale kept, cleanup after the apply (K3b review, D102)."""
    from dataclasses import replace

    from mcui.kubernetes.apps import File

    spec = replace(web(), files=[File("/etc/a.conf", "a=1")])
    await stacks.deploy("lab", spec, {"API_KEY": "k"}, "admin")
    dep = "/apis/apps/v1/namespaces/shop/deployments/web"
    base = "/api/v1/namespaces/shop"
    k8s.objects[f"{base}/secrets/web-env"]["data"] = {"API_KEY": "aw=="}
    tmpl = lambda: k8s.objects[dep]["spec"]["template"]["metadata"].get("annotations", {})  # noqa: E731
    first = tmpl()["microcloud-ui/files"]
    # scale goes through the form: a new image keeps the count
    await stacks.scale("lab", "shop", "web", 3, "admin")
    await stacks.set_image("lab", "shop", "web", "nginx:2", "admin")
    assert k8s.objects[dep]["spec"]["replicas"] == 3
    # a file's content changed: the pods restart (its hash on the template)
    edited = replace(spec, image="nginx:2", replicas=3, files=[File("/etc/a.conf", "a=2")])
    await stacks.update("lab", edited, {}, "admin")
    assert (
        tmpl()["microcloud-ui/files"] != first and "kubectl.kubernetes.io/restartedAt" not in tmpl()
    )
    # a new secret value: a restart stamp, kept by later applies (no extra rollouts)
    await stacks.update("lab", edited, {"API_KEY": "new"}, "admin")
    stamp = tmpl()["kubectl.kubernetes.io/restartedAt"]
    await stacks.scale("lab", "shop", "web", 2, "admin")
    assert tmpl()["kubectl.kubernetes.io/restartedAt"] == stamp
    # an app from before: the old Update entries of ours go (python-httpx: K3a's)
    k8s.objects[dep]["metadata"]["managedFields"] = [
        {"manager": "python-httpx/0.28", "operation": "Update"},
        {"manager": "microcloud-ui", "operation": "Apply"},
        {"manager": "k3s", "operation": "Update", "subresource": "status"},
    ]
    k8s.objects[dep]["metadata"]["resourceVersion"] = "7"
    await stacks.update("lab", edited, {}, "admin")
    assert [f["manager"] for f in k8s.objects[dep]["metadata"]["managedFields"]] == [
        "microcloud-ui",
        "k3s",
    ]
    assert dep in k8s.json_patches
    # a refused apply: what it no longer needs is still there
    k8s.fail_apply = True
    with pytest.raises(Problem, match="invalid"):
        await stacks.update("lab", replace(edited, files=[], secret_env=[]), {}, "admin")
    assert (
        f"{base}/configmaps/web-files" in k8s.objects and f"{base}/secrets/web-env" in k8s.objects
    )
    k8s.fail_apply = False
    # a volume of its own, then an existing claim: deleting the app takes its own too
    await stacks.update("lab", replace(edited, replicas=1, volume=Volume(1, "/v")), {}, "admin")
    k8s.objects[f"{base}/persistentvolumeclaims/web-data"]["metadata"]["labels"] = {
        "app.kubernetes.io/name": "web"
    }
    k8s.objects[f"{base}/persistentvolumeclaims/spare"] = {
        "metadata": {"name": "spare"},
        "spec": {"storageClassName": "cephfs"},
    }
    notes = await stacks.update(
        "lab", replace(edited, volume=Volume(1, "/v", claim="spare")), {}, "admin"
    )
    assert notes == ["its volume web-data is kept: delete it with the app"]
    await stacks.delete("lab", "shop", "web", False, "admin")
    assert f"{base}/persistentvolumeclaims/web-data" not in k8s.objects
    assert f"{base}/persistentvolumeclaims/spare" in k8s.objects  # not its own
    # a file mounted where the volume is: refused before anything
    with pytest.raises(Problem, match="twice"):
        await stacks.deploy(
            "lab", replace(spec, volume=Volume(1, "/etc/a.conf")), {"API_KEY": "k"}, "admin"
        )


async def test_an_edit_to_recreate_clears_the_defaulted_rolling_update(k8s, stacks):
    """Live, 2026-12-22: a Deployment made RollingUpdate keeps the server's rollingUpdate
    defaults, which no apply owns; Recreate refuses them. Going to Recreate (an edit that
    adds a one-writer mount, say), a merge patch clears them first (the fake refuses as
    the API server does)."""
    from dataclasses import replace

    await stacks.deploy("lab", db(), {}, "admin")  # db-data, a one-writer claim
    await stacks.delete("lab", "shop", "db", True, "admin")
    plain = AppSpec("shop", "files", "nginx")
    await stacks.deploy("lab", plain, {}, "admin")
    dep = "/apis/apps/v1/namespaces/shop/deployments/files"
    assert k8s.objects[dep]["spec"]["strategy"].get("rollingUpdate")  # the server's defaults
    mounted = replace(plain, mounts=[apps.Mount("db-data", "/data")])
    await stacks.update("lab", mounted, {}, "admin")
    assert k8s.objects[dep]["spec"]["strategy"] == {"type": "Recreate"}
