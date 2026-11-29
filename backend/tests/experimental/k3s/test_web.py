"""The web address and certificates (D102, K4b): Traefik's address, cert-manager and the
cluster's CA, apps' host names, uploaded certificates; against the small fake API."""

import base64

import pytest

from mcui.experimental.k3s import apps, lbs, web
from mcui.experimental.k3s.apps import AppSpec, Port
from mcui.experimental.k3s.stacks import Problem
from tests.experimental.k3s.test_k3s import svc  # noqa: F401
from tests.experimental.k3s.test_lbs import cluster, lb_service  # noqa: F401
from tests.experimental.k3s.test_stacks import k8s  # noqa: F401


def make_pem(host="wiki.example.com", days=30):
    """A self-signed certificate and its key, as PEM."""
    from datetime import UTC, datetime, timedelta

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=2))
        .not_valid_after(now + timedelta(days=days))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    return (
        cert.public_bytes(serialization.Encoding.PEM).decode(),
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode(),
    )


PEM_CERT, PEM_KEY = make_pem()
ING = "/apis/networking.k8s.io/v1/namespaces/shop/ingresses"


def test_names_and_objects():
    assert web.domain_ok("lab.internal") and web.domain_ok("a-b.example.com")
    for bad in ("internal", "Lab.internal", "-a.b", "a..b", "a_b.c", "x" * 64 + ".com"):
        assert not web.domain_ok(bad), bad
    assert web.under("wiki.lab.internal", "lab.internal") and web.under(
        "lab.internal", "lab.internal"
    )
    assert not web.under("evillab.internal", "lab.internal")
    objs = dict(web.ca_objects("k1", "lab.internal"))
    ca = objs[f"/apis/cert-manager.io/v1/namespaces/cert-manager/certificates/{web.CA}"]
    assert ca["spec"]["nameConstraints"] == {
        "critical": True,
        "permitted": {"dnsDomains": ["lab.internal"]},
        "excluded": {"ipRanges": ["0.0.0.0/0", "::/0"]},  # no IP addresses (review)
    }
    assert not web.domain_ok("10.0") and not apps._host("10.0.0.1")
    wild = objs[f"/apis/cert-manager.io/v1/namespaces/kube-system/certificates/{web.WILDCARD}"]
    assert wild["spec"]["dnsNames"] == ["lab.internal", "*.lab.internal"]
    assert web.cert_manager_chart()["spec"]["version"] == web.CERT_MANAGER
    assert web.key({"web": 1, "ca_domain": "a.b"}) != web.key({"web": 1, "ca_domain": "c.d"})


def test_an_apps_ingresses():
    spec = AppSpec("shop", "wiki", "x", ports=[Port(80, host="wiki.lab.internal"), Port(9000)])
    [plain] = apps.ingresses(spec)
    assert plain["metadata"]["name"] == "wiki.web"
    assert plain["metadata"]["annotations"] == {
        "traefik.ingress.kubernetes.io/router.entrypoints": "web"
    }
    assert plain["spec"]["rules"][0]["host"] == "wiki.lab.internal"
    assert "tls" not in plain["spec"]
    spec.tls = "cluster"
    main, redirect = apps.ingresses(spec)
    assert main["metadata"]["annotations"]["cert-manager.io/cluster-issuer"] == "mcui-ca"
    assert main["spec"]["tls"] == [{"hosts": ["wiki.lab.internal"], "secretName": "wiki-tls"}]
    assert redirect["metadata"]["name"] == "wiki.redirect"
    assert (
        "mcui-redirect"
        in redirect["metadata"]["annotations"]["traefik.ingress.kubernetes.io/router.middlewares"]
    )
    spec.tls = "upload"
    main, _ = apps.ingresses(spec)
    assert "cert-manager.io/cluster-issuer" not in main["metadata"]["annotations"]
    assert apps.ingresses(AppSpec("shop", "x", "x")) == []
    # what's refused
    for bad, says in (
        (AppSpec("s", "a", "x", ports=[Port(53, "UDP", host="a.b.c")]), "on TCP"),
        (AppSpec("s", "a", "x", ports=[Port(80, public=True, host="a.b.c")]), "not also public"),
        (AppSpec("s", "a", "x", ports=[Port(80, host="nope")]), "isn't a host name"),
        (AppSpec("s", "a", "x", ports=[Port(80, host="a.b.c"), Port(81, host="a.b.c")]), "twice"),
        (AppSpec("s", "a", "x", tls="cluster"), "give a port a host name"),
        (AppSpec("s", "a", "x", tls="magic"), "HTTPS:"),
    ):
        with pytest.raises(ValueError, match=says):
            apps.check(bad, {})
    other_cert, other_key = make_pem("other.example.com")
    old_cert, old_key = make_pem(days=-1)
    for cert, key, says in (
        ("x", PEM_KEY, "isn't PEM"),
        (PEM_CERT, "x", "isn't a PEM private key"),
        (PEM_CERT, "-----BEGIN ENCRYPTED PRIVATE KEY-----", "encrypted"),
        (PEM_CERT, other_key, "isn't the certificate's"),
        (old_cert, old_key, "expired on"),
    ):
        with pytest.raises(ValueError, match=says):
            apps.check_pem(cert, key)
    apps.check_pem(PEM_CERT + other_cert, PEM_KEY)  # a chain: the first is the leaf


async def test_the_web_address_and_its_ca(cluster, k8s):  # noqa: F811
    k, ops = cluster
    await k.add_pool("UP", "203.0.113.16/29", "services", "", "admin")
    traefik = lb_service("traefik", "ut", ((80, 30080), (443, 30443)))
    traefik["metadata"]["namespace"] = "kube-system"
    k8s.objects["/api/v1/namespaces/kube-system/services/traefik"] = traefik
    state = await k.lbs.sync("web")
    assert "kube-system/traefik" not in state.services  # off: no address taken
    with pytest.raises(Exception, match="isn't a domain name"):
        await k.set_web("web", True, "", "nope", "admin")
    with pytest.raises(Exception, match="isn't in a services pool"):
        await k.set_web("web", True, "198.51.100.9", "", "admin")
    await k.set_web("web", True, "203.0.113.20", "Lab.Internal.", "admin")
    assert k.row("web")["ca_domain"] == "lab.internal"
    state = await k.lbs.sync("web")
    assert state.services["kube-system/traefik"]["address"] == "203.0.113.20"
    assert state.web_step == "installing cert-manager v1.21.3"
    assert "/apis/helm.cattle.io/v1/namespaces/kube-system/helmcharts/cert-manager" in k8s.objects
    assert (
        "/apis/traefik.io/v1alpha1/namespaces/kube-system/middlewares/mcui-redirect" in k8s.objects
    )
    k8s.objects["/apis/cert-manager.io/v1"] = {"kind": "APIResourceList"}  # its CRDs are in
    state = await k.lbs.sync("web")
    assert state.web_step == "making the cluster's CA"
    assert not (await k.status("web"))["web_ready"]  # no certificate to download yet
    # (the CA's certificate, once cert-manager has made it)
    assert await k.ca_certificate("web") == ""
    pem = "-----BEGIN CERTIFICATE-----\nCA\n-----END CERTIFICATE-----\n"
    k8s.objects["/api/v1/namespaces/cert-manager/secrets/mcui-ca"] = {
        "data": {"ca.crt": base64.b64encode(pem.encode()).decode()}
    }
    state = await k.lbs.sync("web")
    assert state.web_step == "" and state.web_key
    k._status.clear()
    assert (await k.status("web"))["web_ready"]
    assert "/apis/traefik.io/v1alpha1/namespaces/kube-system/tlsstores/default" in k8s.objects
    applied = len(k8s.calls)
    await k.lbs.sync("web")  # nothing changed: not applied again
    assert not any(m == "PATCH" and "cert-manager.io" in p for m, p in k8s.calls[applied:])
    assert await k.ca_certificate("web") == pem
    # a new domain while apps use the CA: refused, it wouldn't re-sign theirs
    k8s.objects["/apis/cert-manager.io/v1/namespaces/shop/certificates/wiki-tls"] = {
        "metadata": {"name": "wiki-tls", "namespace": "shop"},
        "spec": {"issuerRef": {"name": "mcui-ca"}},
    }
    k8s.objects["/apis/cert-manager.io/v1/namespaces/kube-system/certificates/mcui-wildcard"] = {
        "metadata": {"name": "mcui-wildcard", "namespace": "kube-system"},
        "spec": {"issuerRef": {"name": "mcui-ca"}},
    }
    with pytest.raises(Exception, match=r"apps use the cluster's CA \(shop/wiki-tls\)"):
        await k.set_web("web", True, "203.0.113.20", "home.internal", "admin")
    del k8s.objects["/apis/cert-manager.io/v1/namespaces/shop/certificates/wiki-tls"]
    # cert-manager's objects deleted by hand: applied again within WEB_AGAIN
    del k8s.objects["/apis/traefik.io/v1alpha1/namespaces/kube-system/tlsstores/default"]
    await k.lbs.sync("web")
    assert "/apis/traefik.io/v1alpha1/namespaces/kube-system/tlsstores/default" not in k8s.objects
    k.lbs.states["web"].web_at -= lbs.WEB_AGAIN
    await k.lbs.sync("web")
    assert "/apis/traefik.io/v1alpha1/namespaces/kube-system/tlsstores/default" in k8s.objects
    # switched off: its load balancer goes; what was set stays (a bad domain isn't checked)
    await k.set_web("web", False, "", "not a domain", "admin")
    assert k.row("web")["ca_domain"] == "lab.internal"
    assert k.row("web")["web_address"] == "203.0.113.20"
    state = await k.lbs.sync("web")
    assert "kube-system/traefik" not in state.services and "203.0.113.20" not in ops.svc_lbs
    assert not traefik["status"]["loadBalancer"].get("ingress")  # its address cleared too
    # a web pass that fails: said, tried again
    await k.set_web("web", True, "", "other.internal", "admin")  # nothing uses the CA now
    k8s.fail_apply = True
    state = await k.lbs.sync("web")
    assert "invalid" in state.web_error
    k8s.fail_apply = False
    state = await k.lbs.sync("web")
    assert state.web_error == ""
    st = await k.status("web")
    assert st["web_step"] == "" and st["web_error"] == ""


async def test_cert_manager_starting(cluster, k8s, monkeypatch):  # noqa: F811
    from mcui.experimental.k3s.kube import KubeError

    k, _ = cluster
    k._set("web", web=1, ca_domain="lab.internal")
    k8s.objects["/apis/cert-manager.io/v1"] = {}
    real = k.stacks.client("web").apply

    async def apply(path, obj):
        if "cert-manager.io" in path:
            raise KubeError(
                'Internal error occurred: failed calling webhook "webhook.cert-manager.io"', 500
            )
        return await real(path, obj)

    monkeypatch.setattr(k.stacks.client("web"), "apply", apply)
    state = await k.lbs.sync("web")
    assert state.web_step == "waiting for cert-manager v1.21.3 to start"

    async def broken(path, obj):
        raise KubeError("forbidden", 403)

    monkeypatch.setattr(k.stacks.client("web"), "apply", broken)
    state = await k.lbs.sync("web")
    assert "forbidden" in state.web_error

    async def gone(path):
        raise KubeError("boom", 500)

    monkeypatch.setattr(k.stacks.client("web"), "get", gone)
    with pytest.raises(KubeError):
        await web.ca_certificate(k.stacks.client("web"))
    with pytest.raises(KubeError):
        await web.sync(k.stacks.client("web"), {"web": 1, "ca_domain": "a.b"})


async def test_an_apps_host_names_and_certificates(cluster, k8s):  # noqa: F811
    k, _ = cluster
    app = AppSpec("shop", "wiki", "x", ports=[Port(80, host="wiki.lab.internal")], tls="cluster")
    await k.stacks.deploy("web", app, {}, "admin")
    assert f"{ING}/wiki.web" in k8s.objects and f"{ING}/wiki.redirect" in k8s.objects
    got = await k.stacks.app("web", "shop", "wiki")
    assert got["web"] == [{"host": "wiki.lab.internal", "port": 80, "https": True}]
    # cert-manager's Certificate (made from the annotation) goes when it's uploaded
    cert = "/apis/cert-manager.io/v1/namespaces/shop/certificates/wiki-tls"
    k8s.objects[cert] = {"metadata": {"name": "wiki-tls"}}
    # an uploaded certificate: asked for, checked, kept write-only
    app.tls = "upload"
    with pytest.raises(Problem, match="needs its certificate and key"):
        await k.stacks.update("web", app, {}, "admin")
    with pytest.raises(Problem, match="isn't PEM"):
        await k.stacks.update("web", app, {}, "admin", tls_pem=("x", PEM_KEY))
    before = len(k8s.calls)
    await k.stacks.update("web", app, {}, "admin", tls_pem=(PEM_CERT, PEM_KEY))
    tls = k8s.objects["/api/v1/namespaces/shop/secrets/wiki-tls"]
    assert cert not in k8s.objects
    # the Certificate went before the upload was written: cert-manager can't issue over it
    calls = k8s.calls[before:]
    assert calls.index(("DELETE", cert)) < calls.index(
        ("PATCH", "/api/v1/namespaces/shop/secrets/wiki-tls")
    )
    assert tls["type"] == "kubernetes.io/tls"
    await k.stacks.update("web", app, {}, "admin")  # kept when not given again
    # plain http: one Ingress, the certificate goes
    app.tls = ""
    await k.stacks.update("web", app, {}, "admin")
    assert f"{ING}/wiki.redirect" not in k8s.objects
    assert "/api/v1/namespaces/shop/secrets/wiki-tls" not in k8s.objects
    # no host name: no Ingress; deleting the app takes them
    app.ports = [Port(80)]
    await k.stacks.update("web", app, {}, "admin")
    assert f"{ING}/wiki.web" not in k8s.objects
    app.ports = [Port(80, host="wiki.lab.internal")]
    app.tls = "cluster"
    await k.stacks.update("web", app, {}, "admin")
    await k.stacks.delete("web", "shop", "wiki", False, "admin")
    assert f"{ING}/wiki.web" not in k8s.objects and f"{ING}/wiki.redirect" not in k8s.objects


async def test_routes(svc, k8s):  # noqa: F811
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
        assert (await c.get(f"{base}/cluster/ca.crt")).status_code == 404
        await k.create("web", spec(1), "admin")
        await finish(k)
        k._set("web", kubeconfig=KUBECONFIG)
        body = {
            "stack": "shop",
            "name": "wiki",
            "image": "x",
            "ports": [{"port": 80, "host": "wiki.lab.internal"}],
        }
        r = await c.post(f"{base}/apps", json=body, headers=h)
        assert r.status_code == 400 and "web address is off" in r.text
        r = await c.put(f"{base}/cluster/web", json={"enabled": True, "ca_domain": "x"}, headers=h)
        assert r.status_code == 400 and "isn't a domain name" in r.text
        r = await c.put(f"{base}/cluster/web", json={"enabled": True}, headers=h)
        assert r.status_code == 200
        r = await c.post(f"{base}/apps", json={**body, "tls": "cluster"}, headers=h)
        assert r.status_code == 400 and "has no CA" in r.text
        await c.put(
            f"{base}/cluster/web", json={"enabled": True, "ca_domain": "lab.internal"}, headers=h
        )
        r = await c.post(
            f"{base}/apps",
            json={**body, "tls": "cluster", "ports": [{"port": 80, "host": "wiki.example.com"}]},
            headers=h,
        )
        assert r.status_code == 400 and "under lab.internal only" in r.text
        r = await c.post(
            f"{base}/apps", json={**body, "tls": "upload", "tls_cert": PEM_CERT}, headers=h
        )
        assert r.status_code == 400 and "needs its key" in r.text
        r = await c.post(
            f"{base}/apps",
            json={**body, "tls": "upload", "tls_cert": PEM_CERT, "tls_key": PEM_KEY},
            headers=h,
        )
        assert r.status_code == 200, r.text
        r = await c.put(f"{base}/apps/shop/wiki", json={**body, "tls": "cluster"}, headers=h)
        assert r.status_code == 200, r.text
        # another app's host name: refused
        k8s.objects["/apis/networking.k8s.io/v1/namespaces/blog/ingresses/theirs"] = {
            "metadata": {"name": "theirs", "namespace": "blog"},
            "spec": {"rules": [{"host": "blog.lab.internal"}, {}]},
        }
        k8s.objects["/apis/networking.k8s.io/v1/namespaces/shop/ingresses/wiki.web"] = {
            "metadata": {"name": "wiki.web", "namespace": "shop"},
            "spec": {"rules": [{"host": "wiki.lab.internal"}]},
        }
        other = {**body, "name": "other", "ports": [{"port": 80, "host": "blog.lab.internal"}]}
        r = await c.post(f"{base}/apps", json=other, headers=h)
        assert r.status_code == 409 and "is another app's (blog/theirs)" in r.text, r.text
        r = await c.put(f"{base}/apps/shop/wiki", json=body, headers=h)  # its own: fine
        assert r.status_code == 200, r.text
        # its web switched off: an edit still saves; a new app with a host waits
        await c.put(f"{base}/cluster/web", json={"enabled": False}, headers=h)
        assert (await c.put(f"{base}/apps/shop/wiki", json=body, headers=h)).status_code == 200
        r = await c.post(f"{base}/apps", json={**body, "name": "new"}, headers=h)
        assert r.status_code == 400 and "web address is off" in r.text
        on = {"enabled": True, "ca_domain": "lab.internal"}
        await c.put(f"{base}/cluster/web", json=on, headers=h)
        assert (await c.get(f"{base}/cluster/ca.crt")).status_code == 409  # not made yet
        pem = "-----BEGIN CERTIFICATE-----\nCA\n-----END CERTIFICATE-----\n"
        k8s.objects["/api/v1/namespaces/cert-manager/secrets/mcui-ca"] = {
            "data": {"tls.crt": base64.b64encode(pem.encode()).decode()}
        }
        r = await c.get(f"{base}/cluster/ca.crt")
        assert r.text == pem and "attachment" in r.headers["content-disposition"]
        k8s.down = True
        assert (await c.get(f"{base}/cluster/ca.crt")).status_code == 502
        k8s.down = False

        async def lxd_down(*a, **kw):
            from mcui.lxd.client import LXDError

            raise LXDError("busy", 503)

        ops.uplink_of = lxd_down
        r = await c.put(
            f"{base}/cluster/web", json={"enabled": True, "address": "203.0.113.20"}, headers=h
        )
        assert r.status_code == 502
        assert (
            await c.put(
                "/api/experimental/k3s/projects/nope/cluster/web", json={"enabled": True}, headers=h
            )
        ).status_code == 400
    assert frozenset({"kube-system"}) == lbs.SKIP_NAMESPACES


async def test_a_registry_dropped_with_a_certificate_changed(cluster, k8s):  # noqa: F811
    """Both clean-ups happen in one save (review)."""
    k, _ = cluster
    app = AppSpec(
        "shop", "wiki", "x", ports=[Port(80, host="wiki.lab.internal")], registry="ghcr.io"
    )
    await k.stacks.deploy("web", app, {}, "admin", ("u", "p"))
    assert "/api/v1/namespaces/shop/secrets/wiki-pull" in k8s.objects
    app.registry = ""
    app.tls = "upload"
    await k.stacks.update("web", app, {}, "admin", tls_pem=(PEM_CERT, PEM_KEY))
    assert "/api/v1/namespaces/shop/secrets/wiki-pull" not in k8s.objects
    assert "/api/v1/namespaces/shop/secrets/wiki-tls" in k8s.objects


async def test_in_use_without_cert_manager(cluster, k8s, monkeypatch):  # noqa: F811
    from mcui.experimental.k3s.kube import KubeError

    k, _ = cluster
    assert await web.in_use(k.stacks.client("web")) == []

    async def boom(path):
        raise KubeError("boom", 500)

    monkeypatch.setattr(k.stacks.client("web"), "get", boom)
    with pytest.raises(KubeError):
        await web.in_use(k.stacks.client("web"))
