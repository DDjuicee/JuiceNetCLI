"""Small offline checks for a source archive or installed distribution."""
import json
from contextlib import closing

from . import __version__
from .audit import Journal
from .errors import Error
from .session import Session
from .simulator import Simulator
from .trunk_check import check_trunks
from .vlan_check import check_range


def _require(condition: bool) -> None:
    if not condition:
        raise Error("E6001")


def _deny(session: Session, command: str, code: str) -> None:
    before = session.device.snapshot()
    trace = list(session.device.trace)
    try:
        session.run(command)
    except Error as exc:
        if exc.d.error_code != code:
            raise
    else:
        raise Error("E6001")
    _require(session.device.snapshot() == before and session.device.trace == trace and session.pending is None)


def _vlan_table(s: Session, query: str, expected: list[list[str]]) -> None:
    for output in (s.run(query), s.run(":raw")):
        rows = [line.split() for line in output.splitlines() if line.lstrip()[:1].isdigit()]
        _require(rows == expected)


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
    _require(device.trace == ["vlan 20", expected] and device.snapshot().ports[port].access_vlan == 20)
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
    _require(device.snapshot() == original and not s.undos)


def _preview(log: Journal) -> None:
    device = Simulator("huawei", trunk=True)
    original = device.snapshot()
    s = Session(device, "cisco", dry_run=True, journal=log)
    for cmd in ("en", "conf t", "hostname Lab", "int GE0/0/2", "sw tr al vl 10,40"):
        s.run(cmd)
    report = s.run(":preview")
    _require("Lab" in report and "10,20,30 → 10,40" in report)
    _require("allowed 10,40" in s.run(":preview ports") and "allowed 10,20,30" in s.run("do show interfaces"))
    s.run(":discard")
    _require(s.preview is None and not device.trace and device.snapshot() == original)


def _recovery(log: Journal) -> None:
    device = Simulator("huawei", trunk=True)
    original = device.snapshot()
    s = Session(device, "cisco", journal=log)
    for cmd in ("en", "conf t", "int GE0/0/2", ":fault fail:2", "sw tr al vl 10,40"):
        s.run(cmd)
    _require(s.pending is not None and not device.trace)
    try:
        s.run(":apply " + s.code)
    except Error as exc:
        if exc.d.error_code != "E5002":
            raise
        _require(exc.d.rollback_state == "verified" and exc.d.configuration_state == "restored")
    else:
        raise Error("E6001")
    _require(device.trace == ["port trunk allow-pass vlan 40", "undo port trunk allow-pass vlan 20 30",
                              "undo port trunk allow-pass vlan 40"])
    _require(device.snapshot() == original and not s.blocked and not s.undos)


def _routes(log: Journal) -> None:
    s = Session(Simulator("cisco"), "huawei", journal=log)
    for cmd in ("system-view", "int Gi0/3", "ip address 198.51.100.1 24", "quit",
                "ip route-static 203.0.113.0 24 198.51.100.2", "int Gi0/3"):
        s.run(cmd)
    _require("203.0.113.0/24 via 198.51.100.2" in s.run(":route-impact"))
    _deny(s, "shutdown", "E3004")


def _management(log: Journal) -> None:
    s = Session(Simulator("huawei"), "cisco", journal=log)
    for cmd in ("en", "conf t", "int GE0/0/4"):
        s.run(cmd)
    _deny(s, "shutdown", "E7002")
    _deny(s, "no ip address", "E7002")


CHECKS = (
    ("cisco_to_huawei", "思科命令操作华为，撤销后核对原状", "Cisco to Huawei and undo", lambda j: _translation(j, "huawei")),
    ("huawei_to_cisco", "华为命令操作思科，撤销后核对原状", "Huawei to Cisco and undo", lambda j: _translation(j, "cisco")),
    ("preview", "预演不改变原配置", "Dry-run isolation", _preview),
    ("recovery", "故障恢复，第二步失败后撤销第一步", "Fault recovery after a partial change", _recovery),
    ("route_guard", "拦住会影响静态路由的关口操作", "Static route protection", _routes),
    ("management_guard", "禁止修改管理端口", "Management port protection", _management),
)


def run_checks(lang: str, *, as_json: bool = False, vlan_range: tuple[int, int] | None = None,
               trunk_range: tuple[int, int] | None = None) -> int:
    zh = lang == "zh"
    if not as_json:
        print(f"JuiceNetCLI {__version__} · " + ("离线自检，未连接真实设备" if zh else "Offline simulator checks"))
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
        if not as_json:
            status = ("失败" if zh else "FAIL") + " " + code if code else ("通过" if zh else "PASS")
            print(f"  [{status}] {chinese if zh else english}")
    count = sum(item["ok"] for item in results)
    passed = count == len(results)
    report = {"version": __version__, "scope": "simulation", "ok": passed, "checks": results}
    for key, label, bounds, run in (("vlan", "VLAN", vlan_range, check_range),
                                    ("trunk", "Trunk", trunk_range, check_trunks)):
        if bounds is None:
            continue
        extra = run(*bounds, quiet=as_json)
        report[key + "_range"] = extra
        passed = passed and extra["passed"] == extra["expected"]
        report["ok"] = passed
        if not as_json:
            print(f"{label} {extra['first']}–{extra['last']}   {extra['passed']}/{extra['expected']}")
            if failure := extra["failure"]:
                number = failure["vlan" if key == "vlan" else "case"]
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
