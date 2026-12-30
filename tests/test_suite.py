"""A complete offline report must never downgrade to a partial parse."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from juicenetcli import __version__, replay
from juicenetcli.main import main
from juicenetcli.suite import inspect_suite

SAMPLES = Path(__file__).parents[1] / "examples" / "replay"


class SuiteTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="private-test-")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        for path in SAMPLES.iterdir():
            if path.is_file():
                (self.folder / path.name).write_bytes(path.read_bytes())

    def cli(self, *args, status=0):
        out, err = io.StringIO(), io.StringIO()
        with (
            patch.object(sys, "argv", ["jncli", "replay-suite", str(self.folder), *args]),
            patch.dict(os.environ, JNCLI_HOME=str(self.folder / "unused")),
            patch("juicenetcli.main.Journal") as journal,
            patch("subprocess.Popen") as child,
            redirect_stdout(out), redirect_stderr(err),
        ):
            self.assertEqual(main(), status, out.getvalue() + err.getvalue())
        journal.assert_not_called()
        child.assert_not_called()
        self.assertFalse((self.folder / "unused").exists())
        self.assertEqual(err.getvalue(), "")
        for value in ("EXAMPLE", "private-test-", "private-value", "GigabitEthernet", "192.0.2.",
                      "198.51.100.", "Vlanif", "GE0/", "C9200L", "S5700"):
            self.assertNotIn(value, out.getvalue())
        return out.getvalue()

    def test_all_four_cases_use_the_installed_version_and_share_one_read(self):
        with patch("juicenetcli.replay._read_text", wraps=replay._read_text) as read:
            result = json.loads(self.cli("--json"))
        self.assertEqual(read.call_count, 10)
        self.assertEqual(len({c.args[0] for c in read.call_args_list}), 10)
        self.assertEqual(result["mode"], "offline")
        self.assertEqual(result["version"], __version__)
        self.assertEqual((result["ok"], result["passed"], result["total"]), (True, 4, 4))
        self.assertEqual([c["case"] for c in result["cases"]],
                         ["cisco-brief", "cisco-paged", "huawei-brief", "huawei-paged"])
        for case in result["cases"]:
            self.assertTrue(case["comparison"]["config_matches"])
            self.assertEqual(case["interfaces"], 2)
        self.assertIn("4/4", self.cli())
        self.assertIn("No device connection", self.cli("--lang", "en"))

    def test_segment_boundary_cannot_attach_an_address_to_the_wrong_port(self):
        path = self.folder / "huawei-config.txt"
        path.write_text("sysname EXAMPLE-VRP\n#\ninterface Vlanif10\n#\n ip address 198.51.100.1 24\n#\n",
                        encoding="utf8")
        report = json.loads(self.cli("--json", status=1))
        self.assertEqual(report["passed"], 2)
        for case in report["cases"][2:]:
            self.assertEqual((case["stage"], case["error_code"], case["line"]), ("config", "E4002", 5))
            self.assertEqual(case["reason"], "missing_interface")
            self.assertNotIn("comparison", case)

    def test_required_shared_reference_cannot_be_skipped_or_retried(self):
        (self.folder / "cisco-expect.json").unlink()
        with patch("juicenetcli.replay._read_text", wraps=replay._read_text) as read:
            result = json.loads(self.cli("--json", status=1))
        self.assertEqual(sum(c.args[0].name == "cisco-expect.json" for c in read.call_args_list), 1)
        self.assertEqual(result["passed"], 2)
        self.assertEqual([c.get("stage") for c in result["cases"]], ["expect", "expect", None, None])
        self.assertIn("E1005", self.cli(status=1))
        self.assertFalse(inspect_suite(self.folder / "absent")["ok"])

    def test_explain_locates_the_same_bad_reference_item_once_per_affected_case(self):
        path = self.folder / "cisco-expect.json"
        obj = json.loads(path.read_text("utf8"))
        obj["interfaces"][1]["vpn"] = "private-value"
        path.write_text(json.dumps(obj), encoding="utf8")
        with patch("juicenetcli.replay._read_text", wraps=replay._read_text) as read:
            report = json.loads(self.cli("--json", "--explain", status=1))
            self.assertEqual(sum(c.args[0] == path for c in read.call_args_list), 1)
        self.assertEqual(report["passed"], 2)
        for case in report["cases"][:2]:
            self.assertEqual(case["reference_error"], {"reason": "invalid_field", "section": "interfaces",
                                                        "index": 2, "field": "vpn"})
        self.assertNotIn("reference_error", self.cli("--json", status=1))
        self.assertNotIn("接口第 2 项", self.cli(status=1))
        self.assertEqual(self.cli("--explain", status=1).count("接口第 2 项"), 2)
        self.assertIn("interface item 2", self.cli("--explain", "--lang", "en", status=1))

    def test_lost_port_and_damaged_page_are_reported_together(self):
        brief = self.folder / "cisco-brief.txt"
        brief.write_text("\n".join(brief.read_text("utf8").splitlines()[:2]), encoding="utf8")
        paged = self.folder / "huawei-paged.txt"
        paged.write_text("\n".join(paged.read_text("utf8").splitlines()[:-1]), encoding="utf8")
        result = json.loads(self.cli("--json", status=1))
        self.assertEqual(result["passed"], 2)
        a, b, c, d = result["cases"]
        self.assertEqual(a["comparison"]["missing"], 1)
        self.assertTrue(b["ok"] and c["ok"])
        self.assertEqual((d["failed_page"], d["reason"]), (2, "empty_page"))
        text = self.cli(status=1)
        self.assertIn("缺少接口 1", text)
        self.assertIn("第 2 页", text)
        self.assertIn("page 2", self.cli("--lang", "en", status=1))

    def test_mismatched_config_and_invalid_encoding_do_not_leak_local_data(self):
        (self.folder / "huawei-config.txt").write_text("sysname private-value\n", encoding="utf8")
        (self.folder / "cisco-brief.txt").write_bytes(b"\xffprivate-value")
        report = json.loads(self.cli("--json", status=1))
        self.assertEqual(report["passed"], 1)
        self.assertEqual(report["cases"][0]["error_code"], "E1005")
        self.assertIn("配置投影第 1 行", self.cli(status=1))

    def test_missing_comparison_and_unexpected_errors_fail_closed(self):
        with patch("juicenetcli.replay.inspect_captures", return_value={"ok": True}):
            self.assertIn("E6001", self.cli(status=1))
        with patch("juicenetcli.replay.inspect_captures", side_effect=RuntimeError("private-value")):
            report = json.loads(self.cli("--json", status=1))
            self.assertEqual(report["passed"], 0)
            self.assertTrue(all(row["error_code"] == "E9000" for row in report["cases"]))

    def test_explain_reports_case_specific_lines_without_rereading_any_capture(self):
        path = self.folder / "huawei-expect.json"
        expected = json.loads(path.read_text("utf8"))
        expected["interfaces"][1]["vpn"] = "private-value"
        expected["config"][-1] = "ip address 198.51.100.1 25"
        path.write_text(json.dumps(expected), encoding="utf8")
        with patch("juicenetcli.replay._read_text", wraps=replay._read_text) as read:
            report = json.loads(self.cli("--explain", "--json", status=1))
        self.assertEqual(read.call_count, 10)
        plain, paged = [item["comparison"] for item in report["cases"][2:]]
        self.assertEqual(plain["differences"][0]["observed_line"], 3)
        self.assertEqual(paged["differences"][0]["observed_line"], 5)
        self.assertEqual(paged["differences"][0]["observed_page"], 2)
        self.assertEqual(paged["observed_config_line"], 4)
        text = self.cli("--explain", status=1)
        self.assertIn("摘要第 5 行", text)
        self.assertIn("第 2 页", text)
        self.assertIn("配置原文第 4 行", text)
        self.assertIn("VPN (vpn)", text)
        en = self.cli("--explain", "--lang", "en", status=1)
        self.assertIn("brief line 5", en)
        self.assertIn("config source line 4", en)
        self.assertNotIn("摘要第", self.cli(status=1))

    def test_explain_shows_that_the_details_have_a_limit_and_does_not_invent_missing_lines(self):
        path = self.folder / "cisco-expect.json"
        expected = json.loads(path.read_text("utf8"))
        expected["interfaces"].extend({**expected["interfaces"][0], "name": f"Gi0/3/{index}"}
                                      for index in range(21))
        path.write_text(json.dumps(expected), encoding="utf8")
        text = self.cli("--explain", status=1)
        self.assertIn("清单第 3 项 · 缺少接口 (missing)", text)
        self.assertIn("仅列出前 20 项，共 21 项接口差异", text)
        self.assertNotIn("摘要第", text)
        self.assertIn("Showing the first 20 of 21", self.cli("--explain", "--lang", "en", status=1))
