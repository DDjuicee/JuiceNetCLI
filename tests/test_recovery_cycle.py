"""Run the installation stability probe against the current sources as well as the wheel."""
import runpy
import unittest
from collections import Counter
from itertools import product
from pathlib import Path
from unittest.mock import patch

from juicenetcli.errors import Error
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

    def test_mixed_recovery_case_can_be_replayed_and_detects_wrong_state(self):
        script = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "verify_mixed.py"
        probe = runpy.run_path(str(script))
        first, second = Counter(), Counter()
        for counts in (first, second):
            for case in range(8):
                probe["exercise"](case, 24, counts)
        self.assertEqual(first, second)
        self.assertEqual(first["restores"], 8)
        self.assertEqual(sum(first.values()) - first["restores"], 8 * 24)
        self.assertTrue(all(first[k] for k in ("changes", "discards", "no_ops", "rejections", "undos")))
        execute = Simulator.execute

        def drift(lab, cmd, *, compensating=False):
            execute(lab, cmd, compensating=compensating)
            if compensating:
                lab.state.hostname = "External"

        with patch.object(Simulator, "execute", drift), self.assertRaises((Error, RuntimeError)):
            probe["exercise"](0, 24, Counter())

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
