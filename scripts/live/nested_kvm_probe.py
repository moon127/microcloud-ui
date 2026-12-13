"""Can a VM in the test project run VMs of its own (nested KVM)? (owner, 2026-12-13, D113)

    .venv/bin/python scripts/live/nested_kvm_probe.py

One small Ubuntu VM in ``mcui-test`` on each member in turn (one at a time), asked for
``/dev/kvm``, the CPU's virtualisation flags and the KVM module's ``nested`` setting. It
decides what a nested test cloud can run: with nested KVM, VMs and Kubernetes too;
without, containers only. The project's limits are raised for the run and put back, the
VM and the image it pulled are deleted, and Ceph's fullness is watched throughout: the
guard cancels a pull or create under way and probes no further member. About 3 minutes a
member.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    PROJECT,
    Guard,
    Stopped,
    ceph_guard,
    delete_images,
    delete_instance,
    images,
    members,
    raised_limits,
    wait_guarded,
)
from lxd_api import exec_, req  # noqa: E402

VM = "mcui-test-kvmprobe"
IMAGE = {
    "type": "image",
    "alias": "24.04",
    "server": "https://cloud-images.ubuntu.com/releases",
    "protocol": "simplestreams",
    "mode": "pull",
}
PROBE = (
    "echo kvm=$(test -c /dev/kvm && echo yes || echo no);"
    " echo flags=$(grep -cwE 'vmx|svm' /proc/cpuinfo);"
    " echo nested=$(cat /sys/module/kvm_intel/parameters/nested"
    " /sys/module/kvm_amd/parameters/nested 2>/dev/null | head -1);"
    " echo cpu=$(grep -m1 'model name' /proc/cpuinfo | cut -d: -f2 | xargs)"
)


def probe(member: str, guard: Guard) -> dict[str, str]:
    vm = {
        "name": VM,
        "type": "virtual-machine",
        "source": IMAGE,
        "config": {"limits.cpu": "2", "limits.memory": "2GiB"},
        "devices": {"root": {"type": "disk", "path": "/", "pool": "remote", "size": "10GiB"}},
    }
    wait_guarded(req("POST", f"/1.0/instances?project={PROJECT}&target={member}", json=vm), guard)
    guard.check()
    start = req("PUT", f"/1.0/instances/{VM}/state?project={PROJECT}", json={"action": "start"})
    wait_guarded(start, guard)
    for _ in range(60):  # the agent comes up with the guest
        guard.check()
        try:
            rc, out, _err = exec_(VM, PROBE)
            if rc == 0 and "kvm=" in out:
                return dict(line.split("=", 1) for line in out.split() if "=" in line) | {
                    "cpu": out.split("cpu=", 1)[1].strip()
                }
        except Stopped:
            raise
        except SystemExit:
            pass
        time.sleep(5)
    raise SystemExit(f"{member}: the VM's agent never answered")


def main() -> int:
    keep = images()
    results: dict[str, dict[str, str]] = {}

    def cleanup() -> None:
        delete_instance(VM)
        delete_images(keep)
        print("cleaned up: the VM and the images it pulled")

    with (
        ceph_guard() as guard,
        raised_limits(cleanup, virtual_machines="1", memory="3GiB", disk="16GiB", cpu="2"),
    ):
        for m in members():
            if guard.stopped:  # no more VMs
                print("stopped:", guard.stopped)
                break
            name = m["server_name"]
            try:
                results[name] = probe(name, guard)
            except SystemExit as e:
                results[name] = {"error": str(e)}
            finally:
                delete_instance(VM)
            print(name, results[name])
    print()
    for name, r in results.items():
        if "error" in r:
            print(f"{name}: not probed: {r['error']}")
        else:
            print(f"{name}: /dev/kvm {r['kvm']}, nested {r.get('nested') or '?'}, {r.get('cpu')}")
    ok = bool(results) and all(
        r.get("kvm") == "yes" and r.get("nested") in ("Y", "1") for r in results.values()
    )
    print("nested KVM on every member" if ok else "not on every member: see above")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
