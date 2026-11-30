"""The web address and certificates (D102, K4b): Traefik's address, cert-manager and the
cluster's CA, apps' host names, uploaded certificates; against the small fake API."""

import base64
import re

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


# --- Let's Encrypt (K4b-2) ----------------------------------------------------------------

SECRET = base64.b64encode(b"k" * 32).decode()
NOT_B64 = "not base64!"


async def test_lets_encrypt_settings(cluster, k8s):  # noqa: F811
    from mcui.experimental.k3s.service import Acme

    k, _ = cluster
    for acme, says in (
        (Acme(email="nope"), "isn't an email address"),
        (Acme(email="a@example.org", server="beta"), "the server is"),
        (Acme(email="a@example.org", dns_server="x y"), "isn't a DNS server"),
        (Acme(email="a@example.org", dns_server="192.0.2.53:dns"), "isn't a DNS server"),
        (Acme(email="a@example.org", dns_server="192.0.2.53", dns_zone="nope"), "isn't a zone"),
        (
            Acme(
                email="a@example.org",
                dns_server="192.0.2.53",
                dns_zone="a.example.org",
                dns_key_name="bad key",
            ),
            "isn't a TSIG key name",
        ),
        (
            Acme(
                email="a@example.org",
                dns_server="192.0.2.53",
                dns_zone="a.example.org",
                dns_key_name="k",
                dns_key_alg="md5",
            ),
            "algorithm",
        ),
        (
            Acme(
                email="a@example.org",
                dns_server="192.0.2.53",
                dns_zone="a.example.org",
                dns_key_name="k",
            ),
            "secret",
        ),
        (
            Acme(
                email="a@example.org",
                dns_server="192.0.2.53",
                dns_zone="a.example.org",
                dns_key_name="k",
                dns_key_secret=NOT_B64,
            ),
            "secret",
        ),
    ):
        with pytest.raises(Exception, match=says):
            await k.set_acme("web", acme, "admin")
    ok = Acme(
        email="a@example.org",
        http=True,
        dns_server="ns1.example.org",
        dns_zone="Apps.Example.Org.",
        dns_key_name="mcui-acme.",
        dns_key_secret=SECRET,
    )
    await k.set_acme("web", ok, "admin")
    row = k.row("web")
    assert (row["dns_server"], row["dns_zone"], row["dns_key_name"]) == (
        "ns1.example.org:53",
        "apps.example.org",
        "mcui-acme",
    )
    assert row["dns_key_secret_set"] and "dns_key_secret" not in row
    assert SECRET not in str(k.store.audit_entries())
    # the secret kept when left empty; DNS-01 off clears it
    await k.set_acme("web", Acme(**{**ok.__dict__, "dns_key_secret": ""}), "admin")
    assert k.row("web", with_secrets=True)["dns_key_secret"] == SECRET
    await k.set_acme("web", Acme(email="a@example.org", http=True), "admin")
    assert k.row("web", with_secrets=True)["dns_key_secret"] == ""
    # servers as written: IPv6, bare or bracketed; a secret pasted from a key file
    pasted = '"' + SECRET[:10] + "\n  " + SECRET[10:] + '";'
    for given, stored in (
        ("2001:db8::53", "[2001:db8::53]:53"),
        ("[2001:db8::53]:5353", "[2001:db8::53]:5353"),
        ("NS1.Example.org", "ns1.example.org:53"),
    ):
        await k.set_acme(
            "web",
            Acme(
                dns_server=given,
                dns_zone="a.example.org",
                dns_key_name="acme_update",
                dns_key_secret=pasted,
            ),
            "admin",
        )
        row = k.row("web", with_secrets=True)
        assert (row["dns_server"], row["dns_key_secret"]) == (stored, SECRET)
    for bad, says in (("192.0.2.53:70000", "1 to 65535"), ("[nope]:53", "isn't a DNS server")):
        with pytest.raises(Exception, match=says):
            await k.set_acme("web", Acme(dns_server=bad), "admin")
    with pytest.raises(Exception, match="has no cluster"):
        await k.set_acme("nope", ok, "admin")


async def test_lets_encrypt_in_the_cluster(cluster, k8s):  # noqa: F811
    from mcui.experimental.k3s.service import Acme

    k, _ = cluster
    k._set("web", web=1)
    await k.set_acme(
        "web",
        Acme(
            email="a@example.org",
            http=True,
            dns_server="192.0.2.53:5353",
            dns_zone="apps.example.org",
            dns_key_name="k",
            dns_key_secret=SECRET,
        ),
        "admin",
    )
    k8s.objects["/apis/cert-manager.io/v1"] = {}
    state = await k.lbs.sync("web")
    assert state.web_step == "" and state.acme_state == "registering with Let's Encrypt"
    issuer = k8s.objects["/apis/cert-manager.io/v1/clusterissuers/mcui-letsencrypt"]
    acme = issuer["spec"]["acme"]
    assert acme["server"] == web.ACME_SERVERS["staging"]
    assert acme["privateKeySecretRef"] == {"name": "mcui-letsencrypt-account-staging"}
    dns, http = acme["solvers"]
    assert dns["selector"] == {"dnsZones": ["apps.example.org"]}
    assert dns["dns01"]["rfc2136"]["nameserver"] == "192.0.2.53:5353"
    assert http == {"http01": {"ingress": {"ingressClassName": "traefik"}}}
    secret = k8s.objects["/api/v1/namespaces/cert-manager/secrets/mcui-rfc2136"]
    assert secret["stringData"] == {"secret": SECRET}
    # the account's state: looked at again until ready
    issuer["status"] = {
        "conditions": [{"type": "Ready", "status": "False", "message": "invalidContact"}]
    }
    state = await k.lbs.sync("web")
    assert state.acme_state == "invalidContact"
    issuer = k8s.objects[
        "/apis/cert-manager.io/v1/clusterissuers/mcui-letsencrypt"
    ]  # applied again
    issuer["status"] = {"conditions": [{"type": "Ready", "status": "True"}]}
    state = await k.lbs.sync("web")
    assert state.acme_state == ""
    assert (await k.status("web"))["acme_state"] in ("", "invalidContact")
    del k8s.objects["/apis/cert-manager.io/v1/clusterissuers/mcui-letsencrypt"]
    assert await web.acme_state(k.stacks.client("web")) == "not set up yet"
    # an app's certificate: why it isn't ready, the most telling reason first
    app = AppSpec(
        "shop", "wiki", "x", ports=[Port(80, host="wiki.apps.example.org")], tls="letsencrypt"
    )
    await k.stacks.deploy("web", app, {}, "admin")
    assert (await k.stacks.app("web", "shop", "wiki"))["certificate"] == "being requested"
    cert = "/apis/cert-manager.io/v1/namespaces/shop/certificates/wiki-tls"
    k8s.objects[cert] = {
        "status": {"conditions": [{"type": "Ready", "status": "False", "reason": "DoesNotExist"}]}
    }
    assert (await k.stacks.app("web", "shop", "wiki"))["certificate"] == "being issued"
    acme_ns = "/apis/acme.cert-manager.io/v1/namespaces/shop"
    cm_ns = "/apis/cert-manager.io/v1/namespaces/shop"
    k8s.objects[f"{cm_ns}/certificaterequests/wiki-tls-1"] = {
        "metadata": {
            "name": "wiki-tls-1",
            "annotations": {"cert-manager.io/certificate-name": "wiki-tls"},
        }
    }
    k8s.objects[f"{cm_ns}/certificaterequests/wiki-tls-b-1"] = {  # app wiki-tls-b's
        "metadata": {
            "name": "wiki-tls-b-1",
            "annotations": {"cert-manager.io/certificate-name": "wiki-tls-b-tls"},
        }
    }
    k8s.objects[f"{acme_ns}/orders/wiki-tls-1-2"] = {
        "metadata": {
            "name": "wiki-tls-1-2",
            "ownerReferences": [{"name": "wiki-tls-1"}],
            "creationTimestamp": "2026-11-29T10:00:00Z",
        },
        "status": {"state": "pending"},
    }
    k8s.objects[f"{acme_ns}/challenges/wiki-tls-1-2-3"] = {
        "metadata": {
            "name": "wiki-tls-1-2-3",
            "ownerReferences": [{"name": "wiki-tls-1-2"}],
            "creationTimestamp": "2026-11-29T10:00:01Z",
        },
        "spec": {"dnsName": "wiki.apps.example.org", "type": "DNS-01"},
        "status": {"state": "pending", "reason": "dns: bad key"},
    }
    k8s.objects[f"{acme_ns}/challenges/wiki-tls-b-1-2-3"] = {  # named like ours, not ours
        "metadata": {
            "name": "wiki-tls-b-1-2-3",
            "ownerReferences": [{"name": "wiki-tls-b-1-2"}],
            "creationTimestamp": "2026-11-29T11:00:00Z",
        },
        "status": {"reason": "x"},
    }
    got = (await k.stacks.app("web", "shop", "wiki"))["certificate"]
    assert got == "DNS-01 challenge for wiki.apps.example.org: pending, dns: bad key"
    del k8s.objects[f"{acme_ns}/challenges/wiki-tls-1-2-3"]
    order = k8s.objects[f"{acme_ns}/orders/wiki-tls-1-2"]
    order["status"] = {"state": "errored", "reason": "rejectedIdentifier"}
    got = (await k.stacks.app("web", "shop", "wiki"))["certificate"]
    assert "Let's Encrypt: errored, rejectedIdentifier" in got
    del k8s.objects[f"{acme_ns}/orders/wiki-tls-1-2"]
    k8s.objects[cert]["status"]["conditions"][0].update(
        reason="Failed", message="the issuer isn't ready"
    )
    assert (await k.stacks.app("web", "shop", "wiki"))["certificate"] == "the issuer isn't ready"
    k8s.objects[cert]["status"]["conditions"][0].update(status="True")
    assert (await k.stacks.app("web", "shop", "wiki"))["certificate"] == ""
    k8s.objects[cert]["status"] = {}  # just made: no condition yet
    assert (await k.stacks.app("web", "shop", "wiki"))["certificate"] == "being issued"


async def test_lets_encrypt_routes(svc, k8s):  # noqa: F811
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
        await c.put(f"{base}/cluster/web", json={"enabled": True}, headers=h)
        body = {
            "stack": "shop",
            "name": "wiki",
            "image": "x",
            "tls": "letsencrypt",
            "ports": [{"port": 80, "host": "wiki.apps.example.org"}],
        }
        r = await c.post(f"{base}/apps", json=body, headers=h)
        assert r.status_code == 400 and "no Let's Encrypt" in r.text
        r = await c.put(f"{base}/cluster/acme", json={"email": "nope"}, headers=h)
        assert r.status_code == 400
        dns = {
            "email": "a@example.org",
            "dns_server": "192.0.2.53",
            "dns_zone": "apps.example.org",
            "dns_key_name": "k",
            "dns_key_secret": SECRET,
        }
        assert (await c.put(f"{base}/cluster/acme", json=dns, headers=h)).status_code == 200
        r = await c.post(
            f"{base}/apps",
            json={**body, "ports": [{"port": 80, "host": "wiki.example.org"}]},
            headers=h,
        )
        assert (
            r.status_code == 400
            and "isn't in the DNS zone apps.example.org and HTTP-01 is off" in r.text
        )
        r = await c.post(f"{base}/apps", json=body, headers=h)
        assert r.status_code == 200, r.text
        # the account's trouble shown as the app's certificate's cause
        k.lbs.state("web")  # (made by the pass)
        k.lbs.states.setdefault("web", lbs.State()).acme_state = "invalidContact"
        got = (await c.get(f"{base}/apps/shop/wiki")).json()
        assert got["certificate"] == "the cluster's Let's Encrypt account: invalidContact"
        st = (await c.get(f"{base}/cluster")).json()["cluster"]
        assert st["dns_key_secret_set"] and SECRET not in str(st)


async def test_lets_encrypt_switched_and_off(cluster, k8s):  # noqa: F811
    """Review cases: production reissues staging's certificates; off removes the key and
    the issuer; the CA's download with DNS-01 on; a certificate not read is said."""
    from mcui.experimental.k3s.kube import KubeError
    from mcui.experimental.k3s.service import Acme

    k, _ = cluster
    k._set("web", web=1, ca_domain="lab.internal")
    k8s.objects["/apis/cert-manager.io/v1"] = {}
    k8s.objects["/api/v1/namespaces/cert-manager/secrets/mcui-ca"] = {
        "data": {"ca.crt": base64.b64encode(b"CA").decode()}
    }
    dns = Acme(
        dns_server="192.0.2.53",
        dns_zone="apps.example.org",
        dns_key_name="k",
        dns_key_secret=SECRET,
    )
    await k.set_acme("web", dns, "admin")
    await k.lbs.sync("web")
    chart = k8s.objects["/apis/helm.cattle.io/v1/namespaces/kube-system/helmcharts/cert-manager"]
    assert "--dns01-recursive-nameservers=192.0.2.53:53" in chart["spec"]["valuesContent"]
    k._status.clear()
    assert (await k.status("web"))["web_ready"]  # the key hashed the same both ways
    # an app's certificate from staging, then production: its Secret goes, to be issued again
    k8s.objects["/apis/cert-manager.io/v1/namespaces/shop/certificates/wiki-tls"] = {
        "metadata": {"name": "wiki-tls", "namespace": "shop"},
        "spec": {"secretName": "wiki-tls", "issuerRef": {"name": "mcui-letsencrypt"}},
    }
    k8s.objects["/apis/cert-manager.io/v1/namespaces/shop/certificates/ca-one"] = {
        "metadata": {"name": "ca-one", "namespace": "shop"},
        "spec": {"secretName": "ca-one", "issuerRef": {"name": "mcui-ca"}},
    }
    k8s.objects["/api/v1/namespaces/shop/secrets/wiki-tls"] = {"data": {}}
    k8s.objects["/api/v1/namespaces/shop/secrets/ca-one"] = {"data": {}}
    await k.set_acme(
        "web", Acme(**{**dns.__dict__, "server": "production", "dns_key_secret": ""}), "admin"
    )
    await k.lbs.sync("web")
    assert "/api/v1/namespaces/shop/secrets/wiki-tls" not in k8s.objects
    assert "/api/v1/namespaces/shop/secrets/ca-one" in k8s.objects  # the CA's: not touched
    # off: the key and the issuer go from the cluster, and nothing stale is shown
    k.lbs.states["web"].acme_state = "invalidContact"
    await k.set_acme("web", Acme(), "admin")
    state = await k.lbs.sync("web")
    assert "/api/v1/namespaces/cert-manager/secrets/mcui-rfc2136" not in k8s.objects
    assert "/apis/cert-manager.io/v1/clusterissuers/mcui-letsencrypt" not in k8s.objects
    assert state.acme_state == ""
    # a certificate that can't be read: said, the page still shown
    app = AppSpec("shop", "wiki", "x", ports=[Port(80, host="wiki.lab.internal")], tls="cluster")
    await k.stacks.deploy("web", app, {}, "admin")
    real = k.stacks.client("web").get

    async def flaky(path, **kw):
        if path.endswith("/certificates/wiki-tls"):
            raise KubeError("cert-manager is restarting", 503)
        return await real(path, **kw)

    k.stacks.client("web").get = flaky
    assert (await k.stacks.app("web", "shop", "wiki"))["certificate"].startswith("not read:")
    # with the account refused, only it is looked at again
    k.stacks.client("web").get = real
    await k.set_acme("web", Acme(http=True), "admin")
    await k.lbs.sync("web")
    issuer = k8s.objects["/apis/cert-manager.io/v1/clusterissuers/mcui-letsencrypt"]
    issuer["status"] = {"conditions": [{"type": "Ready", "status": "False", "message": "no"}]}
    k.lbs.states["web"].web_at = 0
    await k.lbs.sync("web")
    before = len(k8s.calls)
    await k.lbs.sync("web")
    applied = [c for c in k8s.calls[before:] if c[0] == "PATCH" and "clusterissuers" in c[1]]
    assert applied == [] and k.lbs.states["web"].acme_state == "no"


# --- the MicroCloud's zone, per-cluster keys, a wildcard (K4b-3) --------------------------


async def test_the_microclouds_zone_and_a_clusters_key(cluster, k8s):  # noqa: F811
    from mcui.experimental.k3s.service import Acme

    k, _ = cluster
    with pytest.raises(Exception, match="has no DNS zone for clusters"):
        await k.set_acme("web", Acme(shared=True), "admin")
    for server, zone, alg, says in (
        ("x y", "k3s.example.org", "hmac-sha256", "isn't a DNS server"),
        ("192.0.2.53", "nope", "hmac-sha256", "isn't a zone"),
        ("192.0.2.53", "k3s.example.org", "md5", "algorithm"),
    ):
        with pytest.raises(Exception, match=says):
            k.set_dns_default(server, zone, alg, "admin")
    k.set_dns_default("192.0.2.53", "K3s.Example.org.", "hmac-sha256", "admin")
    assert k.dns_default()["zone"] == "k3s.example.org"
    await k.set_acme("web", Acme(shared=True, wildcard=True, http=True), "admin")
    row = k.row("web", with_secrets=True)
    assert (row["dns_zone"], row["dns_server"]) == ("dev.k3s.example.org", "192.0.2.53:53")
    key = row["dns_key_name"]
    assert re.fullmatch(r"k3s-dev-[0-9a-f]{6}", key)  # a new key, a new name (review)
    secret = row["dns_key_secret"]
    assert len(base64.b64decode(secret)) == 32 and row["dns_shared"] and row["acme_wildcard"]
    await k.set_acme("web", Acme(shared=True), "admin")  # saved again: the same key
    assert k.row("web", with_secrets=True)["dns_key_secret"] == secret
    lines = k.bind_lines("web")
    assert f'secret "{secret}";' in lines
    assert f"grant {key}. subdomain dev.k3s.example.org. TXT;" in lines
    assert "remove any earlier k3s-dev-* key" in lines
    # another algorithm: a new key (bind9 knows the old one by its algorithm too)
    k.set_dns_default("192.0.2.53", "k3s.example.org", "hmac-sha512", "admin")
    await k.set_acme("web", Acme(shared=True), "admin")
    row2 = k.row("web", with_secrets=True)
    assert row2["dns_key_name"] != key and row2["dns_key_secret"] != secret
    made = [e for e in k.store.audit_entries() if e["action"] == "k3s.dns.key-made"]
    assert made[0]["detail"]["was"] == key  # (newest first)
    # a key of mine: the one made here isn't carried over; nor may it squat the zone
    with pytest.raises(Exception, match="secret"):
        await k.set_acme(
            "web",
            Acme(dns_server="192.0.2.54", dns_zone="mine.example.org", dns_key_name="k"),
            "admin",
        )
    with pytest.raises(Exception, match="is in the MicroCloud's zone"):
        await k.set_acme(
            "web",
            Acme(
                dns_server="192.0.2.54",
                dns_zone="x.k3s.example.org",
                dns_key_name="k",
                dns_key_secret=SECRET,
            ),
            "admin",
        )
    assert 'zone "k3s.example.org"' in lines
    st = await k.status("web")
    assert st["dns_shared_zone"] == "dev.k3s.example.org" and secret not in str(st)
    # another project's cluster of the same name: its subdomain is taken
    k.db.execute("UPDATE exp_k3s_clusters SET project = 'other' WHERE project = 'web'")
    k._insert(
        "web", __import__("tests.experimental.k3s.test_k3s", fromlist=["spec"]).spec(), "admin", 0
    )
    with pytest.raises(Exception, match="is project other's cluster's"):
        await k.set_acme("web", Acme(shared=True), "admin")
    with pytest.raises(Exception, match="doesn't use the MicroCloud's DNS zone"):
        k.bind_lines("web")
    # none set any more
    k.set_dns_default("", "", "hmac-sha256", "admin")
    assert k.dns_default() is None
    lines = k.bind_lines("other")
    assert "subdomain dev.k3s.example.org" in lines and 'zone "k3s.example.org"' in lines


async def test_a_lets_encrypt_wildcard_as_the_default(cluster, k8s):  # noqa: F811
    from mcui.experimental.k3s.service import Acme

    k, _ = cluster
    k._set("web", web=1, ca_domain="lab.internal")
    k8s.objects["/apis/cert-manager.io/v1"] = {}
    k8s.objects["/api/v1/namespaces/cert-manager/secrets/mcui-ca"] = {"data": {"ca.crt": "Q0E="}}
    store = "/apis/traefik.io/v1alpha1/namespaces/kube-system/tlsstores/default"
    await k.lbs.sync("web")
    assert k8s.objects[store]["spec"]["defaultCertificate"]["secretName"] == "mcui-wildcard"
    assert web.default_zone(k.row("web")) == "lab.internal"
    dns = Acme(
        dns_server="192.0.2.53",
        dns_zone="apps.example.org",
        dns_key_name="k",
        dns_key_secret=SECRET,
        wildcard=True,
    )
    await k.set_acme("web", dns, "admin")
    await k.lbs.sync("web")
    state = await k.lbs.sync("web")
    # not issued yet: the CA's stays the default, and the wait is said (review)
    assert k8s.objects[store]["spec"]["defaultCertificate"]["secretName"] == "mcui-wildcard"
    assert state.web_step.startswith("waiting for the wildcard certificate")
    k8s.objects["/api/v1/namespaces/kube-system/secrets/mcui-le-wildcard"] = {"data": {}}
    await k.lbs.sync("web")
    wild = k8s.objects[
        "/apis/cert-manager.io/v1/namespaces/kube-system/certificates/mcui-le-wildcard"
    ]
    assert wild["spec"]["dnsNames"] == ["apps.example.org", "*.apps.example.org"]
    assert wild["spec"]["issuerRef"]["name"] == "mcui-letsencrypt"
    assert k8s.objects[store]["spec"]["defaultCertificate"]["secretName"] == "mcui-le-wildcard"
    assert web.default_zone(k.row("web", with_secrets=True)) == "apps.example.org"
    # off: the CA's wildcard is the default again
    await k.set_acme(
        "web", Acme(**{**dns.__dict__, "wildcard": False, "dns_key_secret": ""}), "admin"
    )
    await k.lbs.sync("web")
    assert (
        "/apis/cert-manager.io/v1/namespaces/kube-system/certificates/mcui-le-wildcard"
        not in k8s.objects
    )
    assert k8s.objects[store]["spec"]["defaultCertificate"]["secretName"] == "mcui-wildcard"
    assert "/api/v1/namespaces/kube-system/secrets/mcui-le-wildcard" not in k8s.objects
    assert web.default_zone({"web": 0}) == ""
    # neither: nothing left to serve (review)
    await k.set_acme("web", Acme(), "admin")
    k._set("web", ca_domain="")
    await k.lbs.sync("web")
    assert store not in k8s.objects
    # apps on the default certificate: its zone can't change under them (review)
    k._set("web", ca_domain="lab.internal")
    k8s.objects["/apis/networking.k8s.io/v1/namespaces/shop/ingresses/wiki.web"] = {
        "metadata": {
            "name": "wiki.web",
            "namespace": "shop",
            "annotations": {"traefik.ingress.kubernetes.io/router.tls": "true"},
        },
        "spec": {"rules": []},
    }
    with pytest.raises(
        Exception,
        match=r"apps use the cluster's default certificate \(\*\.lab\.internal\): shop/wiki\.web",
    ):
        await k.set_acme("web", dns, "admin")
    with pytest.raises(Exception, match="apps use the cluster's default certificate"):
        await k.set_web("web", True, "", "other.internal", "admin")
    assert await web.on_default(k.stacks.client("web")) == ["shop/wiki.web"]


def test_an_app_on_the_clusters_wildcard():
    spec = AppSpec("shop", "wiki", "x", ports=[Port(80, host="wiki.lab.internal")], tls="default")
    main, redirect = apps.ingresses(spec)
    assert "tls" not in main["spec"]  # Traefik's default certificate
    assert main["metadata"]["annotations"]["traefik.ingress.kubernetes.io/router.tls"] == "true"
    assert "cert-manager.io/cluster-issuer" not in main["metadata"]["annotations"]
    assert redirect["metadata"]["name"] == "wiki.redirect"


async def test_routes_for_the_zone_and_wildcards(svc, k8s):  # noqa: F811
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
        assert (await c.get("/api/experimental/k3s/dns")).json() == {"dns": None}
        r = await c.put(
            "/api/experimental/k3s/dns", json={"server": "192.0.2.53", "zone": "x"}, headers=h
        )
        assert r.status_code == 400
        r = await c.put(
            "/api/experimental/k3s/dns",
            json={"server": "192.0.2.53", "zone": "k3s.example.org"},
            headers=h,
        )
        assert r.status_code == 200
        await k.create("web", spec(1), "admin")
        await finish(k)
        k._set("web", kubeconfig=KUBECONFIG)
        assert (await c.get(f"{base}/cluster/bind")).status_code == 404
        r = await c.put(f"{base}/cluster/acme", json={"shared": True, "wildcard": True}, headers=h)
        assert r.status_code == 200, r.text
        r = await c.get(f"{base}/cluster/bind")
        assert re.search(
            r"grant k3s-dev-[0-9a-f]{6}\. subdomain dev\.k3s\.example\.org\. TXT;", r.text
        )
        assert r.headers["cache-control"] == "no-store"
        assert "k3s.dns.key" in [e["action"] for e in svc.store.audit_entries()]
        # an app on the cluster's wildcard: one level under its zone only
        await c.put(f"{base}/cluster/web", json={"enabled": True}, headers=h)
        body = {
            "stack": "shop",
            "name": "wiki",
            "image": "x",
            "tls": "default",
            "ports": [{"port": 80, "host": "a.b.dev.k3s.example.org"}],
        }
        r = await c.post(f"{base}/apps", json=body, headers=h)
        assert r.status_code == 400 and "covers *.dev.k3s.example.org (one level)" in r.text
        r = await c.post(
            f"{base}/apps",
            json={**body, "ports": [{"port": 80, "host": "wiki.dev.k3s.example.org"}]},
            headers=h,
        )
        assert r.status_code == 200, r.text
        # its wildcard can't go while an app is served it (review)
        r = await c.put(f"{base}/cluster/acme", json={}, headers=h)
        assert r.status_code == 400 and "apps use the cluster's default certificate" in r.text
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        assert (await c.get("/api/experimental/k3s/dns")).status_code == 403
        assert (await c.get(f"{base}/cluster/bind")).status_code == 403


async def test_a_shared_cluster_kept_when_the_zone_goes(cluster, k8s):  # noqa: F811
    from mcui.experimental.k3s.service import Acme

    k, _ = cluster
    k.set_dns_default("192.0.2.53", "k3s.example.org", "hmac-sha256", "admin")
    await k.set_acme("web", Acme(shared=True), "admin")
    before = k.row("web", with_secrets=True)
    k.set_dns_default("", "", "hmac-sha256", "admin")
    await k.set_acme("web", Acme(shared=True, email="a@example.org"), "admin")  # e.g. its email
    after = k.row("web", with_secrets=True)
    assert [after[c] for c in ("dns_zone", "dns_key_name", "dns_key_secret")] == [
        before[c] for c in ("dns_zone", "dns_key_name", "dns_key_secret")
    ]
