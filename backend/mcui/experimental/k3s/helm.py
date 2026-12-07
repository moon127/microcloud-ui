"""Helm charts (D102, K5e), through k3s's own Helm controller: no ``helm`` in the app.

**Releases** are what Helm keeps in the cluster: a Secret per revision (type
``helm.sh/release.v1``, labelled ``owner=helm``, its name, status and revision), its body
the release as gzipped JSON. They're listed from there, so releases installed with the
``helm`` command show too, read-only.

**Charts installed here** are k3s ``HelmChart`` objects in ``kube-system`` labelled
``mcui/helm: user``: the controller runs ``helm install`` (or ``upgrade``) in a Job when
one is made or changed, and ``helm uninstall`` when it's deleted. Its release is named
after it, in a stack of the app's (Pod Security baseline holds for the chart's pods).
The app's own charts (cert-manager, the CSI drivers) and k3s's (Traefik) are HelmCharts
too: listed, never changed here.

A chart runs whatever it ships with cluster-wide rights (the controller's Job is
cluster-admin), as YAML does: cluster admins install, change and remove charts.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import zlib
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import yaml

from mcui.experimental.k3s.apps import MANAGED
from mcui.experimental.k3s.kube import KubeError, name

LABEL = "mcui/helm"
USER = "user"  # a chart installed by someone here, not one of the app's own
SYSTEM = "kube-system"
CHARTS = f"/apis/helm.cattle.io/v1/namespaces/{SYSTEM}/helmcharts"
ALL_CHARTS = "/apis/helm.cattle.io/v1/helmcharts"
RELEASE_TYPE = "helm.sh/release.v1"
LIVE = "deployed,failed,pending-install,pending-upgrade,pending-rollback,uninstalling"
# at most 50: the controller's Job, helm-install-<name>, must fit a label's 63 (review)
RELEASE_NAME = re.compile(r"^[a-z]([a-z0-9-]{0,48}[a-z0-9])?$")
CHART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
OCI = re.compile(r"^oci://[a-z0-9.-]+(:[0-9]{1,5})?(/[a-z0-9._-]+)+$")
VERSION = re.compile(r"^[A-Za-z0-9.+_~^<>=*,-]{1,64}$")  # a version, or a range; no spaces
# the app's own charts and k3s's: a user's of that name would be taken over (review)
RESERVED = frozenset(
    {"cert-manager", "lxd-csi-driver", "csi-driver-nfs", "csi-driver-smb", "traefik", "traefik-crd"}
)
METADATA = "application/json;as=PartialObjectMetadataList;g=meta.k8s.io;v=v1,application/json"
MAX_VALUES = 128 * 1024
MAX_RELEASE = 16 * 1024 * 1024  # a release's JSON, unzipped
MAX_INDEX = 8 * 1024 * 1024  # a repository's index.yaml
MAX_VERSIONS = 50


@dataclass
class Chart:
    """A chart to install (or as installed): its release's name and stack, where it comes
    from (a repository's URL and the chart's name, or an ``oci://`` reference), a version
    (empty: the newest) and values (YAML)."""

    name: str
    stack: str
    chart: str
    repo: str = ""
    version: str = ""
    values: str = ""


def check(c: Chart) -> None:
    """ValueError says what's wrong, before anything is sent."""
    if not RELEASE_NAME.match(c.name):
        raise ValueError(
            f"{c.name!r} isn't a release name: lower-case letters, digits and -, at most 50"
        )
    if c.name in RESERVED:
        raise ValueError(f"{c.name} is the name of one of the cluster's own charts: choose another")
    name(c.stack, "stack name")
    if c.chart.startswith("oci://"):
        if not OCI.match(c.chart) or ".." in c.chart:
            raise ValueError(f"{c.chart!r} isn't an OCI chart (oci://registry/path/chart)")
        if c.repo:
            raise ValueError("an oci:// chart has no repository URL")
    else:
        if not CHART.match(c.chart):
            raise ValueError(f"{c.chart!r} isn't a chart's name")
        repo_url(c.repo)
    if c.version and not VERSION.match(c.version):
        raise ValueError(f"{c.version!r} isn't a version (e.g. 1.2.3, or ^1.2)")
    values(c.values)


def repo_url(repo: str) -> str:
    """A chart repository's https URL (``https://charts.example.com/stable``)."""
    parts = urlsplit(repo)
    if parts.scheme != "https" or not parts.hostname or parts.query or parts.fragment:
        raise ValueError(f"{repo!r} isn't a chart repository's https URL")
    if parts.username or parts.password:
        raise ValueError("a repository URL with a password in it would be shown: not supported")
    return repo.rstrip("/")


def values(text: str) -> dict[str, Any]:
    """The values, as YAML of a mapping (or nothing)."""
    if len(text.encode()) > MAX_VALUES:
        raise ValueError(f"values are at most {MAX_VALUES // 1024} KiB")
    try:
        got = yaml.safe_load(text) if text.strip() else {}
    except yaml.YAMLError as e:
        raise ValueError(f"the values aren't YAML: {str(e).splitlines()[0]}") from None
    if got is None:
        return {}
    if not isinstance(got, dict):
        raise ValueError("the values are YAML of names and values (a mapping)")
    return got


def helmchart(c: Chart) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "chart": c.chart,
        "targetNamespace": c.stack,
        "createNamespace": False,  # the stack, made by the app first (Pod Security)
        "valuesContent": c.values,
    }
    if c.repo:
        spec["repo"] = repo_url(c.repo)
    if c.version:
        spec["version"] = c.version
    return {
        "apiVersion": "helm.cattle.io/v1",
        "kind": "HelmChart",
        "metadata": {
            "name": c.name,
            "namespace": SYSTEM,
            "labels": {**MANAGED, LABEL: USER},
        },
        "spec": spec,
    }


def mine(chart: dict[str, Any]) -> bool:
    """A chart installed here (not the app's own, nor k3s's)."""
    labels = (chart.get("metadata") or {}).get("labels") or {}
    return labels.get(LABEL) == USER


def chart_of(obj: dict[str, Any]) -> Chart:
    meta = obj.get("metadata") or {}
    spec = obj.get("spec") or {}
    return Chart(
        name=str(meta.get("name", "")),
        stack=str(spec.get("targetNamespace") or ""),
        chart=str(spec.get("chart") or ""),
        repo=str(spec.get("repo") or ""),
        version=str(spec.get("version") or ""),
        values=str(spec.get("valuesContent") or ""),
    )


def summary(obj: dict[str, Any]) -> dict[str, Any]:
    """A HelmChart as listed (its values left out: they may hold passwords)."""
    c = chart_of(obj)
    meta = obj.get("metadata") or {}
    return {
        "name": c.name,
        "namespace": str(meta.get("namespace", "")),
        "stack": c.stack,
        "chart": c.chart,
        "repo": c.repo,
        "version": c.version,
        "mine": mine(obj),
        # the controller's Job: its status names it, or not (live, k3s 1.37): by its name
        "job": str((obj.get("status") or {}).get("jobName") or f"helm-install-{c.name}"),
        "deleting": bool(meta.get("deletionTimestamp")),
    }


def _unzip(data: bytes) -> bytes:
    """Gzip (Helm's) or plain JSON, at most ``MAX_RELEASE`` bytes either way."""
    if data[:2] != b"\x1f\x8b":
        if len(data) > MAX_RELEASE:
            raise ValueError("a release too big to read")
        return data
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = d.decompress(data, MAX_RELEASE)
    if d.unconsumed_tail:
        raise ValueError("a release too big to read")
    return out


def release(secret: dict[str, Any]) -> dict[str, Any] | None:
    """A Helm release Secret, as listed; None if it isn't one or can't be read. Its
    values and manifest are left out."""
    meta = secret.get("metadata") or {}
    labels = meta.get("labels") or {}
    if secret.get("type") != RELEASE_TYPE or labels.get("owner") != "helm":
        return None
    try:
        revision = int(labels.get("version", 0) or 0)
    except ValueError:
        revision = 0
    out: dict[str, Any] = {
        "name": str(labels.get("name", "")),
        "namespace": str(meta.get("namespace", "")),
        "revision": revision,
        "status": str(labels.get("status", "")),
        "chart": "",
        "chart_version": "",
        "app_version": "",
        "updated": "",
        "description": "",
    }
    data = secret.get("data")
    if not isinstance(data, dict) or "release" not in data:
        return out  # listed by its metadata only
    try:
        raw = base64.b64decode(str(data.get("release", "")))
        body = json.loads(_unzip(base64.b64decode(raw)))
        meta_c = body.get("chart", {}).get("metadata", {})
        info = body.get("info", {})
        out.update(
            chart=_text(meta_c.get("name")),
            chart_version=_text(meta_c.get("version")),
            app_version=_text(meta_c.get("appVersion")),
            updated=_text(info.get("last_deployed")),
            description=_text(info.get("description"), 500),
        )
    except (ValueError, zlib.error, AttributeError, TypeError):
        pass  # what its labels say (a Secret that only looks like Helm's; review)
    return out


def _text(v: Any, limit: int = 100) -> str:
    """A scalar as text, short; anything else (a list, a map) as nothing."""
    return str(v)[:limit] if isinstance(v, (str, int, float)) else ""


def versions(index: Any, chart: str) -> list[str]:
    """A chart's versions in a repository's index (as it lists them: newest first). Only
    short scalars: an index of aliases mustn't be expanded into gigabytes (review)."""
    every = index.get("entries", {}) if isinstance(index, dict) else None
    if not isinstance(every, dict):
        raise ValueError("the repository's index.yaml isn't an index")
    entries = every.get(chart)
    if not isinstance(entries, list):
        raise ValueError(f"the repository has no chart {chart}")
    out = []
    for e in entries[: MAX_VERSIONS * 4]:
        v = e.get("version") if isinstance(e, dict) else None
        if isinstance(v, (str, int, float)) and 0 < len(str(v)) <= 64:
            out.append(str(v))
        if len(out) == MAX_VERSIONS:
            break
    return out


# --- in a cluster -------------------------------------------------------------------------


async def listing(k: Any) -> dict[str, Any]:
    """The cluster's releases (from Helm's Secrets), and its HelmCharts: which release
    each made, and whether it's one installed here."""
    # their metadata only (a release's body is up to 1 MiB: a list of them all would be
    # over the client's cap), then the newest revision's body of each (review)
    listed = await k.request(
        "GET",
        "/api/v1/secrets",
        params={"labelSelector": f"owner=helm,status in ({LIVE})"},
        accept=METADATA,
    )
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for sec in (listed or {}).get("items") or []:
        r = release({**sec, "type": RELEASE_TYPE, "data": None})
        if r is None:
            continue
        key = (r["namespace"], r["name"])
        if key not in latest or r["revision"] > latest[key]["revision"]:
            latest[key] = {**r, "_secret": str((sec.get("metadata") or {}).get("name", ""))}
    for key, r in list(latest.items()):
        secret_name = r.pop("_secret")
        try:
            path = f"/api/v1/namespaces/{name(key[0])}/secrets/{name(secret_name, label=False)}"
            full = await k.get(path)
        except (KubeError, ValueError):
            continue
        got: dict[str, Any] | None = await asyncio.to_thread(release, full)
        latest[key] = got or r
    objs = (await k.get(ALL_CHARTS)).get("items") or []
    charts = [summary(c) for c in objs]
    by_release = {(c["stack"] or c["namespace"], c["name"]): c for c in charts}
    out = []
    for key, r in sorted(latest.items()):
        c = by_release.pop(key, None)
        out.append({**r, "helmchart": c})
    for c, obj in zip(
        charts, objs, strict=True
    ):  # made, not (yet) a release: installing, or its install failed
        if (c["stack"] or c["namespace"], c["name"]) in by_release:
            out.append(
                {
                    "name": c["name"],
                    "namespace": c["stack"],
                    "revision": 0,
                    "status": "deleting" if c["deleting"] else await _pending(k, obj),
                    "chart": c["chart"],
                    "chart_version": c["version"],
                    "app_version": "",
                    "updated": "",
                    "description": "",
                    "helmchart": c,
                }
            )
    return {"releases": out}


async def _job_of(k: Any, obj: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """A HelmChart's controller Job (its name, and itself or None): by the name its
    status gives, else the controller's own naming, and then only a Job it owns (a
    leftover of an earlier chart of that name isn't its; review). Only kube-system's."""
    meta = obj.get("metadata") or {}
    job_name = summary(obj)["job"]
    if meta.get("namespace", SYSTEM) != SYSTEM:
        return job_name, None
    try:
        got: dict[str, Any] = await k.get(
            f"/apis/batch/v1/namespaces/{SYSTEM}/jobs/{name(job_name, label=False)}"
        )
    except ValueError:
        return job_name, None
    except KubeError as e:
        if e.status != 404:
            raise
        return job_name, None
    owners = (got.get("metadata") or {}).get("ownerReferences") or []
    uid = meta.get("uid")
    if uid and owners and not any(o.get("uid") == uid for o in owners):
        return job_name, None
    return job_name, got


async def _pending(k: Any, obj: dict[str, Any]) -> str:
    """A chart with no release yet: installing, or its install failed (its Job says;
    review: it read "installing" for ever)."""
    from mcui.experimental.k3s import stacks  # it imports this module

    try:
        _, got = await _job_of(k, obj)
    except KubeError:
        return "installing"
    return "failed" if got and stacks._run(got)["state"] == "failed" else "installing"


async def mine_or_refuse(k: Any, release_name: str) -> dict[str, Any]:
    obj: dict[str, Any] = await k.get(f"{CHARTS}/{name(release_name)}")
    if not mine(obj):
        raise KubeError(
            f"{release_name} wasn't installed here (it's the app's own, k3s's, or kubectl's): "
            "change it there",
            409,
        )
    return obj


async def job_state(k: Any, obj: dict[str, Any]) -> dict[str, Any]:
    """The controller's last Job for a HelmChart: its state, and its pod's log's end."""
    from mcui.experimental.k3s import stacks  # it imports this module

    job_name, job = await _job_of(k, obj)
    if job is None:
        return {"job": job_name, "state": "gone", "reason": "", "log": ""}
    run = stacks._run(job)
    pods = (
        await k.get(f"/api/v1/namespaces/{SYSTEM}/pods", labelSelector=f"job-name={job_name}")
    ).get("items") or []
    log = ""
    if pods:
        newest = max(pods, key=lambda p: str((p.get("metadata") or {}).get("creationTimestamp")))
        pod = str((newest.get("metadata") or {}).get("name", ""))
        try:
            log = await k.logs(SYSTEM, pod, tail=60)
        except KubeError as e:
            log = f"(its log: {e})"
    return {"job": job_name, "state": run["state"], "reason": run["reason"], "log": log}
