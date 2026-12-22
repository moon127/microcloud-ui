"""Stacks and apps in a cluster (D102, K3a), through its Kubernetes API (``kube``).

Stacks are namespaces the app made (labelled, Pod Security "baseline"): it deploys only
into those, never into ``default`` or one made otherwise, whose labels aren't its to
change. Apps made otherwise are listed, read-only. Secret values are written, never read
back: only their names are shown.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import math
import re
import time
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from dataclasses import dataclass, field, replace
from typing import Any

from websockets.asyncio.client import ClientConnection
from websockets.asyncio.client import connect as ws_connect
from websockets.exceptions import InvalidHandshake, InvalidStatus
from websockets.typing import Subprotocol

from mcui.kubernetes import (
    apps,
    capacity,
    certs,
    claimusage,
    helm,
    images,
    kube,
    podshell,
    podusage,
    shares,
    storage,
)
from mcui.kubernetes.apps import AppSpec
from mcui.kubernetes.kube import Kube, KubeError

log = logging.getLogger(__name__)
MANAGED_SELECTOR = "app.kubernetes.io/managed-by=microcloud-ui"
# a debug container that waits for one of these won't start by waiting longer
DEBUG_FAILED = {
    "ErrImagePull",
    "ImagePullBackOff",
    "InvalidImageName",
    "ErrImageNeverPull",
    "CreateContainerConfigError",
    "CreateContainerError",
}
# Kubernetes' generated name suffixes: no vowels, so "db-backup" isn't one of db's
SUFFIX = "[bcdfghjklmnpqrstvwxz2-9]"
MAX_FOLLOWS = 5  # followed logs per cluster at once
SYSTEM = ("kube-system", "kube-public", "kube-node-lease", "lxd-csi", "mcui-users")


class Problem(Exception):
    """Said to the user as it is (a 409, or a 502 when the cluster can't be reached)."""

    def __init__(self, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.status = status


def _ns(stack: str) -> str:
    return f"/api/v1/namespaces/{kube.name(stack, 'stack name')}"


def _deploy_path(stack: str, app: str) -> str:
    return f"/apis/apps/v1/namespaces/{kube.name(stack)}/deployments/{kube.name(app)}"


def _path_of(d: dict[str, Any]) -> str:
    """An app's own path: a Deployment's or a StatefulSet's (K5a)."""
    meta = d.get("metadata") or {}
    return apps.workload_path(str(meta.get("namespace")), str(meta.get("name")), str(d.get("kind")))


KIND_NAMES = {
    "deployment": "Deployment",
    "statefulset": "StatefulSet",
    "job": "Job",
    "cronjob": "CronJob",
}
MANUAL = "cronjob.kubernetes.io/instantiate"  # a run started by hand, as kubectl marks it
RERUN_WAIT = 0.25  # s between looks for a job's last run to go (K5d)
RERUN_TRIES = 40
HELM_WAIT = 2.0  # s between looks for a stack's charts to be uninstalled (K5e)
HELM_TRIES = 30


async def _find(k: Kube, stack: str, name: str) -> dict[str, Any]:
    """An app: its Deployment, else its StatefulSet (K5a), CronJob or Job (K5d); the
    Deployment's 404 if none. A CronJob's runs are Jobs, not apps."""
    first: KubeError | None = None
    for kind in apps.WORKLOADS:
        try:
            got: dict[str, Any] = await k.get(apps.workload_path(stack, name, kind))
        except KubeError as e:
            if e.status != 404:
                raise
            first = first or e
            continue
        if kind == "job" and _cron_run(got):
            continue
        got.setdefault("kind", KIND_NAMES[kind])
        return got
    assert first is not None  # noqa: S101 - every kind looked for
    raise first


def _cron_run(job: dict[str, Any]) -> bool:
    """A Job made by a CronJob (one of its runs), not an app of its own."""
    owners = (job.get("metadata") or {}).get("ownerReferences") or []
    return any(o.get("kind") == "CronJob" for o in owners)


def _pod_spec(d: dict[str, Any]) -> dict[str, Any]:
    """Any kind's pod template's spec: a CronJob's is in its job template."""
    spec = d.get("spec") or {}
    if d.get("kind") == "CronJob":
        spec = (spec.get("jobTemplate") or {}).get("spec") or {}
    out: dict[str, Any] = (spec.get("template") or {}).get("spec") or {}
    return out


def _pod_labels(d: dict[str, Any]) -> dict[str, str]:
    """The labels its pods carry, to find them: the selector's; a CronJob's (it has none)
    from its job template. {} when there are none (never every pod in the stack)."""
    spec = d.get("spec") or {}
    if d.get("kind") == "CronJob":
        tmpl = ((spec.get("jobTemplate") or {}).get("spec") or {}).get("template") or {}
        labels: dict[str, str] = (tmpl.get("metadata") or {}).get("labels") or {}
        return labels
    sel: dict[str, str] = (spec.get("selector") or {}).get("matchLabels") or {}
    return sel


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
        # one share being added to a stack at a time: two at once would remove each
        # other's half-made volume (review)
        self._share_locks: dict[tuple[str, str, str], asyncio.Lock] = {}
        self.changed: Callable[[], None] | None = None  # an app's Services changed (K4a)
        # how full claims are, per project: (read at, what the nodes said) (D112)
        self._claim_use: dict[str, tuple[float, dict[claimusage.Key, dict[str, int]], bool]] = {}
        self._claim_locks: dict[str, asyncio.Lock] = {}  # one read of the nodes at a time

    def client(self, project: str) -> Kube:
        """The project's cluster's client (the load balancer controller's too)."""
        return self._kube(project)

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
        """The cluster is gone: close its client, forget what its nodes said."""
        self._claim_use.pop(project, None)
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

    async def capacity(self, project: str) -> dict[str, Any]:
        """Kubernetes' view of the nodes' room: allocatable against pods' requests and
        limits, and the pods it can't place (K5k)."""

        async def go(k: Kube) -> dict[str, Any]:
            nodes = (await k.get("/api/v1/nodes")).get("items") or []
            pods = await _running_pods(k)
            return capacity.summary(nodes, pods, await _stack_names(k))

        result: dict[str, Any] = await self._call(project, go)
        return result

    async def pod_usage(self, project: str, stack: str = "", app: str = "") -> dict[str, Any]:
        """What each pod uses now, against its requests and limits (K5m): from
        metrics-server; pods named in the app's stacks, summed per namespace elsewhere.
        ``stack`` (and ``app``): only those."""
        if stack:
            _not_system(stack)

        async def go(k: Kube) -> dict[str, Any]:
            base = (
                f"/apis/metrics.k8s.io/v1beta1{'/namespaces/' + kube.name(stack) if stack else ''}"
            )
            try:
                metrics = (await k.get(f"{base}/pods")).get("items") or []
            except KubeError as e:
                if e.status in (404, 503):  # no metrics-server, or not ready yet
                    return {
                        "available": False,
                        "why": "the cluster's metrics-server isn't answering (k3s runs it; "
                        "it needs a minute after the cluster starts)",
                        "rows": [],
                        "more": 0,
                    }
                raise
            pods = await _running_pods(k, stack)
            named = await _stack_names(k)
            return {"available": True, "why": "", **podusage.table(metrics, pods, named, app)}

        result: dict[str, Any] = await self._call(project, go)
        return result

    async def usage_round(self, project: str, rates: podusage.Rates, now: float) -> list[Any]:
        """One read of every node's kubelet resource metrics (K5m): the samples to write."""

        async def go(k: Kube) -> list[Any]:
            nodes = (await k.get("/api/v1/nodes")).get("items") or []
            found: dict[tuple[str, str], dict[str, float]] = {}
            for n in nodes:
                name = str((n.get("metadata") or {}).get("name") or "")
                if not name:
                    continue
                try:
                    text = await k.text(
                        f"/api/v1/nodes/{kube.name(name, label=False)}/proxy/metrics/resource"
                    )
                except (KubeError, ValueError) as e:  # a node down: the others still count
                    log.info("k3s pod usage in %s, node %s: %s", project, name, e)
                    continue
                found.update(podusage.node_samples(text))
            # finished ones too: a run that ended this round keeps its app (review)
            pods = await _running_pods(k, finished=True)
            apps_of = {
                (
                    str((p.get("metadata") or {}).get("namespace")),
                    str((p.get("metadata") or {}).get("name")),
                ): (podusage.app_of(p), podusage.is_run(p))
                for p in pods
            }
            return podusage.samples(project, found, apps_of, await _stack_names(k), rates, now)

        result: list[Any] = await self._call(project, go)
        return result

    async def stacks(self, project: str) -> list[dict[str, Any]]:
        """The app's stacks, and the cluster's other namespaces (not the system ones)."""

        async def go(k: Kube) -> list[dict[str, Any]]:
            nss = (await k.get("/api/v1/namespaces")).get("items") or []
            claims: dict[str, list[str]] = {}
            shared: set[tuple[str, str]] = set()  # network shares: any number of apps (K5c)
            for c in (await k.get("/api/v1/persistentvolumeclaims")).get("items") or []:
                meta = c.get("metadata") or {}
                claims.setdefault(str(meta.get("namespace")), []).append(str(meta.get("name")))
                if shares.is_share(c):
                    shared.add((str(meta.get("namespace")), str(meta.get("name"))))
            out: list[dict[str, Any]] = []
            for ns in nss:
                meta = ns.get("metadata") or {}
                n = str(meta.get("name", ""))
                if n in SYSTEM:
                    continue
                labels = meta.get("labels") or {}
                ours = labels.get("app.kubernetes.io/managed-by") == "microcloud-ui"
                # being deleted: shown so, not offered again (review)
                gone = (ns.get("status") or {}).get("phase") == "Terminating"
                out.append(
                    {
                        "name": n,
                        "managed": ours,
                        "claims": sorted(claims.get(n, [])),
                        "terminating": gone,
                    }
                )
            for st in out:
                if st["managed"] and st["claims"]:
                    used = await self._claim_users(k, st["name"])
                    st["free_claims"] = [
                        c for c in st["claims"] if c not in used or (st["name"], c) in shared
                    ]
                else:
                    st["free_claims"] = list(st["claims"])
            return sorted(out, key=lambda s: (not s["managed"], s["name"]))

        result: list[dict[str, Any]] = await self._call(project, go)
        return result

    async def apps(self, project: str) -> list[dict[str, Any]]:
        """Every Deployment, StatefulSet, CronJob and Job (not a CronJob's runs) outside
        the system namespaces."""

        async def go(k: Kube) -> list[dict[str, Any]]:
            out = []
            for kind, (group, plural) in apps.WORKLOADS.items():
                for d in (await k.get(f"{group}/{plural}")).get("items") or []:
                    meta = d.get("metadata") or {}
                    if meta.get("namespace") in SYSTEM or (kind == "job" and _cron_run(d)):
                        continue
                    d.setdefault("kind", KIND_NAMES[kind])
                    out.append(_summary(KIND_NAMES[kind], d))
            return sorted(out, key=lambda a: (a["stack"], a["name"]))

        result: list[dict[str, Any]] = await self._call(project, go)
        return result

    async def app(self, project: str, stack: str, name: str) -> dict[str, Any]:
        """One app: its summary, form (if ours), pods, Service and recent events."""

        _not_system(stack)

        async def go(k: Kube) -> dict[str, Any]:
            d = await _find(k, stack, name)
            sel = _selector(d)  # none: no pods, not every pod in the stack
            pods = (
                ((await k.get(f"{_ns(stack)}/pods", labelSelector=sel)).get("items") or [])
                if sel
                else []
            )
            runs = await _runs(k, stack, d)
            owned = await _owned(k, stack, d, runs)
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
            # its volume a network share: said as such, not as the form's cephfs (review)
            share = ""
            claim = ((form or {}).get("volume") or {}).get("claim")
            if claim:
                try:
                    pvc = await k.get(
                        f"{_ns(stack)}/persistentvolumeclaims/{kube.name(claim, label=False)}"
                    )
                    if shares.is_share(pvc):
                        anns = (pvc.get("metadata") or {}).get("annotations") or {}
                        share = (
                            f"{shares.is_share(pvc).upper()} share {anns.get(shares.SOURCE, '')}"
                        )
                except (KubeError, ValueError):
                    pass
            public: dict[str, Any] = {}
            try:
                pub = await k.get(f"{_ns(stack)}/services/{apps.public_name(name)}")
            except KubeError as e:
                if e.status != 404:
                    raise
                pub = None
            owner = ((pub or {}).get("metadata") or {}).get("labels") or {}
            if pub and owner.get("app.kubernetes.io/name") == name:
                ingress = ((pub.get("status") or {}).get("loadBalancer") or {}).get("ingress")
                public = {
                    "service": apps.public_name(name),
                    "address": str((ingress or [{}])[0].get("ip") or ""),
                    "ports": [
                        f"{p.get('port')}/{p.get('protocol', 'TCP')}"
                        for p in (pub.get("spec") or {}).get("ports") or []
                    ],
                }
            hosts = [
                {"host": p["host"], "port": p["port"], "https": bool((form or {}).get("tls"))}
                for p in (form or {}).get("ports") or []
                if p.get("host")
            ]
            certificate = ""
            if hosts and (form or {}).get("tls") in apps.ISSUERS:
                certificate = await _certificate_state(k, stack, name)
            return {
                **_summary(str(d.get("kind") or "Deployment"), d),
                "form": form,
                "public": public,
                "share": share,
                "web": hosts,
                # its certificate from cert-manager: '' ready, else why not (K4b-2)
                "certificate": certificate,
                "secret_keys_set": secret_keys,
                "pods": sorted([_pod(p) for p in pods], key=lambda p: p["name"]),
                # its claims, where it mounts them and how full they are (D112)
                "volumes": await self._app_volumes(project, k, stack, name, d),
                # a job's runs (K5d), newest first; None for an app that serves
                "runs": runs,
                # its own objects' (what it owns, by Kubernetes' owner references)
                "events": [_event(e) for e in sorted(events, key=_event_time) if _about(e, owned)][
                    -50:
                ],
            }

        result: dict[str, Any] = await self._call(project, go)
        return result

    async def _app_volumes(
        self, project: str, k: Kube, stack: str, app: str, d: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """The claims an app uses (D112): those its pod template names, and a StatefulSet's
        replicas' own (``<template>-<app>-<n>``, by its templates only: a template never
        takes a claim that merely shares its name; review), each with where it's mounted,
        its size, how full it is, and the rest of the Storage page's row."""
        direct, templates = claimusage.mounts(d, _pod_spec(d))
        mine = {c for c, who in (await self._claim_users(k, stack)).items() if app in who}
        if not mine and not direct and not templates:
            return []
        use, _ = await self._volume_use(project, k)
        rows = claimusage.apply(await storage.claims(k, namespace=stack), use)
        out = []
        for c in rows:
            cname = str(c["name"])
            at = direct.get(cname)
            if at is None:
                for t, where in templates.items():
                    if re.fullmatch(rf"{re.escape(t)}-{re.escape(app)}-\d+", cname):
                        at = where
                        break
            if cname in mine or at is not None:
                out.append({**c, "mounts": at or []})
        return out

    async def _app_pod(self, k: Kube, stack: str, app: str, pod: str) -> dict[str, Any]:
        """``pod`` is one of ``app``'s: a viewer reads an app's logs, not any pod's."""
        _not_system(stack)
        d = await _find(k, stack, app)
        p: dict[str, Any] = await k.get(f"{_ns(stack)}/pods/{kube.name(pod, 'pod', label=False)}")
        want = _pod_labels(d)
        have = (p.get("metadata") or {}).get("labels") or {}
        if not want or any(have.get(a) != b for a, b in want.items()):
            raise KubeError(f"{pod} isn't one of {app}'s pods", 404)
        return p

    # --- a shell in a pod (D112) ------------------------------------------------------

    async def shell(
        self,
        project: str,
        stack: str,
        app: str,
        pod: str,
        container: str,
        debug_image: str,
        user: str,
    ) -> dict[str, str]:
        """Where a shell in one of ``app``'s pods goes: one of its containers (the first
        if none is named), or with ``debug_image`` a new debug container beside it, once
        that runs. Returns ``{"container", "mode"}``, mode ``exec`` or ``attach``."""
        if debug_image and not podshell.IMAGE.match(debug_image):
            raise Problem(f"{debug_image!r} isn't an image name, as registry/path:tag", 400)

        async def go(k: Kube) -> dict[str, str]:
            # only in stacks microcloud-ui made: never cert-manager's or another's
            # namespace, whose pods may hold tokens wider than the app's (review)
            if stack not in await _stack_names(k):
                raise Problem(f"{stack} isn't one of microcloud-ui's stacks: no shell there", 404)
            p = await self._app_pod(k, stack, app, pod)
            names = [str(c.get("name")) for c in (p.get("spec") or {}).get("containers") or []]
            target = container or (names[0] if names else "")
            if target not in names:
                raise Problem(f"{pod} has no container {container!r}", 404)
            if (p.get("status") or {}).get("phase") != "Running":
                raise Problem(f"{pod} isn't running: open a shell in a running pod", 409)
            if not debug_image:
                return {"container": target, "mode": "exec"}
            # running or still starting: a pull in progress counts too (review)
            running = [
                c
                for c in (p.get("status") or {}).get("ephemeralContainerStatuses") or []
                if "terminated" not in (c.get("state") or {})
            ]
            if len(running) >= podshell.MAX_DEBUG:
                raise Problem(
                    f"{pod} has {len(running)} debug containers running already: leave one "
                    "of their shells first",
                    409,
                )
            dc = podshell.debug_container(debug_image, target)
            await k.request(
                "PATCH",
                f"{_ns(stack)}/pods/{pod}/ephemeralcontainers",
                body={"spec": {"ephemeralContainers": [dc]}},
                params={"fieldManager": kube.FIELD_MANAGER},
                content_type="application/strategic-merge-patch+json",
            )
            # in the pod from now on, whatever comes next: recorded either way (review)
            detail = {"stack": stack, "app": app, "pod": pod, "container": target}
            detail |= {"debug_container": dc["name"], "image": debug_image}
            try:
                await _debug_running(k, stack, pod, dc["name"])
            except (Problem, KubeError) as e:  # the pod gone, the API down: still recorded
                failed = detail | {"error": str(e)}
                self.audit(user, "k3s.app.shell", project, ok=False, detail=failed)
                raise
            return {"container": dc["name"], "mode": "attach", "target": target}

        out: dict[str, str] = await self._call(project, go)
        shown = out.get("target", out["container"])
        detail = {"stack": stack, "app": app, "pod": pod, "container": shown}
        if debug_image:
            detail |= {"debug_container": out["container"], "image": debug_image}
        self.audit(user, "k3s.app.shell", project, detail=detail)
        return {"container": out["container"], "mode": out["mode"]}

    async def shell_connect(
        self, project: str, stack: str, pod: str, container: str, mode: str
    ) -> ClientConnection:
        """The cluster's exec (or attach) websocket for a shell :meth:`shell` checked."""
        creds = kube.credentials(self.kubeconfig(project))
        if mode == "attach":
            url = podshell.attach_url(creds.server, stack, pod, container)
        else:
            url = podshell.exec_url(creds.server, stack, pod, container, podshell.SHELL)
        try:
            return await ws_connect(
                url,
                ssl=kube.tls(creds),
                subprotocols=[Subprotocol(podshell.PROTOCOL)],
                open_timeout=15,
                max_size=None,
                ping_interval=None,
            )
        except InvalidStatus as e:
            code = e.response.status_code
            raise Problem(f"the cluster refused the shell: HTTP {code}", 502) from e
        except (OSError, InvalidHandshake, TimeoutError) as e:
            raise Problem(f"the cluster's API can't be reached for a shell ({e})", 502) from e

    async def _readable(self, k: Kube, stack: str, everywhere: bool) -> None:
        """Logs as kubeconfigs (K5f): cluster admins any namespace but Kubernetes' own,
        everyone else only microcloud-ui's stacks (owner, 2026-12-13, D112 review)."""
        if not everywhere and stack not in await _stack_names(k):
            raise Problem(
                f"{stack} isn't one of microcloud-ui's stacks: its logs are for cluster admins", 404
            )

    async def logs(
        self,
        project: str,
        stack: str,
        app: str,
        pod: str,
        container: str = "",
        tail: int = 500,
        *,
        everywhere: bool = False,
    ) -> str:
        async def go(k: Kube) -> str:
            await self._readable(k, stack, everywhere)
            await self._app_pod(k, stack, app, pod)
            return await k.logs(stack, pod, container, tail=tail)

        result: str = await self._call(project, go)
        return result

    async def check_follow(
        self, project: str, stack: str, app: str, pod: str, *, everywhere: bool = False
    ) -> None:
        async def go(k: Kube) -> None:
            await self._readable(k, stack, everywhere)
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

    async def images(self, project: str) -> list[dict[str, Any]]:
        """The app's apps' images, for update checks (K5d): each with the digests its pods
        run (Kubernetes' ``imageID``), whether it pulls on every start, and its private
        registry's credentials (read from its pull Secret, never shown)."""

        async def go(k: Kube) -> list[dict[str, Any]]:
            pods = (await k.get("/api/v1/pods", labelSelector=MANAGED_SELECTOR)).get("items") or []
            running: dict[tuple[str, str], set[str]] = {}
            for p in pods:
                meta = p.get("metadata") or {}
                if (p.get("status") or {}).get("phase") not in ("Running", "Pending"):
                    continue  # a finished run's pod keeps the image it had (review)
                app = str((meta.get("labels") or {}).get("app.kubernetes.io/name", ""))
                for c in (p.get("status") or {}).get("containerStatuses") or []:
                    digest = str(c.get("imageID", "")).rpartition("@")[2]
                    if c.get("name") == app and digest.startswith("sha256:"):
                        running.setdefault((str(meta.get("namespace")), app), set()).add(digest)
            out = []
            for kind, (group, plural) in apps.WORKLOADS.items():
                for d in (await k.get(f"{group}/{plural}", labelSelector=MANAGED_SELECTOR)).get(
                    "items"
                ) or []:
                    form = apps.form_of(d)
                    meta = d.get("metadata") or {}
                    stack = str(meta.get("namespace", ""))
                    if form is None or stack in SYSTEM or (kind == "job" and _cron_run(d)):
                        continue
                    try:
                        spec = apps.spec_of(stack, form)
                    except (KeyError, ValueError, TypeError):
                        continue  # a form changed by hand: not checked (review)
                    creds = None
                    # its credentials only for their own registry, as kubelet: never sent
                    # to another an image names (review)
                    if spec.registry and images.same_registry(spec.image, spec.registry):
                        creds = await _pull_creds(k, stack, apps.pull_secret_name(spec), spec)
                    out.append(
                        {
                            "stack": stack,
                            "app": spec.name,
                            "kind": kind,
                            "image": spec.image,
                            # a digest never moves, whatever the policy (review)
                            "pulls_always": apps.pull_policy(spec) == "Always"
                            and "@" not in spec.image,
                            "running": running.get((stack, spec.name), set()),
                            "creds": creds,
                        }
                    )
            return out

        result: list[dict[str, Any]] = await self._call(project, go)
        return result

    async def hosts(self, project: str) -> dict[str, tuple[str, str]]:
        """Host name -> (namespace, Ingress) of every Ingress in the cluster (K4b)."""

        async def go(k: Kube) -> dict[str, tuple[str, str]]:
            out: dict[str, tuple[str, str]] = {}
            for i in (await k.get("/apis/networking.k8s.io/v1/ingresses")).get("items") or []:
                meta = i.get("metadata") or {}
                for r in (i.get("spec") or {}).get("rules") or []:
                    if r.get("host"):
                        out.setdefault(
                            r["host"], (str(meta.get("namespace")), str(meta.get("name")))
                        )
            return out

        result: dict[str, tuple[str, str]] = await self._call(project, go)
        return result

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
        self,
        project: str,
        spec: AppSpec,
        secret_values: dict[str, str],
        user: str,
        registry_auth: tuple[str, str] | None = None,
        tls_pem: tuple[str, str] | None = None,
    ) -> None:
        """A new app: its stack if new, what it needs (claim, secret values, config files,
        the registry's credentials), then its Deployment and Service."""
        try:
            apps.check(spec, secret_values)
        except ValueError as e:
            raise Problem(str(e), 400) from e

        async def go(k: Kube) -> None:
            await self._our_stack(k, spec.stack, create=True)
            try:
                await _find(k, spec.stack, spec.name)  # either kind (K5a)
            except KubeError as e:
                if e.status != 404:
                    raise
            else:
                raise KubeError(f"{spec.stack} has an app {spec.name} already", 409)
            # created first, with no pods, so two at once can't both win and a refused one
            # leaves nothing behind (D102 reviews); by the same field manager as later
            # edits, so an edit can drop what it no longer sets
            # a job made suspended, a scheduled one paused (K5d): nothing runs yet either
            batch = spec.kind in apps.BATCH
            idle = replace(spec, suspend=True) if batch else replace(spec, replicas=0)
            if not batch and (spec.mounts or (spec.volume and spec.volume.seed)):
                # whether a mounted claim takes one writer is found only below: made
                # Recreate until then, a safe way round for the apply (live, 2026-12-22)
                idle = replace(idle, mounts=[replace(m, one_writer=True) for m in spec.mounts])
                if idle.volume and idle.volume.seed:
                    idle = replace(idle, volume=replace(idle.volume, seed_one_writer=True))
            try:
                await k.create(apps.workloads_path(spec.stack, spec.kind), apps.deployment(idle))
            except KubeError as e:
                if e.status == 409:
                    raise KubeError(f"{spec.stack} has an app {spec.name} already", 409) from e
                raise
            path = apps.workload_path(spec.stack, spec.name, spec.kind)
            try:
                await self._needs(k, spec, secret_values, registry_auth, None, tls_pem)
                await _apply_workload(k, path, apps.deployment(spec))
            except KubeError:
                await k.delete(path, propagationPolicy="Background")  # just made; nothing runs
                raise
            await _adopt_softly(k, path, spec.name)  # the create's fields: the apply's alone
            await self._service(k, spec)

        await self._call(project, go)
        self.audit(
            user,
            "k3s.app.deploy",
            project,
            detail={"stack": spec.stack, "app": spec.name, "image": spec.image},
        )

    async def update(
        self,
        project: str,
        spec: AppSpec,
        secret_values: dict[str, str],
        user: str,
        registry_auth: tuple[str, str] | None = None,
        tls_pem: tuple[str, str] | None = None,
    ) -> list[str]:
        """Edit an app of ours: the same form, applied as a rolling update (Recreate with
        a ceph volume). Returns notes on what it left as it was."""
        try:
            apps.check(spec, secret_values)
        except ValueError as e:
            raise Problem(str(e), 400) from e

        async def go(k: Kube) -> list[str]:
            d = await self._ours(k, spec.stack, spec.name)
            path = _path_of(d)
            old = apps.form_of(d) or {}
            if old and old.get("kind", "deployment") != spec.kind:
                raise KubeError("an app's kind can't change: deploy a new one", 409)
            if spec.kind == "statefulset" and old.get("volume") and spec.volume:
                # its volumes come from a template Kubernetes won't change (K5a)
                was = old["volume"]
                if (was.get("size_gib"), was.get("storage_class")) != (
                    spec.volume.size_gib,
                    spec.volume.storage_class,
                ):
                    raise KubeError(
                        "a StatefulSet's volumes can't change size or class here: grow its "
                        "claims one by one (the Volumes page) or deploy a new one",
                        409,
                    )
            if spec.kind == "job":  # a Job can't change: its run made again (K5d)
                notes, after = await self._needs(
                    k, spec, secret_values, registry_auth, old, tls_pem
                )
                await _rerun(k, path, spec, _uid(d))
                await self._after(k, after)
                return notes
            stamp = apps.restarted_of(d)
            if old and await k.updated_by_us(path):
                # an app from before: its fields taken over by an apply of the form it
                # has, so this edit can drop what it no longer sets (review)
                await _apply_workload(
                    k, path, apps.deployment(apps.spec_of(spec.stack, old), stamp)
                )
                await k.adopt(path)
            notes, after = await self._needs(k, spec, secret_values, registry_auth, old, tls_pem)
            if any(secret_values.values()) or registry_auth:
                # new secret values or credentials: the pods read them when they start
                stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.clock()))
            await _apply_workload(k, path, apps.deployment(spec, stamp))
            await _adopt_softly(k, path, spec.name)
            await self._service(k, spec)
            await self._after(k, after)
            return notes

        notes: list[str] = await self._call(project, go)
        self.audit(
            user,
            "k3s.app.edit",
            project,
            detail={"stack": spec.stack, "app": spec.name, "image": spec.image},
        )
        return notes

    async def _after(self, k: Kube, after: list[tuple[str, str, dict[str, Any]]]) -> None:
        """What an edited app no longer needs, once it's applied."""
        for op, target, body in after:
            if op == "delete":
                await k.delete(target)
            else:
                await k.patch(target, body)

    async def _needs(
        self,
        k: Kube,
        spec: AppSpec,
        secret_values: dict[str, str],
        registry_auth: tuple[str, str] | None,
        old: dict[str, Any] | None,
        tls_pem: tuple[str, str] | None = None,
    ) -> tuple[list[str], list[tuple[str, str, dict[str, Any]]]]:
        """What the app needs, before its pods start: the claim, its secret values,
        config files and the registry's credentials. Everything is checked before
        anything is written, so a refusal changes nothing (D102 review). For an edit
        (``old``: the form it had), what it no longer needs is returned, to go once the
        Deployment no longer uses it (a volume is kept)."""
        public = f"{_ns(spec.stack)}/services/{apps.public_name(spec.name)}"
        if any(p.public for p in spec.ports) and not await _public_ours(k, public, spec.name):
            # checked before anything is written (review)
            raise KubeError(f"a Service {apps.public_name(spec.name)} isn't this app's", 409)
        ns = _ns(spec.stack)
        tls = f"{ns}/secrets/{kube.name(apps.tls_name(spec.name), label=False)}"
        if spec.tls == "upload":  # K4b: a certificate and key, write-only
            if tls_pem:
                try:
                    apps.check_pem(*tls_pem)
                except ValueError as e:
                    raise KubeError(str(e), 400) from e
            elif (old or {}).get("tls") != "upload" or not await _exists(k, tls):
                raise KubeError("an uploaded certificate needs its certificate and key", 400)
        notes: list[str] = []
        after: list[tuple[str, str, dict[str, Any]]] = []
        before = (old or {}).get("volume") or {}
        v = spec.volume
        secret = f"{ns}/secrets/{kube.name(apps.secret_name(spec), label=False)}"
        given = {n: val for n, val in secret_values.items() if val}  # empty: keep the set
        # --- checks
        users: dict[str, set[str]] | None = None
        for m in spec.mounts:  # other claims (K5c): there, and not another's to share
            try:
                mpvc = await k.get(f"{ns}/persistentvolumeclaims/{kube.name(m.claim, label=False)}")
            except KubeError as e:
                if e.status == 404:
                    raise KubeError(f"no claim {m.claim} in stack {spec.stack}", 409) from e
                raise
            if await shares.verified(k, mpvc):
                continue  # a share: any number of apps and replicas
            if users is None:
                users = await self._claim_users(k, spec.stack)
            others = users.get(m.claim, set()) - {spec.name}
            if others:
                raise KubeError(
                    f"{', '.join(sorted(others))} uses claim {m.claim}: one app per claim", 409
                )
            modes = (mpvc.get("spec") or {}).get("accessModes") or []
            m.one_writer = "ReadWriteOnce" in modes
            if m.one_writer and spec.replicas > 1:
                raise KubeError(f"claim {m.claim} takes one writer: one replica", 409)
        if v and v.seed:  # its first files (D116): there, and a share or no one else's
            try:
                spvc = await k.get(f"{ns}/persistentvolumeclaims/{kube.name(v.seed, label=False)}")
            except KubeError as e:
                if e.status == 404:
                    raise KubeError(f"no claim {v.seed} in stack {spec.stack}", 409) from e
                raise
            v.seed_one_writer = False
            if not await shares.verified(k, spvc):
                if users is None:
                    users = await self._claim_users(k, spec.stack)
                if others := users.get(v.seed, set()) - {spec.name}:
                    raise KubeError(
                        f"{', '.join(sorted(others))} uses claim {v.seed}: one app per claim",
                        409,
                    )
                # one writer: one pod at a time, so one replica, and pods replaced, not
                # rolled (a new pod elsewhere would wait for it forever; review)
                v.seed_one_writer = "ReadWriteOnce" in (
                    (spvc.get("spec") or {}).get("accessModes") or []
                )
                if v.seed_one_writer and spec.replicas > 1:
                    raise KubeError(f"claim {v.seed} takes one writer: one replica", 409)
        if v and v.claim:
            try:
                pvc = await k.get(f"{ns}/persistentvolumeclaims/{kube.name(v.claim, label=False)}")
            except KubeError as e:
                if e.status == 404:
                    raise KubeError(f"no claim {v.claim} in stack {spec.stack}", 409) from e
                raise
            others = (await self._claim_users(k, spec.stack)).get(v.claim, set()) - {spec.name}
            shared = await shares.verified(k, pvc)
            if others and not shared:  # a share: any number of apps (K5c)
                who = ", ".join(sorted(others))
                raise KubeError(f"{who} uses claim {v.claim}: one app per claim", 409)
            # its class decides one writer or shared, whatever the form said (review)
            pvc_spec = pvc.get("spec") or {}
            v.storage_class = str(pvc_spec.get("storageClassName") or v.storage_class)
            if "ReadWriteOnce" in (pvc_spec.get("accessModes") or []):
                v.storage_class = "ceph"  # one writer, whatever it's called
            elif shared:
                v.storage_class = "cephfs"  # shared by replicas, as cephfs is (K5c)
            if v.storage_class == "ceph" and spec.replicas > 1:
                raise KubeError(f"claim {v.claim} takes one writer: one replica", 409)
        elif v and before and not before.get("claim"):
            if before.get("storage_class") != v.storage_class:
                raise KubeError("a volume's storage can't change: make a new app", 409)
            if int(before.get("size_gib", 0)) > v.size_gib:
                raise KubeError("a volume can grow, not shrink", 409)
        overlap = spec.kind == "cronjob" and spec.concurrency == "allow"
        one = [m.claim for m in spec.mounts if m.one_writer]
        if v and v.claim and v.storage_class == "ceph":
            one.append(v.claim)
        if overlap and one:  # two runs at once: one would wait for the other (review)
            raise KubeError(f"claim {one[0]} takes one writer: runs mustn't overlap", 409)
        if spec.secret_env:
            have: set[str] = set()
            if old is not None:
                try:
                    have = set(((await k.get(secret)).get("data") or {}).keys())
                except KubeError as e:
                    if e.status != 404:
                        raise
            missing = [n for n in spec.secret_env if n not in have and n not in given]
            if missing:
                raise KubeError(f"{', '.join(missing)}: a secret value is needed", 400)
        if spec.registry and not registry_auth and (old or {}).get("registry") != spec.registry:
            raise KubeError(f"{spec.registry} needs a username and password", 409)  # new host
        # --- writes
        if v and not v.claim and (pvc_new := apps.claim(spec)):
            path = f"{ns}/persistentvolumeclaims/{apps.claim_name(spec)}"
            try:  # grown on the storage page since: kept (a claim can't shrink; K5b)
                had = ((await k.get(path)).get("spec") or {}).get("resources") or {}
                has = storage.gib(str((had.get("requests") or {}).get("storage", "")))
            except KubeError as e:
                if e.status != 404:
                    raise
                has = 0
            if has > v.size_gib:
                pvc_new["spec"]["resources"]["requests"]["storage"] = f"{math.ceil(has)}Gi"
            await k.apply(path, pvc_new)
        if before and not before.get("claim") and (not v or v.claim):
            notes.append(f"its volume {spec.name}-data is kept: delete it with the app")
        if spec.secret_env:
            await self._put_secret(k, spec.stack, apps.secret_name(spec), apps.secret(spec, given))
            gone = set((old or {}).get("secret_env") or []) - set(spec.secret_env)
            if gone:
                after.append(("patch", secret, {"data": {n: None for n in sorted(gone)}}))
        elif old and old.get("secret_env"):
            after.append(("delete", secret, {}))
        files = f"{ns}/configmaps/{kube.name(apps.files_name(spec), label=False)}"
        if cm := apps.config_files(spec):
            await k.apply(files, cm)
        elif old and old.get("files"):
            after.append(("delete", files, {}))
        pull = f"{ns}/secrets/{kube.name(apps.pull_secret_name(spec), label=False)}"
        if spec.registry and registry_auth:
            await k.apply(pull, apps.pull_secret(spec, *registry_auth))
        elif not spec.registry and old and old.get("registry"):
            after.append(("delete", pull, {}))
        if spec.tls == "upload" and tls_pem:
            # cert-manager's Certificate first: else it may issue over the upload (review)
            await k.delete(_certificate_path(spec.stack, spec.name))
            await k.apply(tls, apps.tls_secret(spec, *tls_pem))
        elif not spec.tls and (old or {}).get("tls"):
            after.append(("delete", tls, {}))
        return notes, after

    async def claims_ok(self, project: str, stack: str, claims: list[str]) -> None:
        """Can new apps use these claims of ``stack``: there, and each a share or used by
        no app; the stack ours or not made yet. Read only: a template's preview (review)."""
        _not_system(stack)

        async def go(k: Kube) -> None:
            try:
                await self._our_stack(k, stack, create=False)
            except KubeError as e:
                if e.status != 404:
                    raise
                if claims:
                    raise KubeError(
                        f"no claim {claims[0]} in stack {stack} (a new stack)", 409
                    ) from e
                return
            users = await self._claim_users(k, stack)
            for c in claims:
                try:
                    pvc = await k.get(
                        f"{_ns(stack)}/persistentvolumeclaims/{kube.name(c, label=False)}"
                    )
                except KubeError as e:
                    if e.status == 404:
                        raise KubeError(f"no claim {c} in stack {stack}", 409) from e
                    raise
                if users.get(c) and not await shares.verified(k, pvc):
                    raise KubeError(
                        f"{', '.join(sorted(users[c]))} uses claim {c}: one app per claim", 409
                    )

        await self._call(project, go)

    async def _claim_users(self, k: Kube, stack: str) -> dict[str, set[str]]:
        """Claim -> the apps mounting it, in the stack: Deployments by their volumes, and
        a StatefulSet's replicas' claims (``data-<app>-<n>``, kept on scale-down too:
        scaling up mounts them again) (K5a review)."""
        users: dict[str, set[str]] = {}
        sts = f"/apis/apps/v1/namespaces/{kube.name(stack)}/statefulsets"
        sets = (await k.get(sts)).get("items") or []
        names = [str((x.get("metadata") or {}).get("name")) for x in sets]
        if names:
            claims = (await k.get(f"{_ns(stack)}/persistentvolumeclaims")).get("items") or []
            for c in claims:
                cname = str((c.get("metadata") or {}).get("name", ""))
                for n in names:
                    if re.fullmatch(rf"data-{re.escape(n)}-\d+", cname):
                        users.setdefault(cname, set()).add(n)
        found = [*sets]
        for kind in ("deployment", "job", "cronjob"):  # jobs too (K5d)
            for d in (await k.get(apps.workloads_path(stack, kind))).get("items") or []:
                if kind != "job" or not _cron_run(d):  # a run's are its CronJob's
                    found.append({**d, "kind": KIND_NAMES[kind]})
        # every kind's pod volumes: a StatefulSet's other claims too (K5c review)
        for d in found:
            vols = _pod_spec(d).get("volumes") or []
            for vol in vols:
                c = (vol.get("persistentVolumeClaim") or {}).get("claimName")
                if c:
                    users.setdefault(str(c), set()).add(str((d.get("metadata") or {}).get("name")))
        return users

    async def _service(self, k: Kube, spec: AppSpec) -> None:
        await _put(k, f"{_ns(spec.stack)}/services/{spec.name}", apps.service(spec))
        if peers := apps.peers_service(spec):  # a StatefulSet's names (K5a)
            await k.apply(f"{_ns(spec.stack)}/services/{apps.peers_name(spec.name)}", peers)
        public = f"{_ns(spec.stack)}/services/{apps.public_name(spec.name)}"
        if svc := apps.public_service(spec):
            await k.apply(public, svc)
        elif await _public_ours(k, public, spec.name):  # never another's of that name
            await k.delete(public)
        # its host names (K4b): the Ingresses it needs, and not the others
        made = {(i["metadata"]["name"]): i for i in apps.ingresses(spec)}
        for n in apps.ingress_names(spec.name):
            path = f"/apis/networking.k8s.io/v1/namespaces/{kube.name(spec.stack)}/ingresses/{n}"
            await _put(k, path, made.get(n))
        if spec.tls not in apps.ISSUERS:
            # cert-manager's Certificate for it (made from the Ingress's annotation) isn't
            # removed with the annotation: it would renew over an uploaded one (review)
            await k.delete(_certificate_path(spec.stack, spec.name))
        if self.changed:
            self.changed()  # its address looked after now, not in a while (K4a)

    async def set_image(self, project: str, stack: str, name: str, image: str, user: str) -> None:
        """Only the image: a rolling update (Recreate with a ceph volume)."""

        async def go(k: Kube) -> None:
            d = await self._ours(k, stack, name)
            form = apps.form_of(d)
            if form is None:
                raise KubeError(f"{name} has no form to change: use its YAML", 409)
            spec = apps.spec_of(stack, form)
            spec.image = image.strip()
            try:
                apps.check(spec, {})
            except ValueError as e:
                raise KubeError(str(e), 400) from e
            if spec.kind == "job":  # its run made again with it (K5d)
                await _rerun(k, _path_of(d), spec, _uid(d))
                return
            await _apply_workload(k, _path_of(d), apps.deployment(spec, apps.restarted_of(d)))

        await self._call(project, go)
        self.audit(
            user, "k3s.app.image", project, detail={"stack": stack, "app": name, "image": image}
        )

    async def yaml(self, project: str, stack: str, name: str) -> dict[str, Any]:
        """The app's Deployment as the cluster has it, without its bookkeeping."""
        _not_system(stack)

        async def go(k: Kube) -> dict[str, Any]:
            return _clean(await _find(k, stack, name))

        result: dict[str, Any] = await self._call(project, go)
        return result

    async def set_yaml(
        self, project: str, stack: str, name: str, obj: dict[str, Any], user: str
    ) -> None:
        """An app's Deployment or StatefulSet as edited (cluster admins): applied as given,
        by the app's field manager, so what's taken out goes. Pod Security still applies
        in its stacks."""
        _not_system(stack)
        meta = obj.get("metadata") if isinstance(obj, dict) else None
        if (
            not isinstance(meta, dict)
            or obj.get("kind") not in KIND_NAMES.values()
            or obj.get("apiVersion")
            != ("batch/v1" if obj.get("kind") in ("Job", "CronJob") else "apps/v1")
            or meta.get("name") != name
            or meta.get("namespace", stack) != stack
        ):
            raise Problem(f"this is for app {name} in {stack} (apps/v1 or batch/v1)", 400)
        body = _clean(obj)
        body["metadata"]["namespace"] = stack
        seen = body["metadata"].pop("generation", None)

        async def go(k: Kube) -> None:
            now = await _find(k, stack, name)  # there: YAML doesn't make apps
            if seen is not None and (now.get("metadata") or {}).get("generation") != seen:
                raise KubeError(f"{name} changed since its YAML was shown: show it again", 409)
            if body.get("kind") != now.get("kind", "Deployment"):
                raise KubeError(
                    f"the YAML is a {body.get('kind')}, {name} a {now.get('kind')}", 400
                )
            await k.apply(_path_of(now), body)

        await self._call(project, go)
        self.audit(user, "k3s.app.yaml", project, detail={"stack": stack, "app": name})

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
        d: dict[str, Any] = await _find(k, stack, name)
        labels = (d.get("metadata") or {}).get("labels") or {}
        if labels.get("app.kubernetes.io/managed-by") != "microcloud-ui":
            raise KubeError(f"{name} wasn't deployed by microcloud-ui: change it with kubectl", 409)
        return d

    async def restart(self, project: str, stack: str, name: str, user: str) -> None:
        async def go(k: Kube) -> None:
            if (await self._ours(k, stack, name)).get("kind") in ("Job", "CronJob"):
                raise KubeError(f"{name} is a job: run it (again) instead", 409)
            stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.clock()))
            patch = {
                "spec": {
                    "template": {
                        "metadata": {"annotations": {"kubectl.kubernetes.io/restartedAt": stamp}}
                    }
                }
            }
            await k.patch(_path_of(await _find(k, stack, name)), patch)

        await self._call(project, go)
        self.audit(user, "k3s.app.restart", project, detail={"stack": stack, "app": name})

    async def run(self, project: str, stack: str, name: str, user: str) -> str:
        """A job run now (K5d): a Job's run made again (its last run goes), or a CronJob's
        run started now, as kubectl's ``create job --from=cronjob`` (owned by it, so its
        history keeps it). Returns the run's name."""

        async def go(k: Kube) -> str:
            d = await self._ours(k, stack, name)
            kind = d.get("kind")
            if kind not in ("Job", "CronJob"):
                raise KubeError(f"{name} isn't a job: restart it instead", 409)
            form = apps.form_of(d)
            if kind == "Job":
                if form is None:
                    raise KubeError(f"{name} has no form to run again from: use kubectl", 409)
                await _rerun(k, _path_of(d), apps.spec_of(stack, form), _uid(d))
                return name
            meta = d.get("metadata") or {}
            spec = d.get("spec") or {}
            active = (d.get("status") or {}).get("active") or []
            if active and spec.get("concurrencyPolicy", "Allow") == "Forbid":
                raise KubeError(
                    f"{name} is running ({active[0].get('name', 'a run')}): its runs don't "
                    "overlap; wait for it, or change that in its form",
                    409,
                )
            tmpl = spec.get("jobTemplate") or {}
            job = {
                "apiVersion": "batch/v1",
                "kind": "Job",
                "metadata": {
                    "generateName": f"{name}-now-",
                    "namespace": stack,
                    "labels": dict((tmpl.get("metadata") or {}).get("labels") or {}),
                    "annotations": {MANUAL: "manual"},
                    "ownerReferences": [
                        {
                            "apiVersion": "batch/v1",
                            "kind": "CronJob",
                            "name": name,
                            "uid": meta.get("uid", ""),
                            "controller": True,
                            "blockOwnerDeletion": True,
                        }
                    ],
                },
                "spec": tmpl.get("spec") or {},
            }
            made = await k.create(apps.workloads_path(stack, "job"), job)
            return str(((made or {}).get("metadata") or {}).get("name") or "")

        run: str = await self._call(project, go)
        self.audit(user, "k3s.app.run", project, detail={"stack": stack, "app": name, "run": run})
        return run

    # --- Helm (K5e) -----------------------------------------------------------------

    async def helm_list(self, project: str) -> dict[str, Any]:
        result: dict[str, Any] = await self._call(project, helm.listing)
        return result

    async def helm_detail(self, project: str, release: str, values: bool) -> dict[str, Any]:
        """A chart installed here: its form (values only for ``values``: they may hold
        passwords) and its controller Job's state and log."""

        async def go(k: Kube) -> dict[str, Any]:
            obj = await helm.mine_or_refuse(k, release)
            c = helm.chart_of(obj)
            return {
                **helm.summary(obj),
                "values": c.values if values else None,
                **await helm.job_state(k, obj),
            }

        result: dict[str, Any] = await self._call(project, go)
        return result

    async def helm_install(self, project: str, c: helm.Chart, user: str) -> None:
        """A chart into a stack of ours (made if new), through a HelmChart."""
        try:
            helm.check(c)
        except ValueError as e:
            raise Problem(str(e), 400) from e
        _not_system(c.stack)

        async def go(k: Kube) -> None:
            if await _exists(k, f"{helm.CHARTS}/{c.name}"):
                raise KubeError(f"the cluster has a chart {c.name} already", 409)
            await self._our_stack(k, c.stack, create=True)
            # a release of that name installed otherwise (the helm command): the
            # controller would upgrade it to this chart, and Uninstall remove it (review)
            sel = f"owner=helm,name={c.name}"
            if (await k.get(f"{_ns(c.stack)}/secrets", labelSelector=sel)).get("items"):
                raise KubeError(
                    f"{c.stack} has a Helm release {c.name} already (installed otherwise)", 409
                )
            try:
                await k.create(helm.CHARTS, helm.helmchart(c))
            except KubeError as e:
                if e.status == 409:
                    raise KubeError(f"the cluster has a chart {c.name} already", 409) from e
                raise
            # the create's fields the apply's alone: an upgrade can drop one (review)
            await _adopt_softly(k, f"{helm.CHARTS}/{c.name}", c.name)

        await self._call(project, go)
        self.audit(
            user,
            "k3s.helm.install",
            project,
            detail={
                "release": c.name,
                "stack": c.stack,
                "chart": c.chart,
                "repo": c.repo,
                "version": c.version,
            },
        )

    async def helm_upgrade(self, project: str, c: helm.Chart, user: str) -> None:
        """Its version or values changed: the controller upgrades it. Its stack, chart and
        repository stay (another chart is another release)."""
        try:
            helm.check(c)
        except ValueError as e:
            raise Problem(str(e), 400) from e

        async def go(k: Kube) -> None:
            had = helm.chart_of(await helm.mine_or_refuse(k, c.name))
            repo = helm.repo_url(c.repo) if c.repo else ""
            if (had.stack, had.chart, had.repo.rstrip("/")) != (c.stack, c.chart, repo):
                raise KubeError("a release's stack and chart stay: install another", 409)
            path = f"{helm.CHARTS}/{c.name}"
            await k.adopt(path)  # so a version emptied ("the newest") goes (review)
            await k.apply(path, helm.helmchart(c))

        await self._call(project, go)
        self.audit(
            user,
            "k3s.helm.upgrade",
            project,
            detail={"release": c.name, "stack": c.stack, "repo": c.repo, "version": c.version},
        )

    async def helm_uninstall(self, project: str, release: str, user: str) -> None:
        """Its HelmChart deleted: the controller uninstalls the release (its volumes as
        the chart says; usually kept)."""

        async def go(k: Kube) -> None:
            await helm.mine_or_refuse(k, release)
            await k.delete(f"{helm.CHARTS}/{kube.name(release)}")

        await self._call(project, go)
        self.audit(user, "k3s.helm.uninstall", project, detail={"release": release})

    async def pause(self, project: str, stack: str, name: str, paused: bool, user: str) -> None:
        """A scheduled job's schedule paused or resumed (K5d), through its form, so an edit
        keeps it. Run now still works while paused."""

        async def go(k: Kube) -> None:
            d = await self._ours(k, stack, name)
            form = apps.form_of(d)
            if d.get("kind") != "CronJob" or form is None:
                raise KubeError(f"{name} isn't a scheduled job of microcloud-ui's", 409)
            spec = apps.spec_of(stack, form)
            spec.suspend = paused
            await _apply_workload(k, _path_of(d), apps.deployment(spec))

        await self._call(project, go)
        self.audit(
            user, "k3s.app.pause", project, detail={"stack": stack, "app": name, "paused": paused}
        )

    async def scale(self, project: str, stack: str, name: str, replicas: int, user: str) -> None:
        if not 0 <= replicas <= 20:
            raise Problem("replicas: 0 to 20", 400)

        async def go(k: Kube) -> None:
            d = await self._ours(k, stack, name)
            if d.get("kind") in ("Job", "CronJob"):
                raise KubeError(f"{name} is a job: it runs one pod at a time", 409)
            form = apps.form_of(d)
            if form is None:
                raise KubeError(f"{name} has no form to change: use its YAML", 409)
            spec = apps.spec_of(stack, form)
            spec.replicas = replicas
            try:
                apps.check(spec, {})
            except ValueError as e:
                raise KubeError(str(e), 409) from e
            # through the form, so an edit or a new image keeps the count (review)
            await _apply_workload(k, _path_of(d), apps.deployment(spec, apps.restarted_of(d)))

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
            d = await self._ours(k, stack, name)
            ns = _ns(stack)
            # its pods (a job's runs too) with it: Jobs are otherwise left orphaned (K5d)
            await k.delete(_path_of(d), propagationPolicy="Background")
            if not keep_volume and d.get("kind") == "StatefulSet":
                # its replicas' claims (data-<app>-<n>), labelled as its own (K5a)
                sel = f"app.kubernetes.io/name={name},app.kubernetes.io/managed-by=microcloud-ui"
                for c in (await k.get(f"{ns}/persistentvolumeclaims", labelSelector=sel)).get(
                    "items"
                ) or []:
                    cname = str((c.get("metadata") or {}).get("name", ""))
                    if cname.startswith(f"data-{name}-"):
                        await storage.delete_snapshots_of(k, stack, cname)
                        await k.delete(
                            f"{ns}/persistentvolumeclaims/{kube.name(cname, label=False)}"
                        )
            await k.delete(f"{ns}/services/{kube.name(name)}")
            if d.get("kind") == "StatefulSet":
                peers = f"{ns}/services/{kube.name(apps.peers_name(name), label=False)}"
                await k.delete(peers)
            public = f"{ns}/services/{kube.name(apps.public_name(name), label=False)}"
            if await _public_ours(k, public, name):
                await k.delete(public)
            for n in apps.ingress_names(name):
                await k.delete(
                    f"/apis/networking.k8s.io/v1/namespaces/{kube.name(stack)}/ingresses/{n}"
                )
            await k.delete(f"{ns}/secrets/{kube.name(apps.tls_name(name), label=False)}")
            await k.delete(_certificate_path(stack, name))
            for suffix in ("env", "pull"):
                await k.delete(f"{ns}/secrets/{kube.name(f'{name}-{suffix}', label=False)}")
            await k.delete(f"{ns}/configmaps/{kube.name(f'{name}-files', label=False)}")
            if not keep_volume:  # its own claim, even if the form now names another (review)
                path = f"{ns}/persistentvolumeclaims/{kube.name(f'{name}-data', label=False)}"
                try:
                    pvc = await k.get(path)
                except KubeError as e:
                    if e.status != 404:
                        raise
                else:
                    owner = ((pvc.get("metadata") or {}).get("labels") or {}).get(
                        "app.kubernetes.io/name"
                    )
                    if owner == name:
                        # its snapshots go with its LXD volume: not left listed (K5b review)
                        await storage.delete_snapshots_of(k, stack, f"{name}-data")
                        await k.delete(path)

        await self._call(project, go)
        if self.changed:
            self.changed()  # its address goes now (review)
        self.audit(
            user,
            "k3s.app.delete",
            project,
            detail={"stack": stack, "app": name, "keep_volume": keep_volume},
        )

    # --- storage (K5b) ----------------------------------------------------------------

    async def storage(self, project: str) -> dict[str, Any]:
        """Claims and snapshots, from every namespace but Kubernetes' own."""

        async def go(k: Kube) -> dict[str, Any]:
            snaps = await storage.snapshots(k)
            # the apps' own claims, used or not right now (an app scaled to none) (review)
            apps_of: dict[tuple[str, str], set[str]] = {}
            for ns in await storage.ours(k):
                for c, who in (await self._claim_users(k, ns)).items():
                    apps_of[(ns, c)] = who
            claims = claimusage.apply(
                await storage.claims(k, apps_of), (await self._volume_use(project, k))[0]
            )
            # a share's CSI driver registered yet? (it's fetched from the internet; a
            # failed install would otherwise look like success; review)
            drivers: dict[str, bool] = {}
            for kind in sorted({c["share"] for c in claims if c["share"]}):
                driver = shares.NFS_DRIVER if kind == "nfs" else shares.SMB_DRIVER
                try:
                    await k.get(f"/apis/storage.k8s.io/v1/csidrivers/{driver}")
                    drivers[kind] = True
                except KubeError as e:
                    if e.status != 404:
                        raise
                    drivers[kind] = False
            return {
                "share_drivers": drivers,
                "claims": claims,
                "snapshots": snaps or [],
                "snapshots_supported": snaps is not None,
            }

        result: dict[str, Any] = await self._call(project, go)
        return result

    async def _volume_use(
        self, project: str, k: Kube, *, fresh: bool = False
    ) -> tuple[dict[claimusage.Key, dict[str, int]], bool]:
        """Every node's kubelet summary: how full each mounted claim is (D112), and whether
        a node didn't answer (its claims are then unknown, not unmounted). Reused for
        ``claimusage.FRESH`` seconds; read once at a time per cluster (viewers polling share
        it), the nodes in parallel, each given ``claimusage.NODE_WAIT`` seconds (review)."""
        lock = self._claim_locks.setdefault(project, asyncio.Lock())
        async with lock:
            hit = self._claim_use.get(project)
            if hit and not fresh and self.clock() - hit[0] < claimusage.FRESH:
                return hit[1], hit[2]
            try:
                nodes = (await k.get("/api/v1/nodes")).get("items") or []
            except (KubeError, ValueError) as e:
                log.info("k3s claim usage in %s: %s", project, e)
                return {}, True

            async def one(name: str) -> dict[claimusage.Key, dict[str, int]] | None:
                try:
                    summary = await asyncio.wait_for(
                        k.get(f"/api/v1/nodes/{kube.name(name, label=False)}/proxy/stats/summary"),
                        claimusage.NODE_WAIT,
                    )
                except (KubeError, ValueError, TimeoutError) as e:  # the others still count
                    log.info("k3s claim usage in %s, node %s: %s", project, name, e)
                    return None
                return claimusage.from_summary(summary if isinstance(summary, dict) else {})

            names = [str((n.get("metadata") or {}).get("name") or "") for n in nodes]
            got = await asyncio.gather(*(one(n) for n in names if n))
            partial = any(g is None for g in got)
            use = claimusage.merge([g for g in got if g is not None])
            self._claim_use[project] = (self.clock(), use, partial)
            return use, partial

    async def claims_round(self, project: str) -> tuple[list[dict[str, Any]], bool]:
        """How full every claim is now (D112), for the history and the alert; and whether
        a node didn't answer."""

        async def go(k: Kube) -> tuple[list[dict[str, Any]], bool]:
            apps_of: dict[tuple[str, str], set[str]] = {}
            for ns in await storage.ours(k):
                for c, who in (await self._claim_users(k, ns)).items():
                    apps_of[(ns, c)] = who
            use, partial = await self._volume_use(project, k, fresh=True)
            return claimusage.apply(await storage.claims(k, apps_of), use), partial

        result: tuple[list[dict[str, Any]], bool] = await self._call(project, go)
        return result

    async def _storage_change(
        self,
        project: str,
        stack: str,
        user: str,
        action: str,
        detail: dict[str, Any],
        fn: Any,
        create: bool = False,
    ) -> None:
        """A change in one of the app's stacks (made first if ``create``), audited unless
        ``fn`` says nothing changed (returns False)."""
        _not_system(stack)

        async def go(k: Kube) -> Any:
            await self._our_stack(k, stack, create=create)
            return await fn(k)

        if await self._call(project, go) is False:
            return
        self.audit(user, f"k3s.storage.{action}", project, detail={"stack": stack, **detail})

    async def grow_claim(
        self, project: str, stack: str, claim: str, size_gib: int, user: str
    ) -> None:
        async def go(k: Kube) -> None:
            await storage.grow(k, stack, claim, size_gib)
            # an app's own claim: its form says the new size too, so editing it shows and
            # keeps it (review)
            for app in (await self._claim_users(k, stack)).get(claim, set()):
                if claim != f"{app}-data":
                    continue
                try:
                    d = await k.get(_deploy_path(stack, app))
                except KubeError:
                    continue
                form = apps.form_of(d) or {}
                vol = form.get("volume") or {}
                if vol and not vol.get("claim"):
                    vol["size_gib"] = size_gib
                    ann = {apps.SPEC_ANNOTATION: json.dumps(form, sort_keys=True)}
                    await k.patch(_deploy_path(stack, app), {"metadata": {"annotations": ann}})

        await self._storage_change(
            project, stack, user, "grow", {"claim": claim, "size_gib": size_gib}, go
        )

    async def snapshot_claim(
        self, project: str, stack: str, claim: str, snap: str, user: str
    ) -> None:
        kube.name(snap, "snapshot name", label=False)
        await self._storage_change(
            project,
            stack,
            user,
            "snapshot",
            {"claim": claim, "snapshot": snap},
            lambda k: storage.snapshot(k, stack, claim, snap),
        )

    async def restore_snapshot(
        self, project: str, stack: str, snap: str, claim: str, user: str
    ) -> None:
        kube.name(claim, "claim name", label=False)
        await self._storage_change(
            project,
            stack,
            user,
            "restore",
            {"snapshot": snap, "claim": claim},
            lambda k: storage.restore(k, stack, snap, claim),
        )

    async def delete_snapshot(self, project: str, stack: str, snap: str, user: str) -> None:
        await self._storage_change(
            project,
            stack,
            user,
            "delete-snapshot",
            {"snapshot": snap},
            lambda k: storage.delete_snapshot(k, stack, snap),
        )

    async def add_share(
        self,
        project: str,
        stack: str,
        share: shares.Share,
        credentials: tuple[str, str, str] | None,
        user: str,
        origin: str = "",
    ) -> bool:
        """A network share as a claim in the stack (K5c); its CSI driver installed the
        first time. ``credentials`` (username, password, domain): SMB's. ``origin``: the
        cluster's share it's made from (K5c part 3): the stack is made if new, and one it
        has already is kept (False)."""
        shares.check(share)
        if share.kind == "smb":
            if credentials is None:
                raise ValueError("an SMB share needs a username and password")
            shares.check_credentials(*credentials)

        async def go(k: Kube) -> bool:
            ns = _ns(stack)
            try:
                have = await k.get(f"{ns}/persistentvolumeclaims/{share.name}")
            except KubeError as e:
                if e.status != 404:
                    raise
            else:
                if origin and shares.origin(have) == origin and await shares.verified(k, have):
                    # the stack has this share already: as it is now? (a share deleted and
                    # added again elsewhere under its name; review)
                    was = str(
                        ((have.get("metadata") or {}).get("annotations") or {}).get(
                            shares.SOURCE, ""
                        )
                    )
                    if was != shares.annotation(share):
                        raise KubeError(
                            f"{stack}'s claim {share.name} mounts {was}, not the cluster's "
                            f"share as it is now: remove the stack's claim first",
                            409,
                        )
                    return False
                raise KubeError(f"{stack} has a claim {share.name} already", 409)
            pv, pvc = shares.objects(stack, share, origin)
            # one left by a stack or claim deleted earlier (a retry): ours, so replaced
            await storage.delete_share_volume(k, stack, share.name, pv["metadata"]["name"])
            chart = shares.chart(share.kind)
            await k.apply(
                f"/apis/helm.cattle.io/v1/namespaces/kube-system/helmcharts/{chart['metadata']['name']}",
                chart,
            )
            made: list[str] = []
            step = "secret"
            try:
                if share.kind == "smb" and credentials:
                    # created, never applied over a Secret someone else made (review)
                    await k.create(f"{ns}/secrets", shares.secret(stack, share.name, *credentials))
                    made.append(f"{ns}/secrets/{shares.secret_name(share.name)}")
                step = "volume"
                await k.create("/api/v1/persistentvolumes", pv)
                made.append(f"/api/v1/persistentvolumes/{pv['metadata']['name']}")
                step = "claim"
                await k.create(f"{ns}/persistentvolumeclaims", pvc)
            except KubeError as e:
                for path in reversed(made):  # nothing half-made left to block a retry
                    await k.delete(path)
                if e.status == 409 and step == "secret":
                    raise KubeError(
                        f"{stack} has a Secret {shares.secret_name(share.name)} already", 409
                    ) from e
                if e.status == 409 and step == "volume":  # still going (its finalizer)
                    raise KubeError(
                        f"{share.name}'s old volume is still being removed: try again shortly",
                        409,
                    ) from e
                raise
            return True

        detail: dict[str, Any] = {
            "claim": share.name,
            "kind": share.kind,
            "source": shares.source(share),
        }
        if origin:
            detail["cluster_share"] = origin
        made = False

        async def run(k: Kube) -> bool:
            nonlocal made
            lock = self._share_locks.setdefault((project, stack, share.name), asyncio.Lock())
            async with lock:
                made = await go(k)
            return made

        await self._storage_change(project, stack, user, "share", detail, run, create=bool(origin))
        return made

    async def claim_origins(self, project: str, stack: str) -> dict[str, str]:
        """The stack's claims, each with the cluster's share it's a copy of ('' if none);
        none for a stack not made yet."""
        _not_system(stack)

        async def go(k: Kube) -> dict[str, str]:
            try:
                got = await k.get(f"{_ns(stack)}/persistentvolumeclaims")
            except KubeError as e:
                if e.status != 404:
                    raise
                return {}
            return {
                str((c.get("metadata") or {}).get("name")): shares.origin(c)
                for c in got.get("items") or []
            }

        result: dict[str, str] = await self._call(project, go)
        return result

    async def cluster_share_copies(self, project: str) -> dict[str, list[tuple[str, str]]]:
        """Share -> (stack, claim) of every stack's copy of the cluster's shares, in one
        listing (review). A volume that can't be read fails it, never drops a copy
        silently (a delete or an account change would miss it; review)."""

        async def go(k: Kube) -> dict[str, list[tuple[str, str]]]:
            got = await k.get("/api/v1/persistentvolumeclaims", labelSelector=shares.ORIGIN)
            out: dict[str, list[tuple[str, str]]] = {}
            for c in got.get("items") or []:
                meta = c.get("metadata") or {}
                ns, claim = str(meta.get("namespace")), str(meta.get("name"))
                vol = str((c.get("spec") or {}).get("volumeName") or "")
                if not shares.origin(c) or not shares.is_share(c) or not vol:
                    continue
                try:
                    pv = await k.get(f"/api/v1/persistentvolumes/{kube.name(vol, label=False)}")
                except KubeError as e:
                    if e.status != 404:
                        raise
                    continue
                if shares.ours(pv, ns, claim):
                    out.setdefault(shares.origin(c), []).append((ns, claim))
            return {k2: sorted(v) for k2, v in out.items()}

        result: dict[str, list[tuple[str, str]]] = await self._call(project, go)
        return result

    async def cluster_share_claims(self, project: str, share: str) -> list[tuple[str, str]]:
        """(stack, claim) of every stack's claim made from the cluster's share ``share``."""
        kube.name(share, "share name", label=False)
        return (await self.cluster_share_copies(project)).get(share, [])

    async def set_share_credentials(
        self, project: str, stack: str, claim: str, credentials: tuple[str, str, str], user: str
    ) -> None:
        """An SMB share's new username and password: used the next time it's mounted
        (a pod starting)."""
        shares.check_credentials(*credentials)

        async def go(k: Kube) -> None:
            pvc = await k.get(
                f"{_ns(stack)}/persistentvolumeclaims/{kube.name(claim, label=False)}"
            )
            if shares.is_share(pvc) != "smb":
                raise KubeError(f"{claim} isn't an SMB share", 409)
            path = f"{_ns(stack)}/secrets/{shares.secret_name(claim)}"
            # changed in place, never deleted first (a failure would leave none; review);
            # a domain taken out goes
            body = shares.secret(stack, claim, *credentials)
            patch: dict[str, Any] = {"stringData": body["stringData"]}
            if not credentials[2]:
                patch["data"] = {"domain": None}
            try:
                await k.patch(path, patch)
            except KubeError as e:
                if e.status != 404:
                    raise
                await k.create(f"{_ns(stack)}/secrets", body)  # removed by hand: made again

        await self._storage_change(project, stack, user, "share-credentials", {"claim": claim}, go)

    async def delete_claim(
        self, project: str, stack: str, claim: str, user: str, admin: bool = False
    ) -> None:
        """A claim no app uses (no pod, nor an app scaled to none), with its LXD volume."""

        async def go(k: Kube) -> None:
            users = (await self._claim_users(k, stack)).get(claim)
            if users:
                raise KubeError(f"{', '.join(sorted(users))} uses {claim}: delete it first", 409)
            await storage.delete_claim(k, stack, claim, shares_too=admin)

        await self._storage_change(project, stack, user, "delete-claim", {"claim": claim}, go)

    async def delete_stack(
        self,
        project: str,
        stack: str,
        with_apps: bool,
        with_volumes: bool,
        user: str,
        admin: bool = True,
    ) -> None:
        """A stack of ours, with its secrets; its apps only when asked to (the owner,
        2026-11-29: one at a time was a chore). Its claims go with it, and their LXD
        volumes (the storage classes delete them), so a stack with claims is deleted only
        when asked to (a kept volume isn't lost by a click, D102 review)."""

        async def go(k: Kube) -> tuple[list[str], list[str]]:
            await self._our_stack(k, stack, create=False)
            apps: list[str] = []
            for kind in KIND_NAMES:  # jobs too (K5d), not a CronJob's runs
                items = (await k.get(f"{_workloads(stack, kind)}")).get("items") or []
                apps += [
                    str((i.get("metadata") or {}).get("name"))
                    for i in items
                    if kind != "job" or not _cron_run(i)
                ]
            # charts installed into it (K5e): their HelmCharts are in kube-system, and
            # would install them again into a stack that's gone
            charts = [
                c
                for c in (await k.get(helm.CHARTS)).get("items") or []
                if helm.mine(c) and helm.chart_of(c).stack == stack
            ]
            apps += [f"chart {helm.chart_of(c).name}" for c in charts]
            if charts and not admin:  # as installing and uninstalling them (review)
                raise KubeError(f"{stack} has Helm charts: cluster admins delete it", 409)
            if apps and not with_apps:
                raise KubeError(
                    f"{stack} still has apps ({', '.join(sorted(apps))}): delete them first, "
                    "or delete it with its apps",
                    409,
                )
            items = (await k.get(f"{_ns(stack)}/persistentvolumeclaims")).get("items") or []
            names = sorted(str((c.get("metadata") or {}).get("name")) for c in items)
            held = sorted(
                str((c.get("metadata") or {}).get("name")) for c in items if shares.is_share(c)
            )
            # a copy of one of the cluster's shares: whoever manages the stack (K5c part 3)
            own = [
                str((c.get("metadata") or {}).get("name"))
                for c in items
                if shares.is_share(c) and not shares.origin(c)
            ]
            if own and not admin:  # as deleting a share: cluster admins (review)
                raise KubeError(
                    f"{stack} has network shares ({', '.join(own)}): cluster admins delete it",
                    409,
                )
            if names and not with_volumes:
                kept = " (network shares' files stay on their servers)" if held else ""
                raise KubeError(
                    f"{stack} keeps volumes ({', '.join(names)}): deleting it deletes them too"
                    + kept,
                    409,
                )
            # its shares' volumes aren't in it (they're cluster-wide): after it (review)
            share_vols = [
                (
                    str((c.get("metadata") or {}).get("name")),
                    str((c.get("spec") or {}).get("volumeName") or ""),
                )
                for c in items
                if shares.is_share(c)
            ]
            # uninstalled first, while its stack (where Helm keeps the release) is there
            for c in charts:
                await k.delete(f"{helm.CHARTS}/{helm.chart_of(c).name}")
            # one wait for them all, inside a reverse proxy's 90 s (review)
            waiting = [f"{helm.CHARTS}/{helm.chart_of(c).name}" for c in charts]
            for _ in range(HELM_TRIES):
                waiting = [p for p in waiting if await _exists(k, p)]
                if not waiting:
                    break
                await asyncio.sleep(HELM_WAIT)
            if waiting:
                raise KubeError(
                    f"chart {waiting[0].rsplit('/', 1)[1]} is still being uninstalled: delete "
                    f"{stack} again in a minute (an uninstall that keeps failing shows in its "
                    "job on the Helm page)",
                    409,
                )
            await k.delete(_ns(stack))  # its apps, services and the rest go with it
            # a chart installed into it meanwhile would wait for it for ever (review)
            for c in (await k.get(helm.CHARTS)).get("items") or []:
                if helm.mine(c) and helm.chart_of(c).stack == stack:
                    await k.delete(f"{helm.CHARTS}/{helm.chart_of(c).name}")
            for claim, vol in share_vols:
                if vol:
                    await storage.delete_share_volume(k, stack, claim, vol)
            return sorted(apps), names

        apps, names = await self._call(project, go)
        detail = {"stack": stack, "apps": apps, "volumes": names}
        self.audit(user, "k3s.stack.delete", project, detail=detail)


async def _pull_creds(k: Kube, stack: str, secret: str, spec: AppSpec) -> tuple[str, str] | None:
    """A private registry's username and password, from the app's pull Secret."""
    try:
        s = await k.get(f"{_ns(stack)}/secrets/{kube.name(secret, label=False)}")
        raw = base64.b64decode(str((s.get("data") or {}).get(".dockerconfigjson", "")))
        auth = (json.loads(raw).get("auths") or {}).get(spec.registry) or {}
        user, password = auth.get("username"), auth.get("password")
    except (KubeError, ValueError, AttributeError):
        return None
    return (str(user), str(password)) if user and password else None


def _workloads(stack: str, kind: str) -> str:
    """``apps.workloads_path``, here where a local is called ``apps``."""
    return apps.workloads_path(stack, kind)


def _uid(d: dict[str, Any]) -> str:
    return str((d.get("metadata") or {}).get("uid") or "")


async def _rerun(k: Kube, path: str, spec: AppSpec, uid: str = "") -> None:
    """A Job made again from ``spec``: its last run (pods, logs) goes first, as a Job's
    pods can't change (K5d). Tried first (a dry run), so one the cluster would refuse
    doesn't lose the app; only the run that was read (``uid``) is deleted, never a newer
    one someone else just started (review)."""
    obj = apps.deployment(spec)
    trial = {**obj, "metadata": {**obj["metadata"], "generateName": f"{spec.name}-"}}
    del trial["metadata"]["name"]  # its name is taken: a dry run of another
    where = apps.workloads_path(spec.stack, spec.kind)
    await k.request("POST", where, body=trial, params={"dryRun": "All"})
    opts: dict[str, Any] = {"propagationPolicy": "Background"}
    if uid:
        opts["preconditions"] = {"uid": uid}
    try:
        await k.request("DELETE", path, body=opts)
    except KubeError as e:
        if e.status == 409:
            raise KubeError(f"{spec.name} was run again meanwhile: look again", 409) from e
        if e.status != 404:
            raise
    for _ in range(RERUN_TRIES):
        try:
            now = await k.get(path)
        except KubeError as e:
            if e.status != 404:
                raise
            break
        if uid and _uid(now) != uid:
            raise KubeError(f"{spec.name} was run again meanwhile: look again", 409)
        await asyncio.sleep(RERUN_WAIT)
    else:
        raise KubeError(f"{spec.name}'s last run is still being removed: try again", 409)
    try:
        await k.create(where, obj)
    except KubeError as e:
        raise KubeError(
            f"{e}; its last run was removed: run it again, or deploy it again", e.status or 409
        ) from e
    await _adopt_softly(k, path, spec.name)


async def _apply_workload(k: Kube, path: str, obj: dict[str, Any]) -> None:
    """Server-side apply of a Deployment (or another workload). One going to Recreate
    first loses the rollingUpdate the server defaulted when it was RollingUpdate: owned
    by no one, an apply can't clear it, and Recreate refuses it (live, 2026-12-22). A
    merge patch deletes it, then the apply goes on as ever."""
    want = (obj.get("spec") or {}).get("strategy") or {}
    if want.get("type") == "Recreate":
        try:
            have = ((await k.get(path)).get("spec") or {}).get("strategy") or {}
        except KubeError as e:
            if e.status != 404:
                raise
            have = {}
        if have.get("rollingUpdate"):
            await k.patch(path, {"spec": {"strategy": {"type": "Recreate", "rollingUpdate": None}}})
    await k.apply(path, obj)


async def _adopt_softly(k: Kube, path: str, app: str) -> None:
    """Take over an app's fields after a change that's done: not worth failing it when
    the Deployment stays busy (its next edit takes them over, as for an app from before)."""
    try:
        await k.adopt(path)
    except KubeError as e:
        if e.status not in (409, 422):
            raise
        log.warning("k3s: taking over %s's fields: %s", app, e)


async def _certificate_state(k: Kube, stack: str, app: str) -> str:
    """'' when cert-manager's certificate for the app is ready, else why not (certs)."""
    return await certs.state(k, stack, apps.tls_name(app))


def _certificate_path(stack: str, app: str) -> str:
    n = kube.name(apps.tls_name(app), label=False)
    return f"/apis/cert-manager.io/v1/namespaces/{kube.name(stack)}/certificates/{n}"


async def _exists(k: Kube, path: str) -> bool:
    try:
        await k.get(path)
    except KubeError as e:
        if e.status == 404:
            return False
        raise
    return True


async def _put(k: Kube, path: str, obj: dict[str, Any] | None) -> None:
    if obj:
        await k.apply(path, obj)
    else:
        await k.delete(path)


async def _public_ours(k: Kube, path: str, app: str) -> bool:
    """Is the Service at ``path`` (``<app>-public``) absent or this app's? A Service of that
    name made otherwise, or another app's of that name, isn't taken over (review)."""
    try:
        svc = await k.get(path)
    except KubeError as e:
        if e.status == 404:
            return True
        raise
    labels = (svc.get("metadata") or {}).get("labels") or {}
    return bool(labels.get("app.kubernetes.io/name") == app)


# generation stays in what's shown: changed since (its spec, not its status, which
# changes all through a rollout) is refused when applied (review)
BOOKKEEPING = ("managedFields", "resourceVersion", "uid", "creationTimestamp")


def _clean(obj: dict[str, Any]) -> dict[str, Any]:
    """An object without what the cluster keeps for itself (status, managed fields...)."""
    out = {k: v for k, v in obj.items() if k != "status"}
    meta = {k: v for k, v in (obj.get("metadata") or {}).items() if k not in BOOKKEEPING}
    ann = {
        k: v
        for k, v in (meta.get("annotations") or {}).items()
        if k != "deployment.kubernetes.io/revision"
    }
    if ann:
        meta["annotations"] = ann
    else:
        meta.pop("annotations", None)
    out["metadata"] = meta
    return out


async def _debug_running(k: Kube, stack: str, pod: str, name: str) -> None:
    """Wait for debug container ``name`` to run: its image pulled, its shell started."""
    end = time.monotonic() + podshell.DEBUG_WAIT
    while True:
        p = await k.get(f"{_ns(stack)}/pods/{pod}")
        statuses = (p.get("status") or {}).get("ephemeralContainerStatuses") or []
        state = next((c.get("state") or {} for c in statuses if c.get("name") == name), {})
        if "running" in state:
            return
        if "terminated" in state:
            t = state["terminated"] or {}
            why = t.get("message") or t.get("reason") or "it stopped"
            raise Problem(f"the debug container stopped at once: {why}", 409)
        waiting = state.get("waiting") or {}
        if waiting.get("reason") in DEBUG_FAILED:
            raise Problem(
                f"the debug container can't start: {waiting.get('reason')}: "
                f"{str(waiting.get('message') or '')[:300]}",
                409,
            )
        if time.monotonic() >= end:
            raise Problem(
                f"the debug container didn't start within {podshell.DEBUG_WAIT} s (its image "
                "may still be pulling: if it starts later, it waits idle in the pod until the "
                "pod is replaced): try again in a minute",
                504,
            )
        await asyncio.sleep(podshell.DEBUG_POLL)


def _not_system(stack: str) -> None:
    if stack in SYSTEM:
        raise Problem(f"{stack} is the cluster's own, not a stack", 404)


def _selector(d: dict[str, Any]) -> str:
    return ",".join(f"{a}={b}" for a, b in sorted(_pod_labels(d).items()))


def _summary(kind: str, d: dict[str, Any]) -> dict[str, Any]:
    meta = d.get("metadata") or {}
    spec = d.get("spec") or {}
    status = d.get("status") or {}
    containers = _pod_spec({**d, "kind": kind}).get("containers") or []
    labels = meta.get("labels") or {}
    out = {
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
    if kind == "Job":  # runs once (K5d): its run's state
        out.update(replicas=1, ready=int(status.get("active") or 0), state=_run(d)["state"])
    elif kind == "CronJob":
        active = len(status.get("active") or [])
        out.update(
            replicas=1,
            ready=active,
            state="running" if active else "paused" if spec.get("suspend") else "scheduled",
            schedule=str(spec.get("schedule", "")),
            time_zone=str(spec.get("timeZone") or ""),
            last_run=str(status.get("lastScheduleTime") or ""),
            last_success=str(status.get("lastSuccessfulTime") or ""),
        )
    return out


async def _runs(k: Kube, stack: str, d: dict[str, Any]) -> list[dict[str, Any]] | None:
    """A Job's run (itself), or a CronJob's (the Jobs it owns), newest first; None for
    other kinds."""
    if d.get("kind") == "Job":
        return [_run(d)]
    if d.get("kind") != "CronJob":
        return None
    meta = d.get("metadata") or {}
    jobs = (await k.get(f"/apis/batch/v1/namespaces/{kube.name(stack)}/jobs")).get("items") or []
    mine = [
        j
        for j in jobs
        if any(
            o.get("kind") == "CronJob"
            and o.get("name") == meta.get("name")
            and o.get("uid", meta.get("uid")) == meta.get("uid")
            for o in (j.get("metadata") or {}).get("ownerReferences") or []
        )
    ]
    return sorted((_run(j) for j in mine), key=lambda r: r["started"], reverse=True)


def _run(j: dict[str, Any]) -> dict[str, Any]:
    """One run of a job (a Job): running, succeeded, failed (and why), suspended or
    waiting to start."""
    meta = j.get("metadata") or {}
    status = j.get("status") or {}
    true = {
        str(c.get("type")): c for c in status.get("conditions") or [] if c.get("status") == "True"
    }
    reason = ""
    finished = str(status.get("completionTime") or "")
    if "Complete" in true or "SuccessCriteriaMet" in true:
        state = "succeeded"
    elif "Failed" in true or "FailureTarget" in true:
        state = "failed"
        c = true.get("Failed") or true["FailureTarget"]
        reason = f"{c.get('reason', '')}: {c.get('message', '')}".strip(": ")
        finished = str(c.get("lastTransitionTime") or "")
    elif (j.get("spec") or {}).get("suspend"):
        state = "suspended"
    elif status.get("active"):
        state = "running"
    else:
        state = "waiting"
    return {
        "name": str(meta.get("name", "")),
        "state": state,
        "reason": reason[:500],
        "started": str(status.get("startTime") or meta.get("creationTimestamp") or ""),
        "finished": finished,
        "manual": (meta.get("annotations") or {}).get(MANUAL) == "manual",
        "failed_pods": int(status.get("failed") or 0),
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
        # the run it's part of: a job's (K5d)
        "job": str((meta.get("labels") or {}).get("batch.kubernetes.io/job-name") or ""),
        "containers": [c.get("name", "") for c in (p.get("spec") or {}).get("containers") or []],
        "started": status.get("startTime", ""),
    }


@dataclass
class Owned:
    """What an app's events can be about: its workload (``kind``/``name``), the objects it
    owns by name and kind (a Deployment's ReplicaSets, a CronJob's Jobs), and the parents
    whose pods are ``<parent>-<5 letters>`` (those ReplicaSets and Jobs, or a Job itself)."""

    kind: str
    name: str
    names: dict[str, set[str]] = field(default_factory=dict)
    parents: set[str] = field(default_factory=set)


async def _owned(
    k: Kube, stack: str, d: dict[str, Any], runs: list[dict[str, Any]] | None
) -> Owned:
    """What the app owns now, by owner reference (UID too), not by its name's prefix: an
    app ``api`` isn't another's ``api-2`` (review, K5d-K5g)."""
    meta = d.get("metadata") or {}
    kind, name = str(d.get("kind") or "Deployment"), str(meta.get("name") or "")
    o = Owned(kind, name, {kind: {name}})
    # its Services and Ingresses, by the names the app gives them, and its own claim
    # (where provisioning failures show; review)
    o.names["Service"] = {name, apps.public_name(name)}
    o.names["Ingress"] = set(apps.ingress_names(name))
    volume = (apps.form_of(d) or {}).get("volume") or {}
    if volume and kind != "StatefulSet":
        o.names["PersistentVolumeClaim"] = {str(volume.get("claim") or f"{name}-data")}
    if kind == "Deployment":
        rss = (await k.get(f"/apis/apps/v1/namespaces/{kube.name(stack)}/replicasets")).get(
            "items"
        ) or []
        mine = {
            str((r.get("metadata") or {}).get("name"))
            for r in rss
            if _owned_by(r, "Deployment", meta)
        }
        o.names["ReplicaSet"] = mine
        o.parents = set(mine)
    elif kind == "Job":
        o.parents = {name}
    elif kind == "CronJob":
        jobs = {str(r["name"]) for r in runs or []}
        o.names["Job"] = jobs
        o.parents = jobs
    return o


def _owned_by(obj: dict[str, Any], kind: str, meta: dict[str, Any]) -> bool:
    return any(
        r.get("kind") == kind
        and r.get("name") == meta.get("name")
        and r.get("uid", meta.get("uid")) == meta.get("uid")
        for r in (obj.get("metadata") or {}).get("ownerReferences") or []
    )


async def _running_pods(
    k: Kube, stack: str = "", *, finished: bool = False
) -> list[dict[str, Any]]:
    """Every pod not finished (``finished``: all), or a stack's, in pages: a body has a
    size cap (review)."""
    path = f"{_ns(stack)}/pods" if stack else "/api/v1/pods"
    pods: list[dict[str, Any]] = []
    more = ""
    for _ in range(capacity.MAX_PAGES):
        params = {"limit": str(capacity.PAGE)}
        if not finished:
            params["fieldSelector"] = "status.phase!=Succeeded,status.phase!=Failed"
        if more:
            params["continue"] = more
        got = await k.get(path, **params)
        pods += got.get("items") or []
        more = str((got.get("metadata") or {}).get("continue") or "")
        if not more:
            break
    return pods


# never the app's stacks, whatever their labels say (K5f)
NOT_STACKS = frozenset({*SYSTEM, "cert-manager"})


def viewer_stacks(namespaces: list[dict[str, Any]]) -> set[str]:
    """The app's stacks, which viewers may read (K5f): namespaces it made (its label and
    Pod Security baseline), not being deleted, never the cluster's own. The one
    definition: kubeconfigs, room for pods and what pods use (review)."""
    out = set()
    for n in namespaces:
        meta = n.get("metadata") or {}
        name = str(meta.get("name") or "")
        labels = meta.get("labels") or {}
        if (
            name in NOT_STACKS
            or any(labels.get(a) != b for a, b in apps.MANAGED.items())
            or labels.get("pod-security.kubernetes.io/enforce") != "baseline"
            or (n.get("status") or {}).get("phase") == "Terminating"
        ):
            continue
        out.add(name)
    return out


async def _stack_names(k: Kube) -> set[str]:
    sel = ",".join(f"{a}={b}" for a, b in apps.MANAGED.items())
    return viewer_stacks((await k.get("/api/v1/namespaces", labelSelector=sel)).get("items") or [])


def _about(e: dict[str, Any], o: Owned) -> bool:
    """An event of the app's workload or what it owns, by the object's kind and name: a
    ReplicaSet or Job it owns, a pod of one (``<parent>-<5>``), a StatefulSet's pods
    (``app-<n>``) and claims (``data-app-<n>``, where a local volume's troubles show; K5a
    review). Another app's objects never match, whatever its name."""
    inv = e.get("involvedObject") or {}
    kind, obj = str(inv.get("kind") or ""), str(inv.get("name") or "")
    if obj in o.names.get(kind, ()):
        return True
    a = re.escape(o.name)
    if kind == "Pod":
        if o.kind == "StatefulSet" and re.fullmatch(rf"{a}-\d+", obj):
            return True
        return any(re.fullmatch(rf"{re.escape(p)}-{SUFFIX}{{5}}", obj) for p in o.parents)
    if kind == "PersistentVolumeClaim" and o.kind == "StatefulSet":
        return bool(re.fullmatch(rf"data-{a}-\d+", obj))
    return False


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
