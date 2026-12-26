import unittest

from juicenetcli.errors import Error
from juicenetcli.model import Context, Support
from juicenetcli.parser import parse
from juicenetcli.planner import plan_change, diff
from juicenetcli.simulator import Simulator


class PlanningTests(unittest.TestCase):
    def setUp(self):
        self.device = Simulator("huawei", trunk=True)
        self.port = "GigabitEthernet0/0/2"
        self.ctx = Context("cisco", "interface", self.port)

    def plan(self, line, ctx=None):
        return plan_change(self.device.profile, self.device.snapshot(), parse(line, ctx or self.ctx))

    def test_replace(self):
        plan = self.plan("switchport trunk allowed vlan 10,40")
        self.assertEqual([s.command for s in plan.steps], [
            "port trunk allow-pass vlan 40", "undo port trunk allow-pass vlan 20 30"])
        self.assertEqual(plan.steps[0].expected.ports[self.port].allowed, {10, 20, 30, 40})
        self.assertEqual(plan.level, "L3")
        self.assertEqual(plan.risk, "high")
        self.assertIn("10,40", diff(plan))
        self.assertEqual(self.device.state.ports[self.port].allowed, {10, 20, 30})

    def test_add(self):
        plan = self.plan("switchport trunk allowed vlan add 40")
        self.assertEqual(plan.after.ports[self.port].allowed, {10, 20, 30, 40})
        self.assertFalse(self.plan("switchport trunk allowed vlan add 20").steps)

    def test_levels(self):
        self.assertEqual(self.plan("shutdown").level, "L1")
        self.assertEqual(self.plan("shutdown").risk, "high")
        self.assertEqual(self.plan("vlan 50,51", Context("cisco", "global")).level, "L2")
        for cmd, level in [("standby 1 ip 192.0.2.2", "L4"), ("ip address 10.0.0.2 255.0.0.0", "L5")]:
            with self.assertRaises(Error) as e:
                self.plan(cmd)
            self.assertEqual(e.exception.d.compatibility_level, level)
        self.assertFalse(self.device.trace)

    def test_dependencies(self):
        for cmd in ["sw acc vlan 10", "sw tr al vl 500", "sw tr n v 40"]:
            with self.assertRaisesRegex(Error, "E3004"):
                self.plan(cmd)
        with self.assertRaisesRegex(Error, "E3004"):
            self.plan("no vlan 10", Context("cisco", "global"))

    def test_unknown(self):
        for support in [Support.UNKNOWN, Support.MAYBE]:
            self.device.profile.features["enabled"] = support
            with self.assertRaisesRegex(Error, "E3003"):
                self.plan("shutdown")
        self.device.profile.mechanism = "commit"
        with self.assertRaisesRegex(Error, "E3003"):
            self.plan("description test")

    def test_inventory_only(self):
        self.assertIsNone(self.device.profile.resolve("Gi0/2", self.device.state))
        self.assertEqual(self.device.profile.resolve("GE0/0/2", self.device.state), self.port)
