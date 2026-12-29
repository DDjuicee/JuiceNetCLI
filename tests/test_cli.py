import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from juicenetcli import __version__
from juicenetcli.audit import Journal
from juicenetcli.errors import Error
from juicenetcli.main import arguments
from juicenetcli.session import Session
from juicenetcli.simulator import Simulator
from juicenetcli.terminal import Workspace, reader

ROOT = Path(__file__).parents[1]


def probe_phase(stderr: bytes | str | None) -> str:
    """Only report a fixed stage name. TimeoutExpired may carry bytes even in text mode."""
    if isinstance(stderr, bytes):
        stderr = stderr.decode("utf8", errors="replace")
    stages = {"imports", "pipe", "reader", "first-input", "first-ready", "first-sent", "history",
              "completion", "ctrl-z", "ctrl-z-ready", "ctrl-z-sent", "cleanup", "done",
              "first-queued", "ctrl-z-queued"}
    for line in reversed((stderr or "").splitlines()):
        if line.startswith("JNCLI_PROBE ") and (name := line.removeprefix("JNCLI_PROBE ")) in stages:
            return name
    return "startup"


class TerminalTests(unittest.TestCase):
    def launch(self, *args, status=0, data=""):
        with tempfile.TemporaryDirectory() as home:
            result = subprocess.run([sys.executable, "-m", "juicenetcli", *args], cwd=ROOT,
                                    env={**os.environ, "JNCLI_HOME": home,
                                         "PYTHONPATH": str(ROOT / "src"), "PYTHONUTF8": "1"},
                                    input=data, encoding="utf8", capture_output=True, timeout=15, check=False)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return result.stdout + result.stderr

    def test_redirected_utf8_matches_file_even_with_a_different_console_encoding(self):
        args = ("simulate", "--vendor", "cisco", "--ephemeral", "--errors", "brief", "--lang", "en")
        data = "\ufeffen\r\n# 测试\rconf t\nvlan 5000\r\n".encode("utf8")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "script.jncli"
            path.write_bytes(data)
            from_file = self.launch(*args, "--file", str(path), status=1)
        for payload, code in ((data, "E1003"), (b"# invalid \xff\nshow vlan\n", "E1005")):
            result = subprocess.run([sys.executable, "-m", "juicenetcli", *args], cwd=ROOT,
                                    env={**os.environ, "PYTHONPATH": str(ROOT / "src"),
                                         "PYTHONIOENCODING": "cp1252:replace"},
                                    input=payload, capture_output=True, timeout=15, check=False)
            self.assertEqual(result.returncode, 1, result.stderr)
            err = result.stderr.decode("utf8")
            self.assertNotIn("Traceback", err)
            self.assertIn(code, err)
            if payload == data:
                for text in (err, from_file):
                    self.assertIn("Script line 4", text)
                    self.assertIn("E1003", text)

    def test_script_separators_do_not_create_extra_vlans_or_hide_in_comments(self):
        args = ("simulate", "--vendor", "huawei", "--ephemeral", "--lang", "en")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "lab.jncli"
            for line in ("vlan batch 10\u202820", "# private-value\u2029vlan 300", "\x85vlan 10"):
                data = "\ufeffsystem-view\r\n" + line + "\r\ndisplay vlan\r\n"
                path.write_bytes(data.encode("utf8"))
                for text in (self.launch(*args, data=data.replace("\r\n", "\n"), status=1),
                             self.launch(*args, "--file", str(path), status=1)):
                    self.assertIn("E1003", text)
                    self.assertIn("Script line 2", text)
                    for hidden in ("private-value", "vlan batch", "display vlan"):
                        self.assertNotIn(hidden, text)
            path.write_bytes(b":exit\n# private-value\x00\n")
            text = self.launch(*args, "--file", str(path), status=1)
            self.assertIn("Script line 2", text)
            self.assertNotIn("private-value", text)
        self.assertIn("display vlan", self.launch(*args, data="\ufeffsystem-view\r\nvlan batch 10\t20\ndisplay vlan"))

    def test_stdin_empty_or_only_comments_does_not_succeed(self):
        for value in ("", "# note\n\n"):
            out = self.launch("simulate", "--vendor", "cisco", data=value, status=1)
            self.assertIn("E1003", out)

    def test_file_redirected_to_stdin_reports_a_tail_without_echoing_it(self):
        with tempfile.TemporaryFile("w+b") as source:
            source.write(b":exit\r\n# note\r\nnever-echo\r\n")
            source.seek(0)
            result = subprocess.run(
                [sys.executable, "-m", "juicenetcli", "simulate", "--vendor", "cisco",
                 "--ephemeral", "--lang", "en"], stdin=source, cwd=ROOT, check=False,
                env={**os.environ, "PYTHONPATH": str(ROOT / "src")}, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"E1002", result.stderr)
        self.assertIn(b"Script line 3", result.stderr)
        self.assertNotIn(b"never-echo", result.stdout + result.stderr)

    def test_nonseekable_pipe_keeps_the_immediate_exit_behavior(self):
        out = self.launch("simulate", "--vendor", "cisco", data=":exit\nno-more-input\n")
        self.assertNotIn("no-more-input", out)

    def test_bom_in_redirected_menu_runs_the_first_choice(self):
        result = subprocess.run(
            [sys.executable, "-m", "juicenetcli", "start", "--lang", "en"],
            env={**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONIOENCODING": "cp1252"},
            cwd=ROOT, check=False, input=b"\xef\xbb\xbf6\r\n0\r\n", capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"basic checks passed", result.stdout)

    def test_pipe_accepts_a_bom_before_the_first_command(self):
        out = self.launch("simulate", "--vendor", "cisco", "--ephemeral",
                          data="\ufeffen\nconf t\nvlan 67\n:verify\n")
        self.assertIn("已回读验证", out)

    def test_script_cannot_silently_skip_commands_or_be_empty(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "input.jncli"
            args = ("simulate", "--vendor", "cisco", "--file", str(path), "--lang", "en")
            path.write_bytes(b":exit\r\n# ignored\r\n\r\n   private-tail\r\n")
            out = self.launch(*args, status=1)
            self.assertIn("Script line 4", out)
            self.assertIn("E1002", out)
            self.assertNotIn("private-tail", out)
            path.write_text(":exit\n  # done\n\n", encoding="utf-8")
            self.launch(*args)
            path.write_text("# empty\n", encoding="utf-8")
            self.assertIn("E1003", self.launch(*args, status=1))

    def test_duplicate_target_and_syntax_stop_before_dispatch(self):
        from juicenetcli.main import main

        for action, extra, option, first in (
            ("compare", ["--cisco-file", "first", "--huawei-file", "second"], "--vendor", "both"),
            ("preflight", ["--file", "unused", "--syntax", "huawei"], "--vendor", "both"),
            ("replay", ["--version-file", "version", "--brief-file", "brief"], "--vendor", "huawei"),
            ("simulate", [], "--vendor", "huawei"),
            ("demo", [], "--vendor", "huawei"),
            ("practice", [], "--vendor", "huawei"),
            ("capabilities", [], "--vendor", "huawei"),
            ("simulate", ["--vendor", "cisco"], "--syntax", "native"),
            ("connect", ["invalid host"], "--syntax", "native"),
            ("preflight", ["--vendor", "cisco", "--file", "unused"], "--syntax", "native"),
        ):
            for value in (first, "cisco"):
                argv = ["jncli", action, *extra, option, first, f"{option}={value}"]
                with (self.subTest(action=action, option=option, value=value),
                      patch.object(sys, "argv", argv), redirect_stderr(io.StringIO()) as err,
                      patch("juicenetcli.main.Journal") as audit, patch("juicenetcli.ssh.OpenSSH") as ssh,
                      patch("juicenetcli.preflight._read") as read, self.assertRaises(SystemExit) as caught):
                    main()
                self.assertEqual(caught.exception.code, 2)
                self.assertIn(f"{option} accepts only one value", err.getvalue())
                audit.assert_not_called()
                ssh.assert_not_called()
                read.assert_not_called()

    def test_implicit_vendor_and_syntax_keep_their_original_defaults(self):
        for args in (("demo", "--simple"), ("capabilities",)):
            self.assertEqual(self.launch(*args), self.launch(*args, "--vendor", "huawei"))
        for vendor, query in (("cisco", "show vlan"), ("huawei", "display vlan")):
            args = ("simulate", "--vendor", vendor, "--ephemeral")
            data = query + "\n:exit\n"
            self.assertEqual(self.launch(*args, data=data), self.launch(*args, "--syntax", vendor, data=data))

    def test_duplicate_file_is_rejected_before_opening_a_session(self):
        for args in (("simulate", "--vendor", "huawei"), ("connect", "invalid host")):
            out = self.launch(*args, "--file", "first", "--file", "second", status=2)
            self.assertIn("--file accepts only one script", out)

    def test_completion_is_interactive_only(self):
        out = self.launch("simulate", "--vendor", "cisco",
                          data="en\nconf t\nvlan 5000?  \nnever-run\n", status=1)
        self.assertIn("脚本第 3 行", out)
        self.assertIn("E7002", out)
        self.assertNotIn("never-run", out)

    def test_examples(self):
        for vendor, syntax, name, expected in [
            ("huawei", "cisco", "cisco-to-huawei", "port default vlan 10"),
            ("cisco", "huawei", "huawei-to-cisco", "switchport access vlan 20"),
            ("cisco", "huawei", "routing", "203.0.113.0/24 via 198.51.100.2"),
            ("huawei", "cisco", "compatibility", "L2"),
        ]:
            out = self.launch("simulate", "--vendor", vendor, "--syntax", syntax,
                              "--file", "examples/" + name + ".jncli")
            self.assertIn(expected, out)
            self.assertIn("已回读验证", out)
            if name == "routing":
                self.assertIn("静态路由依赖", out)

    def test_batch_stops_before_blackholing_a_route(self):
        out = self.launch("simulate", "--vendor", "cisco", "--syntax", "huawei", "--ephemeral",
                          data="system-view\nint Gi0/3\nip address 198.51.100.1 24\nquit\n"
                               "ip route-static 203.0.113.0 24 198.51.100.2\nint Gi0/3\n"
                               "shutdown\ndescription should-not-run\n", status=1)
        self.assertIn("E3004", out)
        self.assertIn(":route-impact", out)
        self.assertNotIn("should-not-run", out)

    def test_trunk(self):
        out = self.launch("simulate", "--vendor", "huawei", "--syntax", "cisco", "--trunk", "--dry-run",
                          "--file", "examples/trunk.jncli")
        self.assertIn("keep = 10   + 40   − 20,30", out)
        self.assertIn("10,20,30 → 10,40", out)
        self.assertIn("allowed 10,40", out)
        self.assertIn("实际状态", out)
        self.assertIn("allowed 10,20,30", out)

    def test_error_script(self):
        out = self.launch("simulate", "--vendor", "huawei", "--syntax", "cisco",
                          "--file", "examples/diagnostic.jncli", status=1)
        self.assertIn("E1003", out)
        self.assertIn("vlan 5000\n     ^^^^", out)
        self.assertIn("脚本第 4 行", out)

    def test_bilingual_script_redaction_covers_echo_and_debug_errors(self):
        out = self.launch("simulate", "--vendor", "huawei", "--ephemeral", "--errors", "debug",
                          data="sys\nint GE0/0/1\ndescription 机柜token=private-value\n", status=1)
        self.assertIn("E7002", out)
        self.assertIn("[redacted]", out)
        self.assertNotIn("private-value", out)

    def test_pipe_errors_use_physical_lines_and_hide_secrets(self):
        out = self.launch("simulate", "--vendor", "cisco", "--lang", "en", "--errors", "brief",
                          data="# start\n\nen\nconf t\nint Gi0/1\n  # note\ndescription password private-word\n"
                               "description should-not-run\n", status=1)
        self.assertIn("Script line 7", out)
        self.assertIn("E7002", out)
        self.assertNotIn("private-word", out)
        self.assertNotIn("should-not-run", out)

    def test_multiple_pending_plans_keep_separate_origins(self):
        out = self.launch("simulate", "--vendor", "cisco", "--manual",
                          data="en\nconf t\nvlan 47\n:plan\n:new huawei\nen\nconf t\nvlan 58\n"
                               ":diff\n:use 1\n:sessions\n", status=1)
        self.assertEqual(out.count("W7001"), 2)
        self.assertIn("会话 1 · 脚本第 3 行", out)
        self.assertIn("会话 2 · 脚本第 8 行", out)

    def test_error_reports_both_blocked_line_and_original_unconfirmed_line(self):
        out = self.launch("simulate", "--vendor", "cisco", "--ephemeral", "--lang", "en",
                          data="en\nconf t\nint Gi0/1\nshutdown\ndo show interfaces\nprivate-tail\n", status=1)
        self.assertIn("E7003", out)
        self.assertIn("Script line 5", out)
        self.assertIn("session 1 · Script line 4", out)
        self.assertEqual(out.count("W7001"), 1)
        self.assertNotIn("Try :apply", out)
        self.assertIn("--dry-run", out)
        self.assertNotIn("private-tail", out)

    def test_early_failure_preserves_origins_for_each_pending_session(self):
        out = self.launch("simulate", "--vendor", "cisco", "--manual", "--ephemeral",
                          data="en\nconf t\nvlan 10\n:new huawei\nen\nconf t\nvlan 11\n:exit\n", status=1)
        self.assertIn("脚本第 8 行", out)
        self.assertIn("会话 1 · 脚本第 3 行", out)
        self.assertIn("会话 2 · 脚本第 7 行", out)
        self.assertEqual(out.count("W7001"), 2)

    def test_discarded_plan_has_no_stale_origin(self):
        out = self.launch("simulate", "--vendor", "cisco", "--manual", "--lang", "en",
                          data="en\nconf t\nvlan 47\n:discard\nen\nconf t\nvlan 58\n:plan\n", status=1)
        self.assertEqual(out.count("W7001"), 1)
        self.assertIn("session 1 · Script line 7", out)
        self.assertNotIn("Script line 3", out)

    def test_injected_connection(self):
        for fault, code in [("connect", "E2001"), ("auth", "E2002")]:
            self.assertIn(code, self.launch("simulate", "--vendor", "cisco", "--fault", fault, status=1))

    def test_modes(self):
        self.assertEqual(self.launch("--version").strip(), f"JuiceNetCLI {__version__}")
        self.assertIn("simulation", self.launch("capabilities"))
        self.assertIn("∅", self.launch("devices", "list"))
        out = self.launch("simulate", "--vendor", "huawei", "--no-banner", "--lang", "en",
                          data="system-view\nvlan 0\n", status=1)
        self.assertNotIn("Developed", out)
        self.assertIn("Invalid parameter", out)

    def test_manual(self):
        out = self.launch("simulate", "--vendor", "cisco", "--manual", status=1,
                          data="enable\nconf t\nvlan 11\n")
        self.assertIn("pending plan discarded", out)
        self.assertNotIn("已回读验证", out)

    def test_disconnect_cannot_redirect_commands_to_another_simulator(self):
        original = Session(Simulator("cisco"))
        self.addCleanup(original.journal.close)
        workspace = Workspace(original)
        for line in ("en", "conf t", "vlan 11", "exit", ":new cisco", "en", "conf t", ":fault disconnect"):
            workspace.send(line)
        self.assertEqual(workspace.current.prompt(), original.prompt())
        state = original.device.snapshot()
        trace = list(original.device.trace)
        undo_count = len(original.undos)
        with self.assertRaisesRegex(Error, "E2003"):
            workspace.send("vlan 22")
        self.assertNotIn(workspace.active, workspace.sessions)
        self.assertIn(":use", workspace.prompt())
        self.assertNotIn("*", workspace.send(":sessions"))
        self.assertEqual(workspace.current.complete(":"), [":sessions", ":use", ":exit"])
        with self.assertRaisesRegex(Error, "E1003"):
            workspace.send(":use 2")
        for command in (":rollback", "vlan 33", ":apply 1234", ":disconnect", ":new cisco", "show vlan"):
            with self.assertRaisesRegex(Error, "E1006"):
                workspace.send(command)
        self.assertEqual(original.device.snapshot(), state)
        self.assertEqual(original.device.trace, trace)
        self.assertEqual(len(original.undos), undo_count)
        workspace.send(":use 1")
        self.assertIs(workspace.current, original)
        workspace.send(":rollback")
        self.assertNotIn(11, original.device.snapshot().vlans)

    def test_multi_session(self):
        w = Workspace(Session(Simulator("cisco")))
        w.send("en")
        w.send("conf t")
        w.send("vlan 80")
        w.send(":new huawei")
        self.assertNotIn(80, w.current.device.state.vlans)
        w.send(":use 1")
        self.assertIn(80, w.current.device.state.vlans)
        self.assertEqual(w.current.ctx.view, "vlan")
        w.send(":disconnect")
        self.assertEqual(w.current.profile.vendor, "huawei")

    def test_new_simulator_preserves_read_only_and_diagnostic_mode(self):
        workspace = Workspace(Session(Simulator("cisco", writable=False)))
        workspace.send(":errors brief")
        workspace.send(":new huawei")
        self.assertEqual(workspace.current.errors, "brief")
        workspace.send("en")
        workspace.send("conf t")
        with self.assertRaisesRegex(Error, "E7001"):
            workspace.send("vlan 90")
        self.assertFalse(workspace.current.device.trace)

    def test_new_lab_preserves_simulator_preview_and_manual_modes(self):
        preview = Workspace(Session(Simulator("cisco"), dry_run=True))
        manual = Workspace(Session(Simulator("cisco"), manual=True))
        for workspace in (preview, manual):
            for line in (":new huawei", "en", "conf t", "vlan 10"):
                workspace.send(line)
            self.assertNotIn(10, workspace.current.device.snapshot().vlans)
            self.assertFalse(workspace.current.device.trace)
        self.assertIn(10, preview.current.preview.vlans)
        self.assertIsNotNone(manual.current.pending)

    def test_sensitive_descriptions_are_not_echoed(self):
        for line in ("description password example-value", "description token=example-value",
                     "description token-lab=example-value", "description token-lab example-value",
                     "description username example-value", "description Lab secret example-value"):
            with self.subTest(line=line):
                out = self.launch("simulate", "--vendor", "cisco", "--errors", "debug", status=1,
                                  data="en\nconf t\nint gi0/1\n" + line + "\n")
                self.assertIn("E7002", out)
                self.assertNotIn("example-value", out)

    def test_demo_without_source_files(self):
        for target, expected in (("huawei", "port default vlan 10"),
                                 ("cisco", "switchport access vlan 20")):
            out = self.launch("demo", "--vendor", target)
            self.assertIn(expected, out)
            self.assertIn("已回读验证", out)
            self.assertIn("回滚成功", out)

    def test_timeout_stage_has_no_process_or_input_data(self):
        self.assertEqual(probe_phase(None), "startup")
        self.assertEqual(probe_phase("JNCLI_PROBE private-value"), "startup")
        body = b"JNCLI_PROBE pipe\r\nJNCLI_PROBE reader\r\ntrace with private-value \xff"
        self.assertEqual(probe_phase(body), "reader")
        self.assertEqual(probe_phase("JNCLI_PROBE first-ready\nJNCLI_PROBE first-sent"), "first-sent")
        self.assertEqual(probe_phase("JNCLI_PROBE ctrl-z-ready"), "ctrl-z-ready")
        self.assertEqual(probe_phase("JNCLI_PROBE ctrl-z-queued"), "ctrl-z-queued")

    @unittest.skipUnless(find_spec("prompt_toolkit"), "optional terminal dependency")
    def test_prompt_toolkit_completion_history_and_ctrl_z(self):
        # Some restricted Windows environments stall while asyncio sets up its event loop.
        try:
            result = subprocess.run([sys.executable, str(ROOT / "tests" / "prompt_probe.py")],
                                    cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT / "src"),
                                                  "PYTHONUTF8": "1"},
                                    stdin=subprocess.DEVNULL, capture_output=True, encoding="utf8",
                                    timeout=20, check=False)
        except subprocess.TimeoutExpired as exc:
            phase = probe_phase(exc.stderr)
            self.fail(f"Optional terminal timed out after 20s at {phase}. Try jncli start --basic-terminal.")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr.count("JNCLI_PROBE done"), 2)
        for label in ("first-sent", "first-queued", "ctrl-z-sent", "ctrl-z-queued"):
            self.assertIn("JNCLI_PROBE " + label, result.stderr)

    def test_basic_reader_skips_optional_terminal(self):
        workspace = Workspace(Session(Simulator("cisco")))
        with patch("juicenetcli.terminal._basic_reader", return_value=input) as fallback:
            self.assertIs(reader(workspace, basic=True), input)
            fallback.assert_called_once_with(workspace)

    def test_basic_terminal_option(self):
        for args in (["start"], ["simulate", "--vendor", "cisco"], ["connect", "lab.invalid"]):
            with self.subTest(args=args):
                self.assertTrue(arguments().parse_args([*args, "--basic-terminal"]).basic_terminal)
                self.assertFalse(arguments().parse_args([*args, "--enhanced-terminal"]).basic_terminal)
                self.assertEqual(arguments().parse_args(args).basic_terminal, os.name == "nt")

    def test_windows_history_draft_and_completion_without_console_io(self):
        from types import SimpleNamespace

        from juicenetcli.terminal import _windows_input

        s = Session(Simulator("cisco"))
        self.addCleanup(s.journal.close)

        def edit(keys):
            console = SimpleNamespace(getwch=iter(keys + "\r").__next__)
            with patch.dict(sys.modules, {"msvcrt": console}), patch("builtins.print"):
                return _windows_input(Workspace(s), "> ")

        self.assertEqual(edit("sho\xe0P"), "sho")
        self.assertEqual(edit("sho\xe0H"), "sho")
        s.run("show vlan")
        original = list(s.history)
        self.assertEqual(edit("sho vlan" + "\xe0K" * 5 + "\xe0H\xe0Pw"), "show vlan")
        self.assertEqual(edit("show ver\xe0H\xe0P"), "show ver")
        self.assertEqual(edit("vla\xe0Gshow \xe0On"), "show vlan")
        self.assertEqual(edit("show vlan\xe0K\xe0K\t"), "show vlan ")
        self.assertEqual(edit("sho vlan" + "\xe0K" * 5 + "\t"), "show vlan")
        self.assertEqual(edit("show vlx\xe0K\t"), "show vlx")
        self.assertEqual(edit("  :new h\t"), "  :new huawei ")
        self.assertEqual(edit("\xe0H!\xe0H"), "show vlan!")
        self.assertEqual(list(s.history), original)

    def test_pending_session_marker_and_exit_hint_follow_only_the_live_plans(self):
        for lang, label in (("zh", "[待确认]"), ("en", "[Pending]")):
            s = Session(Simulator("cisco"), lang=lang, manual=True)
            self.addCleanup(s.journal.close)
            w = Workspace(s)
            for command in ("en", "conf t", "hostname FutureLab", ":new huawei"):
                w.send(command)
            other = w.current
            plan, code = s.pending, s.code
            self.assertIsNotNone(plan)
            self.assertTrue(code)
            rows = w.send(":sessions").splitlines()
            self.assertIn(label, rows[0])
            self.assertNotIn(label, rows[1])
            self.assertTrue(rows[1].startswith("* 2 "))
            with self.assertRaisesRegex(Error, "E7003") as blocked:
                w.send(":exit")
            detail = blocked.exception.d
            self.assertEqual(detail.suggestions, (":sessions", ":use 1", ":plan"))
            self.assertIn("会话 1" if lang == "zh" else "session 1", detail.render(lang))
            self.assertNotIn("无效" if lang == "zh" else "Invalid", detail.render(lang))
            for value in (code, "FutureLab"):
                self.assertNotIn(value, "\n".join(rows) + detail.render(lang, "standard"))
            self.assertIs(w.current, other)
            self.assertIs(s.pending, plan)
            self.assertEqual(s.code, code)
            for command in ("en", "conf t", "vlan 42"):
                w.send(command)
            self.assertEqual(w.send(":sessions").count(label), 2)
            with self.assertRaisesRegex(Error, "E7003") as active:
                w.send(":exit")
            self.assertEqual(active.exception.d.suggestions, (":plan", ":discard"))
            self.assertIn("2", active.exception.d.root_cause)
            w.send(":discard")
            self.assertEqual(w.send(":sessions").count(label), 1)
            w.send(":use 1")
            w.send(":discard")
            self.assertNotIn(label, w.send(":sessions"))
            self.assertFalse(s.device.trace or other.device.trace)
            w.send(":exit")
            self.assertFalse(w.sessions)

    def test_apply_confirmation_errors_distinguish_missing_and_pending_plans(self):
        for lang, missing, rejected in (("zh", "没有待确认", "执行确认码无效"),
                                       ("en", "No plan is awaiting", "Invalid apply confirmation")):
            s = Session(Simulator("cisco"), lang=lang, manual=True)
            self.addCleanup(s.journal.close)
            with self.assertRaisesRegex(Error, "E7003") as empty:
                s.run(":apply wrong")
            self.assertIn(missing, empty.exception.d.render(lang))
            for command in ("en", "conf t", "vlan 42"):
                s.run(command)
            plan = s.pending
            with self.assertRaisesRegex(Error, "E7003") as bad:
                s.run(":apply wrong")
            self.assertIn(rejected, bad.exception.d.render(lang))
            self.assertIsNotNone(plan)
            self.assertIs(s.pending, plan)
            self.assertFalse(s.device.trace)

    def test_live_session_numbers_are_visible_and_complete_without_switching(self):
        s = Session(Simulator("cisco"))
        self.addCleanup(s.journal.close)
        workspace = Workspace(s)
        self.assertEqual(workspace.prompt(), s.prompt())
        workspace.send(":new cisco")
        second = workspace.current
        self.assertEqual(s.prompt(), second.prompt())
        self.assertEqual(workspace.prompt(), "[2] " + second.prompt())
        self.assertEqual(workspace.send(":use ?"), ":use 1  :use 2")
        self.assertEqual(workspace.complete("  :use 1"), [":use 1"])
        self.assertEqual(workspace.send(":use 9?"), "∅")
        self.assertIs(workspace.current, second)
        self.assertFalse(s.device.trace or second.device.trace)
        workspace.send(":use 1")
        self.assertEqual(workspace.prompt(), "[1] " + s.prompt())
        workspace.send(":disconnect")
        self.assertEqual(workspace.prompt(), second.prompt())
        self.assertEqual(workspace.complete(":use "), [":use 2"])
        self.assertFalse(workspace.complete(":use 1"))
        with self.assertRaisesRegex(Error, "E1003"):
            workspace.send(":use 1")
        self.assertIs(workspace.current, second)

    def test_windows_number_completion_uses_the_workspace_and_only_edits_the_line(self):
        from types import SimpleNamespace

        from juicenetcli.terminal import _windows_input

        s = Session(Simulator("cisco"))
        self.addCleanup(s.journal.close)
        w = Workspace(s)
        w.send(":new huawei")
        console = SimpleNamespace(getwch=iter("  :use 1\t\r").__next__)
        with patch.dict(sys.modules, {"msvcrt": console}), patch("builtins.print"):
            command = _windows_input(w, "> ")
        self.assertEqual(command, "  :use 1 ")
        self.assertEqual(w.active, 2)
        w.send(command)
        self.assertEqual(w.active, 1)

    def test_terminal_modes_are_mutually_exclusive(self):
        out = self.launch("start", "--enhanced-terminal", "--basic-terminal", status=2)
        self.assertIn("--enhanced-terminal", out)
        self.assertIn("--basic-terminal", out)

    @unittest.skipUnless(os.name == "nt", "Windows console")
    def test_windows_default_menu_uses_console_without_prompt_toolkit(self):
        from io import StringIO

        from juicenetcli.main import main

        with (
            patch("sys.argv", ["jncli", "start"]),
            patch("builtins.input", return_value="3"),
            patch("builtins.print"),
            patch("sys.stdin", StringIO()),
            patch.object(sys.stdin, "isatty", return_value=True),
            patch("msvcrt.getwch", side_effect="ena\t\rconf t\r\x1ashow vlan\r\xe0H\r:exit\r"),
            patch.object(Workspace, "send", autospec=True, side_effect=Workspace.send) as sent,
        ):
            self.assertEqual(main(), 0)
            self.assertEqual([call.args[1].strip() for call in sent.call_args_list],
                             ["enable", "conf t", "end", "show vlan", "show vlan", ":exit"])

    def test_interactive_basic_terminal_and_script_input(self):
        from io import StringIO

        from juicenetcli.terminal import shell

        session = Session(Simulator("huawei"))
        stream = StringIO("display vlan\n:exit\n")
        with patch("sys.stdin", stream), patch("sys.stdout", StringIO()), \
                patch.object(stream, "isatty", return_value=True), \
                patch("juicenetcli.terminal._basic_reader", return_value=input) as fallback:
            self.assertEqual(shell(session, stream, basic=True), 0)
            fallback.assert_called_once()
        self.assertIn("display vlan", session.history)
        with patch("sys.stdout", StringIO()), patch("juicenetcli.terminal.reader") as read:
            self.assertEqual(shell(session, StringIO(":exit\n"), basic=True), 0)
            read.assert_not_called()

    def test_basic_terminal_menu_practice(self):
        from juicenetcli.start import start

        with patch("builtins.input", return_value="3"), patch("builtins.print"), \
                patch("juicenetcli.start.shell", return_value=0) as practice:
            self.assertEqual(start("zh", Journal(), basic=True), 0)
            self.assertTrue(practice.call_args.kwargs["basic"])

    def test_no_credentials(self):
        s = Session(Simulator("cisco"))
        with self.assertRaises(Error) as e:
            s.run("username [private-data]")
        self.assertNotIn("private-data", e.exception.d.render("en", "debug"))
        self.assertNotIn("private-data", s.run(":history"))
        s.run("enable")
        s.run("configure terminal")
        s.run("interface gi0/1")
        s.run("description username-lab")
        self.assertEqual(s.device.state.ports[s.ctx.target].description, "username-lab")

    def test_missing_file(self):
        out = self.launch("simulate", "--vendor", "cisco", "--file", "no-such.jncli", status=1)
        self.assertIn("E1005", out)
        self.assertNotIn("E1003", out)

    def test_inventory_persistence(self):
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / "inventory.sqlite3"
            db = Journal(path)
            db.register("lab.example.invalid:22", "cisco")
            db.close()
            db = Journal(path)
            self.assertIn("lab.example.invalid", db.devices())
            db.close()
