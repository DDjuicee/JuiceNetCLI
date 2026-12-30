"""Extract verified interface state headers without returning any free-form details."""
import re
from dataclasses import dataclass

from .errors import Error
from .model import Vendor
from .parser import interface_key

_FLAGS = re.ASCII | re.IGNORECASE
_START = re.compile(
    r"(?P<name>[0-9]{0,3}[A-Za-z][-A-Za-z]*[ \t]*[0-9]+(?:[/.:][0-9]+)*)"
    r"(?:[ \t]+(?P<body>.*))?", _FLAGS)
_IOS = re.compile(
    r"is (?P<link>up|down|administratively down), line protocol is (?P<protocol>up|down)"
    r"(?: \((?P<reason>connected|notconnect|disabled|err-disabled|spoofing)\))?", _FLAGS)
_VRP = re.compile(
    r"current state *: *(?P<link>up|down|administratively down)(?: \(ifindex: *(?P<index>[0-9]{1,10})\))?", _FLAGS)
_PROTOCOL = re.compile(r"line protocol current state *: *(?P<protocol>up|down)(?: \((?P<reason>spoofing)\))?", _FLAGS)


@dataclass(frozen=True)
class PortStatus:
    name: str
    link: str
    protocol: str
    reason: str
    ifindex: str
    raw: str
    vendor: Vendor

    def display(self, syntax: Vendor) -> str:
        if syntax == self.vendor:
            return self.raw
        suffix = f" ({self.reason})" if self.reason else ""
        if syntax == "cisco":
            text = f"{self.name} is {self.link}, line protocol is {self.protocol}{suffix}"
            return text + (f"\n  VRP ifindex: {self.ifindex}" if self.ifindex else "")
        physical = "Administratively DOWN" if self.link == "administratively down" else self.link.upper()
        return (f"{self.name} current state : {physical}\n"
                f"Line protocol current state : {self.protocol.upper()}{suffix}")


def _field(line: str) -> str:
    return " ".join(line.split())


def _headers(text: str, vendor: Vendor) -> list[PortStatus]:
    if "[redacted]" in text:
        raise Error("E4002", "interface status")
    rows = text.split("\n")
    parsed = []
    i = 0
    while i < len(rows):
        raw = rows[i].rstrip()
        i += 1
        if not raw:
            continue
        header = _START.fullmatch(raw.lstrip())
        if not header:
            if _field(raw).lower().startswith("line protocol current state"):
                raise Error("E4002", "orphan interface protocol")
            continue
        body = _field(header["body"] or "")
        prefix = body.lower()
        if not prefix.startswith(("is ", "current state")):
            # A final header can end just after the name or in either status keyword.
            if not raw[0].isspace() and ("is".startswith(prefix) or "current state".startswith(prefix)):
                raise Error("E4002", "truncated interface header")
            continue
        if raw[0].isspace():
            raise Error("E4002", "interface header indentation")
        name = "".join(header["name"].split())
        if not raw.isascii():
            raise Error("E4002", "interface state character")
        if vendor == "cisco":
            link = protocol = _IOS.fullmatch(body)
            index = ""
        else:
            link = _VRP.fullmatch(body)
            if not link or i >= len(rows) or not rows[i] or rows[i][0].isspace() or not rows[i].isascii():
                raise Error("E4002", "missing interface protocol")
            index = link["index"] or ""
            protocol = _PROTOCOL.fullmatch(_field(rows[i]))
            raw += "\n" + rows[i].rstrip()
            i += 1
        if not link or not protocol:
            raise Error("E4002", "unsupported interface header")
        state = link["link"].lower()
        line = protocol["protocol"].lower()
        if state != "up" and line == "up":
            raise Error("E4002", "conflicting interface state")
        parsed.append(PortStatus(name, state, line, (protocol["reason"] or "").lower(), index, raw, vendor))
    if not parsed:
        raise Error("E4002", "no interface status")
    return parsed


def read_status(text: str, vendor: Vendor, requested: str) -> PortStatus:
    """Only accept one top-level header for the requested type and exact numeric path."""
    key = interface_key(requested)
    matches = [item for item in _headers(text, vendor) if interface_key(item.name) == key]
    if key is None or len(matches) != 1:
        raise Error("E4002", "interface · missing or ambiguous")
    return matches[0]


def read_overview(text: str, vendor: Vendor) -> list[PortStatus]:
    """Check all recognized headers before any local filtering. No inventory completeness claim."""
    records = _headers(text, vendor)
    names = {interface_key(record.name) for record in records}
    if None in names or len(names) != len(records):
        raise Error("E4002", "ambiguous interface")
    return records
