import json

import httpx
import pytest
import respx
from starlette.websockets import WebSocketDisconnect

from mcui.config import Settings
from mcui.lxd.client import LXDError
from mcui.main import create_app
from mcui.services import build_services
from mcui.streams import STREAM_TTL, Stream, StreamRegistry
from tests.conftest import EP1, fast_store, fixture_json, lxd_err, lxd_ok
from tests.test_api import CSRF_HEADER, client, login, lxd_pair
from tests.test_api_ops import ORIGIN, FakeUpstream, ws_client

FDS = {"0": "data-secret", "control": "ctl-secret"}


def op_resp(location="m2", fds=FDS):
    return httpx.Response(
        202,
        json={
            "type": "async",
            "metadata": {
                "id": "op1",
                "status": "Running",
                "location": location,
                "metadata": {"fds": fds},
            },
        },
    )


@pytest.fixture
def services(tmp_path):
    store = fast_store()
    store.add_user("admin", "adminpw", "admin")
    store.add_user("other", "otherpw", "admin")
    store.add_user("viewer", "viewerpw", "viewer")
    settings = Settings(server={"data_dir": str(tmp_path), "secure_cookies": False})
    return build_services(settings, store=store, clients=lxd_pair())


@pytest.fixture
def app(services):
    return create_app(services=services, static_dir=None)


def mock_members():
    respx.get(f"{EP1}/1.0").mock(return_value=lxd_ok(fixture_json("server_clustered.json")))
    respx.get(f"{EP1}/1.0/cluster/members", params={"recursion": "1"}).mock(
        return_value=lxd_ok(fixture_json("cluster_members.json"))
    )


def test_registry_expiry(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("mcui.streams.time.monotonic", lambda: now[0])
    reg = StreamRegistry()
    old = Stream("a", "exec", "u", "p", "i", "op", None, {"data": "x"}, created=1000.0)
    reg.add(old)
    assert reg.get("a") is old and reg.get("nope") is None
    now[0] += STREAM_TTL
    assert reg.get("a") is None
    reg.add(old)  # re-added with its old creation time: pruned on the next add
    reg.add(Stream("b", "exec", "u", "p", "i", "op", None, {"data": "x"}, created=now[0]))
    assert reg.get("b") is not None and "a" not in reg._streams


@respx.mock
async def test_start_exec_and_console(app, services):
    mock_members()
    ex = respx.post(f"{EP1}/1.0/instances/c1/exec").mock(return_value=op_resp())
    con = respx.post(f"{EP1}/1.0/instances/c1/console").mock(return_value=op_resp(location="none"))
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        r = (
            await c.post("/api/instances/p/c1/exec", json={"cols": 120, "rows": 40}, headers=h)
        ).json()
        assert r["kind"] == "exec" and r["operation"] == "op1"
        body = json.loads(ex.calls.last.request.content)
        assert (
            body["interactive"]
            and body["wait-for-websocket"]
            and (body["width"], body["height"]) == (120, 40)
        )
        assert body["command"][0] == "sh" and body["environment"]["TERM"] == "xterm-256color"
        assert dict(ex.calls.last.request.url.params) == {"project": "p"}
        stream = services.streams.get(r["id"])
        assert stream.base == "https://192.0.2.2:8443"  # the member running the operation
        assert stream.secrets == {"data": "data-secret", "control": "ctl-secret"}
        assert stream.owner == "admin"

        await c.post("/api/instances/p/c1/exec", json={"command": ["bash"]}, headers=h)
        assert json.loads(ex.calls.last.request.content)["command"] == ["bash"]

        r = (await c.post("/api/instances/p/c1/console", json={"type": "vga"}, headers=h)).json()
        assert r["kind"] == "vga" and json.loads(con.calls.last.request.content) == {
            "type": "vga",
            "width": 80,
            "height": 24,
        }
        assert services.streams.get(r["id"]).base is None
        r = (await c.post("/api/instances/p/c1/console", json={}, headers=h)).json()
        assert r["kind"] == "console"
    actions = [e["action"] for e in services.store.audit_entries()]
    assert actions[:4] == ["instance.console", "instance.console", "instance.exec", "instance.exec"]


@respx.mock
async def test_start_errors_and_permissions(app, services):
    mock_members()
    respx.post(f"{EP1}/1.0/instances/c1/exec").mock(return_value=op_resp(location="m9", fds={}))
    respx.post(f"{EP1}/1.0/instances/c2/exec").mock(
        return_value=lxd_err("Instance is not running", 400)
    )
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        assert (await c.post("/api/instances/p/c1/exec", json={}, headers=h)).status_code == 403
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        r = await c.post("/api/instances/p/c1/exec", json={}, headers=h)
        assert r.status_code == 502 and "did not return a websocket" in r.json()["detail"]
        r = await c.post("/api/instances/p/c2/exec", json={}, headers=h)
        assert r.status_code == 502 and "not running" in r.json()["detail"]
        assert (
            await c.post("/api/instances/p/c1/exec", json={"cols": 5}, headers=h)
        ).status_code == 422


@respx.mock
async def test_member_url_unknown_location(services):
    from mcui.api.streams import member_url

    mock_members()
    assert await member_url(services.lxd, "m1") == "https://192.0.2.1:8443"
    assert await member_url(services.lxd, "gone") is None
    assert await member_url(services.lxd, None) is None


@respx.mock
async def test_console_log(app, services):
    get = respx.get(f"{EP1}/1.0/instances/c1/console").mock(
        return_value=httpx.Response(200, text="boot\n")
    )
    respx.get(f"{EP1}/1.0/instances/c2/console").mock(
        return_value=lxd_err("Instance not found", 404)
    )
    respx.get(f"{EP1}/1.0/instances/c3/console").mock(return_value=httpx.Response(500, text="oops"))
    respx.delete(f"{EP1}/1.0/instances/c1/console").mock(return_value=lxd_ok(None))
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        r = await c.get("/api/instances/p/c1/console-log")
        assert r.text == "boot\n" and dict(get.calls.last.request.url.params) == {"project": "p"}
        r = await c.get("/api/instances/p/c2/console-log")
        assert r.status_code == 404 and r.text == "LXD: Instance not found"
        r = await c.get("/api/instances/p/c3/console-log")
        assert r.status_code == 502 and r.text == "LXD: HTTP 500"
        assert (await c.delete("/api/instances/p/c1/console-log", headers=h)).status_code == 200
    assert services.store.audit_entries(limit=1)[0]["action"] == "instance.console-log.clear"


# --- attaching ----------------------------------------------------------------------


class Upstreams:
    """Records every LXD websocket the backend opens, by secret."""

    def __init__(self, data_messages=("hello", b"\x1b[0m")):
        self.opened: list[tuple[str, dict, str | None]] = []
        self.by_secret: dict[str, list[FakeUpstream]] = {}
        self.data_messages = data_messages
        self.fail: str | None = None

    async def __call__(self, path, params=None, *, base=None):
        key = params["secret"]
        if self.fail == key:
            raise LXDError("websocket refused: HTTP 403", 403)
        self.opened.append((path, params, base))
        up = FakeUpstream(list(self.data_messages) if key == "data-secret" else [])  # noqa: S105
        self.by_secret.setdefault(key, []).append(up)
        return up


def add_stream(services, owner="admin", secrets=None):
    s = Stream(
        "s1",
        "exec",
        owner,
        "p",
        "c1",
        "op1",
        "https://192.0.2.2:8443",
        secrets or {"data": "data-secret", "control": "ctl-secret"},
    )
    services.streams.add(s)
    return s


def ws_session(app, services, user, stream):
    """A browser signed in as ``user``, owning ``stream`` (D88: streams belong to the
    login session that started them)."""
    from mcui.api.deps import COOKIE
    from mcui.streams import session_key

    tc = ws_client(app, user)
    stream.session = session_key(tc.cookies[COOKIE])
    return tc


def test_attach_relays_data_and_control(app, services, monkeypatch):
    ups = Upstreams()
    monkeypatch.setattr(services.lxd, "websocket", ups)
    stream = add_stream(services)
    with ws_session(app, services, "admin", stream).websocket_connect(
        "/api/streams/s1", headers=ORIGIN
    ) as ws:
        assert ws.receive_text() == "hello"
        assert ws.receive_bytes() == b"\x1b[0m"  # terminal output is binary
        ws.send_bytes(b"ls\n")
        ws.send_text('{"command":"window-resize"}')
        assert stream.attached == 1 and stream.control is not None
    assert [(p, prm["secret"], b) for p, prm, b in ups.opened] == [
        ("/1.0/operations/op1/websocket", "ctl-secret", "https://192.0.2.2:8443"),
        ("/1.0/operations/op1/websocket", "data-secret", "https://192.0.2.2:8443"),
    ]
    assert ups.by_secret["data-secret"][0].sent == [b"ls\n"]
    assert ups.by_secret["ctl-secret"][0].sent == ['{"command":"window-resize"}']
    assert stream.attached == 0 and stream.control is None
    assert ups.by_secret["ctl-secret"][0].closed


def test_a_terminal_ends_when_lxd_says_its_stream_ended(app, services, monkeypatch):
    """After `exit`, LXD sends an empty text frame and waits for the client to close:
    the session ends there, and the browser sees it close (live, LXD 6.10)."""
    ups = Upstreams(data_messages=(b"exit\r\n", "", b"never sent"))
    monkeypatch.setattr(services.lxd, "websocket", ups)
    stream = add_stream(services)
    with ws_session(app, services, "admin", stream).websocket_connect(
        "/api/streams/s1", headers=ORIGIN
    ) as ws:
        assert ws.receive_bytes() == b"exit\r\n"
        with pytest.raises(WebSocketDisconnect):
            ws.receive_bytes()
    assert ups.by_secret["data-secret"][0].closed
    assert stream.attached == 0 and stream.control is None
    assert ups.by_secret["ctl-secret"][0].closed


def test_one_vga_channel_ending_keeps_the_others(app, services, monkeypatch):
    """SPICE: each connection is its own channel; one ending (LXD's empty frame) ends
    only its relay, the shared control stays until the last goes (review)."""
    ups = Upstreams(data_messages=())
    monkeypatch.setattr(services.lxd, "websocket", ups)
    stream = add_stream(services)
    tc = ws_session(app, services, "admin", stream)
    with tc.websocket_connect("/api/streams/s1", headers=ORIGIN, subprotocols=["binary"]):
        ups.data_messages = (b"\x01", "")
        with (
            tc.websocket_connect("/api/streams/s1", headers=ORIGIN, subprotocols=["binary"]) as b,
        ):
            assert b.receive_bytes() == b"\x01"
            with pytest.raises(WebSocketDisconnect):
                b.receive_bytes()
        assert stream.attached == 1 and stream.control is not None
        assert not ups.by_secret["ctl-secret"][0].closed
    assert stream.attached == 0 and ups.by_secret["ctl-secret"][0].closed


def test_vga_connections_share_one_control(app, services, monkeypatch):
    ups = Upstreams()
    monkeypatch.setattr(services.lxd, "websocket", ups)
    stream = add_stream(services)
    tc = ws_session(app, services, "admin", stream)
    with tc.websocket_connect("/api/streams/s1", headers=ORIGIN, subprotocols=["binary"]) as a:
        assert a.accepted_subprotocol == "binary"
        a.receive_text()
        with tc.websocket_connect("/api/streams/s1", headers=ORIGIN, subprotocols=["binary"]) as b:
            b.receive_text()
            assert stream.attached == 2
        assert stream.attached == 1 and stream.control is not None
    assert stream.attached == 0
    assert len(ups.by_secret["ctl-secret"]) == 1 and len(ups.by_secret["data-secret"]) == 2


def test_attach_without_control_secret(app, services, monkeypatch):
    ups = Upstreams()
    monkeypatch.setattr(services.lxd, "websocket", ups)
    stream = add_stream(services, secrets={"data": "data-secret"})
    with ws_session(app, services, "admin", stream).websocket_connect(
        "/api/streams/s1", headers=ORIGIN
    ) as ws:
        assert ws.receive_text() == "hello"
        ws.send_text("dropped: no control channel")
    assert list(ups.by_secret) == ["data-secret"]


# someone else's stream is refused whatever their role: only its owner, who needed the
# operate right to start it, may attach (D81)
@pytest.mark.parametrize(
    "who,reason", [("other", "no such session"), ("viewer", "no such session")]
)
def test_attach_refused(app, services, who, reason):
    add_stream(services, owner="admin")
    with (
        ws_client(app, who).websocket_connect("/api/streams/s1", headers=ORIGIN) as ws,
        pytest.raises(WebSocketDisconnect) as e,
    ):
        ws.receive_text()
    assert e.value.code == 4403 and e.value.reason == reason


@pytest.mark.parametrize("fail", ["ctl-secret", "data-secret"])
def test_attach_upstream_failure_releases(app, services, monkeypatch, fail):
    ups = Upstreams()
    ups.fail = fail
    monkeypatch.setattr(services.lxd, "websocket", ups)
    stream = add_stream(services)
    with (
        ws_session(app, services, "admin", stream).websocket_connect(
            "/api/streams/s1", headers=ORIGIN
        ) as ws,
        pytest.raises(WebSocketDisconnect) as e,
    ):
        ws.receive_text()
    assert e.value.code == 4502 and "refused" in e.value.reason
    assert stream.attached == 0 and stream.control is None


def test_attach_unknown_stream(app):
    with (
        ws_client(app, "admin").websocket_connect("/api/streams/nope", headers=ORIGIN) as ws,
        pytest.raises(WebSocketDisconnect) as e,
    ):
        ws.receive_text()
    assert e.value.code == 4403


async def test_release_tolerates_close_errors():
    class Bad:
        async def close(self):
            raise OSError("gone")

    async def connect(secret):
        return Bad()

    s = Stream("x", "vga", "u", "p", "i", "op", None, {"data": "d", "control": "c"})
    await s.acquire_control(connect)
    await s.release_control()
    assert s.control is None


# --- re-checked on attach (D88) --------------------------------------------------------


def test_attach_rechecks_the_owner_and_the_right(app, services, monkeypatch):
    """A stream outlives neither its owner's grant nor its owner: a user deleted and made
    again under the same name isn't the owner; a removed grant ends it."""
    store = services.store
    store.add_user("pat", "patpw", "project")
    store.set_grant("pat", "p", "operator")
    stream = add_stream(services, owner="pat")
    tc = ws_session(app, services, "pat", stream)

    def attach(client=None):
        with (
            (client or tc).websocket_connect("/api/streams/s1", headers=ORIGIN) as ws,
            pytest.raises(WebSocketDisconnect) as e,
        ):
            ws.receive_text()
        return e.value

    async def restricted(conn, lxd, project):
        return project_ok

    monkeypatch.setattr("mcui.api.streams.project_restricted", restricted)
    project_ok = False  # the project is no longer restricted
    e = attach()
    assert e.code == 4403 and e.reason == "no longer allowed in p"
    project_ok = True
    store.remove_grant("pat", "p")
    store.set_grant("pat", "p", "viewer")  # operate taken away
    assert attach().reason == "no longer allowed in p"
    store.delete_user("pat")
    store.add_user("pat", "patpw", "project")  # same name, another user, maybe the same id
    store.set_grant("pat", "p", "operator")
    assert attach(ws_client(app, "pat")).reason == "no such session"


def test_live_events_rereads_the_session():
    """An open event stream follows grant and role changes, and ends with the session (D88)."""
    from mcui.api.wsproxy import Dedupe, LiveEvents, SessionEnded
    from mcui.auth.policy import Scope
    from mcui.auth.store import Session, User

    now = [0.0]
    admin = Session("t", "c", User(1, "a", "admin"), 0)
    pat = Session("t", "c", User(1, "a", "project", {"web": "viewer"}), 0)
    current = [admin]
    ev = LiveEvents(lambda: current[0], Scope(None), Dedupe(), every=30, clock=lambda: now[0])
    assert ev('{"project":"lab","n":1}')  # a global role sees everything
    current[0] = pat  # demoted: applies at the next check
    assert ev('{"project":"lab","n":2}')
    now[0] = 30
    assert not ev('{"project":"lab","n":3}') and ev('{"project":"web","n":4}')
    current[0] = None  # logged out, expired or deleted
    now[0] = 60
    with pytest.raises(SessionEnded):
        ev('{"project":"web","n":5}')


def test_an_open_terminal_ends_with_its_session(app, services, monkeypatch):
    """Re-checked while open, not only on attach (D90): a logout ends the terminal."""
    from mcui.api.deps import COOKIE

    ups = Upstreams(data_messages=("hello",))
    monkeypatch.setattr(services.lxd, "websocket", ups)
    monkeypatch.setattr("mcui.api.streams.RECHECK_SECONDS", 0.05)
    stream = add_stream(services)
    tc = ws_session(app, services, "admin", stream)
    with tc.websocket_connect("/api/streams/s1", headers=ORIGIN) as ws:
        assert ws.receive_text() == "hello"
        services.store.delete_session(tc.cookies[COOKIE])
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_text()
    assert e.value.code == 4403 and e.value.reason == "no longer allowed"


def test_an_open_terminal_stays_while_allowed(app, services, monkeypatch):
    ups = Upstreams(data_messages=("hello", "again"))
    monkeypatch.setattr(services.lxd, "websocket", ups)
    monkeypatch.setattr("mcui.api.streams.RECHECK_SECONDS", 0.01)
    stream = add_stream(services)
    with ws_session(app, services, "admin", stream).websocket_connect(
        "/api/streams/s1", headers=ORIGIN
    ) as ws:
        assert ws.receive_text() == "hello"
        import time

        time.sleep(0.05)  # a few re-checks pass
        assert ws.receive_text() == "again"


# --- a shell in a Kubernetes pod (D112) ------------------------------------------------


def add_pod_shell(services, mode="exec"):
    services.kubernetes.enabled = lambda: True
    s = Stream(
        "k1",
        "pod-shell",
        "admin",
        "lab",
        "shop/web-1",
        "",
        None,
        {},
        target={
            "stack": "shop",
            "pod": "web-1",
            "container": "web",
            "mode": mode,
            "cols": 100,
            "rows": 30,
        },
    )
    services.streams.add(s)
    return s


@pytest.mark.parametrize("mode", ["exec", "attach"])
def test_a_pod_shell_relays_the_clusters_websocket(app, services, monkeypatch, mode):
    from mcui.kubernetes import podshell

    opened = []
    up = FakeUpstream([b"\x01$ "])

    async def connect(*a):
        opened.append(a)
        return up

    monkeypatch.setattr(services.kubernetes.stacks, "shell_connect", connect)
    stream = add_pod_shell(services, mode)
    with ws_session(app, services, "admin", stream).websocket_connect(
        "/api/streams/k1", headers=ORIGIN
    ) as ws:
        if mode == "attach":
            assert ws.receive_bytes() == podshell.ATTACHED
        assert ws.receive_bytes() == b"$ "
        ws.send_bytes(b"ls\n")
        ws.send_text('{"command":"window-resize","args":{"width":90,"height":20}}')
        ws.close()
    assert opened == [("lab", "shop", "web-1", "web", mode)]
    # a debug container's shell is told to end when the browser goes (live: it stays)
    assert (podshell.stdin(podshell.LEAVE) in up.sent) == (mode == "attach")
    assert up.sent[0] == podshell.resize(100, 30)  # the terminal's size first
    assert b"\x00ls\n" in up.sent and podshell.resize(90, 20) in up.sent
    assert up.closed


def test_a_pod_shell_the_cluster_refuses(app, services, monkeypatch):
    from mcui.kubernetes.stacks import Problem

    async def connect(*a):
        raise Problem("the cluster refused the shell: HTTP 403", 502)

    monkeypatch.setattr(services.kubernetes.stacks, "shell_connect", connect)
    stream = add_pod_shell(services)
    with (
        ws_session(app, services, "admin", stream).websocket_connect(
            "/api/streams/k1", headers=ORIGIN
        ) as ws,
        pytest.raises(WebSocketDisconnect) as e,
    ):
        ws.receive_bytes()
    assert e.value.code == 4502 and "HTTP 403" in e.value.reason


def test_a_pod_shell_ends_when_kubernetes_is_switched_off(app, services, monkeypatch):
    up = FakeUpstream([b"\x01$ "])

    async def connect(*a):
        return up

    monkeypatch.setattr(services.kubernetes.stacks, "shell_connect", connect)
    monkeypatch.setattr("mcui.api.streams.RECHECK_SECONDS", 0.05)
    stream = add_pod_shell(services)
    with ws_session(app, services, "admin", stream).websocket_connect(
        "/api/streams/k1", headers=ORIGIN
    ) as ws:
        assert ws.receive_bytes() == b"$ "
        services.kubernetes.enabled = lambda: False
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_bytes()
    assert e.value.code == 4403 and e.value.reason == "no longer allowed"
    assert up.closed


def test_a_pod_shell_is_used_once_and_needs_kubernetes_on(app, services, monkeypatch):
    """Each attach would be a new shell: one per start, which was audited (review); and
    none once Kubernetes is switched off (review)."""
    up = FakeUpstream([b"\x01$ "])

    async def connect(*a):
        return up

    monkeypatch.setattr(services.kubernetes.stacks, "shell_connect", connect)
    stream = add_pod_shell(services)
    tc = ws_session(app, services, "admin", stream)
    with tc.websocket_connect("/api/streams/k1", headers=ORIGIN) as ws:
        assert ws.receive_bytes() == b"$ "
    assert services.streams.get("k1") is None
    with (
        tc.websocket_connect("/api/streams/k1", headers=ORIGIN) as ws,
        pytest.raises(WebSocketDisconnect) as e,
    ):
        ws.receive_bytes()
    assert e.value.reason == "no such session"
    # someone else's attempt doesn't use it up
    stream = add_pod_shell(services)
    with (
        ws_client(app, "other").websocket_connect("/api/streams/k1", headers=ORIGIN) as ws,
        pytest.raises(WebSocketDisconnect),
    ):
        ws.receive_bytes()
    assert services.streams.get("k1") is stream
    services.kubernetes.enabled = lambda: False
    with (
        ws_session(app, services, "admin", stream).websocket_connect(
            "/api/streams/k1", headers=ORIGIN
        ) as ws,
        pytest.raises(WebSocketDisconnect) as e,
    ):
        ws.receive_bytes()
    assert e.value.code == 4403 and e.value.reason == "Kubernetes is switched off"


def test_a_pod_shell_taken_meanwhile_isnt_opened_twice(app, services, monkeypatch):
    """Two attaches at once: whichever takes it second gets nothing (review)."""
    opened = []

    async def connect(*a):
        opened.append(a)
        return FakeUpstream([])

    monkeypatch.setattr(services.kubernetes.stacks, "shell_connect", connect)
    stream = add_pod_shell(services)
    real = services.streams.take
    monkeypatch.setattr(services.streams, "take", lambda sid: real(sid) and None)
    with (
        ws_session(app, services, "admin", stream).websocket_connect(
            "/api/streams/k1", headers=ORIGIN
        ) as ws,
        pytest.raises(WebSocketDisconnect) as e,
    ):
        ws.receive_bytes()
    assert e.value.reason == "no such session" and opened == []
