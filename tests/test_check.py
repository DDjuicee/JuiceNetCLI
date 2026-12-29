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
