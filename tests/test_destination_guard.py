import unittest
from unittest.mock import patch

from juicenetcli.errors import Error
from juicenetcli.model import Support
from juicenetcli.planner import plan_change
from juicenetcli.session import Session
from juicenetcli.simulator import Simulator


class DestinationGuardTests(unittest.TestCase):
    def lab(self, vendor="cisco", *, trunk=False):
        session = Session(Simulator(vendor, trunk=trunk), "cisco")
        self.addCleanup(session.journal.close)
        for cmd in ("en", "conf t"):
            session.run(cmd)
        return session

    def drift(self, s, update, when=1):
        start = s.device.start
        count = 0

        def enter(scope):
            nonlocal count
            start(scope)
            count += 1
            if count == when:
                update(s.device)

        return patch.object(s.device, "start", side_effect=enter)

    def test_wrong_interface_cannot_change_management_port(self):
        for vendor, prefix in (("cisco", "Gi0/"), ("huawei", "GE0/0/")):
            for undo in (False, True):
                with self.subTest(vendor=vendor, undo=undo):
                    s = self.lab(vendor)
                    s.run("interface " + prefix + "1")
                    management = s.profile.resolve(prefix + "4", s.device.state)
                    s.device.state.ports[management].description = "Keep"
                    if undo:
                        s.run("description Lab")
                    before, trace = s.device.snapshot(), list(s.device.trace)
                    with (self.drift(s, lambda d, port=management: setattr(d, "view", "interface " + port)),
                          self.assertRaisesRegex(Error, "E6003")):
                        s.run(":rollback" if undo else "description Lab")
                    self.assertEqual((s.device.snapshot(), s.device.trace), (before, trace))
                    self.assertTrue(s.recovery_failed)

    def test_second_batch_cannot_use_changed_profile(self):
        for change in (lambda d: d.profile.features.update(allowed=Support.UNKNOWN),
                       lambda d: setattr(d.profile, "writable", False),
                       lambda d: setattr(d.profile, "mechanism", "candidate"),
                       lambda d: d.profile.aliases.clear(),
                       lambda d: setattr(d, "simulation", False)):
            s = self.lab(trunk=True)
            s.run("int Gi0/2")
            s.run("switchport trunk allowed vlan 20,30,40")
            with (self.drift(s, change, 2), patch("juicenetcli.executor.plan_change", wraps=plan_change) as plan,
                  self.assertRaisesRegex(Error, "E6003") as error):
                s.run(":apply " + s.code)
            self.assertEqual(plan.call_count, 1)
            self.assertEqual(s.device.trace, ["switchport trunk allowed vlan add 40"])
            self.assertEqual(error.exception.d.configuration_state, "unknown")
            self.assertTrue(s.recovery_failed)

    def test_changed_scope_blocks_compensation_after_partial_failure(self):
        s = self.lab(trunk=True)
        s.run("int Gi0/2")
        s.run("switchport trunk allowed vlan 20,30,40")
        s.run(":fault partial")
        with (self.drift(s, lambda d: setattr(d, "view", "global"), 3),
              self.assertRaisesRegex(Error, "E5002") as failure):
            s.run(":apply " + s.code)
        self.assertEqual(failure.exception.d.rollback_state, "unconfirmed")
        self.assertEqual(len(s.device.trace), 2)
        self.assertTrue(s.recovery_failed)

    def test_named_vlan_requires_recovery_capability_before_first_command(self):
        for undo in (False, True):
            s = self.lab()
            for cmd in ("vlan 22", "name Indigo", "exit", "no vlan 22"):
                s.run(cmd)
            if undo:
                s.run(":apply " + s.code)
            before, trace = s.device.snapshot(), list(s.device.trace)
            with (self.drift(s, lambda d: d.profile.features.update(vlan_name=Support.UNKNOWN)),
                  self.assertRaisesRegex(Error, "E6003")):
                s.run(":rollback" if undo else ":apply " + s.code)
            self.assertEqual((s.device.snapshot(), s.device.trace), (before, trace))
            self.assertTrue(s.blocked)
