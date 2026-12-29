import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from juicenetcli.errors import Error
from juicenetcli.main import main
from juicenetcli.vlan_check import check_range


class VlanRangeTests(unittest.TestCase):
    def launch(self, *args, status=0):
        out = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as home,
            patch.dict(os.environ, {"JNCLI_HOME": home}),
            patch("sys.argv", ["jncli", "check", "--vlan-range", *args]),
            patch("subprocess.Popen") as child,
            patch("juicenetcli.ssh.OpenSSH") as ssh,
            redirect_stdout(out),
            redirect_stderr(out),
        ):
            self.assertEqual(main(), status)
            self.assertFalse(list(Path(home).iterdir()))
            child.assert_not_called()
            ssh.assert_not_called()
        return out.getvalue()

    def test_reserved_and_ordinary_ids_in_one_process(self):
        report = json.loads(self.launch("1", "2", "--json"))
        self.assertTrue(report["ok"])
        self.assertEqual(len(report["checks"]), 6)
        self.assertEqual(report["vlan_range"],
                         {"first": 1, "last": 2, "passed": 8, "expected": 8, "failure": None})

    def test_highest_vlan(self):
        report = self.launch("4094", "4094", "--lang", "en")
        self.assertIn("4/4", report)
        self.assertIn("6/6", report)

    def test_invalid_or_reversed_range_never_runs_a_case(self):
        with patch("juicenetcli.vlan_check._exercise") as run:
            for first, last in ((0, 1), (10, 9), (4094, 4095)):
                with self.assertRaisesRegex(Error, "E1003"):
                    check_range(first, last)
                with self.assertRaises(SystemExit) as caught:
                    self.launch(str(first), str(last))
                self.assertEqual(caught.exception.code, 2)
            run.assert_not_called()

    def test_first_failure_is_reproducible_and_sanitized(self):
        with patch("juicenetcli.vlan_check._exercise", side_effect=[None, None, None, None, None,
                                                                    Error("E6001", "private-detail")]) as case:
            raw = self.launch("50", "52", "--json", status=1)
            self.assertEqual(case.call_count, 6)
        report = json.loads(raw)
        self.assertFalse(report["ok"])
        self.assertEqual(report["vlan_range"]["passed"], 5)
        self.assertEqual(report["vlan_range"]["failure"], {
            "vlan": 51, "syntax": "cisco", "target": "huawei", "error_code": "E6001"})
        self.assertNotIn("private-detail", raw)

    def test_unexpected_failure_has_short_replay_command(self):
        with patch("juicenetcli.vlan_check._exercise", side_effect=RuntimeError("private-detail")):
            text = self.launch("100", "101", status=1)
        self.assertIn("E9000", text)
        self.assertIn("jncli check --vlan-range 100 100", text)
        self.assertNotIn("private-detail", text)

    def test_all_ids_covered_exactly_once_across_eight_ci_ranges(self):
        seen = []
        with patch("juicenetcli.vlan_check._exercise", side_effect=lambda *args: seen.append(args)):
            for index in range(8):
                first = 4094 * index // 8 + 1
                last = 4094 * (index + 1) // 8
                result = check_range(first, last, quiet=True)
                self.assertEqual(result["passed"], result["expected"])
        self.assertEqual(len(seen), 16376)
        self.assertEqual(len(set(seen)), 16376)
        self.assertEqual({vid for vid, _, _ in seen}, set(range(1, 4095)))
