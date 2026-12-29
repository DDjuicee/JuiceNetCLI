import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from juicenetcli.errors import Error
from juicenetcli.main import main
from juicenetcli.simulator import Simulator
from juicenetcli.trunk_check import TOTAL, check_trunks, transition


class TrunkSweepTests(unittest.TestCase):
    def cli(self, *args, status=0):
        buffer = io.StringIO()
        with (
            patch("sys.argv", ["jncli", "check", "--trunk-range", *args]),
            patch("juicenetcli.ssh.OpenSSH") as ssh,
            patch("subprocess.Popen") as child,
            redirect_stdout(buffer),
            redirect_stderr(buffer),
        ):
            self.assertEqual(main(), status, buffer.getvalue())
            ssh.assert_not_called()
            child.assert_not_called()
        return buffer.getvalue()

    def test_transition_numbering_and_complete_partition(self):
        self.assertEqual(TOTAL, 1024)
        self.assertEqual(transition(1), (set(), set()))
        self.assertEqual(transition(35), ({1}, {10}))
        self.assertEqual(transition(1024), ({1, 10, 20, 30, 40}, {1, 10, 20, 30, 40}))
        self.assertEqual(len({transition(n) for n in range(1, 1025)}), 1024)
        seen = []
        with patch("juicenetcli.trunk_check._exercise", side_effect=lambda *args: seen.append(args)):
            for i in range(8):
                result = check_trunks(i * 128 + 1, (i + 1) * 128, quiet=True)
                self.assertEqual(result["passed"], 512)
        self.assertEqual((len(seen), len(set(seen))), (4096, 4096))

    def test_empty_unchanged_add_remove_and_mixed(self):
        for n in (1, 2, 32, 33, 34, 35, 449, 481, 993, 1024):
            with self.subTest(case=n):
                result = check_trunks(n, n, quiet=True)
                self.assertEqual(result["passed"], 4, result)

    def test_one_invocation_can_exercise_both_ranges(self):
        result = json.loads(self.cli("34", "35", "--vlan-range", "10", "11", "--json"))
        self.assertTrue(result["ok"])
        self.assertEqual(result["vlan_range"]["passed"], 8)
        self.assertEqual(result["trunk_range"]["passed"], 8)
        self.assertIn("Trunk 35–35   4/4", self.cli("35", "35"))

    def test_rejects_invalid_range_before_simulation(self):
        with patch("juicenetcli.trunk_check._exercise") as run:
            for low, high in ((0, 1), (5, 4), (1024, 1025)):
                with self.assertRaisesRegex(Error, "E1003"):
                    check_trunks(low, high)
                with self.assertRaises(SystemExit) as err:
                    self.cli(str(low), str(high))
                self.assertEqual(err.exception.code, 2)
            run.assert_not_called()

    def test_failure_discloses_only_known_inputs(self):
        with patch("juicenetcli.trunk_check._exercise", side_effect=RuntimeError("private-detail")):
            raw = self.cli("35", "40", "--json", status=1)
            normal = self.cli("35", "40", status=1)
        self.assertNotIn("private-detail", raw + normal)
        self.assertIn("jncli check --trunk-range 35 35", normal)
        failure = json.loads(raw)["trunk_range"]["failure"]
        self.assertEqual(failure, {"case": 35, "syntax": "cisco", "target": "cisco",
                                   "original": [1], "requested": [10], "error_code": "E9000"})

    def test_corrupted_native_trace_is_detected_even_if_final_state_matches(self):
        execute = Simulator.execute

        def extra_command(device, cmd, *, compensating=False):
            execute(device, cmd, compensating=compensating)
            device.trace.append("unexpected")

        with patch.object(Simulator, "execute", extra_command):
            result = check_trunks(2, 2)
        self.assertEqual(result["failure"]["error_code"], "E6001")

    def test_second_write_injection_really_exercises_compensation(self):
        execute = Simulator.execute
        faults = []

        def observe(device, cmd, *, compensating=False):
            if not compensating and device.fault == "partial" and device.count == 1:
                faults.append(device.profile.vendor)
            execute(device, cmd, compensating=compensating)

        with patch.object(Simulator, "execute", observe):
            result = check_trunks(35, 35)
        self.assertIsNone(result["failure"])
        self.assertEqual(faults, ["cisco", "huawei"])
