"""Helm charts (D102, K5e): releases listed from Helm's Secrets; charts through HelmCharts."""

import base64
import gzip
import json

import httpx
import pytest
import respx

from mcui.experimental.k3s import helm
from mcui.experimental.k3s import stacks as stacks_mod
from mcui.experimental.k3s.helm import Chart
from mcui.experimental.k3s.stacks import Problem
from tests.experimental.k3s.test_k3s import svc  # noqa: F401
from tests.experimental.k3s.test_stacks import k8s, stacks  # noqa: F401

HC = "/apis/helm.cattle.io/v1/namespaces/kube-system/helmcharts"


def secret(name, ns, rev, status, body=None, *, zipped=True):
    raw = json.dumps(
        body
        or {
            "chart": {"metadata": {"name": "redis", "version": f"20.{rev}.0", "appVersion": "7.4"}},
            "info": {"last_deployed": "2026-12-06T10:00:00Z", "description": "Install complete"},
            "config": {"password": "hunter2"},
        }
    ).encode()
    data = gzip.compress(raw) if zipped else raw
    return {
        "type": "helm.sh/release.v1",
        "metadata": {
            "name": f"sh.helm.release.v1.{name}.v{rev}",
            "namespace": ns,
            "labels": {"owner": "helm", "name": name, "status": status, "version": str(rev)},
        },
        "data": {"release": base64.b64encode(base64.b64encode(data)).decode()},
    }


def cache():
    return Chart("cache", "web", "redis", "https://charts.example.com/stable", "20.1.0", "a: 1\n")


def test_checks():
    helm.check(cache())
    helm.check(Chart("x", "web", "oci://registry.example.com/charts/thing", version="^1.2"))
    bad = [
        (Chart("Bad", "web", "redis", "https://c.example.com"), "release name"),
        (Chart("x" * 51, "web", "redis", "https://c.example.com"), "release name"),
        (Chart("x", "Web", "redis", "https://c.example.com"), "stack name"),
        (Chart("x", "web", "oci://bad host/x"), "OCI chart"),
        (Chart("x", "web", "oci://r.example.com/a", "https://c.example.com"), "no repository"),
        (Chart("x", "web", "re dis", "https://c.example.com"), "chart's name"),
        (Chart("x", "web", "redis", "http://c.example.com"), "https URL"),
        (Chart("x", "web", "redis", "https://u:p@c.example.com"), "password in it"),
        (Chart("x", "web", "redis", "https://c.example.com?x=1"), "https URL"),
        (Chart("x", "web", "redis", "https://c.example.com", "1;rm"), "isn't a version"),
        (Chart("x", "web", "redis", "https://c.example.com", values="a: [1"), "aren't YAML"),
        (Chart("x", "web", "redis", "https://c.example.com", values="- 1\n"), "a mapping"),
        (
            Chart("x", "web", "redis", "https://c.example.com", values="a" * (129 * 1024)),
            "at most",
        ),
    ]
    for c, why in bad:
        with pytest.raises(ValueError, match=why):
            helm.check(c)
    assert helm.values("~") == {}
    obj = helm.helmchart(cache())
    assert obj["metadata"]["labels"][helm.LABEL] == helm.USER
    assert obj["spec"] == {
        "chart": "redis",
        "repo": "https://charts.example.com/stable",
        "version": "20.1.0",
        "targetNamespace": "web",
        "createNamespace": False,
        "valuesContent": "a: 1\n",
    }
    assert helm.chart_of(obj) == cache()
    oci = helm.helmchart(Chart("x", "web", "oci://r.example.com/c/x"))
    assert "repo" not in oci["spec"] and "version" not in oci["spec"]


def test_releases_read():
    r = helm.release(secret("cache", "web", 2, "deployed"))
    assert r == {
        "name": "cache",
        "namespace": "web",
        "revision": 2,
        "status": "deployed",
        "chart": "redis",
        "chart_version": "20.2.0",
        "app_version": "7.4",
        "updated": "2026-12-06T10:00:00Z",
        "description": "Install complete",
    }
    assert "hunter2" not in json.dumps(r)  # its values never listed
    assert helm.release(secret("c", "web", 1, "deployed", zipped=False))["chart"] == "redis"
    junk = secret("c", "web", 1, "failed")
    junk["data"]["release"] = base64.b64encode(b"!!").decode()
    assert helm.release(junk)["chart"] == "" and helm.release(junk)["status"] == "failed"
    assert helm.release({"type": "Opaque", "metadata": {}}) is None
    big = secret("c", "web", 1, "deployed", {"pad": "x" * (helm.MAX_RELEASE + 10)})
    assert helm.release(big)["chart"] == ""  # a zip bomb isn't unpacked whole
    plain = secret("c", "web", 1, "deployed", {"pad": "x" * (helm.MAX_RELEASE + 10)}, zipped=False)
    assert helm.release(plain)["chart"] == ""


def test_versions():
    index = {"entries": {"redis": [{"version": "20.2.0"}, {"version": "20.1.0"}, {"x": 1}]}}
    assert helm.versions(index, "redis") == ["20.2.0", "20.1.0"]
    with pytest.raises(ValueError, match="no chart nope"):
        helm.versions(index, "nope")
    with pytest.raises(ValueError, match="isn't an index"):
        helm.versions(["x"], "redis")


async def test_install_list_upgrade_uninstall(k8s, stacks, monkeypatch):  # noqa: F811
    await stacks.helm_install("web", cache(), "admin")
    assert (
        k8s.objects["/api/v1/namespaces/web"]["metadata"]["labels"][
            "pod-security.kubernetes.io/enforce"
        ]
        == "baseline"
    )  # the stack made first, Pod Security on
    obj = k8s.objects[f"{HC}/cache"]
    assert obj["spec"]["targetNamespace"] == "web"
    with pytest.raises(Problem, match="has a chart cache already"):
        await stacks.helm_install("web", cache(), "admin")
    with pytest.raises(Problem, match="release name") as e:
        await stacks.helm_install("web", Chart("Bad", "web", "x", "https://c.example.com"), "a")
    assert e.value.status == 400
    with pytest.raises(Problem, match="cluster's own"):
        await stacks.helm_install("web", Chart("x", "kube-system", "x", "https://c.e.com"), "a")
    # listed: installing, until its release is there
    got = (await stacks.helm_list("web"))["releases"]
    assert [(r["name"], r["status"], r["helmchart"]["mine"]) for r in got] == [
        ("cache", "installing", True)
    ]
    for rev, status in ((1, "superseded"), (2, "deployed")):
        k8s.objects[f"/api/v1/namespaces/web/secrets/sh.helm.release.v1.cache.v{rev}"] = secret(
            "cache", "web", rev, status
        )
    k8s.objects["/api/v1/namespaces/kube-system/secrets/sh.helm.release.v1.traefik.v1"] = secret(
        "traefik", "kube-system", 1, "deployed"
    )
    k8s.objects[f"{HC}/traefik"] = {"metadata": {"name": "traefik", "namespace": "kube-system"}}
    got = (await stacks.helm_list("web"))["releases"]
    assert [(r["namespace"], r["name"], r["revision"]) for r in got] == [
        ("kube-system", "traefik", 1),
        ("web", "cache", 2),
    ]
    assert got[0]["helmchart"]["mine"] is False and got[1]["chart_version"] == "20.2.0"
    # its detail: the install Job's state and log
    obj["status"] = {"jobName": "helm-install-cache"}
    d = await stacks.helm_detail("web", "cache", values=True)
    assert d["values"] == "a: 1\n" and d["state"] == "gone"
    k8s.objects["/apis/batch/v1/namespaces/kube-system/jobs/helm-install-cache"] = {
        "metadata": {"name": "helm-install-cache"},
        "status": {
            "failed": 1,
            "conditions": [{"type": "Failed", "status": "True", "reason": "BackoffLimitExceeded"}],
        },
    }
    for n, t in (("helm-install-cache-old", "1"), ("helm-install-cache-new", "2")):
        k8s.objects[f"/api/v1/namespaces/kube-system/pods/{n}"] = {
            "metadata": {
                "name": n,
                "creationTimestamp": t,
                "labels": {"job-name": "helm-install-cache"},
            }
        }
    d = await stacks.helm_detail("web", "cache", values=False)
    assert d["values"] is None and d["state"] == "failed" and "listening" in d["log"]
    assert k8s.calls[-1][1].endswith("/pods/helm-install-cache-new/log")
    obj["status"] = {}
    # no jobName in its status (k3s 1.37, live): the controller's own name for it
    assert (await stacks.helm_detail("web", "cache", values=False))["job"] == "helm-install-cache"
    # upgraded: version and values; its stack and chart stay
    up = Chart("cache", "web", "redis", "https://charts.example.com/stable", "20.2.0", "")
    await stacks.helm_upgrade("web", up, "admin")
    assert k8s.objects[f"{HC}/cache"]["spec"]["version"] == "20.2.0"
    with pytest.raises(Problem, match="stack and chart stay"):
        await stacks.helm_upgrade(
            "web", Chart("cache", "web", "valkey", "https://charts.example.com/stable"), "a"
        )
    # k3s's, the app's own: not changed here
    for call in (
        stacks.helm_uninstall("web", "traefik", "a"),
        stacks.helm_detail("web", "traefik", values=True),
    ):
        with pytest.raises(Problem, match="wasn't installed here"):
            await call
    with pytest.raises(Problem, match="aren't YAML"):
        await stacks.helm_upgrade(
            "web", Chart("cache", "web", "redis", "https://c.example.com", values="["), "a"
        )
    with pytest.raises(Problem, match="cluster's own charts"):
        await stacks.helm_upgrade(
            "web", Chart("traefik", "kube-system", "traefik", "https://t.example.com"), "a"
        )
    # a repository given with its slash: the same one
    up = Chart("cache", "web", "redis", "https://charts.example.com/stable/", "", "")
    await stacks.helm_upgrade("web", up, "admin")
    assert "version" not in k8s.objects[f"{HC}/cache"]["spec"]  # the newest again
    await stacks.helm_uninstall("web", "cache", "admin")
    assert f"{HC}/cache" not in k8s.objects
    actions = [a[0][1] for a in stacks.audits]
    assert [a for a in actions if a.startswith("k3s.helm")] == [
        "k3s.helm.install",
        "k3s.helm.upgrade",
        "k3s.helm.upgrade",
        "k3s.helm.uninstall",
    ]
    install = next(a for a in stacks.audits if a[0][1] == "k3s.helm.install")
    assert install[1]["detail"]["repo"] == "https://charts.example.com/stable"


async def test_a_stack_with_a_chart(k8s, stacks, monkeypatch):  # noqa: F811
    await stacks.helm_install("web", cache(), "admin")
    with pytest.raises(Problem, match=r"still has apps \(chart cache\)"):
        await stacks.delete_stack("web", "web", False, False, "admin")
    await stacks.delete_stack("web", "web", True, False, "admin")
    assert f"{HC}/cache" not in k8s.objects and "/api/v1/namespaces/web" not in k8s.objects
    # one slow to uninstall: the stack waits, then says so (its release lives in it)
    await stacks.helm_install("web", cache(), "admin")
    monkeypatch.setattr(stacks_mod, "HELM_TRIES", 2)
    monkeypatch.setattr(stacks_mod, "HELM_WAIT", 0)
    real = type(k8s).__call__

    def finalised(self, request):
        if request.method == "DELETE" and "/helmcharts/" in request.url.path:
            return httpx.Response(200, json={})  # the controller's finalizer holds it
        return real(self, request)

    monkeypatch.setattr(type(k8s), "__call__", finalised)
    with pytest.raises(Problem, match="still being uninstalled"):
        await stacks.delete_stack("web", "web", True, False, "admin")
    assert "/api/v1/namespaces/web" in k8s.objects


async def test_routes(svc, k8s):  # noqa: F811
    from mcui.api.deps import CSRF_HEADER
    from mcui.main import create_app
    from tests.experimental.k3s.test_k3s import FakeOps, finish, spec
    from tests.experimental.k3s.test_stacks import KUBECONFIG
    from tests.test_api import client, login

    app = create_app(services=svc, static_dir=None)
    k = svc.experimental["k3s"]
    k.ops = lambda: FakeOps()
    k.poll = 0
    base = "/api/experimental/k3s/projects/web"
    body = {
        "name": "cache",
        "stack": "web",
        "chart": "redis",
        "repo": "https://charts.example.com/stable",
        "values": "auth:\n  password: hunter2\n",
    }
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        await k.create("web", spec(1), "admin")
        await finish(k)
        k._set("web", kubeconfig=KUBECONFIG)
        assert (await c.post(f"{base}/helm", json=body, headers=h)).json() == {
            "status": "installing"
        }
        listed = (await c.get(f"{base}/helm")).json()["releases"]
        assert listed[0]["name"] == "cache" and "hunter2" not in json.dumps(listed)
        d = (await c.get(f"{base}/helm/cache")).json()
        assert d["values"] == body["values"]
        r = await c.put(f"{base}/helm/cache", json={**body, "version": "20.2.0"}, headers=h)
        assert r.json() == {"status": "upgrading"}
        r = await c.put(f"{base}/helm/other", json=body, headers=h)
        assert r.status_code == 400
        assert (await c.delete(f"{base}/helm/cache", headers=h)).json() == {
            "status": "uninstalling"
        }
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        assert (await c.get(f"{base}/helm")).status_code == 200  # listed for viewers
        assert (await c.get(f"{base}/helm/cache")).status_code == 403
        assert (await c.post(f"{base}/helm", json=body, headers=h)).status_code == 403
        assert (await c.put(f"{base}/helm/cache", json=body, headers=h)).status_code == 403
        assert (await c.delete(f"{base}/helm/cache", headers=h)).status_code == 403
        q = {"repo": "https://charts.example.com/stable", "chart": "redis"}
        assert (await c.get(f"{base}/helm-versions", params=q)).status_code == 403


@respx.mock
async def test_versions_from_a_repository(svc):  # noqa: F811
    from mcui.experimental.k3s.service import Problem as ClusterProblem
    from mcui.main import create_app

    create_app(services=svc, static_dir=None)
    k = svc.experimental["k3s"]

    async def resolve(host):
        return ["127.0.0.1"] if host == "loop.example.com" else ["192.0.2.10"]

    k.registry.resolve = resolve
    index = "entries:\n  redis:\n    - version: 20.2.0\n    - version: 20.1.0\n"
    respx.get("https://charts.example.com/stable/index.yaml").mock(
        return_value=httpx.Response(200, text=index)
    )
    assert await k.helm_versions("https://charts.example.com/stable/", "redis") == [
        "20.2.0",
        "20.1.0",
    ]
    with pytest.raises(ClusterProblem, match="no chart valkey"):
        await k.helm_versions("https://charts.example.com/stable", "valkey")
    respx.get("https://charts.example.com/bad/index.yaml").mock(
        return_value=httpx.Response(200, text="a: [")
    )
    with pytest.raises(ClusterProblem):
        await k.helm_versions("https://charts.example.com/bad", "redis")
    respx.get("https://charts.example.com/none/index.yaml").mock(return_value=httpx.Response(404))
    with pytest.raises(ClusterProblem, match="HTTP 404"):
        await k.helm_versions("https://charts.example.com/none", "redis")
    with pytest.raises(ClusterProblem, match="can't be a registry"):
        await k.helm_versions("https://loop.example.com", "redis")
    with pytest.raises(ClusterProblem, match="https URL"):
        await k.helm_versions("http://charts.example.com", "redis")


def test_review_fixes():
    for n in sorted(helm.RESERVED):
        with pytest.raises(ValueError, match="cluster's own charts"):
            helm.check(Chart(n, "web", "x", "https://c.example.com"))
    with pytest.raises(ValueError, match="isn't a version"):
        helm.check(Chart("x", "web", "redis", "https://c.example.com", "1.0 --set=a"))
    # a Secret that only looks like Helm's: what its labels say, never a crash
    odd = secret("c", "web", 1, "deployed")
    odd["metadata"]["labels"]["version"] = "abc"
    assert helm.release(odd)["revision"] == 0
    for body in ([1], {"chart": "s"}, {"chart": {"metadata": {"name": ["x"]}}}):
        r = helm.release(secret("c", "web", 1, "deployed", body))
        assert r["chart"] == "", body
    # an index of aliases isn't expanded; only short scalars
    import yaml

    bomb = "a: &a [x, x, x, x, x, x, x, x, x, x]\n"
    for i in range(1, 8):
        bomb += f"l{i}: &l{i} [{', '.join(['*' + ('a' if i == 1 else f'l{i - 1}')] * 10)}]\n"
    bomb += "entries:\n  foo:\n    - version: *l7\n    - version: 1.2.3\n    - version: ''\n"
    assert helm.versions(yaml.safe_load(bomb), "foo") == ["1.2.3"]
    with pytest.raises(ValueError, match="isn't an index"):
        helm.versions({"entries": []}, "x")


async def test_install_review_fixes(k8s, stacks, monkeypatch):  # noqa: F811
    # a release of that name installed with the helm command: not taken over
    k8s.objects["/api/v1/namespaces/web"] = {
        "metadata": {"name": "web", "labels": {"app.kubernetes.io/managed-by": "microcloud-ui"}}
    }
    k8s.objects["/api/v1/namespaces/web/secrets/sh.helm.release.v1.cache.v1"] = secret(
        "cache", "web", 1, "deployed"
    )
    with pytest.raises(Problem, match="installed otherwise"):
        await stacks.helm_install("web", cache(), "admin")
    assert f"{HC}/cache" not in k8s.objects
    # listing: metadata first, then each newest body; a chart whose install failed says so
    k8s.objects[f"{HC}/queue"] = {
        "metadata": {"name": "queue", "labels": {helm.LABEL: helm.USER}},
        "spec": {"chart": "rabbitmq", "targetNamespace": "web"},
        "status": {"jobName": "helm-install-queue"},
    }
    k8s.objects["/apis/batch/v1/namespaces/kube-system/jobs/helm-install-queue"] = {
        "metadata": {"name": "helm-install-queue"},
        "status": {"conditions": [{"type": "Failed", "status": "True"}]},
    }
    got = {r["name"]: r for r in (await stacks.helm_list("web"))["releases"]}
    assert got["queue"]["status"] == "failed" and got["cache"]["chart"] == "redis"
    secret_gets = [c for c in k8s.calls if c[1].endswith("/secrets/sh.helm.release.v1.cache.v1")]
    assert secret_gets  # its body read on its own
    k8s.objects.pop("/apis/batch/v1/namespaces/kube-system/jobs/helm-install-queue")
    got = {r["name"]: r for r in (await stacks.helm_list("web"))["releases"]}
    assert got["queue"]["status"] == "installing"
    k8s.objects[f"{HC}/queue"]["status"] = {}
    got = {r["name"]: r for r in (await stacks.helm_list("web"))["releases"]}
    assert got["queue"]["status"] == "installing"
    # a stack with charts: cluster admins delete it
    with pytest.raises(Problem, match="cluster admins delete it"):
        await stacks.delete_stack("web", "web", True, True, "pm", admin=False)
    assert f"{HC}/queue" in k8s.objects
    # one installed into it while it was deleted: deleted after it too
    real = type(k8s).__call__

    def sneak(self, request):
        out = real(self, request)
        if request.method == "DELETE" and request.url.path == "/api/v1/namespaces/web":
            self.objects[f"{HC}/late"] = {
                "metadata": {"name": "late", "labels": {helm.LABEL: helm.USER}},
                "spec": {"chart": "x", "targetNamespace": "web"},
            }
        return out

    monkeypatch.setattr(type(k8s), "__call__", sneak)
    k8s.objects.pop("/api/v1/namespaces/web/secrets/sh.helm.release.v1.cache.v1")
    await stacks.delete_stack("web", "web", True, True, "admin")
    assert f"{HC}/late" not in k8s.objects and f"{HC}/queue" not in k8s.objects


async def test_the_controllers_job_by_its_name(k8s, stacks):  # noqa: F811
    """No jobName in a HelmChart's status (k3s 1.37, live): the controller's own name for
    it, and only a Job it owns (review)."""
    helm.check(Chart("x" * 50, "web", "redis", "https://c.example.com"))  # fits a label
    await stacks.helm_install("web", cache(), "admin")
    obj = k8s.objects[f"{HC}/cache"]
    obj["metadata"]["uid"] = "chart-1"
    job = "/apis/batch/v1/namespaces/kube-system/jobs/helm-install-cache"
    failed = {"conditions": [{"type": "Failed", "status": "True"}]}
    k8s.objects[job] = {
        "metadata": {"name": "helm-install-cache", "ownerReferences": [{"uid": "chart-1"}]},
        "status": failed,
    }
    got = {r["name"]: r for r in (await stacks.helm_list("web"))["releases"]}
    assert got["cache"]["status"] == "failed"
    assert (await stacks.helm_detail("web", "cache", values=False))["state"] == "failed"
    # a leftover of an earlier chart of that name: not this one's
    k8s.objects[job]["metadata"]["ownerReferences"] = [{"uid": "chart-0"}]
    got = {r["name"]: r for r in (await stacks.helm_list("web"))["releases"]}
    assert got["cache"]["status"] == "installing"
    d = await stacks.helm_detail("web", "cache", values=False)
    assert d["state"] == "gone" and d["log"] == ""
    # a chart outside kube-system (kubectl's): never looked for there
    from mcui.experimental.k3s.helm import _job_of

    other = {"metadata": {"name": "cache", "namespace": "tools", "uid": "chart-1"}}
    assert await _job_of(stacks._kube("web"), other) == ("helm-install-cache", None)
