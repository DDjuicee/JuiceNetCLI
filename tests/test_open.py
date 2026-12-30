"""The interactive launcher chooses a read-only destination. Streams remain offline."""
import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from juicenetcli.main import main
from juicenetcli.parser import QUERIES

EXAMPLES = Path(__file__).parents[1] / "examples" / "replay"


class OpenTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.audit = self.root / "audit"
        self.hosts = self.root / "可信 hosts"
        self.hosts.write_text("", encoding="utf8")

    def invoke(self, text, *args, tty=True, output_console=True, status=0, target=None):
        stream, out, err = io.StringIO(text), io.StringIO(), io.StringIO()
        calls = []

        def reply(argv, **kw):
            self.assertIsNotNone(target, "unexpected subprocess")
            self.assertFalse(kw["shell"])
            self.assertIn("StrictHostKeyChecking=yes", argv)
            self.assertIn("BatchMode=yes", argv)
            self.assertIn("PreferredAuthentications=publickey", argv)
            self.assertEqual(argv[-2], "edge.example.invalid")
            calls.append(argv)
            key = {v: k for k, v in QUERIES[target].items()}[argv[-1]]
            return subprocess.CompletedProcess(argv, 0, (EXAMPLES / f"{target}-{key}.txt").read_bytes(), b"")

        with (patch.object(sys, "argv", ["jncli", *args]), patch.object(sys, "stdin", stream),
              patch.object(stream, "isatty", return_value=tty), patch.object(out, "isatty", return_value=output_console),
              patch("juicenetcli.terminal.reader", return_value=input),
              patch.dict(os.environ, {"JNCLI_HOME": str(self.audit)}),
              patch("juicenetcli.ssh.subprocess.run", side_effect=reply),
              patch("socket.socket") as socket, patch("subprocess.Popen") as child,
              redirect_stdout(out), redirect_stderr(err)):
            self.assertEqual(main(), status, out.getvalue() + err.getvalue())
        socket.assert_not_called()
        child.assert_not_called()
        return out.getvalue(), err.getvalue(), calls

    def test_no_arguments_offers_the_three_read_only_destinations_and_exits_on_blank_input(self):
        out, err, calls = self.invoke("\n")
        self.assertFalse(calls or err or self.audit.exists())
        for word in ("eNSP", "Cisco IOS", "Huawei VRP", "SSH", "只读"):
            self.assertIn(word, out)
        for word in ("DEMO", "第一次使用", "自动演示", "SIMULATION"):
            self.assertNotIn(word, out)

    def test_both_directions_use_the_same_ssh_policy_and_no_initial_inventory_probe(self):
        for choice, target, syntax, query in (("H", "huawei", "Cisco IOS", "sh ip int br"),
                                              ("c", "cisco", "Huawei VRP", "dis ip int br")):
            with self.subTest(target=target):
                data = f'{choice}\nedge.example.invalid\noperator\n2222\n"{self.hosts}"\nCONNECT\n{query}\n:exit\n'
                out, err, calls = self.invoke(data, "open", "--basic-terminal", "--lang", "en", "--ephemeral",
                                              target=target)
                self.assertFalse(err or self.audit.exists())
                self.assertIn(syntax, out)
                self.assertIn("SSH READ-ONLY", out)
                self.assertEqual([a[-1] for a in calls], [QUERIES[target]["version"], QUERIES[target]["brief"]])
                for argv in calls:
                    self.assertIn("2222", argv)
                    self.assertIn("operator", argv)
                    self.assertIn(f'UserKnownHostsFile="{self.hosts.resolve().as_posix()}"', argv)
                self.assertIn("IP-Address" if choice == "H" else "IP Address/Mask", out)

    def test_ssh_defaults_preserve_normal_connection_registration(self):
        out, err, calls = self.invoke("h\nedge.example.invalid\n\n\n\n连接\n:exit\n", "open",
                                      "--basic-terminal", target="huawei")
        self.assertIn("SSH READ-ONLY", out)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][-1], "display version")
        self.assertIn("22", calls[0])
        self.assertNotIn("-l", calls[0])
        self.assertFalse(any("UserKnownHostsFile" in arg for arg in calls[0]))
        self.assertFalse(err)
        self.assertTrue((self.audit / "audit.sqlite3").is_file())

    def test_confirmation_displays_the_address_port_and_input_direction(self):
        for choice, direction in (("H", "Cisco IOS → Huawei VRP"), ("C", "Huawei VRP → Cisco IOS")):
            with self.subTest(choice=choice):
                data = f"{choice}\n2001:db8::1\nops\n2222\n\n\n0\n"
                out, err, calls = self.invoke(data, "open", "--lang", "en")
                self.assertFalse(err or calls or self.audit.exists())
                self.assertIn(f"{direction}   /   [2001:db8::1]:2222", out)
                self.assertIn("Press Enter to cancel", out)
                self.assertNotIn("ops", out)

    def test_control_characters_cannot_change_the_destination_or_confirm(self):
        for data in ("h\nedge.example.invalid\t", "e\nabc.topo\nEdge\x1b[31m7",
                     "h\nedge.example.invalid\noperator\n\n\nCONNECT\t", "e\n" + "a" * 1025):
            with self.subTest(choice=data[:1]):
                out, err, calls = self.invoke(data + "\n0\n", "open")
                self.assertIn("E1003", err)
                self.assertNotIn("\x1b", out + err)
                self.assertFalse(calls or self.audit.exists())

    def test_cancel_at_any_prompt_including_confirmation_never_connects_or_registers(self):
        items = ["h", "edge.example.invalid", "operator", "22", ""]
        for pos in range(1, len(items)+1):
            with self.subTest(pos=pos):
                _, _, calls = self.invoke("\n".join([*items[:pos], ":exit", "0", ""]), "open")
                self.assertFalse(calls or self.audit.exists())
        for answer in ("", "yes", "bad", "0"):
            _, _, calls = self.invoke("\n".join([*items, answer, "0", ""]), "open")
            self.assertFalse(calls or self.audit.exists())

    def test_launcher_cannot_turn_pending_text_into_arguments_or_network_paths(self):
        for value in ("H\n--help", "C\nhost;echo", "H\nhost\n-oForwardAgent=yes",
                      "H\nhost\nuser\n65536", "C\nedge\n\n-1", "C\nhost\n\n22\n//private.invalid/file",
                      "E\n//private.invalid/x.topo", "E\n--help", "e\nabc.topo\n--help"):
            with self.subTest(answer=value):
                out, err, calls = self.invoke(value + "\n0\n", "open")
                self.assertFalse(calls or self.audit.exists())
                self.assertIn("E1003", out + err)
                self.assertNotIn("private.invalid", out + err)
                self.assertNotIn("Traceback", out + err)
                self.assertNotIn("usage:", out + err)

    def test_ensp_accepts_a_quoted_local_path_and_both_syntaxes_without_ssh_setup(self):
        project = self.root / "实验 private-value;project.topo"
        with patch("juicenetcli.ensp_live.run_console", return_value=0) as live:
            out, err, calls = self.invoke(f'e\n"{project}"\nEdge7\n', "open", "--lang", "en")
        self.assertFalse(calls or err or self.audit.exists())
        self.assertNotIn("private-value", out)
        self.assertEqual(live.call_args.args, (project, "Edge7", None))
        self.assertIsNone(live.call_args.kwargs["syntax"])
        self.assertEqual(live.call_args.kwargs["lang"], "en")

    def test_piped_input_cannot_select_a_device_and_legacy_offline_choices_still_work(self):
        for tty, output in ((False, True), (False, False)):
            with self.subTest(tty=tty, stdout=output), patch("juicenetcli.ensp_live.run_console") as live:
                _, err, calls = self.invoke("E\nedge.topo\nEdge7\n", "open", tty=tty,
                                             output_console=output, status=1)
                self.assertFalse(calls)
                live.assert_not_called()
                self.assertIn("E1003", err)
        for key in ("L\n0\n", "2\n0\n"):
            out, _, calls = self.invoke(key, "open")
            self.assertIn("本机练习", out)
            self.assertFalse(calls or self.audit.exists())

    def test_explicit_offline_start_and_redirected_output_never_show_destination_choices(self):
        for options, sink in ((["start"], True), (["open"], False)):
            out, _, calls = self.invoke("H\n0\n", *options, output_console=sink)
            self.assertFalse(calls or self.audit.exists())
            self.assertIn("本机练习", out)
            self.assertNotIn("CONNECT", out)

    def test_invalid_ssh_port_redisplays_menu_without_printing_free_form_values(self):
        out, err, calls = self.invoke("C\nedge.example.invalid\noperator\nprivate-value\n0\n", "open")
        self.assertFalse(calls or self.audit.exists())
        self.assertIn("E1003", out + err)
        self.assertNotIn("private-value", out + err)

    def test_no_interactive_shell_command_or_password_field(self):
        for answer in ("ssh user@host", "device -F config", "echo bogus | more", "host$HOME", "https://edge"):
            out, err, calls = self.invoke("h\n" + answer + "\n0\n", "open", "--lang", "en")
            self.assertFalse(calls or self.audit.exists())
            self.assertIn("E1003", out + err)
            self.assertNotIn(answer, out + err)
            self.assertNotIn("Password:", out)

    def test_interrupted_selection_returns_the_interrupt_exit_code_without_io(self):
        with patch("builtins.input", side_effect=KeyboardInterrupt):
            out, err, calls = self.invoke("", "open", status=130)
            self.assertFalse(calls or self.audit.exists())
            self.assertNotIn("Traceback", out + err)

    def test_eof_in_incomplete_selector_never_uses_default_device(self):
        for inputs in ("", ":exit\n", "e\n", "h\nedge.example.invalid\n", "c\nedge.example.invalid\noperator\n22\n\n"):
            out, err, calls = self.invoke(inputs, "open")
            self.assertFalse(calls or self.audit.exists())
            self.assertNotIn("Traceback", out + err)

    def test_basic_and_enhanced_terminal_preferences_are_forwarded_to_the_session(self):
        for option, basic in (("--basic-terminal", True), ("--enhanced-terminal", False)):
            with patch("juicenetcli.main.shell", return_value=0) as terminal:
                _, err, calls = self.invoke("h\nedge.example.invalid\n\n\n\nconnect\n", "open",
                                             "--ephemeral", option, target="huawei")
                self.assertEqual(len(calls), 1)
                self.assertFalse(err)
                self.assertIs(terminal.call_args.kwargs["basic"], basic)
                self.assertEqual(terminal.call_args.args[0].ctx.syntax, "cisco")

    def test_noninteractive_numbered_checks_preserve_both_languages(self):
        for language in ("zh", "en"):
            out, err, calls = self.invoke("6\n0\n", "open", "--lang", language, tty=False)
            self.assertFalse(err or calls or self.audit.exists())
            self.assertIn("6/6", out)
