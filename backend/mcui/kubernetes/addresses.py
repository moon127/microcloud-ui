"""Load balancer address pools on an uplink (D102): set by a cluster admin, picked from in
order.

LXD keeps two pools of its own on an OVN uplink: ``ipv4.ovn.ranges`` for the OVN routers'
addresses (handed out in order, without looking at load balancers or forwards), and
``ipv4.routes``, where every forward and load balancer address must be. Its own pick for
those is random anywhere in the routes, which on a BGP uplink with broad routes can land
on a host LXD knows nothing of. So a cluster admin says where they may go: pools inside
the routes and clear of the OVN ranges. One inside the uplink's subnet is answered on
that subnet; one outside it is reached only through BGP, as LXD advertises each load
balancer's address to the uplink's BGP peers. IPv4 only.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable
from dataclasses import dataclass

IPv4 = ipaddress.IPv4Address
MAX_SIZE = 65536  # addresses in one pool


@dataclass(frozen=True)
class Uplink:
    name: str
    gateway: IPv4 | None
    subnet: ipaddress.IPv4Network | None
    ovn_ranges: list[tuple[IPv4, IPv4]]
    routes: list[ipaddress.IPv4Network]
    bgp: bool  # has BGP peers, which LXD advertises load balancer addresses to

    @classmethod
    def of(cls, name: str, config: dict[str, str]) -> Uplink:
        gateway = subnet = None
        raw = config.get("ipv4.gateway", "")
        if raw:
            iface = ipaddress.IPv4Interface(raw)
            gateway, subnet = iface.ip, iface.network
        routes = [
            ipaddress.IPv4Network(r.strip(), strict=False)
            for r in config.get("ipv4.routes", "").split(",")
            if r.strip()
        ]
        bgp = any(k.startswith("bgp.peers.") and k.endswith(".address") for k in config)
        return cls(
            name, gateway, subnet, parse_ranges(config.get("ipv4.ovn.ranges", "")), routes, bgp
        )


def parse_ranges(text: str) -> list[tuple[IPv4, IPv4]]:
    """LXD's ``a-b,c`` ranges."""
    out = []
    for part in (p.strip() for p in text.split(",")):
        if not part:
            continue
        lo, _, hi = part.partition("-")
        out.append((IPv4(lo.strip()), IPv4((hi or lo).strip())))
    return out


def address(value: str) -> IPv4:
    try:
        return IPv4(value.strip())
    except ValueError as e:
        raise ValueError(f"{value.strip()!r} isn't an IPv4 address") from e


def parse_pool(up: Uplink, text: str) -> tuple[IPv4, IPv4]:
    """A pool as typed: ``a.b.c.d/nn`` (without its network and broadcast addresses, below
    /31), ``first-last``, ``first-`` (up to the address before the next OVN range, or the
    end of the uplink's subnet) or one address."""
    text = text.strip()
    if "/" in text:
        try:
            net = ipaddress.IPv4Network(text, strict=False)
        except ValueError as e:
            raise ValueError(f"{text!r} isn't an IPv4 subnet") from e
        if net.prefixlen >= 31:
            return net.network_address, net.broadcast_address
        return net.network_address + 1, net.broadcast_address - 1
    first, dash, last = text.partition("-")
    lo = address(first)
    if not dash:
        return lo, lo
    if last.strip():
        return lo, address(last)
    if up.subnet is None or lo not in up.subnet:
        raise ValueError(f"{lo}-: an open range needs to start in the uplink's subnet")
    above = [o for o, _ in up.ovn_ranges if o > lo]
    return lo, (min(above) - 1 if above else up.subnet.broadcast_address - 1)


def check_pool(up: Uplink, lo: IPv4, hi: IPv4, others: Iterable[tuple[IPv4, IPv4]] = ()) -> None:
    """Refuse a pool LXD would refuse addresses from, or that nothing would route to."""
    if hi < lo:
        raise ValueError(f"{hi} is before {lo}")
    if int(hi) - int(lo) >= MAX_SIZE:
        raise ValueError(f"a pool has at most {MAX_SIZE} addresses")
    if not any(lo in r and hi in r for r in up.routes):
        raise ValueError(
            f"{lo}-{hi} isn't inside one of the uplink's routes (ipv4.routes: "
            f"{', '.join(map(str, up.routes)) or 'none'}): LXD would refuse it"
        )
    for olo, ohi in up.ovn_ranges:
        if lo <= ohi and olo <= hi:
            raise ValueError(f"{lo}-{hi} overlaps the OVN routers' range {olo}-{ohi}")
    for olo, ohi in others:
        if lo <= ohi and olo <= hi:
            raise ValueError(f"{lo}-{hi} overlaps the pool {olo}-{ohi}")
    sub = up.subnet
    if sub is not None and (lo in sub) != (hi in sub):
        raise ValueError(f"{lo}-{hi} is partly inside the uplink's subnet {sub}")
    if sub is not None and lo in sub:
        if lo <= sub.network_address or hi >= sub.broadcast_address:
            raise ValueError(f"{lo}-{hi} includes {sub}'s network or broadcast address")
        if up.gateway is not None and lo <= up.gateway <= hi:
            raise ValueError(f"{lo}-{hi} includes the gateway {up.gateway}")
    elif not up.bgp:
        raise ValueError(
            f"{lo}-{hi} is outside the uplink's subnet and the uplink has no BGP peers "
            "(bgp.peers.*): nothing would route it"
        )


def pick(lo: IPv4, hi: IPv4, used: Iterable[ipaddress.IPv4Network]) -> str | None:
    """The first address from ``lo`` to ``hi`` in none of the ``used`` networks (LXD
    refuses a listen address inside any network or route it holds, not only equal to
    one, D102 review)."""
    a = int(lo)
    for start, end in sorted((int(n.network_address), int(n.broadcast_address)) for n in used):
        if start > a:
            break
        a = max(a, end + 1)
    return str(IPv4(a)) if a <= int(hi) else None


# --- network pools (K4c) ------------------------------------------------------------------


@dataclass(frozen=True)
class Network:
    """An OVN network's own IPv4 subnet, for load balancers on its internal addresses
    (LXD's ``ovn_internal_load_balancer``). On a routed network (no NAT) its subnet is
    advertised or routed to it, so they're reachable from outside without an uplink
    address; on a NAT'd one only from inside the network."""

    name: str
    project: str  # the project it lives in
    router: IPv4 | None  # its own address (ipv4.address), the instances' gateway
    subnet: ipaddress.IPv4Network | None
    dhcp: bool
    dhcp_ranges: list[tuple[IPv4, IPv4]]
    nat: bool

    @classmethod
    def of(cls, name: str, project: str, config: dict[str, str]) -> Network:
        router = subnet = None
        raw = config.get("ipv4.address", "")
        if raw and raw not in ("none", "auto"):
            iface = ipaddress.IPv4Interface(raw)
            router, subnet = iface.ip, iface.network
        return cls(
            name,
            project,
            router,
            subnet,
            config.get("ipv4.dhcp", "true") != "false",
            parse_ranges(config.get("ipv4.dhcp.ranges", "")),
            config.get("ipv4.nat", "false") == "true",
        )


def suggest(net: Network) -> str | None:
    """The first address after the network's own that DHCP doesn't hand out: where a
    pool could start (shown as an example, review)."""
    if net.subnet is None or net.router is None:
        return None
    if not net.dhcp_ranges:
        return None
    taken = []
    for lo, hi in net.dhcp_ranges:
        taken += list(ipaddress.summarize_address_range(lo, hi))
    return pick(net.router + 1, net.subnet.broadcast_address - 1, taken)


def parse_network_pool(net: Network, text: str) -> tuple[IPv4, IPv4]:
    """As ``parse_pool``; an open range ``first-`` ends before the next DHCP range or the
    subnet's end."""
    text = text.strip()
    first, dash, last = text.partition("-")
    if "/" in text or not dash or last.strip():
        return parse_pool(Uplink(net.name, None, None, [], [], False), text)
    lo = address(first)
    if net.subnet is None or lo not in net.subnet:
        raise ValueError(f"{lo}-: an open range needs to start in the network's subnet")
    above = [o for o, _ in net.dhcp_ranges if o > lo]
    return lo, (min(above) - 1 if above else net.subnet.broadcast_address - 1)


def check_network_pool(
    net: Network, lo: IPv4, hi: IPv4, others: Iterable[tuple[IPv4, IPv4]] = ()
) -> None:
    """Refuse a pool outside the network's subnet, on its router's address, or where its
    DHCP hands out addresses (an instance could be given one of the pool's)."""
    if hi < lo:
        raise ValueError(f"{hi} is before {lo}")
    sub = net.subnet
    if sub is None:
        raise ValueError(f"{net.name} has no IPv4 subnet (ipv4.address)")
    if lo not in sub or hi not in sub:
        raise ValueError(f"{lo}-{hi} isn't inside {net.name}'s subnet {sub}")
    if lo <= sub.network_address or hi >= sub.broadcast_address:
        raise ValueError(f"{lo}-{hi} includes {sub}'s network or broadcast address")
    if net.router is not None and lo <= net.router <= hi:
        raise ValueError(f"{lo}-{hi} includes the network's own address {net.router}")
    # OVN gives instances addresses from the whole subnet bar what's outside
    # ipv4.dhcp.ranges, even with DHCP off: the ranges are needed either way (review)
    if not net.dhcp_ranges:
        raise ValueError(
            f"{net.name} hands out its whole subnet to instances: give it ipv4.dhcp.ranges "
            "that leave room for the pool"
        )
    for dlo, dhi in net.dhcp_ranges:
        if lo <= dhi and dlo <= hi:
            raise ValueError(f"{lo}-{hi} overlaps the network's DHCP range {dlo}-{dhi}")
    for olo, ohi in others:
        if lo <= ohi and olo <= hi:
            raise ValueError(f"{lo}-{hi} overlaps the pool {olo}-{ohi}")
