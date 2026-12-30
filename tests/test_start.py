"""The beginner entry point must remain offline and show only checked outcomes."""
import io
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
import venv
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from juicenetcli import __version__
from juicenetcli.errors import Error
from juicenetcli.main import main
from juicenetcli.simulator import Simulator

ROOT = Path(__file__).parents[1]


class StartTests(unittest.TestCase):
    def launch(self, *args, data="", status=0, tty=False):
        stream = io.StringIO(data)
        out, err = io.StringIO(), io.StringIO()
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {"JNCLI_HOME": str(Path(tmp) / "audit")}),
            patch("sys.argv", ["jncli", *args]),
            patch("sys.stdin", stream),
            patch.object(stream, "isatty", return_value=tty),
            patch("subprocess.run") as child, patch("juicenetcli.ssh.OpenSSH") as ssh,
            redirect_stdout(out), redirect_stderr(err),
        ):
            result = main()
            self.assertEqual(result, status, out.getvalue() + err.getvalue())
            self.assertFalse((Path(tmp) / "audit").exists())
            child.assert_not_called()
            ssh.assert_not_called()
        return out.getvalue(), err.getvalue()

    def test_redirected_menu_does_not_skip_remaining_commands_or_lose_line_numbers(self):
        for data, number, code in (
            ("3\n:exit\nprivate-tail\n", 3, "E1002"),
            ("0\n# note\n\nprivate-tail\n", 4, "E1002"),
            ("4\nsys\nvlan 5000\n", 3, "E1003"),
            ("5\nen\nconf t\nvlan 5000\n", 4, "E1003"),
            ("7\n?\n:exit\n3\nen\nconf t\nvlan 5000\n", 7, "E1003"),
        ):
            with self.subTest(line=number, code=code), tempfile.TemporaryFile("w+b") as stream:
                stream.write(data.replace("\n", "\r\n").encode("utf-8-sig"))
                stream.seek(0)
                result = subprocess.run([sys.executable, "-m", "juicenetcli", "start", "--lang", "en"],
                                        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
                                        cwd=ROOT, stdin=stream, capture_output=True, timeout=20, check=False)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(f"Script line {number}".encode(), result.stderr)
                self.assertIn(code.encode(), result.stderr)
                self.assertNotIn(b"private-tail", result.stdout + result.stderr)

    def test_hidden_characters_rejected_before_answer_normalization(self):
        for args, data, line in ((("start",), "\u20280\n", 1), (("start",), "7\nen\u2028\n", 2),
                                 (("practice",), "en\nconf\u2028t\n", 2)):
            out, err = self.launch(*args, data=data, status=1)
            self.assertIn(f"脚本第 {line} 行", err)
            self.assertIn("E1003", err)
            self.assertNotIn("练习通过", out)

    def test_guided_files_must_finish_and_cannot_hide_unexecuted_lines(self):
        answers = ("en\nconf t\nvlan 10\nexit\nint GE0/0/1\nsw acc vlan 10\n"
                   ":verify\n:rollback preview\n:rollback\n:rollback\n")
        for action, data, status, message in (
            ("start", "7\n?\nen\n", 1, "Script line 4"),
            ("start", "8\nsystem-view\n", 1, "Script line 3"),
            ("practice", "?\nen\n", 1, "Script line 3"),
            ("practice", answers + "private-tail\n", 1, "Script line 11"),
            ("practice", "?\n" + answers + "# comment\n\nprivate-tail\n", 1, "Script line 14"),
            ("practice", answers + "# comment\n\n", 0, ""),
            ("start", "7\n:exit\n0\n", 0, ""),
            ("start", "7\n" + answers + "0\n", 0, ""),
        ):
            with self.subTest(action=action, tail=message), tempfile.TemporaryFile("w+b") as stream:
                stream.write(data.replace("\n", "\r\n").encode("utf-8-sig"))
                stream.seek(0)
                result = subprocess.run([sys.executable, "-m", "juicenetcli", action, "--lang", "en"],
                                        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
                                        cwd=ROOT, stdin=stream, capture_output=True, timeout=20, check=False)
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertIn(message.encode(), result.stderr)
                self.assertNotIn(b"private-tail", result.stdout + result.stderr)
                self.assertEqual(b"Practice complete" in result.stdout, status == 0 and answers in data)
                if "private-tail" in data:
                    self.assertIn(b"E1002", result.stderr)
        out, _ = self.launch("practice", data=answers + "private-tail\n")
        self.assertIn("练习通过", out)
        self.assertNotIn("private-tail", out)

    def test_menu_pipe_eof_during_a_lesson_is_not_a_successful_exit(self):
        for choice, first in (("7", "en"), ("8", "sys"), ("12", "en"), ("13", "sys")):
            with self.subTest(choice=choice):
                data = f"# menu\r\n{choice}\r\n?\r\n# note\r\n{first}\r\n"
                result = subprocess.run([sys.executable, "-m", "juicenetcli", "start", "--lang", "en"],
                                        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
                                        cwd=ROOT, input=data.encode("utf-8-sig"), capture_output=True,
                                        timeout=20, check=False)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(b"Script line 6 is missing", result.stderr)
                self.assertIn(b"Practice incomplete", result.stdout)
                self.assertNotIn(b"Practice complete", result.stdout)
        out, err = self.launch("practice", "--lang", "en", data="en\n", status=1)
        self.assertIn("Script line 2 is missing", err)
        self.assertNotIn("Practice complete", out)

    def test_piped_menu_requires_a_choice_and_rejects_bad_answers_immediately(self):
        for data in ("", "# note\n", "# note\n  # another\n"):
            for regular in (True, False):
                with patch("juicenetcli.main._regular_file", return_value=regular):
                    _, err = self.launch("start", data=data, status=1)
                    self.assertIn("E1003", err)
        for action, data, number in (("start", "# menu\ninvalid-private\n1\n", 2),
                                     ("start", "7\n?\ninvalid-private\nen\n:exit\n0\n", 3),
                                     ("practice", "# lesson\ninvalid-private\nen\n", 2)):
            out, err = self.launch(action, data=data, status=1)
            self.assertIn(f"脚本第 {number} 行", err)
            self.assertNotIn("invalid-private", out + err)
            self.assertNotIn("已恢复到演示前", out)
        self.launch("start", data="# header\n6\n")
        self.launch("start", data="12\n:exit\n0\nunread\n")
        self.launch("start", data="0\nunread\n")

    def test_null_device_input_never_counts_as_a_completed_session(self):
        for args, expected in (
            (["start"], b"E1003"),
            (["practice"], b"Script line 1 is missing"),
            (["simulate", "--vendor", "cisco", "--ephemeral"], b"E1003"),
        ):
            with self.subTest(command=args[0]):
                result = subprocess.run([sys.executable, "-m", "juicenetcli", *args, "--lang", "en"],
                                        env={**os.environ, "PYTHONPATH": str(ROOT / "src")}, cwd=ROOT,
                                        stdin=subprocess.DEVNULL, capture_output=True, timeout=15, check=False)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(expected, result.stderr)
                self.assertNotIn(b"Practice complete", result.stdout)

    @unittest.skipUnless(os.name == "nt", "Windows console handle")
    def test_console_mode_classifies_redirected_handles_without_changing_them(self):
        from juicenetcli.terminal import is_console

        with open(os.devnull, encoding="utf8") as stream, patch.object(stream, "isatty", return_value=True):
            self.assertFalse(is_console(stream))
            with patch("ctypes.WinDLL") as library:
                mode = library.return_value.GetConsoleMode
                mode.return_value = 1
                self.assertTrue(is_console(stream))
                mode.assert_called_once()
                library.return_value.SetConsoleMode.assert_not_called()

    def test_live_pipe_can_stay_open_after_exit_or_a_completed_lesson(self):
        lesson = (ROOT / "examples/practice-trunk-cisco.jncli").read_text(encoding="utf8")
        for args, data in ((["start"], "0\n"), (["start"], "3\n:exit\n"),
                           (["practice", "--vendor", "cisco", "--lesson", "trunk"], lesson)):
            with (self.subTest(args=args, first=data[:1]),
                  tempfile.TemporaryFile("w+b") as errors,
                  subprocess.Popen([sys.executable, "-m", "juicenetcli", *args],
                                   env={**os.environ, "PYTHONPATH": str(ROOT / "src"),
                                        "PYTHONIOENCODING": "cp1252"},
                                   cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                   stderr=errors) as child):
                try:
                    child.stdin.write(data.replace("\r\n", "\n").encode("utf8"))
                    child.stdin.flush()
                    # A live producer may not close its input until the consumer has exited.
                    result = child.wait(timeout=15)
                    errors.seek(0)
                    self.assertEqual(result, 0, errors.read().decode("utf8", errors="replace"))
                finally:
                    if child.poll() is None:
                        child.kill()
                        child.wait(timeout=5)

    def test_stream_menu_keeps_immediate_exit_and_counts_menu_lines(self):
        out, _ = self.launch("start", data="3\n:exit\nprivate-tail\n")
        self.assertNotIn("private-tail", out)
        _, err = self.launch("start", data="3\nen\nconf t\nvlan 5000\n", status=1)
        self.assertIn("脚本第 4 行", err)

    def test_enter_runs_real_translation_and_restores_the_whole_lab(self):
        device = Simulator("huawei")
        before = device.snapshot()
        with patch("juicenetcli.start.Simulator", return_value=device):
            out, err = self.launch("start", data="\n0\n")
        self.assertEqual(err, "")
        self.assertIn(f"JuiceNetCLI v{__version__}", out)
        self.assertIn("第一次使用", out)
        self.assertIn("不会连接真实设备", out)
        self.assertIn("switchport access vlan 10", out)
        self.assertIn("port default vlan 10", out)
        self.assertIn("已恢复到演示前", out)
        self.assertNotIn("JuiceNetCLI Session", out)
        self.assertTrue(device.trace)
        self.assertEqual(device.snapshot(), before)

    def test_guided_trunk_both_directions_compare_preview_to_readback_without_writing(self):
        for choice, vendor, answers, native in (
                ("12", "huawei", "en\nconf t\nint GE0/0/2\n?\nsw tr al vl 40,10\n:preview ports\ndo sh int\n",
                 "port trunk allow-pass vlan 40"),
                ("13", "cisco", ("sys\nint Gi0/2\n?\nport tr allow-pass vl 40\nundo port tr allow-pass vl 30 20\n"
                                ":preview ports\ndis int\n"), "switchport trunk allowed vlan add 40")):
            for args, data, done in (
                (("start",), choice + "\n" + answers + ":discard\n0\n", "已丢弃预演，实际放行列表仍为"),
                (("practice", "--lesson", "trunk", "--vendor", vendor, "--lang", "en"),
                 answers + ":discard\n", "Actual VLANs remain 10, 20, 30. No writes.")):
                device = Simulator(vendor, trunk=True)
                original = device.snapshot()
                with patch("juicenetcli.practice.Simulator", return_value=device):
                    out, err = self.launch(*args, data=data)
                self.assertEqual(err, "")
                self.assertIn(native, out)
                self.assertIn("allowed 10,40", out)
                self.assertIn("allowed 10,20,30", out)
                self.assertIn(done, out)
                self.assertFalse(device.trace)
                self.assertEqual(device.snapshot(), original)

    def test_trunk_lesson_files_work_in_order_and_reject_the_other_target(self):
        for vendor in ("huawei", "cisco"):
            text = (ROOT / f"examples/practice-trunk-{vendor}.jncli").read_text(encoding="utf8")
            with patch("juicenetcli.main._regular_file", return_value=True):
                args = ("practice", "--lesson", "trunk", "--vendor")
                out, err = self.launch(*args, vendor, data=text)
                self.assertEqual(err, "")
                self.assertIn("练习通过", out)
                other = "huawei" if vendor == "cisco" else "cisco"
                out, err = self.launch(*args, other, data=text, status=1)
                self.assertIn("脚本第 2 行", err)
                self.assertNotIn("练习通过", out)

    def test_trunk_lesson_rejects_bad_steps_and_divergent_candidate(self):
        from juicenetcli.session import Session

        data = "en\nconf t\nint GE0/0/2\nsw tr al vl 10,40\n:preview ports\ndo show interfaces\n:discard\n"
        args = ("practice", "--lesson", "trunk")
        with patch("juicenetcli.main._regular_file", return_value=True):
            for invalid, line in ((data.replace("10,40", "10,30"), 4),
                                  (data.replace(":preview ports", ":apply 000000"), 5),
                                  (data.removesuffix(":discard\n"), 7), (data + "private-tail\n", 8)):
                out, err = self.launch(*args, data=invalid, status=1)
                self.assertIn(f"脚本第 {line} 行", err)
                self.assertNotIn("练习通过", out)
                self.assertNotIn("private-tail", out + err)
        run = Session.run

        def wrong(s, cmd):
            output = run(s, cmd)
            if s.preview:
                s.preview.ports[s.ctx.target].allowed = frozenset({10})
            return output

        def wrong_readback(s, cmd):
            return run(s, cmd).replace("allowed 10,20,30", "allowed 10,20,300")

        for fault in (wrong, wrong_readback):
            with patch.object(Session, "run", fault):
                out, err = self.launch(*args, data=data, status=1)
            self.assertIn("E6001", err)
            self.assertNotIn("练习通过", out)

    def test_guided_practice_grades_both_directions_and_restores_the_original(self):
        for vendor, answers, native in (
            ("huawei", "en\nconf t\nvlan 10\nexit\nint GigabitEthernet0/0/1\nsw acc vlan 10\n",
             "port default vlan 10"),
            ("cisco", "sys\nvlan 10\nquit\nint Gi0/1\nport default vlan 10\n", "switchport access vlan 10"),
        ):
            device = Simulator(vendor)
            original = device.snapshot()
            tail = ":verify\n:rollback preview\n:rollback\n:rollback\n"
            with patch("juicenetcli.practice.Simulator", return_value=device):
                out, err = self.launch("practice", "--vendor", vendor, "--lang", "en", data=answers + tail)
            self.assertIn("Practice complete", out)
            self.assertIn(native, device.trace)
            self.assertEqual(device.snapshot(), original)
            self.assertEqual(err, "")

    def test_guided_practice_never_executes_wrong_answers(self):
        device = Simulator("huawei")
        commands = ("?\n:hint\n:raw\n:syntax huawei\nen\nconf t\nvlan 35\nvlan 10\nexit\n"
                    "interface GE0/0/2\nint GE0/0/1\ndescription password private-value\n"
                    "sw acc vlan 10\n:rollback\n:verify\n:rollback preview\n:rollback\n:rollback\n")
        with patch("juicenetcli.practice.Simulator", return_value=device):
            out, err = self.launch("practice", data=commands, tty=True)
        self.assertIn("练习通过", out)
        self.assertIn("示例 enable", out)
        self.assertIn("未执行", out)
        self.assertNotIn("private-value", out + err)
        self.assertNotIn("vlan 35", device.trace)
        self.assertEqual(len(device.trace), 4)

    def test_cancel_eof_and_failed_undo_cannot_claim_success(self):
        for choice in ("7", "8"):
            out, _ = self.launch("start", data=choice + "\n:exit\n0\n")
            self.assertIn("练习未完成", out)
            self.assertNotIn("练习通过", out)
        for data in ("en\n", ":exit\n"):
            out, _ = self.launch("practice", data=data, status=1)
            self.assertIn("练习未完成", out)
        data = "en\nconf t\nvlan 10\nexit\nint GE0/0/1\nsw acc vlan 10\n:verify\n:rollback preview\n:rollback\n"
        with patch("juicenetcli.practice.Simulator", return_value=Simulator("huawei", "rollback")):
            out, err = self.launch("practice", data=data, status=1)
        self.assertIn("E6002", err)
        self.assertNotIn("练习通过", out)

    def test_interactive_no_arguments_opens_the_menu(self):
        out, _ = self.launch(data="2\n0\n", tty=True)
        self.assertIn("port default vlan 20", out)
        self.assertIn("switchport access vlan 20", out)
        self.assertIn("已恢复到演示前", out)

    def test_menu_can_launch_both_practice_modes_and_trunk(self):
        for choice, expected in (("3", "Cisco IOS"), ("4", "Huawei VRP"), ("5", "10,20,30")):
            out, _ = self.launch("start", data=choice + "\n:device info\n" +
                                 ("show interfaces\n" if choice == "5" else "") + ":exit\n")
            self.assertIn(expected, out)
            self.assertIn("SIMULATION", out)

    def test_file_menu_and_practice_reject_bad_lines_even_before_valid_answers(self):
        answers = ("en\nconf t\nvlan 10\nexit\nint GE0/0/1\nsw acc vlan 10\n"
                   ":verify\n:rollback preview\n:rollback\n:rollback\n")
        for action, data, number in (
            ("start", "private-tail\n", 1),
            ("start", "6\n# comment\nprivate-tail\n0\n", 3),
            ("start", "7\n" + answers + "private-tail\n0\n", 12),
            ("start", "7\n?\n# comment\nprivate-tail\n" + answers, 4),
            ("practice", "show vlan\n" + answers, 1),
        ):
            with self.subTest(action=action, number=number), patch("juicenetcli.main._regular_file", return_value=True):
                out, err = self.launch(action, data=data, status=1)
                self.assertIn(f"脚本第 {number} 行", err)
                self.assertNotIn("private-tail", out + err)
        with patch("juicenetcli.main._regular_file", return_value=True):
            out, err = self.launch("start", data="# note\n7\n# note\n\n" + answers + "# note\n0\n")
            self.assertIn("练习通过", out)
            self.assertEqual(err, "")

    def test_interactive_menu_allows_retry_and_eof(self):
        out, _ = self.launch("start", data="connect example.invalid\n", tty=True)
        self.assertNotIn("example.invalid", out)
        self.assertIn("请输入", out)
        self.assertNotIn("已恢复到演示前", out)
        self.launch("start", tty=True)

    def test_ensp_menu_reads_only_the_three_selected_files_and_returns_to_the_menu(self):
        from juicenetcli import replay

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "private-lab 中文 ; & %TEMP% !"
            shutil.copytree(ROOT / "examples" / "vrp-console", folder)
            (folder / "huawei-paged.txt").write_text("private-extra", encoding="utf8")
            before = {p: p.read_bytes() for p in folder.iterdir()}
            with (patch("juicenetcli.replay._read_text", wraps=replay._read_text) as read,
                  patch("socket.socket.connect") as connect, patch("subprocess.Popen") as child,
                  patch.object(Simulator, "execute") as write):
                output, err = self.launch("start", data=f'15\n1\n"{folder}"\n0\n', tty=True)
            self.assertEqual(err, "")
            self.assertIn("15  华为 eNSP", output)
            self.assertIn("只核对本地文件，未连接设备", output)
            self.assertIn("2 个接口", output)
            self.assertIn("独立清单一致", output)
            self.assertIn("回车选择 0", output)
            for private in ("private-lab", "private-extra", "EXAMPLE-SW", "192.0.2.", "Vlanif10"):
                self.assertNotIn(private, output)
            self.assertCountEqual([c.args[0] for c in read.call_args_list],
                                  [folder / f"huawei-{n}" for n in ("brief.txt", "version.txt", "expect.json")])
            self.assertEqual(before, {p: p.read_bytes() for p in folder.iterdir()})
            for mock in (connect, child, write):
                mock.assert_not_called()

    def test_ensp_menu_accepts_the_paged_version_example_with_an_ordinary_brief(self):
        folder = ROOT / "examples" / "vrp-version-pages"
        for lang, needle in (("zh", "版本 2 页"), ("en", "Version output 2 pages")):
            with self.subTest(lang=lang):
                output, err = self.launch("start", "--lang", lang, data=f"15\n1\n{folder}\n0\n")
                self.assertIn(needle, output)
                self.assertIn("VRP 软件版本一致" if lang == "zh" else "VRP software version matches", output)
                self.assertNotIn("5.120", output)
                self.assertNotIn("DEMO-GW", output)
                self.assertNotIn(str(folder), output)
                self.assertEqual(err, "")

    def test_ensp_menu_keeps_paged_mode_explicit_and_fails_on_a_bad_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "private-lab"
            shutil.copytree(ROOT / "examples" / "vrp-console", folder)
            data = f"15\n2\n{folder}\n0\n"
            output, _ = self.launch("start", "--lang", "en", data=data, status=1)
            self.assertIn("huawei-paged.txt", output)
            self.assertIn("E1005", output)
            self.assertNotIn("private-lab", output)
            text = (folder / "huawei-brief.txt").read_text("utf8")
            (folder / "huawei-paged.txt").write_text(text.replace("Vlanif", "---- More ----\nVlanif"),
                                                      encoding="utf8")
            output, _ = self.launch("start", "--lang", "en", data=data)
            self.assertIn("2 interfaces · 2 pages", output)
            self.assertIn("No device connection", output)
            (folder / "huawei-expect.json").write_text('{"private-key":', encoding="utf8")
            output, _ = self.launch("start", data=data, status=1)
            self.assertIn("E1003", output)
            self.assertIn("第 1 行", output)
            self.assertNotIn("private-key", output)
            self.assertNotIn("独立清单一致", output)

    def test_ensp_menu_rejects_incomplete_and_ambiguous_input_before_reading(self):
        for data, line in (("15\n", 2), ("15\n\n", 2), ("15\n0\n", 2), ("15\n3\n", 2),
                           ("15\n1\n", 3), ("15\n1\n\n", 3), ('15\n1\n""\n', 3),
                           ('15\n1\n"private-lab\n', 3), ("15\n2\nprivate-lab\u2028\n", 3),
                           ("15\n1\n//private-lab/share\n", 3), ("15\n1\n\\\\private-lab\\share\n", 3),
                           ("# note\n15\n2\nprivate-lab\tfile\n", 4)):
            with self.subTest(line=line), patch("juicenetcli.suite.inspect_ensp") as inspect:
                output, err = self.launch("start", data=data, status=1)
                inspect.assert_not_called()
                self.assertIn(f"脚本第 {line} 行", err)
                self.assertIn("E1003", err)
                self.assertNotIn("private-lab", output + err)
                self.assertNotIn("独立清单一致", output)

    def test_ensp_menu_interactive_cancellation_never_defaults_to_the_current_directory(self):
        for data in ("15\n0\n0\n", "15\n\n0\n", "15\n1\n\n0\n", "15\n2\n:exit\n0\n", "15\n1\n"):
            with self.subTest(data=data), patch("juicenetcli.suite.inspect_ensp") as inspect:
                output, err = self.launch("start", data=data, tty=True)
                self.assertIn("已取消核对", output)
                self.assertNotIn("独立清单一致", output)
                self.assertEqual(err, "")
                inspect.assert_not_called()

    def test_ensp_menu_keeps_file_line_numbers_for_later_answers_and_trailing_scripts(self):
        folder = ROOT / "examples" / "vrp-console"
        for tail, number, code in (("0\nprivate-tail", 5, "E1002"), ("private-tail", 4, "E1003")):
            with patch("juicenetcli.main._regular_file", return_value=True):
                output, err = self.launch("start", "--lang", "en", data=f"15\n1\n{folder}\n{tail}\n", status=1)
            self.assertIn("independent reference", output)
            self.assertIn(f"Script line {number}", err)
            self.assertIn(code, err)
            self.assertNotIn("private-tail", output + err)

    def test_preflight_walkthrough_matches_both_examples_without_files_or_writes(self):
        from juicenetcli.preflight import _lesson_inputs

        examples = ROOT / "examples" / "dual-preflight"
        for path, lines in _lesson_inputs().items():
            self.assertEqual(lines, (examples / path).read_text(encoding="utf8").splitlines())
        for args, data, expected in (
            (("start",), "14\n0\n", "2/2 个目标通过预演，全程没有写入。"),
            (("preflight-demo", "--lang", "en"), "", "2/2 targets passed preflight. No writes."),
        ):
            with (patch("juicenetcli.preflight._read", side_effect=AssertionError) as read,
                  patch.object(Simulator, "execute", side_effect=AssertionError) as write):
                out, err = self.launch(*args, data=data)
            read.assert_not_called()
            write.assert_not_called()
            self.assertEqual(err, "")
            self.assertIn("E3004", out)
            self.assertIn("switchport trunk allowed vlan add 10", out)
            self.assertIn(expected, out)
            self.assertNotIn(":apply", out)

    def test_preflight_walkthrough_will_not_claim_unverified_success(self):
        from juicenetcli.preflight import inspect_run

        for defect, code in (("line", "E6001"), ("state", "E6001"), ("error", "E1003")):
            def change(path, index, vendor, syntax, defect=defect, **kwargs):
                report, state = inspect_run(path, index, vendor, syntax, **kwargs)
                if vendor == "huawei" and index == 1 and defect == "line":
                    report["line"] = 7
                if vendor == "huawei" and index == 2:
                    if defect == "error":
                        return {"ok": False, "error_code": "E1003"}, None
                    if defect == "state":
                        state.ports["GigabitEthernet0/0/1"].native = 1
                return report, state

            with patch("juicenetcli.preflight.inspect_run", side_effect=change):
                out, err = self.launch("preflight-demo", status=1)
            self.assertIn(code, err)
            self.assertNotIn("2/2", out)
            self.assertNotIn("switchport trunk allowed vlan add 10", out)

    def test_compare_demo_requires_verified_previews_and_no_files(self):
        for args, data, expected in (
            (("start",), "11\n0\n", "2/2 个目标通过"),
            (("compare-demo", "--lang", "en"), "", "2/2 targets passed"),
        ):
            with patch("juicenetcli.preflight._read", side_effect=AssertionError) as read:
                out, err = self.launch(*args, data=data)
            read.assert_not_called()
            self.assertEqual(err, "")
            self.assertIn(expected, out)
            self.assertIn("1-4094", out)
            self.assertIn("1,10", out)
            self.assertIn("switchport trunk allowed vlan add 10", out)
            self.assertNotIn(":apply", out)

    def test_compare_demo_stops_on_a_failed_or_divergent_last_preview(self):
        from juicenetcli.preflight import inspect_run

        for fail, code in ((True, "E1003"), (False, "E6001")):
            def change_final(path, index, vendor, syntax, fail=fail, **kwargs):
                report, state = inspect_run(path, index, vendor, syntax, **kwargs)
                if vendor == "huawei" and index == 3:
                    if fail:
                        return {"ok": False, "error_code": "E1003"}, None
                    state.hostname = "unexpected"
                return report, state

            with patch("juicenetcli.compare.inspect_run", side_effect=change_final):
                out, err = self.launch("compare-demo", status=1)
            self.assertIn(code, err)
            self.assertNotIn("2/2", out)

    def test_recovery_demo_replays_real_compensation_in_both_languages(self):
        for args, data, message in (
            (("start",), "10\n0\n", "已恢复原状，完整状态核对通过"),
            (("recovery-demo", "--lang", "en"), "", "Original state restored and verified"),
        ):
            device = Simulator("huawei", trunk=True)
            original = device.snapshot()
            with patch("juicenetcli.check.Simulator", return_value=device):
                out, err = self.launch(*args, data=data)
            self.assertEqual(err, "")
            self.assertIn(message, out)
            self.assertIn("10,40", out)
            self.assertGreaterEqual(out.count("10,20,30"), 2)
            self.assertNotIn(":apply", out)
            self.assertEqual(device.snapshot(), original)
            self.assertEqual(len(device.trace), 3)
            for command in device.trace:
                self.assertIn(command, out)

    def test_recovery_demo_cannot_report_success_when_compensation_fails(self):
        real = Simulator.execute

        def fail_undo(device, command, *, compensating=False):
            if compensating:
                raise Error("E5002")
            return real(device, command)

        with patch.object(Simulator, "execute", fail_undo):
            out, err = self.launch("recovery-demo", status=1)
        self.assertIn("E5002", err)
        self.assertIn("配置状态 部分修改", err)
        self.assertIn("回滚状态 失败", err)
        self.assertNotIn("已恢复原状", out)

    def test_failed_demo_does_not_report_restoration(self):
        with patch("juicenetcli.start.Simulator", return_value=Simulator("huawei", "rollback")):
            out, err = self.launch("demo", "--simple", status=1)
        self.assertIn("E6002", err)
        self.assertNotIn("已恢复到演示前", out)

    def test_english_summary_and_both_vendors(self):
        for target, native in (("cisco", "switchport access vlan 20"), ("huawei", "port default vlan 10")):
            out, err = self.launch("demo", "--simple", "--vendor", target, "--lang", "en")
            self.assertIn("Restored", out)
            self.assertIn(native, out)
            self.assertEqual(err, "")

    def test_windows_launcher_checks_each_distributed_module(self):
        launcher = (ROOT / "JuiceNetCLI.cmd").read_text(encoding="utf8")
        names = launcher.split("for %%F in (", 1)[1].split(") do (", 1)[0].split()
        package = ROOT / "src" / "juicenetcli"
        self.assertCountEqual(names, [path.stem for path in package.glob("*.py")])

    @unittest.skipUnless(os.name == "nt", "Windows launcher")
    def test_windows_zip_with_semicolon_prefers_its_source_and_rejects_missing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "中文 实验;备份"
            root.mkdir()
            launcher = root / "JuiceNetCLI.cmd"
            launcher.write_bytes((ROOT / launcher.name).read_bytes())
            env_path = Path(tmp) / "other"
            venv.EnvBuilder(with_pip=False, symlinks=False).create(env_path)
            other = env_path / "Lib" / "site-packages" / "juicenetcli"
            other.mkdir(parents=True)
            (other / "__init__.py").write_text("", encoding="utf8")
            (other / "__main__.py").write_text("print('wrong-package')", encoding="utf8")
            env = dict(os.environ)
            env["PATH"] = str(env_path / "Scripts") + os.pathsep + env["PATH"]

            def launch():
                return subprocess.run(["cmd.exe", "/d", "/c", "JuiceNetCLI.cmd", "--basic-terminal",
                                       "--lang", "en"], cwd=root, env=env, input="6\n0\n", capture_output=True,
                                      timeout=25, encoding="utf8", errors="replace", check=False)

            missing = launch()
            self.assertEqual(missing.returncode, 1)
            self.assertIn("Extract the entire ZIP", missing.stdout)
            self.assertNotIn("wrong-package", missing.stdout)
            for path in (ROOT / "src" / "juicenetcli").glob("*.py"):
                dest = root / "src" / "juicenetcli" / path.name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(path.read_bytes())
            for filename, empty in (("__main__.py", True), ("practice.py", False),
                                    ("doctor.py", False), ("terminal.py", True)):
                with self.subTest(filename=filename):
                    module = root / "src" / "juicenetcli" / filename
                    contents = module.read_bytes()
                    if empty:
                        module.write_bytes(b"")
                    else:
                        module.unlink()
                    damaged = launch()
                    module.write_bytes(contents)
                    self.assertEqual(damaged.returncode, 1)
                    self.assertIn("Extract the entire ZIP", damaged.stdout)
                    self.assertNotIn("wrong-package", damaged.stdout + damaged.stderr)
                    self.assertNotIn("Traceback", damaged.stdout + damaged.stderr)
            result = launch()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("wrong-package", result.stdout)
            self.assertIn(f"JuiceNetCLI v{__version__}", result.stdout)
            self.assertIn("basic checks passed", result.stdout)

    @unittest.skipUnless(os.name == "nt", "Windows launcher")
    def test_windows_launcher_skips_a_broken_environment_and_forwards_menu_options(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "offline lab"
            root.mkdir()
            for path in (ROOT / "src" / "juicenetcli").glob("*.py"):
                dest = root / "src" / "juicenetcli" / path.name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(path.read_bytes())
            launcher = root / "JuiceNetCLI.cmd"
            launcher.write_bytes((ROOT / launcher.name).read_bytes())
            # A removed Python installation leaves the Windows venv redirector behind.
            folder = root / ".venv"
            venv.EnvBuilder(with_pip=False, symlinks=False).create(folder)
            config = folder / "pyvenv.cfg"
            config.write_text(f"home = {root / 'missing'}\n", encoding="utf8")
            env = dict(os.environ, JNCLI_HOME=str(root / "audit"))
            env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env["PATH"]
            result = subprocess.run(["cmd.exe", "/d", "/c", "JuiceNetCLI.cmd", "--basic-terminal",
                                     "--lang", "en"], cwd=root, env=env, input="0\n", capture_output=True,
                                    timeout=20, encoding="utf8", errors="replace", check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("First time? Press Enter", result.stdout)
            self.assertFalse((root / "audit").exists())

    @unittest.skipUnless(os.name == "nt", "Windows launcher")
    def test_ensp_and_both_trunk_examples_in_one_windows_menu_before_packaging(self):
        probe = runpy.run_path(str(ROOT / ".github" / "scripts" / "windows_restore.py"))
        probe["launch"](ROOT, f"v{__version__}")

    @unittest.skipUnless(os.name == "nt", "Windows launcher")
    def test_windows_launcher_from_another_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, JNCLI_HOME=str(Path(tmp) / "audit"))
            env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env["PATH"]
            result = subprocess.run(["cmd.exe", "/d", "/c", str(ROOT / "JuiceNetCLI.cmd")],
                                    check=False, cwd=tmp, env=env, input="\n0\n", capture_output=True,
                                    timeout=20, encoding="utf8", errors="replace")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("已恢复到演示前", result.stdout)
            self.assertFalse((Path(tmp) / "audit").exists())
