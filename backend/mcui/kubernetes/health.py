"""A cluster's own health (D109): k3s bugs the app works round, and its charts that keep
failing.

**Known fixes.** k3s ships charts of its own (Traefik, the Gateway API CRDs) as HelmCharts
in ``kube-system``, installed by its Helm controller. A k3s release can ship one that
can't install: v1.37.3's ``gateway-api-crd`` sets ``takeOwnership`` and ``forceConflicts``
together, which turns server-side apply off while asking for one of its options, and
Helm 4 refuses every upgrade; the controller retries at once, for ever (k3s#15097). The
app recognises such a chart by its state, not by a version number, and gives it a
HelmChartConfig (k3s's documented way to override a packaged chart) turning
``forceConflicts`` off. Once the chart no longer needs it, the app takes it away again.

**Charts failing.** Any HelmChart whose Helm release stays failed or pending, read from
Helm's own Secrets (their labels only), is reported after ``FAILING_FOR`` seconds: k3s's
retries make no noise of their own, only load.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from mcui.kubernetes import helm
from mcui.kubernetes.apps import MANAGED
from mcui.kubernetes.kube import FIELD_MANAGER, Kube, KubeError, name

SYSTEM = "kube-system"
CONFIGS = f"/apis/helm.cattle.io/v1/namespaces/{SYSTEM}/helmchartconfigs"
FIX_ANNOTATION = "microcloud-ui/fix"
FAILING_FOR = 600  # a chart failing this long is reported
PENDING_FOR = 180  # a release pending (installing, upgrading) this long is shown as stuck
BAD = {"failed", "pending-install", "pending-upgrade", "pending-rollback"}
EVERY = 60  # seconds between checks of each live cluster


@dataclass(frozen=True)
class Fix:
    """One k3s bug the app works round, for every chart it's found on."""

    id: str
    title: str
    link: str

    def needed(self, chart: dict[str, Any]) -> bool:
        spec = chart.get("spec") or {}
        return (
            spec.get("takeOwnership") is True
            and spec.get("forceConflicts") is True
            # a string in the CRD: "true", "false" or "auto" (auto is off with
            # takeOwnership, as the issue says)
            and str(spec.get("serverSide", "")).lower() != "true"
        )

    def spec(self, chart: dict[str, Any]) -> dict[str, Any]:
        """The fields the config sets: forceConflicts off, and the chart's own failure
        policy kept (a HelmChartConfig without one falls back to the CRD's default,
        "reinstall", which uninstalls a failed release, CRDs and all; review)."""
        policy = (chart.get("spec") or {}).get("failurePolicy") or "retry"
        return {"forceConflicts": False, "failurePolicy": policy}


FIXES = [
    Fix(
        id="force-conflicts",
        title="k3s's chart asks Helm for forceConflicts without server-side apply, which "
        "Helm refuses: forceConflicts turned off",
        link="https://github.com/k3s-io/k3s/issues/15097",
    ),
]
# refused (4xx), not quietly dropped, if this k3s's HelmChartConfig lacks a field (review)
STRICT = {"fieldManager": FIELD_MANAGER, "fieldValidation": "Strict"}
FIELDS = "fields="  # an annotation's "<id>:fields=a,b": fields added to someone's config


def _config_path(chart: str) -> str:
    return f"{CONFIGS}/{name(chart, label=False)}"


def _mark(config: dict[str, Any] | None) -> str:
    return str(
        (((config or {}).get("metadata") or {}).get("annotations") or {}).get(FIX_ANNOTATION) or ""
    )


async def _take_away(k: Kube, cname: str, config: dict[str, Any], fix: Fix) -> None:
    """The app's part of ``config`` removed: the whole config when it's all the app's,
    else only the fields it set (someone may have added values since; review)."""
    mark = _mark(config)
    spec = config.get("spec") or {}
    if mark == fix.id:
        added = ["forceConflicts", "failurePolicy"]
        if not set(spec) - set(added):
            await k.delete(_config_path(cname))
            return
    else:
        added = mark.split(FIELDS, 1)[1].split(",") if FIELDS in mark else ["forceConflicts"]
    patch = {"metadata": {"annotations": {FIX_ANNOTATION: None}}, "spec": dict.fromkeys(added)}
    await k.patch(_config_path(cname), patch)


async def apply_fixes(k: Kube) -> list[dict[str, str]]:
    """Give each of k3s's charts that needs a known fix its HelmChartConfig, and take
    away the app's where it's no longer needed (its chart fixed, or gone). Charts
    installed here are left alone: they're their owner's. Returns the fixes in place:
    [{chart, fix, title, link}]."""
    charts = {
        str((c.get("metadata") or {}).get("name") or ""): c
        for c in (await k.get(helm.CHARTS)).get("items") or []
        if not helm.mine(c)
    }
    configs = {
        str((c.get("metadata") or {}).get("name")): c
        for c in (await k.get(CONFIGS)).get("items") or []
    }
    done = []
    for fix in FIXES:
        for cname, chart in charts.items():
            config = configs.get(cname)
            ours = _mark(config).startswith(fix.id)
            if not fix.needed(chart):
                if ours and config is not None:
                    await _take_away(k, cname, config, fix)
                continue
            want = fix.spec(chart)
            if config is None:
                body = {
                    "apiVersion": "helm.cattle.io/v1",
                    "kind": "HelmChartConfig",
                    "metadata": {
                        "name": cname,
                        "namespace": SYSTEM,
                        "labels": MANAGED,
                        "annotations": {FIX_ANNOTATION: fix.id},
                    },
                    "spec": want,
                }
                await k.request("POST", CONFIGS, body=body, params=STRICT)
            elif not ours:
                have = config.get("spec") or {}
                if "forceConflicts" in have:
                    continue  # someone set it themselves: theirs to decide
                # someone's own config (values, say): only the missing fields added,
                # named in the mark so that only they are taken away again
                added = {k_: v for k_, v in want.items() if k_ not in have}
                mark = f"{fix.id}:{FIELDS}{','.join(added)}"
                await k.request(
                    "PATCH",
                    _config_path(cname),
                    body={"metadata": {"annotations": {FIX_ANNOTATION: mark}}, "spec": added},
                    params=STRICT,
                    content_type="application/merge-patch+json",
                )
            # in place only if it stuck: read back (review)
            got = (await k.get(_config_path(cname))).get("spec") or {}
            if got.get("forceConflicts") is not False:
                raise KubeError(f"{cname}'s HelmChartConfig didn't keep forceConflicts: false")
            done.append({"chart": cname, "fix": fix.id, "title": fix.title, "link": fix.link})
        # the app's configs for charts that are gone (or now someone's own): taken away
        for cname, config in configs.items():
            if cname not in charts and _mark(config).startswith(fix.id):
                await _take_away(k, cname, config, fix)
    return done


async def chart_states(k: Kube) -> list[dict[str, Any]]:
    """Each HelmChart's Helm release, from the newest revision's Secret labels:
    [{chart, namespace, status, revision}]. A chart with no release yet is "failed" when
    its install Job failed (a wrong repository or version: Helm never stores a release;
    review), else ""."""
    charts = (await k.get(helm.ALL_CHARTS)).get("items") or []
    listed = await k.request(
        "GET",
        "/api/v1/secrets",
        params={"labelSelector": "owner=helm"},
        accept=helm.METADATA,
    )
    newest: dict[tuple[str, str], tuple[int, str]] = {}
    for sec in (listed or {}).get("items") or []:
        meta = sec.get("metadata") or {}
        labels = meta.get("labels") or {}
        try:
            version = int(labels.get("version") or 0)
        except ValueError:
            continue
        key = (str(meta.get("namespace") or ""), str(labels.get("name") or ""))
        if key not in newest or version > newest[key][0]:
            newest[key] = (version, str(labels.get("status") or ""))
    out = []
    for c in charts:
        meta, spec = c.get("metadata") or {}, c.get("spec") or {}
        cname, ns = str(meta.get("name") or ""), str(meta.get("namespace") or SYSTEM)
        target = str(spec.get("targetNamespace") or ns)
        revision, status = newest.get((target, cname), (0, ""))
        if not status and await helm._pending(k, c) == "failed":
            status = "failed"
        out.append({"chart": cname, "namespace": target, "status": status, "revision": revision})
    return out


@dataclass
class Failing:
    """A chart seen failing: since when, and at which revision then."""

    since: float
    first_revision: int
    status: str
    revision: int
    chart: str = ""
    namespace: str = ""

    def shown(self, now: float) -> bool:
        """Worth showing: failed, or pending (installing, upgrading) for a while."""
        return self.status == "failed" or now - self.since >= PENDING_FOR


def track(seen: dict[str, Failing], states: list[dict[str, Any]], now: float) -> dict[str, Failing]:
    """``seen`` brought up to date with ``states``: failing charts kept (with their first
    sighting), recovered ones dropped. Keyed by namespace/chart: two of one name in
    different namespaces are two (review)."""
    out: dict[str, Failing] = {}
    for s in states:
        if s["status"] not in BAD:
            continue
        key = f"{s['namespace']}/{s['chart']}"
        before = seen.get(key)
        since, first = (
            (now, s["revision"]) if before is None else (before.since, before.first_revision)
        )
        out[key] = Failing(since, first, s["status"], s["revision"], s["chart"], s["namespace"])
    return out


async def check(k: Kube, seen: dict[str, Failing], now: float) -> dict[str, Any]:
    """One look at a cluster: fixes applied, charts failing. A failure in one half leaves
    the other's answer standing."""
    out: dict[str, Any] = {"fixes": [], "failing": seen, "error": ""}
    try:
        out["fixes"] = await apply_fixes(k)
    except KubeError as e:
        out["error"] = f"applying k3s fixes: {e}"
    try:
        out["failing"] = track(seen, await chart_states(k), now)
    except KubeError as e:
        out["error"] = f"{out['error']}; " if out["error"] else ""
        out["error"] += f"reading charts: {e}"
    return out
