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


def cert_manager_chart(row: dict[str, Any] | None = None) -> dict[str, Any]:
    """cert-manager, its CRDs kept on uninstall. With DNS-01, its checks that a TXT record
    is in place ask the DNS server given, not the zone's public nameservers, which the
    cluster may not reach (a bind9 behind NAT; review)."""
    values = "crds:\n  enabled: true\n  keep: true\n"
    if row is not None and dns_on(row):
        values += (
            "extraArgs:\n  - --dns01-recursive-nameservers-only\n"
            f"  - --dns01-recursive-nameservers={row['dns_server']}\n"
        )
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
            "valuesContent": values,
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


LETSENCRYPT = "mcui-letsencrypt"  # the ACME ClusterIssuer (K4b-2)
LE_WILDCARD = "mcui-le-wildcard"  # *.zone from Let's Encrypt, Traefik's default (K4b-3)
ACCOUNT = "mcui-letsencrypt-account"  # its account key (cert-manager's namespace)
TSIG = "mcui-rfc2136"  # the TSIG key's Secret (cert-manager's namespace)
ACME_SERVERS = {
    "staging": "https://acme-staging-v02.api.letsencrypt.org/directory",
    "production": "https://acme-v02.api.letsencrypt.org/directory",
}
TSIG_ALGORITHMS = {
    "hmac-sha256": "HMACSHA256",
    "hmac-sha512": "HMACSHA512",
    "hmac-sha1": "HMACSHA1",
}


def acme_on(row: dict[str, Any]) -> bool:
    """Let's Encrypt is on with a way to prove names; its email is optional (review)."""
    return bool(row.get("acme_http")) or dns_on(row)


def dns_on(row: dict[str, Any]) -> bool:
    return bool(row.get("dns_server") and row.get("dns_zone") and row.get("dns_key_name"))


def acme_objects(row: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Let's Encrypt (K4b-2): the TSIG key's Secret (with DNS-01) and one ClusterIssuer
    whose solvers are DNS-01 through RFC2136 for names in the zone, and HTTP-01 through
    Traefik for the rest, as switched on."""
    cm = "/apis/cert-manager.io/v1"
    out: list[tuple[str, dict[str, Any]]] = []
    solvers: list[dict[str, Any]] = []
    if dns_on(row):
        out.append(
            (
                f"/api/v1/namespaces/{CERT_MANAGER_NS}/secrets/{TSIG}",
                {
                    "apiVersion": "v1",
                    "kind": "Secret",
                    "metadata": {"name": TSIG, "namespace": CERT_MANAGER_NS, "labels": LABELS},
                    "type": "Opaque",
                    "stringData": {"secret": str(row.get("dns_key_secret") or "")},
                },
            )
        )
        solvers.append(
            {
                "selector": {"dnsZones": [row["dns_zone"]]},
                "dns01": {
                    "rfc2136": {
                        "nameserver": row["dns_server"],
                        "tsigKeyName": row["dns_key_name"],
                        "tsigAlgorithm": TSIG_ALGORITHMS[row.get("dns_key_alg") or "hmac-sha256"],
                        "tsigSecretSecretRef": {"name": TSIG, "key": "secret"},
                    }
                },
            }
        )
    if row.get("acme_http"):
        solvers.append({"http01": {"ingress": {"ingressClassName": "traefik"}}})
    out.append(
        (
            f"{cm}/clusterissuers/{LETSENCRYPT}",
            {
                "apiVersion": "cert-manager.io/v1",
                "kind": "ClusterIssuer",
                "metadata": {"name": LETSENCRYPT, "labels": LABELS},
                "spec": {
                    "acme": {
                        **({"email": row["acme_email"]} if row.get("acme_email") else {}),
                        "server": ACME_SERVERS[row.get("acme_server") or "staging"],
                        # one account per server: staging's key isn't production's
                        "privateKeySecretRef": {
                            "name": f"{ACCOUNT}-{row.get('acme_server') or 'staging'}"
                        },
                        "solvers": solvers,
                    }
                },
            },
        )
    )
    return out


def key(row: dict[str, Any]) -> str:
    """What the cluster's web objects follow from: applied again when it changes (the
    TSIG key by its hash only)."""
    secret = hashlib.sha256(str(row.get("dns_key_secret") or "").encode()).hexdigest()
    raw = json.dumps(
        [
            row.get("web"),
            row.get("ca_domain"),
            CERT_MANAGER,
            [row.get(k) for k in ACME_KEYS],
            secret,
        ]
    )
    return hashlib.sha256(raw.encode()).hexdigest()


ACME_KEYS = (
    "acme_wildcard",
    "dns_shared",
    "acme_email",
    "acme_server",
    "acme_http",
    "dns_server",
    "dns_zone",
    "dns_key_name",
    "dns_key_alg",
)


async def _apply_all(k: Kube, objects: list[tuple[str, dict[str, Any]]]) -> str:
    for path, obj in objects:
        try:
            await k.apply(path, obj)
        except KubeError as e:
            # its webhook answers a little after its API is there
            if "webhook" in str(e) or e.status in (500, 503):
                return f"waiting for cert-manager {CERT_MANAGER} to start"
            raise
    return ""


async def sync(k: Kube, row: dict[str, Any]) -> str:
    """The cluster's web objects as its settings say; returns where it got to (shown on
    the cluster's page): '' when everything is in place."""
    if not row.get("web"):
        return ""
    await k.apply(
        f"/apis/traefik.io/v1alpha1/namespaces/{SYSTEM}/middlewares/{REDIRECT}", redirect()
    )
    domain = row.get("ca_domain") or ""
    acme = acme_on(row)
    cm = "/apis/cert-manager.io/v1"
    if not dns_on(row):  # switched off: its key goes from the cluster too (review)
        await k.delete(f"/api/v1/namespaces/{CERT_MANAGER_NS}/secrets/{TSIG}")
    if not acme:
        await k.delete(f"{cm}/clusterissuers/{LETSENCRYPT}")
    wild = acme and wildcard_on(row)
    if not wild:  # no Let's Encrypt wildcard: nothing left to serve an unrenewed one (review)
        await k.delete(f"{cm}/namespaces/{SYSTEM}/certificates/{LE_WILDCARD}")
        await k.delete(f"/api/v1/namespaces/{SYSTEM}/secrets/{LE_WILDCARD}")
        if not domain:
            await k.delete(STORE)
    if not domain and not acme:
        return ""
    await k.apply(
        f"/apis/helm.cattle.io/v1/namespaces/{SYSTEM}/helmcharts/cert-manager",
        cert_manager_chart(row),
    )
    try:
        await k.get("/apis/cert-manager.io/v1")
    except KubeError as e:
        if e.status == 404:
            return f"installing cert-manager {CERT_MANAGER}"
        raise
    ca = ca_objects(str(row.get("name", "")), domain) if domain else []
    # the default certificate stays the CA's until Let's Encrypt's wildcard exists (review)
    wild_ready = wild and await _exists(k, f"/api/v1/namespaces/{SYSTEM}/secrets/{LE_WILDCARD}")
    if ca and (step := await _apply_all(k, ca[:-1] if wild_ready else ca)):
        return step
    if acme:
        before = await _issuer_server(k)
        if step := await _apply_all(k, acme_objects(row)):
            return step
        if before and before != ACME_SERVERS[row.get("acme_server") or "staging"]:
            await _reissue(k)  # staging's certificates replaced by production's (review)
    if wild:
        cert, store = le_wildcard(row)
        if step := await _apply_all(k, [cert] + ([store] if wild_ready else [])):
            return step
        if not wild_ready:
            return "waiting for the wildcard certificate (its DNS-01 key in bind9?)"
    if domain and not await ca_certificate(k):
        return "making the cluster's CA"
    return ""


STORE = f"/apis/traefik.io/v1alpha1/namespaces/{SYSTEM}/tlsstores/default"


async def _exists(k: Kube, path: str) -> bool:
    try:
        await k.get(path)
    except KubeError as e:
        if e.status == 404:
            return False
        raise
    return True


async def on_default(k: Kube) -> list[str]:
    """Apps served Traefik's default certificate (HTTPS "default", K4b-3): their Ingress
    has TLS on and no certificate of its own."""
    try:
        got = await k.get("/apis/networking.k8s.io/v1/ingresses")
    except KubeError as e:
        if e.status == 404:
            return []
        raise
    out = []
    for i in got.get("items") or []:
        meta, spec = i.get("metadata") or {}, i.get("spec") or {}
        notes = meta.get("annotations") or {}
        if notes.get("traefik.ingress.kubernetes.io/router.tls") == "true" and not spec.get("tls"):
            out.append(f"{meta.get('namespace')}/{meta.get('name')}")
    return sorted(out)


def dns_signature(row: dict[str, Any]) -> str:
    """The DNS-01 settings, hashed (the secret too): a change restarts stuck certificates."""
    keys = ("dns_server", "dns_zone", "dns_key_name", "dns_key_alg", "dns_key_secret")
    raw = json.dumps([row.get(k) for k in keys])
    return hashlib.sha256(raw.encode()).hexdigest()


def wildcard_on(row: dict[str, Any]) -> bool:
    return bool(row.get("acme_wildcard")) and dns_on(row)


def le_wildcard(row: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """A wildcard for the cluster's DNS-01 zone from Let's Encrypt, served by Traefik by
    default: apps' names directly under it need no certificate of their own (K4b-3)."""
    zone = row["dns_zone"]
    return [
        (
            f"/apis/cert-manager.io/v1/namespaces/{SYSTEM}/certificates/{LE_WILDCARD}",
            {
                "apiVersion": "cert-manager.io/v1",
                "kind": "Certificate",
                "metadata": {"name": LE_WILDCARD, "namespace": SYSTEM, "labels": LABELS},
                "spec": {
                    "secretName": LE_WILDCARD,
                    "dnsNames": [zone, f"*.{zone}"],
                    "privateKey": {"algorithm": "ECDSA", "size": 256},
                    "issuerRef": {"name": LETSENCRYPT, "kind": "ClusterIssuer"},
                },
            },
        ),
        (
            f"/apis/traefik.io/v1alpha1/namespaces/{SYSTEM}/tlsstores/default",
            {
                "apiVersion": "traefik.io/v1alpha1",
                "kind": "TLSStore",
                "metadata": {"name": "default", "namespace": SYSTEM, "labels": LABELS},
                "spec": {"defaultCertificate": {"secretName": LE_WILDCARD}},
            },
        ),
    ]


def default_zone(row: dict[str, Any]) -> str:
    """The zone Traefik's default certificate covers (*.zone): Let's Encrypt's wildcard,
    else the cluster CA's; '' without one."""
    if row.get("web") and acme_on(row) and wildcard_on(row):
        return str(row["dns_zone"])
    if row.get("web") and row.get("ca_domain"):
        return str(row["ca_domain"])
    return ""


async def _issuer_server(k: Kube) -> str:
    try:
        issuer = await k.get(f"/apis/cert-manager.io/v1/clusterissuers/{LETSENCRYPT}")
    except KubeError as e:
        if e.status == 404:
            return ""
        raise
    return str(((issuer.get("spec") or {}).get("acme") or {}).get("server") or "")


async def _reissue(k: Kube) -> None:
    """Every certificate from Let's Encrypt issued again: their Secrets deleted, which
    cert-manager answers at once (a server change alone isn't a reason to it)."""
    try:
        got = await k.get("/apis/cert-manager.io/v1/certificates")
    except KubeError as e:
        if e.status == 404:
            return
        raise
    for c in got.get("items") or []:
        meta, spec = c.get("metadata") or {}, c.get("spec") or {}
        if (spec.get("issuerRef") or {}).get("name") == LETSENCRYPT and spec.get("secretName"):
            await k.delete(
                f"/api/v1/namespaces/{meta.get('namespace')}/secrets/{spec['secretName']}"
            )


async def acme_state(k: Kube) -> str:
    """Whether Let's Encrypt took the account: '' when ready, else its condition's
    message (shown on the cluster's page)."""
    try:
        issuer = await k.get(f"/apis/cert-manager.io/v1/clusterissuers/{LETSENCRYPT}")
    except KubeError as e:
        if e.status == 404:
            return "not set up yet"
        raise
    for c in (issuer.get("status") or {}).get("conditions") or []:
        if c.get("type") == "Ready":
            return "" if c.get("status") == "True" else str(c.get("message") or c.get("reason"))
    return "registering with Let's Encrypt"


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
