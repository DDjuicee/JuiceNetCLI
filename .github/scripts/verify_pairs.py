"""Independently check paired Cisco/Huawei scripts against both isolated JN-SIM-4 targets."""
import argparse
import json
import sys
from pathlib import Path

from juicenetcli import __version__
from juicenetcli.compare import compare_scripts

IOS, VRP = Path("ios"), Path("vrp")
TARGETS = ("cisco", "huawei")
INITIAL = frozenset((10, 20, 30))


def require(condition, case, number, vendor):
    if not condition:
        raise RuntimeError(f"Pair mismatch in {case} {number} on {vendor}")


def compare(vendor, a, b, *, preview, trunk):
    return compare_scripts(vendor, IOS, VRP, dry_run=preview, trunk=trunk, explain=True,
                           require_change=True, lab_inputs={str(IOS): a, str(VRP): b})


def access(vid, vendor):
    # Both input languages use their own interface numbering. VLAN 1 already exists.
    if vid == 1:
        result = compare(vendor, ["show vlan"], ["display vlan"], preview=False, trunk=False)
        require(result["same_state"] and not result["ok"] and result["reason"] == "no_net_change",
                "default", vid, vendor)
        return 1
    a = ["en", "conf t", f"vlan {vid}", "name First", "exit", "int Gi0/1", f"sw acc vlan {vid}"]
    b = ["sys", f"vlan {vid}", "name First", "quit", "int GE0/0/1", f"port default vlan {vid}"]
    for preview in (False, True):
        result = compare(vendor, a, b, preview=preview, trunk=False)
        require(result["ok"] and result["same_state"] and result["source_lines"] == []
                and all(result[key]["changes"] == 3 for key in TARGETS), "access", vid, vendor)
    different = compare(vendor, a, b[:-1], preview=False, trunk=False)
    expected = [{"resource": "port", "port": 1, "field": "access_vlan", "count": 1,
                 "cisco_line": 7, "huawei_line": None}]
    require(not different["ok"] and different["reason"] == "different_state" and
            different["source_lines"] == expected, "omission", vid, vendor)
    return 3


def vrp_trunk(desired):
    commands = ["sys", "int GE0/0/2"]
    for prefix, delta in (("", desired - INITIAL), ("undo ", INITIAL - desired)):
        if delta:
            commands.append(prefix + "port trunk allow-pass vlan " + " ".join(map(str, sorted(delta))))
    return commands


def trunk(mask, vendor):
    # Do not call the production range formatter or trunk delta planner.
    desired = {vid for bit, vid in enumerate((1, 10, 20, 30, 40)) if mask & (1 << bit)}
    excluded = []
    start = 1
    for vid in [*sorted(desired), 4095]:
        if vid > start:
            excluded.append(str(start) if vid == start + 1 else f"{start}-{vid-1}")
        start = vid + 1
    a = ["en", "conf t", "int Gi0/2", "sw tr al vl except " + ",".join(excluded)]
    same = compare(vendor, a, vrp_trunk(desired), preview=True, trunk=True)
    require(same["same_state"] and same["ok"] == (desired != INITIAL)
            and same["source_lines"] == [], "trunk", mask, vendor)
    other = desired ^ {40}
    b = vrp_trunk(other)
    different = compare(vendor, a, b, preview=True, trunk=True)
    expected = [{"resource": "port", "port": 2, "field": "allowed", "count": 1,
                 "cisco_line": 4 if desired != INITIAL else None, "huawei_line": len(b) if other != INITIAL else None}]
    require(not different["ok"] and different["reason"] == "different_state" and
            different["source_lines"] == expected, "trunk mutation", mask, vendor)
    return 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=int)
    parser.add_argument("total", type=int)
    args = parser.parse_args()
    i, count = args.index, args.total
    if not 0 <= i < count <= 32:
        parser.error("Expected a zero-based job index and a total of 1..32 jobs")

    def observe(event, _args):
        if event in {"subprocess.Popen", "socket.connect", "os.system", "os.exec", "os.spawn"}:
            raise RuntimeError("Unexpected process or network activity during a comparison")

    sys.addaudithook(observe)
    first, last = 1 + 4094 * i // count, 4094 * (i + 1) // count
    start, stop = 32 * i // count, 32 * (i + 1) // count
    access_pairs = sum(access(vid, target) for vid in range(first, last + 1) for target in TARGETS)
    trunk_pairs = sum(trunk(mask, target) for mask in range(start, stop) for target in TARGETS)
    print(json.dumps({"version": __version__, "access_pairs": access_pairs, "trunk_pairs": trunk_pairs,
                      "vid_first": first, "vid_last": last, "mask_first": start, "mask_last": stop - 1}))


if __name__ == "__main__":
    main()
