"""Test a cluster's DNS-01 key against its DNS server, from the app (D102, K4b-4): the
zone the server answers for, then one signed update adding and removing a TXT record,
as cert-manager would. A typo in the key's name, a wrong secret or algorithm, or a
missing grant shows in seconds, before Let's Encrypt is involved. It doesn't see what's
between the cluster and the server (a resolver that intercepts DNS, a firewall): the
certificates' reasons show those.
"""

from __future__ import annotations

import asyncio
import secrets
from typing import Any

import dns.asyncquery
import dns.exception
import dns.message
import dns.name
import dns.rcode
import dns.rdatatype
import dns.tsig
import dns.tsigkeyring
import dns.update

from mcui.experimental.k3s import certs

TIMEOUT = 5.0
ALGORITHMS = {
    "hmac-sha256": dns.tsig.HMAC_SHA256,
    "hmac-sha512": dns.tsig.HMAC_SHA512,
    "hmac-sha1": dns.tsig.HMAC_SHA1,
}


def _host_port(server: str) -> tuple[str, int]:
    """``host:port`` or ``[v6]:port`` (as the app stores it)."""
    if server.startswith("["):
        host, _, port = server[1:].partition("]:")
        return host, int(port or 53)
    host, _, port = server.rpartition(":")
    return host, int(port or 53)


async def _address(host: str) -> str:
    """dnspython takes addresses only: a name resolved first (review)."""
    import ipaddress
    import socket

    try:
        ipaddress.ip_address(host)
        return host
    except ValueError:
        pass
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, 53, type=socket.SOCK_DGRAM)
    except OSError as e:
        raise ValueError(f"{host} can't be resolved here: give its address") from e
    return str(infos[0][4][0])


async def _zone_of(fqdn: dns.name.Name, where: str, port: int) -> str:
    """The zone the server says ``fqdn`` is in (the SOA it answers with), as cert-manager
    works it out; '' if it says none."""
    q = dns.message.make_query(fqdn, dns.rdatatype.SOA)
    r = await dns.asyncquery.udp(q, where, timeout=TIMEOUT, port=port)
    for section in (r.answer, r.authority):
        for rrset in section:
            if rrset.rdtype == dns.rdatatype.SOA:
                return rrset.name.to_text(omit_final_dot=True)
    return ""


async def test_key(server: str, zone: str, key: str, alg: str, secret: str) -> dict[str, Any]:
    """{ok, zone, step, says, hint}: where it got to, and why not."""
    out: dict[str, Any] = {"ok": False, "zone": "", "step": "", "says": "", "hint": ""}
    host, port = _host_port(server)
    probe = dns.name.from_text(f"_acme-challenge.mcui-test-{secrets.token_hex(3)}.{zone}")
    try:
        out["step"] = f"looking up {host}"
        host = await _address(host)
        out["step"] = "asking the server which zone the name is in"
        found = await _zone_of(probe, host, port)
        out["zone"] = found
        if not found:
            out["says"] = "the server answered with no zone for it"
            out["hint"] = (
                f"the server doesn't serve {zone}: is the zone loaded there, and is this "
                "its address (not a resolver in between)?"
            )
            return out
        ring = dns.tsigkeyring.from_text({key.rstrip(".") + ".": secret})
        keyname = next(iter(ring))
        for action in ("adding", "removing"):
            out["step"] = f"{action} a test TXT record, {probe.to_text(omit_final_dot=True)}"
            u = dns.update.UpdateMessage(
                found, keyring=ring, keyname=keyname, keyalgorithm=ALGORITHMS[alg]
            )
            if action == "adding":
                u.add(probe, 60, "TXT", '"microcloud-ui key test"')
            else:
                u.delete(probe, "TXT")
            r = await dns.asyncquery.tcp(u, host, timeout=TIMEOUT, port=port)
            if r.rcode() != dns.rcode.NOERROR:
                out["says"] = dns.rcode.to_text(r.rcode())
                out["hint"] = certs.hint(out["says"])
                if action == "removing":  # added but not removed: said, by name (review)
                    out["hint"] = f"the test record {probe} may be left in the zone"
                return out
    except dns.tsig.PeerError as e:  # BADKEY, BADSIG, BADTIME from the server
        out["says"] = f"{type(e).__name__}: {e}"
        out["hint"] = certs.hint("BADKEY")
        return out
    except (dns.exception.Timeout, OSError) as e:
        out["says"] = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
        out["hint"] = certs.hint("i/o timeout")
        return out
    except (dns.exception.DNSException, ValueError) as e:
        if "requires a TSIG" in str(e):
            # bind answers unsigned when it doesn't accept the key: an unknown name, or a
            # different secret or algorithm (found live)
            out["says"] = "the server didn't accept the key (it answered unsigned)"
            out["hint"] = certs.hint("BADKEY")
            return out
        out["says"] = f"{type(e).__name__}: {e}"
        return out
    out.update(ok=True, step="done", says=f"the key may write TXT records in {found}")
    return out
