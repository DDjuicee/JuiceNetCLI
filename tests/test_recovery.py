import unittest
from unittest.mock import patch

from juicenetcli.audit import Journal
from juicenetcli.errors import Error
from juicenetcli.model import Support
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

    def test_unreachable_fault_is_rejected_before_writes_and_cannot_leak(self):
        for fault in ("fail:2", "partial"):
            session = Session(Simulator("cisco"), "huawei")
            self.addCleanup(session.journal.close)
            for cmd in ("sys", ":checkpoint", "vlan batch 10", ":fault " + fault):
                session.run(cmd)
            self.assertIn("当前故障 " + fault, session.run(":fault"))
            session.run("display vlan")
            session.run("vlan batch 10")
            self.assertEqual(session.device.fault, fault)
            before = session.device.snapshot()
            with self.assertRaisesRegex(Error, "E1003") as caught:
                session.run("vlan batch 10 20")
            self.assertIn("plan steps 1", caught.exception.d.root_cause)
            self.assertEqual(session.device.trace, ["vlan 10"])
            self.assertEqual(session.device.snapshot(), before)
            self.assertEqual(session.point.depth, 1)
            self.assertFalse(session.device.fault)
            session.run("vlan batch 30 40")
            session.run(":verify")
            self.assertEqual(set(session.device.snapshot().vlans), {1, 10, 30, 40})

    def test_pending_delete_uses_effective_step_count_and_clear_cancels_fault(self):
        s = Session(Simulator("huawei"), "cisco")
        self.addCleanup(s.journal.close)
        for cmd in ("en", "conf t", "vlan 20,30", "no vlan 20,40", ":fault fail:2"):
            s.run(cmd)
        with self.assertRaisesRegex(Error, "E1003"):
            s.run(":apply " + s.code)
        self.assertEqual(set(s.device.snapshot().vlans), {1, 20, 30})
        self.assertFalse(s.device.fault or s.pending)
        s.run(":fault fail:1")
        s.run(":fault clear")
        self.assertIn("∅", s.run(":fault"))
        s.run("no vlan 20,30")
        s.run(":apply " + s.code)
        self.assertEqual(set(s.device.snapshot().vlans), {1})

    def test_numbered_fault_expires_even_if_an_earlier_command_failed(self):
        s = self.s
        s.run(":fault fail:2")
        with patch.object(self.d, "execute", side_effect=Error("E5002")), self.assertRaises(Error):
            s.run(self.approve)
        self.assertFalse(self.d.fault)
        s.run("sw tr al vl 10,40")
        s.run(":apply " + s.code)
        s.run(":verify")

    def test_confirmed_failure_points_to_original_command_not_the_consumed_code(self):
        source = "sw tr al vl 10,40"
        self.s.run(":fault fail:2")
        with self.assertRaisesRegex(Error, "E5002") as caught:
            self.s.run(self.approve)
        diagnostic = caught.exception.d
        self.assertEqual(diagnostic.original_command, source)
        self.assertEqual(source[slice(*diagnostic.source_span)], "10,40")
        self.assertIn("allowed", diagnostic.ir)
        self.assertIn("失败步骤 2/2 · 此前已验证 1 步", diagnostic.render())
        self.assertIn("Failed step 2/2 · 1 previously verified", diagnostic.render("en"))
        self.assertIn("undo port trunk allow-pass vlan 20 30", diagnostic.render())
        self.assertNotIn(self.approve, diagnostic.render("en", "debug"))
        self.assertFalse(self.s.code)

    def test_rejected_confirmation_does_not_claim_that_the_plan_ran(self):
        with self.assertRaisesRegex(Error, "E7003") as caught:
            self.s.run(":apply invalid")
        self.assertFalse(caught.exception.d.failed_command)
        self.assertFalse(self.d.trace)
        self.assertTrue(self.s.pending)
        self.s.run(self.approve)
        self.s.run(":verify")

    def test_automatic_failure_counts_from_one(self):
        s = Session(Simulator("cisco"), "huawei")
        self.addCleanup(s.journal.close)
        s.run("sys")
        s.run(":fault fail:1")
        with self.assertRaisesRegex(Error, "E5002") as caught:
            s.run("vlan batch 200 201")
        self.assertIn("Failed step 1/2 · 0 previously verified", caught.exception.d.render("en"))
        self.assertEqual(caught.exception.d.original_command, "vlan batch 200 201")

    def test_partial(self):
        self.d.fault = "partial"
        with self.assertRaisesRegex(Error, "E5002") as e:
            self.s.run(self.approve)
        d = e.exception.d
        self.assertEqual((d.configuration_state, d.rollback_state), ("restored", "verified"))
        self.assertEqual(len(d.executed_commands), 1)
        self.assertEqual(self.d.snapshot(), self.before)
        self.assertEqual(self.d.trace[-1], "undo port trunk allow-pass vlan 40")
        audit = self.s.run(":audit")
        self.assertIn("E5002 restored/verified", audit)
        self.assertIn(d.correlation_id, audit)
        self.assertNotIn("allow-pass", audit)

    def test_rollback_failure(self):
        self.s.run(self.approve)
        self.s.run(":fault rollback")
        with self.assertRaisesRegex(Error, "E6002") as e:
            self.s.run(":rollback")
        self.assertEqual(e.exception.d.rollback_state, "failed")
        self.assertIn("E6002 changed/failed", self.s.run(":audit"))
        self.assertNotEqual(self.d.snapshot(), self.before)
        trace = self.d.trace.copy()
        # The injected fault is one-shot. An unsafe retry would now appear to succeed.
        with self.assertRaisesRegex(Error, "E7001"):
            self.s.run(":rollback")
        self.assertEqual(self.d.trace, trace)

    def test_preview_is_ordered_and_does_not_consume_undo(self):
        self.s.run(self.approve)
        after, trace = self.d.snapshot(), self.d.trace.copy()
        preview = self.s.run(":rollback preview")
        self.assertLess(preview.index("port trunk allow-pass vlan 20 30"),
                        preview.index("undo port trunk allow-pass vlan 40"))
        self.assertIn("10,40", preview)
        self.assertEqual(self.d.snapshot(), after)
        self.assertEqual(self.d.trace, trace)
        self.s.run(":rollback")
        self.assertEqual(self.d.snapshot(), self.before)

    def test_rollback_rechecks_capability(self):
        self.s.run(self.approve)
        self.d.profile.features["allowed"] = Support.UNKNOWN
        trace = self.d.trace.copy()
        for command in (":rollback preview", ":rollback"):
            with self.assertRaisesRegex(Error, "E3003"):
                self.s.run(command)
        self.assertEqual(self.d.trace, trace)

    def test_failed_undo_reports_the_inverse_goal_not_a_failed_forward_change(self):
        s = Session(Simulator("cisco"))
        self.addCleanup(s.journal.close)
        for line in ("en", "conf t", "hostname Campus", ":verify"):
            s.run(line)
        before = s.device.snapshot()
        s.run(":fault rollback")
        with self.assertRaisesRegex(Error, "E6002"):
            s.run(":rollback")
        writes = list(s.device.trace)
        for line in (":plan", ":diff"):
            output = s.run(line)
            self.assertIn("ROLLBACK FAILED · E6002", output)
            self.assertIn("Campus → Switch", output)
            self.assertNotIn("Switch → Campus", output)
        self.assertEqual(s.device.snapshot(), before)
        self.assertEqual(s.device.trace, writes)
        self.assertTrue(s.blocked)
        with self.assertRaisesRegex(Error, "E6004"):
            s.run(":verify")
        with self.assertRaisesRegex(Error, "E7001"):
            s.run(":rollback")

    def test_interrupted_rollback_blocks_further_changes(self):
        self.s.run(self.approve)
        with (
            patch.object(self.d, "execute", side_effect=KeyboardInterrupt),
            self.assertRaisesRegex(Error, "E6002") as raised,
        ):
            self.s.run(":rollback")
        d = raised.exception.d
        self.assertEqual((d.configuration_state, d.rollback_state), ("unknown", "unconfirmed"))
        self.assertIsNone(self.s.expected)
        for command in (":rollback", "description blocked"):
            with self.assertRaisesRegex(Error, "E7001"):
                self.s.run(command)

    def test_rollback_refuses_revoked_access_even_after_preview(self):
        self.s.run(self.approve)
        self.s.run(":rollback preview")
        self.d.profile.writable = False
        with self.assertRaisesRegex(Error, "E7001"):
            self.s.run(":rollback")
        self.assertEqual(self.d.snapshot(), self.s.undos[-1].after)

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

    def test_pending_displays_and_hints_recheck_the_shared_simulator(self):
        writer = Session(self.d, "cisco")
        self.addCleanup(writer.journal.close)
        self.assertIn(self.approve, self.s.run(":plan"))
        self.assertEqual(self.s.complete(":apply "), [self.approve])
        for line in ("en", "conf t", "hostname External"):
            writer.run(line)
        before, trace = self.d.snapshot(), self.d.trace.copy()
        plan = self.s.pending
        for cmd in (":plan", ":diff", "shutdown"):
            with self.assertRaisesRegex(Error, "E6003") as stale:
                self.s.run(cmd)
            self.assertIn(":discard", stale.exception.d.suggestions)
            self.assertNotIn(self.approve, stale.exception.d.render())
        self.assertEqual(self.s.complete(":apply "), [])
        self.assertNotIn(self.approve, self.s.complete(":"))
        self.assertIs(self.s.pending, plan)
        self.s.run(":discard")
        self.assertIsNone(self.s.pending)
        self.assertEqual((self.d.snapshot(), self.d.trace), (before, trace))
        for line in ("en", "conf t", "int GE0/0/2", "sw tr al vl 10,40"):
            self.s.run(line)
        self.s.run(":apply " + self.s.code)
        self.s.run(":rollback")
        self.assertEqual(self.d.snapshot(), before)

    def test_pending_displays_refuse_lost_capability_or_permission(self):
        for problem, code in (("capability", "E3003"), ("permission", "E7001"), ("audit", "E7001")):
            with self.subTest(problem=problem):
                self.d.profile.features["allowed"] = Support.UNKNOWN if problem == "capability" else Support.YES
                self.d.profile.writable = problem != "permission"
                self.s.audit_failed = problem == "audit"
                for cmd in (":plan", ":diff"):
                    with self.assertRaisesRegex(Error, code):
                        self.s.run(cmd)
                self.assertFalse(self.s.complete(":apply "))
                self.assertIsNotNone(self.s.pending)
                self.assertEqual(self.d.snapshot(), self.before)
                self.assertFalse(self.d.trace)

    def test_stale_apply(self):
        self.d.state.hostname = "External"
        with self.assertRaisesRegex(Error, "E6003"):
            self.s.run(self.approve)
        self.assertFalse(self.d.trace)

    def test_external_change_matching_unsent_step_is_never_undone(self):
        # An independent actor creates precisely the VLAN planned for the next step.
        def check(hook, external_vid):
            device = Simulator("huawei")
            session = Session(device)
            session.run("system-view")
            original = getattr(device, hook)

            def interleave(*args):
                result = original(*args)
                if external_vid == 10 or device.count == 1:
                    device.state.vlans[external_vid] = ""
                return result

            with (
                patch.object(device, hook, side_effect=interleave),
                self.assertRaisesRegex(Error, "E6003") as e,
            ):
                session.run("vlan batch 10 20")
            self.assertIn(external_vid, device.state.vlans)
            self.assertEqual(device.trace, [] if external_vid == 10 else ["vlan 10"])
            self.assertEqual(e.exception.d.configuration_state, "unknown")
            self.assertEqual(e.exception.d.rollback_state, "unconfirmed")
            self.assertTrue(session.blocked)
            self.assertFalse(session.undos)

        check("batch", 10)
        check("start", 20)

    def test_matching_external_change_during_a_rejected_command_is_never_undone(self):
        for rejected in (10, 20):
            device = Simulator("huawei")
            session = Session(device)
            self.addCleanup(session.journal.close)
            session.run("system-view")
            execute = device.execute

            def race(cmd, *, compensating=False, selected=rejected, lab=device, send=execute):
                if not compensating and cmd == f"vlan {selected}":
                    lab.state.vlans[selected] = ""
                    raise Error("E5002", "rejected")
                send(cmd, compensating=compensating)

            with patch.object(device, "execute", race), self.assertRaisesRegex(Error, "E5002") as caught:
                session.run("vlan batch 10 20")
            self.assertEqual(device.trace, [] if rejected == 10 else ["vlan 10"])
            self.assertIn(rejected, device.state.vlans)
            self.assertEqual(caught.exception.d.configuration_state, "unknown")
            self.assertEqual(caught.exception.d.rollback_state, "unconfirmed")
            self.assertTrue(session.recovery_failed)
            self.assertFalse(session.undos)

    def test_interruption_before_acknowledgement_does_not_imply_ownership(self):
        device = Simulator("cisco")
        session = Session(device)
        self.addCleanup(session.journal.close)
        session.run("en")
        session.run("conf t")
        execute = device.execute

        def interrupted(cmd, *, compensating=False):
            execute(cmd, compensating=compensating)
            if not compensating:
                raise KeyboardInterrupt

        with patch.object(device, "execute", interrupted), self.assertRaisesRegex(Error, "E5002") as caught:
            session.run("vlan 81")
        self.assertIn(81, device.state.vlans)
        self.assertEqual(device.trace, ["vlan 81"])
        self.assertEqual(caught.exception.d.rollback_state, "unconfirmed")
        self.assertTrue(session.blocked)

    def test_acknowledged_change_can_be_verified_and_undone_after_finish_failure(self):
        device = Simulator("huawei")
        session = Session(device)
        self.addCleanup(session.journal.close)
        session.run("system-view")
        before = device.snapshot()
        finish = device.finish

        def fail_once():
            finish()
            if len(device.trace) == 1:
                raise Error("E5002")

        with patch.object(device, "finish", fail_once), self.assertRaisesRegex(Error, "E5002") as caught:
            session.run("vlan 81")
        self.assertEqual(device.snapshot(), before)
        self.assertEqual(device.trace, ["vlan 81", "undo vlan 81"])
        self.assertEqual(caught.exception.d.rollback_state, "verified")
        self.assertFalse(session.blocked)

    def test_external_change_entering_rollback_scope_stops_undo(self):
        self.s.run(self.approve)
        original = self.d.start
        trace = self.d.trace.copy()

        def interleave(scope):
            original(scope)
            self.d.state.hostname = "External"

        with (
            patch.object(self.d, "start", side_effect=interleave),
            self.assertRaisesRegex(Error, "E6003") as e,
        ):
            self.s.run(":rollback")
        self.assertEqual(e.exception.d.configuration_state, "unknown")
        self.assertTrue(self.s.blocked)
        self.assertEqual(self.d.trace, trace)
        self.assertEqual(self.d.state.hostname, "External")

    def test_parse_failure_does_not_reuse_a_previous_verification(self):
        for bad in ("vlan 5000", "vlna 12", "hostname " + "X" * 1024, "description token=private"):
            s = Session(Simulator("cisco"))
            self.addCleanup(s.journal.close)
            original = s.device.snapshot()
            for cmd in ("en", "conf t", "hostname Lab", "do show vlan", "vlan ?", ":verify"):
                s.run(cmd)
            with self.assertRaises(Error):
                s.run(bad)
            with self.assertRaisesRegex(Error, "E6004"):
                s.run(":verify")
            self.assertEqual(s.run(":plan"), "∅")
            self.assertEqual(s.run(":diff"), "∅")
            self.assertEqual(len(s.undos), 1)
            s.run(":rollback")
            s.run(":verify")
            self.assertEqual(s.device.snapshot(), original)

    def test_rejected_command_preserves_confirmation_and_accumulated_preview(self):
        for preview in (True, False):
            s = Session(Simulator("huawei"), manual=not preview, dry_run=preview)
            self.addCleanup(s.journal.close)
            s.run("system-view")
            s.run("vlan batch 10")
            ticket = s.code
            with self.assertRaisesRegex(Error, "E1003" if preview else "E7003"):
                s.run("vlan 5000")
            if preview:
                self.assertIn(10, s.preview.vlans)
                self.assertEqual(s.run(":plan"), "∅")
                self.assertFalse(s.device.trace)
            else:
                self.assertIn(ticket, s.run(":plan"))
                s.run(":apply " + ticket)
                self.assertIn(10, s.device.snapshot().vlans)

    def test_failed_plan_cannot_verify_an_older_success(self):
        for fault in ("fail:1", "partial", "verify"):
            s = Session(Simulator("cisco"), "huawei")
            s.run("sys")
            s.run("vlan batch 10")
            s.run(":verify")
            s.run(":fault " + fault)
            with self.assertRaises(Error):
                s.run("vlan batch 20 30")
            self.assertEqual(set(s.device.snapshot().vlans), {1, 10})
            self.assertIn("FAILED", s.run(":plan"))
            self.assertIn("FAILED", s.run(":diff"))
            self.assertNotIn("ROLLBACK FAILED", s.run(":diff"))
            with self.assertRaisesRegex(Error, "E6004"):
                s.run(":verify")
            self.assertIn("no vlan 10", s.run(":rollback preview"))
            s.run(":rollback")
            s.run(":verify")
            self.assertEqual(set(s.device.snapshot().vlans), {1})

    def test_failed_manual_apply_invalidates_verification_but_not_undo(self):
        s = Session(Simulator("huawei"), manual=True)
        s.run("system-view")
        s.run("vlan batch 10")
        s.run(":apply " + s.code)
        s.run("vlan batch 20")
        s.run(":fault fail:1")
        with self.assertRaisesRegex(Error, "E5002"):
            s.run(":apply " + s.code)
        with self.assertRaisesRegex(Error, "E6004"):
            s.run(":verify")
        self.assertIn("FAILED", s.run(":plan"))
        self.assertEqual(len(s.undos), 1)
        s.run("vlan batch 20")
        s.run(":apply " + s.code)
        self.assertNotIn("FAILED", s.run(":plan"))
        s.run(":verify")

    def test_stale_rollback(self):
        self.s.run(self.approve)
        self.d.state.hostname = "External"
        with self.assertRaisesRegex(Error, "E6003"):
            self.s.run(":rollback preview")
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

    def test_failed_undo_and_failed_diagnostic_read_never_reopen_writes(self):
        for restore in (False, True):
            for interrupt in (False, True):
                with self.subTest(restore=restore, interrupt=interrupt):
                    self.check_failed_undo_read(restore, interrupt)

    def check_failed_undo_read(self, restore, interrupt):
        device = Simulator("cisco")
        session = Session(device, "huawei")
        self.addCleanup(session.journal.close)
        for cmd in ("sys", "vlan 200", "name Blue", "quit", ":checkpoint", "undo vlan 200"):
            session.run(cmd)
        session.run(":apply " + session.code)
        command = ":rollback"
        if restore:
            session.run(":restore preview")
            command = ":restore " + session.point.ticket
        execute, snapshot = device.execute, device.snapshot
        missed = []

        def reject_name(cmd, *, compensating=False):
            if compensating and cmd == "name Blue":
                missed.append(True)
                raise Error("E5002")
            return execute(cmd, compensating=compensating)

        def read():
            if missed:
                missed.pop()
                if interrupt:
                    raise KeyboardInterrupt
                raise Error("E2003")
            return snapshot()

        with (patch.object(device, "execute", reject_name), patch.object(device, "snapshot", read),
              self.assertRaisesRegex(Error, "E6002") as failure):
            session.run(command)
        diagnostic = failure.exception.d
        self.assertEqual((diagnostic.configuration_state, diagnostic.rollback_state),
                         ("unknown", "unconfirmed"))
        self.assertEqual(device.snapshot().vlans[200], "")
        self.assertIsNone(session.expected)
        self.assertIsNotNone(session.failed_undo)
        self.assertTrue(session.recovery_failed)
        self.assertEqual(session.point.depth, 1)
        trace = device.trace.copy()
        for refused in ("vlan 201", ":rollback", ":restore preview"):
            with self.assertRaisesRegex(Error, "E7001"):
                session.run(refused)
        self.assertEqual(trace, device.trace)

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

    def test_unavailable_audit_during_read_and_rollback(self):
        self.s.run(self.approve)
        self.s.journal.close()
        with self.assertRaisesRegex(Error, "E7004"):
            self.s.run(":audit")
        with self.assertRaisesRegex(Error, "E7001"):
            self.s.run("description blocked")
        with self.assertRaisesRegex(Error, "E7004") as raised:
            self.s.run(":rollback")
        d = raised.exception.d
        self.assertEqual((d.configuration_state, d.rollback_state), ("restored", "verified"))
        self.assertEqual(self.d.snapshot(), self.before)
        self.assertFalse(self.s.undos)
        self.assertTrue(self.s.blocked)

    def test_inventory_read_failure_is_diagnostic(self):
        self.s.journal.close()
        with self.assertRaisesRegex(Error, "E7004"):
            self.s.journal.devices()

    def test_virtual_mode_no_bypass(self):
        self.s.run(":discard")
        self.s.run("en")
        self.s.run("conf t")
        self.s.run("int GE0/0/4")
        with self.assertRaisesRegex(Error, "E7002"):
            self.s.run("shutdown")
        self.assertFalse(self.d.trace)
