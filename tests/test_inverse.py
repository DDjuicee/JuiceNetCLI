import unittest
from unittest.mock import patch

from juicenetcli.errors import Error
from juicenetcli.model import Support
from juicenetcli.session import Session
from juicenetcli.simulator import Simulator


class InverseTests(unittest.TestCase):
    def lab(self, vendor="huawei"):
        s = Session(Simulator(vendor), "cisco")
        self.addCleanup(s.journal.close)
        for cmd in ("en", "conf t", "vlan 22", "name Blue", "exit", "vlan 33", "name Green", "exit"):
            s.run(cmd)
        return s

    def intervene(self, s, action):
        execute = s.device.execute

        def change(cmd, *, compensating=False):
            execute(cmd, compensating=compensating)
            if compensating and cmd == "vlan 22":
                action(s.device)

        return patch.object(s.device, "execute", side_effect=change)

    def test_concurrent_name_survives_explicit_undo(self):
        for vendor in ("cisco", "huawei"):
            s = self.lab(vendor)
            s.run("no vlan 22")
            s.run(":apply " + s.code)
            self.assertIn("name Blue", s.run(":rollback preview"))
            with (
                self.intervene(s, lambda d: d.state.vlans.update({22: "Other"})),
                self.assertRaisesRegex(Error, "E6003") as caught,
            ):
                s.run(":rollback")
            self.assertEqual(s.device.state.vlans[22], "Other")
            self.assertEqual(s.device.trace[-1], "vlan 22")
            self.assertTrue(s.recovery_failed)
            d = caught.exception.d
            self.assertEqual((d.configuration_state, d.rollback_state), ("unknown", "unconfirmed"))
            for cmd in (":rollback", ":rollback preview", "vlan 44"):
                with self.assertRaisesRegex(Error, "E7001"):
                    s.run(cmd)

    def test_wrong_scope_cannot_rename_another_vlan(self):
        s = self.lab()
        s.run("no vlan 22")
        s.run(":apply " + s.code)
        with self.intervene(s, lambda d: setattr(d, "view", "vlan 33")), self.assertRaisesRegex(Error, "E6003"):
            s.run(":rollback")
        self.assertEqual(s.device.state.vlans[33], "Green")
        self.assertEqual(s.device.trace[-1], "vlan 22")

    def test_concurrent_edit_during_automatic_compensation(self):
        s = self.lab()
        s.run(":fault fail:2")
        s.run("no vlan 22,33")
        with (
            self.intervene(s, lambda d: d.state.vlans.update({22: "Other"})),
            self.assertRaisesRegex(Error, "E5002") as caught,
        ):
            s.run(":apply " + s.code)
        self.assertEqual(s.device.state.vlans[22], "Other")
        self.assertEqual(s.device.state.vlans[33], "Green")
        self.assertEqual(caught.exception.d.rollback_state, "unconfirmed")
        self.assertTrue(s.blocked)
        self.assertIn("E5002 unknown/unconfirmed", s.run(":audit"))

    def test_restore_capability_required_before_delete_and_before_undo(self):
        s = self.lab()
        profile = s.device.profile
        profile.features["vlan_name"] = Support.UNKNOWN
        with self.assertRaisesRegex(Error, "E3003"):
            s.run("no vlan 22")
        self.assertIsNone(s.pending)
        profile.features["vlan_name"] = Support.YES
        s.run("no vlan 22")
        s.run(":apply " + s.code)
        trace = s.device.trace.copy()
        profile.features["vlan_name"] = Support.NO
        with self.assertRaisesRegex(Error, "E3002"):
            s.run(":rollback")
        self.assertEqual(s.device.trace, trace)

    def test_revocation_between_commands_stops_recovery(self):
        s = self.lab()
        s.run("no vlan 22")
        s.run(":apply " + s.code)
        with (
            self.intervene(s, lambda d: d.profile.features.update(vlan_name=Support.UNKNOWN)),
            self.assertRaisesRegex(Error, "E6003"),
        ):
            s.run(":rollback")
        self.assertEqual(s.device.trace[-1], "vlan 22")
        self.assertTrue(s.recovery_failed)

    def test_rebuild_several_named_vlans_in_reverse_order(self):
        s = self.lab("cisco")
        original = s.device.snapshot()
        s.run("no vlan 22,33")
        s.run(":apply " + s.code)
        s.run(":rollback")
        self.assertEqual(s.device.trace[-4:], ["vlan 33", "name Green", "vlan 22", "name Blue"])
        self.assertEqual(s.device.snapshot(), original)
