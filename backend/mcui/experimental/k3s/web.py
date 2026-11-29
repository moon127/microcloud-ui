"""A cluster's web address and certificates (D102, K4b).

The web address is k3s's own Traefik (its LoadBalancer Service in kube-system) given a
MicroCloud address by the load balancer controller, once the cluster's web is switched on.
Apps' host names are Ingresses through it.

Certificates come from cert-manager, installed with k3s's Helm controller (a HelmChart
object; nothing run on the nodes). The cluster's own CA: a self-signed root that may only
sign names under the domain given (X.509 name constraints: a CA devices trust can't be
used for anyone else's names), an issuer that signs with it, and a wildcard for the
domain that Traefik serves when nothing else matches. People trust the CA's certificate
once (downloaded from the cluster's page) and every certificate it signs is trusted.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from mcui.experimental.k3s.kube import Kube, KubeError

CERT_MANAGER = "v1.21.3"  # pinned; a newer one is a code change (and a test)
CERT_MANAGER_NS = "cert-manager"
CHARTS = "https://charts.jetstack.io"
SYSTEM = "kube-system"
TRAEFIK = "traefik"  # k3s's: its Service, in kube-system
SELF_SIGNED = "mcui-selfsigned"
CA = "mcui-ca"  # the CA's Certificate and Secret (cert-manager's namespace), and its issuer
WILDCARD = "mcui-wildcard"  # in kube-system, served by Traefik by default
REDIRECT = "mcui-redirect"  # a Middleware in kube-system: http to https
REDIRECT_REF = f"{SYSTEM}-{REDIRECT}@kubernetescrd"
CA_YEARS = 10
LABELS = {"app.kubernetes.io/managed-by": "microcloud-ui"}


def domain_ok(domain: str) -> bool:
    """A DNS name of at least two labels, lower-case (the CA's name constraint)."""
    labels = domain.split(".")
    return (
        3 <= len(domain) <= 253
        and len(labels) >= 2
        and not labels[-1].isdigit()  # an address isn't a domain
        and all(
            1 <= len(x) <= 63
            and x[0] != "-"
            and x[-1] != "-"
            and all(c in "0123456789abcdefghijklmnopqrstuvwxyz-" for c in x)
            for x in labels
        )
    )


def host_ok(host: str) -> bool:
    return domain_ok(host)


def under(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def cert_manager_chart() -> dict[str, Any]:
    return {
        "apiVersion": "helm.cattle.io/v1",
        "kind": "HelmChart",
        "metadata": {"name": "cert-manager", "namespace": SYSTEM, "labels": LABELS},
        "spec": {
            "repo": CHARTS,
            "chart": "cert-manager",
            "version": CERT_MANAGER,
            "targetNamespace": CERT_MANAGER_NS,
            "createNamespace": True,
            "valuesContent": "crds:\n  enabled: true\n  keep: true\n",
        },
    }


def redirect() -> dict[str, Any]:
    return {
        "apiVersion": "traefik.io/v1alpha1",
        "kind": "Middleware",
        "metadata": {"name": REDIRECT, "namespace": SYSTEM, "labels": LABELS},
        "spec": {"redirectScheme": {"scheme": "https", "permanent": True}},
    }


def ca_objects(cluster: str, domain: str) -> list[tuple[str, dict[str, Any]]]:
    """(path, object) to apply, in order: the self-signed issuer, the CA, its issuer,
    the wildcard and Traefik's default certificate."""
    cm = "/apis/cert-manager.io/v1"
    return [
        (
            f"{cm}/clusterissuers/{SELF_SIGNED}",
            {
                "apiVersion": "cert-manager.io/v1",
                "kind": "ClusterIssuer",
                "metadata": {"name": SELF_SIGNED, "labels": LABELS},
                "spec": {"selfSigned": {}},
            },
        ),
        (
            f"{cm}/namespaces/{CERT_MANAGER_NS}/certificates/{CA}",
            {
                "apiVersion": "cert-manager.io/v1",
                "kind": "Certificate",
                "metadata": {"name": CA, "namespace": CERT_MANAGER_NS, "labels": LABELS},
                "spec": {
                    "isCA": True,
                    "commonName": f"microcloud-ui {cluster} CA ({domain})",
                    "secretName": CA,
                    "duration": f"{CA_YEARS * 8760}h",
                    "privateKey": {"algorithm": "ECDSA", "size": 256},
                    # names under the domain only, and no IP addresses at all: a DNS
                    # constraint alone leaves them open (RFC 5280; review)
                    "nameConstraints": {
                        "critical": True,
                        "permitted": {"dnsDomains": [domain]},
                        "excluded": {"ipRanges": ["0.0.0.0/0", "::/0"]},
                    },
                    "issuerRef": {"name": SELF_SIGNED, "kind": "ClusterIssuer"},
                },
            },
        ),
        (
            f"{cm}/clusterissuers/{CA}",
            {
                "apiVersion": "cert-manager.io/v1",
                "kind": "ClusterIssuer",
                "metadata": {"name": CA, "labels": LABELS},
                "spec": {"ca": {"secretName": CA}},
            },
        ),
        (
            f"{cm}/namespaces/{SYSTEM}/certificates/{WILDCARD}",
            {
                "apiVersion": "cert-manager.io/v1",
                "kind": "Certificate",
                "metadata": {"name": WILDCARD, "namespace": SYSTEM, "labels": LABELS},
                "spec": {
                    "secretName": WILDCARD,
                    "dnsNames": [domain, f"*.{domain}"],
                    "privateKey": {"algorithm": "ECDSA", "size": 256},
                    "issuerRef": {"name": CA, "kind": "ClusterIssuer"},
                },
            },
        ),
        (
            f"/apis/traefik.io/v1alpha1/namespaces/{SYSTEM}/tlsstores/default",
            {
                "apiVersion": "traefik.io/v1alpha1",
                "kind": "TLSStore",
                "metadata": {"name": "default", "namespace": SYSTEM, "labels": LABELS},
                "spec": {"defaultCertificate": {"secretName": WILDCARD}},
            },
        ),
    ]


def key(row: dict[str, Any]) -> str:
    """What the cluster's web objects follow from: applied again when it changes."""
    raw = json.dumps([row.get("web"), row.get("ca_domain"), CERT_MANAGER])
    return hashlib.sha256(raw.encode()).hexdigest()


async def sync(k: Kube, row: dict[str, Any]) -> str:
    """The cluster's web objects as its settings say; returns where it got to (shown on
    the cluster's page): '' when everything is in place."""
    if not row.get("web"):
        return ""
    await k.apply(
        f"/apis/traefik.io/v1alpha1/namespaces/{SYSTEM}/middlewares/{REDIRECT}", redirect()
    )
    domain = row.get("ca_domain") or ""
    if not domain:
        return ""
    await k.apply(
        f"/apis/helm.cattle.io/v1/namespaces/{SYSTEM}/helmcharts/cert-manager", cert_manager_chart()
    )
    try:
        await k.get("/apis/cert-manager.io/v1")
    except KubeError as e:
        if e.status == 404:
            return f"installing cert-manager {CERT_MANAGER}"
        raise
    for path, obj in ca_objects(str(row.get("name", "")), domain):
        try:
            await k.apply(path, obj)
        except KubeError as e:
            # its webhook answers a little after its API is there
            if "webhook" in str(e) or e.status in (500, 503):
                return f"waiting for cert-manager {CERT_MANAGER} to start"
            raise
    if not await ca_certificate(k):
        return "making the cluster's CA"
    return ""


async def in_use(k: Kube) -> list[str]:
    """The certificates the cluster's CA signs for apps (namespace/name), not its own
    wildcard: [] without cert-manager."""
    try:
        got = await k.get("/apis/cert-manager.io/v1/certificates")
    except KubeError as e:
        if e.status == 404:
            return []
        raise
    out = []
    for c in got.get("items") or []:
        meta, spec = c.get("metadata") or {}, c.get("spec") or {}
        if (spec.get("issuerRef") or {}).get("name") == CA and meta.get("name") != WILDCARD:
            out.append(f"{meta.get('namespace')}/{meta.get('name')}")
    return sorted(out)


async def ca_certificate(k: Kube) -> str:
    """The cluster CA's certificate (PEM), for people to trust; '' if not made yet."""
    try:
        s = await k.get(f"/api/v1/namespaces/{CERT_MANAGER_NS}/secrets/{CA}")
    except KubeError as e:
        if e.status == 404:
            return ""
        raise
    import base64

    data = s.get("data") or {}
    raw = data.get("ca.crt") or data.get("tls.crt") or ""
    return base64.b64decode(raw).decode() if raw else ""
