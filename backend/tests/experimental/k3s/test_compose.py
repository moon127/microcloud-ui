"""Compose files as deploy forms (D102, K3c)."""

import pytest

from mcui.experimental.k3s import compose
from mcui.experimental.k3s.compose import ComposeError
from tests.experimental.k3s.test_k3s import svc  # noqa: F401

WORDPRESS = """
services:
  wordpress:
    image: wordpress:6.7
    restart: always
    ports:
      - "8080:80"
    environment:
      WORDPRESS_DB_HOST: db:3306
      WORDPRESS_DB_USER: ${DB_USER:-wp}
      WORDPRESS_DB_PASSWORD: ${DB_PASSWORD}
      WORDPRESS_DB_NAME: wordpress
    volumes:
      - wordpress:/var/www/html
      - ./uploads.ini:/usr/local/etc/php/conf.d/uploads.ini
    depends_on:
      - db
    deploy:
      replicas: 2
      resources:
        limits: {cpus: "0.5", memory: 512M}
  db:
    image: mariadb:11
    environment:
      - MARIADB_ROOT_PASSWORD=$${not interpolated}
      - MARIADB_DATABASE=wordpress
    volumes:
      - db:/var/lib/mysql
    healthcheck:
      test: ["CMD", "healthcheck.sh", "--connect"]
    expose: ["3306"]
  Builder_Thing:
    build: .
volumes:
  wordpress:
  db:
"""


def test_a_wordpress_stack():
    services = compose.read(WORDPRESS)
    # the database before the app that depends on it
    assert [s["name"] for s in services] == ["db", "wordpress", "builder-thing"]
    db, wp, builder = services
    assert db["form"]["image"] == "mariadb:11"
    assert db["form"]["env"][0] == {
        "name": "MARIADB_ROOT_PASSWORD",
        "value": "${not interpolated}",  # $$ is a literal $
        "from_secret": "",
    }
    assert db["form"]["ports"] == [{"port": 3306, "protocol": "TCP", "name": "", "public": False}]
    assert db["form"]["volume"]["mount_path"] == "/var/lib/mysql"
    assert db["form"]["check"] is None  # health checks are left to the user
    assert any("health check isn't taken" in n for n in db["notes"])
    assert any("look secret" in n or "looks secret" in n for n in db["notes"])
    w = wp["form"]
    # the container's, on a MicroCloud address: it was published (K4a)
    assert w["ports"] == [{"port": 80, "protocol": "TCP", "name": "", "public": True}]
    assert any(
        "published (8080): starts on a MicroCloud address at the container's port (80/TCP)" in n
        for n in wp["notes"]
    )
    env = {e["name"]: e["value"] for e in w["env"]}
    assert env["WORDPRESS_DB_HOST"] == "db:3306" and env["WORDPRESS_DB_USER"] == "wp"
    assert env["WORDPRESS_DB_PASSWORD"] == ""
    assert any("${DB_PASSWORD} isn't set" in n for n in wp["notes"])
    assert w["files"] == [{"path": "/usr/local/etc/php/conf.d/uploads.ini", "content": ""}]
    assert w["cpu"] == "500m" and w["memory"] == "512Mi"
    # two replicas on a ceph volume: one, and said
    assert w["replicas"] == 1 and any("one writer" in n for n in wp["notes"])
    assert wp["after"] == ["db"] and not wp["refused"]
    assert builder["refused"].startswith("it builds its image")
    assert any("named builder-thing here" in n for n in builder["notes"])


@pytest.mark.parametrize(
    ("service", "says"),
    [
        ("image: x\n    privileged: true", "privileged"),
        ("image: x\n    network_mode: host", "host's or another"),
        (
            "image: x\n    volumes: ['/var/run/docker.sock:/var/run/docker.sock']",
            "host's /var/run/docker.sock",
        ),
        ("image: x\n    volumes: ['/srv/data:/data']", "host's /srv/data"),
        ("image: x\n    volumes: ['/etc/app.conf:/etc/app.conf']", "host's /etc/app.conf"),
        ("environment: {A: b}", "no image"),
    ],
)
def test_refused_services(service, says):
    [s] = compose.read(f"services:\n  a:\n    {service}\n")
    assert says in s["refused"]


def test_details():
    [s] = compose.read(
        """
services:
  app:
    image: ghcr.io/example/app:1
    entrypoint: /bin/sh -c
    command: ["echo", "hi"]
    ports:
      - "127.0.0.1:9000:9000/udp"
      - target: 7000
        published: 7001
        protocol: tcp
      - "6000-6002"
      - "bad"
    volumes:
      - first:/a
      - second:/b
      - /anonymous
    mem_limit: 1g
    cpus: 2
    pull_policy: always
"""
    )
    f = s["form"]
    assert f["command"] == ["/bin/sh", "-c"] and f["args"] == ["echo", "hi"]
    assert [(p["port"], p["protocol"]) for p in f["ports"]] == [
        (9000, "UDP"),
        (7000, "TCP"),
        (6000, "TCP"),
    ]
    assert any("port range 6000-6002" in n for n in s["notes"])
    assert any("'bad' isn't read" in n for n in s["notes"])
    assert f["volume"]["mount_path"] == "/a"
    assert any("another volume, second" in n for n in s["notes"])
    assert f["memory"] == "1Gi" and f["cpu"] == "2" and f["pull"] == "always"
    for raw, want in (
        ("1.5g", "1536Mi"),
        ("256MiB", "256Mi"),
        ("524288000", "500Mi"),
        ("64k", "4Mi"),
        ("0.5t", "512Gi"),
        ("2.5t", "2560Gi"),
        ("2g", "2Gi"),
        ("0", ""),
    ):
        assert compose._memory(raw, []) == want, raw
    assert compose._memory("lots", notes := []) == "" and notes
    assert compose._cpu("0.25", []) == "250m" and compose._cpu("1.5", []) == "1500m"
    assert compose._cpu("0.0001", []) == "1m"
    for bad in ("0", "-1", "nan", "inf"):
        assert compose._cpu(bad, notes := []) == "" and notes, bad
    assert compose._cpu("x", notes := []) == "" and notes


@pytest.mark.parametrize(
    ("text", "says"),
    [
        ("{not yaml", "not YAML"),
        ("version: '3'\n", "no services"),
        ("services: []\n", "no services"),
        ("services:\n" + "".join(f"  s{i}:\n    image: x\n" for i in range(31)), "at most 30"),
        ("x" * (257 * 1024), "at most 256 KiB"),
    ],
)
def test_files_refused(text, says):
    with pytest.raises(ComposeError, match=says):
        compose.read(text)


def test_names_and_loops():
    s = compose.read(
        "services:\n  1st_App.web:\n    image: x\n    depends_on: [b]\n"
        "  b:\n    image: y\n    depends_on: {1st_App.web: {condition: service_started}}\n"
    )
    assert {x["name"] for x in s} == {"app-1st-app-web", "b"}  # a loop: both still offered
    assert compose._app_name("a" * 60) == "a" * 40
    assert compose._app_name("___") == "app"


async def test_compose_route(svc):  # noqa: F811
    from mcui.api.deps import CSRF_HEADER
    from mcui.main import create_app
    from tests.test_api import client, login

    app = create_app(services=svc, static_dir=None)
    url = "/api/experimental/k3s/projects/web/compose"
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        assert (await c.post(url, json={"text": WORDPRESS}, headers=h)).status_code == 403
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        r = await c.post(url, json={"text": WORDPRESS}, headers=h)
        assert [s["name"] for s in r.json()["services"]] == ["db", "wordpress", "builder-thing"]
        r = await c.post(url, json={"text": "{nope"}, headers=h)
        assert r.status_code == 400 and "not YAML" in r.text


# --- the review's cases (D102, K3c) --------------------------------------------------------


def test_an_alias_bomb_is_refused_quickly():
    import time

    levels = ['a0: &a0 ["x","x","x","x","x","x","x","x","x"]']
    levels += [f"a{i}: &a{i} [" + ",".join([f"*a{i - 1}"] * 9) + "]" for i in range(1, 9)]
    text = "\n".join(levels) + "\nservices: {s: {image: x, environment: *a8, ports: *a8}}\n"
    t = time.monotonic()
    with pytest.raises(ComposeError, match="too big once its aliases are followed"):
        compose.read(text)
    assert time.monotonic() - t < 2
    # ordinary anchors and merge keys still read
    [s] = compose.read(
        "x-env: &env {A: '1'}\nservices:\n  a:\n    image: x\n"
        "    environment:\n      <<: *env\n      B: '2'\n"
    )
    assert [e["name"] for e in s["form"]["env"]] == ["A", "B"]


def test_odd_shapes_are_read_or_refused_never_a_crash():
    with pytest.raises(ComposeError, match="nested too deeply"):
        compose.read("services: " + "[" * 5000 + "]" * 5000)
    for field in (
        "ports: 80",
        "expose: 80",
        "volumes: 5",
        "depends_on: 5",
        "deploy: {resources: [1]}",
        "deploy: {resources: {limits: [1]}}",
        "cpus: .nan",
        "deploy: {replicas: true}",
        "image: [x]",
    ):
        [s] = compose.read(f"services:\n  a:\n    image: x\n    {field}\n")
        assert isinstance(s["notes"], list)
    [s] = compose.read("services:\n  a:\n    image: x\n    ports: '80'\n    volumes: 'data:/d'\n")
    assert s["form"]["ports"] == [
        {"port": 80, "protocol": "TCP", "name": "", "public": False}
    ]  # not 8
    assert s["form"]["volume"]["mount_path"] == "/d"  # not /
    [s] = compose.read("services:\n  a:\n    image: x\n    deploy: {replicas: true}\n")
    assert s["form"]["replicas"] == 1
    [s] = compose.read("services:\n  a:\n    image: [x]\n")
    assert s["refused"] == "its image isn't a name"
    [s] = compose.read("services:\n  a:\n    image: ${IMG}\n")
    assert s["refused"] == "it has no image"  # interpolated first


def test_names_secrets_and_project_paths():
    s = compose.read(
        "services:\n  web: {image: x}\n  Web: {image: y}\n  web_: {image: z}\n"
        "  stack-secrets: {image: q}\n"
    )
    assert sorted(x["name"] for x in s) == ["app-stack-secrets", "web", "web-2", "web-3"]
    assert any("another service has the name" in n for x in s for n in x["notes"])
    [s] = compose.read(
        "services:\n  db:\n    image: x\n    environment:\n      - DB_PASSWORD=\n"
        "      - API_TOKEN=abc\n      - MODE=prod\n      - MODE=dev\n"
    )
    assert s["secret_like"] == ["DB_PASSWORD", "API_TOKEN"] and s["unset"] == ["DB_PASSWORD"]
    assert any("MODE is set twice" in n for n in s["notes"])
    [s] = compose.read(
        "services:\n  web:\n    image: x\n    volumes:\n      - ./html:/usr/share/nginx/html\n"
        "      - ../site.conf:/etc/nginx/conf.d/site.conf\n      - .env:/app/.env\n"
        "      - ./other:/o\n"
        "      - ./x.conf:/usr/share/nginx/html\n"
    )
    f = s["form"]
    assert f["volume"]["mount_path"] == "/usr/share/nginx/html"  # a project directory: a volume
    assert [x["path"] for x in f["files"]] == ["/etc/nginx/conf.d/site.conf", "/app/.env"]
    assert any("./other: one volume per app" in n for n in s["notes"])
    assert any("mounted twice" in n for n in s["notes"])
    assert not s["refused"]
    [s] = compose.read("services:\n  a:\n    image: x\n    ports: ['127.0.0.1::80']\n")
    assert not any("published (" in n for n in s["notes"])


def test_expose_keeps_its_protocol():
    [s] = compose.read("services:\n  a:\n    image: x\n    expose: ['4000/udp', 5000]\n")
    assert s["form"]["ports"] == [
        {"port": 4000, "protocol": "UDP", "name": "", "public": False},
        {"port": 5000, "protocol": "TCP", "name": "", "public": False},
    ]
