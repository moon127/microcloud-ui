"""Network shares (NFS, SMB) as claims (D102, K5c)."""

import pytest

from mcui.experimental.k3s import shares
from mcui.experimental.k3s.apps import AppSpec, Volume
from mcui.experimental.k3s.shares import Share
from mcui.experimental.k3s.stacks import Problem
from tests.experimental.k3s.test_k3s import svc  # noqa: F401
from tests.experimental.k3s.test_lbs import cluster  # noqa: F401
from tests.experimental.k3s.test_stacks import k8s  # noqa: F401

NS = "/api/v1/namespaces"
PVC = f"{NS}/media/persistentvolumeclaims"
PV = "/api/v1/persistentvolumes"
CHARTS = "/apis/helm.cattle.io/v1/namespaces/kube-system/helmcharts"
OURS = {"app.kubernetes.io/managed-by": "microcloud-ui"}
NFS = Share("films", "nfs", "nas.lan", "/volume1/films")
SMB = Share("music", "smb", "192.0.2.10", "media/music", read_only=False, uid=1001, gid=1002)
CREDS = ("plex", "s3cret pass", "")


@pytest.mark.parametrize(
    "change, says",
    [
        ({"server": "a..b"}, "isn't a host name"),
        ({"server": "nas;rm -rf"}, "isn't a host name"),
        ({"server": "2001:db8::5"}, "IPv6"),
        ({"server": "127.0.0.1"}, "isn't a server the nodes can reach"),
        ({"server": "169.254.1.1"}, "isn't a server the nodes can reach"),
        ({"path": "volume1"}, "isn't an export's path"),
        ({"path": "/v/../etc"}, "isn't an export's path"),
        ({"path": "/v,ro"}, "isn't an export's path"),
        ({"nfs_version": "2"}, "NFS 4.2"),
        ({"name": "Films"}, "isn't a valid claim name"),
        ({"kind": "afp"}, "NFS or SMB"),
    ],
)
def test_refused(change, says):
    with pytest.raises(ValueError, match=says):
        shares.check(Share(**{**NFS.__dict__, **change}))


@pytest.mark.parametrize("path", ["../x", "a,b", "a/../b", "x\ny"])
def test_smb_paths_refused(path):
    with pytest.raises(ValueError, match="isn't a share's name"):
        shares.check(Share(**{**SMB.__dict__, "path": path}))


def test_credentials():
    shares.check_credentials("plex", "pw", "")
    for args, says in (
        (("a b", "pw", ""), "a username"),
        (("plex", "", ""), "a password"),
        (("plex", "p\nw", ""), "a password"),
        (("plex", "pw", "bad domain"), "isn't a domain"),
        (("plex", " pw", ""), "start or end with a space"),
    ):
        with pytest.raises(ValueError, match=says):
            shares.check_credentials(*args)


def test_objects():
    pv, pvc = shares.objects("media", NFS)
    assert pv["spec"]["csi"] == {
        "driver": "nfs.csi.k8s.io",
        "volumeHandle": "nas.lan#/volume1/films#media#films",
        "volumeAttributes": {"server": "nas.lan", "share": "/volume1/films"},
        "readOnly": True,
    }
    assert pv["spec"]["mountOptions"] == ["nfsvers=4.1", "ro"]
    assert pv["spec"]["persistentVolumeReclaimPolicy"] == "Retain"  # never deletes data
    assert pv["spec"]["accessModes"] == ["ReadOnlyMany"]
    assert pvc["spec"]["volumeName"] == pv["metadata"]["name"] == shares.pv_name("media", "films")
    assert shares.pv_name("a-b", "c") != shares.pv_name("a", "b-c")  # never the same (review)
    assert shares.pv_name("media", "films").startswith("mcui-share-media-films-")
    assert pvc["metadata"]["annotations"][shares.SOURCE] == "nas.lan:/volume1/films (read-only)"
    pv, pvc = shares.objects("media", SMB)
    assert pv["spec"]["csi"]["volumeAttributes"] == {"source": "//192.0.2.10/media/music"}
    assert pv["spec"]["csi"]["nodeStageSecretRef"] == {"name": "music-smb", "namespace": "media"}
    assert "uid=1001" in pv["spec"]["mountOptions"] and "ro" not in pv["spec"]["mountOptions"]
    assert pv["spec"]["accessModes"] == ["ReadWriteMany"] and "readOnly" not in pv["spec"]["csi"]
    assert shares.source(SMB) == "//192.0.2.10/media/music"
    assert shares.secret("media", "music", "u", "p", "WORK")["stringData"] == {
        "username": "u",
        "password": "p",
        "domain": "WORK",
    }
    assert shares.chart("smb")["spec"]["chart"] == (
        "https://raw.githubusercontent.com/kubernetes-csi/csi-driver-smb/v1.20.4/charts/"
        "v1.20.4/csi-driver-smb-1.20.4.tgz"
    )  # from its release tag


async def test_added_used_and_deleted(cluster, k8s):  # noqa: F811
    k, _ = cluster
    o = k8s.objects
    o[f"{NS}/media"] = {"metadata": {"name": "media", "labels": OURS}}
    S = k.stacks
    await S.add_share("web", "media", Share(**NFS.__dict__), None, "admin")
    assert "/v4.13.6/" in o[f"{CHARTS}/csi-driver-nfs"]["spec"]["chart"]
    assert f"{PV}/{shares.pv_name('media', 'films')}" in o and f"{PVC}/films" in o
    with pytest.raises(Problem, match="has a claim films already"):
        await S.add_share("web", "media", Share(**NFS.__dict__), None, "admin")
    with pytest.raises(ValueError, match="needs a username"):
        await S.add_share("web", "media", Share(**SMB.__dict__), None, "admin")
    await S.add_share("web", "media", Share(**SMB.__dict__), CREDS, "admin")
    assert o[f"{NS}/media/secrets/music-smb"]["stringData"]["password"] == CREDS[1]
    assert f"{CHARTS}/csi-driver-smb" in o
    # several apps on one share, shared like cephfs
    for app in ("plex", "jellyfin"):
        spec = AppSpec(
            stack="media",
            name=app,
            image="x",
            replicas=2,
            volume=Volume(1, "/media", "ceph", "films"),
        )
        await S.deploy("web", spec, {}, "admin")
    form = (await S.app("web", "media", "jellyfin"))["form"]
    assert form["volume"]["storage_class"] == "cephfs"
    st = {s["name"]: s for s in await S.stacks("web")}["media"]
    assert "films" in st["free_claims"]  # still offered: a share takes any number
    # listed as shares; not grown or snapshotted
    claims = {c["name"]: c for c in (await S.storage("web"))["claims"]}
    assert claims["films"]["share"] == "nfs" and claims["films"]["source"].startswith("nas.lan:")
    assert claims["films"]["volume"] == ""
    o[f"{PVC}/films"]["status"] = {"phase": "Bound"}
    with pytest.raises(Problem, match="network share: its size"):
        await S.grow_claim("web", "media", "films", 9, "admin")
    with pytest.raises(Problem, match="network share: snapshot it"):
        await S.snapshot_claim("web", "media", "films", "s", "admin")
    # credentials replaced; only for SMB
    await S.set_share_credentials("web", "media", "music", ("plex2", "new", "WORK"), "admin")
    sec = o[f"{NS}/media/secrets/music-smb"]
    assert sec["stringData"] == {"username": "plex2", "password": "new", "domain": "WORK"}
    await S.set_share_credentials("web", "media", "music", ("plex3", "newer", ""), "admin")
    assert sec["stringData"]["username"] == "plex3"  # changed in place, never deleted first
    with pytest.raises(Problem, match="isn't an SMB share"):
        await S.set_share_credentials("web", "media", "films", CREDS, "admin")
    # deleted by cluster admins only: claim, volume, credentials; server data untouched
    with pytest.raises(Problem, match="cluster admins remove those"):
        await S.delete_claim("web", "media", "music", "pam")
    await S.delete_claim("web", "media", "music", "admin", admin=True)
    assert f"{PVC}/music" not in o and f"{PV}/{shares.pv_name('media', 'music')}" not in o
    assert f"{NS}/media/secrets/music-smb" not in o
    with pytest.raises(Problem, match="uses films"):
        await S.delete_claim("web", "media", "films", "admin", admin=True)
    actions = [e["action"] for e in k.store.audit_entries()]
    assert "k3s.storage.share" in actions and "k3s.storage.share-credentials" in actions
    assert "s3cret" not in str(k.store.audit_entries())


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
    k8s.objects[f"{NS}/media"] = {"metadata": {"name": "media", "labels": OURS}}
    base = "/api/experimental/k3s/projects/web/stacks/media"
    body = {
        "name": "music",
        "kind": "smb",
        "server": "nas.lan",
        "path": "music",
        "username": "u",
        "password": "p",
    }
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        await k.create("web", spec(1), "admin")
        await finish(k)
        k._set("web", kubeconfig=KUBECONFIG)
        assert (await c.post(f"{base}/shares", json=body, headers=h)).status_code == 200
        bad = {**body, "name": "x", "server": "a..b"}
        assert (await c.post(f"{base}/shares", json=bad, headers=h)).status_code == 400
        creds = {"username": "u2", "password": "p2"}
        assert (
            await c.put(f"{base}/shares/music/credentials", json=creds, headers=h)
        ).status_code == 200
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        assert (await c.post(f"{base}/shares", json=body, headers=h)).status_code == 403


async def test_review_fixes(cluster, k8s):  # noqa: F811
    k, _ = cluster
    o = k8s.objects
    o[f"{NS}/media"] = {"metadata": {"name": "media", "labels": OURS}}
    S = k.stacks
    films = shares.pv_name("media", "films")
    music = shares.pv_name("media", "music")
    # a Secret of that name made otherwise: refused, nothing left behind
    o[f"{NS}/media/secrets/music-smb"] = {"metadata": {"name": "music-smb"}}
    with pytest.raises(Problem, match="has a Secret music-smb already"):
        await S.add_share("web", "media", Share(**SMB.__dict__), CREDS, "admin")
    assert f"{PV}/{music}" not in o
    del o[f"{NS}/media/secrets/music-smb"]
    # a failed claim: the volume and Secret made for it go, so a retry works
    k8s.missing = {"/namespaces/media/persistentvolumeclaims"}
    with pytest.raises(Problem):
        await S.add_share("web", "media", Share(**SMB.__dict__), CREDS, "admin")
    k8s.missing = set()
    assert f"{PV}/{music}" not in o and f"{NS}/media/secrets/music-smb" not in o
    await S.add_share("web", "media", Share(**SMB.__dict__), CREDS, "admin")
    # a share's label on an LXD volume's claim isn't enough to be treated as one
    o[f"{PVC}/fake"] = {
        "metadata": {"name": "fake", "namespace": "media", "labels": {shares.LABEL: "nfs"}},
        "spec": {"volumeName": "pvc-1-2", "accessModes": ["ReadWriteMany"]},
    }
    o[f"{PV}/pvc-1-2"] = {
        "metadata": {"name": "pvc-1-2"},
        "spec": {"csi": {"driver": "lxd.csi.canonical.com"}},
    }
    await S.deploy(
        "web",
        AppSpec(stack="media", name="a1", image="x", volume=Volume(1, "/m", "cephfs", "fake")),
        {},
        "admin",
    )
    with pytest.raises(Problem, match="one app per claim"):
        await S.deploy(
            "web",
            AppSpec(stack="media", name="a2", image="x", volume=Volume(1, "/m", "cephfs", "fake")),
            {},
            "admin",
        )
    # a claim gone already: a cluster admin's retry still removes its share volume
    await S.add_share("web", "media", Share(**NFS.__dict__), None, "admin")
    del o[f"{PVC}/films"]
    await S.delete_claim("web", "media", "films", "pam")  # not an admin: left alone
    assert f"{PV}/{films}" in o
    await S.delete_claim("web", "media", "films", "admin", admin=True)
    assert f"{PV}/{films}" not in o
    # one left over (a stack deleted earlier): replaced on adding it again
    await S.add_share("web", "media", Share(**NFS.__dict__), None, "admin")
    del o[f"{PVC}/films"]
    await S.add_share("web", "media", Share(**NFS.__dict__), None, "admin")
    assert f"{PVC}/films" in o
    # deleting the stack with its volumes takes its shares' volumes too, only ours
    await S.delete("web", "media", "a1", True, "admin")
    await S.delete_stack("web", "media", True, True, "admin")
    assert f"{PV}/{films}" not in o and f"{PV}/{music}" not in o
    assert f"{PV}/pvc-1-2" in o


async def test_more_review_fixes(cluster, k8s):  # noqa: F811
    k, _ = cluster
    o = k8s.objects
    o[f"{NS}/media"] = {"metadata": {"name": "media", "labels": OURS}}
    S = k.stacks
    await S.add_share("web", "media", Share(**NFS.__dict__), None, "admin")
    await S.add_share("web", "media", Share(**SMB.__dict__), CREDS, "admin")
    # its driver not registered yet: said; then registered
    assert (await S.storage("web"))["share_drivers"] == {"nfs": False, "smb": False}
    o["/apis/storage.k8s.io/v1/csidrivers/nfs.csi.k8s.io"] = {
        "metadata": {"name": "nfs.csi.k8s.io"}
    }
    assert (await S.storage("web"))["share_drivers"]["nfs"]
    # an app on a share: said as one
    spec = AppSpec(
        stack="media", name="plex", image="x", volume=Volume(1, "/media", "ceph", "films")
    )
    await S.deploy("web", spec, {}, "admin")
    assert (await S.app("web", "media", "plex"))[
        "share"
    ] == "NFS share nas.lan:/volume1/films (read-only)"
    # the credentials' Secret removed by hand: made again
    del o[f"{NS}/media/secrets/music-smb"]
    await S.set_share_credentials("web", "media", "music", ("u", "p", ""), "admin")
    assert o[f"{NS}/media/secrets/music-smb"]["stringData"]["username"] == "u"
    # its old volume still going: said so
    pv_path = f"{PV}/{shares.pv_name('media', 'films')}"
    k8s.missing = set()
    await S.delete("web", "media", "plex", True, "admin")
    old = o[pv_path]
    await S.delete_claim("web", "media", "films", "admin", admin=True)
    o[pv_path] = {**old, "metadata": {**old["metadata"], "labels": {}}}  # not ours: kept
    with pytest.raises(Problem, match="old volume is still being removed"):
        await S.add_share("web", "media", Share(**NFS.__dict__), None, "admin")
    del o[pv_path]
    # a stack holding shares: cluster admins only
    with pytest.raises(Problem, match="has network shares \\(music\\): cluster admins"):
        await S.delete_stack("web", "media", True, True, "pam", admin=False)
    with pytest.raises(Problem, match="files stay on their servers"):
        await S.delete_stack("web", "media", True, False, "admin")


def test_mounts_checked():
    from mcui.experimental.k3s import apps

    base = AppSpec(stack="media", name="jf", image="x", volume=Volume(5, "/config"))
    ok = AppSpec(**{**base.__dict__, "mounts": [apps.Mount("films", "/media", True)]})
    apps.check(ok, {})
    d = apps.deployment(ok)
    pod = d["spec"]["template"]["spec"]
    assert {
        "name": "mount-0",
        "persistentVolumeClaim": {"claimName": "films", "readOnly": True},
    } in pod["volumes"]
    assert {"name": "mount-0", "mountPath": "/media", "readOnly": True} in pod["containers"][0][
        "volumeMounts"
    ]
    assert apps.spec_of("media", apps.form_of(d)).mounts == ok.mounts
    for mounts, says in (
        ([apps.Mount("films", "/config")], "/config twice"),
        ([apps.Mount("films", "media")], "isn't a mount path"),
        ([apps.Mount("films", "/a"), apps.Mount("films", "/b")], "a claim twice"),
        ([apps.Mount("Bad", "/a")], "isn't a valid claim name"),
        ([apps.Mount(f"c{i}", f"/m{i}") for i in range(9)], "at most 8"),
    ):
        with pytest.raises(ValueError, match=says):
            apps.check(AppSpec(**{**base.__dict__, "mounts": mounts}), {})
    with pytest.raises(ValueError, match="claim old twice"):
        apps.check(
            AppSpec(
                **{
                    **base.__dict__,
                    "volume": Volume(1, "/c", "ceph", "old"),
                    "mounts": [apps.Mount("old", "/m")],
                }
            ),
            {},
        )


async def test_mounts_deployed(cluster, k8s):  # noqa: F811
    from mcui.experimental.k3s import apps

    k, _ = cluster
    o = k8s.objects
    o[f"{NS}/media"] = {"metadata": {"name": "media", "labels": OURS}}
    S = k.stacks
    await S.add_share("web", "media", Share(**NFS.__dict__), None, "admin")
    jf = AppSpec(
        stack="media",
        name="jf",
        image="x",
        replicas=2,
        volume=Volume(5, "/config", "cephfs"),
        mounts=[apps.Mount("films", "/media", True)],
    )
    await S.deploy("web", jf, {}, "admin")
    await S.deploy(
        "web", AppSpec(**{**jf.__dict__, "name": "plex"}), {}, "admin"
    )  # a share: shared
    with pytest.raises(Problem, match="no claim nope"):
        await S.deploy(
            "web",
            AppSpec(**{**jf.__dict__, "name": "x", "mounts": [apps.Mount("nope", "/m")]}),
            {},
            "admin",
        )
    # an ordinary claim another app uses: refused; one writer: one replica
    o[f"{PVC}/kept"] = {
        "metadata": {"name": "kept", "namespace": "media"},
        "spec": {"accessModes": ["ReadWriteOnce"]},
    }
    with pytest.raises(Problem, match="takes one writer"):
        await S.deploy(
            "web",
            AppSpec(**{**jf.__dict__, "name": "y", "mounts": [apps.Mount("kept", "/k")]}),
            {},
            "admin",
        )
    one = AppSpec(
        **{**jf.__dict__, "name": "y", "replicas": 1, "mounts": [apps.Mount("kept", "/k")]}
    )
    await S.deploy("web", one, {}, "admin")
    with pytest.raises(Problem, match="y uses claim kept"):
        await S.deploy("web", AppSpec(**{**one.__dict__, "name": "z"}), {}, "admin")
    # the share can't be deleted while mounted
    with pytest.raises(Problem, match="uses films"):
        await S.delete_claim("web", "media", "films", "admin", admin=True)
