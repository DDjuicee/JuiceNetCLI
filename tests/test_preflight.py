import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path, PureWindowsPath
from unittest.mock import patch

from juicenetcli.main import main
from juicenetcli.preflight import MAX_BYTES, MAX_COMMANDS, inspect_script

EXAMPLES = Path(__file__).parents[1] / "examples"


class PreflightTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def file(self, text, filename="private-file.jncli"):
        path = self.root / filename
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        return path

    def cli(self, *args, status=0):
        out, err = io.StringIO(), io.StringIO()
        home = self.root / "unused"
        with (
            patch.object(sys, "argv", ["jncli", "preflight", *map(str, args)]),
            patch.dict(os.environ, JNCLI_HOME=str(home)),
            patch("subprocess.Popen", side_effect=AssertionError("external process")),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            result = main()
        self.assertEqual(result, status, out.getvalue() + err.getvalue())
        self.assertEqual(err.getvalue(), "")
        self.assertFalse(home.exists())
        return out.getvalue()

    def test_both_targets_freeze_each_path_and_do_not_merge_labels_or_results(self):
        from juicenetcli import preflight

        path = self.file("en\nconf t\nint Gi0/1\ndescription PrivateLabel")
        args = ("--vendor", "both", "--syntax", "cisco", "--file", path, "--file", path,
                "--json", "--explain", "--require-change")
        with patch.object(preflight, "_read", wraps=preflight._read) as read:
            raw = self.cli(*args)
        read.assert_called_once_with(path)
        self.assertNotIn("PrivateLabel", raw)
        self.assertNotIn(path.name, raw)
        result = json.loads(raw)
        self.assertEqual((result["passed"], result["total"], result["port_mapping"]), (2, 2, "JN-SIM-4"))
        self.assertEqual([t["vendor"] for t in result["targets"]], ["cisco", "huawei"])
        for target in result["targets"]:
            self.assertTrue(target["ok"])
            self.assertEqual([r["file"] for r in target["files"]], [1, 2])
            for row in target["files"]:
                self.assertEqual(row["changes"], 1)
                self.assertEqual(row["events"][0]["status"], "verified")
        single = self.cli("--vendor", "huawei", "--syntax", "cisco", "--file", path, "--json", status=1)
        self.assertEqual(json.loads(single)["files"][0]["error_code"], "E3002")

    def test_windows_case_variants_never_reuse_another_scripts_success(self):
        # Model a case-sensitive directory on any runner without changing filesystem settings.
        paths = ("Lab.jncli", "lab.jncli", "LAB.jncli", "Lab.jncli")
        self.assertEqual(PureWindowsPath(paths[0]), PureWindowsPath(paths[1]))
        with (patch("juicenetcli.main.Path", PureWindowsPath),
              patch("juicenetcli.preflight._read", side_effect=[
                  ["enable", "configure terminal", "vlan 10"],
                  ["enable", "configure terminal", "vlan 5000"],
                  FileNotFoundError("private path"),
              ]) as read):
            raw = self.cli("--vendor", "both", "--syntax", "cisco", "--json", "--file", *paths, status=1)
        self.assertEqual([str(c.args[0]) for c in read.call_args_list], list(paths[:3]))
        self.assertNotIn("lab.jncli", raw.lower())
        self.assertNotIn("private path", raw)
        report = json.loads(raw)
        self.assertEqual((report["passed"], report["total"]), (2, 4))
        for target in report["targets"]:
            self.assertEqual([r["error_code"] for r in target["files"]], [None, "E1003", "E1005", None])

    def test_both_targets_count_intersection_not_the_smaller_pass_total(self):
        a = self.file("en\nconf t\nhostname Switch")
        b = self.file("en\nconf t\nhostname Huawei", "second.jncli")
        args = ("--vendor", "both", "--syntax", "cisco", "--require-change", "--file", a, b)
        report = json.loads(self.cli(*args, "--json", status=1))
        self.assertFalse(report["ok"])
        self.assertEqual((report["passed"], report["total"]), (0, 2))
        left, right = report["targets"]
        self.assertEqual((left["passed"], right["passed"]), (1, 1))
        self.assertEqual([r["reason"] for r in left["files"]], ["no_net_change", None])
        self.assertEqual([r["reason"] for r in right["files"]], [None, "no_net_change"])
        self.assertIn("两个目标均通过的脚本 · 0/2", self.cli(*args, status=1))
        self.assertIn("Scripts passing on both targets · 0/2", self.cli(*args, "--lang", "en", status=1))

    def test_both_targets_keep_management_protection_and_isolate_read_errors(self):
        missing = self.root / "absent.jncli"
        protected = self.file("sys\nint GE0/0/4\nshutdown")
        valid = EXAMPLES / "compare" / "vrp.jncli"
        args = ("--vendor", "both", "--syntax", "huawei", "--dry-run", "--explain", "--json",
                "--file", missing, protected, valid)
        report = json.loads(self.cli(*args, status=1))
        self.assertEqual(report["passed"], 1)
        for target in report["targets"]:
            unread, denied, accepted = target["files"]
            self.assertEqual(unread["error_code"], "E1005")
            self.assertEqual((denied["error_code"], denied["line"]), ("E7002", 3))
            self.assertTrue(accepted["ok"])
            self.assertEqual(accepted["events"][-1]["status"], "preview")
        with patch("juicenetcli.preflight._read", side_effect=RuntimeError("secret value")) as read:
            text = self.cli("--vendor", "both", "--syntax", "cisco", "--file", missing, status=1)
        read.assert_called_once_with(missing)
        self.assertEqual(text.count("E9000"), 2)
        self.assertNotIn("secret value", text)

    def test_dual_preflight_trunk_fixture_exposes_one_target_failure_then_passes(self):
        samples = EXAMPLES / "dual-preflight"
        files = (samples / "before.jncli", samples / "after.jncli")
        args = ("--vendor", "both", "--syntax", "cisco", "--dry-run", "--require-change", "--explain")
        result = json.loads(self.cli(*args, "--json", "--file", *files, status=1))
        self.assertEqual((result["ok"], result["passed"], result["total"]), (False, 1, 2))
        ios, vrp = result["targets"]
        self.assertEqual((ios["passed"], vrp["passed"]), (2, 1))
        self.assertEqual(ios["files"][0]["high_risk_lines"], [8])
        blocked = vrp["files"][0]
        self.assertEqual((blocked["line"], blocked["error_code"], blocked["reason"]), (8, "E3004", "script_failed"))
        for target, status in ((ios, "unchanged"), (vrp, "preview")):
            fixed = target["files"][1]
            self.assertTrue(fixed["ok"])
            self.assertEqual(fixed["high_risk_lines"], [9])
            self.assertEqual(fixed["events"][-2]["status"], status)
            self.assertEqual(fixed["events"][-1]["change"], "native")
        self.assertIn("两个目标均通过的脚本 · 1/1", self.cli(*args, "--file", files[1]))

    def test_both_targets_require_explicit_input_syntax_before_reading_any_file(self):
        for options in ((), ("--syntax", "native")):
            with patch("juicenetcli.preflight._read") as read, self.assertRaises(SystemExit) as caught:
                self.cli("--vendor", "both", *options, "--file", "unused")
            self.assertEqual(caught.exception.code, 2)
            read.assert_not_called()

    def test_preflight_cannot_silently_replace_the_selected_targets_or_syntax(self):
        for options in (("--vendor", "both", "--vendor=cisco", "--syntax", "cisco"),
                        ("--vendor", "both", "--syntax", "native", "--syntax=huawei"),
                        ("--vendor", "huawei", "--syntax=cisco", "--syntax", "huawei")):
            with patch("juicenetcli.preflight._read") as read, self.assertRaises(SystemExit) as caught:
                self.cli(*options, "--file", "unused")
            self.assertEqual(caught.exception.code, 2)
            read.assert_not_called()

    def test_repeated_file_groups_are_aggregated_and_limited_together(self):
        invalid = self.file("en\nconf t\nvlan 5000")
        valid = EXAMPLES / "cisco-to-huawei.jncli"
        result = json.loads(self.cli("--vendor", "huawei", "--syntax", "cisco", "--json",
                                     "--file", invalid, valid, "--file", valid, status=1))
        self.assertEqual([row["error_code"] for row in result["files"]], ["E1003", None, None])
        self.assertEqual(result["passed"], 2)
        with self.assertRaises(SystemExit) as caught:
            self.cli("--vendor", "cisco", "--file", *([invalid] * 32), "--file", valid)
        self.assertEqual(caught.exception.code, 2)

    def test_preflight_needs_no_home_directory(self):
        with patch.object(Path, "home", side_effect=AssertionError("home lookup")):
            self.assertIn("1/1", self.cli("--vendor", "huawei", "--file", self.file("display vlan")))

    def test_reject_hidden_separators_even_on_comments_and_blank_lines(self):
        for char in ("\u2028", "\u2029", "\x85", "\x00", "\ufeff", "\u200b", "\x1b"):
            for line in (char, f"vlan batch 10{char}20", f"# note{char}vlan 20"):
                path = self.file("sys\r\n" + line + "\ndisplay vlan")
                row = inspect_script(path, 1, "huawei", "native")
                self.assertEqual((row["error_code"], row["line"], row["changes"]), ("E1003", 2, 0))
        good = self.file("\ufeffsys\r\nvlan batch 10\t20\rdisplay vlan")
        self.assertTrue(inspect_script(good, 1, "huawei", "native")["ok"])

    def test_first_error_line_and_next_script(self):
        failed = self.file("\ufeff# example\r\n\r\nen\r\nconf t\r\nvlan 5000\r\nvlan 25\r\n")
        out = self.cli("--vendor", "huawei", "--syntax", "cisco", "--file", failed,
                       EXAMPLES / "cisco-to-huawei.jncli", status=1)
        self.assertIn("1/2", out)
        self.assertIn("文件 1 · 第 5 行 · E1003", out)
        self.assertIn("文件 2 · 通过", out)
        self.assertNotIn("5000", out)
        self.assertNotIn(failed.name, out)

    def test_review_keeps_logical_undo_origin_across_no_op_and_preview(self):
        code = "en\nconf t\nvlan 42\nexit\nvlan 42\n:rollback preview\n:rollback\n:verify"
        args = ("--vendor", "cisco", "--file", self.file(code))
        plain = json.loads(self.cli(*args, "--json"))
        review = json.loads(self.cli(*args, "--explain", "--json"))
        events = review["files"][0].pop("events")
        self.assertEqual(review, plain)
        self.assertEqual([(e["line"], e["status"], e["source_line"]) for e in events],
                         [(3, "verified", None), (5, "unchanged", None),
                          (6, "undo_preview", 3), (7, "undone", 3)])
        self.assertTrue(all(e["change"] == "create_vlan" for e in events))
        self.assertIn("第 7 行 · 创建 VLAN · 已撤销 · 对应第 3 行", self.cli(*args, "--explain"))
        self.assertIn("Undo preview only · From line 3", self.cli(*args, "--explain", "--lang", "en"))

    def test_review_distinguishes_pending_preview_and_discard_without_changing_counts(self):
        script = self.file("en\nconf t\nint GE0/0/2\nsw tr al vl 10,40\n:discard")
        args = ("--vendor", "huawei", "--syntax", "cisco", "--trunk", "--file", script, "--explain")
        blocked = json.loads(self.cli(*args, "--json", status=1))["files"][0]
        self.assertEqual((blocked["error_code"], blocked["changes"], blocked["steps"]), ("E7003", 0, 0))
        self.assertEqual(blocked["events"], [{"line": 4, "change": "replace_allowed",
                         "status": "needs_confirmation", "risk": "high", "planned_steps": 2, "source_line": None}])
        self.assertNotIn(":apply", self.cli(*args, status=1))
        result = json.loads(self.cli(*args, "--dry-run", "--require-change", "--json", status=1))["files"][0]
        self.assertEqual((result["reason"], result["steps"], result["high_risk_lines"]), ("no_net_change", 2, [4]))
        self.assertEqual([e["status"] for e in result["events"]], ["preview", "discarded"])

    def test_review_does_not_disclose_values_paths_or_errors_and_never_replays_a_script(self):
        from juicenetcli import preflight

        block = ("sys\nsysname PrivateName\nint Gi0/3\ndescription PrivateLabel\nip address 198.51.100.1 24\n"
                 "quit\nip route-static 203.0.113.0 24 198.51.100.2\nint Gi0/3\nshutdown\n")
        path = self.file(block)
        secret = self.file("sys\nint Gi0/3\ndescription password SecretValue", "private-secret.jncli")
        args = ("--vendor", "cisco", "--syntax", "huawei", "--file", path, secret)
        plain = json.loads(self.cli(*args, "--json", status=1))
        with patch.object(preflight, "inspect_run", wraps=preflight.inspect_run) as inspect:
            text = self.cli(*args, "--json", "--explain", status=1)
        self.assertEqual(inspect.call_count, 2)
        self.assertEqual(text, self.cli(*args, "--json", "--explain", "--lang", "en", status=1))
        for output in (text, self.cli(*args, "--explain", status=1)):
            for value in (path.name, secret.name, "PrivateName", "PrivateLabel", "SecretValue", "198.51.", "Gi0/3",
                          "password", "203.0.", "ip route-static"):
                self.assertNotIn(value, output)
        result = json.loads(text)
        a, b = result["files"]
        self.assertEqual((a["error_code"], a["line"], b["error_code"]), ("E3004", 9, "E7002"))
        events = a.pop("events")
        self.assertEqual((events[-1]["status"], events[-1]["risk"]), ("blocked", "high"))
        self.assertEqual([e["change"] for e in events[:-1]], ["hostname", "description", "address", "create_route"])
        self.assertEqual(b.pop("events"), [])
        self.assertEqual(result, plain)

    def test_optional_net_change_keeps_operation_counts_and_default_json(self):
        query = self.file("show vlan")
        undo = self.file("en\nconf t\nvlan 42\n:rollback", "undo.jncli")
        edited = self.file("en\nconf t\nvlan 42\nexit\nvlan 42", "edited.jncli")
        args = ("--vendor", "cisco", "--file", query, undo, edited)
        default = json.loads(self.cli(*args, "--json"))
        self.assertEqual(default["passed"], 3)
        self.assertNotIn("require_change", default)
        for row in default["files"]:
            self.assertNotIn("changed_from_start", row)
            self.assertNotIn("reason", row)
        strict = json.loads(self.cli(*args, "--require-change", "--json", status=1))
        self.assertTrue(strict["require_change"])
        self.assertEqual(strict["passed"], 1)
        a, b, c = strict["files"]
        self.assertEqual([a["changed_from_start"], b["changed_from_start"], c["changed_from_start"]],
                         [False, False, True])
        self.assertEqual((b["changes"], b["rollbacks"], c["no_ops"]), (1, 1, 1))
        for row in (a, b):
            self.assertEqual((row["reason"], row["line"], row["error_code"]), ("no_net_change", None, None))
        self.assertIsNone(c["reason"])
        text = self.cli(*args, "--require-change", status=1)
        self.assertIn("文件 2 · 未通过，最终状态与初始状态相同", text)
        self.assertIn("文件 3 · 通过", text)
        self.assertNotIn(undo.name, text)
        english = self.cli(*args, "--require-change", "--lang", "en", status=1)
        self.assertIn("File 1 · Failed. No net change.", english)

    def test_net_change_uses_last_candidate_and_never_masks_an_error(self):
        block = "en\nconf t\nint GE0/0/2\nsw tr al vl 10,40\n:discard\n"
        discard = self.file(block)
        files = ("--file", EXAMPLES / "trunk.jncli", discard, EXAMPLES / "diagnostic.jncli")
        options = ("--vendor", "huawei", "--syntax", "cisco", "--trunk", "--require-change", "--json")
        result = json.loads(self.cli(*options, "--dry-run", *files, status=1))
        self.assertEqual(result["passed"], 1)
        self.assertEqual([r["changed_from_start"] for r in result["files"]], [True, False, None])
        _, b, c = result["files"]
        self.assertEqual((b["changes"], b["steps"], b["high_risk_lines"]), (1, 2, [4]))
        self.assertEqual((c["reason"], c["error_code"], c["line"]), ("script_failed", "E1003", 4))
        blocked = json.loads(self.cli(*options, *files, status=1))["files"][1]
        self.assertEqual((blocked["error_code"], blocked["line"], blocked["changed_from_start"]), ("E7003", 4, None))
        changed = self.file(block + "en\nconf t\nvlan 88\n")
        self.assertTrue(json.loads(self.cli(*options, "--dry-run", "--file", changed))["ok"])

    def test_independent_files_no_ops_and_rollback(self):
        first = self.file("en\nconf t\nvlan 80\nexit\nvlan 80\nend\n:verify\n")
        second = self.file("en\nconf t\nint Gi0/1\nsw acc vlan 80\n", "second.jncli")
        third = self.file("en\nconf t\nvlan 42\n:rollback\n:verify\n:exit\n", "third.jncli")
        payload = json.loads(self.cli("--vendor", "cisco", "--json", "--file",
                                      first, second, third, status=1))
        self.assertFalse(payload["ok"])
        self.assertEqual((payload["passed"], payload["total"]), (2, 3))
        a, b, c = payload["files"]
        self.assertEqual((a["changes"], a["steps"], a["no_ops"]), (1, 1, 1))
        self.assertEqual((b["file"], b["line"], b["error_code"]), (2, 4, "E3004"))
        self.assertEqual((c["changes"], c["rollbacks"]), (1, 1))

    def test_approval_is_never_guessed(self):
        path = self.file("en\nconf t\nint GE0/0/2\nsw tr al vl 10,40\n")
        args = ["--vendor", "huawei", "--syntax", "cisco", "--trunk", "--file", path]
        normal = self.cli(*args, "--lang", "en", status=1)
        self.assertIn("line 4", normal)
        self.assertIn("E7003", normal)
        self.assertIn("--dry-run", normal)
        self.assertNotIn(":apply", normal)
        preview = json.loads(self.cli(*args, "--dry-run", "--json"))
        self.assertTrue(preview["dry_run"])
        self.assertEqual(preview["files"][0]["high_risk_lines"], [4])
        self.assertEqual(preview["files"][0]["steps"], 2)

    def test_no_sensitive_input_or_paths_in_results(self):
        path = self.file("en\nconf t\nint Gi0/1\ndescription password never-print-this\n")
        for option in ([], ["--json"]):
            out = self.cli("--vendor", "cisco", "--file", path, *option, status=1)
            self.assertIn("E7002", out)
            for text in (path.name, "description", "never-print-this", "password"):
                self.assertNotIn(text, out)

    def test_unsupported_interaction_is_an_explicit_failure(self):
        for cmd in (":new huawei", ":reconnect", ":use 1", ":fault verify", ":apply 000000",
                    ":checkpoint", ":restore preview", "show ?"):
            result = inspect_script(self.file(cmd), 1, "cisco", "native")
            self.assertEqual((result["error_code"], result["line"]), ("E7002", 1))
        for leave in (":exit", "exit"):
            result = inspect_script(self.file(leave + "\n# ignored\nshow vlan"), 1, "cisco", "native")
            self.assertEqual((result["error_code"], result["line"]), ("E1002", 3))

    def test_invalid_empty_and_bounded_inputs(self):
        missing = self.root / "absent"
        for path in (missing, self.root, self.file(b"\xff")):
            result = inspect_script(path, 1, "cisco", "native")
            self.assertEqual((result["error_code"], result["line"]), ("E1005", None))
        for source in ("# only comments\n\n", " " * (MAX_BYTES + 1), "a" * 1025,
                       "en\u2028conf t", "show vlan\n" * (MAX_COMMANDS + 1)):
            result = inspect_script(self.file(source), 1, "cisco", "native")
            self.assertEqual(result["error_code"], "E1003")
        self.assertEqual(result["line"], MAX_COMMANDS + 1)

    def test_too_many_inputs_fail_before_opening_a_file(self):
        args = ["jncli", "preflight", "--vendor", "cisco", "--file", *(["private-file.jncli"] * 33)]
        with (patch.object(sys, "argv", args), redirect_stderr(io.StringIO()) as stderr,
              patch("juicenetcli.preflight._read") as read, self.assertRaises(SystemExit) as exc):
            main()
        self.assertEqual(exc.exception.code, 2)
        self.assertIn("32", stderr.getvalue())
        read.assert_not_called()

    def test_unexpected_failure_does_not_print_details_or_block_the_next_file(self):
        first = self.file("show vlan")
        second = self.file("show vlan", "second.jncli")
        with patch("juicenetcli.preflight._read", side_effect=[RuntimeError("private-text"), ["show vlan"]]):
            output = self.cli("--vendor", "cisco", "--file", first, second, "--json", status=1)
        self.assertNotIn("private-text", output)
        result = json.loads(output)
        self.assertEqual(result["files"][0]["error_code"], "E9000")
        self.assertTrue(result["files"][1]["ok"])

    def test_all_shipped_examples(self):
        for target, syntax, trunk, names in (
            ("huawei", "cisco", False, ("cisco-to-huawei", "compatibility")),
            ("cisco", "huawei", False, ("huawei-to-cisco", "routing")),
            ("huawei", "cisco", True, ("trunk", "trunk-batches")),
        ):
            flags = ["--dry-run", "--trunk"] if trunk else []
            files = [EXAMPLES / (name + ".jncli") for name in names]
            result = json.loads(self.cli("--vendor", target, "--syntax", syntax, *flags,
                                         "--json", "--file", *files))
            self.assertEqual(result["passed"], 2)
        row = inspect_script(EXAMPLES / "diagnostic.jncli", 1, "huawei", "cisco")
        self.assertEqual((row["error_code"], row["line"]), ("E1003", 4))
