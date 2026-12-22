"""App templates (D102, K5c): every shipped one renders into deploy requests the deploy
form's own checks accept; the engine refuses bad files and answers; the routes."""

import pytest

from mcui.kubernetes import apps, templates
from mcui.kubernetes.apps_api import Deploy
from tests.kubernetes.test_k3s import svc  # noqa: F401
from tests.kubernetes.test_stacks import k8s  # noqa: F401

NS = "/api/v1/namespaces"


def full(t):
    """An answer to every question: a host, a share each, ticks on."""
    out = {
        q.id: {
            "text": q.default or "x",
            "password": "pw-1234",
            "host": f"{t.id}.example.com",
            "size": q.default or 5,
            "share": f"share-{q.id}",
            "bool": True,
            "address": "192.0.2.50",
            "agree": True,
        }[q.kind]
        for q in t.questions
    }
    return {**out, "_tls": "default"}


def least(t):
    """Only what it needs."""
    out = {}
    for q in t.questions:
        if q.kind == "agree":  # D116: always needed
            out[q.id] = True
        elif q.required:
            out[q.id] = {"password": "pw", "share": "media", "host": "h.example.com"}.get(
                q.kind, q.default or "x"
            )
    return {**out, **({"_tls": "default"} if t.https else {})}


@pytest.mark.parametrize("tid", sorted(templates.catalogue()))
def test_every_template_renders_and_passes(tid):
    t = templates.catalogue()[tid]
    for given in (full(t), least(t)):
        bodies = templates.render(t, "stack1", templates.answers_of(t, given))
        assert bodies
        for b in bodies:
            d = Deploy(**b)
            apps.check(d.spec(), d.secret_env)
            assert d.template == f"{tid}@{t.version}"
            assert "{{" not in str(b)  # every slot filled
            tail = b["image"].rsplit("/", 1)[-1]  # pinned: never latest, never untagged
            assert ":" in tail and not tail.endswith(":latest"), b["image"]
            # password answers only ever as write-only secret values, never in the form
            assert "pw-1234" not in str({**b, "secret_env": {}})
            dep = apps.deployment(d.spec())
            ann = dep["metadata"]["annotations"][apps.SPEC_ANNOTATION]
            if dep["kind"] in ("Deployment", "StatefulSet"):  # Ready only (owner, 2026-12-21)
                c = dep["spec"]["template"]["spec"]["containers"][0]
                assert "livenessProbe" not in c, (tid, b["name"])
            assert "pw-1234" not in ann and "pw" not in str(d.spec().env)
    assert t.card()["apps"]


def test_conditions_and_answers():
    t = templates.catalogue()["paperless"]
    base = {"admin_password": "pw"}
    names = [b["name"] for b in templates.render(t, "s", templates.answers_of(t, base))]
    assert "paperless-tika" not in names  # office unticked
    on = templates.render(
        t, "s", templates.answers_of(t, {**base, "office": True, "documents": "docs"})
    )
    app = on[-1]
    assert app["name"] == "paperless"  # needs first
    envs = {e["name"]: e for e in app["env"]}
    assert "PAPERLESS_MEDIA_ROOT" not in envs  # documents on a share
    assert envs["PAPERLESS_DBENGINE"]["value"] == "postgresql"  # not SQLite (review)
    assert envs["PAPERLESS_TIKA_ENABLED"]["value"] == "1"
    assert envs["PAPERLESS_DBPASS"]["from_secret"] == "paperless-db-password"  # noqa: S105
    assert app["secret_env"] == {"PAPERLESS_ADMIN_PASSWORD": "pw"}  # write-only
    assert app["mounts"] == [
        {"claim": "docs", "mount_path": "/usr/src/paperless/media", "read_only": False}
    ]
    assert app["tls"] == "" and app["ports"][0]["host"] == ""
    assert app["env"][0]["name"] == "VALKEY_PASSWORD"  # before its use in $(...)
    assert app["check"] is None  # no health check on a slow first start (review)
    tika = [b for b in on if b["name"] == "paperless-tika"][0]
    assert tika["image"] == "apache/tika:3.3.1.0"
    # public by a question; the address only then; never with a host name
    w = templates.catalogue()["wordpress"]
    off = templates.render(w, "s", templates.answers_of(w, {"address": "192.0.2.9"}))[-1]
    assert not off["ports"][0]["public"] and off["address"] == ""
    pub = templates.render(
        w, "s", templates.answers_of(w, {"public": True, "address": "192.0.2.9"})
    )[-1]
    assert pub["ports"][0]["public"] and pub["address"] == "192.0.2.9"
    both = templates.render(
        w, "s", templates.answers_of(w, {"public": True, "host": "b.example.com"})
    )[-1]
    assert not both["ports"][0]["public"] and both["ports"][0]["host"] == "b.example.com"
    # a question asked only when another's ticked: otherwise its default
    assert templates.answers_of(w, {"address": "192.0.2.9"})["address"] == ""
    # Forgejo: SSH only on a MicroCloud address; its URL however it's reached
    f = templates.catalogue()["forgejo"]
    assert len(templates.render(f, "s", templates.answers_of(f, {}))[-1]["ports"]) == 1

    def url(given):
        app = templates.render(f, "s", templates.answers_of(f, given))[-1]
        return [e["value"] for e in app["env"] if e["name"] == "FORGEJO__server__ROOT_URL"]

    assert url({"host": "g.example.com", "_tls": "default"}) == ["https://g.example.com/"]
    assert url({"host": "g.example.com"}) == ["http://g.example.com/"]
    assert url({"public": True, "address": "192.0.2.7"}) == ["http://192.0.2.7:3000/"]
    # answers checked
    for given, says in (
        ({}, "Admin password: needed"),
        ({**base, "size": 0}, "1 to 4096"),
        ({**base, "size": "x"}, "a number"),
        ({**base, "host": "a{{b}}"}, "not that"),
        ({**base, "_class": "nfs"}, "ceph or local"),
        ({**base, "office": "false"}, "true or false"),
        ({**base, "host": "d.example.com", "_tls": "upload"}, "HTTPS: the cluster's CA"),
    ):
        with pytest.raises(ValueError, match=says):
            templates.answers_of(t, given)
    assert templates.answers_of(t, {**base, "_tls": "cluster"})["_tls"] == ""  # no host name
    with pytest.raises(ValueError, match="needs HTTPS"):
        templates.answers_of(templates.catalogue()["vaultwarden"], {"host": "v.example.com"})
    assert templates.generated(["a", "b"], ["a"]).keys() == {"b"}
    g = templates.generated(["a"], [])["a"]
    assert len(g) == 32 and g.isalnum()  # never a leading - (review)


HEAD = "id: bad\nname: X\nversion: 1\nsummary: s\ncategory: websites\n"


@pytest.mark.parametrize(
    "doc, says",
    [
        ("- not a mapping", "not a mapping"),
        (
            "id: other\nname: X\nversion: 1\nsummary: s\ncategory: games\n"
            "apps: [{name: a, image: x:1}]",
            "its file's name",
        ),
        (HEAD + "apps: []", "need names"),
        (
            HEAD + "questions: [{id: q, kind: colour, label: Q}]\napps: [{name: a, image: x:1}]",
            "kind colour",
        ),
        (HEAD + "apps: [{name: a, image: 'x:{{nope}}'}]", "no {{slots}} here"),
        (
            HEAD + "apps: [{name: a, image: x:1, env: [{name: A, value: '{{nope}}'}]}]",
            "isn't a question",
        ),
        (
            HEAD + "questions: [{id: pw, kind: password, label: P}]\n"
            "apps: [{name: a, image: x:1, env: [{name: A, value: 'u:{{pw}}'}]}]",
            "goes in as answer:",
        ),
        (
            HEAD + "questions: [{id: t, kind: text, label: T}]\n"
            "apps: [{name: a, image: x:1, env: [{name: A, answer: t}]}]",
            "isn't a password question",
        ),
        (
            HEAD + "apps: [{name: a, image: x:1, env: [{name: A, secret: s}]}]",
            "isn't in its secrets",
        ),
        (HEAD + "apps: [{name: a, image: x:1, when: nope}]", "isn't a question"),
        (HEAD + "apps: [{name: a, image: x:1, volumes: []}]", "unknown .'volumes'."),
        (
            HEAD + "apps: [{name: a, image: x:1, ports: [{port: 1, public: p}]}]",
            "isn't a tick question",
        ),
        (HEAD + "apps: [{name: a, image: x:1, volume: {path: /d, class: nfs}}]", "class nfs"),
        (HEAD + "apps: [{name: a, image: x:1, volume: {path: '/{{q}}'}}]", "no {{slots}} here"),
        (
            HEAD + "questions: [{id: q, kind: text, label: Q, when: nope}]\n"
            "apps: [{name: a, image: x:1}]",
            "when nope",
        ),
        (
            HEAD + "questions: [{id: q, kind: text, label: Q}, {id: q, kind: text, label: Q}]\n"
            "apps: [{name: a, image: x:1}]",
            "a question twice",
        ),
        ("id: bad\nname: X\nversion: 1\napps: [{name: a, image: x:1}]", "summary"),
        ("id: bad\nname: [unclosed", "bad.yaml"),
        # D116: a category, what's been tried, and agree questions with their licence
        ("id: bad\nname: X\nversion: 1\nsummary: s\napps: [{name: a, image: x:1}]", "category"),
        (HEAD.replace("websites", "toys") + "apps: [{name: a, image: x:1}]", "category toys"),
        (HEAD + "tested: mostly\napps: [{name: a, image: x:1}]", "tested mostly"),
        (HEAD + "colour: red\napps: [{name: a, image: x:1}]", "unknown .'colour'."),
        (
            HEAD + "questions: [{id: e, kind: agree, label: E}]\napps: [{name: a, image: x:1}]",
            "with an https link",
        ),
        (
            HEAD + "questions: [{id: e, kind: agree, label: E, link: 'http://x.example'}]\n"
            "apps: [{name: a, image: x:1}]",
            "with an https link",
        ),
        (
            HEAD + "questions: [{id: e, kind: bool, label: E, link: 'https://x.example'}]\n"
            "apps: [{name: a, image: x:1}]",
            "with an https link",
        ),
        (
            HEAD + "questions: [{id: t, kind: bool, label: T}, "
            "{id: e, kind: agree, label: E, link: 'https://x.example', when: t}]\n"
            "apps: [{name: a, image: x:1}]",
            "always asked",
        ),
        # review: never accepted for the user, and no condition (always true)
        (
            HEAD + "questions: [{id: e, kind: agree, label: E, link: 'https://x.example', "
            "default: true}]\napps: [{name: a, image: x:1}]",
            "has no default",
        ),
        (
            HEAD + "questions: [{id: e, kind: agree, label: E, link: 'https://x.example'}]\n"
            "apps: [{name: a, image: x:1, unless: e}]",
            "unless e isn't a question",
        ),
        (
            HEAD + "questions: [{id: e, kind: agree, label: E, link: 'https://x.example'}]\n"
            "apps: [{name: a, image: x:1, ports: [{port: 1, public: e}]}]",
            "isn't a tick question",
        ),
        (
            HEAD + "questions: [{id: e, kind: agree, label: E, link: 'https://x.example'}, "
            "{id: q, kind: text, label: Q, when: e}]\napps: [{name: a, image: x:1}]",
            "when e isn't a tick question",
        ),
    ],
)
def test_bad_files(tmp_path, doc, says):
    p = tmp_path / "bad.yaml"
    p.write_text(doc)
    with pytest.raises(templates.TemplateError, match=says):
        templates._load(p)


async def test_routes(svc, k8s):  # noqa: F811
    from mcui.api.deps import CSRF_HEADER
    from mcui.kubernetes.stacks import Problem
    from mcui.main import create_app
    from tests.kubernetes.test_k3s import FakeOps, finish, spec
    from tests.kubernetes.test_stacks import KUBECONFIG
    from tests.test_api import client, login

    app = create_app(services=svc, static_dir=None)
    k = svc.kubernetes
    ops = FakeOps()
    k.ops = lambda: ops
    k.poll = 0
    base = "/api/kubernetes/projects/web"
    body = {"stack": "blog", "answers": {"size": 3}}
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        await k.create("web", spec(1), "admin")
        await finish(k)
        k._set("web", kubeconfig=KUBECONFIG)
        listed = (await c.get(f"{base}/templates")).json()
        assert len(listed) == len(templates.catalogue())
        assert {"id", "apps", "questions", "category", "tested", "hidden"} <= listed[0].keys()
        assert not any(t["hidden"] for t in listed)
        # the gallery's order: by category, then name
        cats = [t["category"] for t in listed]
        order = list(templates.CATEGORIES)
        assert cats == sorted(cats, key=order.index)  # by category, in the gallery's order
        blocks = [t["name"].lower() for t in listed if t["category"] == "building-blocks"]
        assert blocks == sorted(blocks) and listed[0]["category"] == "building-blocks"
        assert listed[0]["category_name"] == "Building blocks"
        # a hidden category: said on its cards, which still come (not access control, D116)
        from mcui.kubernetes import switch

        svc.store.set_setting(switch.HIDDEN, ["media"])
        listed = (await c.get(f"{base}/templates")).json()
        media = {t.id for t in templates.catalogue().values() if t.category == "media"}
        assert {t["id"] for t in listed if t["hidden"]} == media >= {"plex", "jellyfin", "immich"}
        svc.store.set_setting(switch.HIDDEN, [])
        r = await c.post(f"{base}/templates/wordpress/preview", json=body, headers=h)
        assert r.status_code == 200, r.text
        assert [a["name"] for a in r.json()["apps"]] == ["wordpress-db", "wordpress"]
        assert NS + "/blog" not in k8s.objects  # a preview changes nothing
        bad = {"stack": "blog", "answers": {"size": 0}}
        assert (
            await c.post(f"{base}/templates/wordpress/preview", json=bad, headers=h)
        ).status_code == 400
        bad = {"stack": "blog", "answers": {"size": [1]}}
        assert (
            await c.post(f"{base}/templates/wordpress/preview", json=bad, headers=h)
        ).status_code == 422
        assert (
            await c.post(f"{base}/templates/nope/preview", json=body, headers=h)
        ).status_code == 404
        # a host name with the web address off: said before anything is deployed
        hosted = {"stack": "blog", "answers": {"host": "blog.example.com", "_tls": "default"}}
        assert (
            await c.post(f"{base}/templates/wordpress/deploy", json=hosted, headers=h)
        ).status_code == 400
        r = await c.post(f"{base}/templates/wordpress/deploy", json=body, headers=h)
        assert r.json() == {"deployed": ["wordpress-db", "wordpress"], "failed": None, "shares": []}
        sec = k8s.objects[f"{NS}/blog/secrets/stack-secrets"]
        values = sec.get("stringData") or sec.get("data")
        assert set(values) == {"wordpress-db-password", "wordpress-db-root-password"}
        wp = k8s.objects["/apis/apps/v1/namespaces/blog/deployments/wordpress"]
        assert '"template": "wordpress@1"' in wp["metadata"]["annotations"][apps.SPEC_ANNOTATION]
        # again: its apps are there already
        r = await c.post(f"{base}/templates/wordpress/deploy", json=body, headers=h)
        assert r.status_code == 409 and "has wordpress" in r.text
        # a share it needs isn't in the stack: said before anything is deployed (review)
        r = await c.post(
            f"{base}/templates/jellyfin/deploy",
            json={"stack": "media", "answers": {"media": "films"}},
            headers=h,
        )
        assert r.status_code == 409 and "no claim films" in r.text
        # another app's claim: refused at the check (review)
        k8s.objects[f"{NS}/blog/persistentvolumeclaims/wordpress-data"].setdefault("spec", {})
        r = await c.post(
            f"{base}/templates/jellyfin/preview",
            json={"stack": "blog", "answers": {"media": "wordpress-data"}},
            headers=h,
        )
        assert r.status_code == 409 and "wordpress uses claim wordpress-data" in r.text
        r = await c.post(
            f"{base}/templates/jellyfin/preview",
            json={"stack": "blog", "answers": {"media": "nope"}},
            headers=h,
        )
        assert r.status_code == 409 and "no claim nope" in r.text
        # a refusal part-way: what was deployed said, and audited (review)
        real = k.stacks.deploy

        async def flaky(project, spec, *a, **kw):
            if spec.name == "nextcloud":
                raise Problem("no room", 409)
            return await real(project, spec, *a, **kw)

        k.stacks.deploy = flaky
        r = await c.post(
            f"{base}/templates/nextcloud/deploy",
            json={"stack": "cloud", "answers": {"admin_password": "pw"}},
            headers=h,
        )
        assert r.json() == {
            "deployed": ["nextcloud-db", "nextcloud-valkey"],
            "failed": {"app": "nextcloud", "error": "no room"},
            "shares": [],
        }
        k.stacks.deploy = real
        rows = [str(e) for e in svc.store.audit_entries() if e["action"] == "k3s.template"]
        assert all("'agreed': []" in r for r in rows)  # no licence to accept in these
        assert any("'failed': 'nextcloud'" in r for r in rows) and not any(
            "'pw'" in r for r in rows
        )
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        assert (await c.get(f"{base}/templates")).status_code == 200
        assert (
            await c.post(f"{base}/templates/wordpress/deploy", json=body, headers=h)
        ).status_code == 403


def test_categories_and_labels():
    """D116: every shipped template in a category, saying what's been tried; an agree
    question is the user's to tick, never given for them, and works as a tick."""
    cat = templates.catalogue()
    assert {t.category for t in cat.values()} <= set(templates.CATEGORIES)
    assert all(t.tested in templates.TESTED for t in cat.values())
    assert cat["plex"].tested == "end-to-end" and cat["vaultwarden"].category == "security"
    card = cat["plex"].card()
    assert (card["category"], card["tested"], card["community"]) == ("media", "end-to-end", "")


def test_agree(tmp_path):
    p = tmp_path / "game.yaml"
    p.write_text(
        "id: game\nname: G\nversion: 1\nsummary: s\ncategory: games\n"
        "community: someone (not the publisher)\n"
        "questions: [{id: eula, kind: agree, label: I accept, link: 'https://x.example/eula'}]\n"
        "apps: [{name: g, image: x:1, env: [{name: EULA, value: 'TRUE'}]}]\n"
    )
    t = templates._load(p)
    assert t.card()["community"] == "someone (not the publisher)"
    assert t.card()["questions"][0]["link"] == "https://x.example/eula"
    for given in ({}, {"eula": False}, {"eula": "true"}, {"eula": 1}):
        with pytest.raises(ValueError, match="I accept: needed"):
            templates.answers_of(t, given)
    answers = templates.answers_of(t, {"eula": True})
    assert answers["eula"] is True
    env = templates.render(t, "s", answers)[0]["env"]
    assert env == [{"name": "EULA", "value": "TRUE", "from_secret": ""}]


def test_minecraft_bedrock():
    """D116 T2: a community image, labelled; its EULA ticked by the user; NetherNet's
    TCP join port and UDP play ports on one address, which it tells the players; a new
    volume started from an existing server's files on a share."""
    t = templates.catalogue()["minecraft-bedrock"]
    assert (t.category, t.community) == ("games", "itzg (not Mojang or Microsoft)")
    with pytest.raises(ValueError, match="End User License Agreement: needed"):
        templates.answers_of(t, {})
    given = {"eula": True, "address": "192.0.2.50", "world": "old-server"}
    b = templates.render(t, "games", templates.answers_of(t, given))[0]
    env = {e["name"]: e["value"] for e in b["env"]}
    assert env["EULA"] == "TRUE" and env["ALLOW_LIST"] == "false"  # Bedrock's default is on
    assert env["SERVER_UDP_PORTS"] == "192.0.2.50:19140-19149:19140-19149"
    assert {(p["port"], p["protocol"]) for p in b["ports"]} == {(19132, "TCP")} | {
        (19140 + i, "UDP") for i in range(10)
    }
    assert all(p["public"] for p in b["ports"]) and b["address"] == "192.0.2.50"
    assert b["volume"]["seed"] == "old-server" and b["check"] is None  # no liveness probe
    # no share: a fresh world; no address yet (none free): no UDP setting to get wrong
    b = templates.render(t, "games", templates.answers_of(t, {"eula": True}))[0]
    assert b["volume"]["seed"] == "" and "SERVER_UDP_PORTS" not in str(b["env"])


async def test_an_empty_address_is_the_next_free_one():
    """D116: chosen before rendering, so every slot naming it agrees (Minecraft's UDP
    setting, Plex's advertised address); none to be had: left empty."""
    from types import SimpleNamespace

    from mcui.kubernetes import apps_api
    from mcui.lxd.client import LXDError

    t = templates.catalogue()["minecraft-bedrock"]
    free: list = ["192.0.2.77"]

    async def choose(project, network, hold=True, skip=()):
        assert (project, network) == ("web", "ovn1")
        if not free:
            raise LXDError("no pool")
        return free[0]

    k3s = SimpleNamespace(row=lambda p: {"network": "ovn1"}, lbs=SimpleNamespace(choose=choose))
    answers = templates.answers_of(t, {"eula": True})
    await apps_api._next_free_answers(k3s, "web", t, answers, True)
    assert answers["address"] == "192.0.2.77"
    b = templates.render(t, "games", answers)[0]
    assert {e["name"]: e["value"] for e in b["env"]}["SERVER_UDP_PORTS"].startswith("192.0.2.77:")
    given = templates.answers_of(t, {"eula": True, "address": "192.0.2.5"})
    await apps_api._next_free_answers(k3s, "web", t, given, True)
    assert given["address"] == "192.0.2.5"  # an answer is kept
    free.clear()
    answers = templates.answers_of(t, {"eula": True})
    await apps_api._next_free_answers(k3s, "web", t, answers, True)
    assert answers["address"] == ""
    # not asked (its tick off): not chosen
    forgejo = templates.catalogue()["forgejo"]
    free.append("192.0.2.78")
    answers = templates.answers_of(forgejo, {})
    await apps_api._next_free_answers(k3s, "web", forgejo, answers, True)
    assert answers["address"] == ""


async def test_a_deploy_that_makes_nothing_gives_its_address_back():
    """Review: held, a retry on a one-address pool would find none free; a preview never
    holds one (live: its own deploy skipped it)."""
    from types import SimpleNamespace

    from fastapi import HTTPException

    from mcui.kubernetes import apps_api

    calls: list = []

    async def choose(project, network, hold=True, skip=()):
        calls.append(("choose", hold))
        return "192.0.2.77"

    k3s = SimpleNamespace(
        row=lambda p: {"network": "ovn1"},
        lbs=SimpleNamespace(choose=choose, release=lambda p, a: calls.append(("release", a))),
    )
    bad = apps_api.TemplateIn(stack="games", answers={"eula": True, "world": "Bad_Name"})
    with pytest.raises(HTTPException) as e:
        await apps_api._template_apps(k3s, "web", "minecraft-bedrock", bad)
    assert e.value.status_code == 400
    assert calls == [("choose", True), ("release", "192.0.2.77")]
    calls.clear()
    with pytest.raises(HTTPException):
        await apps_api._template_apps(k3s, "web", "minecraft-bedrock", bad, hold=False)
    assert calls == [("choose", False)]  # nothing held, nothing to give back


def test_preview_only_looks():
    import inspect

    from mcui.kubernetes import apps_api

    assert "hold=False" in inspect.getsource(apps_api.preview_template)


@pytest.mark.parametrize("tid, url", [("umami", "DATABASE_URL"), ("mattermost", "MM_CONFIG")])
def test_a_password_comes_before_the_url_that_uses_it(tid, url):
    """Kubernetes expands $(DB_PASSWORD) only from a variable defined earlier in the same
    container (review): the generated password's variable stays ahead of the URL."""
    t = templates.catalogue()[tid]
    answers = templates.answers_of(t, {"public": True, "address": "192.0.2.5"})
    b = next(b for b in templates.render(t, "s", answers) if b["name"] == tid)
    env = apps._env(Deploy(**b).spec())
    names = [e["name"] for e in env]
    assert names.index("DB_PASSWORD") < names.index(url)
    assert "valueFrom" in env[names.index("DB_PASSWORD")]
    assert "$(DB_PASSWORD)" in env[names.index(url)]["value"]


def test_the_guide_names_every_template_and_image():
    """docs/kubernetes/templates.md lists every template and the images it runs, so a
    new template or a moved tag can't leave the guide behind."""
    from pathlib import Path

    guide = (Path(__file__).resolve().parents[3] / "docs/kubernetes/templates.md").read_text()
    for t in templates.catalogue().values():
        assert f"| {t.name} |" in guide, t.name
        for image in t.images:
            assert f"`{image}`" in guide, (t.id, image)


def test_config_files(tmp_path):
    """A template's config files (for Prometheus, Gatus...): slots filled, conditions
    kept, and never a password (a ConfigMap is plain text)."""
    p = tmp_path / "cfg.yaml"
    p.write_text(
        "id: cfg\nname: C\nversion: 1\nsummary: s\ncategory: monitoring\n"
        "questions: [{id: target, kind: text, label: T, default: x:1},"
        " {id: extra, kind: bool, label: O}]\n"
        "apps: [{name: c, image: x:1, files: [{path: /etc/c.yml, content: 'scrape: {{target}}'},"
        " {path: /etc/extra.yml, content: e, when: extra}]}]\n"
    )
    t = templates._load(p)
    b = templates.render(t, "s", templates.answers_of(t, {"target": "h:9"}))[0]
    assert b["files"] == [{"path": "/etc/c.yml", "content": "scrape: h:9"}]
    apps.check(Deploy(**b).spec(), {})
    bad = p.read_text().replace(
        "{id: extra, kind: bool, label: O}", "{id: extra, kind: password, label: O}"
    )
    p.write_text(
        bad.replace("'scrape: {{target}}'", "'pw: {{extra}}'").replace(", when: extra", "")
    )
    with pytest.raises(templates.TemplateError, match="a password goes in as answer"):
        templates._load(p)


def test_a_password_given_as_its_hash(tmp_path):
    """hash: bcrypt on an answer (Node-RED's admin, a registry's htpasswd): the app's
    write-only secret values get the hash, never the password; a config file never
    takes a password at all, as anyone who can see the project can read it (review)."""
    import bcrypt

    head = (
        "id: hh\nname: H\nversion: 1\nsummary: s\ncategory: developer\n"
        "questions: [{id: pw, kind: password, label: P, required: true}]\n"
    )
    p = tmp_path / "hh.yaml"
    p.write_text(
        head + "apps: [{name: h, image: x:1, env: [{name: H, answer: pw, hash: bcrypt}]}]\n"
    )
    t = templates._load(p)
    assert t.hashed == ["pw"]
    b = templates.render(t, "s", templates.answers_of(t, {"pw": "s3cret-pw"}))[0]
    digest = b["secret_env"]["H"]
    assert bcrypt.checkpw(b"s3cret-pw", digest.encode()) and digest.startswith("$2b$10$")
    assert "s3cret-pw" not in str(b)
    with pytest.raises(ValueError, match="P: at most 72 bytes"):  # bcrypt's limit
        templates.answers_of(t, {"pw": "é" * 37})
    for bad, says in (
        ("files: [{path: /f, content: '{{pw}}'}]", "a password goes in as answer"),
        ("env: [{name: H, value: x, hash: bcrypt}]", "hash: bcrypt, of an answer"),
        ("env: [{name: H, answer: pw, hash: md5}]", "hash: bcrypt, of an answer"),
    ):
        p.write_text(head + f"apps: [{{name: h, image: x:1, {bad}}}]\n")
        with pytest.raises(templates.TemplateError, match=says):
            templates._load(p)
    p.write_text(  # a hash of nothing: refused unless the password is required
        head.replace(", required: true", "")
        + "apps: [{name: h, image: x:1, env: [{name: H, answer: pw, hash: bcrypt}]}]\n"
    )
    with pytest.raises(templates.TemplateError, match="needs a required password"):
        templates._load(p)


async def test_a_templates_apps_each_get_their_own_address():
    """Review: TeslaMate's two apps each need an address. A typed one is never chosen
    again for the other, and the same one given to both is refused, not left to clash."""
    from types import SimpleNamespace

    from fastapi import HTTPException

    from mcui.kubernetes import apps_api

    pool = ["192.0.2.30", "192.0.2.31"]

    async def choose(project, network, hold=True, skip=()):
        return next(a for a in pool if a not in set(skip))

    k3s = SimpleNamespace(row=lambda p: {"network": "n"}, lbs=SimpleNamespace(choose=choose))
    t = templates.catalogue()["teslamate"]
    answers = templates.answers_of(t, {"grafana_password": "pw", "address": "192.0.2.30"})
    await apps_api._next_free_answers(k3s, "p", t, answers, True)
    assert (answers["address"], answers["grafana_address"]) == ("192.0.2.30", "192.0.2.31")
    both = apps_api.TemplateIn(
        stack="car",
        answers={
            "grafana_password": "pw",
            "address": "192.0.2.30",
            "grafana_address": "192.0.2.30",
        },
    )
    k3s.row = lambda p: None  # nothing to look up: the refusal comes first
    with pytest.raises(HTTPException) as e:
        await apps_api._template_checked(
            k3s, "p", t, both, templates.answers_of(t, dict(both.answers)), picked=[]
        )
    assert e.value.status_code == 400 and "given to two of its apps" in e.value.detail


def test_every_icon_is_shipped_and_safe():
    """D116: each template's icon is in frontend/public/template-icons/ (fetched by
    scripts/template_icons.py from dashboard-icons), nothing unused is shipped, and none
    can run a script (they're served from the app's own origin)."""
    import importlib.util
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    spec = importlib.util.spec_from_file_location("ti", root / "scripts/template_icons.py")
    assert spec and spec.loader
    ti = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ti)
    names = {t.icon for t in templates.catalogue().values() if t.icon}
    assert names == ti.wanted()
    shipped = {p.name for p in ti.OUT.iterdir() if not p.name.startswith(".")}
    assert shipped == names, (names - shipped, shipped - names)
    for n in names:
        assert ti.safe(n, (ti.OUT / n).read_bytes()) == "", n
    assert ti.safe("x.svg", b"<svg onload='x()'></svg>") == "x.svg: has script or active content"
    assert ti.safe("x.svg", b"<svg><script>x()</script></svg>")
    assert ti.safe("x.png", b"<svg/>") == "x.png: not a PNG"
    assert templates.ICON.fullmatch("node-red.svg")
    for bad in ("../x.svg", "node-red.svg\n", "x.gif"):
        assert templates.ICON.fullmatch(bad) is None
    # the tripwire, on ways round a simpler one (review)
    for svg in (
        b"<svg><svg:script>x</svg:script></svg>",
        b'<!DOCTYPE svg [<!ENTITY s "x">]><svg>&s;</svg>',
        b'<svg><a href="javascript&#58;x()">a</a></svg>',
        b'<svg><use href="https://example.com/x.svg#a"/></svg>',
        b"<svg><style>@import url(https://example.com/x.css);</style></svg>",
        b"<svg/onload=alert(1)>",
        b'<svg><a href="&#106;avascript:x()">a</a></svg>',
    ):
        assert ti.safe("x.svg", svg) == "x.svg: has script or active content", svg
    assert ti.safe("x.svg", b'<svg><use href="#a"/><rect fill="url(#g)"/></svg>') == ""


async def test_icons_are_served_as_pictures_only(svc, tmp_path):  # noqa: F811
    """Review: the app's policy covers its static files, and an icon opened on its own
    gets a stricter one: nothing runs, nothing is fetched, sandboxed."""
    from mcui.main import create_app
    from tests.test_api import client

    (tmp_path / "index.html").write_text("<html></html>")
    (tmp_path / "template-icons").mkdir()
    (tmp_path / "template-icons" / "x.svg").write_text("<svg></svg>")
    (tmp_path / "logo.svg").write_text("<svg></svg>")
    app = create_app(services=svc, static_dir=tmp_path)
    async with client(app) as c:
        icon = await c.get("/template-icons/x.svg")
        assert icon.status_code == 200 and icon.text == "<svg></svg>"
        csp = icon.headers["content-security-policy"]
        assert csp == "default-src 'none'; style-src 'unsafe-inline'; sandbox"
        other = await c.get("/logo.svg")
        assert "script-src 'self'" in other.headers["content-security-policy"]
        assert other.headers["x-content-type-options"] == "nosniff"
