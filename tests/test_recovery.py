import unittest

from juicenetcli.audit import Journal
from juicenetcli.errors import Error
from juicenetcli.session import Session
from juicenetcli.simulator import Simulator


class FailOn(Journal):
    def __init__(self, event):
        super().__init__(None)
        self.fail_event = event

    def record(self, session, vendor, mode, event, resource="", risk="", result="", correlation=""):
        if event == self.fail_event:
            raise Error("E7004")
        return super().record(session, vendor, mode, event, resource, risk, result, correlation)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.d = Simulator("huawei", trunk=True)
        self.s = Session(self.d, "cisco")
        self.before = self.d.snapshot()
        for line in ["en", "conf t", "int GE0/0/2", "sw tr al vl 10,40"]:
            self.s.run(line)
        self.approve = ":apply " + self.s.code

    def test_partial(self):
        self.d.fault = "partial"
        with self.assertRaisesRegex(Error, "E5002") as e:
            self.s.run(self.approve)
        d = e.exception.d
        self.assertEqual((d.configuration_state, d.rollback_state), ("restored", "verified"))
        self.assertEqual(len(d.executed_commands), 1)
        self.assertEqual(self.d.snapshot(), self.before)
        self.assertEqual(self.d.trace[-1], "undo port trunk allow-pass vlan 40")

    def test_rollback_failure(self):
        self.s.run(self.approve)
        self.s.run(":fault rollback")
        with self.assertRaisesRegex(Error, "E6002") as e:
            self.s.run(":rollback")
        self.assertEqual(e.exception.d.rollback_state, "failed")
        self.assertNotEqual(self.d.snapshot(), self.before)

    def test_disconnect(self):
        self.d.fault = "disconnect"
        with self.assertRaisesRegex(Error, "E2003") as e:
            self.s.run(self.approve)
        self.assertEqual(e.exception.d.configuration_state, "unknown")
        self.assertEqual(e.exception.d.rollback_state, "unconfirmed")
        self.assertEqual(len(self.d.trace), 1)
        self.assertTrue(self.s.closed)

    def test_inconsistent_readback(self):
        self.d.fault = "verify"
        with self.assertRaisesRegex(Error, "E6001"):
            self.s.run(self.approve)
        self.assertEqual(self.d.snapshot(), self.before)
        self.assertEqual(len(self.s.undos), 0)

    def test_stale_apply(self):
        self.d.state.hostname = "External"
        with self.assertRaisesRegex(Error, "E6003"):
            self.s.run(self.approve)
        self.assertFalse(self.d.trace)

    def test_stale_rollback(self):
        self.s.run(self.approve)
        self.d.state.hostname = "External"
        with self.assertRaisesRegex(Error, "E6003"):
            self.s.run(":rollback")
        self.assertEqual(self.d.state.hostname, "External")

    def test_recheck_permissions(self):
        self.d.profile.writable = False
        with self.assertRaisesRegex(Error, "E7001"):
            self.s.run(self.approve)
        self.assertFalse(self.d.trace)

    def test_idempotent(self):
        self.s.run(self.approve)
        count = len(self.d.trace)
        self.s.run("switchport trunk allowed vlan 10,40")
        self.assertEqual(len(self.d.trace), count)
        self.assertIsNone(self.s.pending)

    def test_deleted_name_recovered(self):
        s = Session(Simulator("cisco"), "huawei")
        for cmd in ("sys", "vlan 200", "name group200", "quit", "undo vlan 200"):
            s.run(cmd)
        s.run(":apply " + s.code)
        self.assertNotIn(200, s.device.state.vlans)
        s.run(":rollback")
        self.assertEqual(s.device.state.vlans[200], "group200")

    def test_batch_undo(self):
        s = Session(Simulator("cisco"), "huawei")
        s.run("sys")
        s.run("vlan batch 70 80 to 83")
        self.assertEqual(set(s.device.state.vlans), {1, 70, 80, 81, 82, 83})
        s.run(":rollback")
        self.assertEqual(set(s.device.state.vlans), {1})

    def test_audit(self):
        self.s.run(self.approve)
        self.s.run("description LabExample")
        audit = self.s.run(":audit")
        self.assertIn("verified", audit)
        self.assertNotIn("LabExample", audit)
        self.s.journal.close()
        with self.assertRaisesRegex(Error, "E7004"):
            self.s.run("description new")
        self.assertEqual(self.d.state.ports[self.s.ctx.target].description, "LabExample")

    def test_audit_failure_still_rolls_back(self):
        device = Simulator("huawei")
        session = Session(device, "cisco", journal=FailOn("verified"))
        session.run("en")
        session.run("conf t")
        with self.assertRaisesRegex(Error, "E7004") as raised:
            session.run("vlan 10")
        self.assertEqual(raised.exception.d.configuration_state, "changed")
        self.assertIn(10, device.state.vlans)
        session.run("exit")
        with self.assertRaisesRegex(Error, "E7001"):
            session.run("vlan 20")
        self.assertIn("回滚成功", session.run(":rollback"))
        self.assertNotIn(10, device.state.vlans)
        session.run("en")
        session.run("conf t")
        with self.assertRaisesRegex(Error, "E7001"):
            session.run("vlan 20")

    def test_virtual_mode_no_bypass(self):
        self.s.run(":discard")
        self.s.run("en")
        self.s.run("conf t")
        self.s.run("int GE0/0/4")
        with self.assertRaisesRegex(Error, "E7002"):
            self.s.run("shutdown")
        self.assertFalse(self.d.trace)
