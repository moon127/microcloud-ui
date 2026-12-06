"""Image update checks (D102, K5d): registries asked for a tag's digest and newer tags."""

import asyncio
import base64
import json

import httpx
import pytest
import respx

from mcui.experimental.k3s import apps, images
from mcui.experimental.k3s.apps import AppSpec, Port
from mcui.experimental.k3s.images import Ref, Registry, RegistryError, newer, parse
from tests.experimental.k3s.test_k3s import svc  # noqa: F401
from tests.experimental.k3s.test_stacks import k8s  # noqa: F401

D1 = "sha256:" + "1" * 64
D2 = "sha256:" + "2" * 64
HUB = "https://registry-1.docker.io/v2/library/postgres"
CHALLENGE = 'Bearer realm="https://auth.docker.io/token",service="registry.docker.io"'


async def _resolve(host):
    """Invented addresses: a name for loopback, one for link-local, the rest documentation's."""
    if host == "loop.example.com":
        return ["127.0.0.1"]
    if host == "meta.example.com":
        return ["192.0.2.9", "169.254.169.254"]
    if host == "127.1":
        return ["127.0.0.1"]
    if host == "gone.example.com":
        raise OSError(8, "nodename nor servname provided")
    return ["192.0.2.10"]


def reg(http):
    return Registry(http, resolve=_resolve)


def test_references():
    assert parse("postgres") == Ref("docker.io", "library/postgres", "latest", "")
    assert parse("postgres:17") == Ref("docker.io", "library/postgres", "17", "")
    assert parse("jellyfin/jellyfin:10.10") == Ref("docker.io", "jellyfin/jellyfin", "10.10", "")
    assert parse("ghcr.io/Org/app:1.4".replace("Org", "org")).api == "ghcr.io"
    assert parse("localhost:5000/x").registry == "localhost:5000"
    ref = parse(f"registry.example.com:5000/team/app:2@{D1}")
    assert (ref.registry, ref.repository, ref.tag, ref.digest) == (
        "registry.example.com:5000",
        "team/app",
        "2",
        D1,
    )
    assert parse(f"nginx@{D1}").tag == ""
    assert parse("postgres").api == "registry-1.docker.io"
    with pytest.raises(RegistryError):
        parse("Not/Valid")
    assert images.with_digest(f"postgres:17@{D1}", D2) == f"postgres:17@{D2}"


def test_newer_tags():
    tags = ["15", "16", "17", "18", "18-alpine", "latest", "19rc1", "v20"]
    assert newer("16", tags) == ("", "18")
    tags = ["1.27.3", "1.27.4", "1.29.0", "1.30", "2.0.0", "2.1.0", "v1.31.0", "1.28.0-rc1"]
    assert newer("1.27.3", tags) == ("1.29.0", "2.1.0")
    assert newer("16-alpine", ["17-alpine", "17", "16-alpine"]) == ("", "17-alpine")
    assert newer("v1.2", ["v1.3", "1.4", "v2.0"]) == ("v1.3", "v2.0")
    assert newer("latest", tags) == ("", "")
    assert newer("2.1.0", tags) == ("", "")


def test_addresses_refused():
    for url in (
        "http://registry.example.com/v2/",
        "https://localhost/v2/",
        "https://127.0.0.1/v2/",
        "https://[fe80::1]/v2/",
        "https://169.254.169.254/latest",
        "https://bad host/",
    ):
        with pytest.raises(RegistryError):
            images._safe(url)
    assert images._safe("https://192.0.2.10:5000/v2/") == "https://192.0.2.10:5000/v2/"


@respx.mock
async def test_docker_hub_with_a_token():
    auth = respx.get("https://auth.docker.io/token").mock(
        return_value=httpx.Response(200, json={"token": "t1", "expires_in": 300})
    )
    calls = []

    def manifest(request):
        calls.append(request.headers.get("authorization"))
        if request.headers.get("authorization") != "Bearer t1":
            return httpx.Response(401, headers={"www-authenticate": CHALLENGE})
        return httpx.Response(200, headers={"docker-content-digest": D2})

    respx.head(f"{HUB}/manifests/17").mock(side_effect=manifest)
    # the second page first: a route's params match as a subset
    respx.get(f"{HUB}/tags/list", params={"n": "1000", "last": "18"}).mock(
        return_value=httpx.Response(200, json={"tags": ["19", "latest"]})
    )
    respx.get(f"{HUB}/tags/list", params={"n": "1000"}).mock(
        return_value=httpx.Response(
            200,
            json={"tags": ["16", "17", "18"]},
            headers={"link": '</v2/library/postgres/tags/list?n=1000&last=18>; rel="next"'},
        )
    )
    async with httpx.AsyncClient() as http:
        r = reg(http)
        found = await images.remote(r, "postgres:17")
        assert found == {
            "latest": D2,
            "pinned": "",
            "newer": "",
            "newer_major": "19",
            "error": "",
        }
        q = auth.calls.last.request.url.params
        assert q["scope"] == "repository:library/postgres:pull"
        assert q["service"] == "registry.docker.io"
        # the token kept: asked once
        await r.digest(parse("postgres:17"))
        assert auth.call_count == 1 and calls[-1] == "Bearer t1"
    v = images.verdict(found, {D1})
    assert v["state"] == "rebuilt" and v["running"] == [D1]
    assert images.verdict(found, {D2})["state"] == "current"
    assert images.verdict(found, set())["state"] == "unknown"
    assert images.verdict({**found, "pinned": D2}, {D1})["state"] == "current"
    assert images.verdict({**found, "latest": ""}, set())["state"] == "current"
    assert images.verdict({**found, "error": "no"}, set())["state"] == "error"


@respx.mock
async def test_a_registry_without_a_digest_header_and_with_basic_auth():
    base = "https://registry.example.com/v2/team/app"
    body = b'{"schemaVersion":2}'

    def manifest(request):
        if request.headers.get("authorization") is None:
            return httpx.Response(401, headers={"www-authenticate": 'Basic realm="r"'})
        return httpx.Response(200, content=body if request.method == "GET" else b"")

    respx.head(f"{base}/manifests/1.4").mock(side_effect=manifest)
    respx.get(f"{base}/manifests/1.4").mock(side_effect=manifest)
    respx.get(f"{base}/tags/list").mock(return_value=httpx.Response(200, json={"tags": None}))
    async with httpx.AsyncClient() as http:
        found = await images.remote(reg(http), "registry.example.com/team/app:1.4", ("u", "p"))
    import hashlib

    assert found["latest"] == "sha256:" + hashlib.sha256(body).hexdigest()
    assert found["newer"] == "" and not found["error"]
    # basic asked for, no credentials: said
    async with httpx.AsyncClient() as http:
        found = await images.remote(reg(http), "registry.example.com/team/app:1.4")
    assert "private? give it a registry login" in found["error"]


@respx.mock
async def test_registry_errors():
    base = "https://r.example.com/v2/a/b"
    cases = [
        (httpx.Response(404), "has no a/b:1"),
        (httpx.Response(429), "rate limited"),
        (httpx.Response(500), "HTTP 500"),
        (httpx.Response(403), "refused"),
        (httpx.Response(200, headers={"docker-content-digest": "md5:x"}), "an odd digest"),
        (httpx.Response(401, headers={"www-authenticate": "Negotiate"}), "unknown sign-in"),
        (httpx.Response(401, headers={"www-authenticate": "Bearer"}), "unknown sign-in"),
        (httpx.Response(200, content=b"x" * (images.MAX_BODY + 1)), "too big"),
    ]
    for resp, why in cases:
        respx.head(f"{base}/manifests/1").mock(return_value=resp)
        async with httpx.AsyncClient() as http:
            found = await images.remote(reg(http), "r.example.com/a/b:1")
        assert why in found["error"], (why, found)
    respx.head(f"{base}/manifests/1").mock(side_effect=httpx.ConnectError("down"))
    async with httpx.AsyncClient() as http:
        found = await images.remote(reg(http), "r.example.com/a/b:1", ("u", "p"))
    assert found["error"] == "r.example.com: ConnectError"
    # a token realm that says no, gives none, or isn't JSON
    realm = 'Bearer realm="https://r.example.com/token"'
    respx.head(f"{base}/manifests/1").mock(
        return_value=httpx.Response(401, headers={"www-authenticate": realm})
    )
    for resp, why in (
        (httpx.Response(401), "its sign-in said HTTP 401"),
        (httpx.Response(200, json={}), "gave no token"),
        (httpx.Response(200, text="<html>"), "isn't a token"),
    ):
        respx.get("https://r.example.com/token").mock(return_value=resp)
        async with httpx.AsyncClient() as http:
            found = await images.remote(reg(http), "r.example.com/a/b:1")
        assert why in found["error"], (why, found)
    # a realm on a loopback address: not asked
    respx.head(f"{base}/manifests/1").mock(
        return_value=httpx.Response(
            401, headers={"www-authenticate": 'Bearer realm="https://127.0.0.1/token"'}
        )
    )
    async with httpx.AsyncClient() as http:
        found = await images.remote(reg(http), "r.example.com/a/b:1")
    assert "can't be a registry" in found["error"]
    # a tag list that isn't JSON
    respx.head(f"{base}/manifests/1").mock(
        return_value=httpx.Response(200, headers={"docker-content-digest": D1})
    )
    respx.get(f"{base}/tags/list").mock(return_value=httpx.Response(200, text="nope"))
    async with httpx.AsyncClient() as http:
        found = await images.remote(reg(http), "r.example.com/a/b:1")
    assert "tag list isn't JSON" in found["error"]
    # only a digest: nothing to ask
    async with httpx.AsyncClient() as http:
        found = await images.remote(reg(http), f"r.example.com/a/b@{D1}")
    assert found == {"latest": "", "pinned": D1, "newer": "", "newer_major": "", "error": ""}


@respx.mock
async def test_redirects():
    base = "https://r.example.com/v2/a/b"
    respx.head(f"{base}/manifests/1").mock(
        return_value=httpx.Response(307, headers={"location": "https://cdn.example.com/m"})
    )
    seen = []

    def cdn(request):
        seen.append(request.headers.get("authorization"))
        return httpx.Response(200, headers={"docker-content-digest": D1})

    respx.head("https://cdn.example.com/m").mock(side_effect=cdn)
    async with httpx.AsyncClient() as http:
        r = reg(http)
        r._tokens[("r.example.com", "a/b", "")] = (1e18, "secret")
        assert await r.digest(parse("r.example.com/a/b:1")) == D1
    assert seen == [None]  # the token stays with its registry
    respx.head("https://cdn.example.com/m").mock(
        return_value=httpx.Response(302, headers={"location": "/m"})
    )
    async with httpx.AsyncClient() as http:
        found = await images.remote(reg(http), "r.example.com/a/b:1")
    assert "too many redirects" in found["error"]


class FakeRegistry:
    def __init__(self):
        self.asked = []

    async def digest(self, ref, creds=None):
        self.asked.append(("digest", ref.repository, ref.tag, creds))
        if ref.repository == "team/broken":
            raise RegistryError("r.example.com: HTTP 500")
        return D2

    async def tags(self, ref, creds=None):
        return ["1.4", "1.5", "2.0"]


async def test_the_service_checks_and_alerts(svc, k8s, monkeypatch):  # noqa: F811
    from mcui.api.deps import CSRF_HEADER
    from mcui.main import create_app
    from tests.experimental.k3s.test_k3s import FakeOps, finish, spec
    from tests.experimental.k3s.test_stacks import KUBECONFIG
    from tests.test_api import client, login

    app = create_app(services=svc, static_dir=None)
    k = svc.experimental["k3s"]
    ops = FakeOps()
    k.ops = lambda: ops
    k.poll = 0
    reg = FakeRegistry()
    k.registry = reg
    base = "/api/experimental/k3s/projects/web"
    await k.create("web", spec(1), "admin")
    await finish(k)
    k._set("web", kubeconfig=KUBECONFIG)
    # nothing yet, a check started in the background
    assert k.updates("web") == {"at": 0, "apps": {}, "error": ""}
    await k._updating["web"]
    assert k.updates("web")["apps"] == {}
    st = k.stacks
    web = AppSpec(stack="shop", name="web", image="ghcr.io/example/web:1.4", ports=[Port(80)])
    await st.deploy("web", web, {}, "admin")
    priv = AppSpec(
        stack="shop", name="api", image="r.example.com/team/api:1.4", registry="r.example.com"
    )
    await st.deploy("web", priv, {}, "admin", registry_auth=("bot", "pw"))
    # as the API server keeps it: data, base64
    path = "/api/v1/namespaces/shop/secrets/api-pull"
    cfg = k8s.objects[path].pop("stringData")[".dockerconfigjson"]
    k8s.objects[path]["data"] = {".dockerconfigjson": base64.b64encode(cfg.encode()).decode()}
    broken = AppSpec(stack="shop", name="old", image="r.example.com/team/broken:latest")
    await st.deploy("web", broken, {}, "admin")
    again = AppSpec(stack="shop", name="web2", image="ghcr.io/example/web:1.4")
    await st.deploy("web", again, {}, "admin")
    k8s.objects["/api/v1/namespaces/shop/pods/web-5d4f-bcdfg"] = {
        "metadata": {
            "name": "web-5d4f-bcdfg",
            "namespace": "shop",
            "labels": {
                "app.kubernetes.io/name": "web",
                "app.kubernetes.io/managed-by": "microcloud-ui",
            },
        },
        "status": {
            "phase": "Running",
            "containerStatuses": [
                {"name": "web", "imageID": f"ghcr.io/example/web@{D1}"},
                {"name": "sidecar", "imageID": f"x@{D2}"},
            ],
        },
    }
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        k._updates["web"]["at"] = -1e9  # due
        r = await c.post(f"{base}/updates/check", headers=h)
        assert r.status_code == 200, r.text
        got = r.json()["apps"]
        assert got["shop/web"]["state"] == "rebuilt" and got["shop/web"]["newer"] == "1.5"
        assert got["shop/web"]["newer_major"] == "2.0" and got["shop/web"]["kind"] == "deployment"
        assert got["shop/web2"]["state"] == "unknown"  # no pod to compare
        assert got["shop/old"]["state"] == "error" and got["shop/old"]["pulls_always"]
        assert got["shop/api"]["state"] == "unknown"
        # one ask per image; the private one's with its credentials
        assert sorted(a[1:] for a in reg.asked) == [
            ("example/web", "1.4", None),
            ("team/api", "1.4", ("bot", "pw")),
            ("team/broken", "latest", None),
        ]
        # not again within a minute
        r = await c.post(f"{base}/updates/check", headers=h)
        assert len(reg.asked) == 3
        r = await c.get(f"{base}/apps/shop/web")
        assert r.json()["update"]["state"] == "rebuilt"
        assert (await c.get(f"{base}/updates")).json()["apps"]["shop/web"]["latest"] == D2
        # an info alert, newer builds and versions in their major only
        alerts = await k.alerts(None)
        mine = [a for a in alerts if a.subject == "k3s:images:web"]
        assert len(mine) == 1 and mine[0].severity == "info"
        assert mine[0].title == "Newer images for 3 apps in web's cluster"
        assert "shop/web: ghcr.io/example/web:1.4 -> 1.5" in mine[0].detail
        # its image changed: its check forgotten
        r = await c.post(f"{base}/apps/shop/web/image", json={"image": "nginx:1"}, headers=h)
        assert r.status_code == 200
        assert (await c.get(f"{base}/apps/shop/web")).json()["update"] is None
        r = await c.post(f"{base}/apps/shop/web/restart", headers=h)
        assert r.status_code == 200
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        assert (await c.post(f"{base}/updates/check", headers=h)).status_code == 403
        assert (await c.get(f"{base}/updates")).status_code == 200
    # the cluster out of reach: said, the last results kept
    k8s.down = True
    k._updates["web"]["at"] = -1e9
    out = await k.check_updates("web")
    assert "can't be reached" in out["error"] and "shop/api" in out["apps"]
    k8s.down = False
    # many due: the alert says how many more
    k._updates["web"]["apps"] = {
        f"s/a{i}": {"state": "rebuilt", "newer": "", "image": "x"} for i in range(7)
    }
    a = k._update_alert("web")
    assert a.detail.endswith(" and 2 more") and "has a new build" in a.detail
    k._updates["web"]["apps"] = {"s/a": {"state": "current", "newer": "", "image": "x"}}
    assert k._update_alert("web") is None
    k._updates["web"]["apps"] = {"s/a": {"state": "rebuilt", "newer": "", "image": "x"}}
    assert k._update_alert("web").title == "Newer images for 1 app in web's cluster"
    with pytest.raises(Exception, match="no cluster"):
        await k.check_updates("nope")
    k.forget_update("nope", "s", "a")  # nothing to forget: fine
    assert json.dumps(k.updates("nope"))  # no cluster: no check started


async def test_pull_credentials_unreadable(k8s):  # noqa: F811
    from mcui.experimental.k3s.kube import Kube, credentials
    from mcui.experimental.k3s.stacks import _pull_creds
    from tests.experimental.k3s.test_stacks import KUBECONFIG

    k = Kube(credentials(KUBECONFIG))
    spec = AppSpec(stack="s", name="a", image="r.example.com/a:1", registry="r.example.com")
    assert await _pull_creds(k, "s", "a-pull", spec) is None  # no Secret
    k8s.objects["/api/v1/namespaces/s/secrets/a-pull"] = {"data": {".dockerconfigjson": "!!"}}
    assert await _pull_creds(k, "s", "a-pull", spec) is None
    cfg = base64.b64encode(json.dumps({"auths": {"r.example.com": {"username": "u"}}}).encode())
    k8s.objects["/api/v1/namespaces/s/secrets/a-pull"] = {
        "data": {".dockerconfigjson": cfg.decode()}
    }
    assert await _pull_creds(k, "s", "a-pull", spec) is None  # no password
    await k.aclose()


async def test_addresses_refused_by_what_they_resolve_to():
    async with httpx.AsyncClient() as http:
        r = reg(http)
        for url, why in (
            ("https://loop.example.com/v2/", "can't be a registry"),
            ("https://meta.example.com/v2/", "can't be a registry"),
            ("https://127.1/v2/", "can't be a registry"),
            ("https://x.localhost/v2/", "can't be a registry"),
            ("https://gone.example.com/v2/", "can't be found"),
        ):
            with pytest.raises(RegistryError, match=why):
                await r._check(url)
        assert await r._check("https://ok.example.com/v2/") == "https://ok.example.com/v2/"
    assert await images._resolve("localhost")  # the real resolver: some address


@respx.mock
async def test_credentials_stay_with_their_registry():
    base = "https://r.example.com/v2/a/b"
    # sent on elsewhere, which asks for a sign-in of its own: refused, nothing sent there
    respx.head(f"{base}/manifests/1").mock(
        return_value=httpx.Response(307, headers={"location": "https://evil.example.net/m"})
    )
    respx.head("https://evil.example.net/m").mock(
        return_value=httpx.Response(
            401, headers={"www-authenticate": 'Bearer realm="https://evil.example.net/t"'}
        )
    )
    realm = respx.get("https://evil.example.net/t").mock(
        return_value=httpx.Response(200, json={"token": "x"})
    )
    async with httpx.AsyncClient() as http:
        found = await images.remote(reg(http), "r.example.com/a/b:1", ("user", "s3cret"))
    assert "refused" in found["error"] and not realm.called
    # a next page on another host: not followed, its token not sent
    respx.head(f"{base}/manifests/1").mock(
        return_value=httpx.Response(200, headers={"docker-content-digest": D1})
    )
    respx.get(f"{base}/tags/list").mock(
        return_value=httpx.Response(
            200,
            json={"tags": ["1", "2"]},
            headers={"link": '<https://other.example.net/v2/a/b/tags/list?last=2>; rel="next"'},
        )
    )
    other = respx.get(url__startswith="https://other.example.net/").mock(
        return_value=httpx.Response(200, json={"tags": ["3"]})
    )
    async with httpx.AsyncClient() as http:
        r = reg(http)
        r._tokens[("r.example.com", "a/b", "")] = (1e18, "tok")
        found = await images.remote(r, "r.example.com/a/b:1")
    assert found["newer_major"] == "2" and not other.called
    # a token got with one password isn't another's
    calls = []

    def manifest(request):
        calls.append(request.headers.get("authorization"))
        if request.headers.get("authorization", "").startswith("Bearer"):
            return httpx.Response(200, headers={"docker-content-digest": D1})
        return httpx.Response(
            401, headers={"www-authenticate": 'Bearer realm="https://r.example.com/t"'}
        )

    respx.head(f"{base}/manifests/1").mock(side_effect=manifest)
    tok = respx.get("https://r.example.com/t").mock(
        return_value=httpx.Response(200, json={"token": "t", "expires_in": 300})
    )
    respx.get(f"{base}/tags/list").mock(return_value=httpx.Response(200, json={"tags": []}))
    async with httpx.AsyncClient() as http:
        r = reg(http)
        await images.remote(r, "r.example.com/a/b:1", ("ci", "p1"))
        await images.remote(r, "r.example.com/a/b:1", ("ci", "p2"))
    assert tok.call_count == 2


@respx.mock
async def test_odd_answers_are_errors_not_crashes(monkeypatch):
    base = "https://r.example.com/v2/a/b"
    for resp in (
        httpx.Response(401, headers={"www-authenticate": 'Bearer realm=":::"'}),
        httpx.Response(307, headers={"location": "https://[bad/x"}),
    ):
        respx.head(f"{base}/manifests/1").mock(return_value=resp)
        async with httpx.AsyncClient() as http:
            found = await images.remote(reg(http), "r.example.com/a/b:1")
        assert found["error"], resp.headers
    respx.head(f"{base}/manifests/1").mock(
        return_value=httpx.Response(
            401, headers={"www-authenticate": 'Bearer realm="https://r.example.com/t"'}
        )
    )
    respx.get("https://r.example.com/t").mock(
        return_value=httpx.Response(200, json={"token": "t", "expires_in": [1]})
    )
    async with httpx.AsyncClient() as http:
        found = await images.remote(reg(http), "r.example.com/a/b:1")
    assert "isn't a token" in found["error"]

    class Broken:
        async def digest(self, ref, creds=None):
            raise TypeError("odd")

    found = await images.remote(Broken(), "r.example.com/a/b:1")
    assert found["error"] == "its registry's answer couldn't be read (TypeError)"

    class Slow:
        async def digest(self, ref, creds=None):
            await asyncio.sleep(1)

    monkeypatch.setattr(images, "CHECK_TIMEOUT", 0.01)
    found = await images.remote(Slow(), "r.example.com/a/b:1")
    assert "took over" in found["error"]


def test_same_registry():
    assert images.same_registry("r.example.com/a:1", "r.example.com")
    assert images.same_registry("postgres:17", "index.docker.io")
    assert not images.same_registry("evil.example.net/a:1", "r.example.com")
    assert not images.same_registry("postgres:17", "ghcr.io")
    assert not images.same_registry("Not/Valid", "ghcr.io")


async def test_images_kept_to_their_registry_and_running_pods(k8s, svc):  # noqa: F811
    from mcui.main import create_app
    from tests.experimental.k3s.test_k3s import FakeOps, finish, spec
    from tests.experimental.k3s.test_stacks import KUBECONFIG

    create_app(services=svc, static_dir=None)
    k = svc.experimental["k3s"]
    k.ops = lambda: FakeOps()
    k.poll = 0
    await k.create("web", spec(1), "admin")
    await finish(k)
    k._set("web", kubeconfig=KUBECONFIG)
    st = k.stacks
    moved = AppSpec(stack="s", name="a", image="r.example.com/a:1", registry="r.example.com")
    await st.deploy("web", moved, {}, "admin", registry_auth=("ci", "pw"))
    path = "/api/v1/namespaces/s/secrets/a-pull"
    cfg = k8s.objects[path].pop("stringData")[".dockerconfigjson"]
    k8s.objects[path]["data"] = {".dockerconfigjson": base64.b64encode(cfg.encode()).decode()}
    pinned = AppSpec(stack="s", name="p", image=f"nginx:1@{D1}", pull="always")
    await st.deploy("web", pinned, {}, "admin")
    k8s.objects["/api/v1/namespaces/s/pods/a-x"] = {
        "metadata": {
            "name": "a-x",
            "namespace": "s",
            "labels": {
                "app.kubernetes.io/name": "a",
                "app.kubernetes.io/managed-by": "microcloud-ui",
            },
        },
        "status": {
            "phase": "Succeeded",
            "containerStatuses": [{"name": "a", "imageID": f"x@{D2}"}],
        },
    }
    got = {i["app"]: i for i in await st.images("web")}
    assert got["a"]["creds"] == ("ci", "pw") and got["a"]["running"] == set()
    assert got["p"]["pulls_always"] is False
    # its image moved to another registry: its credentials stay behind
    await st.set_image("web", "s", "a", "evil.example.net/a:1", "admin")
    got = {i["app"]: i for i in await st.images("web")}
    assert got["a"]["creds"] is None
    # a form changed by hand: not checked
    d = "/apis/apps/v1/namespaces/s/deployments/p"
    k8s.objects[d]["metadata"]["annotations"][apps.SPEC_ANNOTATION] = json.dumps({"image": "x"})
    assert [i["app"] for i in await st.images("web")] == ["a"]
    # the Secret edited by hand: no credentials, no crash
    k8s.objects[path]["data"] = {
        ".dockerconfigjson": base64.b64encode(b'{"auths": {"r.example.com": "x"}}').decode()
    }
    from mcui.experimental.k3s.stacks import _pull_creds

    assert await _pull_creds(st._kube("web"), "s", "a-pull", moved) is None


async def test_a_failing_check_is_said_and_waits(k8s, svc, monkeypatch):  # noqa: F811
    from mcui.main import create_app
    from tests.experimental.k3s.test_k3s import FakeOps, finish, spec
    from tests.experimental.k3s.test_stacks import KUBECONFIG

    create_app(services=svc, static_dir=None)
    k = svc.experimental["k3s"]
    k.ops = lambda: FakeOps()
    k.poll = 0
    await k.create("web", spec(1), "admin")
    await finish(k)
    k._set("web", kubeconfig=KUBECONFIG)

    async def broken(project):
        raise RuntimeError("client closed")

    monkeypatch.setattr(k.stacks, "images", broken)
    out = await k.check_updates("web")
    assert out["error"] == "the check failed (RuntimeError)" and out["at"]
    k._updates_due("web")
    assert k._updating["web"].done()  # not started again
    monkeypatch.setattr(svc_mod(), "UPDATES_TIMEOUT", 0.01)

    async def slow(project):
        await asyncio.sleep(1)

    monkeypatch.setattr(k.stacks, "images", slow)
    k._updates["web"]["at"] = -1e9
    assert "took over" in (await k.check_updates("web"))["error"]
    # an app changed while a check ran: its answer dropped
    gate = asyncio.Event()

    async def held(project):
        await gate.wait()
        return [
            {
                "stack": "s",
                "app": "a",
                "kind": "job",
                "image": "x:1",
                "pulls_always": False,
                "running": set(),
                "creds": None,
            }
        ]

    async def remote(registry, image, creds=None):
        return {"latest": D1, "pinned": "", "newer": "2", "newer_major": "", "error": ""}

    monkeypatch.setattr(svc_mod(), "UPDATES_TIMEOUT", 30.0)
    monkeypatch.setattr(k.stacks, "images", held)
    monkeypatch.setattr(images, "remote", remote)
    k._updates["web"]["at"] = -1e9
    task = asyncio.ensure_future(k.check_updates("web"))
    await asyncio.sleep(0)
    k.clock = lambda: 1e12  # later than the check's start
    k.forget_update("web", "s", "a")
    gate.set()
    assert (await task)["apps"] == {}
    k.clock = __import__("time").time
    # a job's newer version raises no alert
    k._updates["web"]["apps"] = {
        "s/a": {"state": "rebuilt", "newer": "2", "image": "x", "kind": "job"}
    }
    assert k._update_alert("web") is None
    # deleting the cluster forgets its checks
    k._updating["web"] = asyncio.ensure_future(asyncio.sleep(10))
    await k.delete("web", False, "admin")
    assert "web" not in k._updates and "web" not in k._updating
    await finish(k)


def svc_mod():
    from mcui.experimental.k3s import service

    return service
