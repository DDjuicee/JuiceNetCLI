"""Read-only operator session for a running local Huawei eNSP console on Windows."""
import os
import re
import socket
import sys
from contextlib import closing
from itertools import chain
from pathlib import Path
from time import monotonic

from .capture import check_vrp_software_version, vrp_console_body
from .drivers import Driver
from .ensp_windows import client_pid
from .errors import Error, clean
from .interface_changes import InterfaceChanges
from .model import Vendor
from .output import brief, display_brief, review_inventory
from .parser import (
    QUERIES,
    SNAPSHOT_COMMANDS,
    console_ip_port,
    console_offers,
    parse_console_query,
    split_brief_filter,
)
from .query_report import LiveReport
from .ssh import checked_output, identify
from .terminal import is_console, windows_line
from .topology import console_target

_HOST = "127.0.0.1"
_LIMIT = 2 * 1024 * 1024
_PROMPT = re.compile(rb"(?:^|[\r\n])(<[A-Za-z0-9][A-Za-z0-9_.-]{0,63}>)[\r\n]*\Z")
_QUESTION = re.compile(rb"(?i)(?:password|username|login)[ \t]*:|authentication required|change now|"
                       rb"press (?:enter|any key)|[\[(](?:y/n|yes/no)[\])]")
_DRIVER = Driver("huawei")
_COMMANDS = frozenset(("display version", "display ip interface brief"))


def _receive(sock: socket.socket, *, idle: bool = False) -> bytes:
    """Bound one reply, including option negotiations and a quiet prompt boundary."""
    data = bytearray()
    pending = b""
    total = 0
    deadline = monotonic() + (1.5 if idle else 10)
    while True:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise Error("E2006", "eNSP · timeout")
        complete = _PROMPT.search(data[-128:])
        sock.settimeout(min(remaining, 0.3 if idle or complete else 10))
        try:
            chunk = sock.recv(16384)
        except TimeoutError:
            if pending:
                raise Error("E4002")
            if idle or complete:
                return bytes(data)
            raise Error("E4002" if data else "E2006", "eNSP · timeout") from None
        if not chunk:
            raise Error("E2006", "eNSP · closed")
        total += len(chunk)
        if total > _LIMIT:
            raise Error("E4002")
        packet = pending + chunk
        pending = b""
        pos = 0
        while (start := packet.find(b"\xff", pos)) != -1:
            data.extend(packet[pos:start])
            if len(packet) - start < 3:
                pending = packet[start:]
                pos = len(packet)
                break
            op, option = packet[start + 1:start + 3]
            # Decline WILL and DO. Never negotiate a terminal type or authenticate.
            if op in (251, 253):
                sock.settimeout(min(1, remaining))
                sock.sendall(bytes((255, 254 if op == 251 else 252, option)))
            elif op not in (252, 254):
                raise Error("E4002")
            pos = start + 3
        data.extend(packet[pos:])
        tail = data[-(len(chunk) + 128):]
        if _QUESTION.search(tail):
            raise Error("E2007")
        if b"---- more" in tail.lower():
            raise Error("E4002", "pagination")


def _open_prompt(sock: socket.socket) -> bytes:
    opening = _receive(sock, idle=True)
    if not opening.strip(b"\r\n"):
        sock.settimeout(2)
        sock.sendall(b"\r\n")
        opening = _receive(sock)
    found = _PROMPT.fullmatch(opening.strip(b"\r\n"))
    if not found:
        raise Error("E4002", "eNSP · <user view>")
    return found[1]


def _read(sock: socket.socket, prompt: bytes, key: str) -> str:
    if key not in ("version", "brief"):
        raise Error("E7002")
    command = _DRIVER.query(key)
    if command not in _COMMANDS or command != QUERIES["huawei"][key]:
        raise Error("E7002")
    if _receive(sock, idle=True):
        raise Error("E4002", "eNSP · busy")
    encoded = command.encode("ascii")
    sock.settimeout(2)
    sock.sendall(encoded + b"\r\n")
    reply = _receive(sock)
    if not reply.startswith((encoded + b"\r", encoded + b"\n")):
        raise Error("E4002", "eNSP · command echo")
    try:
        exchange = (prompt + reply).decode("utf8")
    except UnicodeError:
        raise Error("E4002", "eNSP · UTF-8") from None
    body, _ = vrp_console_body(exchange, command, prompt.decode("ascii"))
    try:
        text = checked_output(command, body)
    except Error as exc:
        # No arbitrary error text from the console in a diagnostic.
        raise Error(exc.d.error_code, "eNSP · " + command) from None
    if text != body:
        raise Error("E4002", "eNSP · redacted output")
    return text


def _identity(sock: socket.socket, prompt: bytes, model: str) -> tuple[str, str, str]:
    text = _read(sock, prompt, "version")
    profile = identify(text)
    # A family in the project can have a more specific chassis suffix in the banner.
    if (profile.vendor != "huawei" or profile.os_version.endswith(" unknown")
            or profile.model.upper().split("-", 1)[0] != model):
        raise Error("E2005")
    return profile.model, profile.os_version, check_vrp_software_version(text, None)


def _run(sock: socket.socket, model: str, queries, zh: bool, report: LiveReport | None = None,
         changes: InterfaceChanges | None = None) -> None:
    prompt = _open_prompt(sock)
    identity = None
    for index, (syntax, key, selection) in enumerate(queries, 1):
        if report is not None:
            report.query(index)
        if identity is None or key == "version":
            observed = _identity(sock, prompt, model)
            if identity and observed != identity:
                raise Error("E2005")
            identity = observed
            if report is not None:
                report.identity("huawei", *identity)
        if key == "version":
            output = f"Huawei {identity[0]} · {identity[1]}\nVRP (R) software, Version {identity[2]}"
        else:
            inventory = review_inventory(_read(sock, prompt, "brief"), "huawei", require_header=True)
            if inventory.count_error:
                raise inventory.count_error
            if not inventory.rows or inventory.rejected:
                raise Error("E4002", "eNSP · interface table")
            output = brief(inventory.rows, syntax)
            if clean(output) != output:
                raise Error("E4002", "eNSP · interface fields")
            if report is None:
                output = display_brief(inventory.rows, syntax, selection, zh)
                if clean(output) != output:
                    raise Error("E4002", "eNSP · interface fields")
                if changes is not None:
                    changes.observe(inventory.rows)
        if report is not None:
            report.add(syntax, key, inventory.rows if key == "brief" else (), selection)
            continue
        label = "eNSP 实时只读" if zh else "eNSP live read-only"
        source, target = QUERIES[syntax][key], _DRIVER.query(key)
        print(f"[{label}] {source}  →  {target}" if source != target else f"[{label}] {target}")
        print(output, flush=True)


def _query(line: str, syntax: Vendor | None) -> tuple[Vendor, str, tuple[str, str] | None]:
    base, selection = split_brief_filter(line)
    query = parse_console_query(base, allow_short=True)
    if not query and not selection and (scoped := console_ip_port(base, syntax)):
        return scoped[0], "brief", ("interface", scoped[1])
    if not query or (syntax is not None and query[0] != syntax) or (selection and query[1] != "brief"):
        raise Error("E1003", "eNSP · show/display version | show/display ip interface brief")
    return *query, selection


def _edit_enabled() -> bool:
    if os.name != "nt" or not is_console(sys.stdout):
        return False
    try:
        return sys.stdin.fileno() == 0 and sys.stdout.fileno() == 1
    except (AttributeError, OSError, ValueError):
        return False


def _input_queries(syntax: Vendor | None, zh: bool, file_input: bool, changes: InterfaceChanges | None = None):
    tty = is_console(sys.stdin)
    edit = tty and not file_input and _edit_enabled()
    history: list[str] = []
    prompt = "eNSP> " if tty else ""
    if tty:
        print("本机 eNSP 实时只读。输入 ? 查看可用命令，:exit 退出。" if zh else
              "Local eNSP, live read-only. Enter ? for commands or :exit to disconnect.")
        if edit:
            print("Tab 补全 · 上下键调取未筛选的查询 · 行尾 ? 回车只显示提示" if zh else
                  "Tab completes. Up/Down recall unfiltered queries. End with ? and press Enter for hints.")
    number = 0
    while True:
        try:
            if edit:
                line = windows_line(prompt, lambda prefix: console_offers(prefix, syntax),
                                    history, ":exit", console_query=True)
            else:
                line = input(prompt)
        except EOFError:
            return
        number += 1
        if line.strip().lower() in ("exit", "quit", ":exit"):
            if file_input:
                for n, tail in enumerate(sys.stdin, number + 1):
                    if tail.strip():
                        print(f"脚本第 {n} 行" if zh else f"Script line {n}", file=sys.stderr)
                        raise Error("E1002", "eNSP · input after exit")
            return
        if tty and changes is not None and line.strip().lower() in SNAPSHOT_COMMANDS:
            print(changes.command(line.strip().lower(), zh, syntax=syntax))
            continue
        if tty and line.strip() in ("", "?"):
            for vendor in (syntax,) if syntax else ("cisco", "huawei"):
                verb = "sh" if vendor == "cisco" else "dis"
                print(f'{QUERIES[vendor]["version"]} ({verb} ver)')
                print(f'{QUERIES[vendor]["brief"]} ({verb} ip int br)')
                if vendor == "cisco":
                    print("show ip interface <type><number> brief")
                else:
                    print("display ip interface <type><number>")
            print("接口摘要本地筛选" if zh else "Local interface filter", " | include down  /  | exclude unassigned")
            print(":stats 统计最近一次完整摘要，不重新查询" if zh else
                  ":stats counts the latest full summary without a new query.")
            print(":changes 比较完整摘要 · :changes clear 清除对比记录" if zh else
                  ":changes compares full summaries. :changes clear forgets all comparisons.")
            print(":changes pin 固定最近一次摘要 · :changes unpin 恢复相邻对比" if zh else
                  ":changes pin holds the last summary. :changes unpin restores adjacent comparisons.")
            continue
        if tty and line.rstrip().endswith("?"):
            hints = console_offers(line.rstrip()[:-1], syntax)
            print("  ".join(hints) or ("无可用补全" if zh else "No completions"))
            continue
        try:
            query = _query(line, syntax)
        except Error:
            if not tty:
                print(f"脚本第 {number} 行" if zh else f"Script line {number}", file=sys.stderr)
                raise
            print("E1003 · 输入 ? 查看可用命令。" if zh else "E1003 · Enter ? for available commands.")
            continue
        if edit and query[2] is None:
            canonical = QUERIES[query[0]][query[1]]
            if canonical in history:
                history.remove(canonical)
            history.append(canonical)
        yield query


def console_queries(commands: list[str], syntax: Vendor | None, report: LiveReport | None = None):
    """Share the exact console grammar with offline batch previews."""
    for index, line in enumerate(commands, 1):
        if report is not None:
            report.index = index
        yield _query(line, syntax)


def run_console(project: Path, node: str, commands: list[str] | None, *,
                syntax: Vendor | None, lang: str, file_input: bool = False,
                report: LiveReport | None = None) -> int:
    """No caller-selected host, port, shell, device configuration or login sequence."""
    zh = lang == "zh"
    if report is not None and not commands:
        raise Error("E1003", "eNSP · empty input")
    queries = list(console_queries(commands, syntax, report)) if commands else []
    if report is not None:
        report.connect("huawei", any(key == "brief" for _, key, _ in queries))
    model, port = console_target(project, node)
    changes = InterfaceChanges() if not commands and is_console(sys.stdin) else None
    if not commands:
        stream = _input_queries(syntax, zh, file_input, changes)
        first = next(stream, None)
        if first is None:
            if is_console(sys.stdin):
                return 0
            raise Error("E1003", "eNSP · empty input")
        queries = chain([first], stream)
    try:
        pid = client_pid(port)
        if not pid:
            raise Error("E2006", "Windows · eNSP_Client")
        with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as sock:
            sock.settimeout(4)
            sock.connect((_HOST, port))
            host, local = sock.getsockname()
            if host != _HOST or sock.getpeername() != (_HOST, port) or client_pid(port, local) != pid:
                raise Error("E2006", "eNSP · local peer")
            _run(sock, model, queries, zh, report, changes)
    except OSError:
        raise Error("E2006", "eNSP · local console") from None
    return 0
