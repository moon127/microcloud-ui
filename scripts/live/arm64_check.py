"""The arm64 release check (owner, 2026-12-13): a release's aarch64 bundle and image in a
throwaway Lima VM on an Apple-silicon Mac, against an LXD of the VM's own.

    .venv/bin/python scripts/live/arm64_check.py edge                  # the tip of main
    .venv/bin/python scripts/live/arm64_check.py 0.7.2                 # a release
    .venv/bin/python scripts/live/arm64_check.py edge --ubuntu 26.04   # the py3.14 bundle
    .venv/bin/python scripts/live/arm64_check.py edge --keep           # leave the VM up

The VM gets **no mounts from the Mac** (Lima's templates mount the home folder, which
holds the dev cluster's keys: review), and the first step checks none are there.

What it checks, in the VM: the bundle against the release's ``SHA256SUMS``, ``install.sh``,
the service's version, ``mcui check``; then, through the app's API as a browser would:
sign-in, the instance list, starting an Alpine container, an exec terminal (``uname -m``
says ``aarch64``, and the session ends cleanly after ``exit``), a metrics query and the
UI. Then the bundle is uninstalled and the image runs under **the bundle's own Quadlet
unit** (read-only and without capabilities, as shipped; the run checks read-only), pulled
by version for a release and by commit for edge (``:edge-<sha>``), and checked for its
architecture, version and revision labels (the commit behind the release or edge);
then its health check, ``mcui check`` and the same API checks. What ran (LXD, Podman, the
image's digest, the bundle's checksum) is printed for LIVE-TESTS. About 15 minutes.

Releases before 0.7.2 fail the terminal step: their session never ended after ``exit``
(fixed in 0.7.2).

Needs: ``limactl`` (Lima 2.x), ``gh`` (signed in), arm64 macOS, about 6 GiB of free memory
and 20 GiB of disk, and the internet (GitHub, GHCR, the snap store,
images.lxd.canonical.com).
"""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

VM = "mcui-arm64-check"
REPO = "moon127/microcloud-ui"
WORK = "/root/check"  # in the VM: the scripts, the downloads and the logs
DROP = "/tmp"  # noqa: S108 (in the throwaway VM: where limactl copy puts them first)
PYTHON = {"24.04": "py3.12", "26.04": "py3.14"}

# run as root in the VM: install the bundle, give it an LXD of its own, a user and a
# container to work on. Prints "OK <step>" lines; stops at the first failure, saying why.
SETUP = r"""
set -euo pipefail
TAG="$1"; NAME="$2"; V="$3"  # the release's tag, the bundle's name, its version
W=/root/check; cd "$W"
step() { echo "OK $*"; }
fail() { echo "FAIL $1"; [ -f "${2:-}" ] && tail -40 "$2"; exit 1; }
# nothing of the Mac's: no shared folders (Lima's templates mount the home folder)
if findmnt -rn -t virtiofs,9p,fuse.sshfs >/dev/null || [ -d /Users ]; then
  fail "the Mac's folders are mounted in the VM"
fi
step "no folders from the Mac"
export DEBIAN_FRONTEND=noninteractive
apt-get -qq update > apt.log 2>&1 || fail "apt-get update" apt.log
apt-get -qq install -y python3-venv openssl podman >> apt.log 2>&1 || fail "apt-get install" apt.log
B="https://github.com/moon127/microcloud-ui/releases/download/$TAG"
curl -fsSLO "$B/$NAME.tar.gz"
curl -fsSLO "$B/SHA256SUMS"
sha256sum --ignore-missing -c SHA256SUMS > sums.log 2>&1 || fail "checksum" sums.log
grep -q "^$NAME.tar.gz: OK" sums.log || fail "checksum: $NAME isn't in SHA256SUMS" sums.log
step "checksum $(grep " $NAME.tar.gz\$" SHA256SUMS | cut -c1-16)"
tar xzf "$NAME.tar.gz"
(cd "$NAME" && ./install.sh) > install.log 2>&1 || fail "install.sh" install.log
step "install.sh"
[ "$(mcui --version)" = "mcui $V" ] || fail "mcui --version: $(mcui --version)"
systemctl is-active --quiet mcui || fail "the service isn't running"
step "service $V"
snap install lxd --channel=6/stable > lxd.log 2>&1 || fail "snap install lxd" lxd.log
lxd waitready --timeout=120
lxd init --auto --network-address=127.0.0.1 --network-port=8443 --storage-backend=dir
sudo -u mcui bash -c 'cd /etc/mcui/certs &&
  openssl ecparam -name secp384r1 -genkey -noout -out client.key &&
  openssl req -new -x509 -sha384 -days 30 -key client.key -subj /CN=microcloud-ui \
    -out client.crt &&
  openssl ecparam -name secp384r1 -genkey -noout -out metrics.key &&
  openssl req -new -x509 -sha384 -days 30 -key metrics.key -subj /CN=microcloud-ui-metrics \
    -out metrics.crt &&
  chmod 600 *.key'
# lxc reads YAML from stdin when it isn't a terminal, and waits for it (seen live: a
# 10-minute hang under limactl shell): never let it, so </dev/null on every lxc
timeout 120 lxc config trust add /etc/mcui/certs/client.crt </dev/null
timeout 120 lxc config trust add /etc/mcui/certs/metrics.crt --type=metrics </dev/null
install -o mcui -g mcui -m 644 /var/snap/lxd/common/lxd/server.crt /etc/mcui/certs/lxd-cluster.crt
cat >> /etc/mcui/config.toml <<EOF

[lxd]
endpoints   = ["https://127.0.0.1:8443"]
server_cert = "/etc/mcui/certs/lxd-cluster.crt"
server_name = "$(hostname)"
client_cert = "/etc/mcui/certs/client.crt"
client_key  = "/etc/mcui/certs/client.key"

[metrics]
cert = "/etc/mcui/certs/metrics.crt"
key  = "/etc/mcui/certs/metrics.key"
EOF
mcui check > check.log 2>&1 || true
grep -q "^Result: OK" check.log || fail "mcui check" check.log
step "mcui check ($(snap list lxd | awk 'NR==2 {print "LXD " $2}'))"
systemctl restart mcui
printf 'arm64-%s\n' "$(openssl rand -hex 8)" > pw
chmod 600 pw
mcui user add admin --role admin --password-stdin < pw >/dev/null
timeout 300 lxc init images:alpine/3.22 a1 --debug </dev/null > lxc.log 2>&1 ||
  fail "an Alpine container" lxc.log
step "LXD with a container"
"""

# run as root in the VM, after SETUP: the bundle out, the image in under the bundle's own
# Quadlet unit (read-only, no capabilities), on the same LXD, config and certificates
CONTAINER = r"""
set -euo pipefail
NAME="$1"; V="$2"; TAG="$3"; REV="$4"  # bundle, version, image tag, the commit
I="ghcr.io/moon127/microcloud-ui:$TAG"
W=/root/check; cd "$W"
step() { echo "OK $*"; }
fail() { echo "FAIL $1"; [ -f "${2:-}" ] && tail -40 "$2"; exit 1; }
# the API checks run with the bundle's Python (httpx, websockets): kept before it goes
cp -a "$(readlink -f /opt/mcui/current)" "$W/py"
(cd "$NAME" && ./install.sh --uninstall) > uninstall.log 2>&1 || fail "uninstall" uninstall.log
! systemctl is-active --quiet mcui || fail "the bundle's service is still running"
timeout 900 podman pull -q "$I" > pull.log 2>&1 || fail "pull $I" pull.log
label() { podman image inspect "$I" --format "{{index .Labels \"org.opencontainers.image.$1\"}}"; }
[ "$(podman image inspect "$I" --format '{{.Architecture}}')" = arm64 ] || fail "not arm64"
[ "$(label version)" = "$V" ] || fail "image version $(label version), not $V"
[ "$(label revision)" = "$REV" ] || fail "image revision $(label revision), not $REV"
DIGEST=$(podman image inspect "$I" --format '{{.Digest}}' | cut -c1-19)
step "image arm64, $V, $(podman --version), $DIGEST"
# the Quadlet's layout (DEPLOY 9.2): config root:8843, certificates 8843's
chown root:8843 /etc/mcui /etc/mcui/config.toml && chmod 750 /etc/mcui
chmod 640 /etc/mcui/config.toml && chown -R 8843:8843 /etc/mcui/certs
mkdir -p /etc/containers/systemd
U=/etc/containers/systemd/mcui.container
sed "s|^Image=.*|Image=$I|" "$NAME/container/mcui.container" > "$U"
grep -q "^ReadOnly=true" "$U" || fail "the unit isn't read-only"
systemctl daemon-reload
systemctl start mcui || { journalctl -u mcui --no-pager | tail -40; fail "the Quadlet unit"; }
for _ in $(seq 1 30); do podman healthcheck run mcui >/dev/null 2>&1 && break; sleep 2; done
podman healthcheck run mcui >/dev/null 2>&1 || fail "container health"
[ "$(podman inspect mcui --format '{{.HostConfig.ReadonlyRootfs}}')" = true ] || fail "rootfs"
step "Quadlet unit up and healthy, read-only"
[ "$(podman exec mcui uname -m)" = aarch64 ] || fail "uname -m in the container"
podman exec mcui mcui check > ccheck.log 2>&1 || true
grep -q "^Result: OK" ccheck.log || fail "mcui check in the container" ccheck.log
step "mcui check in the container"
podman exec -i mcui mcui user add admin --role admin --password-stdin < pw >/dev/null
"""

# run with the bundle's Python (httpx, websockets), isolated (-I): the API as a browser uses it
SMOKE = r"""
import asyncio, ssl, sys, time
import httpx, websockets

B = "https://127.0.0.1:8843"
want = sys.argv[1]

def fail(what):
    print(f"FAIL {what}")
    sys.exit(1)

c = httpx.Client(base_url=B, verify=False, timeout=30)
for _ in range(30):
    try:
        if c.get("/api/health").status_code == 200:
            break
    except httpx.HTTPError:
        pass
    time.sleep(2)
pw = open("/root/check/pw").read().strip()
r = c.post("/api/auth/login", json={"username": "admin", "password": pw})
if r.status_code != 200:
    fail(f"sign-in: HTTP {r.status_code}")
c.headers["X-CSRF-Token"] = r.json().get("csrf", "")
if c.get("/api/health").json().get("version") != want:
    fail("health: not the version under test")
print("OK sign-in, version")
names = [i["name"] for i in c.get("/api/instances", params={"project": "default"}).json()]
if "a1" not in names:
    fail(f"instances: {names}")

def state(want_status):
    for _ in range(30):
        if c.get("/api/instances/default/a1").json().get("status") == want_status:
            return True
        time.sleep(1)
    return False

c.put("/api/instances/default/a1/state", json={"action": "start"}).raise_for_status()
if not state("Running"):
    fail("a1 didn't start")
print("OK instance list, start")
sid = c.post("/api/instances/default/a1/exec", json={"cols": 100, "rows": 30}).json()["id"]
ctx = ssl.create_default_context()
ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
cookie = "; ".join(f"{k}={v}" for k, v in c.cookies.items())

async def terminal():
    out = b""
    async with websockets.connect(
        f"wss://127.0.0.1:8843/api/streams/{sid}", ssl=ctx, subprotocols=["binary"],
        additional_headers={"Cookie": cookie, "Origin": B},
    ) as ws:
        await asyncio.sleep(1)
        await ws.send(b"uname -m; exit\n")
        try:
            async for m in ws:
                out += m if isinstance(m, bytes) else m.encode()
        except websockets.ConnectionClosed:
            pass
    return out, ws.close_code

try:
    out, code = asyncio.run(asyncio.wait_for(terminal(), 30))
except TimeoutError:
    fail("terminal: the session didn't end within 30 s of `exit`")
if b"aarch64" not in out:
    fail(f"terminal: {out[-200:]!r}")
if code not in (1000, None):
    fail(f"terminal: closed with {code}, not cleanly")
print("OK terminal (aarch64, ends cleanly after exit)")
if c.get("/api/metrics/query", params={"name": "lxd_cpu_seconds_total"}).status_code != 200:
    fail("metrics query")
if c.get("/").status_code != 200:
    fail("the UI")
print("OK metrics, UI")
# stopped again, so the next run's start is a real one
c.put("/api/instances/default/a1/state", json={"action": "stop", "force": True})
if not state("Stopped"):
    fail("a1 didn't stop")
"""


def lima(*args: str, check: bool = True, timeout: float = 1800) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 (our own fixed arguments)
        ["limactl", *args],  # noqa: S607 (limactl from PATH, as the developer runs it)
        capture_output=True,
        text=True,
        check=check,
        timeout=timeout,
    )


def gh(*args: str) -> str:
    return subprocess.run(  # noqa: S603
        ["gh", *args],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    ).stdout


def put(text: str, name: str) -> None:
    """``text`` into the VM's work folder as ``name``."""
    with tempfile.NamedTemporaryFile("w", suffix=Path(name).suffix, delete=False) as f:
        f.write(text)
    try:
        lima("copy", f.name, f"{VM}:{DROP}/{name}")  # as the VM's user, then root's folder
        lima("shell", "--workdir", "/", VM, "--", "sudo", "install", "-D", "-m", "600",
             f"{DROP}/{name}", f"{WORK}/{name}")  # fmt: skip
    finally:
        Path(f.name).unlink()


def in_vm(script: str, name: str, *args: str) -> tuple[bool, str]:
    """Run ``script`` as root in the VM; (passed, its output)."""
    put(script, name)
    r = lima("shell", "--workdir", "/", VM, "--", "sudo", "bash", f"{WORK}/{name}", *args,
             check=False)  # fmt: skip
    return r.returncode == 0, (r.stdout + r.stderr).strip()


def smoke(version: str, python: str = "/opt/mcui/current/bin/python3") -> tuple[bool, str]:
    put(SMOKE, "smoke.py")
    run = f"cd {WORK} && {python} -I smoke.py {version}"
    r = lima("shell", "--workdir", "/", VM, "--", "sudo", "bash", "-c", run, check=False,
             timeout=300)  # fmt: skip
    return r.returncode == 0, (r.stdout + r.stderr).strip()


def target(version: str, py: str) -> tuple[str, str, str, str, str]:
    """(release tag, bundle name, version, image tag, commit) for a version, or ``edge``."""
    if version == "edge":
        assets = json.loads(gh("release", "view", "edge", "-R", REPO, "--json", "assets"))
        suffix = f"-{py}-aarch64.tar.gz"
        names = [x["name"] for x in assets["assets"] if x["name"].endswith(suffix)]
        if len(names) != 1:
            sys.exit(f"edge: no single {suffix} bundle ({names})")
        bundle = names[0].removesuffix(".tar.gz")
        version = bundle.removeprefix("mcui-").removesuffix(f"-{py}-aarch64")
        tag = "edge"
    else:
        tag, bundle = f"v{version}", f"mcui-{version}-{py}-aarch64"
    commit = gh("api", f"repos/{REPO}/commits/{tag}", "--jq", ".sha").strip()
    # edge: the build of the pre-release's own commit, not whatever :edge is by now
    image = f"edge-{commit[:7]}" if tag == "edge" else version
    return tag, bundle, version, image, commit


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("version", help="a released version, e.g. 0.7.2, or edge")
    ap.add_argument("--ubuntu", choices=sorted(PYTHON), default="24.04")
    ap.add_argument("--keep", action="store_true", help="leave the VM up afterwards")
    a = ap.parse_args()
    if platform.machine() != "arm64" or not shutil.which("limactl") or not shutil.which("gh"):
        sys.exit("needs an Apple-silicon Mac with Lima (limactl) and gh")
    py = PYTHON[a.ubuntu]
    tag, bundle, version, image, commit = target(a.version, py)
    listed = lima("list", "--json").stdout.splitlines()
    if any(json.loads(v).get("name") == VM for v in listed if v.strip()):
        sys.exit(f"a VM {VM} is there already: `limactl delete -f {VM}` first")
    results: list[str] = []
    passed, created, deleted = True, False, False
    steps: list[tuple[str, Callable[[], tuple[bool, str]]]] = [
        ("bundle", lambda: in_vm(SETUP, "setup.sh", tag, bundle, version)),
        ("bundle API", lambda: smoke(version)),
        ("image", lambda: in_vm(CONTAINER, "container.sh", bundle, version, image, commit)),
        ("image API", lambda: smoke(version, f"{WORK}/py/bin/python3")),
    ]
    try:
        # no mounts: Lima's templates share the Mac's home folder, the dev keys with it
        lima("create", f"--name={VM}", "--cpus=4", "--memory=4", "--disk=20", "--tty=false",
             "--mount-none", "--set", '.portForwards=[{"ignore":true,"guestPortRange":[1,65535]}]',
             f"template:ubuntu-{a.ubuntu}")  # fmt: skip
        created = True
        lima("start", VM, "--tty=false")
        for label, run in steps:
            try:
                ok, out = run()
            except subprocess.SubprocessError as e:
                ok, out = False, f"FAIL {label}: {e}"
            results += [line for line in out.splitlines() if line.startswith(("OK ", "FAIL "))]
            if not ok:
                passed = False
                results.append(f"FAILED in {label}; the end of its output:\n{out[-1500:]}")
                break
    except subprocess.SubprocessError as e:
        passed = False
        results.append(f"FAILED setting up the VM: {e}")
    finally:
        if created and not a.keep:
            deleted = lima("delete", "-f", VM, check=False).returncode == 0
    print(f"arm64 check, {version} ({commit[:7]}) on Ubuntu {a.ubuntu} ({py}):")
    print("\n".join(f"  {r}" for r in results))
    if created and not a.keep and not deleted:
        print(f"VM NOT deleted: `limactl delete -f {VM}`")
        return 1
    print("PASSED" if passed else "FAILED", "(VM kept)" if a.keep else "(VM deleted)")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
