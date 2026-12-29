import io
import json
import os
import runpy
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path, PureWindowsPath
from unittest.mock import patch

from juicenetcli import preflight
from juicenetcli.main import main

SAMPLES = Path(__file__).parents[1] / "examples" / "compare"


class CompareTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="private-folder-")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.ios, self.vrp = self.folder / "private-ios", self.folder / "private-vrp"
        self.write((SAMPLES / "ios.jncli").read_text("utf8"), (SAMPLES / "vrp.jncli").read_text("utf8"))

    def write(self, cisco, huawei):
        self.ios.write_text(cisco, encoding="utf-8-sig")
        self.vrp.write_text(huawei, encoding="utf8")

    def compare(self, *options, vendor="huawei", status=0):
        argv = ["jncli", "compare", "--vendor", vendor, "--cisco-file", str(self.ios),
                "--huawei-file", str(self.vrp), *options]
        out, err = io.StringIO(), io.StringIO()
        with (
            patch.object(sys, "argv", argv),
            patch.dict(os.environ, JNCLI_HOME=str(self.folder / "unused")),
            patch("subprocess.Popen") as child,
            patch("juicenetcli.main.Journal") as journal,
            redirect_stdout(out), redirect_stderr(err),
        ):
            self.assertEqual(main(), status, out.getvalue() + err.getvalue())
        journal.assert_not_called()
        child.assert_not_called()
        self.assertFalse((self.folder / "unused").exists())
        self.assertEqual(err.getvalue(), "")
        for value in ("private-", "private-value", "Campus", "GE0/0", "203.0.113.", "192.0.2."):
            self.assertNotIn(value, out.getvalue())
        return json.loads(out.getvalue()) if "--json" in options else out.getvalue()

    def test_examples_and_single_field_mismatch(self):
        self.assertIn("最终配置相同", self.compare("--require-change"))
        self.assertIn("same final configuration", self.compare("--dry-run", "--lang", "en"))
        self.vrp.write_text(self.vrp.read_text("utf8").replace("port default vlan 10", "port default vlan 20"),
                            encoding="utf8")
        result = self.compare("--json", status=1)
        self.assertTrue(result["cisco"]["ok"] and result["huawei"]["ok"])
        self.assertFalse(result["same_state"])
        self.assertEqual(result["differences"]["ports"], [{"index": 1, "fields": ["access_vlan"]}])
        self.assertIn("access_vlan", self.compare(status=1))

    def test_mismatched_values_remain_private(self):
        self.write("en\nconf t\nhostname Campus\nvlan 20\nname Blue\nexit\nint Gi0/3\n"
                   "ip address 198.51.100.1 255.255.255.0\nexit\nip route 203.0.113.0 255.255.255.0 198.51.100.2",
                   "sys\nvlan 20\nname Green\nquit\nint Gi0/3\nip address 198.51.100.1 24")
        result = self.compare("--json", vendor="cisco", status=1)
        diff = result["differences"]
        self.assertTrue(diff["hostname"])
        self.assertEqual((diff["vlans"], diff["routes"], diff["ports"]), (1, 1, []))
        self.assertIn("Hostname differs", self.compare("--lang", "en", vendor="cisco", status=1))

    def test_failed_scripts_are_not_compared_even_if_their_prefixes_match(self):
        self.write("en\nconf t\nvlan 5000", "sys\nint GE0/0/1\ndescription password private-value")
        result = self.compare("--json", status=1)
        self.assertEqual(result["reason"], "script_failed")
        self.assertEqual(result["cisco"]["line"], 3)
        self.assertEqual(result["huawei"]["error_code"], "E7002")
        self.assertIsNone(result["same_state"])
        self.assertIsNone(result["differences"])
        self.assertIn("未比对", self.compare(status=1))
        self.ios.unlink()
        self.assertIn("E1005", self.compare(status=1))

    def test_preview_compares_candidates_and_never_confirms_on_behalf_of_the_user(self):
        self.write("en\nconf t\nint GE0/0/2\nsw tr al vl 10,40",
                   "sys\nint GE0/0/2\nport trunk allow-pass vlan 40\nundo port trunk allow-pass vlan 20 30")
        result = self.compare("--trunk", "--json", status=1)
        self.assertEqual(result["cisco"]["error_code"], "E7003")
        self.assertIsNone(result["same_state"])
        preview = self.compare("--trunk", "--json", "--dry-run", "--require-change")
        self.assertTrue(preview["same_state"])
        self.assertEqual(preview["cisco"]["high_risk_lines"], [4])
        self.assertTrue(preview["huawei"]["changed_from_start"])
        self.assertIn("高风险行", self.compare("--trunk", "--dry-run"))

    def test_explain_identifies_last_changes_not_repetitions_or_queries(self):
        self.write("# Intro\nen\nconf t\nint GE0/0/1\ndescription Campus\n"
                   "description Campus\ndo show interfaces\n",
                   "sys\n\nint GE0/0/1\ndescription private-value\ndisplay vlan")
        self.assertNotIn("source_lines", self.compare("--json", status=1))
        for mode in ((), ("--dry-run",)):
            result = self.compare("--explain", "--json", *mode, status=1)
            self.assertEqual(result["source_lines"], [
                {"resource": "port", "port": 1, "field": "description", "cisco_line": 5,
                 "huawei_line": 4, "count": 1}])
        self.assertIn("Cisco 第 5 行 · Huawei 第 4 行", self.compare("--explain", status=1))
        self.assertIn("Cisco line 5 · Huawei line 4", self.compare("--explain", "--lang", "en", status=1))

    def test_explain_accounts_for_undo_and_discard(self):
        for command, mode in ((":rollback", ()), (":discard", ("--dry-run",))):
            self.write("en\nconf t\nhostname Campus\n" + command, "sys\nsysname Different")
            result = self.compare("--explain", "--json", *mode, status=1)
            row, = result["source_lines"]
            self.assertEqual((row["resource"], row["cisco_line"], row["huawei_line"]), ("hostname", 4, 2))

    def test_explain_groups_members_and_omits_route_and_vlan_data(self):
        self.write("en\nconf t\nvlan 1111-1120\nint Gi0/3\nip address 198.51.100.1 255.255.255.0\n"
                   "exit\nip route 203.0.113.0 255.255.255.0 198.51.100.2", "display vlan")
        report = self.compare("--json", "--explain", vendor="cisco", status=1)
        self.assertEqual(report["reason"], "different_state", report)
        self.assertNotIn("198.51.100.", json.dumps(report))
        rows = {r["resource"]: r for r in report["source_lines"]}
        self.assertEqual(set(rows), {"port", "route", "vlan"})
        self.assertTrue(all(r["huawei_line"] is None for r in rows.values()))
        self.assertEqual((rows["vlan"]["cisco_line"], rows["vlan"]["count"]), (3, 10))
        self.assertEqual(rows["port"]["cisco_line"], 5)
        self.assertEqual(rows["route"]["cisco_line"], 7)
        self.assertNotIn("1111", json.dumps(report))

    def test_explain_does_not_compare_partial_outcomes(self):
        self.assertEqual(self.compare("--json", "--explain")["source_lines"], [])
        self.write("en\nconf t\nvlan 5000", "display vlan")
        self.assertIsNone(self.compare("--json", "--explain", status=1)["source_lines"])

    def test_dual_comparison_reads_case_distinct_windows_paths_separately(self):
        self.ios, self.vrp = PureWindowsPath("private-Lab.jncli"), PureWindowsPath("private-lab.jncli")
        with (patch("juicenetcli.main.Path", PureWindowsPath),
              patch.object(preflight, "_read", side_effect=[
                  ["enable", "configure terminal", "vlan 10"],
                  ["system-view", "vlan 10"],
              ]) as read):
            report = self.compare("--json", "--dry-run", "--require-change", vendor="both")
        self.assertEqual([str(c.args[0]) for c in read.call_args_list], [str(self.ios), str(self.vrp)])
        self.assertTrue(all(t["same_state"] and t["ok"] for t in report["targets"]))

    def test_both_targets_use_the_same_two_inputs_and_keep_aliases_local(self):
        self.write("en\nconf t\nvlan 10\nexit\nint Gi0/1\nsw acc vlan 10",
                   "sys\nvlan 10\nquit\nint GE0/0/1\nport default vlan 10")
        with patch.object(preflight, "_read", wraps=preflight._read) as read:
            result = self.compare("--json", "--explain", "--require-change", vendor="both")
        self.assertEqual(read.call_count, 2)
        self.assertTrue(result["ok"])
        self.assertEqual(result["port_mapping"], "JN-SIM-4")
        self.assertEqual([t["vendor"] for t in result["targets"]], ["cisco", "huawei"])
        self.assertTrue(all(t["source_lines"] == [] for t in result["targets"]))
        for single in ("cisco", "huawei"):
            self.assertEqual(self.compare("--json", vendor=single, status=1)["reason"], "script_failed")
        self.assertIn("2/2 个目标通过", self.compare(vendor="both"))

    def test_both_exposes_a_trunk_difference_visible_on_only_one_target(self):
        self.write("en\nconf t\nvlan 10\nexit\nint Gi0/1\nsw mode trunk",
                   "sys\nvlan 10\nquit\nint GE0/0/1\nport link-type trunk\nport trunk allow-pass vlan 10")
        result = self.compare("--json", "--explain", "--dry-run", vendor="both", status=1)
        first, second = result["targets"]
        self.assertTrue(first["ok"])
        self.assertFalse(second["ok"])
        self.assertEqual(second["reason"], "different_state")
        self.assertEqual(second["source_lines"][0]["field"], "allowed")
        self.assertEqual(second["source_lines"][0]["huawei_line"], 6)
        self.assertIn("1/2 targets passed", self.compare("--lang", "en", vendor="both", status=1))

    def test_both_does_not_fall_back_after_a_missing_file_or_map_a_management_port_to_access(self):
        self.ios.unlink()
        with patch.object(preflight, "_read", wraps=preflight._read) as read:
            result = self.compare("--json", vendor="both", status=1)
        self.assertEqual(read.call_count, 2)
        for target in result["targets"]:
            self.assertEqual(target["cisco"]["error_code"], "E1005")
            self.assertTrue(target["huawei"]["ok"])
        self.write("en\nconf t\nint Gi0/4\nshutdown", "sys\nint GE0/0/4\nshutdown")
        for target in self.compare("--dry-run", "--json", vendor="both", status=1)["targets"]:
            self.assertEqual(target["cisco"]["error_code"], "E7002")
            self.assertEqual(target["huawei"]["error_code"], "E7002")

    def test_release_script_checks_pair_boundaries_and_catches_inaccurate_explanations(self):
        probe = runpy.run_path(str(SAMPLES.parents[1] / ".github" / "scripts" / "verify_pairs.py"))
        for vendor in ("cisco", "huawei"):
            self.assertEqual(probe["access"](1, vendor), 1)
            self.assertEqual(probe["access"](4094, vendor), 3)
            for mask in range(32):
                self.assertEqual(probe["trunk"](mask, vendor), 2)
        with patch("juicenetcli.compare._explain", return_value=[]):
            with self.assertRaisesRegex(RuntimeError, "omission"):
                probe["access"](20, "cisco")
            with self.assertRaisesRegex(RuntimeError, "trunk mutation"):
                probe["trunk"](0, "huawei")

    def test_compare_explain_does_not_mix_in_preflight_events(self):
        result = self.compare("--json", "--explain", vendor="both")
        for target in result["targets"]:
            for side in ("cisco", "huawei"):
                self.assertNotIn("events", target[side])

    def test_net_zero_and_duplicate_files(self):
        self.write("en\nconf t\nvlan 10\n:rollback", "display vlan")
        self.assertTrue(self.compare("--json")["same_state"])
        report = self.compare("--require-change", "--json", status=1)
        self.assertEqual(report["reason"], "no_net_change")
        with self.assertRaises(SystemExit) as duplicate:
            self.compare("--cisco-file", "ignored")
        self.assertEqual(duplicate.exception.code, 2)
