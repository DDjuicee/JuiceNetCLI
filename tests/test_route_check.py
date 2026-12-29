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
from juicenetcli.route_check import check_routes
from juicenetcli.simulator import Simulator


class RouteRangeTests(unittest.TestCase):
    def launch(self, *args, status=0):
        out = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as home,
            patch.dict(os.environ, {"JNCLI_HOME": home}),
            patch("sys.argv", ["jncli", "check", "--route-range", *args]),
            patch("subprocess.Popen") as child,
            patch("juicenetcli.ssh.OpenSSH") as ssh,
            redirect_stdout(out),
            redirect_stderr(out),
        ):
            self.assertEqual(main(), status)
            child.assert_not_called()
            ssh.assert_not_called()
            self.assertFalse(list(Path(home).iterdir()))
        return out.getvalue()

    def test_all_destination_masks_including_default_and_host(self):
        result = json.loads(self.launch("0", "32", "--json"))
        self.assertTrue(result["ok"])
        self.assertEqual(result["route_range"],
                         {"first": 0, "last": 32, "passed": 132, "expected": 132, "failure": None})

    def test_combined_run_and_readable_report(self):
        report = self.launch("31", "32", "--vlan-range", "1", "1", "--trunk-range", "1", "1")
        self.assertIn("IPv4 31–32   8/8", report)
        self.assertIn("Trunk 1–1   4/4", report)
        self.assertIn("VLAN 1–1   4/4", report)

    def test_invalid_ranges_and_reversed_bounds_never_run(self):
        with patch("juicenetcli.route_check._exercise") as scenario:
            for a, b in ((-1, 1), (2, 1), (0, 33)):
                with self.assertRaisesRegex(Error, "E1003"):
                    check_routes(a, b)
                with self.assertRaises(SystemExit) as caught:
                    self.launch(str(a), str(b))
                self.assertEqual(caught.exception.code, 2)
            scenario.assert_not_called()

    def test_native_trace_is_independently_checked_and_details_stay_local(self):
        execute = Simulator.execute

        def corrupt(device, command, **kwargs):
            execute(device, command, **kwargs)
            if command.startswith("ip route-static "):
                device.trace[-1] = "private-detail"

        with patch.object(Simulator, "execute", corrupt):
            report = self.launch("0", "1", "--json", status=1)
        self.assertNotIn("private-detail", report)
        result = json.loads(report)
        self.assertFalse(result["ok"])
        self.assertTrue(all(i["ok"] for i in result["checks"]))
        self.assertEqual(result["route_range"]["passed"], 1)
        self.assertEqual(result["route_range"]["failure"],
                         {"prefix": 0, "syntax": "cisco", "target": "huawei", "error_code": "E6001"})

    def test_failure_has_a_specific_rerun_and_hides_internal_text(self):
        with patch("juicenetcli.route_check._exercise", side_effect=RuntimeError("private-detail")):
            report = self.launch("17", "32", status=1)
        self.assertIn("jncli check --route-range 17 17", report)
        self.assertIn("E9000", report)
        self.assertNotIn("private-detail", report)
