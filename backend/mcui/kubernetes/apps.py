"""Apps and stacks (D102, K3a): the deploy form as Kubernetes objects. Pure functions.

A stack is a namespace of related apps (a Compose project): Pod Security "baseline"
enforced, so no privileged pods, host paths or host networking. An app is a Deployment,
a Service named after it (so the stack's other apps reach it by name), a Secret for its
secret values, and a claim for its volume. What the app makes carries
``app.kubernetes.io/managed-by: microcloud-ui``, and an app keeps its form (secret values
left out) in an annotation, so Edit can reopen it.
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import serialization

from mcui.kubernetes.kube import name

MANAGED = {"app.kubernetes.io/managed-by": "microcloud-ui"}
SPEC_ANNOTATION = "microcloud-ui/app"
STACK_SECRET = "stack-secrets"  # noqa: S105 - a Secret's name: values several apps use
ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,127}$")
SECRET_KEY = re.compile(r"^[A-Za-z0-9_.-]{1,253}$")
IMAGE = re.compile(r"^[a-z0-9][a-z0-9._/:@-]{0,254}$", re.I)
CPU = re.compile(r"^[0-9]+(\.[0-9]+)?m?$")  # cores, or millicores: 500m
MEMORY = re.compile(r"^[0-9]+(\.[0-9]+)?(Ki|Mi|Gi|Ti|k|M|G|T)?$")  # 256Mi, 1G
MAX_APP_NAME = 40  # its pods' names (+ 2 generated suffixes) stay whole, so events match
CLASSES = ("ceph", "cephfs", "local")  # local: one copy, on the node's member (K5a)
ONE_WRITER = ("ceph", "local")  # ReadWriteOnce: one pod at a time
KINDS = ("deployment", "statefulset", "job", "cronjob")
BATCH = ("job", "cronjob")  # run to the end, once or on a schedule (K5d)
CONCURRENCY = ("forbid", "allow", "replace")  # a scheduled run while the last still runs
RUNS_KEPT = 3  # a CronJob's finished runs kept, each way (succeeded, failed), with logs
MAX_RETRIES = 10
MAX_TIMEOUT_MINUTES = 7 * 24 * 60
# five fields (minute hour day month weekday) or a macro; Kubernetes checks the rest
CRON_FIELD = r"[0-9A-Za-z*?/,-]{1,40}"
CRON_MACRO = r"@(yearly|annually|monthly|weekly|daily|midnight|hourly)"
CRON = re.compile(rf"^({CRON_MACRO}|{CRON_FIELD}(\s+{CRON_FIELD}){{4}})$")
TIME_ZONE = re.compile(r"^[A-Za-z][A-Za-z0-9_+-]{0,40}(/[A-Za-z0-9_+-]{1,40}){0,2}$")


@dataclass
class Port:
    port: int
    protocol: str = "TCP"
    name: str = ""
    public: bool = False  # on a MicroCloud address too (K4a), not only inside the cluster
    host: str = ""  # a web address's host name, through the cluster's Traefik (K4b)


@dataclass
class Env:
    """A plain value, or one from the stack's secrets (``from_secret``: its key)."""

    name: str
    value: str = ""
    from_secret: str = ""  # a stack secret's key


@dataclass
class Volume:
    size_gib: int
    mount_path: str
    storage_class: str = "ceph"
    claim: str = ""  # an existing claim in the stack, instead of a new one (K3b)
    # another claim of the stack (a network share, say) whose files start it: copied in
    # before the app's first start, only while the volume is empty (D116)
    seed: str = ""
    seed_one_writer: bool = False  # the seed is ReadWriteOnce: found when deployed (review)
    # "uid" or "uid:gid": a new volume's top folder made the app's own before it starts,
    # for images that run as a user of their own (Grafana's 472). Only this volume: never
    # a pod-wide fsGroup, which would change files on read-write NFS shares (review, D116)
    owner: str = ""


@dataclass
class Mount:
    """Another claim in the stack, mounted too (K5c): a network share (its media, say),
    or a claim kept from an app deleted earlier."""

    claim: str
    mount_path: str
    read_only: bool = False
    one_writer: bool = False  # ReadWriteOnce: found when deployed; pods replaced, not rolled


@dataclass
class File:
    """A config file, from the app's ConfigMap, mounted at ``path`` (K3b)."""

    path: str
    content: str


@dataclass
class Check:
    """A health check: an HTTP path on a port, or a TCP port."""

    kind: str  # "http" | "tcp"
    port: int
    path: str = "/"
    # also restart the app when it fails (a liveness probe); off: Ready only. Templates
    # are off (owner, 2026-12-21: a probe restarted slow starters part-way)
    restart: bool = True


@dataclass
class AppSpec:
    stack: str
    name: str
    image: str
    replicas: int = 1
    env: list[Env] = field(default_factory=list)
    secret_env: list[str] = field(default_factory=list)  # names; values held apart
    ports: list[Port] = field(default_factory=list)
    volume: Volume | None = None
    cpu: str = ""  # request and limit, e.g. "500m"; "" for none
    memory: str = ""  # e.g. "256Mi"
    command: list[str] = field(default_factory=list)
    args: list[str] = field(default_factory=list)
    check: Check | None = None
    files: list[File] = field(default_factory=list)
    pull: str = ""  # "always" | "if-not-present"; "": by the tag (latest or none: always)
    registry: str = ""  # a private registry's host, its credentials held apart (K3b)
    address: str = ""  # its public ports' address, in a services pool; "": the next free
    kind: str = "deployment"  # or "statefulset": each replica its own volume (K5a)
    mounts: list[Mount] = field(default_factory=list)  # other claims, mounted too (K5c)
    template: str = ""  # "<id>@<version>" of the template that made it, for information
    tls: str = ""  # its host names' HTTPS (K4b): "" none, "cluster" its CA, "upload",
    # "letsencrypt" (K4b-2)
    # a job or a scheduled one (K5d)
    schedule: str = ""  # cron, for a cronjob: "0 3 * * *"
    time_zone: str = ""  # IANA, e.g. Europe/London; "": the nodes' (UTC)
    concurrency: str = "forbid"  # a run due while the last still runs: skipped
    suspend: bool = False  # a cronjob's schedule paused (Run now still works)
    retries: int = 2  # a failed run tried again, in a new pod, this many times
    timeout_minutes: int = 0  # a run stopped after this; 0: none


PULLS = ("", "always", "if-not-present")
ADDRESS_ANNOTATION = "microcloud-ui/address"  # the address a LoadBalancer Service asks for
REGISTRY = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?(:[0-9]{1,5})?$")
MAX_FILES = 20
# seeding a volume (D116): a small image with sh and cp, the same as the debug shell's
SEED_IMAGE = "docker.io/library/busybox:1.37"
# copies only into an empty volume (a new ext4 one holds lost+found), so a restart, an
# edit or a second replica never overwrites what the app has written since. A staging
# folder, moved into place, then a marker: a copy that fails part-way (a full volume, the
# NAS gone) leaves only the staging folder, cleared and tried again on the next start,
# never half a copy taken for the app's files (review). The copied files take the
# volume's owner, as the app finds its own volume (review).
SEED_MARK = ".mcui-seeded"
SEED_SCRIPT = (
    "set -e; cd /target; "
    f"if [ -e {SEED_MARK} ]; then echo 'copied in before: nothing to do'; exit 0; fi; "
    'if [ -n "$(ls -A | grep -vx -e lost+found -e .mcui-seeding)" ]; then '
    "echo 'the volume has files already: left as it is'; exit 0; fi; "
    "rm -rf .mcui-seeding; mkdir .mcui-seeding; cp -a /seed/. .mcui-seeding/; "
    'chown -R "$(stat -c %u:%g .)" .mcui-seeding; '
    # a seed's own lost+found (a claim's filesystem) stays behind: the volume has its own
    "find .mcui-seeding -mindepth 1 -maxdepth 1 ! -name lost+found -exec mv {} . \\; ; "
    "rm -rf .mcui-seeding/lost+found; "
    f"rmdir .mcui-seeding; touch {SEED_MARK}; echo 'copied the seed in'"
)
MAX_MOUNTS = 8
# the form (files included) is kept in an annotation: all of an object's are at most
# 256 KiB, and JSON escaping grows text (D102 review)
MAX_FILES_BYTES = 96 * 1024


def check(spec: AppSpec, secret_values: dict[str, str]) -> None:
    """Refuse what Kubernetes would, or what the app doesn't allow, before anything is sent;
    ValueError says why."""
    name(spec.stack, "stack name")
    name(spec.name, "app name")
    if len(spec.name) > MAX_APP_NAME:
        raise ValueError(f"an app's name is at most {MAX_APP_NAME} characters")
    if spec.name.endswith(PUBLIC):  # another app's public Service's name (review)
        raise ValueError(f"an app's name can't end in {PUBLIC}")
    if spec.name == STACK_SECRET:
        raise ValueError(f"{STACK_SECRET} is the stack's own")
    if not IMAGE.match(spec.image) or ".." in spec.image:
        raise ValueError(f"{spec.image!r} isn't an image reference")
    if not 0 <= spec.replicas <= 20:
        raise ValueError("replicas: 0 to 20")
    seen = set()
    for e in [*spec.env, *(Env(n) for n in spec.secret_env)]:
        if not ENV_NAME.match(e.name):
            raise ValueError(f"{e.name!r} isn't an environment variable name")
        if e.name in seen:
            raise ValueError(f"{e.name} is set twice")
        seen.add(e.name)
        if e.from_secret and not SECRET_KEY.match(e.from_secret):
            raise ValueError(f"{e.from_secret!r} isn't a stack secret's name")
    if set(secret_values) - set(spec.secret_env):
        raise ValueError("a secret value for a variable that isn't listed")
    ports = set()
    for p in spec.ports:
        if not 1 <= p.port <= 65535 or p.protocol not in ("TCP", "UDP"):
            raise ValueError(f"port {p.port}/{p.protocol}: 1 to 65535, TCP or UDP")
        if (p.port, p.protocol) in ports:
            raise ValueError(f"port {p.port}/{p.protocol} twice")
        ports.add((p.port, p.protocol))
        if p.name:
            name(p.name[:15], "port name")
    hosts = [p.host for p in spec.ports if p.host]
    for p in spec.ports:
        if p.host and (p.protocol != "TCP" or p.public):
            raise ValueError(f"port {p.port}: a web address is HTTP, on TCP, not also public")
        if p.host and not _host(p.host):
            raise ValueError(f"{p.host!r} isn't a host name (e.g. wiki.lab.internal)")
    if len(set(hosts)) != len(hosts):
        raise ValueError("a host name twice")
    if spec.tls not in TLS:
        raise ValueError(f"HTTPS: {' or '.join(t or 'none' for t in TLS)}")
    if spec.tls and not hosts:
        raise ValueError("HTTPS is for a web address: give a port a host name")
    if spec.address:
        if not any(p.public for p in spec.ports):
            raise ValueError("an address is for ports on a MicroCloud address: tick one")
        try:
            ipaddress.IPv4Address(spec.address)  # no leading zeros, as LXD's check (review)
        except ValueError:
            raise ValueError(f"{spec.address!r} isn't an IPv4 address") from None
    if spec.kind not in KINDS:
        raise ValueError(f"an app is a {' or a '.join(KINDS)}")
    _check_batch(spec)
    if spec.kind == "statefulset":
        if not spec.volume:
            raise ValueError("a StatefulSet gives each replica its own volume: give it one")
        if spec.volume.claim:
            raise ValueError(
                "a StatefulSet's replicas each get a new volume, not an existing claim"
            )
    if v := spec.volume:
        if v.storage_class not in CLASSES:
            raise ValueError(f"storage: {' or '.join(CLASSES)}")
        if not 1 <= v.size_gib <= 4096:
            raise ValueError("a volume is 1 to 4096 GiB")
        if not v.mount_path.startswith("/") or ".." in v.mount_path or "\n" in v.mount_path:
            raise ValueError(f"{v.mount_path!r} isn't a mount path")
        if v.claim:
            name(v.claim, "claim name", label=False)
        if (v.seed or v.owner) and v.claim:  # an existing claim may be a share (review)
            raise ValueError("only a new volume can start from files or have an owner")
        if v.owner and not re.fullmatch(r"[0-9]{1,5}(:[0-9]{1,5})?", v.owner):
            raise ValueError("a volume's owner: a user id, or uid:gid")
        if v.seed:
            name(v.seed, "claim name", label=False)
            if v.seed == (v.claim or claim_name(spec)) or re.fullmatch(
                rf"data-{re.escape(spec.name)}-[0-9]+", v.seed
            ):  # a StatefulSet's replicas' own claims too (review)
                raise ValueError("a volume can't start from itself")
            if spec.kind in BATCH:
                raise ValueError("a job's volume can't start from another claim")
        # an existing claim's class is the claim's own: checked once it's read (stacks)
        shared = spec.kind == "deployment"
        if v.storage_class in ONE_WRITER and spec.replicas > 1 and not v.claim and shared:
            # one writer at a time (RBD, local): several replicas would wait for it forever
            raise ValueError(
                f"a {v.storage_class} volume takes one replica; use cephfs to share one, or a "
                "StatefulSet for a volume each"
            )
    if spec.cpu and not CPU.match(spec.cpu):
        raise ValueError(f"{spec.cpu!r} isn't a CPU amount (e.g. 500m or 1)")
    if spec.memory and not MEMORY.match(spec.memory):
        raise ValueError(f"{spec.memory!r} isn't a memory amount (e.g. 256Mi or 1G)")
    if len(spec.files) > MAX_FILES:
        raise ValueError(f"at most {MAX_FILES} config files")
    if sum(len(f.content.encode()) for f in spec.files) > MAX_FILES_BYTES:
        raise ValueError(f"config files are at most {MAX_FILES_BYTES // 1024} KiB together")
    paths = {spec.volume.mount_path} if spec.volume else set()
    if spec.template and not re.fullmatch(r"[a-z0-9-]{1,40}@[0-9]{1,6}", spec.template):
        raise ValueError("template: <id>@<version>")
    if len(spec.mounts) > MAX_MOUNTS:
        raise ValueError(f"at most {MAX_MOUNTS} other claims")
    for m in spec.mounts:
        name(m.claim, "claim name", label=False)
        if not m.mount_path.startswith("/") or ".." in m.mount_path or "\n" in m.mount_path:
            raise ValueError(f"{m.mount_path!r} isn't a mount path")
        if m.mount_path in paths:
            raise ValueError(f"{m.mount_path} twice")
        if spec.volume and m.claim in (spec.volume.claim or claim_name(spec),):
            raise ValueError(f"claim {m.claim} twice")
        paths.add(m.mount_path)
    if len({m.claim for m in spec.mounts}) != len(spec.mounts):
        raise ValueError("a claim twice")
    for f in spec.files:
        if not f.path.startswith("/") or f.path.endswith("/") or ".." in f.path or "\n" in f.path:
            raise ValueError(f"{f.path!r} isn't a file path")
        if f.path in paths:
            raise ValueError(f"{f.path} twice")
        paths.add(f.path)
    if spec.pull not in PULLS:
        raise ValueError("pull: always or if-not-present")
    if spec.registry and not REGISTRY.match(spec.registry):
        raise ValueError(f"{spec.registry!r} isn't a registry host")
    if c := spec.check:
        if c.kind not in ("http", "tcp") or not 1 <= c.port <= 65535:
            raise ValueError("a health check is http or tcp, on a port")
        if c.kind == "http" and not c.path.startswith("/"):
            raise ValueError("a health check's path starts with /")


def _check_batch(spec: AppSpec) -> None:
    """A job runs to the end (K5d): one pod at a time, no ports or health check; a
    cronjob also has a schedule."""
    if spec.kind not in BATCH:
        if spec.schedule or spec.time_zone or spec.suspend:
            raise ValueError("a schedule is for a scheduled job")
        return
    if spec.ports:
        raise ValueError("a job has no ports: it runs and ends (deploy an app to serve)")
    if spec.check:
        raise ValueError("a job has no health check")
    if spec.replicas != 1:
        raise ValueError("a job runs one pod at a time")
    if not 0 <= spec.retries <= MAX_RETRIES:
        raise ValueError(f"retries: 0 to {MAX_RETRIES}")
    if not 0 <= spec.timeout_minutes <= MAX_TIMEOUT_MINUTES:
        raise ValueError(f"a time limit is 0 (none) to {MAX_TIMEOUT_MINUTES} minutes (a week)")
    if spec.kind == "job":
        if spec.schedule or spec.time_zone or spec.suspend:
            raise ValueError("a schedule is for a scheduled job")
        return
    if not CRON.match(spec.schedule.strip()):
        raise ValueError(
            f"{spec.schedule!r} isn't a schedule: five fields (minute hour day month "
            "weekday), e.g. 0 3 * * * for 03:00 daily, or @daily"
        )
    if spec.time_zone and not TIME_ZONE.match(spec.time_zone):
        raise ValueError(f"{spec.time_zone!r} isn't a time zone (e.g. Europe/London)")
    if spec.concurrency not in CONCURRENCY:
        raise ValueError(f"overlapping runs: {' or '.join(CONCURRENCY)}")
    v = spec.volume
    if spec.concurrency == "allow" and v and not v.claim and v.storage_class in ONE_WRITER:
        # two runs at once on another node would wait for it (review)
        raise ValueError(f"runs that overlap can't share a {v.storage_class} volume: one writer")


def labels(spec: AppSpec) -> dict[str, str]:
    return {"app.kubernetes.io/name": spec.name, **MANAGED}


def namespace(stack: str) -> dict[str, Any]:
    """A stack: its namespace, with Pod Security "baseline" enforced (D102, apps)."""
    return {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {
            "name": name(stack, "stack name"),
            "labels": {
                **MANAGED,
                "pod-security.kubernetes.io/enforce": "baseline",
                "pod-security.kubernetes.io/enforce-version": "latest",
                "pod-security.kubernetes.io/warn": "baseline",
            },
        },
    }


def secret_name(spec: AppSpec) -> str:
    return f"{spec.name}-env"


def files_name(spec: AppSpec) -> str:
    return f"{spec.name}-files"


def pull_secret_name(spec: AppSpec) -> str:
    return f"{spec.name}-pull"


def claim_name(spec: AppSpec) -> str:
    """The claim it mounts: an existing one named in the form, or its own."""
    if spec.volume and spec.volume.claim:
        return spec.volume.claim
    return f"{spec.name}-data"


def pull_policy(spec: AppSpec) -> str:
    """Always for a moving tag (latest, or none), so a restart pulls it again."""
    if spec.pull:
        return "Always" if spec.pull == "always" else "IfNotPresent"
    tail = spec.image.rsplit("/", 1)[-1]
    if "@" in tail:
        return "IfNotPresent"  # a digest never moves
    tag = tail.split(":", 1)[1] if ":" in tail else ""
    return "Always" if tag in ("", "latest") else "IfNotPresent"


def _env(spec: AppSpec) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for e in spec.env:
        if e.from_secret:
            ref = {"name": STACK_SECRET, "key": e.from_secret}
            out.append({"name": e.name, "valueFrom": {"secretKeyRef": ref}})
        else:
            out.append({"name": e.name, "value": e.value})
    for n in spec.secret_env:
        ref = {"name": secret_name(spec), "key": n}
        out.append({"name": n, "valueFrom": {"secretKeyRef": ref}})
    return out


def _probe(c: Check) -> dict[str, Any]:
    how: dict[str, Any] = (
        {"httpGet": {"path": c.path, "port": c.port}}
        if c.kind == "http"
        else {"tcpSocket": {"port": c.port}}
    )
    return {**how, "periodSeconds": 10, "failureThreshold": 3}


RESTARTED = "kubectl.kubernetes.io/restartedAt"  # as kubectl's rollout restart
FILES_HASH = "microcloud-ui/files"


def deployment(spec: AppSpec, restarted: str = "") -> dict[str, Any]:
    """``restarted``: the pod template's restart stamp, carried over (else an apply would
    drop it and roll the pods), or new when only secret values changed: pods read them,
    and config files (whose hash is on the template too), only when they start."""
    container: dict[str, Any] = {
        "name": spec.name,
        "image": spec.image,
        "imagePullPolicy": pull_policy(spec),
        "env": _env(spec),
        "ports": [
            {
                "containerPort": p.port,
                "protocol": p.protocol,
                **({"name": p.name} if p.name else {}),
            }
            for p in spec.ports
        ],
    }
    if spec.command:
        container["command"] = spec.command
    if spec.args:
        container["args"] = spec.args
    res: dict[str, dict[str, str]] = {}
    for key, q in (("cpu", spec.cpu), ("memory", spec.memory)):
        if q:
            res.setdefault("requests", {})[key] = q
            res.setdefault("limits", {})[key] = q
    if res:
        container["resources"] = res
    if spec.check:
        container["readinessProbe"] = _probe(spec.check)
        if spec.check.restart:
            container["livenessProbe"] = {**_probe(spec.check), "initialDelaySeconds": 30}
    pod: dict[str, Any] = {"containers": [container]}
    mounts: list[dict[str, Any]] = []
    volumes: list[dict[str, Any]] = []
    if spec.volume:
        mounts.append({"name": "data", "mountPath": spec.volume.mount_path})
        volumes.append({"name": "data", "persistentVolumeClaim": {"claimName": claim_name(spec)}})
    for i, m in enumerate(spec.mounts):  # other claims (K5c)
        claim_ref: dict[str, Any] = {"claimName": m.claim}
        if m.read_only:
            claim_ref["readOnly"] = True
        volumes.append({"name": f"mount-{i}", "persistentVolumeClaim": claim_ref})
        mounts.append(
            {
                "name": f"mount-{i}",
                "mountPath": m.mount_path,
                **({"readOnly": True} if m.read_only else {}),
            }
        )
    inits: list[dict[str, Any]] = []
    if spec.volume and spec.volume.owner:  # the app's user owns its own volume (D116)
        inits.append(
            {
                "name": "owner",
                "image": SEED_IMAGE,
                "imagePullPolicy": "IfNotPresent",
                "command": ["chown", spec.volume.owner, "/target"],
                "volumeMounts": [{"name": "data", "mountPath": "/target"}],
            }
        )
    if spec.volume and spec.volume.seed:  # its first files, from another claim (D116)
        volumes.append(
            {
                "name": "seed",
                "persistentVolumeClaim": {"claimName": spec.volume.seed, "readOnly": True},
            }
        )
        inits.append(
            {
                "name": "seed",
                "image": SEED_IMAGE,
                "imagePullPolicy": "IfNotPresent",
                "command": ["sh", "-c", SEED_SCRIPT],
                "volumeMounts": [
                    {"name": "data", "mountPath": "/target"},
                    {"name": "seed", "mountPath": "/seed", "readOnly": True},
                ],
            }
        )
    if inits:  # the owner first: the seed's files then take it too
        pod["initContainers"] = inits
    if spec.files:
        volumes.append({"name": "files", "configMap": {"name": files_name(spec)}})
        mounts += [
            {"name": "files", "mountPath": f.path, "subPath": f"file-{i}", "readOnly": True}
            for i, f in enumerate(spec.files)
        ]
    if mounts:
        container["volumeMounts"] = mounts
        pod["volumes"] = volumes
    if spec.registry:
        pod["imagePullSecrets"] = [{"name": pull_secret_name(spec)}]
    form = {k: v for k, v in asdict(spec).items() if k != "stack"}
    if spec.kind == "statefulset":
        return _statefulset(spec, restarted, pod, form)
    if spec.kind in BATCH:
        return _batch(spec, pod, form)
    return {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {
            "name": spec.name,
            "namespace": spec.stack,
            "labels": labels(spec),
            "annotations": {SPEC_ANNOTATION: json.dumps(form, sort_keys=True)},
        },
        "spec": {
            "replicas": spec.replicas,
            "selector": {"matchLabels": {"app.kubernetes.io/name": spec.name}},
            # one writer: the old pod lets go of the volume before the new one starts
            # a mounted one-writer claim too (K5c review)
            # (one made RollingUpdate keeps the server's rollingUpdate defaults, which
            # Recreate refuses: stacks._apply_workload clears them first, live 2026-12-22)
            "strategy": {"type": "Recreate"}
            if (
                spec.volume
                and (spec.volume.storage_class in ONE_WRITER or spec.volume.seed_one_writer)
            )
            or any(m.one_writer for m in spec.mounts)
            else {"type": "RollingUpdate"},
            "template": {"metadata": _template_meta(spec, restarted), "spec": pod},
        },
    }


def _statefulset(
    spec: AppSpec, restarted: str, pod: dict[str, Any], form: dict[str, Any]
) -> dict[str, Any]:
    """Each replica its own claim (``data-<app>-<n>``) and a stable name
    (``<app>-<n>.<app>-peers``, through its headless Service), spread evenly over the
    nodes: with ``local`` volumes required, as each lives on one member (K5a). Pods start
    in order (OrderedReady, Kubernetes' default: a primary first)."""
    v = spec.volume
    assert v is not None  # noqa: S101 - check() asks for one
    pod = dict(pod)
    pod["volumes"] = [x for x in pod.get("volumes", []) if x["name"] != "data"]
    if not pod["volumes"]:
        del pod["volumes"]
    pod["topologySpreadConstraints"] = [
        {
            "maxSkew": 1,
            "topologyKey": "kubernetes.io/hostname",
            "whenUnsatisfiable": "DoNotSchedule"
            if v.storage_class == "local"
            else "ScheduleAnyway",
            "labelSelector": {"matchLabels": {"app.kubernetes.io/name": spec.name}},
        }
    ]
    return {
        "apiVersion": "apps/v1",
        "kind": "StatefulSet",
        "metadata": {
            "name": spec.name,
            "namespace": spec.stack,
            "labels": labels(spec),
            "annotations": {SPEC_ANNOTATION: json.dumps(form, sort_keys=True)},
        },
        "spec": {
            "replicas": spec.replicas,
            "serviceName": peers_name(spec.name),
            "selector": {"matchLabels": {"app.kubernetes.io/name": spec.name}},
            "updateStrategy": {"type": "RollingUpdate"},
            "persistentVolumeClaimRetentionPolicy": {
                "whenDeleted": "Retain",  # deleting the app asks (its volumes go only then)
                "whenScaled": "Retain",
            },
            "volumeClaimTemplates": [
                {
                    "metadata": {"name": "data", "labels": labels(spec)},
                    "spec": {
                        "accessModes": [_access(v.storage_class)],
                        "storageClassName": v.storage_class,
                        "resources": {"requests": {"storage": f"{v.size_gib}Gi"}},
                    },
                }
            ],
            "template": {"metadata": _template_meta(spec, restarted), "spec": pod},
        },
    }


def _job_spec(spec: AppSpec, pod: dict[str, Any]) -> dict[str, Any]:
    """A run: its pod to the end; a failed one replaced by a new pod (``Never``: each
    attempt's pod and log kept), ``retries`` times."""
    pod = {**pod, "restartPolicy": "Never"}
    out: dict[str, Any] = {
        "backoffLimit": spec.retries,
        "template": {"metadata": _template_meta(spec, ""), "spec": pod},
    }
    if spec.timeout_minutes:
        out["activeDeadlineSeconds"] = spec.timeout_minutes * 60
    return out


def _batch(spec: AppSpec, pod: dict[str, Any], form: dict[str, Any]) -> dict[str, Any]:
    """A Job (runs once, at once) or a CronJob (a Job on a schedule) (K5d). ``suspend``
    on a Job: made without running yet (deploy's first step, as a Deployment's 0
    replicas)."""
    meta = {
        "name": spec.name,
        "namespace": spec.stack,
        "labels": labels(spec),
        "annotations": {SPEC_ANNOTATION: json.dumps(form, sort_keys=True)},
    }
    job = _job_spec(spec, pod)
    if spec.kind == "job":
        return {
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": meta,
            "spec": {**job, "suspend": spec.suspend},
        }
    cron: dict[str, Any] = {
        "schedule": " ".join(spec.schedule.split()),
        "concurrencyPolicy": spec.concurrency.capitalize(),
        "suspend": spec.suspend,
        "successfulJobsHistoryLimit": RUNS_KEPT,
        "failedJobsHistoryLimit": RUNS_KEPT,
        # a run missed (the cluster down) starts late within this, else waits for the next
        "startingDeadlineSeconds": 600,
        "jobTemplate": {"metadata": {"labels": labels(spec)}, "spec": job},
    }
    if spec.time_zone:
        cron["timeZone"] = spec.time_zone
    return {"apiVersion": "batch/v1", "kind": "CronJob", "metadata": meta, "spec": cron}


def _access(storage_class: str) -> str:
    return "ReadWriteOnce" if storage_class in ONE_WRITER else "ReadWriteMany"


WORKLOADS = {  # an app's kind: its API group's path and plural
    "deployment": ("/apis/apps/v1", "deployments"),
    "statefulset": ("/apis/apps/v1", "statefulsets"),
    "job": ("/apis/batch/v1", "jobs"),
    "cronjob": ("/apis/batch/v1", "cronjobs"),
}


def kind_of(kind: str) -> str:
    """A form's kind (``cronjob``) from an object's (``CronJob``) or a form's."""
    k = kind.lower()
    return k if k in WORKLOADS else "deployment"


def workloads_path(stack: str, kind: str) -> str:
    """Where an app of that kind is made."""
    group, plural = WORKLOADS[kind_of(kind)]
    return f"{group}/namespaces/{name(stack)}/{plural}"


def workload_path(stack: str, app: str, kind: str) -> str:
    return f"{workloads_path(stack, kind)}/{name(app)}"


def _template_meta(spec: AppSpec, restarted: str) -> dict[str, Any]:
    meta: dict[str, Any] = {"labels": labels(spec)}
    ann = {}
    if spec.files:
        text = json.dumps([[f.path, f.content] for f in spec.files])
        ann[FILES_HASH] = hashlib.sha256(text.encode()).hexdigest()[:16]
    if restarted:
        ann[RESTARTED] = restarted
    if ann:
        meta["annotations"] = ann
    return meta


def restarted_of(deploy: dict[str, Any]) -> str:
    """The pod template's restart stamp, if any."""
    tmpl = ((deploy.get("spec") or {}).get("template") or {}).get("metadata") or {}
    return str((tmpl.get("annotations") or {}).get(RESTARTED, ""))


def service(spec: AppSpec) -> dict[str, Any] | None:
    """Inside the cluster, by the app's name (K4 exposes it outside)."""
    if not spec.ports:
        return None
    return {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {"name": spec.name, "namespace": spec.stack, "labels": labels(spec)},
        "spec": {
            "type": "ClusterIP",
            "selector": {"app.kubernetes.io/name": spec.name},
            "ports": [
                {
                    "name": p.name or f"{p.protocol.lower()}-{p.port}",
                    "port": p.port,
                    "targetPort": p.port,
                    "protocol": p.protocol,
                }
                for p in spec.ports
            ],
        },
    }


def peers_name(app: str) -> str:
    return f"{app}{PEERS}"


def peers_service(spec: AppSpec) -> dict[str, Any] | None:
    """A StatefulSet's governing Service (K5a): headless, each replica's own name
    (``<app>-<n>.<app>-peers``), ready or not, for replicas to find each other. Clients
    use ``<app>``, a plain Service to ready replicas only (review)."""
    if spec.kind != "statefulset":
        return None
    return {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {
            "name": peers_name(spec.name),
            "namespace": spec.stack,
            "labels": labels(spec),
        },
        "spec": {
            "clusterIP": "None",
            "publishNotReadyAddresses": True,
            "selector": {"app.kubernetes.io/name": spec.name},
            "ports": [
                {
                    "name": p.name or f"{p.protocol.lower()}-{p.port}",
                    "port": p.port,
                    "protocol": p.protocol,
                }
                for p in spec.ports
            ],
        },
    }


PEERS = "-peers"
PUBLIC = "-public"
TLS = ("", "cluster", "upload", "letsencrypt", "default")  # default: Traefik's own
ISSUERS = {"cluster": "mcui-ca", "letsencrypt": "mcui-letsencrypt"}  # cert-manager's
# lower-case labels of at most 63, at most 253 in all, the last not all digits (an IP
# address isn't a host name; the Ingress API refuses one) (review)
HOST = re.compile(
    r"^(?=.{3,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+(?![0-9]+$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$"
)


def _host(host: str) -> bool:
    return bool(HOST.match(host))


def tls_name(app: str) -> str:
    return f"{app}-tls"


def ingress_names(app: str) -> tuple[str, str]:
    """Its Ingress, and the one sending http to https: names with a dot, which an app's
    can't have, so never another app's (K4b)."""
    return f"{app}.web", f"{app}.redirect"


def ingresses(spec: AppSpec) -> list[dict[str, Any]]:
    """Its host names through the cluster's Traefik (K4b): one Ingress for them, on HTTPS
    when it has a certificate (the cluster CA's, through cert-manager, or uploaded), and
    another that sends their http to https; plain http without. [] without any."""
    ports = [p for p in spec.ports if p.host]
    if not ports:
        return []
    main, redirect = ingress_names(spec.name)
    rules = [
        {
            "host": p.host,
            "http": {
                "paths": [
                    {
                        "path": "/",
                        "pathType": "Prefix",
                        "backend": {"service": {"name": spec.name, "port": {"number": p.port}}},
                    }
                ]
            },
        }
        for p in ports
    ]
    hosts = [p.host for p in ports]
    meta = {"namespace": spec.stack, "labels": labels(spec)}
    if not spec.tls:
        notes = {"traefik.ingress.kubernetes.io/router.entrypoints": "web"}
        return [
            {
                "apiVersion": "networking.k8s.io/v1",
                "kind": "Ingress",
                "metadata": {"name": main, "annotations": notes, **meta},
                "spec": {"rules": rules},
            }
        ]
    notes = {
        "traefik.ingress.kubernetes.io/router.entrypoints": "websecure",
        "traefik.ingress.kubernetes.io/router.tls": "true",
    }
    if spec.tls in ISSUERS:
        notes["cert-manager.io/cluster-issuer"] = ISSUERS[spec.tls]
    # the cluster's wildcard (K4b-3): Traefik's default certificate, none of its own
    tls = [] if spec.tls == "default" else [{"hosts": hosts, "secretName": tls_name(spec.name)}]
    return [
        {
            "apiVersion": "networking.k8s.io/v1",
            "kind": "Ingress",
            "metadata": {"name": main, "annotations": notes, **meta},
            "spec": {**({"tls": tls} if tls else {}), "rules": rules},
        },
        {
            "apiVersion": "networking.k8s.io/v1",
            "kind": "Ingress",
            "metadata": {
                "name": redirect,
                "annotations": {
                    "traefik.ingress.kubernetes.io/router.entrypoints": "web",
                    "traefik.ingress.kubernetes.io/router.middlewares": (
                        "kube-system-mcui-redirect@kubernetescrd"
                    ),
                },
                **meta,
            },
            "spec": {"rules": rules},
        },
    ]


def tls_secret(spec: AppSpec, cert: str, key: str) -> dict[str, Any]:
    """An uploaded certificate and key (write-only, as secret values)."""
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": tls_name(spec.name), "namespace": spec.stack, "labels": labels(spec)},
        "type": "kubernetes.io/tls",
        "stringData": {"tls.crt": cert, "tls.key": key},
    }


def check_pem(cert: str, key: str, now: datetime | None = None) -> None:
    """A certificate (chain) and its private key, as PEM, that belong together and are in
    date; ValueError says why not. Traefik would otherwise serve its default quietly
    (review)."""
    if "ENCRYPTED" in key:
        raise ValueError("the key is encrypted: give it without a passphrase")
    try:
        leaf = x509.load_pem_x509_certificates(cert.encode())[0]
    except ValueError:
        raise ValueError("the certificate isn't PEM (-----BEGIN CERTIFICATE-----)") from None
    try:
        private = serialization.load_pem_private_key(key.encode(), password=None)
    except (ValueError, TypeError):
        raise ValueError("the key isn't a PEM private key") from None
    der = serialization.Encoding.DER
    spki = serialization.PublicFormat.SubjectPublicKeyInfo
    if private.public_key().public_bytes(der, spki) != leaf.public_key().public_bytes(der, spki):
        raise ValueError("the key isn't the certificate's (the first in the chain)")
    if leaf.not_valid_after_utc < (now or datetime.now(UTC)):
        raise ValueError(f"the certificate expired on {leaf.not_valid_after_utc:%Y-%m-%d}")


def public_name(app: str) -> str:
    return f"{app}{PUBLIC}"


def public_service(spec: AppSpec) -> dict[str, Any] | None:
    """Its public ports on a MicroCloud address (K4a): a LoadBalancer Service the app's
    controller gives an OVN load balancer; None without any."""
    ports = [p for p in spec.ports if p.public]
    if not ports:
        return None
    meta: dict[str, Any] = {
        "name": public_name(spec.name),
        "namespace": spec.stack,
        "labels": labels(spec),
    }
    if spec.address:
        meta["annotations"] = {ADDRESS_ANNOTATION: spec.address}
    return {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": meta,
        "spec": {
            "type": "LoadBalancer",
            "selector": {"app.kubernetes.io/name": spec.name},
            "ports": [
                {
                    "name": p.name or f"{p.protocol.lower()}-{p.port}",
                    "port": p.port,
                    "targetPort": p.port,
                    "protocol": p.protocol,
                }
                for p in ports
            ],
        },
    }


def claim(spec: AppSpec) -> dict[str, Any] | None:
    """Its own claim; None without a volume, or with an existing claim."""
    if not spec.volume or spec.volume.claim or spec.kind == "statefulset":
        return None  # a StatefulSet's are made from its template, one per replica
    v = spec.volume
    return {
        "apiVersion": "v1",
        "kind": "PersistentVolumeClaim",
        "metadata": {"name": claim_name(spec), "namespace": spec.stack, "labels": labels(spec)},
        "spec": {
            "accessModes": [_access(v.storage_class)],
            "storageClassName": v.storage_class,
            "resources": {"requests": {"storage": f"{v.size_gib}Gi"}},
        },
    }


def secret(spec: AppSpec, values: dict[str, str]) -> dict[str, Any]:
    """The app's secret values, to create the Secret. An existing one is merge-patched
    with only the values given, so a value left empty in the form keeps what's there
    (server-side apply would drop the keys it isn't sent)."""
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": secret_name(spec), "namespace": spec.stack, "labels": labels(spec)},
        "type": "Opaque",
        "stringData": values,
    }


def config_files(spec: AppSpec) -> dict[str, Any] | None:
    if not spec.files:
        return None
    return {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {"name": files_name(spec), "namespace": spec.stack, "labels": labels(spec)},
        "data": {f"file-{i}": f.content for i, f in enumerate(spec.files)},
    }


def pull_secret(spec: AppSpec, username: str, password: str) -> dict[str, Any]:
    """The registry's credentials, as kubelet takes them (dockerconfigjson)."""
    auth = base64.b64encode(f"{username}:{password}".encode()).decode()
    cfg = {"auths": {spec.registry: {"username": username, "password": password, "auth": auth}}}
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {
            "name": pull_secret_name(spec),
            "namespace": spec.stack,
            "labels": labels(spec),
        },
        "type": "kubernetes.io/dockerconfigjson",
        "stringData": {".dockerconfigjson": json.dumps(cfg)},
    }


def stack_secret(stack: str, values: dict[str, str]) -> dict[str, Any]:
    for k in values:
        if not SECRET_KEY.match(k):
            raise ValueError(f"{k!r} isn't a stack secret's name")
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": STACK_SECRET, "namespace": name(stack), "labels": dict(MANAGED)},
        "type": "Opaque",
        "stringData": values,
    }


def form_of(deploy: dict[str, Any]) -> dict[str, Any] | None:
    """The form an app was deployed with, from its annotation; None if not ours."""
    meta = deploy.get("metadata") or {}
    raw = (meta.get("annotations") or {}).get(SPEC_ANNOTATION)
    if not raw:
        return None
    try:
        form = json.loads(raw)
    except ValueError:
        return None
    return form if isinstance(form, dict) else None


def spec_of(stack: str, form: dict[str, Any]) -> AppSpec:
    """The form kept on an app (``form_of``) as a spec again; keys a later version added
    take their defaults."""
    vol = form.get("volume")
    chk = form.get("check")
    return AppSpec(
        stack=stack,
        name=str(form["name"]),
        image=str(form["image"]),
        replicas=int(form.get("replicas", 1)),
        env=[Env(**e) for e in form.get("env") or []],
        secret_env=list(form.get("secret_env") or []),
        ports=[Port(**p) for p in form.get("ports") or []],
        volume=Volume(**vol) if vol else None,
        cpu=str(form.get("cpu", "")),
        memory=str(form.get("memory", "")),
        command=list(form.get("command") or []),
        args=list(form.get("args") or []),
        check=Check(**chk) if chk else None,
        files=[File(**f) for f in form.get("files") or []],
        pull=str(form.get("pull", "")),
        registry=str(form.get("registry", "")),
        address=str(form.get("address", "")),
        kind=str(form.get("kind", "deployment")),
        mounts=[Mount(**m) for m in form.get("mounts") or []],
        template=str(form.get("template", "")),
        tls=str(form.get("tls", "")),
        schedule=str(form.get("schedule", "")),
        time_zone=str(form.get("time_zone", "")),
        concurrency=str(form.get("concurrency", "forbid")),
        suspend=bool(form.get("suspend", False)),
        retries=int(form.get("retries", 2)),
        timeout_minutes=int(form.get("timeout_minutes", 0)),
    )
