import unittest
from pathlib import Path

from juicenetcli.drivers import Driver
from juicenetcli.errors import Error
from juicenetcli.model import ALL, Context, vlan_text
from juicenetcli.parser import parse
from juicenetcli.session import Session
from juicenetcli.simulator import Simulator


class TrunkBatchTests(unittest.TestCase):
    current = frozenset(range(1000, 1210, 2))
    target = frozenset(range(1001, 1211, 2))

    def test_except_replaces_from_full_universe_with_normal_guardrails(self):
        for vendor, suffix in (("cisco", "Gi0/2"), ("huawei", "GE0/0/2")):
            lab = Simulator(vendor, trunk=True)
            s = Session(lab, "cisco")
            self.addCleanup(s.journal.close)
            original = lab.snapshot()
            for line in ("en", "conf t", "int " + suffix):
                s.run(line)
            with self.assertRaisesRegex(Error, "E3004"):
                s.run("sw tr al vl except 20,30")
            self.assertEqual(lab.trace, [])
            self.assertEqual(s.complete("sw tr al vl ex"), ["except"])
            command = "sw tr al vl EXCEPT 1-9,11-39,41-4094"
            s.run(command)
            self.assertTrue(s.pending)
            self.assertEqual(s.pending.risk, "high")
            self.assertEqual(lab.snapshot(), original)
            s.run(":apply " + s.code)
            s.run(":verify")
            self.assertEqual(lab.snapshot().ports[s.ctx.target].allowed, {10, 40})
            trace = list(lab.trace)
            self.assertEqual(len(trace), 2)
            s.run(command)
            self.assertIsNone(s.pending)
            self.assertEqual(lab.trace, trace)
            s.run(":rollback")
            self.assertEqual(lab.snapshot(), original)

    def test_exclusion_errors_point_to_the_original_input_and_never_accept_keywords(self):
        ctx = Context("cisco", "interface", "Gi0/2")
        for tail in ("all", "none", "add 10", "", "3-2", "-1", "4095", "10,,11"):
            with self.assertRaisesRegex(Error, "E1003"):
                parse("sw tr al vl except " + tail, ctx)
        text = "sw tr al vl EXCEPT   10,20,5000,40"
        with self.assertRaisesRegex(Error, "E1003") as error:
            parse(text, ctx)
        self.assertEqual(text[slice(*error.exception.d.source_span)], "5000")
        self.assertEqual(parse("sw tr al vl except 1-4094", ctx).value, frozenset())
        op = parse("sw tr al vl except 10,20-21", ctx)
        self.assertEqual((op.action, op.value), ("replace", ALL - {10, 20, 21}))

    def test_cisco_default_all_repeated_in_both_syntaxes_only_reads_back(self):
        for syntax, lines, repeated in (
            ("cisco", ("en", "conf t", "int Gi0/1", "switchport mode trunk"),
             ("switchport trunk allowed vlan all", "switchport trunk allowed vlan add 4000")),
            ("huawei", ("system-view", "interface Gi0/1", "port link-type trunk"),
             ("port trunk allow-pass vlan 4000",)),
        ):
            s = Session(Simulator("cisco"), syntax)
            self.addCleanup(s.journal.close)
            for line in lines:
                s.run(line)
            before = s.device.snapshot()
            trace = list(s.device.trace)
            undo_count = len(s.undos)
            self.assertNotIn(4000, before.vlans)
            self.assertEqual(before.ports[s.ctx.target].allowed, ALL)
            for line in repeated:
                self.assertIn("无需变更", s.run(line))
                self.assertFalse(s.last.steps)
            self.assertEqual(s.device.snapshot(), before)
            self.assertEqual(s.device.trace, trace)
            self.assertEqual(len(s.undos), undo_count)

    def test_pruning_dormant_member_does_not_authorize_readding_it(self):
        s = Session(Simulator("cisco"))
        self.addCleanup(s.journal.close)
        for line in ("en", "conf t", "int Gi0/1", "sw mode trunk"):
            s.run(line)
        before = s.device.snapshot()
        s.run("switchport trunk allowed vlan 1-4093")
        self.assertTrue(s.pending)
        self.assertEqual(s.device.snapshot(), before)
        s.run(":apply " + s.code)
        changed = s.device.snapshot()
        self.assertNotIn(4094, changed.ports[s.ctx.target].allowed)
        for line in ("sw tr al vl all", "sw tr al vl add 4094"):
            with self.assertRaisesRegex(Error, "E3004"):
                s.run(line)
        self.assertEqual(s.device.snapshot(), changed)
        self.assertFalse(s.pending)
        s.run(":rollback")
        self.assertEqual(s.device.snapshot(), before)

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

    def test_none_is_case_insensitive_but_still_requires_confirmation(self):
        for vendor in ("cisco", "huawei"):
            s = self.lab(vendor)
            port = s.ctx.target
            before = s.device.snapshot()
            self.assertIn("none", s.complete("sw tr al vl NON"))
            s.run("SWITCHPORT TRUNK ALLOWED VLAN NONE")
            self.assertTrue(s.pending)
            self.assertEqual(s.device.snapshot(), before)
            s.run(":apply " + s.code)
            self.assertEqual(s.device.snapshot().ports[port].allowed, frozenset())
            count = len(s.device.trace)
            s.run("sw tr al vl NoNe")
            self.assertEqual(len(s.device.trace), count)
            self.assertFalse(s.pending)
            s.run(":rollback")
            self.assertEqual(s.device.snapshot(), before)

    def test_none_is_not_a_member_or_a_huawei_keyword(self):
        for vendor, command in (("cisco", "sw tr al vl add NONE"), ("cisco", "sw tr al vl remove none"),
                                ("cisco", "sw tr al vl NoNe 10"), ("huawei", "p t a v NONE")):
            with self.subTest(command=command), self.assertRaisesRegex(Error, "E1003"):
                parse(command, Context(vendor, "interface", "p1"))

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

    def assert_allowed_config(self, lines, vendor, expected):
        actual = ALL if vendor == "cisco" else frozenset({1})
        commands = [line.strip() for line in lines if "trunk allowed vlan " in line or
                    "trunk allow-pass vlan " in line]
        self.assertTrue(commands)
        for index, line in enumerate(commands):
            self.assertLessEqual(len(line), 240)
            op = parse(line, Context(vendor, "interface", "p1"))
            if vendor == "cisco" and index == 0:
                self.assertEqual(op.action, "replace")
                actual = op.value
            elif vendor == "huawei" and index == 0 and 1 not in expected:
                self.assertEqual((op.action, op.value), ("remove", frozenset({1})))
                actual = actual - op.value
            else:
                self.assertEqual(op.action, "add")
                actual = actual | op.value
        self.assertEqual(actual, expected)

    def test_config_batches_reconstruct_defaults_and_sparse_members(self):
        for vendor in ("cisco", "huawei"):
            for values in (frozenset(), frozenset({1}), ALL, self.current, frozenset(range(1, 4095, 2))):
                with self.subTest(vendor=vendor, count=len(values)):
                    self.assert_allowed_config(Driver(vendor).allowed_config(values), vendor, values)

    def test_running_raw_and_preview_config_reconstruct_distinct_sets(self):
        for vendor in ("cisco", "huawei"):
            s = self.lab(vendor, dry_run=True)
            self.replace(s, self.target)
            self.assert_allowed_config(s.run(":preview config").splitlines(), vendor, self.target)
            self.assert_allowed_config(s.run("do show running-config").splitlines(), vendor, self.current)
            self.assert_allowed_config(s.run(":raw").splitlines(), vendor, self.current)
            self.assertFalse(s.device.trace)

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
