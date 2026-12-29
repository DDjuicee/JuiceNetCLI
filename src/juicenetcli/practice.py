"""Guided access-port and trunk exercises in disposable simulators."""
import sys
from collections.abc import Callable
from dataclasses import replace

from .audit import Journal
from .errors import CODES, Error
from .executor import verify
from .model import SYNTAX, State, Vendor
from .parser import parse
from .session import Session
from .simulator import Simulator
from .terminal import check_tail, is_console, validate_answer


def _matches(session: Session, answer: str, example: str) -> bool:
    """Accept abbreviations and equivalent interface names, never execute unrelated input."""
    if example.startswith(":"):
        return answer == example
    wanted = parse(example, session.ctx)
    if answer.startswith(":"):
        return False
    actual = parse(answer, session.ctx)
    if actual.action == "enter" and actual.resource == "interface":
        state = session.device.snapshot()
        resolve = session.profile.resolve
        target = resolve(wanted.target, state)
        return target is not None and resolve(actual.target, state) == target
    return replace(actual, source=wanted.source, span=wanted.span) == wanted


def _setup(vendor: Vendor):
    if vendor == "huawei":
        return [
            ("进入特权视图", "Enter privileged mode", "enable"),
            ("进入全局配置视图", "Enter global configuration mode", "configure terminal"),
        ]
    return [("进入系统视图", "Enter system view", "system-view")]


def _lesson(vendor: Vendor):
    if vendor == "huawei":
        leave, port, assign = "exit", "GE0/0/1", "switchport access vlan 10"
    else:
        leave, port, assign = "quit", "Gi0/1", "port default vlan 10"
    return port, assign, [
        *_setup(vendor),
        ("创建网络分组 VLAN 10", "Create VLAN 10", "vlan 10"),
        ("离开 VLAN 视图，返回配置视图", "Leave VLAN view", leave),
        (f"进入第一个端口 {port}", f"Select the first port {port}", f"interface {port}"),
        ("把这个接入口分配给 VLAN 10", "Assign this access port to VLAN 10", assign),
        ("用内置命令回读并核对刚才的变更", "Verify the change by reading it back", ":verify"),
        ("先预览撤销操作，暂不改变配置", "Preview the undo without changing anything", ":rollback preview"),
        ("撤销端口分配，保留 VLAN 10", "Undo the assignment and keep VLAN 10", ":rollback"),
        ("再撤销创建 VLAN 的操作", "Undo the VLAN creation", ":rollback"),
    ]


def _trunk_lesson(vendor: Vendor):
    ios = vendor == "huawei"
    port = "GE0/0/2" if ios else "Gi0/2"
    query = "do show interfaces" if ios else "display interface"
    edits = [("把放行列表替换为 10、40", "Replace the allowed list with 10 and 40",
              "switchport trunk allowed vlan 10,40")] if ios else [
        ("先允许 40 通过", "Allow VLAN 40 first", "port trunk allow-pass vlan 40"),
        ("再移除 20 和 30", "Then remove VLANs 20 and 30", "undo port trunk allow-pass vlan 20 30"),
    ]
    return port, query, [
        *_setup(vendor),
        (f"选择第二个端口 {port}", f"Select the second port {port}", "interface " + port),
        *edits,
        ("查看累计预演中的端口列表", "Inspect the candidate ports", ":preview ports"),
        ("查询模拟器实际端口，找出仍允许的三个编号", "Read the three original VLANs on the simulator", query),
        ("丢弃本次预演", "Discard the preview", ":discard"),
    ]


def _check_trunk(session: Session, original: State, expected: State, target: str,
                 example: str, query: str, output: str) -> None:
    port = expected.ports[target]
    if example == "port trunk allow-pass vlan 40":
        port.allowed = frozenset({10, 20, 30, 40})
    elif example in ("switchport trunk allowed vlan 10,40", "undo port trunk allow-pass vlan 20 30"):
        port.allowed = frozenset({10, 40})
    elif example in (":preview ports", query):
        allowed = "10,40" if example == ":preview ports" else "10,20,30"
        row = [target, "L2", "enabled", "trunk", "PVID", "1", "allowed", allowed]
        if [line.split() for line in output.splitlines() if line.startswith(target + " ")] != [row]:
            raise Error("E6001")
    elif example == ":discard":
        if session.preview is not None or session.preview_base is not None:
            raise Error("E6001")
        port.allowed = original.ports[target].allowed
    verify(session.device, original)
    if session.effective() != expected or session.device.trace or session.pending or session.undos:
        raise Error("E6001")
    if example in (":preview ports", query, ":discard"):
        print(output)
    elif session.last is not None and session.last.steps:
        print(session.tr("预演步骤，未执行", "Preview steps, not executed"))
        for step in session.last.steps:
            print("  " + step.command)


def practice(vendor: Vendor, lang: str, journal: Journal, *, ask: Callable[[str], str] | None = None,
             file_input: bool = False, line_offset: int = 0, trunk: bool = False) -> bool | None:
    """Return None for a truncated script, False for cancellation or an invalid tail."""
    scripted = file_input or not is_console(sys.stdin)
    read = input if ask is None else ask
    consumed = line_offset
    syntax = "cisco" if vendor == "huawei" else "huawei"
    device = Simulator(vendor, trunk=trunk)
    session = Session(device, syntax, lang=lang, journal=journal, dry_run=trunk)
    tr = session.tr
    port, assignment_or_query, steps = _trunk_lesson(vendor) if trunk else _lesson(vendor)
    original = device.snapshot()
    expected = original.clone()
    target = device.profile.resolve(port, original)
    if target is None:
        raise Error("E6001")
    print(tr("分步练习 · 只操作临时模拟器", "Guided practice · Disposable simulator only"))
    title = f"{SYNTAX[syntax]} → {SYNTAX[vendor]}   /   {port}"
    if trunk:
        if original.ports[target].mode != "trunk" or original.ports[target].allowed != {10, 20, 30}:
            raise Error("E6001")
        print(title + "   Trunk   10,20,30 → 10,40   /   DRY-RUN")
        print(tr("只改预演列表。模拟端口始终保留原来的三个 VLAN。",
                 "Only the preview changes. The simulated port keeps its three original VLANs."))
    else:
        if 10 in original.vlans or original.ports[target].access_vlan != 1:
            raise Error("E6001")
        print(title + "   VLAN 1 → 10 → 1")
    print(tr("每次输入一条命令。输入 ? 查看本步示例，:exit 放弃练习。",
             "Enter one command at a time. Type ? for an example or :exit to stop."))
    for number, (zh, en, example) in enumerate(steps, 1):
        print(f"\n{number}/{len(steps)}  {tr(zh, en)}")
        while True:
            try:
                answer = read(session.prompt() + " ")
                consumed += 1
                if ask is None:
                    validate_answer(answer, consumed, lang)
                answer = answer.strip()
            except EOFError:
                if scripted:
                    print(tr(f"脚本第 {consumed + 1} 行缺少练习答案。", f"Script line {consumed + 1} is missing."),
                          file=sys.stderr)
                    print(tr("练习未完成，已丢弃临时模拟器。", "Practice incomplete. Temporary simulator discarded."))
                    return None
                answer = ":exit"
            if answer == ":exit":
                print(tr("练习未完成，已丢弃临时模拟器。", "Practice incomplete. Temporary simulator discarded."))
                return False
            if answer in ("?", ":hint"):
                print(tr("示例", "Example"), example)
                continue
            if scripted and (not answer or answer.startswith("#")):
                continue
            code = "E1003"
            try:
                if answer and _matches(session, answer, example):
                    break
            except Error as error:
                code = error.d.error_code
                if not scripted:
                    print(code, CODES[code][0 if lang == "zh" else 1])
            if scripted:
                print(tr(f"脚本第 {consumed} 行", f"Script line {consumed}"), file=sys.stderr)
                raise Error(code, hints=(tr("请核对本步示例", "Check the example for this step"),))
            print(tr("未执行，请按本步目标再试。输入 ? 查看示例。",
                     "No command sent. Try this step again or type ? for an example."))

        previous = len(device.trace)
        output = session.run(answer)
        if trunk:
            _check_trunk(session, original, expected, target, example, assignment_or_query, output)
            continue
        if example == "vlan 10":
            expected.vlans[10] = ""
        elif example == assignment_or_query:
            expected.ports[target].access_vlan = 10
        elif example == ":rollback":
            if expected.ports[target].access_vlan == 10:
                expected.ports[target].access_vlan = 1
            else:
                del expected.vlans[10]
        verify(device, expected)
        sent = device.trace[previous:]
        if example in ("vlan 10", assignment_or_query, ":rollback") and not sent:
            raise Error("E6001")
        if sent:
            print(tr("模拟设备收到", "Simulator received"), " → ".join(sent))
        elif example.startswith(":"):
            print(output)
    verify(device, original)
    if session.undos or session.pending:
        raise Error("E6001")
    if ask is None and file_input and check_tail(sys.stdin, consumed, lang):
        return False
    if trunk:
        print(tr("练习通过。已丢弃预演，实际放行列表仍为 10、20、30，全程没有写入。",
                 "Practice complete. Preview discarded. Actual VLANs remain 10, 20, 30. No writes."))
        return True
    print(tr("练习通过。端口已回到 VLAN 1，临时 VLAN 10 已移除，完整状态已核对。",
             "Practice complete. Port back on VLAN 1, temporary VLAN 10 removed, original state verified."))
    return True
