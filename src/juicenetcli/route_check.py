"""Exercise each IPv4 destination prefix on both simulators with both input dialects."""
from contextlib import closing
from ipaddress import IPv4Network

from .audit import Journal
from .model import Vendor
from .session import Session
from .simulator import Simulator
from .sweep import deny, require, sweep


def _exercise(prefix: int, syntax: Vendor, target: Vendor) -> None:
    ios = syntax == "cisco"
    device = Simulator(target)
    initial = device.snapshot()
    iface = "interface " + ("Gi0/3" if target == "cisco" else "GE0/0/3")
    leave = "exit" if ios else "quit"
    undo = "no " if ios else "undo "
    network = IPv4Network(("203.0.113.37", prefix), strict=False)
    destination = str(network.network_address)
    command = "ip route " if ios else "ip route-static "
    command += f"{destination} {network.netmask if ios else prefix} "
    native = "ip route " if target == "cisco" else "ip route-static "
    native += f"{destination} {network.netmask} 198.51.100.0"
    inverse = ("no " if target == "cisco" else "undo ") + native
    route = command + "198.51.100.0"
    query = "do show ip route" if ios else "display ip routing-table"
    entry = f"{network} via 198.51.100.0"

    with closing(Journal()) as log:
        s = Session(device, syntax, journal=log)
        for line in (("enable", "configure terminal") if ios else ("system-view",)):
            s.run(line)
        s.run(iface)
        s.run("ip address 198.51.100.1 " + ("255.255.255.254" if ios else "31"))
        s.run(leave)
        connected = device.snapshot()
        # A /31 has one peer. Neither the local IP nor a management or off-link host is valid.
        for hop in ("198.51.100.1", "192.0.2.1", "198.51.100.2"):
            deny(s, command + hop, "E3004")
        start = len(device.trace)
        s.run(route)
        require((s.pending is not None) == (prefix == 0))
        if prefix == 0:
            require(device.snapshot() == connected and len(device.trace) == start)
            s.run(":apply " + s.code)
        s.run(":verify")
        installed = connected.clone()
        installed.routes.add((str(network), "198.51.100.0"))
        require(device.snapshot() == installed and device.trace[start:] == [native])
        require(f"S  {entry}" in s.run(query).splitlines())
        s.run(route)
        require(not s.pending and device.trace[start:] == [native] and len(s.undos) == 2)
        deny(s, undo + command + "198.51.100.2", "E3004")
        s.run(iface)
        require(entry in s.run(":route-impact"))
        deny(s, "shutdown", "E3004")
        deny(s, undo + "ip address", "E3004")
        s.run(leave)
        s.run(undo + route)
        require(s.pending is not None and device.snapshot() == installed and device.trace[start:] == [native])
        s.run(":apply " + s.code)
        s.run(":verify")
        require(device.snapshot() == connected and device.trace[start:] == [native, inverse])
        require(entry not in s.run(query))
        s.run(undo + route)
        require(not s.pending and len(s.undos) == 3)
        s.run(":rollback preview")
        require(device.snapshot() == connected and device.trace[start:] == [native, inverse])
        for expected in (installed, connected, initial):
            s.run(":rollback")
            s.run(":verify")
            require(device.snapshot() == expected)
        require(device.trace[start:start+4] == [native, inverse, native, inverse])
        require(not s.undos and not s.blocked and s.point.depth == 0)


def check_routes(first: int, last: int, *, quiet: bool = False) -> dict:
    return sweep(first, last, limit=32, key="prefix", exercise=_exercise, quiet=quiet)
