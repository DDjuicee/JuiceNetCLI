"""Conservative reads of the public IPv4 routing table. No claim about actual forwarding."""
import re
from collections.abc import Sequence
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network

from .errors import Error, clean
from .model import Vendor
from .parser import interface_key


@dataclass(frozen=True)
class Route:
    network: IPv4Network
    protocol: str
    preference: int | None
    metric: int | None
    flags: str
    hop: str
    port: str
    raw: str


def _invalid() -> Error:
    return Error("E4002", "IPv4 routing table · incomplete, ambiguous or unsupported")


def _integer(token: str, limit: int) -> int:
    if not re.fullmatch(r"[0-9]{1,10}", token) or int(token) > limit:
        raise _invalid()
    return int(token)


def _port(name: str) -> str:
    if not interface_key(name):
        raise _invalid()
    return name


def _prefix(value: str) -> IPv4Network:
    if not re.fullmatch(r"[0-9.]+/[0-9]{1,2}", value):
        raise _invalid()
    return IPv4Network(value)


_VRP_CODES = {"Direct", "Static", "OSPF", "O_ASE", "O_NSSA", "RIP", "EBGP", "IBGP", "ISIS-L1", "ISIS-L2"}
_VRP_COUNTS = re.compile(r"Destinations\s*:\s*([0-9]{1,9})\s+Routes\s*:\s*([0-9]{1,9})")
_VRP_HEADER = "Destination/Mask Proto Pre Cost Flags NextHop Interface"


def _vrp(lines: list[str]) -> list[Route]:
    public = False
    totals = None
    ready = False
    routes: list[Route] = []
    for raw in lines:
        fields = raw.split()
        line = " ".join(fields)
        if not ready:
            if line in ("Routing Tables: Public", "Routing Table: Public") and not public:
                public = True
            elif public and not totals and (match := _VRP_COUNTS.fullmatch(line)):
                totals = int(match[1]), int(match[2])
            elif totals and line == _VRP_HEADER:
                ready = True
            elif not re.fullmatch(r"-+", line) and not (not public and line.startswith("Route Flags:")):
                raise _invalid()
            continue
        if len(fields) == 7:
            prefix = _prefix(fields.pop(0))
        elif len(fields) == 6 and routes and raw[0].isspace():
            prefix = routes[-1].network
        else:
            raise _invalid()
        code, pre, cost, flags, hop, port = fields
        if code not in _VRP_CODES or flags not in {"D", "RD", "DB", "RDB"}:
            raise _invalid()
        routes.append(Route(prefix, code, _integer(pre, 255), _integer(cost, 4294967295), flags,
                            str(IPv4Address(hop)), _port(port), raw))
    if not ready or totals != (len({r.network for r in routes}), len(routes)):
        raise _invalid()
    return routes


_GATEWAY = re.compile(r"Gateway of last resort is (?:not set|([0-9.]+) to network ([0-9.]+))")
_GROUP = re.compile(r"([0-9.]+/[0-9]+) is (variably )?subnetted, ([0-9]+) subnets?(?:, ([0-9]+) masks?)?")
_IOS = re.compile(r"([CLSRBOD])(\*?)(?: *(IA|E1|E2|N1|N2|EX))? +([0-9.]+(?:/[0-9]+)?)(?: +(.+))?")
_VIA = re.compile(r"\[([0-9]+)/([0-9]+)] via ([0-9.]+)(?:, (.+))?")
_TIME = re.compile(r"(?:[0-9]{1,3}:[0-5][0-9]:[0-5][0-9]|(?:[0-9]{1,4}[ywdhms]){1,3})")


def _ios_path(prefix: IPv4Network, code: str, flags: str, body: str, raw: str) -> Route:
    if body.startswith("is directly connected, ") and code in {"C", "L", "S"}:
        if code == "L" and prefix.prefixlen != 32:
            raise _invalid()
        port = _port(body.removeprefix("is directly connected, "))
        return Route(prefix, code, None, None, flags, "?", port, raw)
    if code in {"C", "L"} or not (via := _VIA.fullmatch(body)):
        raise _invalid()
    distance, metric, hop, suffix = via.groups()
    port = "?"
    if suffix:
        parts = suffix.split(", ")
        if _TIME.fullmatch(parts[0]):
            parts.pop(0)
        if len(parts) > 1:
            raise _invalid()
        if parts:
            port = _port(parts[0])
    return Route(prefix, code, _integer(distance, 255), _integer(metric, 4294967295), flags,
                 str(IPv4Address(hop)), port, raw)


@dataclass
class _Group:
    parent: IPv4Network
    remaining: int
    length: int | None
    masks: int
    seen: set[IPv4Network]

    def accept(self, prefix: IPv4Network) -> None:
        if not prefix.subnet_of(self.parent) or prefix in self.seen:
            raise _invalid()
        if self.length is not None and prefix.prefixlen != self.length:
            raise _invalid()
        self.seen.add(prefix)
        self.remaining -= 1
        if not self.remaining and len({n.prefixlen for n in self.seen}) != self.masks:
            raise _invalid()


def _fixed_parent(subnet: IPv4Network) -> IPv4Network:
    # IOS fixed-length groups print the common length, not the containing major network's mask.
    first = subnet.network_address.packed[0]
    length = 8 if first < 128 else 16 if first < 192 else 24
    if first >= 224 or length > subnet.prefixlen:
        raise _invalid()
    return subnet.supernet(new_prefix=length)


def _ios(lines: list[str]) -> list[Route]:
    started = False
    has_gateway = False
    routes: list[Route] = []
    group = None
    iterator = iter(lines)
    for raw in iterator:
        line = " ".join(raw.split())
        if not started:
            if header := _GATEWAY.fullmatch(line):
                if header[1]:
                    IPv4Address(header[1])
                    if IPv4Address(header[2]) != IPv4Address("0.0.0.0"):
                        raise _invalid()
                    has_gateway = True
                started = True
            elif not (line.startswith("Codes:") or (raw[0].isspace() and " - " in line and "/" not in line)):
                raise _invalid()
            continue
        if match := _GROUP.fullmatch(line):
            remaining = _integer(match[3], 999999999)
            if group or bool(match[2]) != bool(match[4]) or not remaining:
                raise _invalid()
            subnet = _prefix(match[1])
            parent = subnet if match[2] else _fixed_parent(subnet)
            group = _Group(parent, remaining, None if match[2] else subnet.prefixlen,
                           _integer(match[4] or "1", 33), set())
            continue
        if raw[0].isspace() and line.startswith("[") and routes:
            prior = routes[-1]
            routes.append(_ios_path(prior.network, prior.protocol, prior.flags, line, raw))
            continue
        if not (entry := _IOS.fullmatch(line)):
            raise _invalid()
        code, star, qualifier, network, body = entry.groups()
        if qualifier:
            if not ((code == "D" and qualifier == "EX") or (code == "O" and qualifier != "EX")):
                raise _invalid()
            code += " " + qualifier
        if "/" not in network:
            if not group or group.length is None:
                raise _invalid()
            network += f"/{group.length}"
        prefix = _prefix(network)
        if group:
            group.accept(prefix)
            if group.remaining == 0:
                group = None
        if not body:
            wrapped = next(iterator, "")
            if not wrapped or not wrapped[0].isspace() or not wrapped.lstrip().startswith("["):
                raise _invalid()
            raw += "\n" + wrapped
            body = " ".join(wrapped.split())
        routes.append(_ios_path(prefix, code, star or "-", body, raw))
    if group or not started or has_gateway != any(r.network.prefixlen == 0 for r in routes):
        raise _invalid()
    return routes


def read_routes(text: str, vendor: Vendor) -> list[Route]:
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    if any(not line.isascii() or len(line) > 1024 or clean(line) != line for line in lines):
        raise _invalid()
    try:
        routes = _ios(lines) if vendor == "cisco" else _vrp(lines)
    except ValueError:
        raise _invalid() from None
    by_path = {(r.network, r.hop, interface_key(r.port)) for r in routes}
    if not routes or len(routes) != len(by_path):
        raise _invalid()
    return routes


def lookup(routes: Sequence[Route], destination: str) -> list[Route]:
    try:
        address = IPv4Address(destination)
    except ValueError:
        raise Error("E1003", "IPv4") from None
    matching = [r for r in routes if address in r.network]
    if not matching:
        raise Error("E4002", "IPv4 · no matching prefix in observed rows")
    length = max(r.network.prefixlen for r in matching)
    return [r for r in matching if r.network.prefixlen == length]


def configured_routes(routes: set[tuple[str, str]]) -> list[Route]:
    return [Route(IPv4Network(net), "Static", None, None, "-", hop, "?", f"S  {net} via {hop}")
            for net, hop in sorted(routes)]
