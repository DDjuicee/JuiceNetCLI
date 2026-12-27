"""Normalized IP brief output and explicitly synthetic device views."""
import re
from dataclasses import dataclass
from ipaddress import IPv4Interface

from .drivers import Driver
from .errors import clean
from .model import Profile, State, Vendor, vlan_text


@dataclass(frozen=True)
class Row:
    name: str
    address: str
    physical: str
    protocol: str


_PORT = re.compile(r"[0-9]{0,3}[a-zA-Z][\w./:-]*\d")
_ADDRESS_FIELD = re.compile(r"unassigned|(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?:/\S+)?", re.IGNORECASE)
_STATUS = re.compile(r"\*?(?:up|down)(?:\([a-z]+\))*", re.IGNORECASE)


def _brief_row(cols: list[str], vendor: Vendor) -> Row | None:
    if len(cols) < 4:
        return None
    name, address = cols[:2]
    if address.casefold() != "unassigned":
        try:
            IPv4Interface(address)
        except ValueError:
            return None
    if vendor == "cisco":
        # Interface IP-Address OK? Method Status Protocol
        if len(cols) < 6 or cols[2].casefold() not in ("yes", "no"):
            return None
        physical, protocol = " ".join(cols[4:-1]), cols[-1]
        if physical.casefold() != "administratively down" and not _STATUS.fullmatch(physical):
            return None
    else:
        # VRP may append a VPN column. Never infer missing status fields from its value.
        physical, protocol = cols[2:4]
        if not _STATUS.fullmatch(physical):
            return None
    if not _STATUS.fullmatch(protocol):
        return None
    return Row(name, address, physical, protocol)


def inspect_inventory(raw: str, vendor: Vendor) -> tuple[list[Row], list[int]]:
    """Return recognized rows and one-based line numbers of unreliable data."""
    rows: list[Row] = []
    seen = set()
    rejected = []
    for number, line in enumerate(raw.splitlines(), 1):
        if "[redacted]" in line:
            rejected.append(number)
            continue
        cols = line.split()
        if not cols:
            continue
        if not _PORT.fullmatch(cols[0]):
            # A data row with an unfamiliar interface name must not disappear as a header.
            if len(cols) >= 2 and _ADDRESS_FIELD.fullmatch(cols[1]):
                rejected.append(number)
            continue
        row = _brief_row(cols, vendor)
        if row is None or row.name.casefold() in seen:
            rejected.append(number)
            continue
        seen.add(row.name.casefold())
        rows.append(row)
    return rows, rejected


def parse_inventory(raw: str, vendor: Vendor) -> tuple[list[Row], int]:
    rows, rejected = inspect_inventory(raw, vendor)
    return rows, len(rejected)


def parse_brief(raw: str, vendor: Vendor) -> list[Row]:
    return parse_inventory(raw, vendor)[0]


def brief(rows: list[Row], syntax: Vendor) -> str:
    c = syntax == "cisco"
    header = f"{'Interface':<28} {'IP-Address' if c else 'IP Address/Mask':<22} {'Status' if c else 'Physical':<22} Protocol"
    lines = [header]
    for row in rows:
        address = row.address
        if c:
            address = address.split("/")[0]
        elif "/" not in address and address.lower() != "unassigned":
            address += "/?"
        lines.append(f"{row.name:<28} {address:<22} {row.physical:<22} {row.protocol}")
    return "\n".join(lines)


def configuration(state: State, driver: Driver) -> str:
    lines = [driver.hostname(state.hostname)]
    for vid, name in sorted(state.vlans.items()):
        lines.append(f"vlan {vid}")
        if name:
            lines.append(" " + driver.name(name))
    for name, p in state.ports.items():
        lines.append("interface " + name)
        for prop in ("description", "mode", "address"):
            if value := getattr(p, prop):
                lines.append(" " + driver.port(prop, value))
        if not p.enabled:
            lines.append(" shutdown")
        if p.mode == "access":
            lines.append(" " + driver.port("access_vlan", p.access_vlan))
        if p.mode == "trunk":
            lines.append(" " + driver.port("native", p.native))
            ids = vlan_text(p.allowed, driver.vendor)
            if driver.cisco:
                lines.append(" switchport trunk allowed vlan " + (ids or "none"))
            else:
                if 1 not in p.allowed:
                    lines.append(" undo port trunk allow-pass vlan 1")
                if ids:
                    lines.append(" port trunk allow-pass vlan " + ids)
    lines.extend(driver.route(net, hop, True) for net, hop in sorted(state.routes))
    return clean("\n".join(lines))


def simulated(key: str, state: State, profile: Profile, syntax: Vendor) -> str:
    if key == "version":
        return f"SIM · {state.hostname} · {profile.vendor} · {profile.model} · {profile.os_version}"
    if key == "config":
        return configuration(state, Driver(profile.vendor))
    if key == "vlans":
        lines = ["VLAN  Name                 Access / Trunk"]
        for vid, name in sorted(state.vlans.items()):
            ports = [k + ("(T)" if p.mode == "trunk" else "") for k, p in state.ports.items()
                     if (p.mode == "access" and p.access_vlan == vid) or (p.mode == "trunk" and vid in p.allowed)]
            lines.append(f"{vid:<5} {name or '-':<20} {', '.join(ports)}")
        return "\n".join(lines)
    if key == "brief":
        return brief([Row(k, p.address or "unassigned", "up" if p.enabled else "admin down",
                          "unknown") for k, p in state.ports.items()], syntax)
    if key == "ports":
        lines = []
        for k, p in state.ports.items():
            detail = {"access": f"VLAN {p.access_vlan}",
                      "trunk": f"PVID {p.native} allowed {vlan_text(p.allowed) or '∅'}", "": p.address}[p.mode]
            lines.append(f"{k}  L{p.layer}  {'enabled' if p.enabled else 'shutdown'}  "
                         f"{p.mode} {detail}  {p.description}" + (" [management]" if p.management else ""))
        return "\n".join(lines)
    if key == "routes":
        return "\n".join(["Static IPv4 (configured)"] + [f"S  {net} via {hop}" for net, hop in sorted(state.routes)])
    raise KeyError(key)
