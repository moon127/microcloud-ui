"""Stacks and apps in a cluster (D102, K3a), through its Kubernetes API (``kube``).

Stacks are namespaces the app made (labelled, Pod Security "baseline"): it deploys only
into those, never into ``default`` or one made otherwise, whose labels aren't its to
change. Apps made otherwise are listed, read-only. Secret values are written, never read
back: only their names are shown.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import re
import time
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from typing import Any

from mcui.experimental.k3s import apps, kube
from mcui.experimental.k3s.apps import AppSpec
from mcui.experimental.k3s.kube import Kube, KubeError

MANAGED_SELECTOR = "app.kubernetes.io/managed-by=microcloud-ui"
# Kubernetes' generated name suffixes: no vowels, so "db-backup" isn't one of db's
SUFFIX = "[bcdfghjklmnpqrstvwxz2-9]"
MAX_FOLLOWS = 5  # followed logs per cluster at once
SYSTEM = ("kube-system", "kube-public", "kube-node-lease", "lxd-csi")


class Problem(Exception):
    """Said to the user as it is (a 409, or a 502 when the cluster can't be reached)."""

    def __init__(self, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.status = status


def _ns(stack: str) -> str:
    return f"/api/v1/namespaces/{kube.name(stack, 'stack name')}"


def _deploy_path(stack: str, app: str) -> str:
    return f"/apis/apps/v1/namespaces/{kube.name(stack)}/deployments/{kube.name(app)}"


class Stacks:
    def __init__(
        self,
        kubeconfig: Callable[[str], str],
        audit: Callable[..., None],
        transport: Any = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.kubeconfig = kubeconfig  # project -> the cluster's kubeconfig (or Problem)
        self.audit = audit
        self.transport = transport
        self.clock = clock
        self._clients: dict[str, tuple[str, Kube]] = {}
        self._closing: set[asyncio.Future[None]] = set()
        self._follows: dict[str, int] = {}  # followed logs open, per project

    def _kube(self, project: str) -> Kube:
        """The project's cluster's client, made once per kubeconfig."""
        text = self.kubeconfig(project)
        key = hashlib.sha256(text.encode()).hexdigest()
        hit = self._clients.get(project)
        if hit and hit[0] == key:
            return hit[1]
        if hit:  # a new cluster, or a new kubeconfig: the old client goes
            self._closing.add(asyncio.ensure_future(hit[1].aclose()))
        client = Kube(kube.credentials(text), transport=self.transport)
        self._clients[project] = (key, client)
        return client

    async def forget(self, project: str) -> None:
        """The cluster is gone: close its client."""
        hit = self._clients.pop(project, None)
        if hit:
            await hit[1].aclose()

    async def _call(self, project: str, fn: Callable[[Kube], Any]) -> Any:
        """``fn(client)``, its KubeError said plainly: unreachable is a 502 that says how
        to fix it."""
        k = self._kube(project)
        try:
            return await fn(k)
        except KubeError as e:
            if e.status == 0:
                raise Problem(
                    f"the cluster's API at {k.server} can't be reached from the app ({e}). "
                    "Give the cluster an API address (a load balancer), or route its "
                    "network to the app",
                    502,
                ) from e
            status = {400: 400, 404: 404, 409: 409, 413: 413, 422: 409}.get(e.status, 502)
            raise Problem(str(e), status) from e

    async def aclose(self) -> None:
        for _, client in self._clients.values():
            await client.aclose()
        self._clients.clear()

    # --- looking ----------------------------------------------------------------------

    async def stacks(self, project: str) -> list[dict[str, Any]]:
        """The app's stacks, and the cluster's other namespaces (not the system ones)."""

        async def go(k: Kube) -> list[dict[str, Any]]:
            nss = (await k.get("/api/v1/namespaces")).get("items") or []
            claims: dict[str, list[str]] = {}
            for c in (await k.get("/api/v1/persistentvolumeclaims")).get("items") or []:
                meta = c.get("metadata") or {}
                claims.setdefault(str(meta.get("namespace")), []).append(str(meta.get("name")))
            out = []
            for ns in nss:
                meta = ns.get("metadata") or {}
                n = str(meta.get("name", ""))
                if n in SYSTEM:
                    continue
                labels = meta.get("labels") or {}
                ours = labels.get("app.kubernetes.io/managed-by") == "microcloud-ui"
                out.append({"name": n, "managed": ours, "claims": sorted(claims.get(n, []))})
            return sorted(out, key=lambda s: (not s["managed"], s["name"]))

        result: list[dict[str, Any]] = await self._call(project, go)
        return result

    async def apps(self, project: str) -> list[dict[str, Any]]:
        """Every Deployment and StatefulSet outside the system namespaces."""

        async def go(k: Kube) -> list[dict[str, Any]]:
            out = []
            for kind, path in (
                ("Deployment", "/apis/apps/v1/deployments"),
                ("StatefulSet", "/apis/apps/v1/statefulsets"),
            ):
                for d in (await k.get(path)).get("items") or []:
                    meta = d.get("metadata") or {}
                    if meta.get("namespace") in SYSTEM:
                        continue
                    out.append(_summary(kind, d))
            return sorted(out, key=lambda a: (a["stack"], a["name"]))

        result: list[dict[str, Any]] = await self._call(project, go)
        return result

    async def app(self, project: str, stack: str, name: str) -> dict[str, Any]:
        """One app: its summary, form (if ours), pods, Service and recent events."""

        _not_system(stack)

        async def go(k: Kube) -> dict[str, Any]:
            d = await k.get(_deploy_path(stack, name))
            pods = (await k.get(f"{_ns(stack)}/pods", labelSelector=_selector(d))).get(
                "items"
            ) or []
            events = (await k.get(f"{_ns(stack)}/events", limit="500")).get("items") or []
            secret_keys: list[str] = []
            form = apps.form_of(d)
            if form and form.get("secret_env"):
                try:
                    s = await k.get(f"{_ns(stack)}/secrets/{kube.name(f'{name}-env', label=False)}")
                    secret_keys = sorted((s.get("data") or {}).keys())  # names only
                except KubeError as e:
                    if e.status != 404:
                        raise
            return {
                **_summary("Deployment", d),
                "form": form,
                "secret_keys_set": secret_keys,
                "pods": sorted([_pod(p) for p in pods], key=lambda p: p["name"]),
                # the Deployment's, its ReplicaSets' (name-<hash>) and pods'
                "events": [_event(e) for e in sorted(events, key=_event_time) if _about(e, name)][
                    -50:
                ],
            }

        result: dict[str, Any] = await self._call(project, go)
        return result

    async def _app_pod(self, k: Kube, stack: str, app: str, pod: str) -> None:
        """``pod`` is one of ``app``'s: a viewer reads an app's logs, not any pod's."""
        _not_system(stack)
        d = await k.get(_deploy_path(stack, app))
        p = await k.get(f"{_ns(stack)}/pods/{kube.name(pod, 'pod', label=False)}")
        want = ((d.get("spec") or {}).get("selector") or {}).get("matchLabels") or {}
        have = (p.get("metadata") or {}).get("labels") or {}
        if not want or any(have.get(a) != b for a, b in want.items()):
            raise KubeError(f"{pod} isn't one of {app}'s pods", 404)

    async def logs(
        self, project: str, stack: str, app: str, pod: str, container: str = "", tail: int = 500
    ) -> str:
        async def go(k: Kube) -> str:
            await self._app_pod(k, stack, app, pod)
            return await k.logs(stack, pod, container, tail=tail)

        result: str = await self._call(project, go)
        return result

    async def check_follow(self, project: str, stack: str, app: str, pod: str) -> None:
        async def go(k: Kube) -> None:
            await self._app_pod(k, stack, app, pod)

        await self._call(project, go)

    @contextlib.asynccontextmanager
    async def follow_slot(self, project: str) -> AsyncIterator[None]:
        """At most ``MAX_FOLLOWS`` followed logs per cluster: each holds a connection for
        up to ten minutes, and the client's pool is shared (D102 review)."""
        if self._follows.get(project, 0) >= MAX_FOLLOWS:
            raise Problem(f"{MAX_FOLLOWS} logs are being followed already: stop one", 429)
        self._follows[project] = self._follows.get(project, 0) + 1
        try:
            yield
        finally:
            self._follows[project] -= 1

    async def follow(
        self, project: str, stack: str, pod: str, container: str = ""
    ) -> AsyncGenerator[bytes]:
        k = self._kube(project)
        async for chunk in k.follow(stack, pod, container):
            yield chunk

    async def stack_secret_keys(self, project: str, stack: str) -> list[str]:
        async def go(k: Kube) -> list[str]:
            try:
                s = await k.get(f"{_ns(stack)}/secrets/{apps.STACK_SECRET}")
            except KubeError as e:
                if e.status == 404:
                    return []
                raise
            return sorted((s.get("data") or {}).keys())

        result: list[str] = await self._call(project, go)
        return result

    # --- changing ---------------------------------------------------------------------

    async def _our_stack(self, k: Kube, stack: str, *, create: bool) -> None:
        """The stack exists and is ours, or (``create``) is made; never someone else's."""
        try:
            ns = await k.get(_ns(stack))
        except KubeError as e:
            if e.status != 404 or not create:
                raise
            try:  # created, not applied: one made meanwhile is a 409, never taken over
                await k.create("/api/v1/namespaces", apps.namespace(stack))
                return
            except KubeError as e2:
                if e2.status != 409:
                    raise
                ns = await k.get(_ns(stack))
        if (ns.get("status") or {}).get("phase") == "Terminating":
            raise KubeError(f"stack {stack} is still being deleted: wait a little", 409)
        labels = (ns.get("metadata") or {}).get("labels") or {}
        if labels.get("app.kubernetes.io/managed-by") != "microcloud-ui":
            raise KubeError(
                f"namespace {stack} wasn't made by microcloud-ui: deploy into a stack of "
                "its own (so Pod Security applies)",
                409,
            )

    async def deploy(
        self, project: str, spec: AppSpec, secret_values: dict[str, str], user: str
    ) -> None:
        """A new app (Edit is K3b): its stack if new, claim, secret values, Deployment and
        Service."""
        try:
            apps.check(spec, secret_values)
        except ValueError as e:
            raise Problem(str(e), 400) from e

        async def go(k: Kube) -> None:
            await self._our_stack(k, spec.stack, create=True)
            try:
                await k.get(_deploy_path(spec.stack, spec.name))
            except KubeError as e:
                if e.status != 404:
                    raise
            else:
                raise KubeError(f"{spec.stack} has an app {spec.name} already", 409)
            # created, not applied, so two at once can't both win (D102 review)
            try:
                await k.create(
                    f"/apis/apps/v1/namespaces/{spec.stack}/deployments", apps.deployment(spec)
                )
            except KubeError as e:
                if e.status == 409:
                    raise KubeError(f"{spec.stack} has an app {spec.name} already", 409) from e
                raise
            if pvc := apps.claim(spec):
                path = f"{_ns(spec.stack)}/persistentvolumeclaims/{apps.claim_name(spec)}"
                await k.apply(path, pvc)
            if spec.secret_env:
                await self._put_secret(
                    k, spec.stack, apps.secret_name(spec), apps.secret(spec, secret_values)
                )
            if svc := apps.service(spec):
                await k.apply(f"{_ns(spec.stack)}/services/{spec.name}", svc)

        await self._call(project, go)
        self.audit(
            user,
            "k3s.app.deploy",
            project,
            detail={"stack": spec.stack, "app": spec.name, "image": spec.image},
        )

    async def _put_secret(self, k: Kube, stack: str, secret: str, obj: dict[str, Any]) -> None:
        """Create the Secret, or merge in only the values given (others kept)."""
        path = f"{_ns(stack)}/secrets/{kube.name(secret, label=False)}"
        try:
            await k.get(path)
        except KubeError as e:
            if e.status != 404:
                raise
            await k.create(f"{_ns(stack)}/secrets", obj)
            return
        if obj["stringData"]:
            await k.patch(path, {"stringData": obj["stringData"]})

    async def set_stack_secrets(
        self, project: str, stack: str, values: dict[str, str], user: str
    ) -> None:
        try:
            obj = apps.stack_secret(stack, values)
        except ValueError as e:
            raise Problem(str(e), 400) from e

        async def go(k: Kube) -> None:
            await self._our_stack(k, stack, create=True)
            await self._put_secret(k, stack, apps.STACK_SECRET, obj)

        await self._call(project, go)
        self.audit(
            user, "k3s.stack.secrets", project, detail={"stack": stack, "keys": sorted(values)}
        )

    async def _ours(self, k: Kube, stack: str, name: str) -> dict[str, Any]:
        d: dict[str, Any] = await k.get(_deploy_path(stack, name))
        labels = (d.get("metadata") or {}).get("labels") or {}
        if labels.get("app.kubernetes.io/managed-by") != "microcloud-ui":
            raise KubeError(f"{name} wasn't deployed by microcloud-ui: change it with kubectl", 409)
        return d

    async def restart(self, project: str, stack: str, name: str, user: str) -> None:
        async def go(k: Kube) -> None:
            await self._ours(k, stack, name)
            stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.clock()))
            patch = {
                "spec": {
                    "template": {
                        "metadata": {"annotations": {"kubectl.kubernetes.io/restartedAt": stamp}}
                    }
                }
            }
            await k.patch(_deploy_path(stack, name), patch)

        await self._call(project, go)
        self.audit(user, "k3s.app.restart", project, detail={"stack": stack, "app": name})

    async def scale(self, project: str, stack: str, name: str, replicas: int, user: str) -> None:
        if not 0 <= replicas <= 20:
            raise Problem("replicas: 0 to 20", 400)

        async def go(k: Kube) -> None:
            d = await self._ours(k, stack, name)
            form = apps.form_of(d) or {}
            vol = form.get("volume") or {}
            if replicas > 1 and vol.get("storage_class") == "ceph":
                raise KubeError("a ceph volume takes one replica; use cephfs to share one", 409)
            await k.patch(_deploy_path(stack, name), {"spec": {"replicas": replicas}})

        await self._call(project, go)
        self.audit(
            user,
            "k3s.app.scale",
            project,
            detail={"stack": stack, "app": name, "replicas": replicas},
        )

    async def delete(
        self, project: str, stack: str, name: str, keep_volume: bool, user: str
    ) -> None:
        async def go(k: Kube) -> None:
            await self._ours(k, stack, name)
            await k.delete(_deploy_path(stack, name))
            await k.delete(f"{_ns(stack)}/services/{kube.name(name)}")
            await k.delete(f"{_ns(stack)}/secrets/{kube.name(f'{name}-env', label=False)}")
            if not keep_volume:
                claim = kube.name(f"{name}-data", label=False)
                await k.delete(f"{_ns(stack)}/persistentvolumeclaims/{claim}")

        await self._call(project, go)
        self.audit(
            user,
            "k3s.app.delete",
            project,
            detail={"stack": stack, "app": name, "keep_volume": keep_volume},
        )

    async def delete_stack(self, project: str, stack: str, with_volumes: bool, user: str) -> None:
        """An empty stack of ours, with its secrets. Its claims go with it, and their LXD
        volumes (the storage classes delete them), so a stack with claims is deleted only
        when asked to (a kept volume isn't lost by a click, D102 review)."""

        async def go(k: Kube) -> list[str]:
            await self._our_stack(k, stack, create=False)
            for path in (
                "/apis/apps/v1/namespaces/{s}/deployments",
                "/apis/apps/v1/namespaces/{s}/statefulsets",
            ):
                if (await k.get(path.format(s=stack))).get("items"):
                    raise KubeError(f"{stack} still has apps: delete them first", 409)
            items = (await k.get(f"{_ns(stack)}/persistentvolumeclaims")).get("items") or []
            names = sorted(str((c.get("metadata") or {}).get("name")) for c in items)
            if names and not with_volumes:
                raise KubeError(
                    f"{stack} keeps volumes ({', '.join(names)}): deleting it deletes them too",
                    409,
                )
            await k.delete(_ns(stack))
            return names

        names = await self._call(project, go)
        self.audit(user, "k3s.stack.delete", project, detail={"stack": stack, "volumes": names})


def _not_system(stack: str) -> None:
    if stack in SYSTEM:
        raise Problem(f"{stack} is the cluster's own, not a stack", 404)


def _selector(d: dict[str, Any]) -> str:
    sel = ((d.get("spec") or {}).get("selector") or {}).get("matchLabels") or {}
    return ",".join(f"{a}={b}" for a, b in sorted(sel.items()))


def _summary(kind: str, d: dict[str, Any]) -> dict[str, Any]:
    meta = d.get("metadata") or {}
    spec = d.get("spec") or {}
    status = d.get("status") or {}
    containers = ((spec.get("template") or {}).get("spec") or {}).get("containers") or []
    labels = meta.get("labels") or {}
    return {
        "kind": kind,
        "stack": meta.get("namespace", ""),
        "name": meta.get("name", ""),
        "images": [c.get("image", "") for c in containers],
        "ports": [p.get("containerPort") for c in containers for p in c.get("ports") or []],
        "replicas": spec.get("replicas", 0),
        "ready": status.get("readyReplicas", 0),
        "updated": status.get("updatedReplicas", 0),
        "managed": labels.get("app.kubernetes.io/managed-by") == "microcloud-ui",
    }


def _pod(p: dict[str, Any]) -> dict[str, Any]:
    meta = p.get("metadata") or {}
    status = p.get("status") or {}
    cs = status.get("containerStatuses") or []
    waiting = [
        (c.get("state") or {}).get("waiting", {}).get("reason", "")
        for c in cs
        if (c.get("state") or {}).get("waiting")
    ]
    return {
        "name": meta.get("name", ""),
        "phase": status.get("phase", ""),
        "reason": waiting[0] if waiting else status.get("reason", ""),
        "ready": all(c.get("ready") for c in cs) if cs else False,
        "restarts": sum(int(c.get("restartCount", 0)) for c in cs),
        "node": (p.get("spec") or {}).get("nodeName", ""),
        "containers": [c.get("name", "") for c in (p.get("spec") or {}).get("containers") or []],
        "started": status.get("startTime", ""),
    }


def _about(e: dict[str, Any], app: str) -> bool:
    """An event of the app's Deployment, a ReplicaSet (``app-<hash>``) or a pod
    (``app-<hash>-<id>``); not of another app whose name starts the same (``app-db``)."""
    obj = str((e.get("involvedObject") or {}).get("name", ""))
    return obj == app or bool(
        re.fullmatch(rf"{re.escape(app)}-{SUFFIX}{{6,10}}(-{SUFFIX}{{5}})?", obj)
    )


def _event_time(e: dict[str, Any]) -> str:
    return str(e.get("lastTimestamp") or e.get("eventTime") or e.get("firstTimestamp") or "")


def _event(e: dict[str, Any]) -> dict[str, Any]:
    return {
        "time": _event_time(e),
        "type": e.get("type", ""),
        "reason": e.get("reason", ""),
        "object": (e.get("involvedObject") or {}).get("name", ""),
        "message": str(e.get("message", ""))[:1000],
        "count": e.get("count", 1),
    }
