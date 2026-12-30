"""Extract verified interface state headers without returning any free-form details."""
import re
from dataclasses import dataclass

from .errors import Error
from .model import Vendor
from .parser import interface_key

_FLAGS = re.ASCII | re.IGNORECASE
_START = re.compile(
    r"(?P<name>[0-9]{0,3}[A-Za-z][-A-Za-z]*[ \t]*[0-9]+(?:[/.:][0-9]+)*)[ \t]+"
    r"(?P<body>(?:is\b|current[ \t]+state\b).*)", _FLAGS)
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


def read_status(text: str, vendor: Vendor, requested: str) -> PortStatus:
    """Only accept one top-level header for the requested type and exact numeric path."""
    key = interface_key(requested)
    if key is None or "[redacted]" in text:
        raise Error("E4002", "interface status")
    rows = text.split("\n")
    found = None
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
        if raw[0].isspace():
            raise Error("E4002", "interface header indentation")
        name = "".join(header["name"].split())
        if not raw.isascii():
            raise Error("E4002", "interface state character")
        body = _field(header["body"])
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
        if interface_key(name) != key:
            continue
        if found is not None:
            raise Error("E4002", "ambiguous interface")
        found = PortStatus(name, state, line, (protocol["reason"] or "").lower(), index, raw, vendor)
    if found is None:
        raise Error("E4002", "missing interface")
    return found
