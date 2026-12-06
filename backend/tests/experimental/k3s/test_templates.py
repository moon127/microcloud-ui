"""App templates (D102, K5c): every shipped one renders into deploy requests the deploy
form's own checks accept; the engine refuses bad files and answers; the routes."""

import pytest

from mcui.experimental.k3s import apps, templates
from mcui.experimental.k3s.apps_api import Deploy
from tests.experimental.k3s.test_k3s import svc  # noqa: F401
from tests.experimental.k3s.test_stacks import k8s  # noqa: F401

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
        }[q.kind]
        for q in t.questions
    }
    return {**out, "_tls": "default"}


def least(t):
    """Only what it needs."""
    out = {}
    for q in t.questions:
        if q.required:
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
            ann = apps.deployment(d.spec())["metadata"]["annotations"][apps.SPEC_ANNOTATION]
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


HEAD = "id: bad\nname: X\nversion: 1\nsummary: s\n"


@pytest.mark.parametrize(
    "doc, says",
    [
        ("- not a mapping", "not a mapping"),
        (
            "id: other\nname: X\nversion: 1\nsummary: s\napps: [{name: a, image: x:1}]",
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
    ],
)
def test_bad_files(tmp_path, doc, says):
    p = tmp_path / "bad.yaml"
    p.write_text(doc)
    with pytest.raises(templates.TemplateError, match=says):
        templates._load(p)


async def test_routes(svc, k8s):  # noqa: F811
    from mcui.api.deps import CSRF_HEADER
    from mcui.experimental.k3s.stacks import Problem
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
    body = {"stack": "blog", "answers": {"size": 3}}
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        await k.create("web", spec(1), "admin")
        await finish(k)
        k._set("web", kubeconfig=KUBECONFIG)
        listed = (await c.get(f"{base}/templates")).json()
        assert len(listed) == len(templates.catalogue())
        assert {"id", "apps", "questions"} <= listed[0].keys()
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
        assert any("'failed': 'nextcloud'" in r for r in rows) and not any(
            "'pw'" in r for r in rows
        )
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        assert (await c.get(f"{base}/templates")).status_code == 200
        assert (
            await c.post(f"{base}/templates/wordpress/deploy", json=body, headers=h)
        ).status_code == 403
