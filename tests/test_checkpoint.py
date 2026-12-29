import re
import unittest
from unittest.mock import patch

from juicenetcli.errors import Error
from juicenetcli.model import Support
from juicenetcli.session import Session
from juicenetcli.simulator import Simulator
from juicenetcli.terminal import Workspace


class CheckpointTests(unittest.TestCase):
    def lab(self, vendor="huawei", syntax="cisco", writable=True, **kwargs):
        s = Session(Simulator(vendor, writable=writable), syntax, **kwargs)
        self.addCleanup(s.journal.close)
        for line in (("en", "conf t") if syntax == "cisco" else ("system-view",)):
            s.run(line)
        return s

    def confirm(self, s):
        preview = s.run(":restore preview")
        return re.search(r":restore [0-9a-f]{6}$", preview).group()

    def test_reverse_order_and_existing_undo_in_both_directions(self):
        for vendor, syntax in (("huawei", "cisco"), ("cisco", "huawei")):
            s = self.lab(vendor, syntax)
            ios = syntax == "cisco"
            original = s.device.snapshot()
            s.run("hostname Earlier" if ios else "sysname Earlier")
            baseline = s.device.snapshot()
            s.run(":checkpoint")
            for line in ("vlan 25", "name Blue", "exit" if ios else "quit",
                         "int GE0/0/1" if ios else "int Gi0/1",
                         "switchport access vlan 25" if ios else "port default vlan 25"):
                s.run(line)
            changed, trace = s.device.snapshot(), list(s.device.trace)
            self.assertIn("3/32", s.run(":checkpoint status"))
            preview = s.run(":restore")
            self.assertIn("1/3 · GigabitEthernet", preview)
            self.assertIn("2/3 · VLAN 25", preview)
            self.assertEqual((s.device.snapshot(), s.device.trace), (changed, trace))
            self.assertIn("3/3", s.run(self.confirm(s)))
            self.assertEqual(s.device.snapshot(), baseline)
            self.assertEqual(len(s.undos), 1)
            self.assertEqual(s.ctx.view, "user")
            s.run(":verify")
            self.assertIn("0/32", s.run(":checkpoint status"))
            with self.assertRaisesRegex(Error, "E6004"):
                s.run(":restore preview")
            s.run(":rollback")
            self.assertEqual(s.device.snapshot(), original)
            self.assertIn("过期", s.run(":checkpoint status"))

    def test_reusable_marker_no_ops_and_explicit_clear(self):
        s = self.lab(lang="en")
        original = s.device.snapshot()
        s.run(":checkpoint")
        for name in ("First", "Second"):
            if s.ctx.view == "user":
                s.run("en")
                s.run("conf t")
            s.run("hostname " + name)
            s.run("hostname " + name)
            self.assertIn("1/32", s.run(":checkpoint status"))
            with self.assertRaisesRegex(Error, "E3004"):
                s.run(":checkpoint")
            self.assertIn("verified", s.run(self.confirm(s)))
            self.assertEqual(s.device.snapshot(), original)
        s.run(":checkpoint clear")
        self.assertIn("No checkpoint", s.run(":checkpoint status"))

    def test_net_zero_still_shows_intermediate_changes(self):
        s = self.lab(lang="en")
        s.run(":checkpoint")
        s.run("hostname Staging")
        s.run("hostname Huawei")
        result = s.run(":restore")
        self.assertIn("No net change", result)
        self.assertIn("1/2 · hostname   Huawei → Staging", result)
        self.assertIn("2/2 · hostname   Staging → Huawei", result)

    def test_one_shot_confirmation_is_tied_to_the_current_session(self):
        s = self.lab()
        s.run(":checkpoint")
        s.run("vlan 20")
        trace = list(s.device.trace)
        w = Workspace(s)
        code = self.confirm(s)
        w.send(":new cisco")
        with self.assertRaisesRegex(Error, "E7003"):
            w.send(code)
        w.send(":use 1")
        with self.assertRaisesRegex(Error, "E7003"):
            w.send(code)
        code = self.confirm(s)
        with self.assertRaisesRegex(Error, "E7003"):
            s.run(":apply " + code.split()[-1])
        with self.assertRaisesRegex(Error, "E7003"):
            s.run(code)
        code = self.confirm(s)
        with self.assertRaisesRegex(Error, "E7003"):
            s.run(":restore invalid")
        with self.assertRaisesRegex(Error, "E7003"):
            s.run(code)
        self.assertEqual(trace, s.device.trace)
        code = self.confirm(s)
        s.run(code)
        with self.assertRaisesRegex(Error, "E7003"):
            s.run(code)

    def test_changed_state_or_lost_capability_blocks_entire_restore(self):
        for stale in (True, False):
            s = self.lab()
            s.run(":checkpoint")
            s.run("hostname Lab")
            s.run("vlan 20")
            code = self.confirm(s)
            trace = list(s.device.trace)
            if stale:
                s.device.state.hostname = "Concurrent"
            else:
                s.profile.features["hostname"] = Support.UNKNOWN
            state = s.device.snapshot()
            with self.assertRaisesRegex(Error, "E6003" if stale else "E3003"):
                s.run(code)
            self.assertEqual((s.device.trace, s.device.snapshot()), (trace, state))
            self.assertEqual(s.point.depth, 2)

    def test_gap_between_records_refuses_preview(self):
        s = self.lab()
        s.run(":checkpoint")
        s.run("hostname Lab")
        s.device.state.vlans[90] = "External"
        s.run("vlan 45")
        trace = list(s.device.trace)
        with self.assertRaisesRegex(Error, "E6003"):
            s.run(":restore")
        self.assertEqual(trace, s.device.trace)
        self.assertFalse(s.point.ticket)

    def test_full_window_returns_to_mark_without_losing_the_target(self):
        s = self.lab()
        s.run("hostname Before")
        baseline = s.device.snapshot()
        s.run(":checkpoint")
        for i in range(32):
            s.run(f"hostname Device{i}")
        self.assertIn("32/32", s.run(self.confirm(s)))
        self.assertEqual(s.device.snapshot(), baseline)
        self.assertFalse(s.undos)
        self.assertIn("0/32", s.run(":checkpoint status"))

    def test_window_expires_on_33rd_unreverted_change(self):
        s = self.lab()
        s.run("hostname Before")
        s.run(":checkpoint")
        for i in range(32):
            s.run(f"hostname Device{i}")
        self.assertIn("32/32", s.run(":checkpoint status"))
        self.assertIn("32/32", s.run(":restore"))
        s.run("hostname Another")
        self.assertIn("过期", s.run(":checkpoint status"))
        with self.assertRaisesRegex(Error, "E6004"):
            s.run(":restore")
        s.run(":checkpoint")
        self.assertIn("0/32", s.run(":checkpoint status"))

    def test_pending_read_only_and_preview_guards(self):
        for s in (self.lab(writable=False), self.lab(dry_run=True)):
            self.assertFalse(s.complete(":check"))
            for cmd in (":checkpoint", ":restore"):
                with self.assertRaisesRegex(Error, "E7001"):
                    s.run(cmd)
        s = self.lab(manual=True)
        s.run(":checkpoint")
        s.run("vlan 30")
        with self.assertRaisesRegex(Error, "E7003"):
            s.run(":restore")
        self.assertIn("0/32", s.run(":checkpoint status"))
        s.run(":apply " + s.code)
        self.assertIn("1/32", s.run(":checkpoint status"))
        s.run(self.confirm(s))
        self.assertNotIn(30, s.device.state.vlans)

    def test_second_undo_failure_stops_and_reports_partial_progress(self):
        s = self.lab()
        for cmd in (":checkpoint", "hostname Lab", "vlan 90", "name Blue"):
            s.run(cmd)
        execute = s.device.execute

        def interrupt(cmd, *, compensating=False):
            execute(cmd, compensating=compensating)
            s.device.fault = "rollback"

        code = self.confirm(s)
        with patch.object(s.device, "execute", side_effect=interrupt), self.assertRaises(Error) as failure:
            s.run(code)
        self.assertEqual(failure.exception.d.error_code, "E6002")
        self.assertIn("1/3", failure.exception.d.render())
        self.assertEqual(failure.exception.d.configuration_state, "partial")
        self.assertEqual(s.point.depth, 2)
        self.assertTrue(s.recovery_failed)
        self.assertEqual(s.device.state.hostname, "Lab")
        self.assertEqual(s.device.state.vlans[90], "")
        for command in (":plan", ":diff"):
            self.assertIn("ROLLBACK FAILED · E6002", s.run(command))
        with self.assertRaisesRegex(Error, "E7001"):
            s.run(":restore")

    def test_interrupted_restore_does_not_repeat_or_continue(self):
        s = self.lab()
        for cmd in (":checkpoint", "hostname Lab", "vlan 90"):
            s.run(cmd)
        execute = s.device.execute

        def interrupt(cmd, *, compensating=False):
            execute(cmd, compensating=compensating)
            raise KeyboardInterrupt

        code = self.confirm(s)
        with patch.object(s.device, "execute", side_effect=interrupt), self.assertRaises(Error) as failure:
            s.run(code)
        self.assertEqual(failure.exception.d.configuration_state, "unknown")
        self.assertTrue(s.recovery_failed)
        self.assertNotIn(90, s.device.state.vlans)
        self.assertEqual(s.device.state.hostname, "Lab")
        with self.assertRaisesRegex(Error, "E7001"):
            s.run(code)

    def test_audit_outage_preserves_single_step_recovery(self):
        s = self.lab()
        original = s.device.snapshot()
        for cmd in (":checkpoint", "hostname Lab", "vlan 90"):
            s.run(cmd)
        code = self.confirm(s)
        record = s.journal.record

        def fail(*args):
            if args[3] == "restored":
                raise Error("E7004")
            return record(*args)

        with patch.object(s.journal, "record", side_effect=fail), self.assertRaisesRegex(Error, "E7004") as err:
            s.run(code)
        self.assertIn("1/2", err.exception.d.render())
        self.assertEqual(s.point.depth, 1)
        self.assertTrue(s.audit_failed)
        self.assertFalse(s.recovery_failed)
        s.run(":rollback")
        self.assertEqual(s.device.snapshot(), original)
        self.assertEqual(s.point.depth, 0)
