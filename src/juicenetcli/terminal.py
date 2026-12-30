"""Interactive shell with an optional prompt_toolkit frontend and script support."""
from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Callable, Iterable
from typing import TextIO

from .errors import Error, clean, invalid_script_line
from .session import Session
from .simulator import Simulator


def is_console(stream: TextIO) -> bool:
    """Distinguish a real Windows console from NUL, which also reports isatty()."""
    if not stream.isatty():
        return False
    if os.name != "nt":
        return True
    try:
        fd = stream.fileno()
    except (AttributeError, OSError, ValueError):
        # In-memory frontends have no underlying Windows handle.
        return True
    try:
        import ctypes
        import msvcrt

        handle = ctypes.c_void_p(msvcrt.get_osfhandle(fd))
        mode = ctypes.c_ulong()
        # GetConsoleMode works for input and output. Never change the mode.
        return bool(ctypes.WinDLL("kernel32").GetConsoleMode(handle, ctypes.byref(mode)))
    except (ImportError, OSError, ValueError):
        return False


class Workspace:
    def __init__(self, first: Session):
        self.sessions = {1: first}
        self.active = 1
        self.serial = 1
        self.detached: Session | None = None

    @property
    def current(self) -> Session:
        # Keep the failed session only as a source of language and diagnostic context.
        return self.detached or self.sessions[self.active]

    def prompt(self) -> str:
        if self.detached:
            return self.detached.tr("已断开 · :sessions / :use 编号 >",
                                    "Disconnected · :sessions / :use number >")
        prefix = f"[{self.active}] " if len(self.sessions) > 1 else ""
        return prefix + self.current.prompt()

    def complete(self, prefix: str) -> list[str]:
        value = prefix.lstrip()
        if value.startswith(":use "):
            return [f":use {n}" for n in self.sessions if str(n).startswith(value[5:])]
        return self.current.complete(prefix)

    def send(self, line: str) -> str:
        s = self.current
        command = line.strip()
        if self.detached and command not in (":sessions", ":exit") and not command.startswith(":use "):
            if not command:
                return ""
            raise Error("E1006", hints=(":sessions", ":use <number>"))
        if command and not command.startswith(":restore "):
            # Workspace commands such as :use bypass Session.run.
            s.point.ticket = ""
        if command == ":sessions":
            rows = []
            for n, item in self.sessions.items():
                marker = "*" if n == self.active else " "
                status = s.tr("  [待确认]", "  [Pending]") if item.pending else ""
                rows.append(f"{marker} {n}  {item.mode}  {item.prompt()}{status}")
            return "\n".join(rows)
        if command in (":new cisco", ":new huawei"):
            # SSH forces read-only and preview on the remote device only.
            inherit = s.device.simulation
            writable = not s.blocked and (not inherit or s.profile.writable)
            new = Session(Simulator(command.split()[1], writable=writable), syntax=s.ctx.syntax,
                          dry_run=inherit and s.dry_run, manual=inherit and s.manual,
                          lang=s.lang, journal=s.journal)
            new.errors = s.errors
            s.forget_interface_read()
            self.serial += 1
            self.sessions[self.serial] = new
            self.active = self.serial
            return new.summary()
        if command.startswith(":use "):
            if command.endswith("?"):
                return "  ".join(self.complete(command[:-1])) or "∅"
            if command[5:] not in {str(n) for n in self.sessions}:
                raise Error("E1003", hints=(":sessions",))
            selected = int(command[5:])
            if selected != self.active:
                s.forget_interface_read()
            self.active = selected
            self.detached = None
            return self.current.summary()
        if command == ":exit":
            pending = [n for n, item in self.sessions.items() if item.pending]
            if pending:
                number = self.active if self.active in pending else pending[0]
                location = s.tr(f"会话 {number} 有待确认的变更", f"Pending change in session {number}")
                hints = (":plan", ":discard") if number == self.active else (":sessions", f":use {number}", ":plan")
                raise Error("E7003", location, hints=hints)
            self.sessions.clear()
            return ""
        if command == ":disconnect" and s.pending:
            raise Error("E7003", hints=(":discard",))
        completed = False
        try:
            result = s.run(line)
            completed = True
            return result
        finally:
            if s.closed:
                del self.sessions[self.active]
                if self.sessions and completed:
                    self.active = next(iter(self.sessions))
                elif self.sessions:
                    self.active = 0
                    self.detached = s


def _fill_word(line: str, pos: int, match: str) -> tuple[str, int] | None:
    """Complete just this token. Preserve unmatched input to the right of the cursor."""
    prefix = line[:pos]
    if prefix.lstrip().startswith(":"):
        start = len(prefix) - len(prefix.lstrip())
    else:
        start = pos
        while start and not line[start - 1].isspace() and line[start - 1] != "|":
            start -= 1
    end = pos
    while end < len(line) and not line[end].isspace():
        end += 1
    if end > pos and not match.casefold().startswith(line[start:end].casefold()):
        return None
    suffix = line[end:] or " "
    return line[:start] + match + suffix, start + len(match) + 1


def _windows_input(workspace: Workspace, prompt: str) -> str:
    s = workspace.current
    return windows_line(prompt, workspace.complete, s.history, _top(s))


def windows_line(prompt: str, complete: Callable[[str], list[str]], previous: Iterable[str],
                 top: str, *, console_query: bool = False) -> str:
    """Read a Windows line without executing help or a completion."""
    import msvcrt

    line, pos = "", 0
    history = [(entry, len(entry)) for entry in previous] + [("", 0)]
    index = len(history)-1
    invalid = False
    print(prompt, end="", flush=True)
    while True:
        key = msvcrt.getwch()
        old, cursor = line, pos
        if key in ("\0", "\xe0"):
            special = msvcrt.getwch()
            if special in ("H", "P"):
                target = index + (-1 if special == "H" else 1)
                if 0 <= target < len(history):
                    history[index] = line, pos
                    index = target
                    line, pos = history[index]
            elif special == "G":
                pos = 0
            elif special == "O":
                pos = len(line)
            elif special == "K":
                pos = max(0, pos-1)
            elif special == "M":
                pos = min(len(line), pos+1)
            elif special == "S":
                line = line[:pos] + line[pos+1:]
        elif key in ("\r", "\n"):
            print()
            return "\x00" if invalid else line
        elif key == "\x03":
            print()
            raise KeyboardInterrupt
        elif key == "\x04":
            raise EOFError
        elif key == "\x1a":
            print()
            return top
        elif key == "\b":
            if pos:
                line = line[:pos-1] + line[pos:]
                pos -= 1
        elif key == "\t" or (key == "?" and not console_query):
            opts = complete(line[:pos])
            unique = key == "\t" and len(opts) == 1 and not opts[0].startswith("<")
            filled = _fill_word(line, pos, opts[0]) if unique else None
            if filled:
                line, pos = filled
            else:
                print("\n" + ("  ".join(opts) or "∅"))
        elif console_query and (not key.isascii() or not key.isprintable() or len(line) >= 1024):
            # Never drop an unsupported character and submit a different valid query.
            invalid = True
        elif key.isprintable():
            line = line[:pos] + key + line[pos:]
            pos += 1
        if console_query and len(line) > 1024:
            invalid = True
        if cursor == len(old) and pos == len(line) and pos > cursor and line.startswith(old):
            print(line[cursor:], end="", flush=True)
            continue
        print("\r" + prompt + line + " " * max(0, len(old)-len(line)) +
              "\r" + prompt + line[:pos], end="", flush=True)


def _top(s: Session) -> str:
    if s.ctx.view in ("user", "priv"):
        return ""
    return "end" if s.ctx.syntax == "cisco" else "return"


def _basic_reader(workspace: Workspace):
    if os.name == "nt":
        return lambda prompt: _windows_input(workspace, prompt)
    try:
        import readline
        readline.set_auto_history(False)
        readline.set_completer_delims(" \t")
        readline.parse_and_bind("tab: complete")

        def complete(text, index):
            buf = readline.get_line_buffer()[:readline.get_endidx()]
            opts = workspace.complete(buf)
            if index < len(opts) and not opts[index].startswith("<"):
                return opts[index].split()[-1] + " "
            return None

        readline.set_completer(complete)

        def read(prompt):
            value = input(prompt)
            if value.strip():
                readline.add_history(clean(value))
            return value

        return read
    except ImportError:
        return input


def reader(workspace: Workspace, *, basic: bool = False):
    if basic:
        return _basic_reader(workspace)
    try:
        from prompt_toolkit import PromptSession
        from prompt_toolkit.completion import Completer, Completion
        from prompt_toolkit.history import InMemoryHistory
        from prompt_toolkit.key_binding import KeyBindings
    except ImportError:
        return _basic_reader(workspace)

    class CompletionSource(Completer):
        def get_completions(self, document, complete_event):
            part = document.text_before_cursor
            word = part.lstrip() if part.lstrip().startswith(":") else part.split(" ")[-1]
            for match in workspace.complete(part):
                if not match.startswith("<"):
                    yield Completion(match, start_position=-len(word))

    class History(InMemoryHistory):
        def append_string(self, string):
            super().append_string(clean(string))

    keys = KeyBindings()

    @keys.add("c-z")
    def jump(event):
        event.app.exit(result=_top(workspace.current))

    @keys.add("?")
    def help_key(event):
        from prompt_toolkit.application import run_in_terminal
        values = workspace.complete(event.current_buffer.document.text_before_cursor)
        run_in_terminal(lambda: print("  ".join(values) or "∅"))

    session = PromptSession(completer=CompletionSource(), complete_while_typing=False,
                            history=History(), key_bindings=keys)
    return session.prompt


def display(text: str, interactive: bool) -> None:
    if not text:
        return
    height = max(8, shutil.get_terminal_size().lines - 3)
    for i, line in enumerate(text.splitlines()):
        if interactive and i and i % height == 0 and input("--More-- [Enter / q] ").lower().startswith("q"):
            break
        print(line)


def _report_pending(workspace: Workspace, origins: dict[str, int]) -> bool:
    found = False
    for key, item in workspace.sessions.items():
        if not item.pending:
            continue
        found = True
        origin = origins.get(item.id)
        location = ""
        if origin:
            location = item.tr(f" · 会话 {key} · 脚本第 {origin} 行", f" · session {key} · Script line {origin}")
        hint = item.tr(" · 可用 --dry-run 预演", " · use --dry-run to preview")
        print("W7001 · pending plan discarded / 未确认的计划已丢弃" + location + hint, file=sys.stderr)
    return found


def validate_answer(line: str, number: int, lang: str) -> None:
    if invalid_script_line(line):
        print(f"脚本第 {number} 行" if lang == "zh" else f"Script line {number}", file=sys.stderr)
        raise Error("E1003")


def check_tail(stream: TextIO, consumed: int, lang: str, errors: str = "standard") -> int:
    """Inspect only regular files. A live pipe can stay open after the user exits."""
    zh = lang == "zh"
    for number, remaining in enumerate(stream, consumed + 1):
        validate_answer(remaining.rstrip("\r\n"), number, lang)
        if remaining.strip() and not remaining.lstrip().startswith("#"):
            print(f"脚本第 {number} 行" if zh else f"Script line {number}", file=sys.stderr)
            hint = "会话已结束，仍有未执行的命令" if zh else "Unexecuted command after session exit"
            print(Error("E1002", hints=(hint,)).d.render(lang, errors), file=sys.stderr)
            return 1
    return 0


def shell(session: Session, stream: TextIO, *, basic: bool = False, file_input: bool = False,
          line_offset: int = 0) -> int:
    workspace = Workspace(session)
    interactive = stream is sys.stdin and is_console(stream)
    read = reader(workspace, basic=basic) if interactive else None
    line_number = line_offset
    saw_command = False
    pending_lines: dict[str, int] = {}
    print(session.summary())
    if interactive and not session.device.simulation and not session.offline and session.ctx.view == "user":
        examples = "sh ver   /   sh ip int br" if session.ctx.syntax == "cisco" else "dis ver   /   dis ip int br"
        print(f"  {examples}   /   ?   :help   :exit\n")
    else:
        print("  ?   :help   :plan   :diff   :exit\n")
    while workspace.sessions:
        s = workspace.current
        command_line = None
        try:
            prompt = workspace.prompt() + " "
            if read:
                line = read(prompt)
            else:
                line = stream.readline()
                if not line:
                    break
                line_number += 1
                line = line.rstrip("\r\n")
                command_line = line_number
                if invalid_script_line(line):
                    raise Error("E1003")
                if not line.strip() or line.lstrip().startswith("#"):
                    continue
                saw_command = True
                if line.rstrip().endswith("?"):
                    raise Error("E7002", hints=(s.tr("请在交互模式使用 ?", "Use ? interactively"),))
                print(prompt + clean(line))
            output = workspace.send(line)
            if not interactive:
                if s.pending is None:
                    pending_lines.pop(s.id, None)
                else:
                    # A query or workspace switch must not move an existing plan's origin.
                    pending_lines.setdefault(s.id, line_number)
            display(output, interactive)
        except Error as exc:
            if not exc.d.source_syntax:
                exc.bind("", s.ctx, s.profile)
            sys.stdout.flush()
            if command_line is not None:
                print(s.tr(f"脚本第 {command_line} 行", f"Script line {command_line}"), file=sys.stderr)
                if exc.d.error_code == "E7003" and s.pending:
                    exc.d.suggestions = (s.tr("先检查下方未确认操作的行号", "Review the pending lines below"),)
            print(exc.d.render(s.lang, s.errors), file=sys.stderr, flush=True)
            if not interactive or not workspace.sessions:
                _report_pending(workspace, pending_lines)
                return 1
        except EOFError:
            break
        except KeyboardInterrupt:
            print("^C")
            if not interactive:
                return 130
    if not interactive and not saw_command:
        print(Error("E1003", hints=(session.tr("脚本中没有命令", "No commands in file"),)).d.render(
            session.lang, session.errors), file=sys.stderr)
        return 1
    if file_input and not workspace.sessions:
        return check_tail(stream, line_number, session.lang, session.errors)
    return int(_report_pending(workspace, pending_lines))
