"""Parse just the membership table of a fixed VLAN read. Never infer a port mode."""
import re
from dataclasses import dataclass, field

from .errors import Error, clean
from .model import Vendor
from .parser import interface_key


@dataclass(frozen=True)
class Member:
    port: str
    tagging: str = "?"
    link: str = "?"


@dataclass
class Vlan:
    vid: int
    name: str = "?"
    status: str = "?"
    members: list[Member] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)

    @property
    def raw(self) -> str:
        return "\n".join(self.lines)

    def display(self, syntax: Vendor, zh: bool) -> str:
        label, header = ("VLAN", "Port  Tagging  Status") if syntax == "cisco" else ("VID", "Interface  Tagging  PHY")
        result = [f"{label} {self.vid}  Name {self.name}  Status {self.status}"]
        if self.members:
            result.append(header)
            result.extend(f"{m.port}  {m.tagging}  {m.link}" for m in self.members)
        else:
            result.append("表中未列出端口" if zh else "No ports listed in this table")
        return "\n".join(result)


_IOS = re.compile(r"([0-9]{1,4})\s+([A-Za-z0-9_.:-]{1,128})\s+(active|suspend|act/unsup|sus/unsup)(?:\s+(.+))?")
_TOTAL = re.compile(r"the total number of vlans is\s*:\s*([0-9]{1,4})", re.IGNORECASE | re.ASCII)
_VRP_PORT = re.compile(r"([0-9]{0,3}[A-Za-z][-A-Za-z]*[0-9]+(?:[/.:][0-9]+)*)\(([UD])\)")


def _fail() -> Error:
    return Error("E4002", "VLAN · missing, ambiguous or unsupported membership table")


def read_vlans(text: str, vendor: Vendor) -> dict[int, Vlan]:
    """Accept one known primary table, including wrapped lists. Reject partial interpretations."""
    ios = vendor == "cisco"
    headers = ("vlan name status ports",) if ios else ("vid type ports", "vid ports")
    lines = text.splitlines()
    starts = [i for i, line in enumerate(lines) if " ".join(line.lower().split()) in headers]
    if len(starts) != 1:
        raise _fail()
    start = starts[0]
    total = None
    if not ios:
        for line in lines[:start]:
            if line.strip().lower().startswith("the total number of vlans"):
                match = _TOTAL.fullmatch(line.strip())
                if not match or total is not None:
                    raise _fail()
                total = int(match[1])
    typed = "type" in lines[start].lower().split()
    table: dict[int, Vlan] = {}
    current = None
    seen: set[tuple[str, str]] = set()
    tag = ""
    for line in lines[start + 1:]:
        row = line.strip()
        if not row or re.fullmatch(r"[- \t]+", row):
            continue
        words = row.lower().split()
        if (ios and words[:3] == ["vlan", "type", "said"]) or (
                not ios and words[:3] == ["vid", "status", "property"]):
            break
        if not line.isascii() or clean(line) != line:
            raise _fail()
        first = row.split(maxsplit=1)[0]
        if first.isdecimal():
            if len(first) > 4 or not 1 <= (vid := int(first)) <= 4094 or vid in table:
                raise _fail()
            if ios:
                if not (match := _IOS.fullmatch(row)):
                    raise _fail()
                current = Vlan(vid, match[2], match[3])
                row = match[4] or ""
            else:
                fields = row.split(maxsplit=2 if typed else 1)
                if typed and (len(fields) < 2 or fields[1] != "common"):
                    raise _fail()
                current = Vlan(vid)
                row = fields[-1] if len(fields) == (3 if typed else 2) else ""
            table[vid] = current
            seen.clear()
            tag = ""
        elif current is None or line == line.lstrip() or not current.members:
            raise _fail()
        current.lines.append(line.rstrip())
        if not row:
            continue
        if ios:
            ports = [token.strip() for token in row.split(",")]
        else:
            if row.startswith(("TG:", "UT:")):
                tag = "tagged" if row.startswith("TG:") else "untagged"
                row = row[3:].strip()
            if not tag or not row:
                raise _fail()
            ports = row.split()
        for token in ports:
            if ios:
                member = Member(token)
            else:
                if not (match := _VRP_PORT.fullmatch(token)):
                    raise _fail()
                member = Member(match[1], tag, "up" if match[2] == "U" else "down")
            key = interface_key(member.port)
            if not key or key in seen or " " in member.port or "\t" in member.port:
                raise _fail()
            current.members.append(member)
            seen.add(key)
    if not table or (total is not None and total != len(table)):
        raise _fail()
    return table


def read_vlan(text: str, vendor: Vendor, vid: int) -> Vlan:
    table = read_vlans(text, vendor)
    if vid not in table:
        raise _fail()
    return table[vid]
