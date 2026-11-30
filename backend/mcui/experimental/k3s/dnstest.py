"""Test a cluster's DNS-01 key from inside the cluster, where cert-manager runs (D102,
K4b-4): a short-lived pod asks the DNS server which zone a probe name is in, then sends
one signed update adding and removing a TXT record, as cert-manager would. Run from the
app's host instead, the test went another way to the server and could be answered by a
resolver in between (found live: a router answering LAN DNS); from the cluster it sees
what cert-manager sees.

The pod is Ubuntu's, with dig and nsupdate installed when it starts (the cluster has the
internet access k3s needed), in kube-system, and goes with its key's Secret afterwards.
"""

from __future__ import annotations

import asyncio
import contextlib
import secrets
import time
from typing import Any

from mcui.experimental.k3s import certs
from mcui.experimental.k3s.kube import Kube, KubeError

IMAGE = "ubuntu:24.04"
NS = "kube-system"
# seconds: an image pull and an apt install, then a few DNS round trips (live: 37 s);
# under a reverse proxy's usual 90 s read timeout, as the page waits for it (review)
DEADLINE = 80.0
PULL_FAILED = ("ErrImagePull", "ImagePullBackOff", "InvalidImageName")
STUCK = ("CreateContainerConfigError", "CreateContainerError")
LABEL = "mcui/dns-test"

SCRIPT = r"""set -u
export DEBIAN_FRONTEND=noninteractive
echo "STEP installing"
if ! { apt-get -qq update &&
       apt-get -qq install -y --no-install-recommends bind9-dnsutils; } >/dev/null 2>&1; then
  echo "FAIL it couldn't install dig and nsupdate from Ubuntu's archive"
  exit 0
fi
echo "STEP zone"
D=$(dig +time=5 +tries=2 SOA "$PROBE" @"$HOST" -p "$PORT" 2>&1)
Z=$(printf '%s\n' "$D" | awk '$4=="SOA" && $1 !~ /^;/ {print $1; exit}')
echo "ZONE ${Z%.}"
if [ -z "$Z" ]; then
  W=$(printf '%s\n' "$D" |
      grep -E "^;; (communication|connection)|couldn.t get|no servers|status:" |
      head -3 | tr '\n' ' ')
  echo "FAIL the server named no zone for it ${W}"; exit 0
fi
for A in adding removing; do
  echo "STEP $A"
  if [ "$A" = adding ]; then L="update add $PROBE 60 TXT \"microcloud-ui key test\""
  else L="update delete $PROBE TXT"; fi
  if ! OUT=$(printf 'server %s %s\nzone %s\n%s\nsend\n' "$HOST" "$PORT" "$Z" "$L" |
             nsupdate -t 10 -k /key/key 2>&1); then
    echo "FAIL $(printf '%s' "$OUT" | tr '\n' ' ')"; exit 0
  fi
done
echo "RESULT ok"
"""


def _host_port(server: str) -> tuple[str, str]:
    """``host:port`` or ``[v6]:port`` (as the app stores it)."""
    if server.startswith("["):
        host, _, port = server[1:].partition("]:")
        return host, port or "53"
    host, _, port = server.rpartition(":")
    return host, port or "53"


def objects(
    tag: str, server: str, zone: str, key: str, alg: str, secret: str
) -> tuple[dict[str, Any], dict[str, Any], str]:
    """The key's Secret, the pod, and the probe name."""
    host, port = _host_port(server)
    probe = f"_acme-challenge.mcui-test-{tag}.{zone}"
    labels = {"app.kubernetes.io/managed-by": "microcloud-ui", LABEL: tag}
    keyfile = f'key "{key.rstrip(".")}." {{ algorithm {alg}; secret "{secret}"; }};\n'
    secret_obj = {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": f"mcui-dns-test-{tag}", "namespace": NS, "labels": labels},
        "type": "Opaque",
        "stringData": {"key": keyfile},
    }
    pod = {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": f"mcui-dns-test-{tag}", "namespace": NS, "labels": labels},
        "spec": {
            "restartPolicy": "Never",
            "activeDeadlineSeconds": int(DEADLINE) + 10,  # after the app's own (review)
            "automountServiceAccountToken": False,
            "containers": [
                {
                    "name": "test",
                    "image": IMAGE,
                    "command": ["sh", "-c", SCRIPT],
                    "env": [
                        {"name": "PROBE", "value": probe},
                        {"name": "HOST", "value": host},
                        {"name": "PORT", "value": port},
                    ],
                    "volumeMounts": [{"name": "key", "mountPath": "/key", "readOnly": True}],
                    "resources": {"limits": {"cpu": "500m", "memory": "256Mi"}},
                    # root for apt; no more than that (review)
                    "securityContext": {
                        "allowPrivilegeEscalation": False,
                        "seccompProfile": {"type": "RuntimeDefault"},
                    },
                }
            ],
            "volumes": [{"name": "key", "secret": {"secretName": f"mcui-dns-test-{tag}"}}],
        },
    }
    return secret_obj, pod, probe


# hints for the test's own failures (certs' are for cert-manager's)
MORE = {
    "install": "can the cluster reach Ubuntu's archive (archive.ubuntu.com, or its proxy)?",
    "zone": "is the zone on this server, and is this the server's own address (not a resolver "
    "in between)?",
}
UNREACHABLE = ("communication", "connection", "couldn't get", "no servers", "timed out")


def what_failed(says: str) -> str:
    if "couldn't install" in says:
        return "install"
    if "no zone" in says and not any(u in says for u in UNREACHABLE):
        return "zone"
    return ""


def parse(log: str, probe: str) -> dict[str, Any]:
    """The pod's report (one line each: ZONE, STEP, FAIL or RESULT) as the page shows it."""
    out: dict[str, Any] = {
        "ok": False,
        "zone": "",
        "step": "running the test pod",
        "says": "",
        "hint": "",
    }
    steps = {
        "installing": "installing dig and nsupdate in the test pod",
        "zone": f"asking the server which zone {probe} is in",
    }
    for raw in log.splitlines():
        line = raw.split(" ", 1)[1] if raw[:4].isdigit() and " " in raw else raw  # timestamps
        word, _, rest = line.partition(" ")
        if word == "ZONE":
            out["zone"] = rest.strip()
        elif word == "STEP":
            what = rest.strip()
            out["step"] = steps.get(what, f"{what} a test TXT record, {probe}")
        elif word == "FAIL":
            says = rest.strip()
            if "TSIG" in says or "tsig" in says or "BADKEY" in says or "BADSIG" in says:
                says = f"the server didn't accept the key ({says})"
            out["says"] = says
            out["hint"] = certs.hint(says) or MORE.get(what_failed(says), "")
            if out["step"].startswith("removing"):  # added but not removed: said (review)
                out["hint"] = f"the test record {probe} may be left in the zone"
        elif word == "RESULT" and rest.strip() == "ok":
            out.update(ok=True, step="done", says=f"the key may write TXT records in {out['zone']}")
    if not out["ok"] and not out["says"]:
        out["says"] = "the test pod gave no answer"
    return out


async def test_key(
    k: Kube,
    server: str,
    zone: str,
    key: str,
    alg: str,
    secret: str,
    poll: float = 2.0,
    clock: Any = time.monotonic,
) -> dict[str, Any]:
    """{ok, zone, step, says, hint}: the key tried from inside the cluster."""
    tag = secrets.token_hex(3)
    secret_obj, pod, probe = objects(tag, server, zone, key, alg, secret)
    spath = f"/api/v1/namespaces/{NS}/secrets/{secret_obj['metadata']['name']}"
    ppath = f"/api/v1/namespaces/{NS}/pods/{pod['metadata']['name']}"
    await sweep(k)
    status: dict[str, Any] = {}
    try:
        await k.create(f"/api/v1/namespaces/{NS}/secrets", secret_obj)
        await k.create(f"/api/v1/namespaces/{NS}/pods", pod)
        end = clock() + DEADLINE
        while True:
            got = await k.get(ppath)
            status = got.get("status") or {}
            if status.get("phase") in ("Succeeded", "Failed"):
                break
            for c in status.get("containerStatuses") or []:
                waiting = (c.get("state") or {}).get("waiting") or {}
                why = waiting.get("reason", "")
                if why in PULL_FAILED:
                    return {
                        "ok": False,
                        "zone": "",
                        "step": "starting the test pod",
                        "says": f"its image {IMAGE} can't be pulled ({why})",
                        "hint": "the cluster needs to reach Docker Hub, within its pull limits",
                    }
                if why in STUCK:
                    return {
                        "ok": False,
                        "zone": "",
                        "step": "starting the test pod",
                        "says": f"it couldn't start ({why}: {waiting.get('message', '')})",
                        "hint": "",
                    }
            if clock() > end:
                phase = status.get("phase", "?")
                return {
                    "ok": False,
                    "zone": "",
                    "step": "waiting for the test pod",
                    "says": f"it didn't finish in {int(DEADLINE)} s ({phase})",
                    "hint": "its image may still be pulling, or no node could run it"
                    if phase == "Pending"
                    else "the DNS server may not be answering from the cluster",
                }
            await asyncio.sleep(poll)
        try:
            log = await k.logs(NS, pod["metadata"]["name"], "test", tail=50)
        except KubeError as e:
            log = f"FAIL its log couldn't be read ({e})"
        got = parse(log, probe)
        if status.get("reason") == "DeadlineExceeded" and not got["ok"]:
            got["says"] = f"it didn't finish in {int(DEADLINE)} s"
        return got
    finally:
        # the key's Secret first, shielded: a request cancelled meanwhile (a proxy that
        # gave up) mustn't leave the key in the cluster (review)
        await asyncio.shield(_clean(k, (spath, ppath)))


async def _clean(k: Kube, paths: tuple[str, ...]) -> None:
    for path in paths:
        with contextlib.suppress(Exception):  # each tried; leftovers swept next time
            await k.delete(path)


async def sweep(k: Kube) -> None:
    """Anything an earlier test left (its labels name it), before a new one."""
    for kind in ("pods", "secrets"):
        with contextlib.suppress(Exception):
            got = await k.get(f"/api/v1/namespaces/{NS}/{kind}", labelSelector=LABEL)
            for x in got.get("items") or []:
                await k.delete(f"/api/v1/namespaces/{NS}/{kind}/{x['metadata']['name']}")
