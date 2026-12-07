"""Jobs and scheduled jobs (D102, K5d): the form's kinds ``job`` and ``cronjob``."""

from dataclasses import replace

import httpx
import pytest

from mcui.experimental.k3s import apps
from mcui.experimental.k3s import stacks as stacks_mod
from mcui.experimental.k3s.apps import AppSpec, Env, Mount, Port, Volume
from mcui.experimental.k3s.stacks import Owned, Problem, _about, _run
from tests.experimental.k3s.test_k3s import svc  # noqa: F401
from tests.experimental.k3s.test_stacks import k8s, stacks  # noqa: F401

CJ = "/apis/batch/v1/namespaces/ops/cronjobs/backup"
JOB = "/apis/batch/v1/namespaces/ops/jobs/migrate"
JOBS = "/apis/batch/v1/namespaces/ops/jobs"


def backup(**kw):
    return AppSpec(
        stack="ops",
        name="backup",
        image="alpine:3.21",
        kind="cronjob",
        schedule="0  3 * * *",
        time_zone="Europe/London",
        command=["sh", "-c", "date > /data/last"],
        env=[Env("TARGET", "nas")],
        **kw,
    )


def migrate(**kw):
    return AppSpec(
        stack="ops", name="migrate", image="example/migrate:1.0", kind="job", retries=1, **kw
    )


def test_checks():
    apps.check(backup(), {})
    apps.check(migrate(timeout_minutes=30), {})
    apps.check(replace(backup(), schedule="@daily", time_zone=""), {})
    bad = [
        (replace(migrate(), ports=[Port(80)]), "no ports"),
        (replace(migrate(), check=apps.Check("tcp", 80)), "no health check"),
        (replace(migrate(), replicas=2), "one pod at a time"),
        (replace(migrate(), retries=11), "retries"),
        (replace(migrate(), timeout_minutes=-1), "time limit"),
        (replace(migrate(), schedule="@daily"), "scheduled job"),
        (replace(migrate(), suspend=True), "scheduled job"),
        (replace(backup(), schedule="daily"), "isn't a schedule"),
        (replace(backup(), schedule="0 3 * *"), "isn't a schedule"),
        (replace(backup(), schedule="CRON_TZ=UTC 0 3 * * *"), "isn't a schedule"),
        (replace(backup(), time_zone="../etc"), "time zone"),
        (replace(backup(), concurrency="sometimes"), "overlapping"),
        (AppSpec(stack="ops", name="web", image="nginx", schedule="@daily"), "scheduled job"),
    ]
    for spec, why in bad:
        with pytest.raises(ValueError, match=why):
            apps.check(spec, {})


def test_objects():
    cj = apps.deployment(backup(volume=Volume(1, "/data", "cephfs")))
    assert cj["apiVersion"] == "batch/v1" and cj["kind"] == "CronJob"
    s = cj["spec"]
    assert s["schedule"] == "0 3 * * *"  # spaces made single
    assert s["timeZone"] == "Europe/London" and s["concurrencyPolicy"] == "Forbid"
    assert s["suspend"] is False and s["successfulJobsHistoryLimit"] == apps.RUNS_KEPT
    job = s["jobTemplate"]["spec"]
    assert job["backoffLimit"] == 2 and "activeDeadlineSeconds" not in job
    pod = job["template"]["spec"]
    assert pod["restartPolicy"] == "Never"
    assert pod["volumes"][0]["persistentVolumeClaim"]["claimName"] == "backup-data"
    assert s["jobTemplate"]["metadata"]["labels"]["app.kubernetes.io/name"] == "backup"
    assert apps.form_of(cj)["schedule"] == "0  3 * * *"
    j = apps.deployment(migrate(timeout_minutes=5))
    assert j["kind"] == "Job" and j["spec"]["activeDeadlineSeconds"] == 300
    assert j["spec"]["suspend"] is False and j["spec"]["backoffLimit"] == 1
    assert "timeZone" not in apps.deployment(replace(backup(), time_zone=""))["spec"]
    # the form round trip
    back = apps.spec_of("ops", apps.form_of(cj))
    assert (back.kind, back.schedule, back.time_zone, back.retries) == (
        "cronjob",
        "0  3 * * *",
        "Europe/London",
        2,
    )
    old = apps.spec_of("ops", {"name": "x", "image": "nginx"})  # from before K5d
    assert (old.concurrency, old.retries, old.timeout_minutes, old.suspend) == (
        "forbid",
        2,
        0,
        False,
    )
    assert apps.workload_path("ops", "backup", "CronJob") == CJ
    assert apps.workloads_path("ops", "job") == JOBS
    assert apps.kind_of("whatever") == "deployment"


def test_runs_said():
    def job(status, **spec):
        meta = {"name": "j", "creationTimestamp": "t0"}
        return {"metadata": meta, "spec": spec, "status": status}

    ok = {"conditions": [{"type": "Complete", "status": "True"}], "completionTime": "t2"}
    assert _run(job({**ok, "startTime": "t1"}))["state"] == "succeeded"
    failed = _run(
        job(
            {
                "failed": 3,
                "conditions": [
                    {"type": "Complete", "status": "False"},
                    {
                        "type": "Failed",
                        "status": "True",
                        "reason": "BackoffLimitExceeded",
                        "message": "Job has reached the specified backoff limit",
                        "lastTransitionTime": "t3",
                    },
                ],
            }
        )
    )
    assert failed["state"] == "failed" and failed["finished"] == "t3"
    assert failed["reason"].startswith("BackoffLimitExceeded: Job has")
    assert failed["failed_pods"] == 3 and failed["started"] == "t0"
    target = job({"conditions": [{"type": "FailureTarget", "status": "True", "reason": "X"}]})
    assert _run(target)["reason"] == "X"
    assert _run(job({}, suspend=True))["state"] == "suspended"
    assert _run(job({"active": 1}))["state"] == "running"
    assert _run(job({}))["state"] == "waiting"


def test_events_about_runs():
    """A CronJob's events: itself, the runs it owns and their pods; a Job's: its pods."""
    runs = {"backup-29012345", "backup-now-bcdfg"}
    cron = Owned("CronJob", "backup", {"CronJob": {"backup"}, "Job": runs}, runs)

    def ev(kind, name):
        return {"involvedObject": {"kind": kind, "name": name}}

    for kind, name in (
        ("CronJob", "backup"),
        ("Job", "backup-29012345"),
        ("Pod", "backup-29012345-bcdfg"),
        ("Job", "backup-now-bcdfg"),
        ("Pod", "backup-now-bcdfg-x2k9z"),
    ):
        assert _about(ev(kind, name), cron), name
    for kind, name in (
        ("Deployment", "backup-db"),
        ("Job", "backup-29099999"),  # not one of its runs: another CronJob's
        ("Pod", "backup-x2k9z"),
        ("CronJob", "backup-29012345"),  # a run's name, but another kind
    ):
        assert not _about(ev(kind, name), cron), name
    job = Owned("Job", "migrate", {"Job": {"migrate"}}, {"migrate"})
    assert _about(ev("Pod", "migrate-x2k9z"), job)
    assert not _about(ev("Pod", "migrate-db-x2k9z"), job)


async def test_a_scheduled_job(k8s, stacks):  # noqa: F811
    await stacks.deploy("web", backup(), {}, "admin")
    cj = k8s.objects[CJ]
    assert cj["spec"]["suspend"] is False  # made paused, then applied
    assert ("POST", "/apis/batch/v1/namespaces/ops/cronjobs") in k8s.calls
    cj["metadata"]["uid"] = "u1"
    listed = await stacks.apps("web")
    assert listed == [
        {
            "kind": "CronJob",
            "stack": "ops",
            "name": "backup",
            "images": ["alpine:3.21"],
            "ports": [],
            "replicas": 1,
            "ready": 0,
            "updated": 0,
            "managed": True,
            "state": "scheduled",
            "schedule": "0 3 * * *",
            "time_zone": "Europe/London",
            "last_run": "",
            "last_success": "",
        }
    ]
    # a run started by hand: owned by it, marked manual, its template's
    run = await stacks.run("web", "ops", "backup", "admin")
    assert run == "backup-now-bcdfg"
    made = k8s.objects[f"{JOBS}/{run}"]
    assert made["metadata"]["ownerReferences"][0]["uid"] == "u1"
    assert made["metadata"]["annotations"] == {stacks_mod.MANUAL: "manual"}
    assert made["spec"]["template"]["spec"]["containers"][0]["image"] == "alpine:3.21"
    # the run isn't an app of its own, nor listed as one
    assert [a["name"] for a in await stacks.apps("web")] == ["backup"]
    with pytest.raises(Problem) as e:
        await stacks.app("web", "ops", run)
    assert e.value.status == 404
    made["status"] = {"startTime": "2026-12-06T03:00:00Z", "active": 1}
    k8s.objects[f"{JOBS}/backup-29012345"] = {
        "metadata": {
            "name": "backup-29012345",
            "labels": {"app.kubernetes.io/name": "backup"},
            "ownerReferences": [{"kind": "CronJob", "name": "backup", "uid": "u1"}],
        },
        "status": {
            "startTime": "2026-12-05T03:00:00Z",
            "conditions": [{"type": "Complete", "status": "True"}],
        },
    }
    k8s.objects[f"{JOBS}/other"] = {  # another CronJob's of that name, made before
        "metadata": {
            "name": "other",
            "ownerReferences": [{"kind": "CronJob", "name": "backup", "uid": "old"}],
        }
    }
    k8s.objects["/api/v1/namespaces/ops/pods/backup-now-bcdfg-x2k9z"] = {
        "metadata": {
            "name": "backup-now-bcdfg-x2k9z",
            "labels": {
                "app.kubernetes.io/name": "backup",
                "app.kubernetes.io/managed-by": "microcloud-ui",
                "batch.kubernetes.io/job-name": run,
            },
        },
        "spec": {"containers": [{"name": "backup"}]},
        "status": {"phase": "Running"},
    }
    d = await stacks.app("web", "ops", "backup")
    assert [(r["name"], r["state"], r["manual"]) for r in d["runs"]] == [
        (run, "running", True),
        ("backup-29012345", "succeeded", False),
    ]
    assert [(p["name"], p["job"]) for p in d["pods"]] == [("backup-now-bcdfg-x2k9z", run)]
    assert d["form"]["schedule"] == "0  3 * * *"
    logs = await stacks.logs("web", "ops", "backup", "backup-now-bcdfg-x2k9z")
    assert "listening" in logs
    # its runs don't overlap (forbid): not while one runs
    cj["status"] = {"active": [{"name": run}]}
    with pytest.raises(Problem, match="don't overlap") as e:
        await stacks.run("web", "ops", "backup", "admin")
    assert e.value.status == 409
    assert (await stacks.apps("web"))[0]["state"] == "running"
    # paused, through its form: an edit keeps it
    await stacks.pause("web", "ops", "backup", True, "admin")
    assert k8s.objects[CJ]["spec"]["suspend"] is True
    assert apps.form_of(k8s.objects[CJ])["suspend"] is True
    k8s.objects[CJ].pop("status")
    assert (await stacks.apps("web"))[0]["state"] == "paused"
    # edited in place
    await stacks.update("web", replace(backup(), image="alpine:3.22", suspend=True), {}, "a")
    assert k8s.objects[CJ]["spec"]["suspend"] is True
    tmpl = k8s.objects[CJ]["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    assert tmpl["containers"][0]["image"] == "alpine:3.22"
    await stacks.set_image("web", "ops", "backup", "alpine:3.23", "a")
    tmpl = k8s.objects[CJ]["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    assert tmpl["containers"][0]["image"] == "alpine:3.23"
    # no restart, no scale: a job runs
    for call in (
        stacks.restart("web", "ops", "backup", "a"),
        stacks.scale("web", "ops", "backup", 2, "a"),
    ):
        with pytest.raises(Problem, match="is a job"):
            await call
    actions = [a[0][1] for a in stacks.audits]
    assert "k3s.app.run" in actions and "k3s.app.pause" in actions
    # deleted with its runs (background propagation)
    await stacks.delete("web", "ops", "backup", True, "admin")
    assert CJ not in k8s.objects


async def test_a_job_runs_again(k8s, stacks, monkeypatch):  # noqa: F811
    await stacks.deploy("web", migrate(), {}, "admin")
    job = k8s.objects[JOB]
    assert job["kind"] == "Job" and job["spec"]["suspend"] is False
    job["spec"]["selector"] = {"matchLabels": {"batch.kubernetes.io/controller-uid": "u2"}}
    job["status"] = {"failed": 2, "conditions": [{"type": "Failed", "status": "True"}]}
    d = await stacks.app("web", "ops", "migrate")
    assert [r["state"] for r in d["runs"]] == ["failed"] and d["pods"] == []
    assert (await stacks.apps("web"))[0]["state"] == "failed"
    # run again: the same Job, made again (a Job can't change)
    assert await stacks.run("web", "ops", "migrate", "admin") == "migrate"
    assert "status" not in k8s.objects[JOB]
    assert ("DELETE", JOB) in k8s.calls
    # an edit runs it again with the new form
    await stacks.update("web", replace(migrate(), image="example/migrate:1.1"), {}, "a")
    img = k8s.objects[JOB]["spec"]["template"]["spec"]["containers"][0]["image"]
    assert img == "example/migrate:1.1"
    await stacks.set_image("web", "ops", "migrate", "example/migrate:1.2", "admin")
    img = k8s.objects[JOB]["spec"]["template"]["spec"]["containers"][0]["image"]
    assert img == "example/migrate:1.2"
    with pytest.raises(Problem, match="kind can't change"):
        await stacks.update("web", replace(backup(), name="migrate"), {}, "admin")
    with pytest.raises(Problem, match="isn't a scheduled job"):
        await stacks.pause("web", "ops", "migrate", True, "admin")
    # its last run slow to go: said, not made twice
    monkeypatch.setattr(stacks_mod, "RERUN_TRIES", 2)
    monkeypatch.setattr(stacks_mod, "RERUN_WAIT", 0)
    real = type(k8s).__call__

    def sticky(self, request):
        if request.method == "DELETE":
            return httpx.Response(200, json={})  # being deleted, not gone yet
        return real(self, request)

    monkeypatch.setattr(type(k8s), "__call__", sticky)
    with pytest.raises(Problem, match="still being removed"):
        await stacks.run("web", "ops", "migrate", "admin")
    monkeypatch.setattr(type(k8s), "__call__", real)
    # no form: run again from what?
    k8s.objects[JOB]["metadata"]["annotations"] = {}
    with pytest.raises(Problem, match="no form to run again"):
        await stacks.run("web", "ops", "migrate", "admin")
    await stacks.delete("web", "ops", "migrate", True, "admin")
    assert JOB not in k8s.objects


async def test_jobs_and_claims(k8s, stacks):  # noqa: F811
    db = AppSpec(stack="ops", name="db", image="postgres:17", volume=Volume(1, "/data"))
    await stacks.deploy("web", db, {}, "admin")
    # the db's one-writer claim: not a job's too
    with pytest.raises(Problem, match="db uses claim db-data"):
        await stacks.deploy("web", backup(mounts=[Mount("db-data", "/db")]), {}, "admin")
    # a job's own claim is in use by it: not another's
    await stacks.deploy("web", backup(volume=Volume(1, "/data", "cephfs")), {}, "admin")
    users = await stacks._claim_users(stacks._kube("web"), "ops")
    assert users["backup-data"] == {"backup"} and users["db-data"] == {"db"}
    with pytest.raises(Problem, match="backup uses claim backup-data"):
        await stacks.deploy("web", migrate(mounts=[Mount("backup-data", "/b")]), {}, "admin")
    # a stack with jobs isn't deleted unasked
    await stacks.deploy("web", migrate(), {}, "admin")
    with pytest.raises(Problem, match=r"still has apps \(backup, db, migrate\)"):
        await stacks.delete_stack("web", "ops", False, False, "admin")
    # a job that can't be made leaves nothing behind
    k8s.fail_apply = True
    with pytest.raises(Problem):
        await stacks.deploy("web", replace(migrate(), name="seed"), {}, "admin")
    assert "/apis/batch/v1/namespaces/ops/jobs/seed" not in k8s.objects


async def test_yaml_of_a_job(k8s, stacks):  # noqa: F811
    await stacks.deploy("web", backup(), {}, "admin")
    y = await stacks.yaml("web", "ops", "backup")
    assert y["kind"] == "CronJob"
    y["spec"]["schedule"] = "@hourly"
    await stacks.set_yaml("web", "ops", "backup", y, "admin")
    assert k8s.objects[CJ]["spec"]["schedule"] == "@hourly"
    with pytest.raises(Problem, match="batch/v1"):
        await stacks.set_yaml("web", "ops", "backup", {**y, "apiVersion": "apps/v1"}, "a")
    web = AppSpec(stack="ops", name="web", image="nginx:1.27")
    await stacks.deploy("web", web, {}, "admin")
    with pytest.raises(Problem, match="isn't a job"):
        await stacks.run("web", "ops", "web", "admin")


async def test_routes(svc, k8s):  # noqa: F811
    from mcui.api.deps import CSRF_HEADER
    from mcui.main import create_app
    from tests.experimental.k3s.test_k3s import FakeOps, finish, spec
    from tests.experimental.k3s.test_stacks import KUBECONFIG
    from tests.test_api import client, login

    app = create_app(services=svc, static_dir=None)
    k = svc.experimental["k3s"]
    ops = FakeOps()
    k.ops = lambda: ops
    k.poll = 0
    base = "/api/experimental/k3s/projects/web"
    body = {
        "stack": "ops",
        "name": "backup",
        "image": "alpine:3.21",
        "kind": "cronjob",
        "schedule": "@daily",
        "retries": 0,
        "timeout_minutes": 60,
    }
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        await k.create("web", spec(1), "admin")
        await finish(k)
        k._set("web", kubeconfig=KUBECONFIG)
        r = await c.post(f"{base}/apps", json={**body, "schedule": "soon"}, headers=h)
        assert r.status_code == 400 and "isn't a schedule" in r.text
        r = await c.post(f"{base}/apps", json=body, headers=h)
        assert r.status_code == 200, r.text
        cj = k8s.objects[CJ]
        assert cj["spec"]["jobTemplate"]["spec"]["activeDeadlineSeconds"] == 3600
        cj["metadata"]["uid"] = "u1"  # as the API server gives it
        r = await c.post(f"{base}/apps/ops/backup/run", headers=h)
        assert r.json() == {"status": "started", "run": "backup-now-bcdfg"}
        r = await c.post(f"{base}/apps/ops/backup/pause", json={"paused": True}, headers=h)
        assert r.json() == {"status": "paused"}
        r = await c.post(f"{base}/apps/ops/backup/pause", json={"paused": False}, headers=h)
        assert r.json() == {"status": "resumed"}
        assert k8s.objects[CJ]["spec"]["suspend"] is False
        r = await c.get(f"{base}/apps/ops/backup")
        assert r.json()["runs"][0]["manual"] is True
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        assert (await c.post(f"{base}/apps/ops/backup/run", headers=h)).status_code == 403
        r = await c.post(f"{base}/apps/ops/backup/pause", json={"paused": True}, headers=h)
        assert r.status_code == 403


async def test_review_fixes(k8s, stacks, monkeypatch):  # noqa: F811
    # runs that may overlap can't share a one-writer volume
    with pytest.raises(ValueError, match="one writer"):
        apps.check(backup(concurrency="allow", volume=Volume(1, "/d")), {})
    apps.check(backup(concurrency="allow", volume=Volume(1, "/d", "cephfs")), {})
    db = AppSpec(stack="ops", name="db", image="postgres:17", volume=Volume(1, "/data"))
    await stacks.deploy("web", db, {}, "admin")
    await stacks.delete("web", "ops", "db", True, "admin")  # its claim kept, free
    with pytest.raises(Problem, match="runs mustn't overlap"):
        await stacks.deploy(
            "web", backup(concurrency="allow", mounts=[Mount("db-data", "/db")]), {}, "admin"
        )
    with pytest.raises(Problem, match="runs mustn't overlap"):
        claim = Volume(1, "/db", "ceph", "db-data")
        await stacks.deploy("web", backup(concurrency="allow", volume=claim), {}, "admin")
    # run again: only the run that was read is deleted
    await stacks.deploy("web", migrate(), {}, "admin")
    k8s.objects[JOB]["metadata"]["uid"] = "u1"
    real = stacks_mod._find

    async def stale(k, stack, name):
        got = await real(k, stack, name)
        return {**got, "metadata": {**got["metadata"], "uid": "u0"}}  # read before a rerun

    monkeypatch.setattr(stacks_mod, "_find", stale)
    with pytest.raises(Problem, match="run again meanwhile"):
        await stacks.run("web", "ops", "migrate", "admin")
    assert k8s.objects[JOB]["metadata"]["uid"] == "u1"  # the newer one kept
    monkeypatch.setattr(stacks_mod, "_find", real)
    # one the cluster would refuse: tried first, the last run kept
    real_call = type(k8s).__call__

    def refuse(self, request):
        if request.method == "POST" and request.url.params.get("dryRun"):
            return httpx.Response(403, json={"message": "exceeded quota: count/jobs"})
        return real_call(self, request)

    monkeypatch.setattr(type(k8s), "__call__", refuse)
    with pytest.raises(Problem, match="exceeded quota"):
        await stacks.run("web", "ops", "migrate", "admin")
    assert JOB in k8s.objects

    # refused after its delete all the same: said
    def late(self, request):
        if request.method == "POST" and not request.url.params.get("dryRun"):
            return httpx.Response(403, json={"message": "admission refused"})
        return real_call(self, request)

    monkeypatch.setattr(type(k8s), "__call__", late)
    with pytest.raises(Problem, match="its last run was removed"):
        await stacks.run("web", "ops", "migrate", "admin")
    monkeypatch.setattr(type(k8s), "__call__", real_call)


async def test_a_rerun_racing_another(k8s, stacks, monkeypatch):  # noqa: F811
    """Another run made between the delete and the wait: not deleted, said."""
    await stacks.deploy("web", migrate(), {}, "admin")
    k8s.objects[JOB]["metadata"]["uid"] = "u1"
    real_call = type(k8s).__call__

    def swap(self, request):
        out = real_call(self, request)
        if request.method == "DELETE" and request.url.path == JOB:
            self.objects[JOB] = {"metadata": {"name": "migrate", "uid": "u2"}}  # someone's
        return out

    monkeypatch.setattr(type(k8s), "__call__", swap)
    with pytest.raises(Problem, match="run again meanwhile"):
        await stacks.run("web", "ops", "migrate", "admin")
