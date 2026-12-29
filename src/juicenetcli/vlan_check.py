"""Repeatable VLAN lifecycle checks using isolated simulators and in-memory journals."""
from contextlib import closing

from .audit import Journal
from .errors import Error
from .model import Vendor
from .session import Session
from .simulator import Simulator
from .sweep import sweep


def _require(condition: bool) -> None:
    if not condition:
        raise Error("E6001")


def _expect_denial(s: Session, line: str, code: str) -> None:
    before = s.device.snapshot()
    trace = list(s.device.trace)
    try:
        s.run(line)
    except Error as exc:
        if exc.d.error_code != code:
            raise
    else:
        raise Error("E6001")
    _require(s.pending is None and s.device.snapshot() == before and s.device.trace == trace)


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
            _expect_denial(s, delete, "E7002")
            _require(device.snapshot() == original and not device.trace)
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
        _require(assigned.vlans.get(vid) == name and assigned.ports[port].access_vlan == vid)
        _require(device.trace[-1:] == [native + str(vid)])
        size = len(device.trace)
        s.run(assign + str(vid))
        _require(len(device.trace) == size and s.pending is None and device.snapshot() == assigned)
        s.run(leave)
        _expect_denial(s, delete, "E3004")

        s.run(select)
        s.run(assign + "1")
        s.run(leave)
        detached = device.snapshot()
        s.run(delete)
        _require(s.pending is not None and device.snapshot() == detached)
        s.run(":apply " + s.code)
        _require(vid not in device.snapshot().vlans and len(s.undos) == 5)
        size = len(device.trace)
        s.run(":rollback preview")
        _require(len(device.trace) == size and vid not in device.snapshot().vlans)
        for expected in (detached, assigned, None, None, original):
            s.run(":rollback")
            s.run(":verify")
            if expected is not None:
                _require(device.snapshot() == expected)
        _require(not s.undos and not s.blocked)


def check_range(first: int, last: int, *, quiet: bool = False) -> dict:
    return sweep(first, last, limit=4094, key="vlan", exercise=_exercise, quiet=quiet)
