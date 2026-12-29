"""Small offline checks for a source archive or installed distribution."""
import json
from contextlib import closing
from typing import NamedTuple

from . import __version__
from .audit import Journal
from .errors import Error
from .model import vlan_text
from .route_check import check_routes
from .session import Session
from .simulator import Simulator
from .sweep import deny, require
from .trunk_check import check_trunks
from .vlan_check import check_failures, check_range


def _vlan_table(s: Session, query: str, expected: list[list[str]]) -> None:
    for output in (s.run(query), s.run(":raw")):
        rows = [line.split() for line in output.splitlines() if line.lstrip()[:1].isdigit()]
        require(rows == expected)


def _translation(log: Journal, target: str) -> None:
    ios = target == "cisco"
    device = Simulator(target)
    original = device.snapshot()
    s = Session(device, "huawei" if ios else "cisco", journal=log)
    steps = (("system-view", "vlan 20", "quit", "interface Gi0/1", "port default vlan 20")
             if ios else ("enable", "configure terminal", "vlan 20", "exit", "interface GE0/0/1",
                          "switchport access vlan 20"))
    for cmd in steps:
        s.run(cmd)
    s.run(":verify")
    expected = "switchport access vlan 20" if ios else "port default vlan 20"
    port = "GigabitEthernet0/1" if ios else "GigabitEthernet0/0/1"
    require(device.trace == ["vlan 20", expected] and device.snapshot().ports[port].access_vlan == 20)
    query = "display vlan" if ios else "do show vlan"
    other = port[:-1] + "2"
    default = ["1", "default", port + ",", other]
    _vlan_table(s, query, [["1", "default", other], ["20", "-", port]])
    for rows in ([default, ["20", "-"]], [default]):
        s.run(":rollback")
        s.run(":verify")
        if not ios:
            s.run("enable")
        _vlan_table(s, "display vlan" if ios else "show vlan", rows)
    require(device.snapshot() == original and not s.undos)


def _preview(log: Journal) -> None:
    device = Simulator("huawei", trunk=True)
    original = device.snapshot()
    s = Session(device, "cisco", dry_run=True, journal=log)
    for cmd in ("en", "conf t", "hostname Lab", "int GE0/0/2", "sw tr al vl 10,40"):
        s.run(cmd)
    report = s.run(":preview")
    require("Lab" in report and "10,20,30 → 10,40" in report)
    require("allowed 10,40" in s.run(":preview ports") and "allowed 10,20,30" in s.run("do show interfaces"))
    s.run(":discard")
    require(s.preview is None and not device.trace and device.snapshot() == original)


class RecoveryExample(NamedTuple):
    before: str
    proposed: str
    after: str
    commands: tuple[str, str, str]


def _recovery(log: Journal) -> RecoveryExample:
    device = Simulator("huawei", trunk=True)
    original = device.snapshot()
    setup = ("en", "conf t", "int GE0/0/2")
    request = "switchport trunk allowed vlan 10,40"
    preview = Session(device, "cisco", dry_run=True, journal=log)
    for cmd in (*setup, request):
        preview.run(cmd)
    port = preview.ctx.target
    before = vlan_text(original.ports[port].allowed)
    proposed = vlan_text(preview.effective().ports[port].allowed)
    require((before, proposed) == ("10,20,30", "10,40"))
    require("allowed " + proposed in preview.run(":preview ports"))
    require("allowed " + before in preview.run("do show interfaces"))
    preview.run(":discard")
    require(preview.preview is None and device.snapshot() == original and not device.trace)
    s = Session(device, "cisco", journal=log)
    for cmd in (*setup, ":fault fail:2", request):
        s.run(cmd)
    require(s.pending is not None and not device.trace)
    try:
        s.run(":apply " + s.code)
    except Error as exc:
        # Preserve the original diagnostic if compensation failed or could not be verified.
        if (exc.d.error_code, exc.d.configuration_state, exc.d.rollback_state) != ("E5002", "restored", "verified"):
            raise
    else:
        raise Error("E6001")
    require(device.trace == ["port trunk allow-pass vlan 40", "undo port trunk allow-pass vlan 20 30",
                              "undo port trunk allow-pass vlan 40"])
    restored = device.snapshot()
    require(restored == original and not s.blocked and not s.undos and not s.pending)
    after = vlan_text(restored.ports[port].allowed)
    require("allowed " + after in s.run("do show interfaces"))
    first, second, undo = device.trace
    return RecoveryExample(before, proposed, after, (first, second, undo))


def recovery_demo(lang: str, log: Journal) -> int:
    """Only describe an outcome after the simulator's full state was verified."""
    zh = lang == "zh"
    print("故障恢复演示 · 全程离线，不连接真实设备。" if zh else
          "Recovery demo · Offline simulation only.")
    result = _recovery(log)
    first, second, undo = result.commands
    if zh:
        print("\n1/3  先预演。这个端口允许多个网络分组通过。")
        print(f"     原有 VLAN   {result.before}    计划改为   {result.proposed}")
        print("     思科命令   switchport trunk allowed vlan 10,40")
        print("     预演后回读，端口没有改变。")
        print("\n2/3  在华为模拟器中故意让第二条命令失败。")
        print(f"     已允许 VLAN 40      {first}")
        print(f"     移除 20 和 30 失败   {second}")
        print("\n3/3  自动撤销第一条命令，再回读整个模拟器。")
        print(f"     撤销新增的 40       {undo}")
        print(f"     回读 VLAN   {result.after}    已恢复原状，完整状态核对通过。")
    else:
        print("\n1/3  Preview a trunk change without modifying the port.")
        print(f"     VLANs before   {result.before}    Proposed   {result.proposed}")
        print("     Cisco input    switchport trunk allowed vlan 10,40")
        print("\n2/3  Simulate a failure on the second Huawei command.")
        print(f"     Added VLAN 40         {first}")
        print(f"     Removal failed        {second}")
        print("\n3/3  Undo the first command and verify the whole simulator.")
        print(f"     Removed VLAN 40       {undo}")
        print(f"     VLANs after   {result.after}    Original state restored and verified.")
    return 0


def _routes(log: Journal) -> None:
    s = Session(Simulator("cisco"), "huawei", journal=log)
    for cmd in ("system-view", "int Gi0/3", "ip address 198.51.100.1 24", "quit",
                "ip route-static 203.0.113.0 24 198.51.100.2", "int Gi0/3"):
        s.run(cmd)
    require("203.0.113.0/24 via 198.51.100.2" in s.run(":route-impact"))
    deny(s, "shutdown", "E3004")


def _management(log: Journal) -> None:
    s = Session(Simulator("huawei"), "cisco", journal=log)
    for cmd in ("en", "conf t", "int GE0/0/4"):
        s.run(cmd)
    deny(s, "shutdown", "E7002")
    deny(s, "no ip address", "E7002")


CHECKS = (
    ("cisco_to_huawei", "思科命令操作华为，撤销后核对原状", "Cisco to Huawei and undo", lambda j: _translation(j, "huawei")),
    ("huawei_to_cisco", "华为命令操作思科，撤销后核对原状", "Huawei to Cisco and undo", lambda j: _translation(j, "cisco")),
    ("preview", "预演不改变原配置", "Dry-run isolation", _preview),
    ("recovery", "故障恢复，第二步失败后撤销第一步", "Fault recovery after a partial change", _recovery),
    ("route_guard", "拦住会影响静态路由的关口操作", "Static route protection", _routes),
    ("management_guard", "禁止修改管理端口", "Management port protection", _management),
)


def basic_checks(lang: str, *, quiet: bool) -> list[dict]:
    zh = lang == "zh"
    results = []
    for key, chinese, english, check in CHECKS:
        code = None
        try:
            with closing(Journal()) as journal:
                check(journal)
        except Error as exc:
            code = exc.d.error_code
        except Exception:  # noqa: BLE001 - Isolate each check and keep paths and exception text out of reports.
            code = "E9000"
        results.append({"id": key, "ok": code is None, "error_code": code})
        if not quiet:
            status = ("失败" if zh else "FAIL") + " " + code if code else ("通过" if zh else "PASS")
            print(f"  [{status}] {chinese if zh else english}")
    return results


def run_checks(lang: str, *, as_json: bool = False, vlan_range: tuple[int, int] | None = None,
               trunk_range: tuple[int, int] | None = None, route_range: tuple[int, int] | None = None,
               failure_range: tuple[int, int] | None = None) -> int:
    zh = lang == "zh"
    if not as_json:
        print(f"JuiceNetCLI {__version__} · " + ("离线自检，未连接真实设备" if zh else "Offline simulator checks"))
    results = basic_checks(lang, quiet=as_json)
    count = sum(item["ok"] for item in results)
    passed = count == len(results)
    report = {"version": __version__, "scope": "simulation", "ok": passed, "checks": results}
    for key, label, bounds, run in (("vlan", "VLAN", vlan_range, check_range),
                                    ("trunk", "Trunk", trunk_range, check_trunks),
                                    ("route", "IPv4", route_range, check_routes),
                                    ("failure", "故障恢复" if zh else "Recovery", failure_range, check_failures)):
        if bounds is None:
            continue
        extra = run(*bounds, quiet=as_json)
        report[key + "_range"] = extra
        passed = passed and extra["passed"] == extra["expected"]
        report["ok"] = passed
        if not as_json:
            print(f"{label} {extra['first']}–{extra['last']}   {extra['passed']}/{extra['expected']}")
            if failure := extra["failure"]:
                number = failure[{"vlan": "vlan", "trunk": "case", "route": "prefix", "failure": "step"}[key]]
                print(f"{failure['error_code']} · {label} {number} · {failure['syntax']} → {failure['target']}")
                if key == "trunk":
                    print(f"  {failure['original']} → {failure['requested']}")
                print(f"jncli check --{key}-range {number} {number}")
    if as_json:
        print(json.dumps(report))
    else:
        print(f"\n{count}/{len(results)} " + ("项基础检查通过" if zh else "basic checks passed"))
        if not passed:
            print("请保留版本号、失败项目和错误码。" if zh else "Keep the version, failed checks and error codes.")
    return 0 if passed else 1
