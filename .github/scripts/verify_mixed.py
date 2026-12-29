"""Reproducible mixed simulator operations with an independent state after every command."""
import argparse
import json
import random
import sys
import time
from collections import Counter
from contextlib import closing

from juicenetcli.audit import Journal
from juicenetcli.errors import Error
from juicenetcli.session import Session
from juicenetcli.simulator import Simulator

VLANS = (1, 10, 20, 30, 40)


def require(ok, case, step):
    if not ok:
        raise RuntimeError(f"Mixed recovery mismatch at case {case}, step {step}")


def change(rng, state, port, ios):
    kind = rng.randrange(10)
    vid = rng.choice(VLANS)
    value = rng.randrange(8)
    if kind == 0:
        state.hostname = "Lab" + str(value)
        return "", ("hostname " if ios else "sysname ") + state.hostname
    if kind == 1:
        vid = rng.choice(VLANS[1:])
        name = f"Group{vid}_{value}"
        state.vlans[vid] = name
        return f"vlan {vid}", "name " + name
    if kind == 2:
        state.ports[port + "1"].access_vlan = vid
        return "int " + port + "1", ("sw acc vlan " if ios else "port default vlan ") + str(vid)
    if kind == 3:
        interface = rng.choice((1, 2, 3))
        state.ports[port + str(interface)].description = f"Note{value}"
        return "int " + port + str(interface), f"description Note{value}"
    if kind == 4:
        p = state.ports[port + "3"]
        p.address = f"198.51.100.{value+1}/24"
        return "int " + port + "3", f"ip address 198.51.100.{value+1} " + ("255.255.255.0" if ios else "24")
    if kind == 5:
        p = state.ports[port + "1"]
        p.enabled = not p.enabled
        return "int " + port + "1", (("no " if ios else "undo ") if p.enabled else "") + "shutdown"
    p = state.ports[port + "2"]
    scope = "int " + port + "2"
    if kind == 6 and p.allowed:
        p.native = rng.choice(sorted(p.allowed))
        return scope, ("sw tr nat vlan " if ios else "port trunk pvid vlan ") + str(p.native)
    members = sorted(rng.sample(VLANS, rng.randrange(1, 6)))
    if ios and kind == 7:
        p.allowed = frozenset(members)
        return scope, "sw tr al vl " + ",".join(map(str, members))
    add = kind % 2 == 0
    p.allowed = p.allowed.union(members) if add else p.allowed.difference(members)
    if ios:
        return scope, "sw tr al vl " + ("add " if add else "remove ") + ",".join(map(str, members))
    return scope, ("" if add else "undo ") + "port trunk allow-pass vlan " + " ".join(map(str, members))


def exercise(case, steps, counts):
    rng = random.Random(case)
    target = "cisco" if case % 2 == 0 else "huawei"
    port = "GigabitEthernet" + ("0/" if target == "cisco" else "0/0/")
    lab = Simulator(target, trunk=True)
    original = lab.snapshot()
    current, stack = original, []
    with closing(Journal()) as db:
        s = Session(lab, manual=True, journal=db)
        s.run(":checkpoint")
        for step in range(steps):
            ios = bool(rng.getrandbits(1))
            s.run(":syntax cisco" if ios else ":syntax huawei")
            policy = rng.randrange(10)
            trace_size = len(lab.trace)
            if policy == 0 and stack:
                s.run(":rollback preview")
                require(len(lab.trace) == trace_size and lab.snapshot() == current, case, step)
                s.run(":rollback")
                current = stack.pop()
                counts["undos"] += 1
            else:
                proposed = current.clone()
                scope, cmd = change(rng, proposed, port, ios)
                for part in (("en", "conf t") if ios else ("sys",)):
                    s.run(part)
                if scope:
                    s.run(scope)
                s.run(cmd)
                require(len(lab.trace) == trace_size and lab.snapshot() == current, case, step)
                require(s.last is not None and s.last.after == proposed, case, step)
                require((s.pending is None) == (proposed == current), case, step)
                if proposed == current:
                    counts["no_ops"] += 1
                elif policy == 1:
                    s.run(":discard")
                    counts["discards"] += 1
                elif policy == 2:
                    number = len(s.pending.steps)
                    s.run(f":fault fail:{number}")
                    try:
                        s.run(":apply " + s.code)
                    except Error as error:
                        expected = "not needed" if number == 1 else "verified"
                        require(error.d.error_code == "E5002" and error.d.rollback_state == expected, case, step)
                    else:
                        raise RuntimeError(f"Missed fault at case {case}, step {step}")
                    counts["compensations" if number > 1 else "rejections"] += 1
                else:
                    s.run(":apply " + s.code)
                    s.run(":verify")
                    stack.append(current)
                    current = proposed
                    counts["changes"] += 1
            require(lab.snapshot() == current and not s.blocked and not s.pending and not lab.fault, case, step)
            require(len(s.undos) == s.point.depth == len(stack), case, step)
        if stack:
            before = list(lab.trace)
            s.run(":restore preview")
            require(lab.snapshot() == current and before == lab.trace and s.point.ticket, case, steps)
            s.run(":restore " + s.point.ticket)
            s.run(":verify")
            counts["restores"] += 1
        require(lab.snapshot() == original and not s.blocked and not s.point.depth and not s.undos, case, steps)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--first", type=int, default=0)
    parser.add_argument("--cases", type=int, default=32)
    parser.add_argument("--minutes", type=int, default=0)
    args = parser.parse_args()
    if not (0 <= args.first and 1 <= args.cases <= 1000 and 0 <= args.minutes <= 40):
        parser.error("Invalid first index, number of cases or duration")

    def observe(event, _args):
        if event in {"subprocess.Popen", "socket.connect", "os.system", "os.exec", "os.spawn"}:
            raise RuntimeError("Unexpected process or network activity during mixed recovery")

    sys.addaudithook(observe)
    counts = Counter()
    start = time.monotonic()
    done = 0
    next_report = start + 60
    while done < args.cases or time.monotonic() - start < args.minutes * 60:
        case = args.first + done
        try:
            exercise(case, 24, counts)
        except Exception:
            print("Reproduce with --first", case, "--cases 1", flush=True)
            raise
        done += 1
        now = time.monotonic()
        if args.minutes and now >= next_report:
            print(json.dumps({"completed_cases": done, "through": case, "operations": done * 24,
                              "seconds": round(now - start, 2), **counts}), file=sys.stderr, flush=True)
            next_report += 60
    require(sum(counts.values()) - counts["restores"] == done * 24, case, 24)
    print(json.dumps({"mixed_cases": done, "first": args.first, "last": case, "operations": done * 24,
                      "seconds": round(time.monotonic() - start, 2), **counts}), flush=True)


if __name__ == "__main__":
    main()
