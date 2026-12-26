"""App templates on a real Kubernetes cluster (D116): a one-node k3s cluster in the test
project, made and driven through a scratch app on the dev config, then a template
deployed that starts a new volume from an existing server's files.

    .venv/bin/python scripts/live/k3s_templates.py \\
        --api-address <uplink address> --service-address <uplink address>

The two addresses must be ones the owner set aside for these runs on the network's
uplink (never in the repo). What it does, every step checked:

1. Ceph's OSDs under 80% (the guard stops the run above 87.5%), the test project empty;
   its limits raised for one small VM, put back afterwards.
2. A scratch app (fresh data directory, the dev config) with Kubernetes switched on; an
   API pool and a services pool of one address each, for the test project only.
3. A one-node cluster (small) on the network (``--network``, default ``legacy-infra``).
4. A stand-in for an old server's files: an app writes ``worlds/Our world/`` and a
   ``server.properties`` onto a claim, then is deleted with the claim kept.
5. Minecraft Bedrock from its template, started from that claim, the address left empty:
   the preview names the services address; the deploy's address, ``SERVER_UDP_PORTS``,
   the copy (its marker and the world's file, owned as the volume), the seed step's log,
   the join endpoint (``http://<address>:19132/v1/join``, from here), and the address's
   ports (TCP 19132, UDP 19140-19149).
6. A restart copies nothing again; an edit lets go of the claim (no seed volume after).
7. Everything removed: the cluster (VM, volumes), the pools, the images it pulled, the
   app; the limits put back.

A real Bedrock client joining is the owner's (LIVE-TESTS). About 25 minutes.

``--vinylflow`` instead (D117): an SMB and an NFS server on the cluster's own node (gone
with it), our VinylFlow image built there from its Containerfile and the release the
template pins (imported into k3s: the published image may still be private), then:
VinylFlow from its template on the SMB share, on the services address: its page, a
recording uploaded and its two tracks found, a setting saved; a file written to the
albums folder as the app's user lands on the NAS as the SMB account; the settings
volume owned by 1000. Then in a second stack on the NFS export (no address): a write
refused while the export's folder is root's, accepted once it's 1000's, as the guide
says. Exporting tracks needs a Discogs token: the owner's (LIVE-TESTS).

It won't start while the folder browser's project (``mcui-server``) exists: a scratch app
with the browser off would clean that up, and it's the owner's app's (review). If the
scratch app dies, the clean-up goes on in LXD directly: the cluster's VM, the two load
balancers, the CSI identity and group, the run's volumes and images.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402
from common import PROJECT, req  # noqa: E402
from lxd_api import exec_, push, wait  # noqa: E402

from mcui.kubernetes.ops import csi_identity  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
PORT = 8791
B = f"http://127.0.0.1:{PORT}"
K = f"/api/kubernetes/projects/{PROJECT}"
CLUSTER = "t-templates"
STACK = "games"
WORLD = "Our world"
MARK = f"marker-{secrets.token_hex(4)}"


class Fail(Exception):
    pass


def until(what: str, check: Any, timeout: float, every: float = 5) -> Any:
    end = time.monotonic() + timeout
    while True:
        got = check()
        if got:
            return got
        if time.monotonic() > end:
            raise Fail(f"timed out waiting for {what}")
        time.sleep(every)


def ok(r: httpx.Response, what: str) -> Any:
    if r.status_code >= 300:
        raise Fail(f"{what}: HTTP {r.status_code} {r.text[:400]}")
    return r.json() if r.content else None


def app(data: Path) -> tuple[subprocess.Popen[bytes], httpx.Client]:
    """A scratch app on the dev config, its own data directory and admin."""
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            raise SystemExit(f"port {PORT} is in use: stop whatever is on it first")
    env = {k: v for k, v in os.environ.items() if not k.startswith("MCUI_")}
    env["MCUI_SERVER__DATA_DIR"] = str(data)
    cli = [sys.executable, "-m", "mcui"]
    pw = f"t-{secrets.token_hex(8)}"
    subprocess.run(  # noqa: S603
        [*cli, "user", "add", "tester", "--role", "admin", "--password-stdin"],
        input=pw.encode(), env=env, cwd=REPO / "backend", check=True, capture_output=True,
    )  # fmt: skip
    log = (data / "app.log").open("wb")
    proc = subprocess.Popen(  # noqa: S603
        [*cli, "serve", "--port", str(PORT)], env=env, cwd=REPO / "backend", stdout=log,
        stderr=log, start_new_session=True,  # Ctrl-C reaches the run, not the app (review)
    )  # fmt: skip
    log.close()
    try:
        return proc, signed_in(proc, pw, data)
    except BaseException:
        stop(proc)
        raise


def stop(proc: subprocess.Popen[bytes]) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()


def signed_in(proc: subprocess.Popen[bytes], pw: str, data: Path) -> httpx.Client:
    c = httpx.Client(base_url=B, timeout=120)

    def answering() -> bool:
        if proc.poll() is not None:
            raise Fail(f"the app exited: see {data}/app.log")
        with contextlib.suppress(httpx.HTTPError):
            return c.get("/api/health").status_code == 200
        return False

    until("the app answering", answering, 60, 1)
    r = ok(c.post("/api/auth/login", json={"username": "tester", "password": pw}), "sign in")
    c.headers["X-CSRF-Token"] = r.get("csrf", "")
    return c


def kubectl(cfg: Path, *args: str) -> str:
    out = subprocess.run(  # noqa: S603
        ["kubectl", "--kubeconfig", str(cfg), "-n", STACK, *args],  # noqa: S607
        capture_output=True, text=True, timeout=120,
    )  # fmt: skip
    if out.returncode:
        raise Fail(f"kubectl {' '.join(args)}: {out.stderr.strip()[:300]}")
    return out.stdout


def pods(kube: Path) -> list[str]:
    """The app's pods (terminating ones too: a restart's old pod is gone when it's gone)."""
    out = kubectl(kube, "get", "pods", "-l", "app.kubernetes.io/name=minecraft-bedrock",
                  "-o", "jsonpath={.items[*].metadata.name}")  # fmt: skip
    return out.split()


def ready(c: httpx.Client, name: str) -> bool:
    r = c.get(f"{K}/apps/{STACK}/{name}")
    return r.status_code == 200 and (r.json().get("ready") or 0) >= 1


def watched(guard: common.Guard, c: httpx.Client, name: str) -> bool:
    guard.check()  # Ceph too full: the run stops
    return ready(c, name)


def run(c: httpx.Client, args: argparse.Namespace, data: Path, guard: common.Guard) -> list[str]:
    done: list[str] = []
    ok(c.put("/api/settings/kubernetes", json={"enabled": True}), "Kubernetes on")
    net = req("GET", f"/1.0/networks/{args.network}?project={PROJECT}")["metadata"]
    uplink = net["config"].get("network", "")
    if not uplink:
        raise Fail(f"{args.network} has no uplink: an OVN network is needed")
    for addr, use in ((args.api_address, "api"), (args.service_address, "services")):
        body = {"addresses": addr, "use": use, "project": PROJECT}
        ok(c.post(f"/api/kubernetes/uplinks/{uplink}/pools", json=body), f"{use} pool")
    options = ok(c.get(f"{K}/options"), "options")
    pool = args.pool or next(
        (p["name"] for p in options.get("pools", []) if p.get("driver") == "ceph"), ""
    )
    if not pool:
        raise Fail("no ceph pool to put the node on: give --pool")
    spec = {"name": CLUSTER, "nodes": 1, "preset": "small", "pool": pool,
            "network": args.network, "api_address": args.api_address}  # fmt: skip
    ok(c.post(f"{K}/cluster", json=spec), "create the cluster")

    def cluster_ready() -> bool:
        guard.check()
        st = (c.get(f"{K}/cluster").json().get("cluster") or {}).get("state")
        if st in ("failed", "error"):
            raise Fail(f"the cluster failed: {c.get(f'{K}/cluster').text[:400]}")
        return st == "ready"

    until("the cluster ready", cluster_ready, 30 * 60, 15)
    done.append("a one-node cluster made, ready")
    kube = data / "kubeconfig"
    r = c.get(f"{K}/cluster/kubeconfig")
    if r.status_code != 200:
        raise Fail(f"kubeconfig: HTTP {r.status_code}")
    kube.write_text(r.text)
    kube.chmod(0o600)
    if args.vinylflow:
        return done + run_vinylflow(c, args, guard, kube)

    # an old server's files, on a claim of the stack
    script = (
        f"mkdir -p '/seed/worlds/{WORLD}' && echo {MARK} > '/seed/worlds/{WORLD}/mark.txt'"
        " && echo 'server-name=Old server' > /seed/server.properties"
        " && echo '[]' > /seed/allowlist.json && echo 'done' && sleep 100000"
    )
    volume = {"size_gib": 1, "mount_path": "/seed", "storage_class": "ceph"}
    filler = {"stack": STACK, "name": "filler", "image": "docker.io/library/busybox:1.37",
              "command": ["sh", "-c", script], "volume": volume}  # fmt: skip
    ok(c.post(f"{K}/apps", json=filler), "deploy the stand-in")
    until("the stand-in running", lambda: watched(guard, c, "filler"), 10 * 60)
    ok(c.delete(f"{K}/apps/{STACK}/filler", params={"keep_volume": True}), "delete it")
    until(
        "the stand-in gone",
        lambda: c.get(f"{K}/apps/{STACK}/filler").status_code == 404,
        5 * 60,
    )
    done.append("an old server's files on claim filler-data")
    if args.batch:
        return done + run_batch(c, args, guard, kube)

    answers = {"eula": True, "world": "filler-data", "level_name": WORLD, "size": 2}
    tbody = {"stack": STACK, "answers": answers}
    prev = ok(c.post(f"{K}/templates/minecraft-bedrock/preview", json=tbody), "preview")
    if prev["apps"][0]["address"] != args.service_address:
        raise Fail(f"the preview's address: {prev['apps'][0]['address']!r}")
    got = ok(c.post(f"{K}/templates/minecraft-bedrock/deploy", json=tbody), "deploy")
    if got["failed"] or got["deployed"] != ["minecraft-bedrock"]:
        raise Fail(f"deploy: {got}")
    done.append(f"previewed and deployed on the next free address ({args.service_address})")
    until("Minecraft ready", lambda: watched(guard, c, "minecraft-bedrock"), 15 * 60)

    detail = ok(c.get(f"{K}/apps/{STACK}/minecraft-bedrock"), "the app")
    env = {e["name"]: e.get("value") for e in detail["form"]["env"]}
    want = f"{args.service_address}:19140-19149:19140-19149"
    if env.get("SERVER_UDP_PORTS") != want or detail["form"]["volume"]["seed"] != "filler-data":
        raise Fail(f"its form: {env.get('SERVER_UDP_PORTS')}, {detail['form']['volume']}")
    pod = kubectl(kube, "get", "pods", "-l", "app.kubernetes.io/name=minecraft-bedrock",
                  "-o", "jsonpath={.items[0].metadata.name}")  # fmt: skip
    seed_log = kubectl(kube, "logs", pod, "-c", "seed")
    if "copied the seed in" not in seed_log:
        raise Fail(f"the seed step said: {seed_log!r}")
    files = kubectl(kube, "exec", pod, "-c", "minecraft-bedrock", "--", "sh", "-c",
                    f"cat '/data/worlds/{WORLD}/mark.txt'; ls -A /data;"
                    f" stat -c '%u:%g' /data '/data/worlds/{WORLD}/mark.txt'")  # fmt: skip
    if MARK not in files or ".mcui-seeded" not in files or ".mcui-seeding" in files:
        raise Fail(f"/data after the copy: {files!r}")
    owners = files.strip().splitlines()[-2:]
    if len(set(owners)) != 1:
        raise Fail(f"the copied files' owner isn't the volume's: {owners}")
    done.append(f"the world copied in, marked, owned as the volume ({owners[0]})")

    def joined() -> dict[str, Any] | None:
        guard.check()
        with contextlib.suppress(httpx.HTTPError, ValueError):
            r = httpx.get(f"http://{args.service_address}:19132/v1/join", timeout=10)
            if r.status_code == 200:
                return dict(r.json())
        return None

    join = until("the join endpoint answering", joined, 10 * 60, 10)
    done.append(f"TCP 19132 answers from here: {json.dumps(join)[:160]}")
    addrs = ok(c.get(f"{K}/addresses"), "addresses")
    svc = [s for s in addrs["services"] if s.get("namespace") == STACK]
    ports = sorted({p for s in svc for p in s.get("ports", [])})  # "19132/TCP"
    expect = ["19132/TCP"] + [f"{19140 + i}/UDP" for i in range(10)]
    if not svc or svc[0].get("address") != args.service_address or ports != sorted(expect):
        raise Fail(f"the address's load balancer: {svc}")
    done.append("the load balancer: TCP 19132 and UDP 19140-19149 on the address")

    # a restart copies nothing; an edit lets go of the claim
    ok(c.post(f"{K}/apps/{STACK}/minecraft-bedrock/restart"), "restart")
    until("the old pod gone", lambda: pods(kube) not in ([pod], []) and len(pods(kube)) == 1, 600)
    until("Minecraft ready again", lambda: watched(guard, c, "minecraft-bedrock"), 600)
    pod = pods(kube)[0]
    if "copied in before" not in kubectl(kube, "logs", pod, "-c", "seed"):
        raise Fail("a restart ran the copy again")
    form = dict(detail["form"])
    form["volume"] = {**form["volume"], "seed": ""}
    edit = {**form, "stack": STACK, "secret_env": {}}
    ok(c.put(f"{K}/apps/{STACK}/minecraft-bedrock", json=edit), "let go of the claim")
    time.sleep(10)
    until("Minecraft ready after the edit", lambda: ready(c, "minecraft-bedrock"), 600)
    dep = json.loads(kubectl(kube, "get", "deployment", "minecraft-bedrock", "-o", "json"))
    spec = dep["spec"]["template"]["spec"]
    if "initContainers" in spec or any(v["name"] == "seed" for v in spec.get("volumes", [])):
        raise Fail("the edit kept the seed step or its claim")
    left = kubectl(kube, "exec", "deploy/minecraft-bedrock", "--", "cat",
                   f"/data/worlds/{WORLD}/mark.txt")  # fmt: skip
    if MARK not in left:
        raise Fail("the world went with the seed")
    done.append("a restart copied nothing; an edit let go of the claim, the world kept")
    return done


# T3's first batch (D116): each deployed with the least it needs, ready, reached on its
# MicroCloud address where it has one, then deleted with its volumes
BATCHES = {
    "home": ["minecraft-java", "adguard-home", "mosquitto", "mealie", "lubelogger",
             "audiobookshelf", "navidrome", "grafana", "ntfy"],
    # Keycloak needs a host name with HTTPS: not here (the test cluster has no web address)
    "work": ["ghost", "umami", "code-server", "mattermost", "bookstack", "n8n", "vikunja"],
    # Pocket ID needs a host name with HTTPS: not here
    "third": ["node-red", "registry", "stirling-pdf", "freshrss", "traccar",
              "gatus", "prometheus", "vikunja"],
    "part2": ["mongodb", "rabbitmq", "nats", "pi-hole", "unbound", "zigbee2mqtt", "esphome",
              "evcc", "factorio"],
    "part3": ["static-site", "karakeep", "syncthing", "grocy", "calibre-web", "jupyterlab",
              "healthchecks"],
}  # fmt: skip


def node_red_signs_in(base: str, answers: dict[str, Any]) -> str:
    """Its editor asks for a password, refuses a wrong one, takes the right one (the
    settings file's bcrypt hash: D116)."""
    if httpx.get(f"{base}/auth/login", timeout=10).json().get("type") != "credentials":
        raise Fail("node-red: its editor isn't behind a password")
    form = {"client_id": "node-red-editor", "grant_type": "password", "scope": "*",
            "username": "admin"}  # fmt: skip
    if httpx.post(f"{base}/auth/token", data={**form, "password": "wrong"}).status_code < 400:
        raise Fail("node-red: a wrong password was taken")
    r = httpx.post(f"{base}/auth/token", data={**form, "password": answers["password"]})
    if r.status_code != 200 or "access_token" not in r.json():
        raise Fail(f"node-red: its password refused ({r.status_code})")
    return "a wrong password refused, the right one signed in"


def registry_signs_in(base: str, answers: dict[str, Any]) -> str:
    if httpx.get(f"{base}/v2/", timeout=10).status_code != 401:
        raise Fail("registry: open without a password")
    r = httpx.get(f"{base}/v2/", auth=("admin", answers["password"]), timeout=10)
    if r.status_code != 200:
        raise Fail(f"registry: its password refused ({r.status_code})")
    return "no password refused (401), the right one in (200)"


SIGN_IN = {"node-red": node_red_signs_in, "registry": registry_signs_in}


def least_answers(card: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for q in card["questions"]:
        k = q["kind"]
        if k == "agree":
            out[q["id"]] = True
        elif k == "share" and q["required"]:
            out[q["id"]] = "filler-data"  # a claim of the stack stands in for a NAS share
        elif k == "password":
            out[q["id"]] = f"pw-{secrets.token_hex(8)}"
        elif k == "bool" and q["id"] == "public":
            out[q["id"]] = True  # on the address, to be reached from here
        elif k == "size":
            out[q["id"]] = 1
    return out


# --vinylflow (D117) ------------------------------------------------------------------

VF_SERVERS = r"""set -e
export DEBIAN_FRONTEND=noninteractive
apt-get update -q >/dev/null
apt-get install -y -q samba nfs-kernel-server podman git >/dev/null
id vinyl >/dev/null 2>&1 || useradd -M -s /usr/sbin/nologin vinyl
mkdir -p /srv/smb/albums /srv/nfs/albums
chown vinyl: /srv/smb/albums
printf '%s\n%s\n' "$SMB_PW" "$SMB_PW" | smbpasswd -a -s vinyl
grep -q '^\[albums\]' /etc/samba/smb.conf || cat >> /etc/samba/smb.conf <<'EOF'
[albums]
 path = /srv/smb/albums
 read only = no
 valid users = vinyl
EOF
systemctl restart smbd
echo '/srv/nfs/albums *(rw,sync,no_subtree_check,root_squash)' > /etc/exports
exportfs -ra
"""

# built in the background: longer than one LXD exec may wait
VF_BUILD = r"""cat > /root/build.sh <<'EOF'
set -eo pipefail
cd /root && rm -rf vf
git clone -q --depth 1 --branch "v$TAG" https://github.com/olimic1000/vinylflow vf
cd vf
podman build -q --network=host -f /root/Containerfile -t "ghcr.io/moon127/vinylflow:$TAG" .
podman save "ghcr.io/moon127/vinylflow:$TAG" | k3s ctr -n k8s.io images import -
podman rmi -a -f >/dev/null
rm -rf /root/vf
EOF
rm -f /root/build.rc
setsid nohup bash -c 'bash /root/build.sh; echo $? > /root/build.rc' \
    > /root/build.log 2>&1 < /dev/null &
"""


def node_sh(vm: str, what: str, cmd: str, env: dict[str, str] | None = None) -> str:
    rc, out, err = exec_(vm, cmd, env=env)
    if rc:
        raise Fail(f"{what} on the node: {rc}: {(err or out).strip()[-600:]}")
    return str(out)


def node_address(vm: str) -> str:
    state = req("GET", f"/1.0/instances/{vm}/state?project={PROJECT}")["metadata"]
    for name, nic in (state.get("network") or {}).items():
        for a in nic.get("addresses", []):
            if name != "lo" and a["family"] == "inet" and a["scope"] == "global":
                return str(a["address"])
    raise Fail(f"{vm} has no IPv4 address")


def recording() -> bytes:
    """A made-up record side: 40 s of 440 Hz, 4 s of silence, 45 s of 660 Hz (mono WAV;
    VinylFlow drops tracks under 30 s)."""
    import io
    import math
    import struct
    import wave

    rate, frames = 22050, bytearray()
    for hz, secs in ((440, 40), (0, 4), (660, 45)):
        for i in range(rate * secs):
            v = int(12000 * math.sin(2 * math.pi * hz * i / rate)) if hz else 0
            frames += struct.pack("<h", v)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))
    return buf.getvalue()


def run_vinylflow(
    c: httpx.Client, args: argparse.Namespace, guard: common.Guard, kube: Path
) -> list[str]:
    done: list[str] = []
    try:
        return vinylflow(c, args, guard, kube, done)
    except Fail as e:
        info = ""
        with contextlib.suppress(Fail):
            for ns in (STACK, VF_NFS):
                info += kubectl(kube, "-n", ns, "get", "pods", "-o", "wide")
                info += kubectl(kube, "-n", ns, "describe", "pods")[-2000:]
        raise Fail(f"{e}\n  passed: {done}\n{info}") from e


VF_NFS = "vinyl-nfs"


def vinylflow(
    c: httpx.Client, args: argparse.Namespace, guard: common.Guard, kube: Path, done: list[str]
) -> list[str]:
    from mcui.kubernetes import templates

    image = templates.catalogue()["vinylflow"].images[0]
    tag = image.split(":", 1)[1]
    vm = our_instances()[0]
    server = node_address(vm)
    pw = secrets.token_urlsafe(16)
    node_sh(vm, "the SMB and NFS servers", VF_SERVERS, {"SMB_PW": pw})
    done.append("an SMB share (account vinyl) and an NFS export (root_squash) on the node")
    push(vm, str(REPO / "deploy/images/vinylflow/Containerfile"), "/root/Containerfile")
    node_sh(vm, "the build", VF_BUILD, {"TAG": tag})

    def built() -> str:
        guard.check()
        return node_sh(vm, "the build", "cat /root/build.rc 2>/dev/null || true").strip()

    rc = until("the image built and imported", built, 30 * 60, 20)
    if rc != "0":
        raise Fail(f"the build: {node_sh(vm, 'log', 'tail -30 /root/build.log')}")
    done.append(f"{image} built on the node (amd64) and imported into k3s")

    smb = {"name": "vf-smb", "kind": "smb", "server": server, "path": "albums",
           "read_only": False, "username": "vinyl", "password": pw}  # fmt: skip
    nfs = {"name": "vf-nfs", "kind": "nfs", "server": server, "path": "/srv/nfs/albums",
           "read_only": False}  # fmt: skip
    for share in (smb, nfs):
        ok(c.post(f"{K}/shares", json=share), f"the {share['kind']} share")
    answers = {"albums": "vf-smb", "public": True, "size": 1}
    got = ok(
        c.post(f"{K}/templates/vinylflow/deploy", json={"stack": STACK, "answers": answers}),
        "deploy",
    )
    if got["failed"] or got["deployed"] != ["vinylflow"]:
        raise Fail(f"deploy: {got}")
    until("VinylFlow ready", lambda: watched(guard, c, "vinylflow"), 15 * 60)
    base = f"http://{args.service_address}:8000"
    until("its page", lambda: reached(args.service_address, 8000), 5 * 60)
    page = httpx.get(base + "/", timeout=30)
    if page.status_code != 200 or "VinylFlow" not in page.text:
        raise Fail(f"its page: HTTP {page.status_code}")
    up = ok(
        httpx.post(
            base + "/api/upload",
            files={"files": ("side-a.wav", recording(), "audio/wav")},
            timeout=120,
        ),
        "upload",
    )
    fid = up["files"][0]["id"]
    tracks = ok(httpx.post(base + "/api/analyze", json={"file_id": fid}, timeout=300), "analyze")[
        "tracks"
    ]
    if len(tracks) != 2:
        raise Fail(f"tracks found: {tracks}")
    saved = httpx.put(
        base + "/api/config", json={"bit_depth": "24"}, headers={"Origin": base}, timeout=30
    )
    if saved.status_code != 200:
        raise Fail(f"a setting saved: HTTP {saved.status_code}")
    done.append(
        f"VinylFlow on {args.service_address}:8000: page, upload, 2 tracks found, a setting saved"
    )

    album = "Live Test - Album"
    who = kubectl(kube, "exec", "deploy/vinylflow", "--", "sh", "-c",
                  f"id -u; mkdir -p '/output/{album}' && echo x > '/output/{album}/A1-Track.flac';"
                  " stat -c '%u:%g' /data /data/config/settings.json")  # fmt: skip
    on_nas = node_sh(
        vm, "the file on the NAS", f"stat -c '%U' '/srv/smb/albums/{album}/A1-Track.flac'"
    ).strip()
    if who.split() != ["1000", "1000:1000", "1000:1000"] or on_nas != "vinyl":
        raise Fail(f"as the app: {who.split()}, on the NAS: {on_nas}")
    done.append("written as user 1000, saved on the NAS as the SMB account; /data is 1000's")

    nfs_answers = {"albums": "vf-nfs", "size": 1}
    got = ok(
        c.post(f"{K}/templates/vinylflow/deploy", json={"stack": VF_NFS, "answers": nfs_answers}),
        "deploy on NFS",
    )
    if got["failed"]:
        raise Fail(f"deploy on NFS: {got}")

    def nfs_ready() -> bool:
        guard.check()
        r = c.get(f"{K}/apps/{VF_NFS}/vinylflow")
        return r.status_code == 200 and (r.json().get("ready") or 0) >= 1

    until("VinylFlow on NFS ready", nfs_ready, 10 * 60)
    write = [
        "exec",
        "deploy/vinylflow",
        "--",
        "sh",
        "-c",
        "echo x > /output/probe && echo wrote || echo refused",
    ]
    before = kubectl(kube, "-n", VF_NFS, *write).strip()
    node_sh(vm, "the export's folder to 1000", "chown 1000:1000 /srv/nfs/albums")
    after = kubectl(kube, "-n", VF_NFS, *write).strip()
    owner = node_sh(vm, "the probe on the NAS", "stat -c '%u:%g' /srv/nfs/albums/probe").strip()
    if (before, after, owner) != ("refused", "wrote", "1000:1000"):
        raise Fail(f"NFS: {before} while root's, {after} once 1000's, owned {owner}")
    done.append("NFS: refused while the folder was root's, written as 1000:1000 once it was 1000's")
    return done


def reached(address: str, port: int) -> bool:
    with contextlib.suppress(OSError), socket.create_connection((address, port), timeout=5):
        return True
    return False


def run_batch(
    c: httpx.Client, args: argparse.Namespace, guard: common.Guard, kube: Path
) -> list[str]:
    done: list[str] = []
    try:
        return batch(c, args, guard, done, kube)
    except Fail as e:  # what passed, and what the failing one said, before the teardown
        info = ""
        with contextlib.suppress(Fail):
            info = kubectl(kube, "get", "pods", "-o", "wide")
            info += kubectl(kube, "describe", "pods")[-2500:]
            for pod in kubectl(kube, "get", "pods", "-o", "name").split():
                info += f"\n--- {pod}\n" + kubectl(kube, "logs", pod, "--tail", "30")
        raise Fail(f"{e}\n  passed: {done}\n{info}") from e


def batch(
    c: httpx.Client, args: argparse.Namespace, guard: common.Guard, done: list[str], kube: Path
) -> list[str]:
    cards = {t["id"]: t for t in ok(c.get(f"{K}/templates"), "templates")}
    for tid in BATCHES[args.batch]:
        card = cards[tid]
        body: dict[str, Any] = {"stack": STACK, "answers": least_answers(card)}
        got = ok(c.post(f"{K}/templates/{tid}/deploy", json=body), f"deploy {tid}")
        if got["failed"]:
            raise Fail(f"{tid}: {got['failed']}")
        start = time.monotonic()
        for name in got["deployed"]:
            until(f"{tid}'s {name} ready", lambda n=name: watched(guard, c, n), 15 * 60)
        how = "ready"
        for name in got["deployed"]:
            form = ok(c.get(f"{K}/apps/{STACK}/{name}"), name)["form"]
            # a setup page first (AdGuard Home answers DNS only once it's set up; review)
            pub = [p for p in form["ports"] if p["public"] and p["protocol"] == "TCP"]
            tcp = [p["port"] for p in sorted(pub, key=lambda p: p.get("name") != "setup")]
            if tcp:
                until(f"{tid} on {tcp[0]}", lambda p=tcp[0]: reached(args.service_address, p), 600)
                how = f"ready, TCP {tcp[0]} reached on its address"
                if tid in SIGN_IN:
                    base = f"http://{args.service_address}:{tcp[0]}"
                    how += "; " + SIGN_IN[tid](base, body["answers"])
        if tid == "vikunja" and args.batch == "third":  # the guide's kubectl command
            out = kubectl(kube, "exec", "deploy/vikunja", "--", "/app/vikunja/vikunja",
                          "user", "create", "--help")  # fmt: skip
            if "--username" not in out or "--email" not in out:
                raise Fail(f"vikunja user create: {out[:300]!r}")
            how += "; `vikunja user create` runs by kubectl exec (-u, -e)"
        done.append(f"{tid}: {how} ({time.monotonic() - start:.0f} s)")
        for name in got["deployed"]:
            ok(
                c.delete(f"{K}/apps/{STACK}/{name}", params={"keep_volume": False}),
                f"delete {name}",
            )
        for name in got["deployed"]:
            until(
                f"{name} gone",
                lambda n=name: c.get(f"{K}/apps/{STACK}/{n}").status_code == 404,
                600,
            )

        def address_free() -> bool:
            svc = ok(c.get(f"{K}/addresses"), "addresses")["services"]
            return not [x for x in svc if x.get("namespace") == STACK]

        until("its address free again", address_free, 600, 10)
    return done


def teardown(
    c: httpx.Client | None, args: argparse.Namespace, images: set[str], before: set[str]
) -> None:
    """Through the app (the cluster deletes its own VM, load balancers, identity and
    claims), then in LXD for whatever is left, each step going on past a failure."""
    problems: list[str] = []
    if c is not None:
        try:
            if c.get(f"{K}/cluster").json().get("cluster"):
                print("deleting the cluster:", c.delete(f"{K}/cluster").status_code, flush=True)
                until(
                    "the cluster gone",
                    lambda: not c.get(f"{K}/cluster").json().get("cluster"),
                    20 * 60,
                    15,
                )
            for up in c.get("/api/kubernetes/uplinks").json():
                for p in up.get("pools", []):
                    if p.get("project") == PROJECT:
                        c.delete(f"/api/kubernetes/pools/{p['id']}")
        except Exception as e:  # noqa: BLE001 - LXD's own clean-up follows
            problems.append(f"through the app: {type(e).__name__}: {e}")
    steps: list[tuple[str, Any]] = [
        ("VMs", delete_vms),
        ("load balancers", lambda: delete_lbs(args)),
        ("CSI identity", delete_identity),
        ("volumes", lambda: delete_volumes(before)),
        ("images", lambda: common.delete_images(images)),
    ]
    for what, step in steps:
        try:
            step()
        except BaseException as e:  # noqa: BLE001 - said below, the rest still tried
            problems.append(f"{what}: {e}")
    if problems:
        raise SystemExit("clean-up incomplete: " + "; ".join(problems))


def delete_vms() -> None:
    for name in our_instances():
        common.delete_instance(name)


def our_instances() -> list[str]:
    urls = req("GET", f"/1.0/instances?project={PROJECT}")["metadata"]
    names = [u.split("?")[0].rsplit("/", 1)[1] for u in urls]
    return [n for n in names if n.startswith(CLUSTER)]


def delete_lbs(args: argparse.Namespace) -> None:
    """Only the two addresses the run was given, on its network."""
    for addr in (args.api_address, args.service_address):
        path = f"/1.0/networks/{args.network}/load-balancers/{addr}?project={PROJECT}"
        with contextlib.suppress(SystemExit):  # not there: nothing to do
            req("GET", path)
            req("DELETE", path)


def delete_identity() -> None:
    name = csi_identity(PROJECT)
    for path in (f"/1.0/auth/identities/bearer/{name}", f"/1.0/auth/groups/{name}"):
        with contextlib.suppress(SystemExit):
            req("GET", path)
            req("DELETE", path)


def delete_volumes(before: set[str]) -> None:
    for v in sorted(vols() - before):  # only the run's, in the test project
        pool, name = v.split("/", 1)
        with contextlib.suppress(SystemExit):
            wait(
                req("DELETE", f"/1.0/storage-pools/{pool}/volumes/custom/{name}?project={PROJECT}")
            )
    if still := vols() - before:
        raise SystemExit(f"volumes left in {PROJECT}: {sorted(still)}")


def vols() -> set[str]:
    out = set()
    for p in req("GET", "/1.0/storage-pools")["metadata"]:
        pool = p.rsplit("/", 1)[1]
        got = req("GET", f"/1.0/storage-pools/{pool}/volumes/custom?project={PROJECT}")
        out |= {f"{pool}/{u.split('?')[0].rsplit('/', 1)[1]}" for u in got["metadata"]}
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--api-address", required=True)
    ap.add_argument("--service-address", required=True)
    ap.add_argument("--network", default="legacy-infra")
    ap.add_argument("--pool", default="")
    ap.add_argument(
        "--batch", choices=sorted(BATCHES), help="a batch of templates, not Bedrock's seeding"
    )
    ap.add_argument("--vinylflow", action="store_true", help="VinylFlow on SMB and NFS (D117)")
    args = ap.parse_args()
    if (m := common.osd_max()) >= common.START_BELOW:
        raise SystemExit(f"an OSD is {m:.1f}% full: not starting above {common.START_BELOW}%")
    config = req("GET", f"/1.0/projects/{PROJECT}")["metadata"]["config"]
    if config.get("features.storage.volumes") != "true":  # else it lists default's (review)
        raise SystemExit(f"{PROJECT} has no volumes of its own: not touching volumes")
    projects = {u.split("?")[0].rsplit("/", 1)[1] for u in req("GET", "/1.0/projects")["metadata"]}
    if "mcui-server" in projects:  # the folder browser's: a scratch app might clean it up
        raise SystemExit("the folder browser's project mcui-server exists: not starting")
    insts = req("GET", f"/1.0/instances?project={PROJECT}")["metadata"]
    if insts:
        raise SystemExit(f"{PROJECT} isn't empty ({len(insts)} instances): not starting")
    data = Path(tempfile.mkdtemp(prefix="mcui-k3s-"))
    data.chmod(0o700)
    images, before = common.images(), vols()
    proc, c = None, None
    result: list[str] = []
    failed = ""
    limits = {"virtual_machines": "1", "cpu": "2", "memory": "5GiB", "disk": "40GiB"}

    def cleanup() -> None:
        teardown(c, args, images, before)

    try:
        with common.ceph_guard() as guard, common.raised_limits(cleanup, **limits):
            proc, c = app(data)
            try:
                result = run(c, args, data, guard)
            except Fail as e:
                failed = str(e)
    finally:
        if proc is not None:
            stop(proc)
    print(f"\nk3s templates, {time.strftime('%Y-%m-%d')} (OSD max {common.osd_max():.0f}%):")
    for line in result:
        print("  OK", line)
    if failed:
        print("  FAILED", failed, f"(the app's log: {data}/app.log)")
        raise SystemExit(1)
    shutil.rmtree(data, ignore_errors=True)  # its users, sessions and kubeconfig (review)
    print("PASSED")


if __name__ == "__main__":
    main()
