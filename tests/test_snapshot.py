import unittest
from copy import deepcopy

from juicenetcli.model import ALL
from juicenetcli.session import Session
from juicenetcli.simulator import Simulator


class SnapshotTests(unittest.TestCase):
    def test_full_membership_is_shared_but_mutable_records_are_not(self):
        device = Simulator("cisco")
        key = "GigabitEthernet0/1"
        left, right = device.snapshot(), device.snapshot()
        self.assertEqual(left, deepcopy(device.state))
        self.assertIs(left.ports[key].allowed, ALL)
        self.assertIs(left.ports[key].allowed, right.ports[key].allowed)
        self.assertIsNot(left.ports[key], right.ports[key])
        left.ports[key].description = "Changed"
        left.ports[key].allowed -= {10}
        left.ports.pop("GigabitEthernet0/2")
        left.vlans[10] = "Blue"
        left.routes.add(("203.0.113.0/24", "198.51.100.2"))
        self.assertEqual(right, device.state)
        self.assertIn(10, right.ports[key].allowed)
        self.assertNotEqual(left, right)

    def test_mutable_fixture_cannot_alias_a_snapshot(self):
        device = Simulator("huawei", trunk=True)
        key = "GigabitEthernet0/0/2"
        fixture = {10, 20}
        device.state.ports[key].allowed = fixture
        snapshot = device.snapshot()
        fixture.add(30)
        self.assertIsInstance(snapshot.ports[key].allowed, frozenset)
        self.assertEqual(snapshot.ports[key].allowed, {10, 20})

    def test_change_plan_and_restored_session_are_independent(self):
        s = Session(Simulator("cisco", trunk=True))
        self.addCleanup(s.journal.close)
        original = deepcopy(s.device.state)
        for line in (":checkpoint", "en", "conf t", "int Gi0/2", "sw tr al vl 10,40"):
            s.run(line)
        plan = s.pending
        port = s.ctx.target
        s.run(":apply " + s.code)
        self.assertEqual(plan.before.ports[port].allowed, {10, 20, 30})
        self.assertEqual(plan.steps[0].expected.ports[port].allowed, {10, 20, 30, 40})
        self.assertEqual(plan.after.ports[port].allowed, {10, 40})
        s.run("description Next")
        self.assertFalse(plan.after.ports[port].description)
        s.run(":restore preview")
        s.run(":restore " + s.point.ticket)
        self.assertEqual(s.device.state, original)
        self.assertEqual(plan.after.ports[port].allowed, {10, 40})

    def test_dry_run_cannot_change_the_original_or_earlier_snapshot(self):
        s = Session(Simulator("huawei"), "cisco", dry_run=True)
        self.addCleanup(s.journal.close)
        before = deepcopy(s.device.state)
        for line in ("en", "conf t", "vlan 11", "name Blue", "exit", "int GE0/0/1"):
            s.run(line)
        previous = s.preview
        s.run("sw acc vlan 11")
        self.assertEqual(previous.ports[s.ctx.target].access_vlan, 1)
        self.assertEqual(s.preview.ports[s.ctx.target].access_vlan, 11)
        s.run(":discard")
        self.assertEqual(s.device.state, before)
        self.assertFalse(s.device.trace)
