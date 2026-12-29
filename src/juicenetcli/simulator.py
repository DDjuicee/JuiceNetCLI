"""Independent native-command interpreter. No calls to the IR parser or planner."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from ipaddress import IPv4Interface, IPv4Network
from threading import RLock

from .errors import Error
from .model import ALL, Port, Profile, State, Support, Vendor

FAULTS = ("connect", "auth", "capability", "disconnect", "verify", "rollback", "partial")


def _members(tokens: list[str], cisco: bool) -> frozenset[int]:
    values = set()
    if cisco:
        for part in tokens[0].split(","):
            bounds = list(map(int, part.split("-")))
            values.update(range(bounds[0], bounds[-1] + 1))
    else:
        i = 0
        while i < len(tokens):
            first = int(tokens[i])
            i += 1
            if tokens[i:i+1] == ["to"]:
                values.update(range(first, int(tokens[i+1]) + 1))
                i += 2
            else:
                values.add(first)
    if not values or not values <= ALL:
        raise ValueError("VLAN list")
    return frozenset(values)


class Simulator:
    simulation = True

    def __init__(self, vendor: Vendor, fault: str = "", writable: bool = True, trunk: bool = False, *,
                 paired_ports: bool = False):
        if fault in ("connect", "auth"):
            raise Error("E2001" if fault == "connect" else "E2002", "SIM")
        if vendor not in ("cisco", "huawei"):
            raise ValueError(vendor)
        cisco = vendor == "cisco"
        slot = "0/" if cisco else "0/0/"
        ports, aliases = {}, {}
        for idx in range(1, 5):
            suffix = slot + str(idx)
            name = "GigabitEthernet" + suffix
            aliases[("gi" if cisco else "ge") + suffix] = name
            aliases["gig" + suffix] = name
            if paired_ports:
                # Only the paired JN-SIM-4 comparison opts in to matching by fixture slot.
                other = ("0/0/" if cisco else "0/") + str(idx)
                for prefix in ("ge" if cisco else "gi", "gig", "gigabitethernet"):
                    aliases[prefix + other] = name
            ports[name] = Port(2, "access", allowed=ALL if cisco else frozenset({1}))
            if idx == 2 and trunk:
                ports[name] = Port(2, "trunk", allowed=frozenset({10, 20, 30}))
            if idx >= 3:
                ports[name] = Port(3, address="192.0.2.2/24" if idx == 4 else "", management=idx == 4)
        self.state = State("Switch" if cisco else "Huawei", ports, {1: "default"})
        if trunk:
            self.state.vlans.update(dict.fromkeys((10, 20, 30, 40), ""))
        features = {k: Support.YES for k in ("hostname", "vlan", "vlan_name", "description",
                                              "enabled", "mode", "access_vlan", "allowed", "native",
                                              "address", "route", "version", "config", "vlans", "ports",
                                              "routes", "brief")}
        features["hsrp"] = Support.MAYBE if cisco else Support.NO
        features["poe"] = Support.NO
        if fault == "capability":
            features["vlan"] = Support.UNKNOWN
        self.profile = Profile(vendor, "JN-SIM-4", ("IOS" if cisco else "VRP") + "-SIM/1",
                               features, aliases, writable, "immediate", evidence="simulation")
        self.view = "priv" if cisco else "user"
        self.lock = RLock()
        self.connected = True
        self.fault = fault
        self.count = 0
        self.trace: list[str] = []

    def snapshot(self) -> State:
        if not self.connected:
            raise Error("E2003", "SIM offline")
        return self.state.clone()

    @contextmanager
    def batch(self, steps: int) -> Iterator[None]:
        """A numbered fault must never survive an attempted batch, even on a prior rejection."""
        self.count = 0
        fault = self.fault
        position = 2 if fault == "partial" else int(fault[5:]) if fault.startswith("fail:") else 0
        try:
            if position > steps:
                raise Error("E1003", f"SIM · :fault {fault} · 实际步数 / plan steps {steps}",
                            hints=(":fault", ":plan"))
            yield
        finally:
            if position and self.fault == fault:
                self.fault = ""

    def start(self, scope: str) -> None:
        self.snapshot()
        self.view = scope or "global"

    def finish(self) -> None:
        self.view = "priv" if self.profile.vendor == "cisco" else "user"

    def execute(self, cmd: str, *, compensating: bool = False) -> None:
        if not self.connected:
            raise Error("E2003", "SIM offline")
        if not self.profile.writable:
            raise Error("E7001")
        self.trace.append(cmd)
        self.count += 1
        if (compensating and self.fault == "rollback") or (not compensating and (
                self.fault == "partial" and self.count == 2 or self.fault == f"fail:{self.count}")):
            self.fault = ""
            raise Error("E5002", "SIM injected rejection")
        if not compensating and self.fault == "verify":
            self.fault = ""
            return
        before = self.snapshot()
        try:
            self._apply(cmd)
        except (KeyError, ValueError, IndexError) as exc:
            self.state = before
            raise Error("E5002", f"SIM rejected: {exc}") from exc
        if self.fault == "disconnect":
            self.connected = False
            raise Error("E2003", "SIM lost acknowledgement")

    def _apply(self, cmd: str) -> None:
        c = self.profile.vendor == "cisco"
        undo = "no " if c else "undo "
        neg = cmd.startswith(undo)
        body = cmd.removeprefix(undo)
        fields = body.split()
        s = self.state
        if self.view in ("user", "priv"):
            raise ValueError("configuration view required")
        if body == ("exit" if c else "quit"):
            self.view = "global"
        elif self.view.startswith("interface "):
            p = s.ports[self.view.split()[1]]
            if fields[0] == "description":
                p.description = "" if neg else body.split(" ", 1)[1]
            elif body == "shutdown":
                p.enabled = neg
            elif body.startswith("ip address") and p.layer == 3:
                p.address = "" if neg else str(IPv4Interface(fields[2] + "/" + fields[3]))
            elif p.layer != 2:
                raise ValueError("L3")
            elif body.startswith("switchport mode " if c else "port link-type "):
                p.mode = fields[-1]
            elif body.startswith("switchport access vlan " if c else "port default vlan "):
                if p.mode != "access" or int(fields[-1]) not in s.vlans:
                    raise ValueError("access VLAN")
                p.access_vlan = int(fields[-1])
            elif p.mode != "trunk":
                raise ValueError("trunk required")
            elif body.startswith("switchport trunk native vlan " if c else "port trunk pvid vlan "):
                p.native = int(fields[-1])
            elif body.startswith("switchport trunk allowed vlan " if c else "port trunk allow-pass vlan "):
                add = fields[4] == "add" if c else not neg
                if c and fields[4] not in ("add", "remove"):
                    raise ValueError("expected explicit delta")
                ids = _members(fields[5 if c else 4:], c)
                p.allowed = p.allowed | ids if add else p.allowed - ids
            else:
                raise ValueError("unsupported port command")
        elif body.startswith("vlan "):
            vid = int(fields[1])
            if neg:
                del s.vlans[vid]
            else:
                s.vlans.setdefault(vid, "")
                self.view = body
        elif self.view.startswith("vlan ") and fields[0] == "name":
            s.vlans[int(self.view.split()[1])] = "" if neg else fields[1]
        elif self.view == "global" and fields[0] == ("hostname" if c else "sysname"):
            s.hostname = fields[1]
        elif self.view == "global" and body.startswith("ip route " if c else "ip route-static "):
            route = (str(IPv4Network(fields[2] + "/" + fields[3])), fields[4])
            (s.routes.remove if neg else s.routes.add)(route)
        else:
            raise ValueError("unexpected native command")
