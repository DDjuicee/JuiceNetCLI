import unittest
from pathlib import Path

from juicenetcli.drivers import Driver
from juicenetcli.errors import Error
from juicenetcli.model import ALL, vlan_text
from juicenetcli.session import Session
from juicenetcli.simulator import Simulator


class TrunkBatchTests(unittest.TestCase):
    current = frozenset(range(1000, 1210, 2))
    target = frozenset(range(1001, 1211, 2))

    def test_example_includes_all_even_vlans_and_preserves_vlan_ten(self):
        s = Session(Simulator("huawei", trunk=True), "cisco", dry_run=True)
        self.addCleanup(s.journal.close)
        example = Path(__file__).resolve().parents[1] / "examples/trunk-batches.jncli"
        for line in example.read_text(encoding="utf8").splitlines():
            if line and not line.startswith("#"):
                s.run(line)
        self.assertEqual(len(s.last.steps), 3)
        self.assertEqual(s.preview.ports["GigabitEthernet0/0/2"].allowed, {10, *range(100, 228, 2)})
        self.assertFalse(s.device.trace)

    def lab(self, vendor, **kwargs):
        sim = Simulator(vendor, trunk=True)
        sim.state.vlans.update(dict.fromkeys(self.current | self.target, ""))
        iface = "Gi0/2" if vendor == "cisco" else "GE0/0/2"
        s = Session(sim, "cisco", **kwargs)
        self.addCleanup(s.journal.close)
        for line in ("en", "conf t", "int " + iface):
            s.run(line)
        sim.state.ports[s.ctx.target].allowed = self.current
        return s

    def replace(self, s, values):
        return s.run("switchport trunk allowed vlan " + vlan_text(values))

    def test_multistep_replacement_is_one_verified_undo_unit(self):
        for vendor in ("huawei", "cisco"):
            s = self.lab(vendor)
            port = s.ctx.target
            before = s.device.snapshot()
            self.replace(s, self.target)
            plan = s.pending
            self.assertGreaterEqual(len(plan.steps), 6)
            self.assertFalse(s.device.trace)
            self.assertIn("W3003", s.run(":plan"))
            self.assertEqual(plan.risk, "high")
            previous = self.current
            pruned = False
            for step in plan.steps:
                now = step.expected.ports[port].allowed
                self.assertNotEqual(now, previous)
                if now < previous:
                    pruned = True
                    self.assertTrue(self.target <= now)
                else:
                    self.assertFalse(pruned)
                    self.assertTrue(previous < now <= self.current | self.target)
                for command in (step.command, *step.inverse):
                    self.assertLessEqual(len(command), 240)
                previous = now
            self.assertEqual(previous, self.target)
            s.run(":apply " + s.code)
            self.assertEqual(s.device.snapshot().ports[port].allowed, self.target)
            trace = list(s.device.trace)
            self.replace(s, self.target)
            self.assertEqual(s.device.trace, trace)
            self.assertEqual(len(s.undos), 1)
            preview = s.run(":rollback preview")
            self.assertIn(plan.steps[-1].inverse[0], preview)
            s.run(":rollback")
            self.assertEqual(s.device.snapshot(), before)
            self.assertEqual(s.device.trace[len(trace):], [step.inverse[0] for step in reversed(plan.steps)])

    def test_failure_at_each_batch_restores_verified_prefix(self):
        for vendor in ("cisco", "huawei"):
            s = self.lab(vendor)
            before = s.device.snapshot()
            self.replace(s, self.target)
            size = len(s.pending.steps)
            for number in range(1, size + 1):
                if not s.pending:
                    self.replace(s, self.target)
                s.run(f":fault fail:{number}")
                with self.assertRaisesRegex(Error, "E5002") as caught:
                    s.run(":apply " + s.code)
                self.assertEqual(s.device.snapshot(), before)
                self.assertFalse(s.undos or s.blocked or s.pending)
                d = caught.exception.d
                self.assertEqual(len(d.executed_commands), number - 1)
                self.assertEqual(d.rollback_state, "verified" if number > 1 else "not needed")

    def test_unavailable_vlan_stops_whole_plan_before_any_batch(self):
        s = self.lab("huawei")
        del s.device.state.vlans[max(self.target)]
        with self.assertRaisesRegex(Error, "E3004"):
            self.replace(s, self.target)
        self.assertFalse(s.device.trace or s.pending)

    def test_dry_run_does_not_queue_or_execute_batches(self):
        s = self.lab("huawei", dry_run=True)
        self.replace(s, self.target)
        self.assertFalse(s.pending or s.device.trace)
        self.assertGreater(len(s.last.steps), 2)
        self.assertEqual(s.preview.ports[s.ctx.target].allowed, self.target)
        self.assertEqual(s.device.state.ports[s.ctx.target].allowed, self.current)

    def test_huawei_input_to_cisco_add_and_remove(self):
        s = self.lab("cisco")
        s.run(":syntax huawei")
        s.run("system-view")
        s.run("int Gi0/2")
        add = "port trunk allow-pass vlan " + vlan_text(self.target, "huawei")
        s.run(add)
        self.assertGreater(len(s.last.steps), 1)
        self.assertFalse(s.pending)
        self.assertEqual(s.device.snapshot().ports[s.ctx.target].allowed, self.current | self.target)
        s.run("undo " + add)
        s.run(":apply " + s.code)
        self.assertEqual(s.device.snapshot().ports[s.ctx.target].allowed, self.current)

    def test_long_ranges_stay_compact_and_do_not_split_at_digits(self):
        for vendor in ("cisco", "huawei"):
            driver = Driver(vendor)
            self.assertEqual(list(driver.allowed_batches(ALL)), [ALL])
            self.assertEqual(list(driver.allowed_batches(frozenset())), [])
            sample = frozenset(range(1, 4095, 2)) | frozenset(range(100, 3200))
            parts = list(driver.allowed_batches(sample))
            self.assertEqual(sum(map(len, parts)), len(sample))
            self.assertEqual(frozenset.union(*parts), sample)
            self.assertTrue(any(set(range(100, 3200)) <= part for part in parts))
            self.assertEqual(parts, list(driver.allowed_batches(sample)))
            for part in parts:
                self.assertTrue(part)
                for add in (True, False):
                    self.assertLessEqual(len(driver.allowed(add, part)), 240)

    def test_inverse_length_sets_batch_boundary(self):
        for vendor in ("cisco", "huawei"):
            driver = Driver(vendor)
            # A valid forward command can still have an overlong inverse.
            limit = frozenset(range(100, 202, 2))
            if vendor == "huawei":
                limit = limit | {1, 10}
            self.assertEqual(len(driver.allowed(False, limit)), 240)
            self.assertEqual(list(driver.allowed_batches(limit)), [limit])
            ids = limit | ({10} if vendor == "cisco" else {2, 20})
            self.assertEqual(len(driver.allowed(True, ids)), 240)
            self.assertGreater(len(driver.allowed(False, ids)), 240)
            parts = list(driver.allowed_batches(ids))
            self.assertEqual(len(parts), 2)
            self.assertEqual(parts[0] | parts[1], ids)
