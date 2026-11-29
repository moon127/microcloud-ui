"""Apps and stacks (D102, K3a): the deploy form as Kubernetes objects. Pure functions.

A stack is a namespace of related apps (a Compose project): Pod Security "baseline"
enforced, so no privileged pods, host paths or host networking. An app is a Deployment,
a Service named after it (so the stack's other apps reach it by name), a Secret for its
secret values, and a claim for its volume. What the app makes carries
``app.kubernetes.io/managed-by: microcloud-ui``, and an app keeps its form (secret values
left out) in an annotation, so Edit can reopen it.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from mcui.experimental.k3s.kube import name

MANAGED = {"app.kubernetes.io/managed-by": "microcloud-ui"}
SPEC_ANNOTATION = "microcloud-ui/app"
STACK_SECRET = "stack-secrets"  # noqa: S105 - a Secret's name: values several apps use
ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,127}$")
SECRET_KEY = re.compile(r"^[A-Za-z0-9_.-]{1,253}$")
IMAGE = re.compile(r"^[a-z0-9][a-z0-9._/:@-]{0,254}$", re.I)
CPU = re.compile(r"^[0-9]+(\.[0-9]+)?m?$")  # cores, or millicores: 500m
MEMORY = re.compile(r"^[0-9]+(\.[0-9]+)?(Ki|Mi|Gi|Ti|k|M|G|T)?$")  # 256Mi, 1G
MAX_APP_NAME = 40  # its pods' names (+ 2 generated suffixes) stay whole, so events match
CLASSES = ("ceph", "cephfs")


@dataclass
class Port:
    port: int
    protocol: str = "TCP"
    name: str = ""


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


@dataclass
class Check:
    """A health check: an HTTP path on a port, or a TCP port."""

    kind: str  # "http" | "tcp"
    port: int
    path: str = "/"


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


def check(spec: AppSpec, secret_values: dict[str, str]) -> None:
    """Refuse what Kubernetes would, or what the app doesn't allow, before anything is sent;
    ValueError says why."""
    name(spec.stack, "stack name")
    name(spec.name, "app name")
    if len(spec.name) > MAX_APP_NAME:
        raise ValueError(f"an app's name is at most {MAX_APP_NAME} characters")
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
    if v := spec.volume:
        if v.storage_class not in CLASSES:
            raise ValueError(f"storage: {' or '.join(CLASSES)}")
        if not 1 <= v.size_gib <= 4096:
            raise ValueError("a volume is 1 to 4096 GiB")
        if not v.mount_path.startswith("/") or ".." in v.mount_path or "\n" in v.mount_path:
            raise ValueError(f"{v.mount_path!r} isn't a mount path")
        if v.storage_class == "ceph" and spec.replicas > 1:
            # one writer at a time (RBD): several replicas would wait for it forever
            raise ValueError("a ceph volume takes one replica; use cephfs to share one")
    if spec.cpu and not CPU.match(spec.cpu):
        raise ValueError(f"{spec.cpu!r} isn't a CPU amount (e.g. 500m or 1)")
    if spec.memory and not MEMORY.match(spec.memory):
        raise ValueError(f"{spec.memory!r} isn't a memory amount (e.g. 256Mi or 1G)")
    if c := spec.check:
        if c.kind not in ("http", "tcp") or not 1 <= c.port <= 65535:
            raise ValueError("a health check is http or tcp, on a port")
        if c.kind == "http" and not c.path.startswith("/"):
            raise ValueError("a health check's path starts with /")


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


def claim_name(spec: AppSpec) -> str:
    return f"{spec.name}-data"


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


def deployment(spec: AppSpec) -> dict[str, Any]:
    container: dict[str, Any] = {
        "name": spec.name,
        "image": spec.image,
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
        container["livenessProbe"] = {**_probe(spec.check), "initialDelaySeconds": 30}
    pod: dict[str, Any] = {"containers": [container]}
    if spec.volume:
        container["volumeMounts"] = [{"name": "data", "mountPath": spec.volume.mount_path}]
        pod["volumes"] = [
            {"name": "data", "persistentVolumeClaim": {"claimName": claim_name(spec)}}
        ]
    form = {k: v for k, v in asdict(spec).items() if k != "stack"}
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
            "strategy": {"type": "Recreate"}
            if spec.volume and spec.volume.storage_class == "ceph"
            else {"type": "RollingUpdate"},
            "template": {"metadata": {"labels": labels(spec)}, "spec": pod},
        },
    }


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


def claim(spec: AppSpec) -> dict[str, Any] | None:
    if not spec.volume:
        return None
    v = spec.volume
    return {
        "apiVersion": "v1",
        "kind": "PersistentVolumeClaim",
        "metadata": {"name": claim_name(spec), "namespace": spec.stack, "labels": labels(spec)},
        "spec": {
            "accessModes": ["ReadWriteOnce" if v.storage_class == "ceph" else "ReadWriteMany"],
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
