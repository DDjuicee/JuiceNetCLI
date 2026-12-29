import unittest

from juicenetcli.errors import Error
from juicenetcli.session import Session
from juicenetcli.simulator import Simulator


class RouteImpactTests(unittest.TestCase):
    def lab(self, vendor, *, dry_run=False, prefix=24):
        cisco = vendor == "huawei"
        s = Session(Simulator(vendor), "cisco" if cisco else "huawei", dry_run=dry_run)
        self.addCleanup(s.journal.close)
        iface = "int GE0/0/3" if cisco else "int Gi0/3"
        leave = "exit" if cisco else "quit"
        address = "198.51.100.1 " + ({24: "255.255.255.0", 31: "255.255.255.254"}[prefix] if cisco else str(prefix))
        for cmd in (("en", "conf t") if cisco else ("system-view",)):
            s.run(cmd)
        for cmd in (iface, "ip address " + address, leave):
            s.run(cmd)
        route = "ip route 203.0.113.0 255.255.255.0 " if cisco else "ip route-static 203.0.113.0 24 "
        route += "198.51.100.2" if prefix == 24 else "198.51.100.0"
        s.run(route)
        s.run(iface)
        return s, iface, leave, route

    def test_shutdown_clear_and_replace_are_blocked_in_both_directions(self):
        for vendor in ("huawei", "cisco"):
            s, _, _, _ = self.lab(vendor)
            cisco = s.ctx.syntax == "cisco"
            saved = s.device.snapshot()
            trace = list(s.device.trace)
            self.assertIn(":route-impact", s.complete(":route"))
            self.assertIn("203.0.113.0/24 via 198.51.100.2", s.run(":route-impact"))
            for cmd in ("shutdown", ("no" if cisco else "undo") + " ip address",
                        "ip address 10.1.0.1 " + ("255.255.255.0" if cisco else "24")):
                with self.assertRaisesRegex(Error, "E3004") as caught:
                    s.run(cmd)
                d = caught.exception.d
                self.assertIn(":route-impact", d.suggestions)
                self.assertIn("203.0.113.0/24 via 198.51.100.2", d.root_cause)
                self.assertEqual(d.risk_level, "high")
                self.assertIn("静态路由的下一跳", d.render("zh", "standard"))
                self.assertIn("Static routes depend", d.render("en", "standard"))
                self.assertIsNone(s.pending)
                self.assertEqual(s.device.snapshot(), saved)
                self.assertEqual(s.device.trace, trace)

    def test_noop_or_another_port_does_not_inherit_dependency(self):
        s, _, leave, _ = self.lab("cisco")
        s.run("ip address 198.51.100.1 24")
        s.run("undo shutdown")
        self.assertFalse(s.pending)
        s.run(leave)
        s.run("int Gi0/1")
        with self.assertRaisesRegex(Error, "E3002"):
            s.run(":route-impact")
        s.run("shutdown")
        self.assertTrue(s.pending)
        self.assertNotEqual(s.device.trace[-1], "shutdown")

    def test_dry_run_uses_candidate_and_preserves_it_after_refusal(self):
        s, iface, leave, route = self.lab("huawei", dry_run=True)
        self.assertIn("DRY-RUN", s.run(":route-impact"))
        with self.assertRaisesRegex(Error, "E3004"):
            s.run("shutdown")
        self.assertIn("203.0.113.0/24", s.run(":preview routes"))
        for cmd in (leave, "no " + route, iface):
            s.run(cmd)
        self.assertNotIn("203.0.113.0/24", s.run(":route-impact"))
        s.run("shutdown")
        self.assertFalse(s.preview.ports[s.ctx.target].enabled)
        self.assertTrue(s.device.state.ports[s.ctx.target].enabled)
        self.assertFalse(s.device.trace)

    def test_explicit_route_removal_then_shutdown_and_two_undos(self):
        s, iface, leave, route = self.lab("cisco", prefix=31)
        before = s.device.snapshot()
        target = s.ctx.target
        with self.assertRaisesRegex(Error, "E3004"):
            s.run("shutdown")
        self.assertIn("198.51.100.0", s.run(":route-impact"))
        for cmd in (leave, "undo " + route, iface, "shutdown"):
            s.run(cmd)
            if s.pending:
                s.run(":apply " + s.code)
        self.assertFalse(s.device.state.ports[target].enabled)
        self.assertFalse(s.device.state.routes)
        s.run(":rollback")
        self.assertTrue(s.device.state.ports[target].enabled)
        s.run(":rollback")
        self.assertEqual(s.device.snapshot(), before)

    def test_wrong_next_hop_is_not_a_successful_delete(self):
        for vendor in ("huawei", "cisco"):
            for dry_run in (False, True):
                with self.subTest(vendor=vendor, dry_run=dry_run):
                    s, _, leave, route = self.lab(vendor, dry_run=dry_run)
                    s.run(leave)
                    before = s.effective().clone()
                    trace, undo_count = list(s.device.trace), len(s.undos)
                    remove = ("no " if s.ctx.syntax == "cisco" else "undo ") + route
                    with self.assertRaisesRegex(Error, "E3004") as caught:
                        s.run(remove[:-1] + "3")
                    self.assertIn("next-hop mismatch", caught.exception.d.root_cause)
                    self.assertIsNone(s.pending)
                    self.assertEqual(s.effective(), before)
                    self.assertEqual(s.device.trace, trace)
                    self.assertEqual(len(s.undos), undo_count)
                    with self.assertRaisesRegex(Error, "E6004"):
                        s.run(":verify")
                    s.run(remove)
                    if not dry_run:
                        self.assertIsNotNone(s.pending)
                        s.run(":apply " + s.code)
                    self.assertFalse(s.effective().routes)
                    trace, undo_count = list(s.device.trace), len(s.undos)
                    s.run(remove)
                    self.assertIsNone(s.pending)
                    self.assertEqual(s.device.trace, trace)
                    self.assertEqual(len(s.undos), undo_count)
                    if not dry_run:
                        s.run(":verify")
                        s.run(":rollback")
                        self.assertEqual(s.device.snapshot(), before)

    def test_default_route_and_bounded_diagnostic(self):
        s, iface, leave, _ = self.lab("huawei")
        s.run(leave)
        s.run("ip route 0.0.0.0 0.0.0.0 198.51.100.2")
        s.run(":apply " + s.code)
        for n in range(5):
            s.run(f"ip route 10.0.{n}.0 255.255.255.0 198.51.100.3")
        s.run(iface)
        report = s.run(":route-impact")
        self.assertIn("0.0.0.0/0 via 198.51.100.2", report)
        self.assertEqual(report.count(" via "), 7)
        with self.assertRaisesRegex(Error, "E3004") as caught:
            s.run("shutdown")
        self.assertLessEqual(caught.exception.d.root_cause.count(" via "), 3)
        self.assertIn("7", caught.exception.d.root_cause)

    def test_must_be_in_interface_view_and_have_fresh_data(self):
        s, _, leave, _ = self.lab("cisco", dry_run=True)
        s.device.state.hostname = "New"
        with self.assertRaisesRegex(Error, "E6003"):
            s.run(":route-impact")
        s.run(leave)
        with self.assertRaisesRegex(Error, "E1002"):
            s.run(":route-impact")

    def test_manual_mode_cannot_override_route_guard(self):
        s, _, _, _ = self.lab("huawei")
        s.manual = True
        with self.assertRaisesRegex(Error, "E3004"):
            s.run("shutdown")
        self.assertIsNone(s.pending)
        self.assertFalse(s.code)
        self.assertNotEqual(s.device.trace[-1], "shutdown")
