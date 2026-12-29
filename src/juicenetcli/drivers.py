"""Native configuration writers. Never interpolate arbitrary user commands."""
from collections.abc import Iterator
from dataclasses import dataclass
from ipaddress import IPv4Network

from .model import Vendor, address_text, vlan_runs, vlan_text
from .parser import QUERIES


@dataclass(frozen=True)
class Driver:
    vendor: Vendor

    @property
    def cisco(self) -> bool:
        return self.vendor == "cisco"

    @property
    def undo(self) -> str:
        return "no " if self.cisco else "undo "

    def query(self, key: str) -> str:
        return QUERIES[self.vendor][key]

    def wrap(self, scope: str, commands: list[str]) -> list[str]:
        if not commands:
            return []
        return [("configure terminal" if self.cisco else "system-view"),
                *([scope] if scope else []), *commands, ("end" if self.cisco else "return")]

    def hostname(self, name: str) -> str:
        return ("hostname " if self.cisco else "sysname ") + name

    def vlan(self, vid: int, create: bool) -> str:
        return ("" if create else self.undo) + f"vlan {vid}"

    def name(self, text: str) -> str:
        return "name " + text if text else self.undo + "name"

    def port(self, prop: str, val: str | int | bool) -> str:
        if prop == "description":
            return f"description {val}" if val else self.undo + "description"
        if prop == "enabled":
            return (self.undo if val else "") + "shutdown"
        if prop == "address":
            return "ip address " + address_text(str(val)) if val else self.undo + "ip address"
        prefix = {
            "mode": ("switchport mode ", "port link-type "),
            "access_vlan": ("switchport access vlan ", "port default vlan "),
            "native": ("switchport trunk native vlan ", "port trunk pvid vlan "),
        }[prop]
        return prefix[0 if self.cisco else 1] + str(val)

    def allowed(self, add: bool, ids: frozenset[int]) -> str:
        if self.cisco:
            cmd = "switchport trunk allowed vlan " + ("add " if add else "remove ")
        else:
            cmd = ("" if add else "undo ") + "port trunk allow-pass vlan "
        return cmd + vlan_text(ids, self.vendor)

    def allowed_batches(self, ids: frozenset[int]) -> Iterator[frozenset[int]]:
        """Keep both directions within the simulator's 240-character line limit."""
        overhead = max(len(self.allowed(add, frozenset())) for add in (True, False))
        batch: set[int] = set()
        used = overhead
        for run, text in vlan_runs(ids, self.vendor):
            # Both native list separators occupy one character. Never split a run.
            if batch and used + 1 + len(text) > 240:
                yield frozenset(batch)
                batch.clear()
                used = overhead
            used += len(text) + int(bool(batch))
            batch.update(run)
        if batch:
            yield frozenset(batch)

    def allowed_config(self, ids: frozenset[int]) -> Iterator[str]:
        """Describe the complete allowed set starting from a fresh trunk."""
        batches = self.allowed_batches(ids)
        if self.cisco:
            first = next(batches, frozenset())
            yield "switchport trunk allowed vlan " + (vlan_text(first) or "none")
        elif 1 not in ids:
            yield self.allowed(False, frozenset({1}))
        for batch in batches:
            yield self.allowed(True, batch)

    def route(self, network: str, hop: str, add: bool) -> str:
        net = IPv4Network(network)
        prefix = "ip route" if self.cisco else "ip route-static"
        return ("" if add else self.undo) + f"{prefix} {net.network_address} {net.netmask} {hop}"
