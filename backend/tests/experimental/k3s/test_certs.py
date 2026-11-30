"""Certificates as people need to see them, a retry that skips cert-manager's back-off,
and a DNS-01 key tested against its server (D102, K4b-4)."""

import base64

import pytest

from mcui.experimental.k3s import certs, dnstest
from tests.experimental.k3s.test_k3s import svc  # noqa: F401
from tests.experimental.k3s.test_lbs import cluster  # noqa: F401
from tests.experimental.k3s.test_stacks import k8s  # noqa: F401

CM = "/apis/cert-manager.io/v1/namespaces"
ACME = "/apis/acme.cert-manager.io/v1/namespaces"
SECRET = base64.b64encode(b"k" * 32).decode()


def test_hints():
    assert "key" in certs.hint("DNS update failed: dns: bad authentication")
    assert "update-policy" in certs.hint("DNS update failed. Server replied: REFUSED")
    assert "reached" in certs.hint("dial udp 192.0.2.53:53: i/o timeout")
    assert "few minutes" in certs.hint("Waiting for DNS-01 challenge propagation")
    assert "limits" in certs.hint("429 urn:ietf:params:acme:error:rateLimited")
    assert "won't issue" in certs.hint("rejectedIdentifier")
    assert "port 80" in certs.hint("Invalid response from http://x/.well-known/")
    # HTTP-01's "connection refused" is port 80's, not a DNS server's REFUSED (review)
    msg = "HTTP-01 challenge for a.example.org: pending, dial tcp 192.0.2.9:80: connection refused"
    assert "port 80" in certs.hint(msg)
    assert "port 53" in certs.hint(
        "DNS-01 challenge: pending, dial udp 192.0.2.53:53: connection refused"
    )
    assert "update-policy" not in certs.hint("Let's Encrypt: invalid, Connection refused")
    assert "doesn't accept the key" in certs.hint("the server didn't accept the key")
    assert certs.hint("something new") == ""


def _stuck(k8s, ns="kube-system", cert="mcui-le-wildcard", ready=None):  # noqa: F811
    k8s.objects[f"{CM}/{ns}/certificates/{cert}"] = {
        "metadata": {"name": cert, "namespace": ns},
        "spec": {
            "dnsNames": ["dev.example.org", "*.dev.example.org"],
            "issuerRef": {"name": "mcui-letsencrypt"},
        },
        "status": {
            "conditions": [ready or {"type": "Ready", "status": "False", "reason": "DoesNotExist"}]
        },
    }
    k8s.objects[f"{CM}/{ns}/certificaterequests/{cert}-1"] = {
        "metadata": {"name": f"{cert}-1", "annotations": {"cert-manager.io/certificate-name": cert}}
    }
    k8s.objects[f"{ACME}/{ns}/orders/{cert}-1-2"] = {
        "metadata": {"name": f"{cert}-1-2", "ownerReferences": [{"name": f"{cert}-1"}]}
    }
    k8s.objects[f"{ACME}/{ns}/challenges/{cert}-1-2-3"] = {
        "metadata": {
            "name": f"{cert}-1-2-3",
            "ownerReferences": [{"name": f"{cert}-1-2"}],
            "finalizers": ["finalizer.acme.cert-manager.io"],
        },
        "spec": {"dnsName": "dev.example.org", "type": "DNS-01"},
        "status": {"state": "pending", "reason": "DNS update failed: dns: bad authentication"},
    }


async def test_listed_and_retried(cluster, k8s):  # noqa: F811
    k, _ = cluster
    _stuck(k8s)
    _stuck(
        k8s,
        ns="shop",
        cert="web-tls",
        ready={"type": "Ready", "status": "True", "lastTransitionTime": "t"},
    )
    k8s.objects[f"{CM}/shop/certificates/web-tls"]["status"]["notAfter"] = "2027-02-28T10:00:00Z"
    owners = [{"kind": "Ingress", "name": "web.web"}]
    k8s.objects[f"{CM}/shop/certificates/web-tls"]["metadata"]["ownerReferences"] = owners
    _stuck(k8s, ns="monitoring", cert="byhand")
    rows = await k.certificates("web")
    assert [(r["namespace"], r["ready"], r["retry"]) for r in rows] == [
        ("kube-system", False, True),
        ("monitoring", False, False),  # made by hand: no retry, nothing would make it again
        ("shop", True, True),
    ]
    with pytest.raises(Exception, match="nothing would make it again"):
        await k.retry_certificate("web", "monitoring", "byhand", "admin")
    assert f"{CM}/monitoring/certificates/byhand" in k8s.objects
    assert ("GET", f"{CM}/kube-system/certificates/mcui-le-wildcard") not in k8s.calls
    assert rows[0]["reason"].startswith(
        "DNS-01 challenge for dev.example.org: pending, DNS update failed"
    )
    assert "doesn't accept the key" in rows[0]["hint"]
    assert rows[2]["expires"] == "2027-02-28T10:00:00Z" and rows[2]["reason"] == ""
    gone = await k.retry_certificate("web", "kube-system", "mcui-le-wildcard", "admin")
    assert gone == [
        "challenge mcui-le-wildcard-1-2-3",
        "order mcui-le-wildcard-1-2",
        "certificaterequest mcui-le-wildcard-1",
        "certificate mcui-le-wildcard",
    ]
    assert not [p for p in k8s.objects if "mcui-le-wildcard" in p and "/kube-system/" in p]
    assert f"{CM}/shop/certificates/web-tls" in k8s.objects  # not another's
    assert (
        "PATCH",
        f"{ACME}/kube-system/challenges/mcui-le-wildcard-1-2-3",
    ) in k8s.calls  # its finalizer
    assert k.store.audit_entries()[0]["action"] == "k3s.certificate.retry"
    # an issuer's stuck ones, all again (its settings changed)
    _stuck(k8s)
    await certs.retry_issuer(k.stacks.client("web"), "mcui-letsencrypt")
    assert f"{CM}/kube-system/certificates/mcui-le-wildcard" not in k8s.objects
    assert f"{CM}/shop/certificates/web-tls" in k8s.objects  # ready: left alone
    assert f"{CM}/monitoring/certificates/byhand" in k8s.objects  # by hand: left alone
    # a certificate that can't be read: said
    assert (await certs.state(k.stacks.client("web"), "shop", "nope")) == "being requested"


async def test_dns_changes_restart_stuck_certificates(cluster, k8s):  # noqa: F811
    """Once the pass has applied the new issuer, not before (review): an Ingress's
    certificate made again at once would otherwise order against the old one."""
    from mcui.experimental.k3s.service import Acme

    k, _ = cluster
    k._set("web", web=1)
    k8s.objects["/apis/cert-manager.io/v1"] = {}
    dns = Acme(
        dns_server="192.0.2.53",
        dns_zone="dev.example.org",
        dns_key_name="acme",
        dns_key_secret=SECRET,
    )
    await k.set_acme("web", dns, "admin")
    await k.lbs.sync("web")  # applied: nothing to restart the first time
    _stuck(k8s)
    other = base64.b64encode(b"o" * 32).decode()
    await k.set_acme("web", Acme(**{**dns.__dict__, "dns_key_secret": other}), "admin")
    assert f"{CM}/kube-system/certificates/mcui-le-wildcard" in k8s.objects  # not yet
    await k.lbs.sync("web")
    assert f"{CM}/kube-system/certificates/mcui-le-wildcard-1" not in str(list(k8s.objects))
    _stuck(k8s)
    await k.set_acme("web", Acme(**{**dns.__dict__, "dns_key_secret": ""}), "admin")  # unchanged
    k.lbs.states["web"].web_at = 0
    await k.lbs.sync("web")
    assert f"{ACME}/kube-system/challenges/mcui-le-wildcard-1-2-3" in k8s.objects


def test_the_key_tests_pod():
    sec, pod, probe = dnstest.objects(
        "abc123", "[2001:db8::53]:5353", "dev.example.org", "acme.", "hmac-sha256", SECRET
    )
    assert (
        sec["stringData"]["key"]
        == f'key "acme." {{ algorithm hmac-sha256; secret "{SECRET}"; }};\n'
    )
    env = {e["name"]: e["value"] for e in pod["spec"]["containers"][0]["env"]}
    assert env == {"PROBE": probe, "HOST": "2001:db8::53", "PORT": "5353"}
    assert probe == "_acme-challenge.mcui-test-abc123.dev.example.org"
    assert pod["metadata"]["namespace"] == "kube-system" and pod["spec"]["restartPolicy"] == "Never"
    assert not pod["spec"]["automountServiceAccountToken"]
    assert dnstest._host_port("192.0.2.53:53") == ("192.0.2.53", "53")


@pytest.mark.parametrize(
    "log, ok, says, hint",
    [
        (
            "ZONE dev.example.org\nSTEP adding\nSTEP removing\nRESULT ok\n",
            True,
            "may write TXT records in dev.example.org",
            "",
        ),
        (
            "2026-11-30T10:00:00Z ZONE dev.example.org\n2026-11-30T10:00:01Z STEP adding\n"
            "2026-11-30T10:00:02Z FAIL ; TSIG error with server: tsig verify failure "
            "update failed: NOTAUTH(BADSIG)\n",
            False,
            "didn't accept the key",
            "doesn't accept the key",
        ),
        (
            "ZONE example.org\nSTEP adding\nFAIL update failed: REFUSED\n",
            False,
            "REFUSED",
            "update-policy",
        ),
        (
            "STEP installing\nSTEP zone\nZONE \nFAIL the server named no zone for it\n",
            False,
            "no zone",
            "is the zone on this server",
        ),
        (
            "STEP installing\nFAIL it couldn't install dig and nsupdate from Ubuntu's archive\n",
            False,
            "couldn't install",
            "archive.ubuntu.com",
        ),
        (
            "ZONE dev.example.org\nSTEP adding\nSTEP removing\nFAIL update failed: SERVFAIL\n",
            False,
            "SERVFAIL",
            "may be left in the zone",
        ),
        (
            "STEP zone\nZONE \nFAIL the server named no zone for it ;; communication error to "
            "192.0.2.53#53: timed out ;; no servers could be reached\n",
            False,
            "timed out",
            "can't be reached",
        ),
        ("", False, "gave no answer", ""),
    ],
)
def test_the_key_tests_report(log, ok, says, hint):
    got = dnstest.parse(log, "_acme-challenge.mcui-test-x.dev.example.org")
    assert got["ok"] is ok and says in got["says"] and hint in got["hint"]


async def test_the_key_tested_in_the_cluster(cluster, k8s):  # noqa: F811
    k, _ = cluster
    kube = k.stacks.client("web")
    real_get = kube.get
    pods = "/api/v1/namespaces/kube-system/pods/"

    def run(phase=None, waiting=None, log=""):
        async def get(path, **kw):
            got = await real_get(path, **kw)
            if path.startswith(pods):
                got = {**got, "status": {"phase": phase or "Running"}}
                if waiting:
                    got["status"]["containerStatuses"] = [
                        {"state": {"waiting": {"reason": waiting}}}
                    ]
            return got

        async def logs(ns, pod, container="", tail=500):
            assert (ns, container) == ("kube-system", "test")
            return log

        kube.get, kube.logs = get, logs

    run("Succeeded", log="ZONE dev.example.org\nSTEP adding\nSTEP removing\nRESULT ok\n")
    got = await dnstest.test_key(
        kube, "192.0.2.53:53", "dev.example.org", "acme", "hmac-sha256", SECRET, poll=0
    )
    assert got["ok"] and got["zone"] == "dev.example.org"
    assert not [p for p in k8s.objects if "mcui-dns-test" in p]  # its pod and Secret went
    run(waiting="ImagePullBackOff")
    got = await dnstest.test_key(
        kube, "192.0.2.53:53", "dev.example.org", "acme", "hmac-sha256", SECRET, poll=0
    )
    assert "can't be pulled" in got["says"]
    run()  # never finishes
    ticks = iter([0, 0, 1000])
    got = await dnstest.test_key(
        kube,
        "192.0.2.53:53",
        "dev.example.org",
        "acme",
        "hmac-sha256",
        SECRET,
        poll=0,
        clock=lambda: next(ticks),
    )
    assert "didn't finish in 80 s (Running)" in got["says"]
    assert "may not be answering" in got["hint"]
    assert not [p for p in k8s.objects if "mcui-dns-test" in p]


async def test_routes(svc, k8s, monkeypatch):  # noqa: F811
    from mcui.api.deps import CSRF_HEADER
    from mcui.main import create_app
    from tests.experimental.k3s.test_k3s import FakeOps, finish, spec
    from tests.experimental.k3s.test_stacks import KUBECONFIG
    from tests.test_api import client, login

    app = create_app(services=svc, static_dir=None)
    ops = FakeOps()
    k = svc.experimental["k3s"]
    k.ops = lambda: ops
    k.poll = 0
    base = "/api/experimental/k3s/projects/web"
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        await k.create("web", spec(1), "admin")
        await finish(k)
        k._set("web", kubeconfig=KUBECONFIG)
        r = await c.post(f"{base}/cluster/acme/test", headers=h)
        assert r.status_code == 409 and "no DNS-01" in r.text
        await c.put(
            f"{base}/cluster/acme",
            json={
                "dns_server": "192.0.2.53",
                "dns_zone": "dev.example.org",
                "dns_key_name": "acme",
                "dns_key_secret": SECRET,
            },
            headers=h,
        )

        async def fake(*a):
            return {"ok": True, "zone": "dev.example.org", "step": "done", "says": "ok", "hint": ""}

        monkeypatch.setattr(dnstest, "test_key", fake)
        assert (await c.post(f"{base}/cluster/acme/test", headers=h)).json()["ok"]
        _stuck(k8s)
        rows = (await c.get(f"{base}/certificates")).json()
        assert rows[0]["name"] == "mcui-le-wildcard"
        r = await c.post(f"{base}/certificates/kube-system/mcui-le-wildcard/retry", headers=h)
        assert r.json()["status"] == "retrying"
        # an app on the cluster's wildcard: its certificate is the wildcard's
        await c.put(f"{base}/cluster/web", json={"enabled": True}, headers=h)
        k._set("web", acme_wildcard=1)
        body = {
            "stack": "shop",
            "name": "wiki",
            "image": "x",
            "tls": "default",
            "ports": [{"port": 80, "host": "wiki.dev.example.org"}],
        }
        assert (await c.post(f"{base}/apps", json=body, headers=h)).status_code == 200
        got = (await c.get(f"{base}/apps/shop/wiki")).json()
        assert got["certificate"] == "being requested" and got["certificate_hint"] == ""
        _stuck(k8s)
        got = (await c.get(f"{base}/apps/shop/wiki")).json()
        assert "bad authentication" in got["certificate"] and "key" in got["certificate_hint"]
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        assert (await c.post(f"{base}/cluster/acme/test", headers=h)).status_code == 403
        assert (
            await c.post(f"{base}/certificates/kube-system/x/retry", headers=h)
        ).status_code == 403


def test_hints_by_challenge():
    assert "few minutes" in certs.hint(
        "DNS-01 challenge: invalid, urn:ietf:params:acme:error:unauthorized: Incorrect TXT record"
    )


async def test_retry_when_a_challenge_went_meanwhile(cluster, k8s):  # noqa: F811
    from mcui.experimental.k3s.kube import KubeError

    k, _ = cluster
    _stuck(k8s)
    real = k.stacks.client("web").patch

    async def gone(path, body):
        if "/challenges/" in path:
            raise KubeError("not found", 404)
        return await real(path, body)

    k.stacks.client("web").patch = gone
    await k.retry_certificate("web", "kube-system", "mcui-le-wildcard", "admin")
    assert f"{CM}/kube-system/certificates/mcui-le-wildcard" not in k8s.objects


def test_the_key_tests_steps_read_well():
    probe = "_acme-challenge.mcui-test-x.dev.example.org"
    got = dnstest.parse(
        "STEP installing\nFAIL it couldn't install dig and nsupdate from Ubuntu's archive\n", probe
    )
    assert got["step"] == "installing dig and nsupdate in the test pod"
    got = dnstest.parse(
        "STEP installing\nSTEP zone\nZONE \nFAIL the server named no zone for it\n", probe
    )
    assert got["step"] == f"asking the server which zone {probe} is in"
    assert dnstest.parse("", probe)["step"] == "running the test pod"


async def test_the_key_tests_rough_edges(cluster, k8s):  # noqa: F811
    from mcui.experimental.k3s.kube import KubeError

    k, _ = cluster
    kube = k.stacks.client("web")
    # an earlier test's leftovers: swept first
    k8s.objects["/api/v1/namespaces/kube-system/secrets/mcui-dns-test-old"] = {
        "metadata": {"name": "mcui-dns-test-old", "labels": {"mcui/dns-test": "old"}}
    }
    real_get, real_create = kube.get, kube.create

    async def create(path, obj):
        if path.endswith("/pods"):
            raise KubeError("pods is forbidden", 403)
        return await real_create(path, obj)

    kube.create = create
    with pytest.raises(KubeError):
        await dnstest.test_key(
            kube, "192.0.2.53:53", "dev.example.org", "acme", "hmac-sha256", SECRET, poll=0
        )
    assert not [p for p in k8s.objects if "mcui-dns-test" in p]  # its key's Secret went too
    kube.create = real_create

    def pod_state(status):
        async def get(path, **kw):
            got = await real_get(path, **kw)
            if "/pods/mcui-dns-test-" in path:
                got = {**got, "status": status}
            return got

        kube.get = get

    async def no_log(*a, **kw):
        raise KubeError("container is waiting to start", 400)

    kube.logs = no_log
    pod_state({"phase": "Failed", "reason": "DeadlineExceeded"})
    got = await dnstest.test_key(
        kube, "192.0.2.53:53", "dev.example.org", "acme", "hmac-sha256", SECRET, poll=0
    )
    assert got["says"] == "it didn't finish in 80 s"
    pod_state(
        {
            "phase": "Pending",
            "containerStatuses": [
                {
                    "state": {
                        "waiting": {
                            "reason": "CreateContainerConfigError",
                            "message": "secret not found",
                        }
                    }
                }
            ],
        }
    )
    got = await dnstest.test_key(
        kube, "192.0.2.53:53", "dev.example.org", "acme", "hmac-sha256", SECRET, poll=0
    )
    assert "couldn't start (CreateContainerConfigError: secret not found)" in got["says"]
    pod_state({"phase": "Failed"})
    got = await dnstest.test_key(
        kube, "192.0.2.53:53", "dev.example.org", "acme", "hmac-sha256", SECRET, poll=0
    )
    assert "log couldn't be read" in got["says"]
    _, pod, _ = dnstest.objects(
        "x", "192.0.2.53:53", "dev.example.org", "acme", "hmac-sha256", SECRET
    )
    sc = pod["spec"]["containers"][0]["securityContext"]
    assert sc == {"allowPrivilegeEscalation": False, "seccompProfile": {"type": "RuntimeDefault"}}
    assert pod["spec"]["activeDeadlineSeconds"] == 90
