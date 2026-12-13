"""A shell in a pod (D112): the exec URL, the channel framing, the exit status in words,
the debug container's spec, and the relay between the browser and the cluster."""

import asyncio
import json
import ssl

import httpx
import pytest
from websockets.datastructures import Headers
from websockets.exceptions import InvalidStatus
from websockets.http11 import Response

from mcui.api.deps import CSRF_HEADER
from mcui.kubernetes import podshell as ps
from mcui.kubernetes.stacks import Problem
from mcui.main import create_app
from tests.kubernetes.test_k3s import FakeOps, finish, spec, svc  # noqa: F401
from tests.kubernetes.test_stacks import KUBECONFIG, k8s, stacks  # noqa: F401
from tests.test_api import client, login


def test_the_exec_url():
    url = ps.exec_url("https://192.0.2.10:6443", "shop", "web-1", "web", ps.SHELL)
    assert url.startswith("wss://192.0.2.10:6443/api/v1/namespaces/shop/pods/web-1/exec?")
    assert "container=web&stdin=true&stdout=true&stderr=true&tty=true" in url
    # each word its own command=, quoted: no way to add query parameters through it
    assert url.endswith(
        "&command=sh&command=-c&command=command%20-v%20bash%20%3E%2Fdev%2Fnull%202%3E%261"
        "%20%26%26%20exec%20bash%20%7C%7C%20exec%20sh"
    )
    assert "container=a%26tty%3Dfalse" in ps.exec_url("https://x", "n", "p", "a&tty=false", ["sh"])


def test_framing():
    assert ps.stdin(b"ls\n") == b"\x00ls\n"
    assert ps.resize(120, 40) == b"\x04" + json.dumps({"Width": 120, "Height": 40}).encode()
    resize = json.dumps({"command": "window-resize", "args": {"width": "100", "height": "30"}})
    assert ps.browser_resize(resize) == ps.resize(100, 30)
    for bad in (
        "not json",
        json.dumps({"command": "signal"}),
        json.dumps({"command": "window-resize", "args": {"width": "0", "height": "30"}}),
        json.dumps({"command": "window-resize", "args": {"width": "x"}}),
        json.dumps({"command": "window-resize", "args": {"width": 9999, "height": 30}}),
        json.dumps(["a list"]),
    ):
        assert ps.browser_resize(bad) is None


def test_the_end_in_words():
    assert ps.ended(b'{"status":"Success"}') == "[session ended]"
    code = {
        "status": "Failure",
        "reason": "NonZeroExitCode",
        "details": {"causes": [{"reason": "ExitCode", "message": "3"}]},
    }
    assert ps.ended(json.dumps(code).encode()) == "[session ended: exit code 3]"
    none = {
        "status": "Failure",
        "message": 'exec: "sh": executable file not found in $PATH: unknown',
    }
    assert "no shell in this container: open a debug container" in ps.ended(
        json.dumps(none).encode()
    )
    other = {"status": "Failure", "message": 'container not found ("web")'}
    assert ps.ended(json.dumps(other).encode()) == '[session ended: container not found ("web")]'
    assert ps.ended(b"garbage") == "[session ended]"


def test_the_debug_container():
    a, b = ps.debug_container(ps.DEFAULT_DEBUG_IMAGE, "web"), ps.debug_container("x", "web")
    assert a["name"].startswith("debug-") and a["name"] != b["name"]
    assert a["targetContainerName"] == "web" and a["stdin"] and a["tty"]
    assert "securityContext" not in a  # the pod's own rules apply
    good = [
        ps.DEFAULT_DEBUG_IMAGE,
        "busybox",
        "ubuntu:26.04",
        "registry.example.com:5000/tools/netshoot:v0.13",
        "nicolaka/netshoot@sha256:" + "a" * 64,
    ]
    assert all(ps.IMAGE.match(i) for i in good)
    for bad in ("busybox; rm -rf /", "Busybox", "a b", "", "x:" + "t" * 200, "../etc"):
        assert not ps.IMAGE.match(bad), bad


class Browser:
    """The FastAPI side: what the browser sends, and what it gets."""

    def __init__(self, sends):
        self.sends = list(sends)
        self.got: list[bytes] = []
        self.closed = False

    async def receive(self):
        if self.sends:
            return self.sends.pop(0)
        await asyncio.sleep(10)
        return {"type": "websocket.disconnect"}

    async def send_bytes(self, data):
        self.got.append(data)

    async def close(self):
        self.closed = True


class Cluster:
    """The cluster's exec websocket: answers once it's had the browser's input."""

    def __init__(self, frames, wait_for=0):
        self.frames = frames
        self.sent: list[bytes] = []
        self.wait_for = wait_for
        self.closed = False
        self.ready = asyncio.Event()
        if wait_for == 0:
            self.ready.set()

    async def send(self, data):
        self.sent.append(data)
        if len(self.sent) >= self.wait_for:
            self.ready.set()

    def __aiter__(self):
        return self._iter()

    async def _iter(self):
        await self.ready.wait()
        for f in self.frames:
            yield f

    async def close(self):
        self.closed = True


async def test_the_relay_both_ways():
    browser = Browser(
        [
            {
                "type": "websocket.receive",
                "text": json.dumps(
                    {"command": "window-resize", "args": {"width": 80, "height": 24}}
                ),
            },
            {"type": "websocket.receive", "text": "ignored"},
            {"type": "websocket.receive", "bytes": b"exit 3\n"},
        ]
    )
    status = json.dumps(
        {"status": "Failure", "details": {"causes": [{"reason": "ExitCode", "message": "3"}]}}
    ).encode()
    cluster = Cluster(
        [b"\x01$ ", b"\x02warn", "text frame", b"", b"\x03" + status, b"\x01after"], 2
    )
    await ps.relay(browser, cluster)
    assert cluster.sent == [ps.resize(80, 24), b"\x00exit 3\n"]
    assert browser.got[:2] == [b"$ ", b"warn"]
    assert b"exit code 3" in browser.got[2] and len(browser.got) == 3  # nothing after the end
    assert cluster.closed and browser.closed


async def test_the_browser_leaving_ends_it():
    browser = Browser([{"type": "websocket.disconnect"}])
    cluster = Cluster([b"\x01never"], wait_for=1)
    await ps.relay(browser, cluster)
    assert cluster.closed and browser.got == []


async def test_a_debug_shell_is_ended_when_the_browser_goes():
    """Closing the attach leaves a TTY shell running (live): Ctrl-C, Ctrl-D end it."""
    cluster = Cluster([b"\x01never"], wait_for=99)
    await ps.relay(Browser([{"type": "websocket.disconnect"}]), cluster, leave=ps.LEAVE)
    assert cluster.sent == [b"\x00\x03\x04"] and cluster.closed
    # the shell ended first: nothing to send
    cluster = Cluster([b"\x03" + b'{"status":"Success"}'])
    await ps.relay(Browser([]), cluster, leave=ps.LEAVE)
    assert cluster.sent == []


async def test_the_relay_says_when_the_cluster_just_closes():
    browser = Browser([])
    cluster = Cluster([b"\x01bye"])
    await ps.relay(browser, cluster)
    assert browser.got[0] == b"bye" and b"[session ended]" in browser.got[1]


def test_the_attach_url():
    url = ps.attach_url("https://192.0.2.10:6443", "shop", "web-1", "debug-abc123")
    assert url == (
        "wss://192.0.2.10:6443/api/v1/namespaces/shop/pods/web-1/attach"
        "?container=debug-abc123&stdin=true&stdout=true&tty=true"
    )
    assert ps.debug_container("busybox", "web")["command"] == ps.SHELL


# --- where the shell goes: the app's pod, its container, a debug container ---------

POD = "/api/v1/namespaces/shop/pods/web-1"
DEPLOY = "/apis/apps/v1/namespaces/shop/deployments/web"


def _cluster(fake, phase="Running", stack="shop"):
    fake.objects[f"/api/v1/namespaces/{stack}"] = {
        "metadata": {
            "name": stack,
            "labels": {
                "app.kubernetes.io/managed-by": "microcloud-ui",
                "pod-security.kubernetes.io/enforce": "baseline",
            },
        }
    }
    fake.objects[DEPLOY] = {
        "kind": "Deployment",
        "metadata": {"name": "web", "namespace": "shop", "labels": {}},
        "spec": {"selector": {"matchLabels": {"app.kubernetes.io/name": "web"}}},
    }
    fake.objects[POD] = {
        "metadata": {"name": "web-1", "labels": {"app.kubernetes.io/name": "web"}},
        "spec": {"containers": [{"name": "web"}, {"name": "side"}]},
        "status": {"phase": phase},
    }


class Debugging:
    """The ephemeralcontainers subresource: the PATCH kept, then the states it goes
    through, one per look at the pod."""

    def __init__(self, fake, states):
        self.k8s, self.states, self.patches = fake, list(states), []
        self.inner = fake.__call__

    def __call__(self, request):
        if request.url.path == POD + "/ephemeralcontainers":
            body = json.loads(request.content)
            self.patches.append((request.headers["content-type"], body))
            self.name = body["spec"]["ephemeralContainers"][0]["name"]
            return httpx.Response(200, json=self.k8s.objects[POD])
        if request.method == "GET" and request.url.path == POD and self.patches:
            state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
            pod = {**self.k8s.objects[POD]}
            pod["status"] = {
                "phase": "Running",
                "ephemeralContainerStatuses": [{"name": self.name, "state": state}],
            }
            return httpx.Response(200, json=pod)
        return self.inner(request)


@pytest.fixture
def debugging(k8s, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ps, "DEBUG_POLL", 0)
    _cluster(k8s)

    def with_states(*states):
        d = Debugging(k8s, states)
        # the k8s route calls the fake: give it the subresource first
        k8s.__class__ = type("WithDebug", (k8s.__class__,), {"__call__": lambda s, r: d(r)})
        return d

    return with_states


async def test_a_shell_in_its_container(k8s, stacks):  # noqa: F811
    _cluster(k8s)
    assert await stacks.shell("lab", "shop", "web", "web-1", "", "", "ann") == {
        "container": "web",
        "mode": "exec",
    }
    assert (await stacks.shell("lab", "shop", "web", "web-1", "side", "", "ann"))[
        "container"
    ] == "side"
    a, kw = stacks.audits[-1]
    assert a == ("ann", "k3s.app.shell", "lab")
    assert kw["detail"] == {"stack": "shop", "app": "web", "pod": "web-1", "container": "side"}
    with pytest.raises(Problem, match="no container 'nope'") as e:
        await stacks.shell("lab", "shop", "web", "web-1", "nope", "", "ann")
    assert e.value.status == 404
    with pytest.raises(Problem, match="isn't an image name") as e:
        await stacks.shell("lab", "shop", "web", "web-1", "", "busybox; rm -rf /", "ann")
    assert e.value.status == 400
    with pytest.raises(Problem, match="kube-system isn't one of microcloud-ui's stacks"):
        await stacks.shell("lab", "kube-system", "web", "web-1", "", "", "ann")
    k8s.objects[POD]["metadata"]["labels"] = {"app.kubernetes.io/name": "db"}
    with pytest.raises(Problem, match="isn't one of web's pods") as e:
        await stacks.shell("lab", "shop", "web", "web-1", "", "", "ann")
    assert e.value.status == 404
    _cluster(k8s, phase="Pending")
    with pytest.raises(Problem, match="isn't running") as e:
        await stacks.shell("lab", "shop", "web", "web-1", "", "", "ann")
    assert e.value.status == 409
    assert len(stacks.audits) == 2  # only what was opened


async def test_a_debug_container(debugging, stacks):  # noqa: F811
    d = debugging({"waiting": {"reason": "ContainerCreating"}}, {"running": {}})
    got = await stacks.shell("lab", "shop", "web", "web-1", "web", ps.DEFAULT_DEBUG_IMAGE, "ann")
    assert got["mode"] == "attach" and got["container"].startswith("debug-")
    ctype, body = d.patches[0]
    assert ctype == "application/strategic-merge-patch+json"
    spec = body["spec"]["ephemeralContainers"][0]
    assert spec["targetContainerName"] == "web" and spec["image"] == ps.DEFAULT_DEBUG_IMAGE
    _, kw = stacks.audits[-1]
    assert kw["detail"] == {
        "stack": "shop",
        "app": "web",
        "pod": "web-1",
        "container": "web",
        "debug_container": got["container"],
        "image": ps.DEFAULT_DEBUG_IMAGE,
    }


@pytest.mark.parametrize(
    "state,says,status",
    [
        ({"waiting": {"reason": "ErrImagePull", "message": "not found"}}, "ErrImagePull", 409),
        ({"terminated": {"reason": "Error"}}, "stopped at once: Error", 409),
        ({"waiting": {"reason": "ContainerCreating"}}, "didn't start within", 504),
        ({}, "didn't start within", 504),  # not in the statuses yet
    ],
)
async def test_debug_wont_start(debugging, stacks, monkeypatch, state, says, status):  # noqa: F811
    monkeypatch.setattr(ps, "DEBUG_WAIT", 0)
    debugging(state)
    with pytest.raises(Problem, match=says) as e:
        await stacks.shell("lab", "shop", "web", "web-1", "", "busybox", "ann")
    assert e.value.status == status
    # it's in the pod now: recorded, as failed (review)
    ((a, kw),) = stacks.audits
    assert a == ("ann", "k3s.app.shell", "lab") and kw["ok"] is False
    assert kw["detail"]["image"] == "busybox" and says.split(":")[0] in kw["detail"]["error"]


async def test_connecting(stacks, monkeypatch):  # noqa: F811
    seen = []

    async def connect(url, **kw):
        seen.append((url, kw))
        return "upstream"

    monkeypatch.setattr("mcui.kubernetes.stacks.ws_connect", connect)
    assert await stacks.shell_connect("lab", "shop", "web-1", "web", "exec") == "upstream"
    assert await stacks.shell_connect("lab", "shop", "web-1", "debug-1", "attach") == "upstream"
    assert "/pods/web-1/exec?container=web&" in seen[0][0]
    assert "/pods/web-1/attach?container=debug-1&" in seen[1][0]
    assert seen[0][1]["subprotocols"] == [ps.PROTOCOL]
    assert isinstance(seen[0][1]["ssl"], ssl.SSLContext)

    async def refused(url, **kw):
        raise InvalidStatus(Response(403, "Forbidden", Headers()))

    monkeypatch.setattr("mcui.kubernetes.stacks.ws_connect", refused)
    with pytest.raises(Problem, match="refused the shell: HTTP 403"):
        await stacks.shell_connect("lab", "shop", "web-1", "web", "exec")

    async def unreachable(url, **kw):
        raise OSError("No route to host")

    monkeypatch.setattr("mcui.kubernetes.stacks.ws_connect", unreachable)
    with pytest.raises(Problem, match="can't be reached for a shell") as e:
        await stacks.shell_connect("lab", "shop", "web-1", "web", "exec")
    assert e.value.status == 502


async def test_the_shell_route(svc, k8s, monkeypatch):  # noqa: F811
    """Operators and up start one: a stream the terminal attaches to, as an instance's."""
    app = create_app(services=svc, static_dir=None)
    ops = FakeOps()
    k = svc.kubernetes
    k.ops = lambda: ops
    k.poll = 0
    await k.create("web", spec(1), "admin")
    await finish(k)
    k._set("web", kubeconfig=KUBECONFIG)
    _cluster(k8s)
    base = "/api/kubernetes/projects/web/apps/shop/web/pods/web-1/shell"
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        assert (await c.post(base, json={}, headers=h)).status_code == 403
        # logs: a viewer's only in microcloud-ui's stacks, as their kubeconfig (owner)
        logs = "/api/kubernetes/projects/web/apps/shop/web/pods/web-1/logs"
        assert (await c.get(logs)).status_code == 200
        k8s.objects["/api/v1/namespaces/shop"]["metadata"]["labels"] = {}
        r = await c.get(logs)
        assert r.status_code == 404 and "for cluster admins" in r.text
        r = await c.get(logs + "/follow")
        assert r.status_code == 404
    async with client(app) as c:
        await login(c, "admin", "adminpw")
        assert (await c.get(logs)).status_code == 200  # cluster admins: anywhere
        _cluster(k8s)
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        r = await c.post(base, json={"container": "side", "cols": 120, "rows": 40}, headers=h)
        assert r.status_code == 200, r.text
        got = r.json()
        assert got["kind"] == "pod-shell" and got["container"] == "side"
        s = svc.streams.get(got["id"])
        assert s.owner == "admin" and s.project == "web" and s.instance == "shop/web-1"
        assert s.target == {
            "stack": "shop",
            "pod": "web-1",
            "container": "side",
            "mode": "exec",
            "cols": 120,
            "rows": 40,
        }
        r = await c.post(base, json={"container": "Bad!"}, headers=h)
        assert r.status_code == 422
        r = await c.post(base, json={"container": "nope"}, headers=h)
        assert r.status_code == 404 and "no container" in r.text
        # a debug container: the default image unless one is given
        seen = []

        async def shell(*a):
            seen.append(a)
            return {"container": "debug-1", "mode": "attach"}

        monkeypatch.setattr(k.stacks, "shell", shell)
        r = await c.post(base, json={"debug": True}, headers=h)
        assert svc.streams.get(r.json()["id"]).target["mode"] == "attach"
        await c.post(base, json={"debug": True, "debug_image": " alpine:3 "}, headers=h)
        await c.post(base, json={"debug_image": "ignored"}, headers=h)
        assert [a[5] for a in seen] == [ps.DEFAULT_DEBUG_IMAGE, "alpine:3", ""]


async def test_only_in_its_own_stacks(k8s, stacks):  # noqa: F811
    """Never cert-manager's, nor a namespace made with kubectl: their pods' tokens are
    wider than an app's (review)."""
    for ns, labels in (
        ("cert-manager", {"app.kubernetes.io/managed-by": "microcloud-ui"}),
        ("theirs", {}),
        ("half", {"app.kubernetes.io/managed-by": "microcloud-ui"}),  # no baseline
    ):
        k8s.objects[f"/api/v1/namespaces/{ns}"] = {"metadata": {"name": ns, "labels": labels}}
        k8s.objects[f"/apis/apps/v1/namespaces/{ns}/deployments/web"] = {
            "kind": "Deployment",
            "metadata": {"name": "web", "namespace": ns},
            "spec": {"selector": {"matchLabels": {"app": "web"}}},
        }
        k8s.objects[f"/api/v1/namespaces/{ns}/pods/web-1"] = {
            "metadata": {"name": "web-1", "labels": {"app": "web"}},
            "spec": {"containers": [{"name": "web"}]},
            "status": {"phase": "Running"},
        }
        for image in ("", "busybox"):
            with pytest.raises(Problem, match="isn't one of microcloud-ui's stacks") as e:
                await stacks.shell("lab", ns, "web", "web-1", "", image, "ann")
            assert e.value.status == 404
    assert not [c for c in k8s.calls if c[0] == "PATCH"] and stacks.audits == []


async def test_debug_containers_stop_with_their_session_and_are_capped(k8s, stacks):  # noqa: F811
    spec = ps.debug_container("busybox", "web")
    assert spec["stdinOnce"] is True  # a closed tab ends its shell too (review)
    assert ps.DEBUG_WAIT < 90  # under a proxy's usual read timeout (review)
    _cluster(k8s)
    # still pulling counts too: a burst of slow starts can't pass the cap (review)
    k8s.objects[POD]["status"]["ephemeralContainerStatuses"] = [
        {"name": "debug-0", "state": {"running": {}}},
        {"name": "debug-1", "state": {"waiting": {"reason": "ContainerCreating"}}},
        {"name": "debug-2", "state": {}},
        {"name": "debug-old", "state": {"terminated": {}}},
    ]
    with pytest.raises(Problem, match="3 debug containers running already") as e:
        await stacks.shell("lab", "shop", "web", "web-1", "", "busybox", "ann")
    assert e.value.status == 409
    assert not [c for c in k8s.calls if c[0] == "PATCH"]
    # a plain shell is still fine
    assert (await stacks.shell("lab", "shop", "web", "web-1", "", "", "ann"))["mode"] == "exec"


async def test_logs_follow_the_kubeconfig_rule(k8s, stacks):  # noqa: F811
    """Viewers read logs only in microcloud-ui's stacks, as their kubeconfig; cluster
    admins anywhere but Kubernetes' own namespaces (owner, 2026-12-13)."""
    _cluster(k8s)  # shop: microcloud-ui's
    k8s.objects["/api/v1/namespaces/cert-manager"] = {"metadata": {"name": "cert-manager"}}
    k8s.objects["/apis/apps/v1/namespaces/cert-manager/deployments/cm"] = {
        "kind": "Deployment",
        "metadata": {"name": "cm", "namespace": "cert-manager"},
        "spec": {"selector": {"matchLabels": {"app": "cm"}}},
    }
    k8s.objects["/api/v1/namespaces/cert-manager/pods/cm-1"] = {
        "metadata": {"name": "cm-1", "labels": {"app": "cm"}},
        "spec": {"containers": [{"name": "cm"}]},
    }
    for everywhere in (False, True):
        log = await stacks.logs("lab", "shop", "web", "web-1", everywhere=everywhere)
        assert "listening" in log
        await stacks.check_follow("lab", "shop", "web", "web-1", everywhere=everywhere)
    assert "listening" in await stacks.logs("lab", "cert-manager", "cm", "cm-1", everywhere=True)
    for call in (
        stacks.logs("lab", "cert-manager", "cm", "cm-1", everywhere=False),
        stacks.check_follow("lab", "cert-manager", "cm", "cm-1", everywhere=False),
    ):
        with pytest.raises(Problem, match="its logs are for cluster admins") as e:
            await call
        assert e.value.status == 404


async def test_a_debug_container_whose_pod_goes_is_still_audited(debugging, stacks):  # noqa: F811
    """The PATCH went through, then the pod went (or the API): recorded, as failed."""
    d = debugging({"waiting": {"reason": "ContainerCreating"}})
    inner = d.__call__

    def gone(request):
        if request.method == "GET" and request.url.path == POD and d.patches:
            return httpx.Response(404, json={"message": 'pods "web-1" not found'})
        return inner(request)

    d.__call__ = gone  # type: ignore[method-assign]
    d.k8s.__class__ = type("Gone", (d.k8s.__class__,), {"__call__": lambda s, r: gone(r)})
    with pytest.raises(Problem, match="not found"):
        await stacks.shell("lab", "shop", "web", "web-1", "", "busybox", "ann")
    ((a, kw),) = stacks.audits
    assert kw["ok"] is False and kw["detail"]["debug_container"].startswith("debug-")
