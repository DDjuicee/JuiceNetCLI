"""Checked interface views and explicitly synthetic device output."""
import os
import re
import sys
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from ipaddress import IPv4Interface

from .capture import CaptureError
from .drivers import Driver
from .errors import Error, clean
from .model import Context, Profile, State, Vendor, vlan_text
from .parser import interface_key, parse
from .port_status import PortStatus
from .route_status import Route
from .vlan_status import Vlan


@dataclass(frozen=True)
class Row:
    name: str
    address: str
    physical: str
    protocol: str
    vpn: str | None = None


_PORT = re.compile(r"[0-9]{0,3}[a-zA-Z][\w./:-]*\d")
_BROKEN_PORT = re.compile(r"[0-9]{0,3}[a-zA-Z][\w./:-]*\d[/:.-]+")
_ADDRESS_FIELD = re.compile(r"unassigned|(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?:/\S+)?", re.IGNORECASE)
_STATUS = re.compile(r"\*?(?:up|down)(?:\([a-z]+\))*", re.IGNORECASE)
_VRP_HEADER = re.compile(r"Interface\s+IP\s+Address/Mask\s+Physical\s+Protocol(?:\s+(VPN))?", re.IGNORECASE)
_IOS_HEADER = re.compile(r"Interface\s+IP-Address\s+OK\?\s+Method\s+Status\s+Protocol", re.IGNORECASE)
_COUNT_PREFIX = re.compile(r"The\s+number\s+of\s+interfaces?\b", re.ASCII | re.IGNORECASE)
_VRP_COUNT = re.compile(
    r"The\s+number\s+of\s+interfaces?\s+that\s+(?:is|are)\s+(UP|DOWN)\s+in\s+"
    r"(Physical|Protocol)\s+is\s+([0-9]{1,9})", re.ASCII | re.IGNORECASE,
)
_VRP_LEGEND = re.compile(
    r"(?:\*down:\s*administratively down|\^down:\s*standby|!down:\s*FIB overload down|"
    r"\(l\):\s*loopback|\(s\):\s*spoofing|\(d\):\s*Dampening Suppressed|\(E\):\s*E-Trunk down)",
    re.ASCII | re.IGNORECASE,
)


@dataclass
class Inventory:
    rows: list[Row]
    rejected: list[int]
    status_counts_checked: bool = False
    count_error: CaptureError | None = None


def vrp_status_counts(rows: Sequence[Row]) -> dict[str, dict[str, int]]:
    """Group the original physical and protocol variants without changing any row."""
    return {
        field: {status: sum(getattr(row, field).lower().lstrip("*^!").startswith(status) for row in rows)
                for status in ("up", "down")}
        for field in ("physical", "protocol")
    }


def ip_statistics(rows: Sequence[Row]) -> dict:
    """Aggregate accepted device rows. Administrative shutdown is a subset of physical down."""
    counts = vrp_status_counts(rows)
    ios_shutdown = sum(row.physical.casefold() == "administratively down" for row in rows)
    counts["physical"]["down"] += ios_shutdown
    return {
        **counts,
        "admin_down": ios_shutdown + sum(row.physical.casefold().startswith("*down") for row in rows),
        "unassigned": sum(row.address.casefold() == "unassigned" for row in rows),
    }


def _count_error(counts: list[tuple[int, str]], rows: list[Row], header_seen: bool) -> CaptureError | None:
    """Compare each reported VRP counter with all rows, keeping the original status flags."""
    declared = {}
    for number, line in counts:
        match = _VRP_COUNT.fullmatch(line)
        if not match:
            return CaptureError("invalid_status_count", number)
        status, field, value = match.groups()
        key = (field.lower(), status.lower())
        if key in declared:
            return CaptureError("duplicate_status_count", number)
        declared[key] = (number, int(value))
    if len(declared) != 4:
        return CaptureError("incomplete_status_counts", counts[0][0])
    if not header_seen:
        return CaptureError("missing_header", counts[0][0])
    actual = vrp_status_counts(rows)
    for (field, status), (number, expected) in declared.items():
        if actual[field][status] != expected:
            return CaptureError("status_count_mismatch", number)
    return None


def _brief_row(cols: list[str], vendor: Vendor, vpn_column: bool | None) -> Row | None:
    if len(cols) < 4:
        return None
    name, address = cols[:2]
    if vendor == "cisco":
        # Interface IP-Address OK? Method Status Protocol
        if len(cols) < 6 or cols[2].casefold() not in ("yes", "no"):
            return None
        physical, protocol = " ".join(cols[4:-1]), cols[-1]
        vpn = None
    else:
        # Headerless excerpts may omit VPN. A declared column must be present on every row.
        if len(cols) not in (4, 5) or (vpn_column is not None and vpn_column != (len(cols) == 5)):
            return None
        physical, protocol = cols[2:4]
        vpn = cols[4] if len(cols) == 5 else None
        if vpn_column is not None and address.casefold() != "unassigned" and "/" not in address:
            return None
    row = Row(name, address, physical, protocol, vpn)
    return row if valid_row(row, vendor) else None


def valid_row(row: Row, vendor: Vendor) -> bool:
    """Validate normalized fields in both parsed and independently supplied rows."""
    return invalid_row_field(row, vendor) is None


def _physical_status(value: str, vendor: Vendor) -> bool:
    if _STATUS.fullmatch(value):
        return True
    if vendor == "huawei":
        return value.lower() in ("^down", "!down")
    return vendor == "cisco" and value.casefold() == "administratively down"


def invalid_row_field(row: Row, vendor: Vendor) -> str | None:
    """Share field rules between capture acceptance and reference diagnostics."""
    if not _PORT.fullmatch(row.name):
        return "name"
    if row.address.casefold() != "unassigned":
        try:
            IPv4Interface(row.address)
        except ValueError:
            return "address"
    if not _physical_status(row.physical, vendor):
        return "physical"
    if not _STATUS.fullmatch(row.protocol):
        return "protocol"
    if row.vpn is not None and (vendor != "huawei" or not re.fullmatch(r"\S+", row.vpn)):
        return "vpn"
    return None


def _missing_name(cols: list[str], vendor: Vendor) -> bool:
    """An address followed by status columns is data, even before the first header."""
    if len(cols) < 2 or not _ADDRESS_FIELD.fullmatch(cols[0]):
        return False
    return cols[1].casefold() in ("yes", "no") or _physical_status(cols[1], vendor)


def _looks_like_header(cols: list[str]) -> bool:
    """A clipped first column must not make an explicit column order disappear."""
    if cols[0].casefold() == "interface":
        return True
    labels = {word.casefold() for word in cols}
    return ("protocol" in labels and not labels.isdisjoint(("physical", "status"))
            and not labels.isdisjoint(("ip-address", "address/mask")))


def _check_page_layout(raw: str, vendor: Vendor, breaks: list[int]) -> None:
    """Require one table, a consistent header and at least one data line per page."""
    lines = raw.split("\n")
    pattern = _IOS_HEADER if vendor == "cisco" else _VRP_HEADER
    header = None
    start = 0
    for end in [*breaks, len(lines) + 1]:
        first = True
        has_data = False
        for index in range(start, end - 1):
            line = lines[index].strip()
            if not line:
                continue
            if header is None:
                if vendor == "huawei" and (_COUNT_PREFIX.match(line) or _VRP_LEGEND.fullmatch(line)):
                    continue
                if not pattern.fullmatch(line):
                    raise CaptureError("missing_header", index + 1)
                header = line.casefold().split()
            if _looks_like_header(line.split()):
                if not first or line.casefold().split() != header:
                    raise CaptureError("inconsistent_header", index + 1)
            else:
                has_data = True
            first = False
        if not has_data:
            # A last page can have no lines at all. Point to its first expected line.
            raise CaptureError("empty_page", end if end <= len(lines) else start + 1)
        start = end


def has_brief_header(raw: str, vendor: Vendor) -> bool:
    """Check the single-table layout before deriving any SSH aliases from a loose read."""
    try:
        _check_page_layout(raw, vendor, [])
    except CaptureError:
        return False
    return True


def inventory_key(name: str) -> tuple[str, str] | str:
    """Reject aliases within one table. Cross-table checks still use original spellings."""
    folded = name.casefold()
    return interface_key(folded) or folded


def review_inventory(raw: str, vendor: Vendor, *, page_breaks: list[int] | None = None,
                     require_header: bool = False, source_lines: list[int] | None = None) -> Inventory:
    """Check individual rows before trusting any counters for the complete table."""
    rows: list[Row] = []
    counts = []
    seen = set()
    rejected = []
    vpn_column = None
    header_seen = False
    invalid_header = False
    inferred_vpn = None
    if page_breaks is not None and not page_breaks:
        raise CaptureError("missing_page_break", 1)
    if page_breaks is not None or require_header:
        _check_page_layout(raw, vendor, page_breaks or [])
    for number, line in enumerate(raw.split("\n"), 1):
        cols = line.split()
        if not cols:
            continue
        if _looks_like_header(cols):
            pattern = _VRP_HEADER if vendor == "huawei" else _IOS_HEADER
            header = pattern.fullmatch(line.strip())
            if not header or (page_breaks is None and (header_seen or rows)):
                # A changed header could swap physical and protocol, both of which look like statuses.
                invalid_header = True
                rejected.append(number)
            else:
                header_seen = True
                if vendor == "huawei":
                    vpn_column = header.group(1) is not None
            continue
        if invalid_header or "[redacted]" in line:
            rejected.append(number)
            continue
        if vendor == "huawei" and not header_seen and not rows and _COUNT_PREFIX.match(line.strip()):
            # A fifth declaration necessarily duplicates a field or is malformed.
            if len(counts) < 5:
                counts.append((number, line.strip()))
            continue
        if not _PORT.fullmatch(cols[0]):
            # Allow introductory text before the table, never silently drop a broken continuation.
            if (header_seen or rows or _BROKEN_PORT.fullmatch(cols[0]) or _missing_name(cols, vendor)
                    or (len(cols) >= 2 and _ADDRESS_FIELD.fullmatch(cols[1]))):
                rejected.append(number)
            continue
        row = _brief_row(cols, vendor, vpn_column)
        if row is None or (identity := inventory_key(row.name)) in seen:
            rejected.append(number)
            continue
        if vendor == "huawei" and not header_seen:
            has_vpn = row.vpn is not None
            if inferred_vpn is not None and has_vpn != inferred_vpn:
                rejected.append(number)
                continue
            inferred_vpn = has_vpn
        seen.add(identity)
        rows.append(row)
        if source_lines is not None:
            source_lines.append(number)
    result = Inventory(rows, rejected)
    if counts and not rejected:
        result.count_error = _count_error(counts, rows, header_seen)
        result.status_counts_checked = result.count_error is None
    return result


def inspect_inventory(raw: str, vendor: Vendor, *,
                      page_breaks: list[int] | None = None) -> tuple[list[Row], list[int]]:
    """Return recognized rows and one-based line numbers of unreliable data."""
    result = review_inventory(raw, vendor, page_breaks=page_breaks)
    return result.rows, [result.count_error.line] if result.count_error else result.rejected


def parse_inventory(raw: str, vendor: Vendor) -> tuple[list[Row], int]:
    rows, rejected = inspect_inventory(raw, vendor)
    return rows, len(rejected)


def parse_brief(raw: str, vendor: Vendor) -> list[Row]:
    return parse_inventory(raw, vendor)[0]


def _terminal_columns() -> int | None:
    """Only use the output handle. A redirected stream keeps the stable text layout."""
    try:
        if sys.stdout.isatty():
            columns = os.get_terminal_size(sys.stdout.fileno()).columns
            return columns if columns > 0 else None
    except (AttributeError, OSError, ValueError):
        pass
    return None


def _columns(text: str) -> int:
    if text.isascii():
        return len(text)
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in text
               if not unicodedata.combining(c))


def _cells(rows: Sequence[Row], syntax: Vendor) -> list[list[str]]:
    cisco = syntax == "cisco"
    heading = ["Interface", "IP-Address" if cisco else "IP Address/Mask",
               "Status" if cisco else "Physical", "Protocol"]
    show_vpn = any(row.vpn is not None for row in rows)
    if show_vpn:
        heading.append("VPN (VRP)" if cisco else "VPN")
    result = [heading]
    for row in rows:
        address = row.address
        if cisco:
            address = address.split("/")[0]
        elif "/" not in address and address.lower() != "unassigned":
            address += "/?"
        values = [row.name, address, row.physical, row.protocol]
        if show_vpn:
            values.append(row.vpn if row.vpn is not None else "?")
        result.append(values)
    return result


def _fixed(fields: list[str]) -> str:
    """Preserve byte-for-byte spacing for scripts, raw simulations and filters."""
    widths = (28, 22, 22, 13)
    return " ".join([*(v.ljust(widths[i]) for i, v in enumerate(fields[:-1])), fields[-1]])


def brief(rows: Sequence[Row], syntax: Vendor) -> str:
    return "\n".join(_fixed(fields) for fields in _cells(rows, syntax))


def _fit(cells: list[list[str]], limit: int) -> list[str]:
    """Prefer a single row, then labeled fields. Never clip a name, address or state."""
    widths = [max(_columns(row[i]) for row in cells) for i in range(len(cells[0]))]
    for gap in (2, 1):
        if sum(widths) + gap * (len(widths) - 1) < limit:
            return [(" " * gap).join(
                v + " " * (widths[i] - _columns(v)) if i < len(widths) - 1 else v
                for i, v in enumerate(fields)) for fields in cells]
    heading, *rows = cells
    if not rows:
        return heading
    result = []
    for fields in rows:
        if result:
            result.append("")
        for label, value in zip(heading, fields, strict=True):
            line = f"{label}  {value}"
            if _columns(line) < limit:
                result.append(line)
            else:
                result.extend((label, value))
    return result


def display_brief(rows: Sequence[Row], syntax: Vendor,
                  selection: tuple[str, str] | None = None, zh: bool = True) -> str:
    """Match whole records before adapting their layout to the current console."""
    return _display_table(_cells(rows, syntax), selection, zh)


def display_overview(records: Sequence[PortStatus], syntax: Vendor, selection: tuple[str, str] | None, zh: bool) -> str:
    cisco = syntax == "cisco"
    reason = any(item.reason for item in records)
    index = any(item.ifindex for item in records)
    headings = ["Port" if cisco else "Interface", "Status" if cisco else "PHY", "Protocol"]
    if reason:
        headings.append("Reason")
    if index:
        headings.append("VRP ifindex")
    cells = [headings]
    for record in records:
        physical = "*down" if not cisco and record.link == "administratively down" else record.link
        values = [record.name, physical, record.protocol]
        if reason:
            values.append(record.reason or "?")
        if index:
            values.append(record.ifindex or "?")
        cells.append(values)
    return _display_table(cells, selection, zh)


def display_routes(records: Sequence[Route], syntax: Vendor, vendor: Vendor, zh: bool) -> str:
    cisco = syntax == "cisco"
    source = "IOS AD/Metric" if vendor == "cisco" else "VRP Pre/Cost"
    cells = [["Prefix" if cisco else "Destination/Mask", "Source" if cisco else "Proto", source,
              "NextHop", "Interface"]]
    translations = ({"Static": "S", "OSPF": "O", "RIP": "R"} if cisco else
                    {"C": "Direct", "S": "Static", "L": "Local", "O": "OSPF", "R": "RIP", "B": "BGP"})
    for route in records:
        code = route.protocol
        if vendor != syntax and code in translations:
            code = f"{translations[code]} ({code})"
        if route.flags != "-":
            code += f" [{route.flags}]"
        pair = "?/?" if route.preference is None else f"{route.preference}/{route.metric}"
        cells.append([str(route.network), code, pair, route.hop, route.port])
    return _display_table(cells, None, zh)


def display_vlans(records: Sequence[Vlan], syntax: Vendor, selection: tuple[str, str] | None, zh: bool) -> str:
    cells = [["VLAN" if syntax == "cisco" else "VID", "Name", "Status", "Ports"]]
    for record in records:
        members = []
        for item in record.members:
            if item.tagging == "?":
                members.append(item.port)
            else:
                tag = "TG" if item.tagging == "tagged" else "UT"
                members.append(f"{tag}:{item.port}({item.link})")
        cells.append([str(record.vid), record.name, record.status, ", ".join(members) or "-"])
    return _display_table(cells, selection, zh)


def _simulated_members(state: State, vid: int) -> str:
    return ", ".join(k + ("(T)" if p.mode == "trunk" else "") for k, p in state.ports.items()
                     if (p.mode == "access" and p.access_vlan == vid) or (p.mode == "trunk" and vid in p.allowed))


def simulated_vlans(state: State, syntax: Vendor, selection: tuple[str, str] | None, zh: bool) -> str:
    cells = [["VLAN" if syntax == "cisco" else "VID", "Name", "Status", "Access / Trunk"]]
    for vid, name in sorted(state.vlans.items()):
        cells.append([str(vid), name or "-", "?", _simulated_members(state, vid) or "-"])
    return _display_table(cells, selection, zh)


def simulated_overview(state: State, syntax: Vendor, selection: tuple[str, str] | None, zh: bool) -> tuple[str, str]:
    headings = (["Port", "Admin", "Status", "Protocol"] if syntax == "cisco" else
                ["Interface", "Admin", "PHY", "Protocol"])
    rows = [[name, "enabled" if port.enabled else "shutdown", "?", "?"] for name, port in state.ports.items()]
    raw = "\n".join(_fixed(row) for row in rows)
    return raw, _display_table([headings, *rows], selection, zh)


def _display_table(cells: list[list[str]], selection: tuple[str, str] | None, zh: bool) -> str:
    lines = [_fixed(row) for row in cells]
    prefix = []
    if selection:
        total = len(lines) - 1
        indices = matching_indices(lines[1:], selection)
        lines = [lines[0], *(lines[i + 1] for i in indices)]
        cells = [cells[0], *(cells[i + 1] for i in indices)]
        if selection[0] == "interface":
            label = "单接口 · 仅 IP 摘要" if zh else "one interface · IP summary only"
        else:
            label = "本地筛选" if zh else "local filter"
        prefix = [f"[{label} · {selection[0]} · {len(indices)}/{total}]"]
    columns = _terminal_columns()
    if columns is not None and any(_columns(line) >= columns for line in lines):
        lines = _fit(cells, columns)
    return "\n".join([*prefix, *lines])


def matching_indices(lines: Sequence[str], selection: tuple[str, str]) -> list[int]:
    """Both text and JSON match the operator's rendered rows, excluding the heading."""
    action, needle = selection
    if action == "interface":
        key = interface_key(needle)
        matches = [i for i, line in enumerate(lines)
                   if line.strip() and interface_key(line.split(maxsplit=1)[0]) == key]
        if key is None or len(matches) != 1:
            raise Error("E4002", "IP interface · missing or ambiguous")
        return matches
    return [i for i, line in enumerate(lines) if (needle in " ".join(line.split())) == (action == "include")]


def single_ip_raw(text: str, selection: tuple[str, str]) -> str:
    """Only a uniquely selected native line can reach :raw after an exact IP query."""
    lines = text.splitlines()
    return lines[matching_indices(lines, selection)[0]]


def interface_view(filtered: str, vendor: Vendor, syntax: Vendor) -> str | None:
    """Display a checked interface stanza in the operator's syntax, or keep it entirely native."""
    if vendor == syntax:
        return None
    lines = filtered.split("\n")
    if len(lines) < 2 or not lines[1].lower().startswith("interface "):
        return None
    name = lines[1].split(" ", 1)[1]
    if not interface_key(name):
        return None
    context = Context(vendor, "interface", name)
    driver = Driver(syntax)
    result = lines[:2]
    seen = set()
    for line in lines[2:]:
        try:
            op = parse(line.strip(), context)
        except Error:
            return None
        delta = op.prop == "allowed" and op.action in ("add", "remove")
        if op.resource != "interface" or (op.prop in seen and not delta):
            return None
        seen.add(op.prop)
        if op.prop in ("enabled", "mode", "access_vlan"):
            value = driver.port(op.prop, op.value)
        elif op.prop == "address" and op.value:
            ip = IPv4Interface(str(op.value))
            mask = ip.netmask if driver.cisco else ip.network.prefixlen
            value = f"ip address {ip.ip} {mask}"
        elif op.prop == "native":
            # A configured PVID alone says nothing about egress tagging, or vice versa.
            value = (f"PVID {op.value} · Native VLAN ?" if driver.cisco
                     else f"Native VLAN {op.value} · PVID ?")
        elif op.prop == "allowed" and isinstance(op.value, frozenset):
            if op.action == "replace":
                # A VRP add cannot express an IOS replacement without a known baseline.
                value = "VLAN = " + (vlan_text(op.value, syntax) or "∅")
            elif op.action in ("add", "remove"):
                value = driver.allowed(op.action == "add", op.value)
            else:
                return None
        else:
            return None
        result.append(" " + value)
    return "\n".join(result)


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
            lines.extend(" " + command for command in driver.allowed_config(p.allowed))
    lines.extend(driver.route(net, hop, True) for net, hop in sorted(state.routes))
    return clean("\n".join(lines))


def simulated_rows(state: State) -> list[Row]:
    return [Row(k, p.address or "unassigned", "up" if p.enabled else "admin down", "unknown")
            for k, p in state.ports.items()]


def simulated(key: str, state: State, profile: Profile, syntax: Vendor) -> str:
    if key == "version":
        return f"SIM · {state.hostname} · {profile.vendor} · {profile.model} · {profile.os_version}"
    if key == "config":
        return configuration(state, Driver(profile.vendor))
    if key == "vlans":
        lines = ["VLAN  Name                 Access / Trunk"]
        for vid, name in sorted(state.vlans.items()):
            lines.append(f"{vid:<5} {name or '-':<20} {_simulated_members(state, vid)}")
        return "\n".join(lines)
    if key == "brief":
        return brief(simulated_rows(state), syntax)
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
