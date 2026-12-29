"""Exhaustive, reproducible transitions for the five VLANs in the offline Trunk lab."""
from contextlib import closing

from .audit import Journal
from .errors import Error
from .model import Vendor
from .session import Session
from .simulator import Simulator
from .sweep import require, sweep

VLANS = (1, 10, 20, 30, 40)
SUBSETS = tuple(frozenset(vid for i, vid in enumerate(VLANS) if mask & (1 << i))
                for mask in range(1 << len(VLANS)))
TOTAL = len(SUBSETS) ** 2


def transition(index: int) -> tuple[frozenset[int], frozenset[int]]:
    if not 1 <= index <= TOTAL:
        raise Error("E1003")
    old, new = divmod(index - 1, len(SUBSETS))
    return SUBSETS[old], SUBSETS[new]


def _delta(vendor: Vendor, add: frozenset[int], remove: frozenset[int]) -> list[str]:
    """Independent oracle for the five non-adjacent IDs. Never call the command generator."""
    if vendor == "cisco":
        prefixes = ("switchport trunk allowed vlan add ", "switchport trunk allowed vlan remove ")
        sep = ","
    else:
        prefixes = ("port trunk allow-pass vlan ", "undo port trunk allow-pass vlan ")
        sep = " "
    return [prefix + sep.join(str(n) for n in sorted(delta))
            for prefix, delta in zip(prefixes, (add, remove)) if delta]


def _exclusions(keep: frozenset[int]) -> str:
    """Independently express the gaps between the five possible lab members."""
    first, gaps = 1, []
    for member in [*sorted(keep), 4095]:
        if first < member:
            gaps.append(str(first) if first + 1 == member else f"{first}-{member-1}")
        first = member + 1
    return "switchport trunk allowed vlan except " + ",".join(gaps)


def _exercise(index: int, syntax: Vendor, target: Vendor) -> None:
    old, new = transition(index)
    add, remove = new - old, old - new
    expected = _delta(target, add, remove)
    port = "GigabitEthernet" + ("0/2" if target == "cisco" else "0/0/2")
    device = Simulator(target, trunk=True)
    device.state.ports[port].allowed = old
    baseline = device.snapshot()
    changed = baseline.clone()
    changed.ports[port].allowed = new
    if syntax == "cisco":
        commands = ["switchport trunk allowed vlan " + (",".join(map(str, sorted(new))) or "none")]
    else:
        # Request all desired members and remove the complement, including redundant edits.
        commands = _delta("huawei", new, frozenset(VLANS) - new)

    with closing(Journal()) as log:
        if syntax == "cisco":
            candidate = Session(device, syntax, dry_run=True, journal=log)
            for cmd in ("en", "conf t", "int " + port, _exclusions(new)):
                candidate.run(cmd)
            require(candidate.effective() == changed and candidate.last is not None)
            require([step.command for step in candidate.last.steps] == expected)
            require(device.snapshot() == baseline and not device.trace and candidate.pending is None)
        s = Session(device, syntax, journal=log)
        for cmd in (("en", "conf t") if syntax == "cisco" else ("system-view",)):
            s.run(cmd)
        s.run("interface " + port)
        s.run(":checkpoint")

        if syntax == "cisco" and add and remove:
            # Drop the second write after the first has been verified. Recovery must remove only the addition.
            s.run(commands[0])
            require(s.pending is not None and not device.trace)
            s.run(":fault partial")
            try:
                s.run(":apply " + s.code)
            except Error as exc:
                require(exc.d.error_code == "E5002" and exc.d.rollback_state == "verified")
            else:
                raise Error("E6001")
            require(device.trace == expected + _delta(target, frozenset(), add))
            require(device.snapshot() == baseline and not s.blocked and not s.undos and s.point.depth == 0)

        start = len(device.trace)
        for cmd in commands:
            before = device.snapshot()
            s.run(cmd)
            needs_approval = bool(remove) and (syntax == "cisco" or cmd.startswith("undo "))
            require((s.pending is not None) == needs_approval)
            if needs_approval:
                require(device.snapshot() == before)
                s.run(":apply " + s.code)
            s.run(":verify")
        require(device.trace[start:] == expected and device.snapshot() == changed)
        for cmd in commands:
            s.run(cmd)
            require(s.pending is None)
        require(device.trace[start:] == expected and device.snapshot() == changed)
        if expected:
            s.run(":restore preview")
            require(device.trace[start:] == expected and device.snapshot() == changed)
            s.run(":restore " + s.point.ticket)
            s.run(":verify")
        require(device.trace[start:] == expected + _delta(target, remove, add))
        require(device.snapshot() == baseline and not s.undos and s.point.depth == 0 and not s.blocked)


def check_trunks(first: int, last: int, *, quiet=False) -> dict:
    report = sweep(first, last, limit=TOTAL, key="case", exercise=_exercise, quiet=quiet)
    if failure := report["failure"]:
        old, new = transition(failure["case"])
        failure.update(original=sorted(old), requested=sorted(new))
    return report
