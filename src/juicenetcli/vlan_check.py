"""Repeatable VLAN lifecycle checks using isolated simulators and in-memory journals."""
from contextlib import closing

from .audit import Journal
from .errors import Error
from .model import Vendor
from .session import Session
from .simulator import Simulator
from .sweep import deny, require, sweep

FAILURE_STEPS = 128


def _reject_at(number: int, syntax: Vendor, target: Vendor, *, delete: bool) -> None:
    """Verify the exact prefix and inverses independently of the planner and driver."""
    ids = range(200, 200 + FAILURE_STEPS)
    device = Simulator(target, trunk=True)
    if delete:
        device.state.vlans.update({vid: f"Lab{vid}" for vid in ids})
    original = device.snapshot()
    native_remove = "no vlan " if target == "cisco" else "undo vlan "
    forward = [(native_remove if delete else "vlan ") + str(vid) for vid in ids[:number]]
    undo = []
    for vid in reversed(ids[:number - 1]):
        if delete:
            undo.extend((f"vlan {vid}", f"name Lab{vid}"))
        else:
            undo.append(native_remove + str(vid))
    if syntax == "cisco":
        command = ("no " if delete else "") + f"vlan {ids[0]}-{ids[-1]}"
    else:
        command = ("undo " if delete else "") + f"vlan batch {ids[0]} to {ids[-1]}"
    with closing(Journal()) as log:
        s = Session(device, syntax, journal=log)
        for cmd in (("en", "conf t") if syntax == "cisco" else ("system-view",)):
            s.run(cmd)
        s.run(":checkpoint")
        s.run(f":fault fail:{number}")
        if delete:
            s.run(command)
            require(s.pending is not None and not device.trace and device.snapshot() == original)
            command = ":apply " + s.code
        try:
            s.run(command)
        except Error as exc:
            if exc.d.error_code != "E5002":
                raise
            outcome = ("unchanged", "not needed") if number == 1 else ("restored", "verified")
            require((exc.d.configuration_state, exc.d.rollback_state) == outcome)
            require(exc.d.failed_command == forward[-1] and list(exc.d.executed_commands) == forward[:-1])
        else:
            raise Error("E6001")
        require(device.trace == forward + undo and device.snapshot() == original)
        require(s.pending is None and not s.blocked and not s.undos and s.point.depth == 0)
        require(not s.code and not device.fault and not s.point.ticket)
        # A compensated command must leave the original checkpoint usable.
        s.run("vlan 88")
        expected = original.clone()
        expected.vlans[88] = ""
        require(s.point.depth == 1 and device.snapshot() == expected)
        s.run(":restore preview")
        require(bool(s.point.ticket) and device.trace == [*forward, *undo, "vlan 88"])
        s.run(":restore " + s.point.ticket)
        s.run(":verify")
        require(device.trace == [*forward, *undo, "vlan 88", native_remove + "88"])
        require(device.snapshot() == original and not s.blocked and not s.undos and not s.point.ticket)
        require(s.point.depth == 0 and s.ctx.view == "user")


def _failure(number: int, syntax: Vendor, target: Vendor) -> None:
    for delete in (False, True):
        _reject_at(number, syntax, target, delete=delete)


def check_failures(first: int, last: int, *, quiet=False) -> dict:
    return sweep(first, last, limit=FAILURE_STEPS, key="step", exercise=_failure, quiet=quiet)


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
