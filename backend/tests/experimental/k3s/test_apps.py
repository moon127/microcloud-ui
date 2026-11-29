"""Apps and stacks as Kubernetes objects (D102, K3a): what the deploy form makes, and what
it refuses."""

import json

import pytest

from mcui.experimental.k3s import apps
from mcui.experimental.k3s.apps import AppSpec, Check, Env, Port, Volume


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
        ({"volume": Volume(5, "/d", "local")}, {}, "storage"),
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
