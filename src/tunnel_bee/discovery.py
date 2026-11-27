"""Discover listening TCP ports on a remote Linux host.

Primary source is ``ss -Hltnp`` (iproute2). When ``ss`` is missing or too old,
we fall back to reading ``/proc/net/tcp`` and ``/proc/net/tcp6`` directly,
which works on any Linux box but gives no process names.
"""

from __future__ import annotations

import re
import socket
from dataclasses import dataclass, field

# Wrapped in ``sh -c`` so it also works when the remote login shell is fish, etc.
DISCOVERY_COMMAND = (
    "sh -c 'ss -Hltnp 2>/dev/null && echo __TB_SS_OK__ || "
    "{ echo __TB_PROC4__; cat /proc/net/tcp 2>/dev/null; "
    "echo __TB_PROC6__; cat /proc/net/tcp6 2>/dev/null; }'"
)

IPV4_ANY = {"0.0.0.0", "*", ""}
IPV6_ANY = {"::"}

_PROC_NAME_RE = re.compile(r'\("([^"]+)"')
_TCP_LISTEN = "0A"


@dataclass
class RemotePort:
    """A TCP port listening on the remote host (possibly on several addresses)."""

    port: int
    addresses: set[str] = field(default_factory=set)
    processes: set[str] = field(default_factory=set)

    @property
    def target(self) -> str:
        """Address to connect to *from the server* to reach this service."""
        return remote_target(self.addresses)

    @property
    def addresses_display(self) -> str:
        return ", ".join(sorted(self.addresses, key=_addr_sort_key)) or "?"

    @property
    def processes_display(self) -> str:
        return ", ".join(sorted(self.processes))


def _addr_sort_key(addr: str) -> tuple[int, str]:
    return (1 if ":" in addr else 0, addr)


def _normalize_addr(addr: str) -> str:
    addr = addr.strip("[]")
    addr = addr.split("%", 1)[0]  # 127.0.0.53%lo -> 127.0.0.53
    if addr.startswith("::ffff:") and "." in addr:  # v4-mapped
        addr = addr[len("::ffff:"):]
    return addr


def remote_target(addresses: set[str]) -> str:
    """Pick the best address to reach a service given the addresses it binds."""
    norm = {_normalize_addr(a) for a in addresses}
    if norm & IPV4_ANY or "127.0.0.1" in norm:
        return "127.0.0.1"
    if norm & IPV6_ANY or "::1" in norm:
        return "::1"
    loopbacks = sorted(a for a in norm if a.startswith("127."))
    if loopbacks:
        return loopbacks[0]
    return sorted(norm, key=_addr_sort_key)[0] if norm else "127.0.0.1"


def parse_ss(text: str) -> dict[int, RemotePort]:
    """Parse ``ss -Hltn[p]`` output."""
    ports: dict[int, RemotePort] = {}
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 5 or fields[0] != "LISTEN":
            continue
        addr, sep, port_s = fields[3].rpartition(":")
        if not sep or not port_s.isdigit():
            continue
        port = int(port_s)
        entry = ports.setdefault(port, RemotePort(port))
        entry.addresses.add(_normalize_addr(addr) or "*")
        entry.processes.update(_PROC_NAME_RE.findall(line))
    return ports


def _hex_to_ipv4(h: str) -> str:
    return socket.inet_ntoa(bytes.fromhex(h)[::-1])


def _hex_to_ipv6(h: str) -> str:
    raw = bytes.fromhex(h)
    raw = b"".join(raw[i:i + 4][::-1] for i in range(0, 16, 4))
    return socket.inet_ntop(socket.AF_INET6, raw)


def parse_proc_net_tcp(text: str, ipv6: bool, into: dict[int, RemotePort] | None = None) -> dict[int, RemotePort]:
    """Parse ``/proc/net/tcp`` or ``/proc/net/tcp6``, keeping LISTEN sockets."""
    ports = into if into is not None else {}
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 4 or fields[3] != _TCP_LISTEN or ":" not in fields[1]:
            continue
        addr_hex, port_hex = fields[1].split(":")
        try:
            addr = _hex_to_ipv6(addr_hex) if ipv6 else _hex_to_ipv4(addr_hex)
            port = int(port_hex, 16)
        except (ValueError, OSError):
            continue
        ports.setdefault(port, RemotePort(port)).addresses.add(_normalize_addr(addr))
    return ports


def parse_discovery_output(text: str) -> dict[int, RemotePort]:
    """Parse the combined output of :data:`DISCOVERY_COMMAND`."""
    if "__TB_SS_OK__" in text:
        return parse_ss(text.split("__TB_SS_OK__", 1)[0])
    ports: dict[int, RemotePort] = {}
    if "__TB_PROC4__" in text:
        rest = text.split("__TB_PROC4__", 1)[1]
        v4, _, v6 = rest.partition("__TB_PROC6__")
        parse_proc_net_tcp(v4, ipv6=False, into=ports)
        parse_proc_net_tcp(v6, ipv6=True, into=ports)
    return ports
