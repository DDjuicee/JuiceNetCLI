"""Offline launcher and walkthrough using the regular session and simulator."""
import sys
from collections.abc import Callable
from io import StringIO
from pathlib import Path
from typing import NoReturn

from . import __version__
from .audit import Journal
from .check import recovery_demo, run_checks
from .errors import Error
from .executor import verify
from .model import SYNTAX, Vendor
from .practice import practice
from .session import Session
from .simulator import Simulator
from .terminal import check_tail, is_console, shell, validate_answer


def run_demo(vendor: Vendor, lang: str, journal: Journal, *, simple: bool = False) -> int:
    if vendor == "huawei":
        syntax, vlan = "cisco", 10
        setup = ("enable", "configure terminal")
        select = ("exit", "interface GE0/0/1")
        assign, inspect = "switchport access vlan 10", "do show vlan"
    else:
        syntax, vlan = "huawei", 20
        setup = ("system-view",)
        select = ("quit", "interface Gi0/1")
        assign, inspect = "port default vlan 20", "display vlan"
    device = Simulator(vendor)
    session = Session(device, syntax, lang=lang, journal=journal)
    create = f"vlan {vlan}"
    if not simple:
        steps = (*setup, create, *select, assign, inspect, ":verify",
                 ":rollback preview", ":rollback", ":verify", ":exit")
        return shell(session, StringIO("\n".join(steps)))

    tr = session.tr
    original = device.snapshot()
    print(tr("\n本机模拟演示，不会连接真实设备。", "\nOffline simulation. No real device is contacted."))
    print(tr(f"用 {SYNTAX[syntax]} 的命令，操作模拟的 {SYNTAX[vendor]} 交换机。",
             f"Use {SYNTAX[syntax]} commands on a simulated {SYNTAX[vendor]} switch."))
    print(tr(f"\n1/3  创建一个独立的网络分组，编号为 VLAN {vlan}。",
             f"\n1/3  Create a separate network group called VLAN {vlan}."))
    for command in (*setup, create, *select):
        session.run(command)
    port = session.ctx.target
    if vlan not in device.snapshot().vlans or port not in original.ports:
        raise Error("E6001")
    print(tr(f"     已确认 VLAN {vlan} 存在。", f"     Verified that VLAN {vlan} exists."))

    print(tr("\n2/3  把第一个端口加入这个分组。", "\n2/3  Assign the first port to this group."))
    previous_commands = len(device.trace)
    session.run(assign)
    session.run(":verify")
    current = device.snapshot().ports.get(port)
    received = device.trace[previous_commands:]
    if not current or current.access_vlan != vlan or not received:
        raise Error("E6001")
    print(tr("     输入的命令      ", "     Input command    ") + assign)
    for native in received:
        print(tr("     设备收到的命令  ", "     Device command   ") + native)
    print(tr("     读回端口状态    ", "     Port readback    ") +
          f"{port}   VLAN {original.ports[port].access_vlan} → VLAN {current.access_vlan}")

    print(tr("\n3/3  撤销端口调整，再删除刚创建的分组。",
             "\n3/3  Undo the port change, then remove the new group."))
    for _ in range(2):
        session.run(":rollback")
        session.run(":verify")
    verify(device, original)
    print(tr("     已恢复到演示前的状态，核对通过。", "     Restored and verified the original state."))
    return 0


def _ensp_menu(ask: Callable[[str], str], lang: str, *, scripted: bool, line_offset: int) -> int:
    """Collect two explicit answers. Never pass a pasted directory to a shell."""
    from .suite import run_ensp

    zh = lang == "zh"
    print("准备同一台设备的脱敏文本和独立清单。不会启动 eNSP。" if zh else
          "Use sanitized files and an independent reference for one device. eNSP will not start.")
    print("huawei-version.txt  +  huawei-expect.json")
    print("  1  普通摘要  huawei-brief.txt\n  2  分页摘要  huawei-paged.txt" if zh else
          "  1  Plain summary  huawei-brief.txt\n  2  Paged summary  huawei-paged.txt")
    if not scripted:
        print("直接回车可取消核对。" if zh else "Press Enter to cancel.")

    def invalid(number: int, hint: str) -> NoReturn:
        if scripted:
            print(f"脚本第 {number} 行" if zh else f"Script line {number}", file=sys.stderr)
        raise Error("E1003", hints=(hint,))

    def cancel() -> int:
        print("已取消核对。" if zh else "Check cancelled.")
        return 0

    number = line_offset + 1
    try:
        layout = ask("选择摘要类型 1 或 2 > " if zh else "Choose summary 1 or 2 > ").strip()
        if not scripted and layout in ("", "0", ":exit"):
            return cancel()
        if layout not in ("1", "2"):
            invalid(number, "请选择 1 或 2。" if zh else "Choose 1 or 2.")
        number += 1
        value = ask("粘贴本机实验文件夹路径 > " if zh else "Paste the local lab folder path > ").strip(" ")
    except EOFError:
        if not scripted:
            return cancel()
        invalid(number, "缺少实验核对输入。" if zh else "Missing lab check input.")

    if not scripted and value in ("", ":exit"):
        return cancel()
    # Explorer's Copy as path adds a pair of quotes, including for paths with spaces.
    if len(value) >= 2 and value[0] == value[-1] == '"':
        value = value[1:-1]
    if (not value.strip() or value == ":exit" or '"' in value or "\t" in value
            or value.replace("\\", "/").startswith("//") or "://" in value):
        invalid(number, "请指定本机文件夹路径。" if zh else "Specify a local folder path.")
    return run_ensp(Path(value), paged=layout == "2", lang=lang)


def start(lang: str, journal: Journal, *, basic: bool = False, file_input: bool = False, initial: str = "") -> int:
    consumed = 0
    # A pipe has strict script semantics, but only a regular file has a finite tail.
    scripted = file_input or not is_console(sys.stdin)
    selected = False

    def ask(prompt: str) -> str:
        nonlocal consumed
        answer = input(prompt)
        consumed += 1
        validate_answer(answer, consumed, lang)
        return answer

    zh = lang == "zh"
    title = "第一次使用，直接按回车看自动演示。" if zh else "First time? Press Enter for a guided demo."
    menu = """
  1  自动演示    用思科命令操作华为
  2  自动演示    用华为命令操作思科
  3  自己练习    用思科命令操作华为
  4  自己练习    用华为命令操作思科
  5  进阶练习    用思科命令调整华为 Trunk 端口
  6  离线自检    检查双向转换、预演、故障恢复和端口保护
  7  分步练习    用思科命令操作华为，每步可查看提示
  8  分步练习    用华为命令操作思科，每步可查看提示
  9  安装检查    对照运行版本与安装记录，再做离线自检
 10  故障演示    第二步失败后，看看如何撤销第一步并核对结果
 11  对比演示    同样两份脚本，为什么换个目标就有差别
 12  分步预演    用思科命令替换华为 Trunk 列表
 13  分步预演    用华为命令增删思科 Trunk 成员
 14  预检演示    同一份脚本为何只通过一边，补哪一步能让两边都通过
 15  华为 eNSP   核对已保存的版本、接口摘要和独立清单
  0  退出""" if zh else """
  1  Guided demo    Cisco commands on Huawei
  2  Guided demo    Huawei commands on Cisco
  3  Practice       Cisco commands on Huawei
  4  Practice       Huawei commands on Cisco
  5  Advanced       Cisco commands on a Huawei trunk
  6  Offline check  Translation, preview, recovery and port protection
  7  Guided practice   Cisco commands on Huawei
  8  Guided practice   Huawei commands on Cisco
  9  Installation      Check versions and run offline checks
 10  Recovery demo     Undo a partial change after a simulated failure
 11  Compare targets   See how a default setting can change the result
 12  Trunk lesson      Replace a Huawei list using Cisco syntax
 13  Trunk lesson      Edit a Cisco list using Huawei syntax
 14  Preflight demo    Fix a script that passes on just one target
 15  Huawei eNSP       Check saved version and IP summary files against a reference
  0  Exit"""
    print(f"JuiceNetCLI v{__version__}   /   " + ("本机练习" if zh else "Offline lab"))
    print("本机模拟练习与文件核对，不会连接真实设备。" if zh else
          "Offline simulations and file checks. No device connection.")
    print(title, menu, sep="\n")
    default = "1"
    while True:
        try:
            prompt = f"\n请输入编号，回车选择 {default} > " if zh else f"\nChoose an option [{default}] > "
            choice = initial or ask(prompt).strip().casefold() or default
            initial = ""
        except EOFError:
            if scripted and not selected:
                raise Error("E1003", hints=("脚本中没有菜单选择" if zh else "No menu selection in script",))
            return 0
        if scripted and choice.startswith("#"):
            continue
        if choice in ("0", "q", "exit", ":exit"):
            return check_tail(sys.stdin, consumed, lang) if file_input else 0
        if choice not in ("1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12", "13", "14", "15"):
            if scripted:
                print(f"脚本第 {consumed} 行" if zh else f"Script line {consumed}", file=sys.stderr)
                raise Error("E1003")
            print("请输入 0 到 15 之间的编号。" if zh else "Choose a number from 0 to 15.")
            continue
        selected = True
        if choice in ("7", "8", "12", "13"):
            completed = practice("huawei" if choice in ("7", "12") else "cisco", lang, journal, ask=ask,
                                 file_input=file_input, line_offset=consumed, trunk=choice in ("12", "13"))
            if completed is None:
                return 1
            print(menu)
            default = "0"
            continue
        if choice in ("6", "9", "10", "11", "14", "15"):
            if choice == "15":
                status = _ensp_menu(ask, lang, scripted=scripted, line_offset=consumed)
            elif choice == "14":
                from .preflight import preflight_demo

                status = preflight_demo(lang)
            elif choice == "11":
                from .compare import compare_demo

                status = compare_demo(lang)
            elif choice == "10":
                status = recovery_demo(lang, journal)
            elif choice == "9":
                from .doctor import run_doctor

                status = run_doctor(lang)
            else:
                status = run_checks(lang)
            if status:
                return 1
            print(menu)
            default = "0"
            continue
        vendor = "cisco" if choice in ("2", "4") else "huawei"
        if choice in ("1", "2"):
            run_demo(vendor, lang, journal, simple=True)
            print(menu)
            default = "0"
            continue
        syntax = "cisco" if vendor == "huawei" else "huawei"
        first = "show vlan" if syntax == "cisco" else "display vlan"
        print(f"先试试 {first} 查看网络分组，输入 :exit 退出练习。" if zh else
              f"Try {first} to view VLANs. Use :exit to finish.")
        session = Session(Simulator(vendor, trunk=choice == "5"), syntax, lang=lang, journal=journal)
        return shell(session, sys.stdin, basic=basic, file_input=file_input, line_offset=consumed)
