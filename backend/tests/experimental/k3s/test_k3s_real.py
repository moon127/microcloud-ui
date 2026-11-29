"""Stacks and apps against a real k3s (D102, K3a): run by CI's k3s job, which starts one
with ci_k3s.sh and sets MCUI_K3S_KUBECONFIG; skipped elsewhere."""

import asyncio
import os
from pathlib import Path

import pytest

from mcui.experimental.k3s import kube
from mcui.experimental.k3s.apps import AppSpec, Check, Env, Port
from mcui.experimental.k3s.kube import Kube, KubeError
from mcui.experimental.k3s.stacks import Problem, Stacks

PATH = os.environ.get("MCUI_K3S_KUBECONFIG", "")
pytestmark = pytest.mark.skipif(not PATH, reason="needs a k3s (CI's k3s job)")
IMAGE = "nginx:1.27-alpine"
KUBECONFIG = Path(PATH).read_text() if PATH else ""


async def until(what, check, seconds=240):
    end = asyncio.get_running_loop().time() + seconds
    while True:
        got = await check()
        if got:
            return got
        if asyncio.get_running_loop().time() > end:
            raise AssertionError(f"{what}: not in {seconds} s")
        await asyncio.sleep(2)


async def _gone(s):
    return await s.apps("ci") == []


async def test_a_stack_on_a_real_cluster():
    text = KUBECONFIG
    audits = []
    s = Stacks(lambda project: text, lambda *a, **kw: audits.append(a[1]))
    await s.set_stack_secrets("ci", "shop", {"db-password": "pw"}, "ci")
    web = AppSpec(
        stack="shop",
        name="web",
        image=IMAGE,
        env=[Env("GREETING", "hello"), Env("DB_PASSWORD", "", "db-password")],
        secret_env=["TOKEN"],
        ports=[Port(80)],
        cpu="100m",
        memory="64Mi",
        check=Check("http", 80, "/"),
    )
    await s.deploy("ci", web, {"TOKEN": "t0k"}, "ci")

    async def ready():
        a = await s.app("ci", "shop", "web")
        return a if a["ready"] == 1 else None

    a = await until("web ready", ready)
    assert a["form"]["image"] == IMAGE and a["secret_keys_set"] == ["TOKEN"]
    [pod] = a["pods"]
    assert pod["ready"] and pod["node"]
    assert any(e["reason"] in ("Pulled", "Started", "Created") for e in a["events"])
    assert [x["name"] for x in await s.apps("ci")] == ["web"]
    assert await s.stack_secret_keys("ci", "shop") == ["db-password"]
    logs = await s.logs("ci", "shop", "web", pod["name"], "web", 50)
    assert "nginx" in logs or "start worker" in logs

    # the stack's Pod Security: a privileged pod is refused
    k = Kube(kube.credentials(text))
    bad = {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": "root", "namespace": "shop"},
        "spec": {
            "containers": [{"name": "c", "image": IMAGE, "securityContext": {"privileged": True}}]
        },
    }
    with pytest.raises(KubeError, match="PodSecurity"):
        await k.create("/api/v1/namespaces/shop/pods", bad)
    await k.aclose()

    # K3b: an edit drops what the form no longer sets, on a real API server (field
    # ownership: the Deployment was created by the same field manager)
    from dataclasses import replace

    from mcui.experimental.k3s.apps import File

    with_file = replace(web, files=[File("/etc/nginx/conf.d/extra.conf", "# extra\n")])
    await s.update("ci", with_file, {}, "ci")
    k = Kube(kube.credentials(text))
    dep = "/apis/apps/v1/namespaces/shop/deployments/web"
    c = (await k.get(dep))["spec"]["template"]["spec"]["containers"][0]
    assert any(m["mountPath"] == "/etc/nginx/conf.d/extra.conf" for m in c["volumeMounts"])
    await s.update("ci", replace(web, env=[Env("DB_PASSWORD", "", "db-password")]), {}, "ci")
    c = (await k.get(dep))["spec"]["template"]["spec"]["containers"][0]
    assert [e["name"] for e in c["env"]] == ["DB_PASSWORD", "TOKEN"]  # GREETING gone
    assert not c.get("volumeMounts")  # the file gone
    with pytest.raises(KubeError):
        await k.get("/api/v1/namespaces/shop/configmaps/web-files")
    await s.set_image("ci", "shop", "web", "nginx:1.27", "ci")
    y = await s.yaml("ci", "shop", "web")
    assert y["spec"]["template"]["spec"]["containers"][0]["image"] == "nginx:1.27"
    y["metadata"]["labels"]["extra"] = "yes"
    await s.set_yaml("ci", "shop", "web", y, "ci")
    assert (await k.get(dep))["metadata"]["labels"]["extra"] == "yes"
    await k.aclose()

    async def settled():
        a = await s.app("ci", "shop", "web")
        return a["ready"] == 1 and a["updated"] == 1

    await until("web updated", settled)
    await s.scale("ci", "shop", "web", 2, "ci")

    async def two():
        return (await s.app("ci", "shop", "web"))["ready"] == 2

    await until("two ready", two)
    await s.restart("ci", "shop", "web", "ci")
    with pytest.raises(Problem, match="still has apps"):
        await s.delete_stack("ci", "shop", False, False, "ci")
    await s.deploy("ci", AppSpec(stack="shop", name="extra", image=IMAGE), {}, "ci")
    await s.delete("ci", "shop", "extra", False, "ci")  # one app alone
    await s.delete_stack("ci", "shop", True, False, "ci")  # its app with it (owner, 2026-11-29)
    await until("the stack gone", lambda: _gone(s))
    await s.aclose()
    assert audits == [
        "k3s.stack.secrets",
        "k3s.app.deploy",
        "k3s.app.edit",
        "k3s.app.edit",
        "k3s.app.image",
        "k3s.app.yaml",
        "k3s.app.scale",
        "k3s.app.restart",
        "k3s.app.deploy",
        "k3s.app.delete",
        "k3s.stack.delete",
    ]
