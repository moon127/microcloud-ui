"""cert-manager's certificates as people need to see them (D102, K4b-4): what each is
waiting on, a hint for the reasons met in practice, and a retry that skips cert-manager's
back-off (an hour after a failure, then two, four...).

The reason shown is the most telling one: the newest challenge's (a DNS update the
server refused, port 80 not reached), else its order's (a name Let's Encrypt won't
issue), else the certificate's own. Requests, orders and challenges are followed by
ownership, never by name.
"""

from __future__ import annotations

import re
from typing import Any

from mcui.experimental.k3s.kube import Kube, KubeError, name

CM = "/apis/cert-manager.io/v1"
ACME = "/apis/acme.cert-manager.io/v1"
WAITING = ("DoesNotExist", "Issuing", "InProgress", "")

# what cert-manager (or the DNS server, or Let's Encrypt) says -> what to look at; the
# first that matches wins. HTTP-01's before the DNS rows: its "connection refused" is
# port 80's, not a DNS server's REFUSED (review), which is matched as the rcode only.
HINTS: list[tuple[str, int, str]] = [
    (
        r"^HTTP-01|Invalid response|timeout during connect",
        re.I,
        "Let's Encrypt (or cert-manager's own check from the cluster) couldn't fetch the "
        "HTTP-01 file: the name's public DNS, port 80 forwarded to the web address, and "
        "from the LAN, hairpin NAT or split DNS",
    ),
    (
        r"bad ?auth|BADSIG|BADKEY|BADTIME|tsig|didn't accept the key",
        re.I,
        "the DNS server doesn't accept the key: its name, secret and algorithm must match "
        "the key block in the server's configuration exactly (Test the key)",
    ),
    (
        r"\bREFUSED\b|\bNOTAUTH\b|\bNOTZONE\b",
        0,
        "the DNS server refused the update: its update-policy doesn't let this key write "
        "here, the zone is frozen, or the update went to the wrong zone (a resolver in "
        "between answered for it: give the cluster the DNS server's own address)",
    ),
    (
        r"i/o timeout|connection refused|no route|network is unreachable|Timeout|timed out"
        r"|couldn't get address|communication with",
        re.I,
        "the DNS server can't be reached from the cluster: its address, port 53 (UDP and "
        "TCP), and anything filtering in between",
    ),
    (
        r"NXDOMAIN|propagation|self check|waiting for dns|Incorrect TXT|No TXT record",
        re.I,
        "the record isn't visible yet: give it a few minutes; a new zone can be cached as "
        "missing by resolvers (its parent SOA's last number, in seconds)",
    ),
    (
        r"rateLimited|too many certificates|rate limit",
        re.I,
        "Let's Encrypt's limits: wait, or use staging while trying things",
    ),
    (
        r"rejectedIdentifier|caa|policy forbids|unsupported",
        re.I,
        "Let's Encrypt won't issue for this name (a private or reserved name, or a CAA "
        "record that doesn't allow it)",
    ),
]


def hint(reason: str) -> str:
    for pattern, flags, says in HINTS:
        if re.search(pattern, reason, flags):
            return says
    return ""


def _ready(cert: dict[str, Any]) -> dict[str, Any] | None:
    conditions = (cert.get("status") or {}).get("conditions") or []
    return next((c for c in conditions if c.get("type") == "Ready"), None)


def _owned(items: list[dict[str, Any]], by: set[str]) -> list[dict[str, Any]]:
    out = [
        x
        for x in items
        if any(o.get("name") in by for o in (x.get("metadata") or {}).get("ownerReferences") or [])
    ]
    return sorted(out, key=lambda x: str((x.get("metadata") or {}).get("creationTimestamp")))


async def _items(k: Kube, path: str) -> list[dict[str, Any]]:
    try:
        return list((await k.get(path)).get("items") or [])
    except KubeError:
        return []  # no ACME here (the cluster's CA only)


async def _chain(
    k: Kube, ns: str, cert: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """A certificate's requests, their orders and those orders' challenges."""
    reqs = [
        r
        for r in await _items(k, f"{CM}/namespaces/{ns}/certificaterequests")
        if ((r.get("metadata") or {}).get("annotations") or {}).get(
            "cert-manager.io/certificate-name"
        )
        == cert
    ]
    orders = _owned(
        await _items(k, f"{ACME}/namespaces/{ns}/orders"), {r["metadata"]["name"] for r in reqs}
    )
    challenges = _owned(
        await _items(k, f"{ACME}/namespaces/{ns}/challenges"),
        {o["metadata"]["name"] for o in orders},
    )
    return reqs, orders, challenges


async def state(k: Kube, ns: str, cert: str, got: dict[str, Any] | None = None) -> str:
    """'' when the certificate is ready, else the most telling reason; never fails the
    page that asks. ``got``: the Certificate, when the caller has it already."""
    ns = name(ns)
    if got is None:
        try:
            got = await k.get(f"{CM}/namespaces/{ns}/certificates/{name(cert, label=False)}")
        except KubeError as e:
            return "being requested" if e.status == 404 else f"not read: {e}"
    ready = _ready(got)
    if ready and ready.get("status") == "True":
        return ""
    _, orders, challenges = await _chain(k, ns, cert)
    for x in reversed(challenges):
        st, sp = x.get("status") or {}, x.get("spec") or {}
        if st.get("reason"):
            head = f"{sp.get('type', '')} challenge for {sp.get('dnsName', '')}: "
            return f"{head}{st.get('state') or 'pending'}, {st['reason']}"
    if orders and (st := orders[-1].get("status") or {}).get("reason"):
        return f"Let's Encrypt: {st.get('state') or 'pending'}, {st['reason']}"
    reason = str((ready or {}).get("reason") or "")
    if reason in WAITING:
        return "being issued"
    return str((ready or {}).get("message") or reason)


async def listed(k: Kube) -> list[dict[str, Any]]:
    """Every certificate cert-manager looks after in the cluster, with its state."""
    out = []
    for c in await _items(k, f"{CM}/certificates"):
        meta, spec = c.get("metadata") or {}, c.get("spec") or {}
        ready = _ready(c)
        ok = bool(ready and ready.get("status") == "True")
        why = "" if ok else await state(k, str(meta.get("namespace")), str(meta.get("name")), c)
        out.append(
            {
                "namespace": meta.get("namespace"),
                "name": meta.get("name"),
                "names": list(spec.get("dnsNames") or []),
                "issuer": (spec.get("issuerRef") or {}).get("name", ""),
                "ready": ok,
                "expires": (c.get("status") or {}).get("notAfter", ""),
                "since": (ready or {}).get("lastTransitionTime", ""),
                "reason": why,
                "hint": hint(why),
                # made again after a retry: by its Ingress, or the app's own (review)
                "retry": remade(c),
            }
        )
    return sorted(out, key=lambda x: (x["ready"], str(x["namespace"]), str(x["name"])))


def remade(cert: dict[str, Any]) -> bool:
    """Is something there to make this Certificate again once it's deleted: its Ingress
    (cert-manager's ingress-shim), or the app (the cluster's wildcard)? One made by
    hand isn't: a retry would delete it for good."""
    meta = cert.get("metadata") or {}
    if (meta.get("namespace"), meta.get("name")) == ("kube-system", "mcui-le-wildcard"):
        return True
    return any(o.get("kind") == "Ingress" for o in meta.get("ownerReferences") or [])


async def retry(k: Kube, ns: str, cert: str) -> list[str]:
    """Start a certificate again now: its in-flight challenges (their clean-up included,
    which can't succeed against a zone or key that's gone), orders and requests go, then
    the Certificate itself, which its Ingress (or the app, for the cluster's wildcard)
    makes again within seconds, with no back-off. Returns what was removed."""
    ns = name(ns)
    path = f"{CM}/namespaces/{ns}/certificates/{name(cert, label=False)}"
    if not remade(await k.get(path)):  # KubeError 404 if there's none
        raise KubeError(
            f"{cert} isn't made by an Ingress or the app: nothing would make it again", 409
        )
    reqs, orders, challenges = await _chain(k, ns, cert)
    gone = []
    for x in challenges:
        path = f"{ACME}/namespaces/{ns}/challenges/{x['metadata']['name']}"
        if (x.get("metadata") or {}).get("finalizers"):
            try:  # its clean-up skipped: a TXT record may be left (the guide says)
                await k.patch(path, {"metadata": {"finalizers": None}})
            except KubeError as e:
                if e.status != 404:  # gone meanwhile (review)
                    raise
        await k.delete(path)
        gone.append(f"challenge {x['metadata']['name']}")
    for kind, items, base in (("order", orders, ACME), ("certificaterequest", reqs, CM)):
        for x in items:
            await k.delete(f"{base}/namespaces/{ns}/{kind}s/{x['metadata']['name']}")
            gone.append(f"{kind} {x['metadata']['name']}")
    await k.delete(f"{CM}/namespaces/{ns}/certificates/{name(cert, label=False)}")
    gone.append(f"certificate {cert}")
    return gone


async def retry_issuer(k: Kube, issuer: str) -> None:
    """Every certificate of ``issuer`` that isn't ready, again now (its settings changed:
    what was stuck on the old zone or key starts afresh)."""
    for c in await _items(k, f"{CM}/certificates"):
        meta, spec = c.get("metadata") or {}, c.get("spec") or {}
        ready = _ready(c)
        if (
            (spec.get("issuerRef") or {}).get("name") == issuer
            and not (ready and ready.get("status") == "True")
            and remade(c)
        ):
            await retry(k, str(meta.get("namespace")), str(meta.get("name")))
