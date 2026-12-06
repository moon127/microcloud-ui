"""The cluster's network shares (D102, K5c part 3): defined once, each stack using one gets
its own claim of it."""

import pytest

from mcui.experimental.k3s import shares
from mcui.experimental.k3s.shares import Share
from mcui.experimental.k3s.stacks import Problem
from tests.experimental.k3s.test_k3s import svc  # noqa: F401
from tests.experimental.k3s.test_lbs import cluster  # noqa: F401
from tests.experimental.k3s.test_stacks import k8s  # noqa: F401

NS = "/api/v1/namespaces"
PV = "/api/v1/persistentvolumes"
OURS = {"app.kubernetes.io/managed-by": "microcloud-ui"}
NFS = Share("films", "nfs", "nas.example.com", "/volume1/films")
SMB = Share("music", "smb", "192.0.2.10", "media/music", read_only=False)
CREDS = ("plex", "s3cret pass", "")


def pvc(stack, claim):
    return f"{NS}/{stack}/persistentvolumeclaims/{claim}"


async def test_defined_once_used_by_stacks(cluster, k8s):  # noqa: F811
    k, _ = cluster
    o = k8s.objects
    k.add_cluster_share("web", Share(**NFS.__dict__), None, "admin")
    k.add_cluster_share("web", Share(**SMB.__dict__), CREDS, "admin")
    with pytest.raises(Problem, match="has a share films already"):
        k.add_cluster_share("web", Share(**NFS.__dict__), None, "admin")
    with pytest.raises(ValueError, match="needs a username"):
        k.add_cluster_share("web", Share(**{**SMB.__dict__, "name": "x"}), None, "admin")
    with pytest.raises(ValueError, match="isn't a host name"):
        k.add_cluster_share("web", Share(**{**NFS.__dict__, "server": "a..b"}), None, "admin")
    with pytest.raises(Problem, match="no cluster"):
        k.add_cluster_share("other", Share(**NFS.__dict__), None, "admin")
    listed = {s["name"]: s for s in k.cluster_shares("web")}
    assert listed["music"]["password_set"] and "password" not in listed["music"]
    assert listed["films"]["source"] == "nas.example.com:/volume1/films"
    assert listed["films"]["read_only"]
    assert not listed["films"]["password_set"]
    assert "s3cret" not in str(listed)
    # nothing in the cluster until a stack uses one
    assert not any(p.startswith(PV) for p in o)

    # a new stack: made, with its own claim of the share, labelled with where it's from
    assert await k.use_cluster_share("web", "media", "films", "pam") is True
    assert o[f"{NS}/media"]["metadata"]["labels"]["app.kubernetes.io/managed-by"]
    claim = o[pvc("media", "films")]
    assert shares.origin(claim) == "films" and shares.is_share(claim) == "nfs"
    assert shares.origin(o[f"{PV}/{shares.pv_name('media', 'films')}"]) == "films"
    # again: kept, not audited twice
    before = len(k.store.audit_entries())
    assert await k.use_cluster_share("web", "media", "films", "pam") is False
    assert len(k.store.audit_entries()) == before
    # another stack has its own copy of the same share
    assert await k.use_cluster_share("web", "kids", "films", "pam") is True
    assert await k.stacks.cluster_share_claims("web", "films") == [
        ("kids", "films"),
        ("media", "films"),
    ]
    with pytest.raises(Problem, match="no share nope"):
        await k.use_cluster_share("web", "media", "nope", "pam")

    # a stack's own claim of that name isn't taken for the cluster's share
    await k.stacks.add_share("web", "media", Share(**{**NFS.__dict__, "name": "music"}), None, "a")
    with pytest.raises(Problem, match="has a claim music already"):
        await k.use_cluster_share("web", "media", "music", "pam")
    assert await k.use_cluster_share("web", "kids", "music", "pam") is True
    assert o[f"{NS}/kids/secrets/music-smb"]["stringData"]["password"] == CREDS[1]

    # the account changed once, for every stack's copy (not the stack's own share)
    new = ("plex2", "newer", "WORK")
    assert await k.set_cluster_share_credentials("web", "music", new, "admin") == []
    assert o[f"{NS}/kids/secrets/music-smb"]["stringData"]["username"] == "plex2"
    assert f"{NS}/media/secrets/music-smb" not in o
    got = k.cluster_share("web", "music")
    assert got is not None and got[1] == new
    with pytest.raises(Problem, match="is NFS"):
        await k.set_cluster_share_credentials("web", "films", new, "admin")
    with pytest.raises(Problem, match="no share nope"):
        await k.set_cluster_share_credentials("web", "nope", new, "admin")
    with pytest.raises(ValueError, match="a password"):
        await k.set_cluster_share_credentials("web", "music", ("u", "", ""), "admin")

    # a stack it couldn't reach is said, the account kept
    real = k.stacks.set_share_credentials

    async def broken(*a, **kw):
        raise Problem("unreachable", 502)

    k.stacks.set_share_credentials = broken
    assert await k.set_cluster_share_credentials("web", "music", CREDS, "admin") == ["kids"]
    k.stacks.set_share_credentials = real

    # not deleted while a stack has it
    with pytest.raises(Problem, match="is in kids, media: remove it from those stacks"):
        await k.delete_cluster_share("web", "films", "admin")
    # a copy is removed by whoever manages the stack (a stack's own share: admins only)
    await k.stacks.delete_claim("web", "media", "films", "pam")
    assert pvc("media", "films") not in o
    assert f"{PV}/{shares.pv_name('media', 'films')}" not in o
    with pytest.raises(Problem, match="cluster admins remove those"):
        await k.stacks.delete_claim("web", "media", "music", "pam")
    with pytest.raises(Problem, match="is in kids: remove it from that stack"):
        await k.delete_cluster_share("web", "films", "admin")
    # a stack holding only copies: deleted by whoever manages it
    await k.stacks.delete_stack("web", "kids", False, True, "pam", admin=False)
    assert f"{PV}/{shares.pv_name('kids', 'films')}" not in o
    with pytest.raises(Problem, match=r"network shares \(music\): cluster admins"):
        await k.stacks.delete_stack("web", "media", False, True, "pam", admin=False)
    await k.delete_cluster_share("web", "films", "admin")
    assert "films" not in {s["name"] for s in k.cluster_shares("web")}
    with pytest.raises(Problem, match="no share films"):
        await k.delete_cluster_share("web", "films", "admin")
    actions = [e["action"] for e in k.store.audit_entries()]
    for a in ("k3s.share.add", "k3s.share.credentials", "k3s.share.delete"):
        assert a in actions
    assert "s3cret" not in str(k.store.audit_entries()) and "newer" not in str(
        k.store.audit_entries()
    )


async def test_claim_origins(cluster, k8s):  # noqa: F811
    k, _ = cluster
    assert await k.stacks.claim_origins("web", "nothing-yet") == {}
    k8s.objects[f"{NS}/media"] = {"metadata": {"name": "media", "labels": OURS}}
    k8s.objects[pvc("media", "a")] = {"metadata": {"name": "a", "namespace": "media"}}
    assert await k.stacks.claim_origins("web", "media") == {"a": ""}


async def test_deleting_the_cluster_forgets_its_shares(cluster, k8s):  # noqa: F811
    k, _ = cluster
    k.add_cluster_share("web", Share(**NFS.__dict__), None, "admin")
    await k._remove("web", keep_volumes=True)
    assert k.cluster_shares("web") == []


async def test_review_fixes(cluster, k8s, monkeypatch):  # noqa: F811
    import asyncio

    from mcui.experimental.k3s.kube import Kube, KubeError

    k, _ = cluster
    o = k8s.objects
    k.add_cluster_share("web", Share(**SMB.__dict__), CREDS, "admin")
    # two at once (a double click, two tabs): one copy, whole (review); each call to the
    # cluster lets the other run, as a real one does
    for method in ("get", "create", "delete"):
        orig = getattr(Kube, method)

        async def slow(self, *a, _orig=orig, **kw):
            await asyncio.sleep(0.001)
            return await _orig(self, *a, **kw)

        monkeypatch.setattr(Kube, method, slow)
    got = await asyncio.gather(
        k.use_cluster_share("web", "media", "music", "pam"),
        k.use_cluster_share("web", "media", "music", "pam"),
    )
    assert sorted(got) == [False, True]
    assert f"{PV}/{shares.pv_name('media', 'music')}" in o
    assert f"{NS}/media/secrets/music-smb" in o
    assert await k.stacks.cluster_share_claims("web", "music") == [("media", "music")]
    monkeypatch.undo()

    # a delete cut short (the claim went, not its volume): finished by the manager
    del o[pvc("media", "music")]
    await k.stacks.delete_claim("web", "media", "music", "pam")
    assert f"{PV}/{shares.pv_name('media', 'music')}" not in o
    assert f"{NS}/media/secrets/music-smb" not in o

    # the share changed under a stack's copy (deleted, added again elsewhere): refused
    await k.use_cluster_share("web", "media", "music", "pam")
    k.db.execute("UPDATE exp_k3s_shares SET server = 'other.example.com'")
    with pytest.raises(Problem, match="not the cluster's share as it is now"):
        await k.use_cluster_share("web", "media", "music", "pam")

    # a volume that can't be read: an error, never a copy dropped (review)
    real = Kube.get

    async def flaky(self, path, **params):
        if path.startswith(PV + "/"):
            raise KubeError("timed out", 500)
        return await real(self, path, **params)

    monkeypatch.setattr(Kube, "get", flaky)
    with pytest.raises(Problem, match="timed out"):
        await k.delete_cluster_share("web", "music", "admin")
    # the account saved, the stacks unknown: said, not an error (review)
    assert await k.set_cluster_share_credentials("web", "music", ("u2", "p2", ""), "a") == [
        "every stack"
    ]
    got2 = k.cluster_share("web", "music")
    assert got2 is not None and got2[1] == ("u2", "p2", "")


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
        "name": "music",
        "kind": "smb",
        "server": "nas.example.com",
        "path": "music",
        "username": "u",
        "password": "p",
    }
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        assert (await c.post(f"{base}/shares", json=body, headers=h)).status_code == 404
        await k.create("web", spec(1), "admin")
        await finish(k)
        k._set("web", kubeconfig=KUBECONFIG)
        assert (await c.post(f"{base}/shares", json=body, headers=h)).status_code == 200
        assert (await c.post(f"{base}/shares", json=body, headers=h)).status_code == 409
        bad = {**body, "name": "x", "server": "a..b"}
        assert (await c.post(f"{base}/shares", json=bad, headers=h)).status_code == 400
        nfs = {"name": "films", "kind": "nfs", "server": "nas.example.com", "path": "/films"}
        assert (await c.post(f"{base}/shares", json=nfs, headers=h)).status_code == 200

        # a template asks for one of the cluster's shares: the check says it'll be added
        # (nothing made), the deploy adds it to the new stack first
        jf = {"stack": "media", "answers": {"media": "films"}}
        r = await c.post(f"{base}/templates/jellyfin/preview", json=jf, headers=h)
        assert r.status_code == 200, r.text
        assert r.json()["shares"] == ["films"]
        assert f"{NS}/media" not in k8s.objects
        r = await c.post(f"{base}/templates/jellyfin/deploy", json=jf, headers=h)
        assert r.json() == {"deployed": ["jellyfin"], "failed": None, "shares": ["films"]}
        assert shares.origin(k8s.objects[pvc("media", "films")]) == "films"
        # in the stack now: nothing more to add
        r = await c.post(
            f"{base}/templates/plex/preview",
            json={"stack": "media", "answers": {"media": "films"}},
            headers=h,
        )
        assert r.status_code == 200, r.text
        assert r.json()["shares"] == []

        listed = {s["name"]: s for s in (await c.get(f"{base}/shares")).json()}
        assert listed["films"]["stacks"] == ["media"] and listed["music"]["stacks"] == []
        assert "password" not in listed["music"] and listed["music"]["username"] == "u"

        # a stack's own claim named as a cluster share: refused, never mounted instead
        k8s.objects[f"{NS}/tv"] = {"metadata": {"name": "tv", "labels": OURS}}
        k8s.objects[pvc("tv", "films")] = {"metadata": {"name": "films", "namespace": "tv"}}
        r = await c.post(
            f"{base}/templates/jellyfin/preview",
            json={"stack": "tv", "answers": {"media": "films"}},
            headers=h,
        )
        assert r.status_code == 409 and "has its own claim films" in r.text
        # a share that can't be added part-way: those added before it said
        real_use = k.use_cluster_share

        async def second_fails(project, stack, name, user):
            if name == "music":
                raise Problem("no room", 409)
            return await real_use(project, stack, name, user)

        k.use_cluster_share = second_fails
        r = await c.post(
            f"{base}/templates/immich/deploy",
            json={"stack": "photos", "answers": {"library": "music", "photos": "films"}},
            headers=h,
        )
        assert r.status_code == 409 and "films added to photos; music: no room" in r.text
        k.use_cluster_share = real_use

        r = await c.post(f"{base}/shares/music/stacks/radio", headers=h)
        assert r.json() == {"status": "added"}
        r = await c.post(f"{base}/shares/music/stacks/radio", headers=h)
        assert r.json() == {"status": "there"}
        creds = {"username": "u2", "password": "p2"}
        r = await c.put(f"{base}/shares/music/credentials", json=creds, headers=h)
        assert r.json() == {"status": "set", "not_updated": []}
        sec = k8s.objects[f"{NS}/radio/secrets/music-smb"]["stringData"]
        assert sec["password"] == creds["password"]
        r = await c.delete(f"{base}/shares/films", headers=h)
        assert r.status_code == 409 and "is in media" in r.text

        # the cluster can't be asked: listed without its stacks
        k._set("web", kubeconfig="")
        k.stacks.kubeconfig = lambda project: ""
        await k.stacks.forget("web")
        listed = (await c.get(f"{base}/shares")).json()
        assert all(s["stacks"] is None for s in listed)
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        listed = (await c.get(f"{base}/shares")).json()
        assert listed and all(s["username"] == "" for s in listed)  # cluster admins'
        assert (await c.post(f"{base}/shares", json=body, headers=h)).status_code == 403
        assert (await c.delete(f"{base}/shares/music", headers=h)).status_code == 403
        r = await c.put(f"{base}/shares/music/credentials", json=creds, headers=h)
        assert r.status_code == 403
        assert (await c.post(f"{base}/shares/music/stacks/x", headers=h)).status_code == 403
