"""Compare isolated CLI launches and run a finite, offline, single-process recovery test."""
from __future__ import annotations

import argparse
import gc
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import weakref
from contextlib import ExitStack, redirect_stdout
from itertools import product
from pathlib import Path

SCRIPTS = (
    ("show vlan\n:exit\n", None),
    ("en\nconf t\nvlan 87\nname Indigo\n:verify\n:rollback\n:rollback\n:verify\n", None),
    ("en\nconf t\nint GE0/0/1\nsw acc vlan 87\n", "E3004"),
    ("en\nconf t\nvlan 5000\n", "E1003"),
    ("en\nconf t\nint GE0/0/4\nshutdown\n", "E7002"),
    ("en\nconf t\nint GE0/0/1\nshutdown\n", "E7003"),
)


def require(ok, detail):
    if not ok:
        raise RuntimeError(detail)


def observe():
    # Only count Python events in this short-lived interpreter. No event arguments are saved.
    counts = dict.fromkeys(("subprocess.Popen", "os.system", "os.exec", "os.spawn", "socket.connect"), 0)

    def count(event, _args):
        if event in counts:
            counts[event] += 1

    sys.addaudithook(count)
    return counts


def probe(paths):
    counts = observe()
    from juicenetcli.main import main

    sys.argv = ["jncli", "preflight", "--vendor", "huawei", "--syntax", "cisco", "--json", "--file", *paths]
    with redirect_stdout(io.StringIO()) as output:
        status = main()
    result = json.loads(output.getvalue())
    require(status == int(not result["ok"]), "Inconsistent preflight exit status")
    require(not any(counts.values()), f"Unexpected event during preflight {counts}")
    print(json.dumps({"pid": os.getpid(), "events": counts, "results": result["files"]}))


def run_probe(paths):
    command = [sys.executable, "-I", str(Path(__file__).resolve()), "--probe", *map(str, paths)]
    return json.loads(subprocess.check_output(command, timeout=60))


def compare():
    with tempfile.TemporaryDirectory() as tmp:
        paths = []
        for i, (source, _) in enumerate(SCRIPTS):
            path = Path(tmp) / f"script-{i}.jncli"
            path.write_text(source, encoding="utf8")
            paths.append(path)
        individual = [run_probe([path]) for path in paths]
        batch = run_probe(paths)
    rows = batch["results"]
    require(len(rows) == len(paths), "Incomplete batch")
    for index, (row, single, (_, code)) in enumerate(zip(rows, individual, SCRIPTS), 1):
        require(row["file"] == index and row["error_code"] == code, f"Unexpected result at {index}")
        require(single["results"] == [{**row, "file": 1}], f"Batch drift at {index}")
    # Process IDs can be reused by the OS. Count completed invocations, not distinct numbers.
    print(json.dumps({"separate_launches": len(individual), "batch_launches": 1,
                      "separate_pids": [job["pid"] for job in individual], "batch_pid": batch["pid"],
                      "matching_reports": len(rows), "batch_events": batch["events"]}), flush=True)


def cycle(session, baseline, number):
    from juicenetcli.errors import Error

    device = session.device
    ios = session.ctx.syntax == "cisco"
    vlan = 2 + number % 4093
    name = f"Lab{number}"
    port = "GigabitEthernet" + ("0/1" if device.profile.vendor == "cisco" else "0/0/1")
    group = ("switchport access vlan " if ios else "port default vlan ") + str(vlan)
    for cmd in (("enable", "configure terminal") if ios else ("system-view",)):
        session.run(cmd)
    for cmd in (f"vlan {vlan}", "name " + name, "exit" if ios else "quit", "interface " + port,
                group, "description " + name):
        session.run(cmd)
    session.run(":verify")
    configured = device.snapshot()
    require(configured.vlans[vlan] == name and configured.ports[port].access_vlan == vlan and
            configured.ports[port].description == name, f"Unexpected state at {number}")
    writes = len(device.trace)
    session.run(group)
    session.run(":restore preview")
    stale = session.point.ticket
    require(bool(stale), f"No confirmation at {number}")
    report = session.run("do show vlan" if ios else "display vlan")
    require([str(vlan), name, port] in [row.split() for row in report.splitlines()],
            f"Missing access member at {number}")
    try:
        session.run(":restore " + stale)
    except Error as exc:
        require(exc.d.error_code == "E7003", f"Unexpected stale confirmation result at {number}")
    else:
        raise RuntimeError(f"Expired confirmation accepted at {number}")
    require(device.snapshot() == configured and len(device.trace) == writes and session.point.depth == 4,
            f"Preview or no-op drift at {number}")
    session.run(":restore preview")
    session.run(":restore " + session.point.ticket)
    session.run(":verify")
    report = session.run("show vlan" if ios else "display vlan")
    rows = [line.split() for line in report.splitlines() if line.lstrip()[:1].isdigit()]
    require(rows == [["1", "default", port + ",", port[:-1] + "2"]], f"Stale restored VLAN view at {number}")
    require(device.snapshot() == baseline and not session.undos and not session.blocked and
            session.point.depth == 0 and session.ctx.view == "user" and len(session.history) <= 100,
            f"Recovery mismatch at {number}")


def fault_case(index, limit):
    """Alternate the two ends of a batch, testing all four syntax/target pairs at each step."""
    offset, pair = divmod(index, 4)
    offset %= limit
    position = limit - offset // 2 if offset % 2 else 1 + offset // 2
    vendors = ("cisco", "huawei")
    return position, vendors[pair // 2], vendors[pair % 2]


def endurance(minutes):
    counts = observe()
    from juicenetcli.audit import Journal
    from juicenetcli.check import _recovery
    from juicenetcli.session import Session
    from juicenetcli.simulator import Simulator
    from juicenetcli.vlan_check import FAILURE_STEPS, _failure

    start = time.monotonic()
    deadline, next_report = start + minutes * 60, start + 60
    sessions = weakref.WeakSet()
    rounds = 0
    recoveries = 0
    visited = set()
    vendors = ("cisco", "huawei")
    while True:
        # Exercise long-lived sessions and verify that replaced ones can be collected.
        with ExitStack() as resources:
            labs = []
            for target, syntax in product(vendors, repeat=2):
                db = Journal()
                resources.callback(db.close)
                lab = Session(Simulator(target), syntax, journal=db)
                lab.run(":checkpoint")
                labs.append((lab, lab.device.snapshot()))
                sessions.add(lab)
            for _ in range(64):
                for lab, original in labs:
                    cycle(lab, original, rounds)
                rounds += 1
                now = time.monotonic()
                if now >= next_report:
                    print(f"PID {os.getpid()} · {rounds * 4} verified cycles · {now-start:.1f}s", flush=True)
                    next_report = now + 60
                if now >= deadline and rounds >= 2:
                    break
            # Exercise the same failure, compensation and readback as menu 10 in a used journal.
            scenario = _recovery(db)
            require(scenario.before == scenario.after != scenario.proposed, "Recovery demo drift")
            case = fault_case(recoveries, FAILURE_STEPS)
            _failure(*case)
            visited.add(case)
            recoveries += 1
        del lab, labs
        gc.collect()
        require(not sessions, "Discarded sessions are still reachable")
        require(not any(counts.values()), f"Unexpected event during endurance test {counts}")
        if time.monotonic() >= deadline:
            break
    if minutes >= 40:
        expected = set(product(range(1, FAILURE_STEPS + 1), vendors, vendors))
        require(visited == expected, f"Incomplete fault coverage {len(visited)}/{len(expected)}")
    print(json.dumps({"pid": os.getpid(), "duration_seconds": round(time.monotonic() - start, 2),
                      "verified_cycles": rounds * 4, "verified_changes": rounds * 16,
                      "expired_confirmations_rejected": rounds * 4,
                      "verified_fault_recoveries": recoveries,
                      "unique_batch_fault_cases": len(visited),
                      "verified_post_failure_restores": recoveries * 2,
                      "retained_sessions": len(sessions), "events": counts}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", nargs="+", help=argparse.SUPPRESS)
    parser.add_argument("--minutes", type=int, default=0, help="Extra endurance time, 0 to 45 minutes")
    args = parser.parse_args()
    if not 0 <= args.minutes <= 45:
        parser.error("--minutes must be between 0 and 45")
    if args.probe:
        probe(args.probe)
        return
    compare()
    endurance(args.minutes)


if __name__ == "__main__":
    main()
