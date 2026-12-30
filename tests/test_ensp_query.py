"""Offline queries translate a fixed vocabulary and only render verified observations."""
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from juicenetcli import __version__, replay
from juicenetcli.drivers import Driver
from juicenetcli.main import main
from juicenetcli.model import Context, Intent
from juicenetcli.parser import parse

EXAMPLES = Path(__file__).parents[1] / "examples"


class EnspQueryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="private-query-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.directory = self.root / "实验 一"
        shutil.copytree(EXAMPLES / "vrp-version-pages", self.directory)
        self.version = self.directory / "huawei-version.txt"
        self.brief = self.directory / "huawei-brief.txt"
        self.reference = self.directory / "huawei-expect.json"

    def run_cli(self, command, *options, status=0, directory=None):
        folder = self.directory if directory is None else directory
        out, err = io.StringIO(), io.StringIO()
        with (
            patch("sys.argv", ["jncli", "ensp-query", str(folder), command, *options]),
            patch.dict(os.environ, JNCLI_HOME=str(self.root / "audit")),
            patch("subprocess.Popen") as child, patch("socket.socket.connect") as connect,
            patch("juicenetcli.main.Journal") as journal, patch("juicenetcli.ssh.OpenSSH") as transport,
            redirect_stdout(out), redirect_stderr(err),
        ):
            self.assertEqual(main(), status, out.getvalue() + err.getvalue())
        for mock in (child, connect, journal, transport):
            mock.assert_not_called()
        self.assertFalse((self.root / "audit").exists())
        self.assertEqual(err.getvalue(), "")
        for marker in ("private-query-", "实验 一", "DEMO-GW", "PCB Version", "DEMO-A", "private-value"):
            self.assertNotIn(marker, out.getvalue())
        if "--show-values" not in options or status:
            for marker in ("AR2220", "V200R", "5.120", "198.51.", "GigabitEthernet", "NULL0", "up(s)", "blue"):
                self.assertNotIn(marker, out.getvalue())
        return out.getvalue()

    def test_both_syntaxes_use_the_same_saved_command_without_io_beyond_three_files(self):
        before = {p.name: p.read_bytes() for p in self.directory.iterdir()}
        for verb, syntax in (("SHOW", "cisco"), ("display", "huawei")):
            for suffix, key in (("version", "version"), ("ip interface brief", "brief")):
                with (self.subTest(verb=verb, key=key),
                      patch.object(replay, "_read_text", wraps=replay._read_text) as read):
                    report = json.loads(self.run_cli(f"  {verb}\t {suffix}  ", "--json"))
                    self.assertEqual([c.args[0] for c in read.call_args_list],
                                     [self.reference, self.version, self.brief])
                    self.assertTrue(report["ok"] and report["vrp_software_version_checked"])
                    self.assertEqual(report["version"], __version__)
                    self.assertEqual((report["mode"], report["input_syntax"], report["query"]),
                                     ("offline", syntax, key))
                    self.assertEqual(report["command"], f"{verb.lower()} {suffix}")
                    self.assertEqual(report["mapped_command"], f"display {suffix}")
                    self.assertEqual(report["version_pages"], 2)
                    self.assertEqual(report["interfaces"], 2)
                    if key == "brief":
                        self.assertEqual(report["status_counts"],
                                         {"physical": {"up": 1, "down": 1}, "protocol": {"up": 1, "down": 1}})
                    else:
                        self.assertNotIn("status_counts", report)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.directory.iterdir()})

    def test_summary_is_private_and_explicit_version_shows_no_unchecked_number(self):
        for lang, expected in (("zh", "未连接设备"), ("en", "No device connection")):
            with self.subTest(lang=lang):
                output = self.run_cli("show version", "--lang", lang)
                self.assertIn(expected, output)
                self.assertIn("show version", output)
                self.assertIn("display version", output)
                self.assertIn("--show-values", output)
                output = self.run_cli("show version", "--show-values", "--lang", lang)
                for token in ("AR2220", "VRP V200R003C00", "5.120"):
                    self.assertIn(token, output)
                self.assertNotIn("GigabitEthernet", output)
                self.assertNotIn("IOS", output)
        plain = EXAMPLES / "vrp-console"
        text = self.run_cli("display version", "--show-values", directory=plain)
        self.assertIn("VRP V200R009C01SPC012", text)
        self.assertNotIn("5.130", text)

    def test_cisco_and_vrp_columns_preserve_observed_order_flags_and_vpn(self):
        ref = json.loads(self.reference.read_bytes())
        ref["interfaces"].reverse()
        ref["interfaces"][1].update(vpn="blue", physical="^down")
        self.reference.write_text(json.dumps(ref), encoding="utf8")
        body = self.brief.read_text("utf8").replace("*down      down", "^down      down").replace("--", "blue", 1)
        self.brief.write_text(body, encoding="utf8")
        private = self.run_cli("show ip interface brief", "--lang", "en")
        self.assertIn("Physical", private)
        self.assertIn("Protocol", private)
        for verb in ("show", "display"):
            output = self.run_cli(verb + " ip interface brief", "--show-values", "--lang", "en")
            self.assertLess(output.index("GigabitEthernet0/0/1"), output.index("NULL0"))
            for value in ("^down", "up(s)", "blue", "VPN", "198.51.100.1"):
                self.assertIn(value, output)
            self.assertNotIn("AR2220", output)
            if verb == "show":
                self.assertIn("IP-Address", output)
                self.assertIn("Status", output)
                self.assertNotIn("198.51.100.1/24", output)
                self.assertIn("mask", output)
            else:
                self.assertIn("IP Address/Mask", output)
                self.assertIn("198.51.100.1/24", output)

    def test_page_selection_is_explicit_and_missing_counters_are_not_invented(self):
        lines = [line for line in self.brief.read_text("utf8").splitlines() if not line.startswith("The number")]
        lines.insert(-2, "---- More ----")
        self.brief.rename(self.directory / "saved-original.txt")
        (self.directory / "huawei-paged.txt").write_text("\n".join(lines), encoding="utf8")
        failed = json.loads(self.run_cli("show version", "--json", status=1))
        self.assertEqual((failed["stage"], failed["error_code"]), ("brief", "E1005"))
        query = json.loads(self.run_cli("display ip interface brief", "--paged-brief", "--json"))
        self.assertEqual((query["pages"], query["version_pages"]), (2, 2))
        self.assertFalse(query.get("status_counts_checked"))
        self.assertEqual(query["status_counts"]["physical"]["down"], 1)
        view = self.run_cli("display ip interface brief", "--paged-brief", "--show-values")
        self.assertIn("NULL0", view)
        self.assertNotIn("More", view)

    def test_no_partial_answer_when_the_other_capture_or_reference_fails(self):
        original = self.version.read_bytes()
        self.version.write_bytes(original.replace(b"5.120", b"5.121"))
        out = self.run_cli("show ip interface brief", "--show-values", status=1)
        self.assertIn("E6001", out)
        self.assertNotIn("5.121", out)
        failed = json.loads(self.run_cli("show ip interface brief", "--json", status=1))
        self.assertEqual((failed["stage"], failed["line"]), ("version", 3))
        self.assertNotIn("status_counts", failed)
        self.version.write_bytes(original)
        self.brief.write_bytes(self.brief.read_bytes().replace(b"up(s)", b"up   "))
        out = self.run_cli("show version", "--show-values", "--lang", "en", status=1)
        self.assertIn("E6001", out)
        self.reference.write_text('{"private-value":', encoding="utf8")
        out = self.run_cli("display version", "--show-values", status=1)
        self.assertIn("E1003", out)

    def test_only_complete_ascii_read_queries_can_reach_the_input_reader(self):
        for command in ("", "sh ver", "display v", "show ip route", "show running-config",
                        "display current-configuration", "system-view", "configure terminal", "undo shutdown",
                        "show version\n", "show version ; private-value", "display version | private-value",
                        "display\u00a0version", "show version\x1b", "show version " + " " * 1024,
                        ":exit", "password private-value", "show ip interface brief private-value"):
            with self.subTest(command=command), patch.object(replay, "_read_text") as read:
                item = json.loads(self.run_cli(command, "--json", status=1))
                self.assertEqual((item["ok"], item["stage"], item["error_code"]), (False, "query", "E1003"))
                read.assert_not_called()

    def test_option_abbreviation_and_json_plus_values_are_rejected_before_access(self):
        for options in (["--show"], ["--show-values", "--json"], ["--json", "--show-values"]):
            with (self.subTest(options=options), patch.object(replay, "_read_text") as read,
                  patch("sys.argv", ["jncli", "ensp-query", "folder", "show version", *options]),
                  redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stopped):
                main()
            self.assertEqual(stopped.exception.code, 2)
            read.assert_not_called()

    def test_translation_uses_the_shared_parser_and_huawei_driver(self):
        calls = []

        def record_query(driver, key):
            calls.append((driver.vendor, key))
            return original(driver, key)

        original = Driver.query
        with (patch("juicenetcli.ensp_query.parse", wraps=parse) as parsed,
              patch.object(Driver, "query", record_query)):
            self.run_cli("show ip interface brief", "--json")
        parsed.assert_called_once_with("show ip interface brief", Context("cisco"))
        self.assertEqual(calls, [("huawei", "brief")])
        for intent in (Intent("set", "version"), Intent("query", "config"), Intent("query", "brief")):
            with (self.subTest(intent=intent), patch("juicenetcli.ensp_query.parse", return_value=intent),
                  patch.object(replay, "_read_text") as read):
                self.assertIn("E1003", self.run_cli("show version", status=1))
                read.assert_not_called()

    def test_a_plain_or_unverified_replay_never_supplies_console_values(self):
        for console, reference in ((False, None), (True, None), (False, self.reference), (True, self.reference)):
            with self.subTest(console=console, reference=bool(reference)):
                seen = []
                replay.inspect_captures("huawei", self.version, self.brief, expect=reference,
                                        vrp_console=console, on_verified=seen.append)
                self.assertEqual(len(seen), int(console and reference is not None))
        seen = []
        self.brief.write_bytes(self.brief.read_bytes().replace(b"up(s)", b"down "))
        replay.inspect_captures("huawei", self.version, self.brief, expect=self.reference, vrp_console=True,
                                on_verified=seen.append)
        self.assertEqual(seen, [])

    def test_unc_links_and_incomplete_proofs_cannot_reveal_observations(self):
        for folder in (r"\\private-value\share", "//private-value/share"):
            with self.subTest(folder=folder), patch.object(replay, "_read_text") as read:
                output = self.run_cli("show version", "--show-values", directory=folder, status=1)
                self.assertIn("E1005", output)
                read.assert_not_called()
        with patch.object(Path, "is_symlink", return_value=True), patch.object(replay, "_read_text") as read:
            output = self.run_cli("display version", "--show-values", status=1)
            self.assertIn("E1005", output)
            read.assert_not_called()
        alleged = {"ok": True, "console_prompts_matched": True, "interfaces": 2, "skipped": 0,
                   "comparison": {"ok": True, "expected_interfaces": 2}}
        with patch.object(replay, "inspect_captures", return_value=alleged):
            self.assertIn("E9000", self.run_cli("show version", "--show-values", status=1))
        with patch.object(replay, "inspect_captures", side_effect=RuntimeError("private-value")):
            self.assertIn("E9000", self.run_cli("show version", "--show-values", status=1))

    def test_an_unprintable_or_non_ascii_field_never_leaks_a_partial_table(self):
        ref = json.loads(self.reference.read_bytes())
        ref["interfaces"][-1]["vpn"] = "测试"
        self.reference.write_text(json.dumps(ref), encoding="utf8")
        data = self.brief.read_text("utf8").replace("up(s)      --", "up(s)      测试")
        self.brief.write_text(data, encoding="utf8")
        report = json.loads(self.run_cli("display ip interface brief", "--json"))
        self.assertTrue(report["ok"])
        output = self.run_cli("show ip interface brief", "--show-values", status=1)
        self.assertNotIn("测试", output)
        self.assertIn("E4002", output)

    def test_one_verified_read_is_used_even_if_files_change_during_rendering(self):
        read = replay._read_text

        def read_once(path):
            value = read(path)
            path.write_text("private-value", encoding="utf8")
            return value

        with patch.object(replay, "_read_text", side_effect=read_once) as reads:
            output = self.run_cli("show ip interface brief", "--show-values")
        self.assertEqual(reads.call_count, 3)
        self.assertIn("GigabitEthernet0/0/1", output)
        self.assertIn("NULL0", output)
