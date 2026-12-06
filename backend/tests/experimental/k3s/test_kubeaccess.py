"""Per-user kubeconfigs (D102, K5f): a ServiceAccount each, bound as the person's role."""

import asyncio
import base64

import httpx
import pytest
import yaml

from mcui.experimental.k3s import kubeaccess
from mcui.experimental.k3s import service as service_mod
from tests.experimental.k3s.test_k3s import svc  # noqa: F401
from tests.experimental.k3s.test_stacks import KUBECONFIG, k8s  # noqa: F401

NS = "/api/v1/namespaces/mcui-users"
RBAC = "/apis/rbac.authorization.k8s.io/v1"


def sa_path(name):
    return f"{NS}/serviceaccounts/{kubeaccess.account(name)}"


def crb(name):
    return f"{RBAC}/clusterrolebindings/mcui-{kubeaccess.account(name)}"


def rb(stack, name):
    return f"{RBAC}/namespaces/{stack}/rolebindings/mcui-{kubeaccess.account(name)}"


def test_objects():
    sa = kubeaccess.account("alice@example.com")
    assert sa.startswith("u-") and len(sa) == 42 and sa == kubeaccess.account("alice@example.com")
    assert kubeaccess.account("bob") != sa
    acc = kubeaccess.service_account("alice@example.com", "7:1.5", "view")
    anns = acc["metadata"]["annotations"]
    assert anns == {kubeaccess.USER_ANNOTATION: "alice@example.com", kubeaccess.PERSON: "7:1.5"}
    assert acc["automountServiceAccountToken"] is False
    c = kubeaccess.cluster_binding("alice@example.com")
    assert c["roleRef"]["name"] == "cluster-admin" and c["subjects"][0]["name"] == sa
    r = kubeaccess.view_binding("alice@example.com", "shop")
    assert r["roleRef"]["name"] == "view" and r["metadata"]["labels"][kubeaccess.USER_LABEL] == sa
    assert kubeaccess.token_request(2)["spec"]["expirationSeconds"] == 172800
    ns = kubeaccess.namespace()["metadata"]["labels"]
    assert ns["pod-security.kubernetes.io/enforce"] == "restricted"
    assert "app.kubernetes.io/managed-by" not in ns  # never one of the app's stacks
    for name in ('a"b\\c', "bell\x07", "x\n---\ny: 1", "tab\tz"):
        text = kubeaccess.kubeconfig(
            "https://192.0.2.20:6443", "-----BEGIN CERTIFICATE-----\n", "dev", name, "tok"
        )
        cfg = yaml.safe_load(text)
        assert cfg["users"][0] == {"name": f"{name}@dev", "user": {"token": "tok"}}
        assert cfg["contexts"][0]["context"]["user"] == f"{name}@dev"
        ca = cfg["clusters"][0]["cluster"]["certificate-authority-data"]
        assert base64.b64decode(ca).decode() == "-----BEGIN CERTIFICATE-----\n"


def test_file_names():
    from mcui.experimental.k3s.api import _safe_name

    assert _safe_name("alice@example.com") == "alice_example.com"
    assert _safe_name('a"b/../c') == "a_b_.._c"
    assert _safe_name("") == "user"


async def _cluster(svc):  # noqa: F811
    from mcui.main import create_app
    from tests.experimental.k3s.test_k3s import FakeOps, finish, spec

    app = create_app(services=svc, static_dir=None)
    k = svc.experimental["k3s"]
    k.ops = lambda: FakeOps()
    k.poll = 0
    await k.create("web", spec(1), "admin")
    await finish(k)
    k._set("web", kubeconfig=KUBECONFIG)
    return app, k


async def check(k):
    k._access_at.clear()
    k._access_due("web")
    await k._access_task["web"]


async def test_kubeconfigs_follow_roles(svc, k8s):  # noqa: F811
    from mcui.api.deps import CSRF_HEADER
    from tests.test_api import client, login

    app, k = await _cluster(svc)
    await k.stacks.set_stack_secrets("web", "shop", {"a": "b"}, "admin")  # a stack
    store = svc.store
    store.add_user("pat", "patpatpat1", "project")
    store.set_grant("pat", "web", "viewer")
    base = "/api/experimental/k3s/projects/web/cluster"
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        r = await c.post(f"{base}/kubeconfig/mine", json={"days": 7}, headers=h)
        assert r.status_code == 200, r.text
        assert r.headers["cache-control"] == "no-store"
        assert r.json()["file"] == "web-admin-kubeconfig.yaml"
        cfg = yaml.safe_load(r.json()["kubeconfig"])
        assert cfg["users"][0]["user"]["token"].startswith(f"tok-{kubeaccess.account('admin')}")
        assert crb("admin") in k8s.objects
        r = await c.post(f"{base}/kubeconfig/mine", json={"days": 91}, headers=h)
        assert r.status_code == 422
        # the cluster's own namespace for these isn't a stack
        assert "mcui-users" not in [s["name"] for s in await k.stacks.stacks("web")]
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        assert (await c.get(f"{base}/kubeconfigs")).json() == {"kubeconfigs": [], "role": "view"}
        r = await c.post(f"{base}/kubeconfig/mine", json={}, headers=h)
        assert r.status_code == 200
        # view in the app's stacks only, never cluster-wide
        assert crb("viewer") not in k8s.objects and rb("shop", "viewer") in k8s.objects
        rows = (await c.get(f"{base}/kubeconfigs")).json()["kubeconfigs"]
        assert [(x["username"], x["role"]) for x in rows] == [("viewer", "view")]
        assert rows[0]["expires_at"] - rows[0]["issued_at"] == 30 * 86400
        r = await c.delete(f"{base}/kubeconfigs/admin", headers=h)
        assert r.status_code == 403  # not another's
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        rows = (await c.get(f"{base}/kubeconfigs")).json()["kubeconfigs"]
        assert [x["username"] for x in rows] == ["admin", "viewer"]
        # a new stack, and the viewer made an admin: bound again in the background
        await k.stacks.set_stack_secrets("web", "blog", {"a": "b"}, "admin")
        store.set_role("viewer", "admin")
        await check(k)
        assert crb("viewer") in k8s.objects and rb("shop", "viewer") not in k8s.objects
        assert k.kubeconfig_rows("web", "viewer")[0]["role"] == "cluster-admin"
        store.set_role("viewer", "viewer")  # and back: view in every stack, the new one too
        await check(k)
        assert crb("viewer") not in k8s.objects and rb("blog", "viewer") in k8s.objects
        k._access_due("web")
        assert k._access_task["web"].done()  # not again within a minute
        r = await c.delete(f"{base}/kubeconfigs/viewer", headers=h)
        assert r.json() == {"status": "revoked"}
        assert sa_path("viewer") not in k8s.objects and rb("blog", "viewer") not in k8s.objects
        # with no record: still done (an account a cut-short request left), a name with /
        r = await c.delete(f"{base}/kubeconfigs/ops/ci", headers=h)
        assert r.json() == {"status": "revoked"}
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "pat", "patpatpat1")}
        r = await c.post(f"{base}/kubeconfig/mine", json={"days": 1}, headers=h)
        assert r.status_code == 200
        assert (await c.delete(f"{base}/kubeconfigs/pat", headers=h)).json() == {
            "status": "revoked"
        }
        r = await c.post(f"{base}/kubeconfig/mine", json={"days": 1}, headers=h)
    # the person loses the project, or it's expired: their account goes
    store.remove_grant("pat", "web")
    await check(k)
    assert k.kubeconfig_rows("web", "pat") == [] and sa_path("pat") not in k8s.objects
    k.db.execute("UPDATE exp_k3s_kubeconfigs SET expires_at = 0 WHERE username = 'admin'")
    await check(k)
    assert k.kubeconfig_rows("web") == []


async def test_review_fixes(svc, k8s, monkeypatch):  # noqa: F811
    _, k = await _cluster(svc)
    store = svc.store
    await k.stacks.set_stack_secrets("web", "shop", {"a": "b"}, "admin")
    # a project admin: read only, as the app lets them in an unrestricted project
    store.add_user("pa", "papapapa12", "project")
    store.set_grant("pa", "web", "admin")
    pa = store.get_user("pa")
    assert k.kube_role(pa, "web") == "view"
    await k.user_kubeconfig("web", pa, 1)
    assert crb("pa") not in k8s.objects and rb("shop", "pa") in k8s.objects
    # one made as cluster-admin before: bound down by the check
    k.db.execute("UPDATE exp_k3s_kubeconfigs SET role = 'cluster-admin' WHERE username = 'pa'")
    await check(k)
    assert k.kubeconfig_rows("web", "pa")[0]["role"] == "view"
    # a shorter one doesn't cut a longer one short
    admin = store.get_user("admin")
    await k.user_kubeconfig("web", admin, 90)
    await k.user_kubeconfig("web", admin, 1)
    r = k.kubeconfig_rows("web", "admin")[0]
    assert r["expires_at"] - r["issued_at"] > 80 * 86400
    # another person of a deleted one's name: the old account goes, not bound to the new
    store.add_user("dana", "danadana12", "viewer")
    await k.user_kubeconfig("web", store.get_user("dana"), 30)
    old = k8s.objects[sa_path("dana")]
    old["metadata"]["uid"] = "old"
    store.delete_user("dana")
    store.add_user("dana", "danadana12", "admin")
    await check(k)
    assert sa_path("dana") not in k8s.objects and crb("dana") not in k8s.objects
    # and a kubeconfig for the new one starts from a new account
    store.delete_user("dana")
    store.add_user("dana", "danadana12", "viewer")
    k.db.execute("INSERT INTO exp_k3s_kubeconfigs VALUES ('web', 'dana', 999, 'view', 0, 1e12)")
    k8s.objects[sa_path("dana")] = {"metadata": {"name": "x", "uid": "old"}}
    await k.user_kubeconfig("web", store.get_user("dana"), 1)
    assert k8s.objects[sa_path("dana")]["metadata"].get("uid") != "old"
    # an account of that name for someone else: refused, not taken
    k8s.objects[sa_path("dana")]["metadata"]["annotations"] = {
        kubeaccess.USER_ANNOTATION: "mallory"
    }
    from mcui.experimental.k3s.stacks import Problem as StackProblem

    with pytest.raises(StackProblem, match="mallory's"):
        await k.user_kubeconfig("web", store.get_user("dana"), 1)
    k8s.objects.pop(sa_path("dana"))
    # the cluster's own namespaces, and one being deleted: never a viewer's
    k8s.objects["/api/v1/namespaces/kube-system"]["metadata"]["labels"] = {
        "app.kubernetes.io/managed-by": "microcloud-ui",
        "pod-security.kubernetes.io/enforce": "baseline",
    }
    await k.stacks.set_stack_secrets("web", "going", {"a": "b"}, "admin")
    k8s.objects["/api/v1/namespaces/going"]["status"] = {"phase": "Terminating"}
    k8s.objects["/api/v1/namespaces/plain"] = {
        "metadata": {"name": "plain", "labels": {"app.kubernetes.io/managed-by": "microcloud-ui"}}
    }
    viewer = store.get_user("viewer")
    await k.user_kubeconfig("web", viewer, 1)
    for ns in ("kube-system", "going", "plain"):
        assert rb(ns, "viewer") not in k8s.objects, ns
    assert rb("shop", "viewer") in k8s.objects
    # a RoleBinding refused in one stack: the others still made
    real = type(k8s).__call__

    def refuse(self, request):
        if request.method == "PATCH" and "/namespaces/shop/rolebindings/" in request.url.path:
            return httpx.Response(403, json={"message": "being terminated"})
        return real(self, request)

    monkeypatch.setattr(type(k8s), "__call__", refuse)
    await k.stacks.set_stack_secrets("web", "blog", {"a": "b"}, "admin")
    await k.user_kubeconfig("web", viewer, 1)
    assert rb("blog", "viewer") in k8s.objects
    monkeypatch.setattr(type(k8s), "__call__", real)
    # one row failing stops no revocation: revocations first, each on its own
    store.add_user("zed", "zedzedzed1", "viewer")
    await k.user_kubeconfig("web", store.get_user("zed"), 1)
    store.delete_user("zed")

    def broken(self, request):
        if request.method == "PATCH" and "/serviceaccounts/" in request.url.path:
            return httpx.Response(500, json={"message": "boom"})
        return real(self, request)

    monkeypatch.setattr(type(k8s), "__call__", broken)
    await check(k)
    assert sa_path("zed") not in k8s.objects and k.kubeconfig_rows("web", "zed") == []
    monkeypatch.setattr(type(k8s), "__call__", real)

    def broken_delete(self, request):
        if request.method == "DELETE" and "/serviceaccounts/" in request.url.path:
            return httpx.Response(500, json={"message": "boom"})
        return real(self, request)

    store.add_user("yan", "yanyanyan1", "viewer")
    await k.user_kubeconfig("web", store.get_user("yan"), 1)
    store.delete_user("yan")
    monkeypatch.setattr(type(k8s), "__call__", broken_delete)
    await check(k)  # logged, kept for the next time
    assert k.kubeconfig_rows("web", "yan")
    monkeypatch.setattr(type(k8s), "__call__", real)
    # revoked while the check rebinds: not made again
    rows_before = k.kubeconfig_rows

    def revoke_first(project, username=None):
        out = rows_before(project, username)
        if username == "viewer":
            k.db.execute("DELETE FROM exp_k3s_kubeconfigs WHERE username = 'viewer'")
            return []
        return out

    monkeypatch.setattr(k, "kubeconfig_rows", revoke_first)
    k8s.objects.pop(sa_path("viewer"), None)
    await check(k)
    assert sa_path("viewer") not in k8s.objects
    monkeypatch.setattr(k, "kubeconfig_rows", rows_before)

    # a token request that fails: the account is on record, so Revoke and the check find it
    def no_token(self, request):
        if request.url.path.endswith("/token"):
            return httpx.Response(500, json={"message": "boom"})
        return real(self, request)

    store.add_user("tia", "tiatiatia1", "viewer")
    monkeypatch.setattr(type(k8s), "__call__", no_token)
    with pytest.raises(StackProblem):
        await k.user_kubeconfig("web", store.get_user("tia"), 1)
    monkeypatch.setattr(type(k8s), "__call__", real)
    assert k.kubeconfig_rows("web", "tia")


async def test_kubeconfig_problems(svc, k8s, monkeypatch):  # noqa: F811
    from mcui.auth.store import User
    from mcui.experimental.k3s.service import Problem
    from mcui.experimental.k3s.stacks import Problem as StackProblem

    _, k = await _cluster(svc)
    admin = svc.store.get_user("admin")
    with pytest.raises(Problem, match="no cluster"):
        await k.user_kubeconfig("nope", admin, 1)
    with pytest.raises(Problem, match="can't see"):
        await k.user_kubeconfig("web", User(9, "x", "project"), 1)
    with pytest.raises(Problem, match="1 to 90"):
        await k.user_kubeconfig("web", admin, 0)
    with pytest.raises(Problem, match="no cluster"):
        await k.revoke_kubeconfig("nope", "admin", "admin")
    real = type(k8s).__call__

    def empty(self, request):
        if request.url.path.endswith("/token"):
            return httpx.Response(201, json={"status": {}})
        return real(self, request)

    monkeypatch.setattr(type(k8s), "__call__", empty)
    with pytest.raises(StackProblem, match="no token"):
        await k.user_kubeconfig("web", admin, 1)
    monkeypatch.setattr(type(k8s), "__call__", real)
    # its own loop, whatever the alerts: one round runs a check that's due
    monkeypatch.setattr(service_mod, "ACCESS_TICK", 0.001)
    k._access_at.clear()
    loop = asyncio.ensure_future(k.access_loop())
    await asyncio.sleep(0.05)
    loop.cancel()
    assert "web" in k._access_at
    # a cluster that isn't ready, or has none, or no kubeconfigs: nothing checked
    k.db.execute("DELETE FROM exp_k3s_kubeconfigs")
    k._access_at.clear()
    k._access_due("web")
    assert "web" not in k._access_at
    k._set("web", state="creating")
    k._access_due("web")
    k._access_due("nope")
    assert "web" not in k._access_at
