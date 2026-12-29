"""Check independent CLI scripts in disposable simulators with no transcript output."""
from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Literal

from . import __version__, preview
from .audit import Journal
from .errors import CODES, Error, invalid_script_line
from .model import ALL, State, Vendor
from .script_review import Review, event, show_events
from .session import Session
from .simulator import Simulator
from .sweep import require

MAX_FILES = 32
MAX_BYTES = 256 * 1024
MAX_COMMANDS = 512
ALLOWED = frozenset((
    ":exit", ":verify", ":plan", ":diff", ":rollback", ":rollback preview", ":route-impact",
    ":compatibility", ":capabilities", ":device info", ":discard", ":alternative", *preview.COMMANDS,
))


def _read(path: Path) -> list[str]:
    if not path.is_file():
        raise Error("E1005")
    with path.open("rb") as source:
        data = source.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise Error("E1003")
    # Match text-mode universal newlines. Do not reinterpret a Unicode separator as another command.
    return data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n").split("\n")


LabInputs = dict[str, list[str] | str]


def read_lab_inputs(*paths: Path) -> LabInputs:
    """Use the same contents and read failures on both targets, even if a file changes."""
    result: LabInputs = {}
    for path in paths:
        # WindowsPath equality folds case even in a case-sensitive directory.
        # Do not silently substitute the first script for another spelling.
        key = str(path)
        if key in result:
            continue
        try:
            result[key] = _read(path)
        except Error as exc:
            result[key] = exc.d.error_code
        except (OSError, UnicodeError):
            result[key] = "E1005"
        except Exception:  # noqa: BLE001 - Isolate unexpected read errors without exposing file details.
            result[key] = "E9000"
    return result


Observer = Callable[[int, State], None]


def _check(session: Session, lines: list[str], report: dict, observe: Observer | None = None) -> None:
    review = Review(report["events"]) if "events" in report else None
    for number, line in enumerate(lines, 1):
        if invalid_script_line(line):
            report["line"] = number
            raise Error("E1003")
        cmd = line.strip()
        if not cmd or cmd.startswith("#"):
            continue
        report["line"] = number
        if report["commands"] >= MAX_COMMANDS or len(line) > 1024:
            raise Error("E1003")
        if session.closed:
            raise Error("E1002")
        if cmd.endswith("?") or cmd.startswith(":") and cmd not in ALLOWED:
            raise Error("E7002")
        before = session.last
        had_preview = session.preview is not None
        session.run(line)
        if review is not None:
            review.record(number, cmd, session, before, had_preview)
        if observe is not None:
            observe(number, session.effective())
        report["commands"] += 1
        if cmd == ":rollback":
            report["rollbacks"] += 1
        plan = session.last
        if plan is None or plan is before:
            continue
        if plan.steps and plan.risk == "high":
            report["high_risk_lines"].append(number)
        if session.pending:
            # Never generate confirmation input or accept a human approval on a file's behalf.
            raise Error("E7003")
        if plan.steps:
            report["changes"] += 1
            report["steps"] += len(plan.steps)
        else:
            report["no_ops"] += 1
    if not report["commands"]:
        raise Error("E1003")
    report["line"] = None


def inspect_run(path: Path, index: int, vendor: Vendor, syntax: str, *,
                trunk=False, dry_run=False, observe: Observer | None = None,
                lab_inputs: LabInputs | None = None, explain: bool = False) -> tuple[dict, State | None]:
    result = {"file": index, "ok": False, "line": None, "error_code": None, "commands": 0,
              "changes": 0, "steps": 0, "no_ops": 0, "rollbacks": 0, "high_risk_lines": []}
    if explain:
        result["events"] = []
    try:
        lines = _read(path) if lab_inputs is None else lab_inputs[str(path)]
        if isinstance(lines, str):
            raise Error(lines)
        with closing(Journal()) as journal:
            device = Simulator(vendor, trunk=trunk, paired_ports=lab_inputs is not None)
            session = Session(device, syntax, journal=journal, dry_run=dry_run)
            _check(session, lines, result, observe)
            final = session.effective()
    except Error as exc:
        result["error_code"] = exc.d.error_code
        if explain and result["line"] and exc.d.risk_level == "high":
            result["events"].append(event(result["line"], "configuration", "blocked", risk="high"))
    except (OSError, UnicodeError):
        result["error_code"] = "E1005"
    except Exception:  # noqa: BLE001 - Never return script text, paths, prompts or exception content.
        result["error_code"] = "E9000"
    else:
        result["ok"] = True
        return result, final
    return result, None


def _lesson_inputs() -> LabInputs:
    common = ["# JN-SIM-4 only. Preview this example with --vendor both --syntax cisco --dry-run.",
              "enable", "configure terminal", "vlan 10", "exit", "interface Gi0/1", "switchport mode trunk"]
    native = "switchport trunk native vlan 10"
    allow = "switchport trunk allowed vlan add 10"
    return {"before.jncli": [*common, native], "after.jncli": [*common, allow, native]}


def preflight_demo(lang: str) -> int:
    """Prove the rejection and the corrected previews before reporting success."""
    inputs = _lesson_inputs()
    for vendor, name in (("cisco", "GigabitEthernet0/1"), ("huawei", "GigabitEthernet0/0/1")):
        for index, path in enumerate(inputs, 1):
            snapshots: dict[int, State] = {}
            report, state = inspect_run(Path(path), index, vendor, "cisco", dry_run=True,
                                        lab_inputs=inputs, explain=True, observe=snapshots.__setitem__)
            if not report["ok"] and report["error_code"] != "E3004":
                raise Error(report["error_code"] or "E6001")
            initial = snapshots[7].ports.get(name) if 7 in snapshots else None
            require(initial is not None and initial.mode == "trunk" and initial.native == 1
                    and initial.allowed == (ALL if vendor == "cisco" else {1}))
            if vendor == "huawei" and index == 1:
                require(not report["ok"] and state is None and report["error_code"] == "E3004"
                        and report["line"] == 8)
                continue
            if not report["ok"] or state is None:
                raise Error("E6001")
            port = state.ports.get(name)
            require(port is not None and port.mode == "trunk" and port.native == 10 and 10 in state.vlans
                    and port.allowed == (ALL if vendor == "cisco" else {1, 10}))
            events = report["events"]
            require(bool(events) and events[-1]["status"] == "preview" and events[-1]["change"] == "native"
                    and events[-1]["line"] == 7 + index)
            if index == 2:
                require(len(events) >= 2 and events[-2]["line"] == 8
                        and events[-2]["status"] == ("unchanged" if vendor == "cisco" else "preview"))
    zh = lang == "zh"
    print("1/3  在两个模拟器上预演同一份脚本，把端口 1 的默认 VLAN 设为 10。" if zh else
          "1/3  Preview one script on both simulators to set port 1's native VLAN to 10.")
    print("2/3  思科模拟器已放行 VLAN 10，预演通过。华为模拟器只放行了 VLAN 1，第 8 行被阻止（E3004）。" if zh else
          "2/3  Cisco allows VLAN 10 and passes. Huawei allows only VLAN 1 and blocks line 8 (E3004).")
    print("3/3  在设置默认 VLAN 前，先加入这一行。" if zh else
          "3/3  Insert this line before setting the native VLAN.")
    print("     switchport trunk allowed vlan add 10")
    print("思科模拟器无需变更，华为模拟器预演放行了 VLAN 10。" if zh else
          "Cisco needs no change on this line. The Huawei preview adds VLAN 10.")
    print("2/2 个目标通过预演，全程没有写入。" if zh else "2/2 targets passed preflight. No writes.")
    return 0


def inspect_script(path: Path, index: int, vendor: Vendor, syntax: str, *, trunk=False, dry_run=False,
                   require_change=False, explain=False, lab_inputs: LabInputs | None = None) -> dict:
    report, final = inspect_run(path, index, vendor, syntax, trunk=trunk, dry_run=dry_run, explain=explain,
                                lab_inputs=lab_inputs)
    if require_change:
        if final is None:
            report.update(changed_from_start=None, reason="script_failed")
        else:
            changed = final != Simulator(vendor, trunk=trunk, paired_ports=lab_inputs is not None).snapshot()
            report.update(changed_from_start=changed, ok=changed, reason=None if changed else "no_net_change")
    return report


def _target_report(paths: list[Path], vendor: Vendor, syntax: str, *, trunk: bool, dry_run: bool,
                   require_change: bool, explain: bool, inputs: LabInputs | None) -> dict:
    results = [inspect_script(path, index, vendor, syntax, trunk=trunk, dry_run=dry_run,
                              require_change=require_change, explain=explain, lab_inputs=inputs)
               for index, path in enumerate(paths, 1)]
    passed = sum(row["ok"] for row in results)
    report = {"schema_version": 1, "version": __version__, "mode": "offline",
              "vendor": vendor, "syntax": vendor if syntax == "native" else syntax,
              "trunk": trunk, "dry_run": dry_run, "ok": passed == len(paths), "passed": passed,
              "total": len(paths), "files": results}
    if require_change:
        report["require_change"] = True
    return report


def _show_target(report: dict, zh: bool) -> None:
    dry_run = report["dry_run"]
    title = ("离线脚本检查" if zh else "Offline script check") + (" · DRY-RUN" if dry_run else " · SIM")
    print(f"{title} · {report['passed']}/{report['total']}")
    for row in report["files"]:
        index, line, code = row["file"], row["line"], row["error_code"]
        prefix = f"文件 {index}" if zh else f"File {index}"
        if line:
            prefix += f" · 第 {line} 行" if zh else f" · line {line}"
        if code:
            print(f"{prefix} · {code} · {CODES[code][0 if zh else 1]}")
            if code == "E7003":
                print("  需要交互确认。可用 --dry-run 预演。" if zh else
                      "  Interactive confirmation required. Preview with --dry-run.")
        elif row.get("reason") == "no_net_change":
            print(prefix + (" · 未通过，最终状态与初始状态相同" if zh else " · Failed. No net change."))
        elif zh:
            print(f"{prefix} · 通过 · 变更 {row['changes']} · 无需变更 {row['no_ops']} · 撤销 {row['rollbacks']}")
        else:
            print(f"{prefix} · OK · changes {row['changes']} · no-ops {row['no_ops']} · undos {row['rollbacks']}")
        if row["high_risk_lines"]:
            print(("  高风险行 " if zh else "  High risk on lines ") + ", ".join(map(str, row["high_risk_lines"])))
        if "events" in row:
            show_events(row["events"], zh)


def run_preflight(paths: list[Path], vendor: Vendor | Literal["both"], syntax: str, *, trunk: bool, dry_run: bool,
                  lang: str, as_json: bool, require_change: bool = False, explain: bool = False) -> int:
    both = vendor == "both"
    if not 1 <= len(paths) <= MAX_FILES or (both and syntax not in ("cisco", "huawei")):
        raise Error("E1003")
    inputs = read_lab_inputs(*paths) if both else None
    targets = [_target_report(paths, target, syntax, trunk=trunk, dry_run=dry_run,
                              require_change=require_change, explain=explain, inputs=inputs)
               for target in (("cisco", "huawei") if both else (vendor,))]
    if both:
        # Equal per-target totals may refer to disjoint sets of passing scripts.
        left, right = targets
        passed = sum(a["ok"] and b["ok"] for a, b in zip(left["files"], right["files"], strict=True))
        report = {"schema_version": 1, "version": __version__, "mode": "offline", "vendor": "both",
                  "syntax": syntax, "port_mapping": "JN-SIM-4", "trunk": trunk, "dry_run": dry_run,
                  "require_change": require_change, "targets": targets, "ok": passed == len(paths),
                  "passed": passed, "total": len(paths)}
    else:
        report = targets[0]
    if as_json:
        print(json.dumps(report, sort_keys=True))
    elif both:
        zh = lang == "zh"
        for target in targets:
            print("JN-SIM-4 · " + target["vendor"])
            _show_target(target, zh)
        label = "两个目标均通过的脚本" if zh else "Scripts passing on both targets"
        print(f"{label} · {passed}/{len(paths)}")
        print("仅检查各自能否通过，未比对配置。" if zh else "Final configurations were not compared.")
    else:
        _show_target(report, lang == "zh")
    return 0 if report["ok"] else 1
