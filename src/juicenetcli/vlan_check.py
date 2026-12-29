"""Repeatable VLAN lifecycle checks using isolated simulators and in-memory journals."""
from contextlib import closing

from .audit import Journal
from .model import Vendor
from .session import Session
from .simulator import Simulator
from .sweep import deny, require, sweep


def _exercise(vid: int, syntax: Vendor, target: Vendor) -> None:
    ios = syntax == "cisco"
    device = Simulator(target)
    original = device.snapshot()
    with closing(Journal()) as log:
        s = Session(device, syntax, journal=log)
        for cmd in (("enable", "configure terminal") if ios else ("system-view",)):
            s.run(cmd)
        delete = ("no vlan " if ios else "undo vlan ") + str(vid)
        if vid == 1:
            deny(s, delete, "E7002")
            require(device.snapshot() == original and not device.trace)
            return

        name = f"Lab{vid}"
        leave = "exit" if ios else "quit"
        suffix = "0/1" if target == "cisco" else "0/0/1"
        port = "GigabitEthernet" + suffix
        select = "interface " + port
        assign = "switchport access vlan " if ios else "port default vlan "
        native = "switchport access vlan " if target == "cisco" else "port default vlan "
        for cmd in (f"vlan {vid}", "name " + name, leave, select, assign + str(vid)):
            s.run(cmd)
        s.run(":verify")
        assigned = device.snapshot()
        require(assigned.vlans.get(vid) == name and assigned.ports[port].access_vlan == vid)
        require(device.trace[-1:] == [native + str(vid)])
        size = len(device.trace)
        s.run(assign + str(vid))
        require(len(device.trace) == size and s.pending is None and device.snapshot() == assigned)
        s.run(leave)
        deny(s, delete, "E3004")

        s.run(select)
        s.run(assign + "1")
        s.run(leave)
        detached = device.snapshot()
        s.run(delete)
        require(s.pending is not None and device.snapshot() == detached)
        s.run(":apply " + s.code)
        require(vid not in device.snapshot().vlans and len(s.undos) == 5)
        size = len(device.trace)
        s.run(":rollback preview")
        require(len(device.trace) == size and vid not in device.snapshot().vlans)
        for expected in (detached, assigned, None, None, original):
            s.run(":rollback")
            s.run(":verify")
            if expected is not None:
                require(device.snapshot() == expected)
        require(not s.undos and not s.blocked)


def check_range(first: int, last: int, *, quiet: bool = False) -> dict:
    return sweep(first, last, limit=4094, key="vlan", exercise=_exercise, quiet=quiet)
