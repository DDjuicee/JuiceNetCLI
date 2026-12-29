"""Compare final states of two isolated command sessions on the same simulated target."""
import json
from dataclasses import fields
from pathlib import Path

from . import __version__
from .model import Port, State, Vendor
from .preflight import inspect_run
from .simulator import Simulator


def _differences(left: State, right: State) -> dict:
    """Include stable positions and field names, never addresses or user-supplied values."""
    ports = []
    for index, name in enumerate(sorted(left.ports.keys() | right.ports.keys()), 1):
        a, b = left.ports.get(name), right.ports.get(name)
        if a is None or b is None:
            changed = ["presence"]
        else:
            changed = [f.name for f in fields(Port) if getattr(a, f.name) != getattr(b, f.name)]
        if changed:
            ports.append({"index": index, "fields": changed})
    return {
        "hostname": left.hostname != right.hostname,
        "vlans": sum(left.vlans.get(k) != right.vlans.get(k) for k in left.vlans.keys() | right.vlans.keys()),
        "ports": ports,
        "routes": len(left.routes ^ right.routes),
    }


def compare_scripts(vendor: Vendor, cisco: Path, huawei: Path, *, trunk: bool = False,
                    dry_run: bool = False, require_change: bool = False) -> dict:
    baseline = Simulator(vendor, trunk=trunk).snapshot()
    ios, left = inspect_run(cisco, 1, vendor, "cisco", trunk=trunk, dry_run=dry_run)
    vrp, right = inspect_run(huawei, 2, vendor, "huawei", trunk=trunk, dry_run=dry_run)
    result = {
        "schema_version": 1, "version": __version__, "mode": "offline", "vendor": vendor,
        "dry_run": dry_run, "trunk": trunk, "require_change": require_change,
        "cisco": ios, "huawei": vrp, "ok": False, "same_state": None, "differences": None,
        "reason": "script_failed",
    }
    for report, state in ((ios, left), (vrp, right)):
        report["changed_from_start"] = state != baseline if state is not None else None
    if left is None or right is None or not (ios["ok"] and vrp["ok"]):
        return result
    result["same_state"] = left == right
    result["differences"] = _differences(left, right)
    if left != right:
        result["reason"] = "different_state"
    elif require_change and left == baseline:
        result["reason"] = "no_net_change"
    else:
        result.update(ok=True, reason=None)
    return result


def _summary(report: dict, zh: bool) -> None:
    target = report["vendor"]
    label = "累计预演" if report["dry_run"] else "模拟回读"
    mode = label if zh else ("dry run" if report["dry_run"] else "simulation")
    print(("双向脚本比对" if zh else "Compare scripts") + f" · {target} · {mode}")
    for key, title in (("cisco", "Cisco IOS"), ("huawei", "Huawei VRP")):
        row = report[key]
        if row["ok"]:
            status = ("与初始状态不同" if zh else "changed") if row["changed_from_start"] else (
                "与初始状态一致" if zh else "unchanged")
            print(f"{title} · {status} · {row['commands']} " + ("条命令" if zh else "commands"))
        else:
            line = row["line"]
            pos = (f"第 {line} 行" if zh else f"line {line}") if line else ("文件" if zh else "file")
            print(f"{title} · {pos} · {row['error_code']}")
        if row["high_risk_lines"]:
            print(("  高风险行 " if zh else "  High-risk lines ") +
                  ", ".join(map(str, row["high_risk_lines"])))
    if report["reason"] == "script_failed":
        print("至少一份脚本未通过，未比对配置。" if zh else "Script failed. No comparison performed.")
    elif report["reason"] == "no_net_change":
        print("两份脚本均未改变最终状态，未满足变更要求。" if zh else "A net change was required but none was found.")
    elif report["same_state"]:
        print("两份脚本的最终配置相同。" if zh else "Both scripts produced the same final configuration.")
    else:
        print("两份脚本的最终配置不同。" if zh else "Final configurations differ.")
        changes = report["differences"]
        if changes["hostname"]:
            print("  设备名不同" if zh else "  Hostname differs")
        for key, label in (("vlans", "有差异的 VLAN 数"), ("routes", "仅出现在一侧的路由数")):
            if changes[key]:
                print(f"  {label if zh else key} · {changes[key]}")
        for port in changes["ports"]:
            print(("  端口 " if zh else "  Port ") + str(port["index"]) + " · " + ", ".join(port["fields"]))


def run_comparison(vendor: Vendor, cisco: Path, huawei: Path, *, trunk: bool, dry_run: bool,
                   require_change: bool, as_json: bool, lang: str) -> int:
    report = compare_scripts(vendor, cisco, huawei, trunk=trunk, dry_run=dry_run, require_change=require_change)
    if as_json:
        print(json.dumps(report, sort_keys=True))
    else:
        _summary(report, lang == "zh")
    return 0 if report["ok"] else 1
