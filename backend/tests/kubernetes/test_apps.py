"""Apps and stacks as Kubernetes objects (D102, K3a): what the deploy form makes, and what
it refuses."""

import json

import pytest

from mcui.kubernetes import apps
from mcui.kubernetes.apps import AppSpec, Check, Env, Port, Volume


def web(**kw):
    base = {
        "stack": "shop",
        "name": "web",
        "image": "ghcr.io/example/web:1.4",
        "env": [
            Env("DB_HOST", "db:5432"),
            Env("DB_PASSWORD", "", "db-password"),
        ],
        "secret_env": ["API_KEY"],
        "ports": [Port(8080, name="http")],
        "cpu": "500m",
        "memory": "256Mi",
        "check": Check("http", 8080, "/healthz"),
    }
    return AppSpec(**{**base, **kw})


def test_a_stack_is_a_namespace_under_pod_security():
    ns = apps.namespace("shop")
    labels = ns["metadata"]["labels"]
    assert labels["pod-security.kubernetes.io/enforce"] == "baseline"
    assert labels["app.kubernetes.io/managed-by"] == "microcloud-ui"
    with pytest.raises(ValueError):
        apps.namespace("Shop")


def test_an_app():
    spec = web()
    apps.check(spec, {"API_KEY": "s3cret"})
    d = apps.deployment(spec)
    c = d["spec"]["template"]["spec"]["containers"][0]
    assert d["metadata"]["namespace"] == "shop" and c["image"] == "ghcr.io/example/web:1.4"
    assert c["env"] == [
        {"name": "DB_HOST", "value": "db:5432"},
        {
            "name": "DB_PASSWORD",
            "valueFrom": {"secretKeyRef": {"name": "stack-secrets", "key": "db-password"}},
        },
        {"name": "API_KEY", "valueFrom": {"secretKeyRef": {"name": "web-env", "key": "API_KEY"}}},
    ]
    assert c["resources"] == {
        "requests": {"cpu": "500m", "memory": "256Mi"},
        "limits": {"cpu": "500m", "memory": "256Mi"},
    }
    assert c["readinessProbe"]["httpGet"] == {"path": "/healthz", "port": 8080}
    assert c["livenessProbe"]["initialDelaySeconds"] == 30
    assert d["spec"]["strategy"] == {"type": "RollingUpdate"} and "volumes" not in d["spec"]
    # the form kept, for Edit: never a secret value
    form = apps.form_of(d)
    assert form["image"] == "ghcr.io/example/web:1.4" and form["secret_env"] == ["API_KEY"]
    assert "s3cret" not in json.dumps(d)
    svc = apps.service(spec)
    assert svc["metadata"]["name"] == "web"  # reached as web:8080 in the stack
    assert svc["spec"]["ports"] == [
        {"name": "http", "port": 8080, "targetPort": 8080, "protocol": "TCP"}
    ]
    assert apps.service(web(ports=[])) is None and apps.claim(spec) is None
    s = apps.secret(spec, {"API_KEY": "s3cret"})
    assert s["metadata"]["name"] == "web-env" and s["stringData"] == {"API_KEY": "s3cret"}


def test_a_database_with_a_volume():
    db = AppSpec(
        stack="shop",
        name="db",
        image="postgres:17",
        env=[Env("POSTGRES_PASSWORD", "", "db-password")],
        ports=[Port(5432)],
        volume=Volume(10, "/var/lib/postgresql/data"),
        check=Check("tcp", 5432),
    )
    apps.check(db, {})
    d = apps.deployment(db)
    pod = d["spec"]["template"]["spec"]
    assert d["spec"]["strategy"] == {"type": "Recreate"}  # one writer at a time
    assert pod["volumes"] == [{"name": "data", "persistentVolumeClaim": {"claimName": "db-data"}}]
    assert pod["containers"][0]["volumeMounts"][0]["mountPath"] == "/var/lib/postgresql/data"
    assert pod["containers"][0]["readinessProbe"]["tcpSocket"] == {"port": 5432}
    pvc = apps.claim(db)
    assert pvc["spec"]["accessModes"] == ["ReadWriteOnce"]
    assert pvc["spec"]["storageClassName"] == "ceph"
    assert pvc["spec"]["resources"]["requests"]["storage"] == "10Gi"
    shared = apps.claim(AppSpec("shop", "files", "nginx", volume=Volume(5, "/srv", "cephfs")))
    assert shared["spec"]["accessModes"] == ["ReadWriteMany"]
    s = apps.stack_secret("shop", {"db-password": "x"})
    assert s["metadata"]["name"] == "stack-secrets"
    with pytest.raises(ValueError):
        apps.stack_secret("shop", {"bad key!": "x"})


@pytest.mark.parametrize(
    ("change", "values", "says"),
    [
        ({"name": "Web"}, {}, "app name"),
        ({"name": "stack-secrets"}, {}, "the stack's own"),
        ({"stack": "a/b"}, {}, "stack name"),
        ({"image": "bad image"}, {}, "image reference"),
        ({"image": "../etc"}, {}, "image reference"),
        ({"replicas": 21}, {}, "replicas"),
        ({"env": [Env("1BAD")]}, {}, "environment variable name"),
        ({"env": [Env("A"), Env("A")]}, {}, "set twice"),
        ({"env": [Env("A", "", "no way")]}, {}, "stack secret"),
        ({}, {"OTHER": "x"}, "isn't listed"),
        ({"ports": [Port(0)]}, {}, "1 to 65535"),
        ({"ports": [Port(80, "SCTP")]}, {}, "TCP or UDP"),
        ({"ports": [Port(80), Port(80)]}, {}, "twice"),
        ({"volume": Volume(5, "/d", "nfs")}, {}, "storage"),
        ({"volume": Volume(0, "/d")}, {}, "1 to 4096"),
        ({"volume": Volume(5, "d")}, {}, "mount path"),
        ({"volume": Volume(5, "/d"), "replicas": 2}, {}, "one replica"),
        ({"cpu": "lots"}, {}, "CPU amount"),
        ({"check": Check("grpc", 80)}, {}, "http or tcp"),
        ({"check": Check("http", 80, "healthz")}, {}, "starts with /"),
    ],
)
def test_refused(change, values, says):
    with pytest.raises(ValueError, match=says):
        apps.check(web(**change), values)


def test_form_of_others():
    assert apps.form_of({"metadata": {"name": "x"}}) is None  # kubectl's or Helm's
    bad = {"metadata": {"annotations": {apps.SPEC_ANNOTATION: "{not json"}}}
    assert apps.form_of(bad) is None


# --- K3b: files, existing claims, pulling, registries, the form back --------------------


def test_config_files_claims_pull_and_registries():
    from mcui.kubernetes.apps import File

    spec = web(
        files=[File("/etc/app/app.toml", "port = 8080\n"), File("/etc/app/extra.conf", "x")],
        volume=Volume(5, "/data", "ceph", claim="old-data"),
        registry="ghcr.io",
        replicas=1,
    )
    apps.check(spec, {})
    d = apps.deployment(spec)
    pod = d["spec"]["template"]["spec"]
    c = pod["containers"][0]
    assert c["volumeMounts"][1:] == [
        {"name": "files", "mountPath": "/etc/app/app.toml", "subPath": "file-0", "readOnly": True},
        {
            "name": "files",
            "mountPath": "/etc/app/extra.conf",
            "subPath": "file-1",
            "readOnly": True,
        },
    ]
    assert {"name": "files", "configMap": {"name": "web-files"}} in pod["volumes"]
    # an existing claim: mounted, not made
    assert {"name": "data", "persistentVolumeClaim": {"claimName": "old-data"}} in pod["volumes"]
    assert apps.claim(spec) is None
    assert apps.config_files(spec)["data"] == {"file-0": "port = 8080\n", "file-1": "x"}
    assert apps.config_files(web()) is None
    assert pod["imagePullSecrets"] == [{"name": "web-pull"}]
    sec = apps.pull_secret(spec, "me", "tok")
    cfg = json.loads(sec["stringData"][".dockerconfigjson"])
    assert sec["type"] == "kubernetes.io/dockerconfigjson"
    assert cfg["auths"]["ghcr.io"]["auth"] == "bWU6dG9r"  # me:tok
    # pulling: a moving tag always, a fixed one if not present, a digest never again
    for image, policy in [
        ("nginx", "Always"),
        ("nginx:latest", "Always"),
        ("nginx:1.27", "IfNotPresent"),
        ("registry.example:5000/app", "Always"),
        ("app@sha256:" + "a" * 64, "IfNotPresent"),
    ]:
        assert apps.pull_policy(AppSpec("s", "a", image)) == policy, image
    assert apps.pull_policy(AppSpec("s", "a", "nginx:1.27", pull="always")) == "Always"
    # the form kept on the app comes back as the same spec
    assert apps.spec_of("shop", apps.form_of(d)) == spec
    old = {"name": "web", "image": "nginx"}  # a K3a form: new keys take defaults
    assert apps.spec_of("shop", old) == AppSpec("shop", "web", "nginx")


@pytest.mark.parametrize(
    ("change", "says"),
    [
        ({"files": [apps.File("etc/x", "")]}, "file path"),
        ({"files": [apps.File("/etc/", "")]}, "file path"),
        ({"files": [apps.File("/a/../b", "")]}, "file path"),
        ({"files": [apps.File("/a", ""), apps.File("/a", "")]}, "twice"),
        ({"files": [apps.File(f"/f{i}", "") for i in range(21)]}, "at most 20"),
        ({"files": [apps.File("/big", "x" * (513 * 1024))]}, "KiB together"),
        ({"pull": "sometimes"}, "pull"),
        ({"registry": "https://ghcr.io"}, "registry host"),
        ({"volume": Volume(5, "/d", claim="Bad Claim")}, "claim name"),
    ],
)
def test_k3b_refused(change, says):
    with pytest.raises(ValueError, match=says):
        apps.check(web(**change), {})


def test_a_volume_started_from_another_claim():
    """D116: a seed claim's files copied in before the first start, only into an empty
    volume (a new ext4 one holds lost+found), mounted read-only; kept in the form."""
    spec = AppSpec("games", "mc", "x:1", volume=Volume(10, "/data", seed="old-world"))
    apps.check(spec, {})
    pod = apps.deployment(spec)["spec"]["template"]["spec"]
    init = pod["initContainers"][0]
    assert init["image"] == apps.SEED_IMAGE and init["command"][:2] == ["sh", "-c"]
    script = init["command"][2]
    # staged, moved into place, then marked: a failed copy is tried again, never taken
    # for the app's files; the files take the volume's owner (review; run under BusyBox)
    assert "cp -a /seed/. .mcui-seeding/" in script and f"touch {apps.SEED_MARK}" in script
    assert script.index("cp -a") < script.index("-exec mv") < script.index("touch")
    assert 'chown -R "$(stat -c %u:%g .)"' in script and "lost+found" in script
    assert init["volumeMounts"] == [
        {"name": "data", "mountPath": "/target"},
        {"name": "seed", "mountPath": "/seed", "readOnly": True},
    ]
    assert {
        "name": "seed",
        "persistentVolumeClaim": {"claimName": "old-world", "readOnly": True},
    } in pod["volumes"]
    form = apps.form_of(apps.deployment(spec))
    assert form and apps.spec_of("games", form).volume == spec.volume
    # a StatefulSet's replicas each start from it too (their own data claims)
    sts = apps.deployment(AppSpec(**{**spec.__dict__, "kind": "statefulset"}))
    assert sts["spec"]["template"]["spec"]["initContainers"][0]["name"] == "seed"
    # a one-writer seed (found when deployed): pods replaced, not rolled, as for its volume
    cephfs = AppSpec("games", "mc", "x:1", volume=Volume(10, "/data", "cephfs", seed="old-world"))
    assert apps.deployment(cephfs)["spec"]["strategy"] == {"type": "RollingUpdate"}
    cephfs.volume.seed_one_writer = True
    assert apps.deployment(cephfs)["spec"]["strategy"] == {"type": "Recreate"}
    # none: no init container
    plain = AppSpec("games", "mc", "x:1", volume=Volume(10, "/data"))
    assert "initContainers" not in apps.deployment(plain)["spec"]["template"]["spec"]


@pytest.mark.parametrize(
    "volume, kind, says",
    [
        (Volume(1, "/data", seed="Bad_Name"), "deployment", "claim name"),
        (Volume(1, "/data", seed="mc-data"), "deployment", "start from itself"),
        (Volume(1, "/data", claim="kept", seed="kept"), "deployment", "only a new volume"),
        (Volume(1, "/data", seed="old"), "job", "a job's volume can't start"),
        # a StatefulSet's replicas' own claims (review)
        (Volume(1, "/data", seed="data-mc-0"), "statefulset", "start from itself"),
    ],
)
def test_a_seed_refused(volume, kind, says):
    spec = AppSpec("games", "mc", "x:1", volume=volume, kind=kind)
    with pytest.raises(ValueError, match=says):
        apps.check(spec, {})


def test_a_volume_made_over_to_the_apps_user():
    """D116 review: an image running as its own user (Grafana's 472) gets its new volume's
    top folder, and only that: never a pod-wide fsGroup (it would change files on
    read-write NFS shares). The owner first, so a seed's files take it too."""
    v = Volume(5, "/var/lib/grafana", owner="472:472", seed="old")
    spec = AppSpec("mon", "grafana", "x:1", volume=v)
    apps.check(spec, {})
    pod = apps.deployment(spec)["spec"]["template"]["spec"]
    assert [c["name"] for c in pod["initContainers"]] == ["owner", "seed"]
    assert pod["initContainers"][0]["command"] == ["chown", "472:472", "/target"]
    assert pod["initContainers"][0]["volumeMounts"] == [{"name": "data", "mountPath": "/target"}]
    assert "securityContext" not in pod
    form = apps.form_of(apps.deployment(spec))
    assert form and apps.spec_of("mon", form).volume.owner == "472:472"
    for bad, says in (
        (Volume(5, "/d", owner="grafana"), "a user id, or uid:gid"),
        (Volume(5, "/d", claim="nas-share", owner="472"), "only a new volume"),
        (Volume(5, "/d", claim="nas-share", seed="old"), "only a new volume"),
    ):
        with pytest.raises(ValueError, match=says):
            apps.check(AppSpec("mon", "g", "x:1", volume=bad), {})


def test_a_check_that_only_takes_it_out_of_service():
    """Owner, 2026-12-21: templates' health checks make an app Ready, never restart it
    (a liveness probe restarted slow starters part-way); the form's keep restarting by
    default, and older stored forms read as they were."""
    on = AppSpec("s", "a", "x:1", check=Check("tcp", 80))
    c = apps.deployment(on)["spec"]["template"]["spec"]["containers"][0]
    assert "readinessProbe" in c and "livenessProbe" in c
    off = AppSpec("s", "a", "x:1", check=Check("tcp", 80, restart=False))
    c = apps.deployment(off)["spec"]["template"]["spec"]["containers"][0]
    assert "readinessProbe" in c and "livenessProbe" not in c
    form = apps.form_of(apps.deployment(off))
    assert form and apps.spec_of("s", form).check == Check("tcp", 80, "/", False)
    old = {"name": "a", "image": "x:1", "check": {"kind": "tcp", "port": 80, "path": "/"}}
    assert apps.spec_of("s", old).check.restart is True


def test_a_new_check_is_ready_only_unless_asked():
    """Owner, 2026-12-22: a check from the form or the API restarts the app only when
    asked (restart true); forms stored before then read as they were made (restart on)."""
    from mcui.kubernetes.apps_api import Deploy

    body = {"stack": "s", "name": "a", "image": "x:1", "check": {"kind": "tcp", "port": 80}}
    c = apps.deployment(Deploy(**body).spec())["spec"]["template"]["spec"]["containers"][0]
    assert "readinessProbe" in c and "livenessProbe" not in c
    body["check"]["restart"] = True
    c = apps.deployment(Deploy(**body).spec())["spec"]["template"]["spec"]["containers"][0]
    assert "livenessProbe" in c
