"""Vendor-neutral values and typed boundaries between translation stages."""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from enum import StrEnum
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
from typing import Literal

Vendor = Literal["cisco", "huawei"]
View = Literal["user", "priv", "global", "interface", "vlan"]
Value = str | int | bool | frozenset[int] | None
ALL = frozenset(range(1, 4095))
SYNTAX = {"cisco": "Cisco IOS", "huawei": "Huawei VRP"}


_ZERO_BLOCK = IPv4Network("0.0.0.0/8")


def unicast_endpoint(address: IPv4Address) -> bool:
    """Simulator host policy, never a restriction on route destination prefixes."""
    return not (address in _ZERO_BLOCK or address.is_multicast or address.is_loopback
                or int(address) == 2**32 - 1)


class Support(StrEnum):
    YES = "SUPPORTED"
    NO = "UNSUPPORTED"
    MAYBE = "CONDITIONAL"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class Context:
    syntax: Vendor
    view: View = "user"
    target: str = ""

    def prompt(self, name: str) -> str:
        if self.syntax == "cisco":
            suffix = {"user": ">", "priv": "#", "global": "(config)#",
                      "interface": "(config-if)#", "vlan": "(config-vlan)#"}
            return name + suffix[self.view]
        if self.view == "user":
            return f"<{name}>"
        suffix = {"global": "", "interface": "-" + self.target, "vlan": "-vlan" + self.target}
        return f"[{name}{suffix[self.view]}]"


@dataclass(frozen=True)
class Intent:
    action: Literal["enter", "leave", "query", "create", "delete", "set", "add", "remove", "replace"]
    resource: str
    prop: str = ""
    value: Value = None
    target: str = ""
    source: str = ""
    span: tuple[int, int] = (0, 0)
    preconditions: tuple[str, ...] = ()
    extensions: tuple[tuple[str, str], ...] = ()


@dataclass
class Port:
    layer: int
    mode: str = ""
    description: str = ""
    enabled: bool = True
    address: str = ""
    access_vlan: int = 1
    native: int = 1
    allowed: frozenset[int] = frozenset({1})
    management: bool = False


@dataclass
class State:
    hostname: str
    ports: dict[str, Port] = field(default_factory=dict)
    vlans: dict[int, str] = field(default_factory=dict)
    routes: set[tuple[str, str]] = field(default_factory=set)

    def clone(self) -> State:
        """Copy all mutable state. Port memberships are immutable and can be shared."""
        ports = {name: replace(port, allowed=frozenset(port.allowed)) for name, port in self.ports.items()}
        return replace(self, ports=ports, vlans=self.vlans.copy(), routes=self.routes.copy())


@dataclass
class Profile:
    vendor: Vendor
    model: str
    os_version: str
    features: dict[str, Support]
    aliases: dict[str, str]
    writable: bool = False
    mechanism: str = "unknown"
    vlan_ids: frozenset[int] = ALL
    evidence: str = "unknown"
    vrp_software_version: str | None = None

    def support(self, key: str) -> Support:
        return self.features.get(key, Support.UNKNOWN)

    def resolve(self, name: str, state: State) -> str | None:
        key = name.replace(" ", "").casefold()
        names = {n.casefold(): n for n in state.ports}
        actual = names.get(key, self.aliases.get(key))
        return actual if actual in state.ports else None


@dataclass(frozen=True)
class InverseCheck:
    """Required evidence between two native commands of the same undo step."""
    state: State
    view: str
    feature: str


@dataclass(frozen=True)
class Step:
    command: str
    inverse: tuple[str, ...]
    expected: State
    inverse_checks: tuple[InverseCheck, ...] = ()


@dataclass
class Plan:
    intent: Intent
    before: State
    steps: list[Step] = field(default_factory=list)
    level: str = "L1"
    risk: str = "low"
    scope: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def after(self) -> State:
        return self.steps[-1].expected if self.steps else self.before


def vlan_runs(values: frozenset[int] | set[int], vendor: Vendor) -> Iterator[tuple[range, str]]:
    """Yield sorted runs together with their exact native representation."""
    items = sorted(values)
    i = 0
    sep = " to " if vendor == "huawei" else "-"
    joiner = " " if vendor == "huawei" else ","
    while i < len(items):
        start = end = items[i]
        i += 1
        while i < len(items) and items[i] == end + 1:
            end = items[i]
            i += 1
        between = joiner if end == start + 1 else sep
        yield range(start, end + 1), str(start) if start == end else f"{start}{between}{end}"


def vlan_text(values: frozenset[int] | set[int], vendor: Vendor = "cisco") -> str:
    """Compress long consecutive runs without changing membership."""
    return (" " if vendor == "huawei" else ",").join(text for _, text in vlan_runs(values, vendor))


def address_text(value: str) -> str:
    ip = IPv4Interface(value)
    return f"{ip.ip} {ip.netmask}"
