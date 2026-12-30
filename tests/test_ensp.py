"""Offline Huawei lab checks use only synthetic console exchanges and a separate reference."""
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
from juicenetcli.main import main

SAMPLES = Path(__file__).parents[1] / "examples" / "vrp-console"


class EnspChecks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="private-folder-")
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name) / "实验 一"
        shutil.copytree(SAMPLES, self.directory)
        self.version = self.directory / "huawei-version.txt"
        self.brief = self.directory / "huawei-brief.txt"
        self.paged = self.directory / "huawei-paged.txt"
        self.expect = self.directory / "huawei-expect.json"

    def cli(self, *args, status=0):
        out, err = io.StringIO(), io.StringIO()
        argv = ["jncli", "ensp-check", str(self.directory), *args]
        with (
            patch("sys.argv", argv),
            patch.dict(os.environ, JNCLI_HOME=str(self.directory / "audit")),
            patch("subprocess.Popen") as child, patch("socket.socket.connect") as connect,
            patch("juicenetcli.main.Journal") as journal, patch("juicenetcli.ssh.OpenSSH") as transport,
            redirect_stdout(out), redirect_stderr(err),
        ):
            self.assertEqual(main(), status, out.getvalue() + err.getvalue())
        for mock in (child, connect, journal, transport):
            mock.assert_not_called()
        self.assertFalse((self.directory / "audit").exists())
        self.assertEqual(err.getvalue(), "")
        for secret in ("private-folder", "实验 一", "EXAMPLE", "S5700", "5.130", "NULL0", "Vlanif",
                       "192.0.2.", "private-value", "V200R", "unassigned"):
            self.assertNotIn(secret, out.getvalue())
        return out.getvalue()

    def test_only_three_named_files_are_read_once_and_no_files_are_written(self):
        for name in ("huawei-config.txt", "huawei-paged.txt", "other.txt"):
            (self.directory / name).write_text("private-value", encoding="utf8")
        before = {p: p.read_bytes() for p in self.directory.iterdir()}
        with patch("juicenetcli.replay._read_text", wraps=replay._read_text) as read:
            report = json.loads(self.cli("--json"))
        self.assertCountEqual([c.args[0] for c in read.call_args_list], [self.version, self.brief, self.expect])
        self.assertEqual(before, {p: p.read_bytes() for p in self.directory.iterdir()})
        self.assertEqual((report["mode"], report["version"], report["case"]),
                         ("offline", __version__, "huawei-brief"))
        self.assertTrue(report["ok"] and report["comparison"]["ok"])
        self.assertIsNone(report["comparison"]["config_matches"])
        self.assertTrue(report["console_prompts_matched"] and report["status_counts_checked"])
        self.assertEqual((report["interfaces"], report["skipped"]), (2, 0))
        zh = self.cli()
        self.assertIn("只核对本地文件", zh)
        self.assertIn("2 个接口", zh)
        self.assertIn("四项状态计数一致", zh)
        self.assertIn("独立清单一致", zh)
        en = self.cli("--lang", "en")
        self.assertIn("No device connection", en)
        self.assertIn("independent reference", en)

    def test_missing_or_invalid_reference_is_never_a_parse_only_success(self):
        self.expect.unlink()
        output = self.cli(status=1)
        for text in ("未通过", "huawei-expect.json", "huawei-version.txt", "huawei-brief.txt"):
            self.assertIn(text, output)
        self.assertNotIn("huawei-paged.txt", output)
        result = json.loads(self.cli("--json", status=1))
        self.assertEqual((result["stage"], result["error_code"]), ("expect", "E1005"))
        self.assertIsNone(result["interfaces"])
        for contents in (b'{"model": "private-value"}', b"\xff", b"A" * (2 * 1024 * 1024 + 1)):
            self.expect.write_bytes(contents)
            report = json.loads(self.cli("--json", status=1))
            self.assertEqual(report["stage"], "expect")
            self.assertNotIn("comparison", report)

    def test_plain_and_paged_are_never_substituted_for_each_other(self):
        self.assertIn("huawei-paged.txt", self.cli("--paged-brief", status=1))
        raw = self.brief.read_text("utf8")
        self.paged.write_text(raw, encoding="utf8")
        self.assertIn("missing_page_break", self.cli("--paged-brief", status=1))
        self.paged.write_text(raw.replace("Vlanif10", "---- More ----\nVlanif10"), encoding="utf8")
        self.brief.unlink()
        self.assertIn("huawei-brief.txt", self.cli(status=1))
        report = json.loads(self.cli("--paged-brief", "--json"))
        self.assertEqual((report["case"], report["pages"]), ("huawei-paged", 2))
        self.assertTrue(report["comparison"]["ok"])
        self.paged.write_text(self.paged.read_text("utf8").replace("/24", "/25"), encoding="utf8")
        output = self.cli("--paged-brief", status=1)
        self.assertIn("E6001", output)
        self.assertIn("清单第 1 项 · 第 2 页 · 摘要第 12 行", output)
        self.assertIn("address", output)

    def test_control_boundaries_and_counter_conflicts_are_explained_without_raw_values(self):
        raw = self.brief.read_text("utf8")
        self.brief.write_text(raw.replace("EXAMPLE-SW", "private-value"), encoding="utf8")
        self.assertIn("console_prompt_mismatch", self.cli(status=1))
        self.brief.write_text(raw.replace("up(s)", "down"), encoding="utf8")
        output = self.cli(status=1)
        self.assertIn("status_count_mismatch", output)
        self.assertIn("第 6 行", output)
        self.assertNotIn("独立清单一致", output)
        self.brief.write_text(raw.replace("up(s)", "private-value"), encoding="utf8")
        self.assertIn("拒绝 1 行", self.cli(status=1))
        self.brief.write_text(raw.replace("Vlanif10", "---- More ----\nVlanif10"), encoding="utf8")
        self.assertIn("--paged-brief", self.cli(status=1))
        self.version.write_text(self.version.read_text("utf8").replace("display version", "display vlan"),
                                encoding="utf8")
        output = self.cli(status=1)
        self.assertIn("huawei-version.txt", output)
        self.assertIn("invalid_console_command", output)
        self.assertNotIn("--paged-brief", output)
        self.version.write_text("---- More ----\n", encoding="utf8")
        self.assertIn("版本文件需要完整的单页回显", self.cli(status=1))

    def test_plain_body_is_not_an_implicit_fallback_and_symlink_files_are_not_read(self):
        self.brief.write_text("Interface IP Address/Mask Physical Protocol\nNULL0 unassigned up up(s)",
                              encoding="utf8")
        report = json.loads(self.cli("--json", status=1))
        self.assertEqual(report["reason"], "invalid_console_command")
        with patch.object(Path, "is_symlink", return_value=True), patch("juicenetcli.replay._read_text") as read:
            self.assertIn("E1005", self.cli(status=1))
            read.assert_not_called()

    def test_no_counters_is_distinct_from_having_verified_them(self):
        body = self.brief.read_text("utf8").splitlines()
        self.brief.write_text("\n".join(line for line in body if not line.startswith("The number")),
                              encoding="utf8")
        self.assertIn("未提供状态计数", self.cli())
        self.assertNotIn("status_counts_checked", json.loads(self.cli("--json")))

    def test_incomplete_or_failed_internal_comparisons_never_print_success(self):
        for report in ({"ok": True}, {"ok": True, "console_prompts_matched": True},
                       {"ok": True, "comparison": {"ok": True}}):
            with patch("juicenetcli.replay.inspect_captures", return_value=report):
                self.assertFalse(json.loads(self.cli("--json", status=1))["ok"])
        with patch("juicenetcli.replay.inspect_captures", side_effect=RuntimeError("private-value")):
            self.assertIn("E9000", self.cli(status=1))
