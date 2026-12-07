"""The LXD calls a k3s cluster needs (D102), in one place, so tests can stand in for them.

The app's admin certificate makes them; the routes have already checked the user's
right in the project (manage), and that the project isn't restricted (see ``service``).
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
from typing import Any

from mcui.lxd import operations
from mcui.lxd.client import LXDClient, LXDError
from mcui.lxd.server import FEATURES

MAX_OUTPUT = 256 * 1024  # of a command's recorded output kept
ALL = {"all-projects": "true"}
CSI_PERMISSIONS = ("can_view", "storage_volume_manager", "can_edit_instances")
# what the LXD CSI driver needs of LXD (6.6 or newer), from the app's feature table (D19):
# volumes through the guest's /dev/lxd, with a bearer token (D108: 5.21 has neither)
NEEDED_EXTENSIONS = FEATURES["kubernetes"]


def csi_identity(project: str) -> str:
    """The DevLXD identity (and its group) the CSI driver of ``project``'s cluster uses."""
    return f"mcui-k3s-{project}"


LOCAL_DRIVERS = ("zfs", "lvm", "btrfs", "dir")  # one member's disks (K5a)


class Ops:
    def __init__(self, lxd: LXDClient) -> None:
        self.lxd = lxd

    async def missing_extensions(self) -> list[str]:
        """The API extensions a cluster needs that this LXD hasn't."""
        have = set(((await self.lxd.get("/1.0")) or {}).get("api_extensions") or [])
        return [e for e in NEEDED_EXTENSIONS if e not in have]

    # --- the project ------------------------------------------------------------------

    async def project_config(self, project: str) -> dict[str, str]:
        p = await self.lxd.get(f"/1.0/projects/{project}")
        return dict((p or {}).get("config") or {})

    async def set_project_key(self, project: str, key: str, value: str | None) -> None:
        """Set (or with ``None`` remove) one key, leaving the rest as they are."""
        p = await self.lxd.get(f"/1.0/projects/{project}")
        config = dict(p.get("config") or {})
        if value is None:
            config.pop(key, None)
        else:
            config[key] = value
        await self.lxd.query(
            "PUT",
            f"/1.0/projects/{project}",
            json={"config": config, "description": p.get("description", "")},
        )

    async def members(self) -> list[str]:
        """Cluster members online (a standalone server: none listed)."""
        try:
            ms = await self.lxd.get("/1.0/cluster/members", recursion=1)
        except LXDError:
            return []
        return [m["server_name"] for m in ms or [] if m.get("status") == "Online"]

    async def pools(self) -> list[tuple[str, str]]:
        return [
            (p["name"], p["driver"])
            for p in await self.lxd.get("/1.0/storage-pools", recursion=1) or []
        ]

    async def networks(self, project: str) -> list[tuple[str, str]]:
        nets = await self.lxd.get("/1.0/networks", recursion=1, project=project) or []
        return [(n["name"], n["type"]) for n in nets if n.get("managed")]

    async def uplink_of(self, project: str, network: str) -> str:
        """The uplink an OVN network sits on."""
        n = await self.lxd.get(f"/1.0/networks/{network}", project=project)
        return str(((n or {}).get("config") or {}).get("network", ""))

    async def uplinks(self) -> list[tuple[str, dict[str, str]]]:
        """The physical (uplink) networks and their config."""
        nets = await self.lxd.get("/1.0/networks", recursion=1) or []
        return [
            (n["name"], dict(n.get("config") or {}))
            for n in nets
            if n.get("managed") and n.get("type") == "physical"
        ]

    async def ovn_networks(self) -> list[tuple[str, str, dict[str, str]]]:
        """Every OVN network: (its project, name, config) (K4c)."""
        nets = await self.lxd.get("/1.0/networks", recursion=1, **ALL) or []
        return [
            (str(n.get("project") or "default"), n["name"], dict(n.get("config") or {}))
            for n in nets
            if n.get("type") == "ovn"
        ]

    async def network_home(self, project: str) -> str:
        """The project a project's networks live in: its own with features.networks,
        else default's."""
        features = (await self.project_config(project)).get("features.networks", "false")
        return project if features == "true" else "default"

    async def network_used(self, network: str) -> list[ipaddress.IPv4Network]:
        """What's taken inside an OVN network's subnet: its instances' addresses, its load
        balancers and forwards (not the subnet itself), and the fixed addresses of NICs on
        it, stopped instances' too, which the allocations leave out (K4c review). By name
        across projects: a same-named network elsewhere only takes more."""
        used: list[ipaddress.IPv4Network] = []

        def add(value: object) -> None:
            for part in str(value or "").split(","):
                with contextlib.suppress(ValueError):
                    net = ipaddress.ip_network(part.strip(), strict=False)
                    if isinstance(net, ipaddress.IPv4Network):
                        used.append(net)

        for a in await self.lxd.get("/1.0/network-allocations", **ALL) or []:
            if a.get("network") == network and a.get("type") != "network":
                add(a.get("addresses"))
        for i in await self.lxd.get("/1.0/instances", recursion=1, **ALL) or []:
            for dev in (i.get("expanded_devices") or {}).values():
                if dev.get("type") == "nic" and dev.get("network") == network:
                    add(dev.get("ipv4.address"))
        return used

    async def used_addresses(self, uplink: str) -> list[ipaddress.IPv4Network]:
        """What LXD counts as in use when it checks a listen address, in every project
        (``checkAddressNotInUse``; D102 review): its allocations (forwards, load balancers,
        NICs, networks' subnets), and what they leave out: OVN routers' uplink addresses and
        SNAT addresses, and instance NICs' external routes."""
        used: list[ipaddress.IPv4Network] = []

        def add(value: object) -> None:
            for part in str(value or "").split(","):
                with contextlib.suppress(ValueError):
                    net = ipaddress.ip_network(part.strip(), strict=False)
                    if isinstance(net, ipaddress.IPv4Network):
                        used.append(net)

        for a in await self.lxd.get("/1.0/network-allocations", **ALL) or []:
            add(a.get("addresses"))
        for n in await self.lxd.get("/1.0/networks", recursion=1, **ALL) or []:
            config = n.get("config") or {}
            if n.get("type") == "ovn" and config.get("network") == uplink:
                add(config.get("volatile.network.ipv4.address"))
                add(config.get("ipv4.nat.address"))
        for i in await self.lxd.get("/1.0/instances", recursion=1, **ALL) or []:
            for dev in (i.get("expanded_devices") or {}).values():
                if dev.get("type") == "nic":
                    add(dev.get("ipv4.routes.external"))
        return used

    # --- nodes ------------------------------------------------------------------------

    async def nodes(self, project: str, cluster: str) -> list[dict[str, Any]]:
        insts = await self.lxd.get("/1.0/instances", recursion=2, project=project) or []
        return [i for i in insts if (i.get("config") or {}).get("user.mcui.k3s") == cluster]

    async def create_vm(self, project: str, body: dict[str, Any], target: str | None) -> None:
        params = {"project": project, **({"target": target} if target else {})}
        st = await operations.start(self.lxd, "POST", "/1.0/instances", json=body, params=params)
        await operations.finished(self.lxd, st, limit=1800)  # the image may be downloaded

    async def delete_vm(self, project: str, name: str) -> None:
        p = {"project": project}
        with contextlib.suppress(LXDError):  # already stopped
            st = await operations.start(
                self.lxd,
                "PUT",
                f"/1.0/instances/{name}/state",
                params=p,
                json={"action": "stop", "force": True},
            )
            # to its end: a busy VM can take longer than one wait, and its delete is
            # then refused as running (seen live)
            await operations.finished(self.lxd, st, limit=600)
        await operations.run(self.lxd, "DELETE", f"/1.0/instances/{name}", params=p)

    async def address(self, project: str, name: str) -> str | None:
        """The VM's first IPv4 address on eth0 (from its agent)."""
        st = await self.lxd.get(f"/1.0/instances/{name}/state", project=project)
        return lan_ipv4((st or {}).get("network") or {}) or None

    async def wait_agent(self, project: str, name: str, timeout: float = 600) -> None:
        """Until the VM's agent answers (it's booted) and cloud-init is done."""
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while True:
            try:
                rc, _, _ = await self.exec(
                    project, name, "cloud-init status --wait >/dev/null 2>&1; true", 300
                )
                if rc == 0:
                    return
            except LXDError:
                pass
            if loop.time() > end:
                raise LXDError(f"{name} didn't come up in {timeout:.0f} s")
            await asyncio.sleep(5)

    async def exec(
        self, project: str, name: str, script: str, timeout: float = 900
    ) -> tuple[int, str, str]:
        """Run ``script`` with bash; (exit code, stdout, stderr), each capped. The command
        is visible on the Operations page: never put a secret in it."""
        p = {"project": project}
        st = await operations.start(
            self.lxd,
            "POST",
            f"/1.0/instances/{name}/exec",
            params=p,
            json={
                "command": ["bash", "-c", script],
                "record-output": True,
                "interactive": False,
                "wait-for-websocket": False,
                "environment": {},
            },
        )
        st = await operations.finished(self.lxd, st, limit=timeout)
        md = ((st.operation or {}).get("metadata")) or {}
        out: dict[str, str] = {}
        for fd, log_path in (md.get("output") or {}).items():
            out[fd] = await self._capped(log_path, p)
            await self.lxd.raw("DELETE", log_path, params=p)
        return int(md.get("return", -1)), out.get("1", ""), out.get("2", "")

    async def _capped(self, log_path: str, params: dict[str, str]) -> str:
        """At most ``MAX_OUTPUT`` bytes of a recorded output, read as it comes: what runs in
        a node (a replaced kubectl, say) mustn't fill the app's memory (D102 review)."""
        resp = await self.lxd.open_stream("GET", log_path, params=params)
        buf = bytearray()
        try:
            async for chunk in resp.aiter_bytes():
                buf += chunk
                if len(buf) >= MAX_OUTPUT:
                    del buf[MAX_OUTPUT:]
                    break
        finally:
            await resp.aclose()
        return buf.decode("utf-8", "replace")

    async def push(self, project: str, name: str, path: str, content: str, mode: str) -> None:
        """Write a file in the VM (how secrets get there)."""
        r = await self.lxd.raw(
            "POST",
            f"/1.0/instances/{name}/files",
            params={"project": project, "path": path},
            content=content.encode(),
            headers={
                "X-LXD-type": "file",
                "X-LXD-mode": mode,
                "X-LXD-uid": "0",
                "X-LXD-gid": "0",
                "X-LXD-write": "overwrite",
            },
        )
        if r.status_code >= 400:
            raise LXDError(f"writing {path} in {name}: HTTP {r.status_code}", r.status_code)

    async def pull(self, project: str, name: str, path: str) -> str:
        r = await self.lxd.raw(
            "GET", f"/1.0/instances/{name}/files", params={"project": project, "path": path}
        )
        if r.status_code >= 400:
            raise LXDError(f"reading {path} in {name}: HTTP {r.status_code}", r.status_code)
        return r.content.decode("utf-8", "replace")

    # --- the CSI driver's DevLXD identity ---------------------------------------------

    async def csi_token(self, project: str) -> str:
        """A DevLXD identity allowed to manage volumes in ``project`` only; its token."""
        name = csi_identity(project)
        await self.delete_csi_identity(project)  # a fresh one, if one was left behind
        perms = [
            {"entity_type": "project", "url": f"/1.0/projects/{project}", "entitlement": e}
            for e in CSI_PERMISSIONS
        ]
        await self.lxd.query(
            "POST",
            "/1.0/auth/groups",
            json={
                "name": name,
                "description": f"k3s CSI driver in {project}",
                "permissions": perms,
            },
        )
        await self.lxd.query(
            "POST",
            "/1.0/auth/identities/bearer",
            json={"type": "DevLXD token bearer", "name": name, "groups": [name]},
        )
        md = await self.lxd.query(
            "POST", f"/1.0/auth/identities/bearer/{name}/token", json={"expiry": ""}
        )
        return str(md["token"])

    async def delete_csi_identity(self, project: str) -> None:
        name = csi_identity(project)
        for path in (f"/1.0/auth/identities/bearer/{name}", f"/1.0/auth/groups/{name}"):
            try:
                await self.lxd.query("DELETE", path)
            except LXDError as e:
                if e.status != 404:
                    raise

    async def csi_volumes(self, project: str) -> list[tuple[str, str, str]]:
        """The CSI driver's volumes in ``project``: (pool, name, member). Local pools'
        (K5a) are each on one member, named by ``location``; remote ones have none."""
        out = []
        for pool, driver in await self.pools():
            if driver not in ("ceph", "cephfs", *LOCAL_DRIVERS):
                continue
            vols = await self.lxd.get(
                f"/1.0/storage-pools/{pool}/volumes/custom", recursion=1, project=project
            )
            out += [
                (pool, v["name"], str(v.get("location") or "") if driver in LOCAL_DRIVERS else "")
                for v in vols or []
                if str(v["name"]).startswith("csi-")
            ]
        return out

    async def delete_volume(self, project: str, pool: str, name: str, member: str = "") -> None:
        params = {"project": project, **({"target": member} if member else {})}
        await operations.run(
            self.lxd, "DELETE", f"/1.0/storage-pools/{pool}/volumes/custom/{name}", params=params
        )

    # --- the API's load balancer ------------------------------------------------------

    async def create_lb(
        self, project: str, network: str, listen: str, backends: dict[str, str], port: int
    ) -> None:
        """A load balancer on the uplink address ``listen`` to ``backends`` {node: address}
        on ``port``. LXD makes it in an operation, and checks the address there: waited
        for, so a refusal ("in use") is seen (D102 review)."""
        body = {
            "listen_address": listen,
            "description": "k3s API (microcloud-ui)",
            "config": {},
            "backends": [
                {"name": n, "target_address": a, "target_port": str(port)}
                for n, a in backends.items()
            ],
            "ports": [
                {"protocol": "tcp", "listen_port": str(port), "target_backend": list(backends)}
            ],
        }
        await self.make_load_balancer(project, network, body)

    # --- Services' load balancers (K4a) -------------------------------------------------

    async def load_balancers(self, project: str, network: str) -> list[dict[str, Any]]:
        got = await self.lxd.get(
            f"/1.0/networks/{network}/load-balancers", project=project, recursion="1"
        )
        return [x for x in got or [] if isinstance(x, dict)]

    async def make_load_balancer(self, project: str, network: str, body: dict[str, Any]) -> None:
        """Made in an operation, which checks the address: waited for (D102 review)."""
        await operations.run(
            self.lxd,
            "POST",
            f"/1.0/networks/{network}/load-balancers",
            params={"project": project},
            json=body,
        )

    async def put_load_balancer(
        self, project: str, network: str, listen: str, body: dict[str, Any]
    ) -> None:
        await operations.run(
            self.lxd,
            "PUT",
            f"/1.0/networks/{network}/load-balancers/{listen}",
            params={"project": project},
            json={k: body[k] for k in ("description", "config", "backends", "ports")},
        )

    async def lb_targets(
        self, project: str, network: str, listen: str, port: int, names: list[str]
    ) -> None:
        """Send the load balancer's ``port`` (TCP) to these backends only; the others stay
        defined, so putting one back is this again with it listed. Its other ports, which a
        user may have added, are left as they are (D102 review)."""
        path = f"/1.0/networks/{network}/load-balancers/{listen}"
        lb = await self.lxd.get(path, project=project)
        known = {b["name"] for b in lb.get("backends") or []}
        ports = []
        for p in lb.get("ports") or []:
            ours = (
                p.get("protocol") == "tcp"
                and str(p.get("listen_port")) == str(port)
                and not p.get("target_pool")
            )
            ports.append({**p, "target_backend": [n for n in names if n in known]} if ours else p)
        await operations.run(
            self.lxd,
            "PUT",
            path,
            params={"project": project},
            json={
                "description": lb.get("description", ""),
                "config": lb.get("config") or {},
                "backends": lb.get("backends") or [],
                "ports": ports,
            },
        )

    async def lb_add_backends(
        self, project: str, network: str, listen: str, port: int, backends: dict[str, str]
    ) -> None:
        """New backends {node: address} on ``port`` defined (K5g): ``lb_targets`` sends
        traffic only to backends it knows (review: new servers were silently left out)."""
        path = f"/1.0/networks/{network}/load-balancers/{listen}"
        lb = await self.lxd.get(path, project=project)
        have = list(lb.get("backends") or [])
        known = {b["name"] for b in have}
        have += [
            {"name": n, "target_address": a, "target_port": str(port)}
            for n, a in backends.items()
            if n not in known
        ]
        await operations.run(
            self.lxd,
            "PUT",
            path,
            params={"project": project},
            json={
                "description": lb.get("description", ""),
                "config": lb.get("config") or {},
                "backends": have,
                "ports": lb.get("ports") or [],
            },
        )

    async def delete_lb(self, project: str, network: str, listen: str) -> None:
        try:
            await operations.run(
                self.lxd,
                "DELETE",
                f"/1.0/networks/{network}/load-balancers/{listen}",
                params={"project": project},
            )
        except LXDError as e:
            if e.status != 404:
                raise


# k3s's own interfaces (its pod network: flannel, the bridge, pods' veths) and others a
# node may grow: never the node's address (live, K5g: a worker joined 10.42.0.1)
VIRTUAL = ("lo", "cni", "flannel", "veth", "cali", "vxlan", "kube", "docker", "tunl", "wg")


def lan_ipv4(network: dict[str, Any]) -> str:
    """A node's own IPv4 address: eth0's, else the first other interface's that isn't
    k3s's (an image may name the NIC enp5s0)."""
    names = sorted(network, key=lambda n: (n != "eth0", n))
    for iface in names:
        if iface.startswith(VIRTUAL):
            continue
        for a in (network[iface] or {}).get("addresses") or []:
            if a.get("family") == "inet" and a.get("scope") == "global":
                return str(a["address"])
    return ""
