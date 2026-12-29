"""Compare final states of two isolated command sessions on the same simulated target."""
import json
from collections import Counter
from collections.abc import Iterator
from dataclasses import fields
from pathlib import Path
from typing import Literal

from . import __version__
from .model import Port, State, Vendor
from .preflight import LabInputs, inspect_run, read_lab_inputs
from .simulator import Simulator


def _port_fields(a: Port | None, b: Port | None) -> list[str]:
    if a is None or b is None:
        return ["presence"]
    return [f.name for f in fields(Port) if getattr(a, f.name) != getattr(b, f.name)]


# Object identities stay internal. A report can contain only stable categories, ordinals and counts.
Key = tuple[str, object, str]


def _changed(left: State, right: State) -> Iterator[Key]:
    if left.hostname != right.hostname:
        yield "hostname", None, ""
    for name in sorted(left.ports.keys() | right.ports.keys()):
        for field in _port_fields(left.ports.get(name), right.ports.get(name)):
            yield "port", name, field
    for vid in sorted(left.vlans.keys() | right.vlans.keys()):
        if left.vlans.get(vid) != right.vlans.get(vid):
            yield "vlan", vid, ""
    for route in sorted(left.routes ^ right.routes):
        yield "route", route, ""


class _Origins:
    """Keep a single previous snapshot and the last effective change for each field."""

    def __init__(self, baseline: State):
        self.previous = baseline
        self.lines: dict[Key, int] = {}

    def record(self, number: int, state: State) -> None:
        if state != self.previous:
            for key in _changed(self.previous, state):
                self.lines[key] = number
            self.previous = state.clone()


def _explain(left: State, right: State, ios: _Origins, vrp: _Origins) -> list[dict]:
    ordinals = {name: i for i, name in enumerate(sorted(left.ports.keys() | right.ports.keys()), 1)}
    grouped = Counter()
    for key in _changed(left, right):
        kind, identity, field = key
        index = ordinals[identity] if kind == "port" else None
        grouped[kind, index, field, ios.lines.get(key), vrp.lines.get(key)] += 1
    return [
        {"resource": kind, "port": index, "field": field or None, "cisco_line": a,
         "huawei_line": b, "count": count}
        for (kind, index, field, a, b), count in grouped.items()
    ]


def _differences(left: State, right: State) -> dict:
    """Include stable positions and field names, never addresses or user-supplied values."""
    ports = []
    for index, name in enumerate(sorted(left.ports.keys() | right.ports.keys()), 1):
        changed = _port_fields(left.ports.get(name), right.ports.get(name))
        if changed:
            ports.append({"index": index, "fields": changed})
    return {
        "hostname": left.hostname != right.hostname,
        "vlans": sum(left.vlans.get(k) != right.vlans.get(k) for k in left.vlans.keys() | right.vlans.keys()),
        "ports": ports,
        "routes": len(left.routes ^ right.routes),
    }


def compare_scripts(vendor: Vendor, cisco: Path, huawei: Path, *, trunk: bool = False,
                    dry_run: bool = False, require_change: bool = False, explain: bool = False,
                    lab_inputs: LabInputs | None = None) -> dict:
    baseline = Simulator(vendor, trunk=trunk).snapshot()
    a, b = _Origins(baseline), _Origins(baseline)
    ios, left = inspect_run(cisco, 1, vendor, "cisco", trunk=trunk, dry_run=dry_run,
                            observe=a.record if explain else None, lab_inputs=lab_inputs)
    vrp, right = inspect_run(huawei, 2, vendor, "huawei", trunk=trunk, dry_run=dry_run,
                             observe=b.record if explain else None, lab_inputs=lab_inputs)
    result = {
        "schema_version": 1, "version": __version__, "mode": "offline", "vendor": vendor,
        "dry_run": dry_run, "trunk": trunk, "require_change": require_change,
        "cisco": ios, "huawei": vrp, "ok": False, "same_state": None, "differences": None,
        "reason": "script_failed",
    }
    if explain:
        result["source_lines"] = None
    for report, state in ((ios, left), (vrp, right)):
        report["changed_from_start"] = state != baseline if state is not None else None
    if left is None or right is None or not (ios["ok"] and vrp["ok"]):
        return result
    result["same_state"] = left == right
    result["differences"] = _differences(left, right)
    if explain:
        result["source_lines"] = _explain(left, right, a, b)
    if left != right:
        result["reason"] = "different_state"
    elif require_change and left == baseline:
        result["reason"] = "no_net_change"
    else:
        result.update(ok=True, reason=None)
    return result


def _origin_summary(rows: list[dict], zh: bool) -> None:
    def position(number):
        if number is None:
            return "未改动" if zh else "unchanged"
        return f"第 {number} 行" if zh else f"line {number}"

    labels = {"hostname": "设备名", "port": "端口", "vlan": "VLAN", "route": "路由"}
    print("各项最后一次变化" if zh else "Last effective changes")
    for row in rows:
        label = labels[row["resource"]] if zh else row["resource"]
        if row["port"] is not None:
            label += f" {row['port']} · {row['field']}"
        if row["count"] > 1:
            label += f" × {row['count']}"
        print(f"  {label} · Cisco {position(row['cisco_line'])} · Huawei {position(row['huawei_line'])}")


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
        if report.get("source_lines"):
            _origin_summary(report["source_lines"], zh)


def run_comparison(vendor: Vendor | Literal["both"], cisco: Path, huawei: Path, *, trunk: bool, dry_run: bool,
                   require_change: bool, as_json: bool, lang: str, explain: bool = False) -> int:
    if vendor == "both":
        inputs = read_lab_inputs(cisco, huawei)
        targets = [compare_scripts(target, cisco, huawei, trunk=trunk, dry_run=dry_run,
                                   require_change=require_change, explain=explain, lab_inputs=inputs)
                   for target in ("cisco", "huawei")]
        report = {"schema_version": 1, "version": __version__, "mode": "offline", "vendor": "both",
                  "port_mapping": "JN-SIM-4", "ok": all(t["ok"] for t in targets), "targets": targets}
    else:
        report = compare_scripts(vendor, cisco, huawei, trunk=trunk, dry_run=dry_run,
                                 require_change=require_change, explain=explain)
    if as_json:
        print(json.dumps(report, sort_keys=True))
    elif vendor == "both":
        zh = lang == "zh"
        print("JN-SIM-4 · 仅按模拟器端口序号对应" if zh else "JN-SIM-4 · Simulation port numbers only")
        for target in report["targets"]:
            _summary(target, zh)
        passed = sum(t["ok"] for t in report["targets"])
        print(f"{passed}/2 " + ("个目标通过" if zh else "targets passed"))
    else:
        _summary(report, lang == "zh")
    return 0 if report["ok"] else 1
