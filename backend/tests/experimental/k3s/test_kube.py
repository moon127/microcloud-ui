"""The Kubernetes API client (D102, K3): the kubeconfig read, TLS pinned to the cluster's
CA with its admin certificate, requests and their errors, logs."""

import base64
import datetime
import json

import httpx
import pytest
import respx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from mcui.experimental.k3s import kube
from mcui.experimental.k3s.kube import Kube, KubeError

API = "https://192.0.2.9:6443"


def _cert(subject, issuer_key, key, ca=False, issuer=None):
    now = datetime.datetime.now(datetime.UTC)
    b = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject)]))
        .issuer_name(issuer or x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject)]))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
    )
    return b.sign(issuer_key, hashes.SHA256())


def make_kubeconfig(server=API):
    """A kubeconfig like k3s's, with a throwaway CA and admin certificate."""
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca = _cert("k3s-server-ca", ca_key, ca_key, ca=True)
    key = ec.generate_private_key(ec.SECP256R1())
    cert = _cert("system:admin", ca_key, key, issuer=ca.subject)

    def b64(data):
        return base64.b64encode(data).decode()

    pem = serialization.Encoding.PEM
    key_pem = key.private_bytes(
        pem, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()
    )
    return (
        "apiVersion: v1\nclusters:\n- cluster:\n"
        f"    certificate-authority-data: {b64(ca.public_bytes(pem))}\n"
        f"    server: {server}\n  name: default\n"
        "users:\n- name: default\n  user:\n"
        f"    client-certificate-data: {b64(cert.public_bytes(pem))}\n"
        f"    client-key-data: {b64(key_pem)}\n"
    )


@pytest.fixture(scope="module")
def kubeconfig():
    return make_kubeconfig()


@pytest.fixture
async def k(kubeconfig):
    client = Kube(kube.credentials(kubeconfig))
    yield client
    await client.aclose()


def test_reading_a_kubeconfig(kubeconfig):
    c = kube.credentials(kubeconfig)
    assert c.server == API and "BEGIN CERTIFICATE" in c.ca and "PRIVATE KEY" in c.key
    with pytest.raises(KubeError, match="no client-key-data"):
        kube.credentials(kubeconfig.replace("client-key-data", "x"))
    with pytest.raises(KubeError, match="isn't https"):
        kube.credentials(kubeconfig.replace(API, "http://192.0.2.9:6443"))
    ctx = kube.tls(c)  # the CA and the client pair load; the key file is gone again
    assert ctx.verify_mode.name == "CERT_REQUIRED" and ctx.check_hostname


def test_names():
    assert kube.name("web-db") == "web-db"
    assert kube.name("web-db-7d4b9c-x2kq", label=False)
    for bad in ("", "Web", "a/b", "../x", "-a", "a" * 64, "a b", "a%2Fb"):
        with pytest.raises(ValueError):
            kube.name(bad)


@respx.mock
async def test_requests_and_errors(k):
    got = respx.get(f"{API}/api/v1/namespaces").mock(
        return_value=httpx.Response(200, json={"items": [{"metadata": {"name": "default"}}]})
    )
    assert (await k.get("/api/v1/namespaces", labelSelector="a=b"))["items"][0]["metadata"]
    assert got.calls.last.request.url.params["labelSelector"] == "a=b"
    respx.get(f"{API}/api/v1/namespaces/nope").mock(
        return_value=httpx.Response(
            404, json={"kind": "Status", "message": 'namespaces "nope" not found'}
        )
    )
    with pytest.raises(KubeError, match='namespaces "nope" not found') as e:
        await k.get("/api/v1/namespaces/nope")
    assert e.value.status == 404
    respx.get(f"{API}/x").mock(return_value=httpx.Response(500, text="oops"))
    with pytest.raises(KubeError, match="HTTP 500"):
        await k.get("/x")
    respx.get(f"{API}/big").mock(return_value=httpx.Response(200, content=b"x" * (9 << 20)))
    with pytest.raises(KubeError, match="over"):
        await k.get("/big")
    respx.get(f"{API}/down").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(KubeError, match="ConnectError"):
        await k.get("/down")
    # a 422's real reason is in its causes (review)
    generic = "the server rejected our request due to an error in our request"
    causes = {"causes": [{"message": "testing value /metadata/resourceVersion failed"}]}
    respx.get(f"{API}/bad").mock(
        return_value=httpx.Response(422, json={"message": generic, "details": causes})
    )
    with pytest.raises(KubeError, match="in our request: testing value"):
        await k.get("/bad")


@respx.mock
async def test_adopt_tries_again_only_when_the_object_changed(k):
    path = "/apis/apps/v1/namespaces/shop/deployments/web"
    fields = [{"manager": "microcloud-ui", "operation": "Update"}]
    versions = iter(["1", "2", "2"])
    respx.get(f"{API}{path}").mock(
        side_effect=lambda r: httpx.Response(
            200, json={"metadata": {"resourceVersion": next(versions), "managedFields": fields}}
        )
    )
    p = respx.patch(f"{API}{path}").mock(return_value=httpx.Response(422, json={"message": "no"}))
    # refused at "1", the object changed ("2"): tried again; refused at "2" unchanged: raised
    with pytest.raises(KubeError, match="no"):
        await k.adopt(path)
    assert p.call_count == 2
    p.mock(return_value=httpx.Response(400, json={"message": "malformed"}))
    versions = iter(["3"])
    with pytest.raises(KubeError, match="malformed"):  # not tried again
        await k.adopt(path)
    assert p.call_count == 3


@respx.mock
async def test_apply_patch_delete(k):
    path = "/apis/apps/v1/namespaces/shop/deployments/web"
    ap = respx.patch(f"{API}{path}").mock(return_value=httpx.Response(200, json={"kind": "D"}))
    await k.apply(path, {"kind": "Deployment"})
    req = ap.calls.last.request
    assert req.headers["content-type"] == "application/apply-patch+yaml"
    assert req.url.params["fieldManager"] == "microcloud-ui" and req.url.params["force"] == "true"
    assert json.loads(req.content) == {"kind": "Deployment"}
    await k.patch(path, {"spec": {"replicas": 2}})
    assert ap.calls.last.request.headers["content-type"] == "application/merge-patch+json"
    respx.post(f"{API}/api/v1/namespaces").mock(return_value=httpx.Response(201, json={}))
    assert await k.create("/api/v1/namespaces", {"metadata": {"name": "shop"}}) == {}
    respx.delete(f"{API}{path}").mock(return_value=httpx.Response(404, json={"message": "gone"}))
    assert await k.delete(path) is None  # already gone
    respx.delete(f"{API}{path}").mock(return_value=httpx.Response(403, json={"message": "no"}))
    with pytest.raises(KubeError, match="no"):
        await k.delete(path)


@respx.mock
async def test_logs(k):
    path = f"{API}/api/v1/namespaces/shop/pods/web-1/log"
    route = respx.get(path).mock(return_value=httpx.Response(200, text="2026 hello\n"))
    assert await k.logs("shop", "web-1", "app", tail=50) == "2026 hello\n"
    p = route.calls.last.request.url.params
    assert p["tailLines"] == "50" and p["container"] == "app" and p["timestamps"] == "true"
    respx.get(path).mock(return_value=httpx.Response(400, json={"message": "not started"}))
    with pytest.raises(KubeError, match="not started"):
        await k.logs("shop", "web-1")
    with pytest.raises(ValueError):
        await k.logs("shop", "../../etc")
    respx.get(path).mock(return_value=httpx.Response(200, content=b"a\n" * 20 + b"b\n"))
    chunks = [c async for c in k.follow("shop", "web-1", since=60)]
    assert b"".join(chunks).endswith(b"b\n")
    assert respx.calls.last.request.url.params["sinceSeconds"] == "60"
    assert respx.calls.last.request.url.params["follow"] == "true"
    respx.get(path).mock(return_value=httpx.Response(404, json={"message": "no pod"}))
    with pytest.raises(KubeError, match="no pod"):
        async for _ in k.follow("shop", "web-1"):
            pass
