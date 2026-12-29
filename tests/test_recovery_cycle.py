"""Run the installation stability probe against the current sources as well as the wheel."""
import runpy
import unittest
from itertools import product
from pathlib import Path
from unittest.mock import patch

from juicenetcli.session import Session
from juicenetcli.simulator import Simulator

PROBE = runpy.run_path(str(Path(__file__).resolve().parents[1] / ".github" / "scripts" / "verify_batch.py"))
CYCLE = PROBE["cycle"]


class RecoveryCycleTests(unittest.TestCase):
    def lab(self):
        lab = Session(Simulator("huawei"), "cisco")
        self.addCleanup(lab.journal.close)
        lab.run(":checkpoint")
        return lab

    def test_fault_rotation_visits_all_positions_and_pairs_once_before_repeating(self):
        fault_case = PROBE["fault_case"]
        vendors = ("cisco", "huawei")
        for limit in (1, 5, 128):
            expected = set(product(range(1, limit + 1), vendors, vendors))
            order = [fault_case(i, limit) for i in range(4 * limit)]
            self.assertEqual(set(order), expected)
            self.assertEqual(fault_case(len(order), limit), order[0])
            self.assertEqual(order[0][0], 1)
            self.assertEqual(fault_case(4, limit)[0], limit)

    def test_repeat_around_vlan_wrap_with_one_checkpoint(self):
        lab = self.lab()
        original = lab.device.snapshot()
        for n in (0, 4092, 4093, 4094):
            CYCLE(lab, original, n)
            self.assertEqual(lab.device.snapshot(), original)
            self.assertEqual(lab.point.depth, 0)
            self.assertFalse(lab.point.ticket)

    def test_probe_detects_a_stale_code_accepted_without_change(self):
        lab = self.lab()
        run = lab.run

        def accept_without_change(line):
            if line.startswith(":restore ") and line != ":restore preview" and not lab.point.ticket:
                return "restored"
            return run(line)

        with patch.object(lab, "run", accept_without_change), self.assertRaisesRegex(RuntimeError, "Expired"):
            CYCLE(lab, lab.device.snapshot(), 1)
