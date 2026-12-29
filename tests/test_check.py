"""Check the installed program without access to a device or project files."""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from juicenetcli import __version__
from juicenetcli.errors import Error
from juicenetcli.main import main
from juicenetcli.output import simulated
from juicenetcli.simulator import Simulator


class OfflineCheckTests(unittest.TestCase):
    def launch(self, *args, data="", status=0):
        out = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {"JNCLI_HOME": str(Path(tmp) / "audit")}),
            patch("sys.argv", ["jncli", *args]),
            patch("sys.stdin", io.StringIO(data)),
            patch("juicenetcli.ssh.OpenSSH") as ssh,
            patch("subprocess.run") as child,
            redirect_stdout(out),
            redirect_stderr(out),
        ):
            self.assertEqual(main(), status)
            self.assertFalse((Path(tmp) / "audit").exists())
            child.assert_not_called()
            ssh.assert_not_called()
        return out.getvalue()

    def test_doctor_matches_repeated_versions_and_menu_uses_the_same_checks(self):
        record = SimpleNamespace(version=__version__)
        with patch("juicenetcli.doctor.distributions", return_value=[record, record]) as discover:
            out = self.launch("start", data="9\n\n")
            discover.assert_called_once_with(name="juicenetcli")
            self.assertIn("安装记录与运行版本一致", out)
            self.assertIn("6/6 项模拟检查通过", out)
            self.assertIn("Package records match", self.launch("doctor", "--lang", "en"))
            args = ("doctor", "--require-metadata", "--json")
            text = self.launch(*args)
            self.assertEqual(text, self.launch(*args, "--lang", "en"))
            report = json.loads(text)
            self.assertEqual(report["metadata"], "matching")
            self.assertEqual(report["installed_versions"], [__version__])
            self.assertEqual(report["version"], __version__)
            self.assertEqual(report["checks"], json.loads(self.launch("check", "--json"))["checks"])
            self.assertTrue(report["metadata_required"] and report["ok"])

    def test_doctor_accepts_source_only_unless_metadata_is_required(self):
        with patch("juicenetcli.doctor.distributions", return_value=[]):
            self.assertIn("直接运行解压包", self.launch("doctor"))
            report = json.loads(self.launch("doctor", "--json"))
            self.assertEqual(report["metadata"], "not_found")
            self.assertTrue(report["ok"])
            self.assertFalse(report["metadata_required"])
            strict = json.loads(self.launch("doctor", "--json", "--require-metadata", status=1))
            self.assertFalse(strict["ok"])
            self.assertTrue(strict["metadata_required"])

    def test_doctor_does_not_hide_old_records_even_if_the_first_matches(self):
        values = [SimpleNamespace(version=v) for v in (__version__, "0.9.0", "0.1.0")]
        with patch("juicenetcli.doctor.distributions", return_value=values):
            out = self.launch("start", data="9\n", status=1)
            self.assertIn("安装记录与运行版本不一致", out)
            self.assertIn("新文件夹", out)
            self.assertIn("检查未通过", out)
            report = json.loads(self.launch("doctor", "--json", status=1))
            self.assertEqual(report["metadata"], "mismatch")
            self.assertCountEqual(report["installed_versions"], [__version__, "0.9.0", "0.1.0"])
            self.assertFalse(report["ok"])
            self.assertTrue(all(item["ok"] for item in report["checks"]))

    def test_doctor_redacts_unreadable_records_and_still_checks_the_simulator(self):
        for value in (None, "1.0.0\nprivate-value", "0.1.0+private-value", "0.0.1234567"):
            with self.subTest(value=value), patch("juicenetcli.doctor.distributions",
                                                  return_value=[SimpleNamespace(version=value)]):
                out = self.launch("doctor", "--json", status=1)
                self.assertNotIn("private-value", out)
                report = json.loads(out)
                self.assertEqual(report["metadata"], "unreadable")
                self.assertEqual(report["installed_versions"], [])
                self.assertEqual(len(report["checks"]), 6)
        with patch("juicenetcli.doctor.distributions", side_effect=OSError("private-path")):
            out = self.launch("doctor", status=1)
            self.assertIn("无法读取", out)
            self.assertNotIn("private-path", out)

    def test_doctor_propagates_failed_simulation_even_with_matching_metadata(self):
        with (
            patch("juicenetcli.doctor.distributions", return_value=[SimpleNamespace(version=__version__)]),
            patch.object(Simulator, "execute", side_effect=Error("E5002", "private-detail")),
        ):
            out = self.launch("doctor", "--json", status=1)
            report = json.loads(out)
            self.assertEqual(report["metadata"], "matching")
            self.assertFalse(report["ok"])
            self.assertEqual(report["checks"][0]["error_code"], "E5002")
            self.assertTrue(report["checks"][-1]["ok"])
            self.assertNotIn("private-detail", out)

    def test_doctor_reads_real_dist_info_and_egg_info_without_site_packages(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for folder, filename, version in (
                ("juicenetcli-" + __version__ + ".dist-info", "METADATA", __version__),
                ("juicenetcli.egg-info", "PKG-INFO", "0.1.0"),
            ):
                (base / folder).mkdir()
                (base / folder / filename).write_text(
                    f"Metadata-Version: 2.1\nName: juicenetcli\nVersion: {version}\n", encoding="utf8")
            paths = os.pathsep.join([str(Path(__file__).resolve().parents[1] / "src"), tmp])
            result = subprocess.run(
                [sys.executable, "-P", "-S", "-m", "juicenetcli", "doctor", "--json"],
                cwd=tmp, capture_output=True, encoding="utf8", timeout=20, check=False,
                env={**os.environ, "PYTHONPATH": paths, "PYTHONUTF8": "1"})
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report["metadata"], "mismatch")
            self.assertIn("0.1.0", report["installed_versions"])
            self.assertIn(__version__, report["installed_versions"])
            self.assertNotIn(tmp, result.stdout + result.stderr)

    def test_duplicate_ranges_are_never_overwritten_or_executed(self):
        for dimension in ("vlan", "trunk", "route", "failure"):
            option = f"--{dimension}-range"
            for first in (("1", "5"), ("1", "1"), ("9", "2"), ("9999", "9999")):
                with self.subTest(dimension=dimension, first=first):
                    out, err = io.StringIO(), io.StringIO()
                    args = ["jncli", "check", option, *first, "--json", option, "1", "1"]
                    with (patch("sys.argv", args), patch("juicenetcli.check.run_checks") as checks,
                          redirect_stdout(out), redirect_stderr(err), self.assertRaises(SystemExit) as exit_code):
                        main()
                    checks.assert_not_called()
                    self.assertEqual(exit_code.exception.code, 2)
                    self.assertEqual(out.getvalue(), "")
                    self.assertIn(option + " accepts only one range", err.getvalue())

    def test_one_range_of_each_kind_still_combines_in_one_run(self):
        args = ["check", "--json", "--route-range", "0", "0", "--failure-range", "1", "1",
                "--vlan-range", "10", "10", "--trunk-range", "2", "2"]
        result = json.loads(self.launch(*args))
        for key, value in (("route", 0), ("failure", 1), ("vlan", 10), ("trunk", 2)):
            row = result[key + "_range"]
            self.assertEqual((row["first"], row["last"], row["passed"], row["expected"]), (value, value, 4, 4))

    def test_batch_failure_sweep_verifies_first_middle_and_last_step(self):
        for number in ("1", "65", "128"):
            report = json.loads(self.launch("check", "--failure-range", number, number, "--json"))
            self.assertTrue(report["ok"])
            self.assertEqual(report["failure_range"], {
                "first": int(number), "last": int(number), "expected": 4, "passed": 4, "failure": None})
        self.assertIn("Recovery 2–3   8/8", self.launch("check", "--failure-range", "2", "3", "--lang", "en"))
        for first, last in (("0", "1"), ("128", "129"), ("10", "9")):
            with self.assertRaises(SystemExit) as bad:
                self.launch("check", "--failure-range", first, last)
            self.assertEqual(bad.exception.code, 2)

    def test_failure_sweep_rejects_unusable_checkpoint_after_compensation(self):
        execute = Simulator.execute

        def ignore_followup(device, cmd, *, compensating=False):
            if cmd == "vlan 88":
                return
            return execute(device, cmd, compensating=compensating)

        with patch.object(Simulator, "execute", ignore_followup):
            report = json.loads(self.launch("check", "--failure-range", "2", "2", "--json", status=1))
        self.assertFalse(report["ok"])
        self.assertEqual(report["failure_range"]["passed"], 0)
        self.assertEqual(report["failure_range"]["failure"]["step"], 2)

    def test_failure_sweep_rejects_missing_name_restoration_and_reports_reproduction(self):
        execute = Simulator.execute

        def lose_name(device, cmd, *, compensating=False):
            if compensating and cmd == "name Lab200":
                return
            return execute(device, cmd, compensating=compensating)

        with patch.object(Simulator, "execute", lose_name):
            args = ("check", "--failure-range", "1", "3")
            report = json.loads(self.launch(*args, "--json", status=1))
            self.assertFalse(report["ok"])
            self.assertEqual(report["failure_range"]["passed"], 4)
            self.assertEqual(report["failure_range"]["failure"]["step"], 2)
            self.assertIn("jncli check --failure-range 2 2", self.launch(*args, status=1))

    def test_menu_option_six_and_exit(self):
        out = self.launch("start", data="6\n\n")
        self.assertIn("离线自检", out)
        self.assertIn("6/6", out)
        self.assertIn("未连接真实设备", out)
        self.assertNotIn("1/3", out)

    def test_both_languages(self):
        for lang, expected in [("zh", "故障恢复"), ("en", "Fault recovery")]:
            out = self.launch("check", "--lang", lang)
            self.assertIn(expected, out)
            self.assertIn("6/6", out)
            self.assertIn(__version__, out)

    def test_json_is_stable_and_contains_no_transcript(self):
        out = self.launch("check", "--json")
        self.assertEqual(len(out.splitlines()), 1)
        raw = json.loads(out)
        self.assertEqual(raw["version"], __version__)
        self.assertTrue(raw["ok"])
        self.assertEqual(raw["scope"], "simulation")
        self.assertEqual([case["id"] for case in raw["checks"]], [
            "cisco_to_huawei", "huawei_to_cisco", "preview", "recovery", "route_guard", "management_guard"])
        self.assertTrue(all(item["ok"] and item["error_code"] is None for item in raw["checks"]))
        self.assertEqual(out, self.launch("check", "--lang", "en", "--json"))
        for text in ("GigabitEthernet", "198.51.", "system-view", "hostname", ":apply"):
            self.assertNotIn(text, out)

    def test_failed_check_does_not_hide_the_other_results(self):
        with patch.object(Simulator, "execute", side_effect=Error("E5002", "private-detail")):
            out = self.launch("check", "--json", status=1)
        report = json.loads(out)
        self.assertFalse(report["ok"])
        self.assertEqual(report["checks"][0]["error_code"], "E5002")
        self.assertTrue(report["checks"][-1]["ok"])
        self.assertFalse(next(i for i in report["checks"] if i["id"] == "recovery")["ok"])
        self.assertNotIn("private-detail", out)

    def test_incorrect_native_translation_detected_even_when_state_matches(self):
        execute = Simulator.execute

        def wrong_trace(device, cmd, **kw):
            execute(device, cmd, **kw)
            device.trace[-1] = "incorrect"

        with patch.object(Simulator, "execute", wrong_trace):
            report = json.loads(self.launch("check", "--json", status=1))
        self.assertEqual(report["checks"][0]["error_code"], "E6001")
        self.assertEqual(report["checks"][1]["error_code"], "E6001")

    def test_wrong_vlan_display_or_raw_fails_even_when_the_state_matches(self):
        for fault in ("empty", "raw", "stale"):
            def bad_vlan(key, state, profile, syntax, fault=fault):
                text = simulated(key, state, profile, syntax)
                if key == "vlans":
                    if fault == "empty" and syntax != profile.vendor:
                        return ""
                    if fault == "raw" and syntax == profile.vendor:
                        return text.replace("Ethernet", "private-detail")
                    if fault == "stale" and 20 not in state.vlans:
                        return text + "\n20   -   private-detail"
                return text

            with self.subTest(fault=fault), patch("juicenetcli.session.simulated", bad_vlan):
                out = self.launch("check", "--json", status=1)
                checks = json.loads(out)["checks"]
                self.assertEqual([r["error_code"] for r in checks], ["E6001"] * 2 + [None] * 4)
                self.assertNotIn("private-detail", out)

    def test_unexpected_failure_is_sanitized_and_menu_signals_failure(self):
        with patch.object(Simulator, "snapshot", side_effect=RuntimeError("private-detail")):
            report = self.launch("check", "--json", status=1)
            menu = self.launch("start", data="6\n0\n", status=1)
        self.assertIn("E9000", report)
        self.assertIn("0/6", menu)
        self.assertNotIn("private-detail", report + menu)
        self.assertNotIn("Traceback", report + menu)

    def test_optimized_python_runs_the_same_checks(self):
        src = Path(__file__).resolve().parents[1] / "src"
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, PYTHONPATH=str(src), JNCLI_HOME=str(Path(tmp) / "audit"))
            p = subprocess.run([sys.executable, "-S", "-O", "-m", "juicenetcli", "check", "--json"],
                               cwd=tmp, env=env, check=False, capture_output=True, encoding="utf8", timeout=15)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertTrue(json.loads(p.stdout)["ok"])
            self.assertFalse((Path(tmp) / "audit").exists())
