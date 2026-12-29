import unittest

from juicenetcli.errors import Error
from juicenetcli.session import Session
from juicenetcli.simulator import Simulator
from juicenetcli.terminal import Workspace


class GatewayReviewTests(unittest.TestCase):
    def lab(self, port=3, dry_run=False):
        s = Session(Simulator("huawei"), "cisco", dry_run=dry_run)
        self.addCleanup(s.journal.close)
        for command in ("en", "conf t", f"int GE0/0/{port}"):
            s.run(command)
        return s

    def review(self, s, vip="198.51.100.254", group=1):
        before = s.device.snapshot()
        trace = list(s.device.trace)
        depth = len(s.undos)
        with self.assertRaisesRegex(Error, "E3001") as error:
            s.run(f"standby {group} ip {vip}")
        self.assertEqual(error.exception.d.compatibility_level, "L4")
        text = s.run(":alternative")
        self.assertIn("VRRP", text)
        self.assertIn("UNKNOWN", text)
        self.assertIn(f"HSRP {group}", text)
        self.assertIn(vip, text)
        self.assertNotIn(":apply", text)
        self.assertNotIn("vrrp vrid", text.lower())
        self.assertEqual(s.run(":plan"), "∅")
        self.assertIsNone(s.pending)
        self.assertFalse(s.code)
        self.assertEqual(len(s.undos), depth)
        self.assertEqual(s.device.trace, trace)
        self.assertEqual(s.device.snapshot(), before)
        return text

    def test_group_zero_no_automatic_mapping_or_approval(self):
        s = self.lab()
        self.assertIn("1–255", self.review(s, group=0))
        s.run(":lang en")
        report = s.run(":alternative")
        self.assertIn("VRID unassigned", report)
        self.assertIn("No IPv4", report)
        self.assertIn("execution blocked", report)
        with self.assertRaisesRegex(Error, "E7003"):
            s.run(":apply 000000")
        self.assertFalse(s.device.trace)

    def test_local_review_reports_constraints_without_changing_state(self):
        self.assertIn("二层", self.review(self.lab(1)))
        self.assertIn("管理接口", self.review(self.lab(4)))
        s = self.lab()
        self.assertIn("缺少接口", self.review(s))
        s.run("ip address 198.51.100.1 255.255.255.0")
        for vip, text in (("198.51.100.1", "地址归属"), ("198.51.100.2", "占用情况未知"),
                          ("198.51.100.0", "广播地址"), ("198.51.100.255", "广播地址"),
                          ("203.0.113.1", "不在直连网段"), ("224.0.0.1", "单播网关"),
                          ("0.123.45.6", "单播网关"),
                          ("0.0.0.0", "单播网关"), ("127.0.0.1", "单播网关")):
            self.assertIn(text, self.review(s, vip, 255))
        s.run("shutdown")
        s.run(":apply " + s.code)
        self.assertIn("已关闭", self.review(s))

    def test_dry_run_uses_candidate_without_mutating_the_preview(self):
        s = self.lab(dry_run=True)
        s.run("ip address 198.51.100.1 255.255.255.0")
        original = s.run(":preview")
        report = self.review(s)
        self.assertIn("SIM DRY-RUN", report)
        self.assertIn("198.51.100.0/24", report)
        self.assertEqual(s.run(":preview"), original)
        self.assertFalse(s.device.trace)
        s.run(":discard")
        self.assertEqual(s.run(":alternative"), "∅")

    def test_invalid_or_new_request_never_reuses_an_old_review(self):
        s = self.lab()
        self.review(s)
        with self.assertRaisesRegex(Error, "E1003"):
            s.run("standby 500 ip 198.51.100.1")
        self.assertEqual(s.run(":alternative"), "∅")
        self.review(s)
        s.run("exit")
        s.run("int GE0/0/1")
        self.assertEqual(s.run(":alternative"), "∅")

    def test_stale_state_and_rollback_clear_review(self):
        s = self.lab()
        self.review(s)
        s.device.state.ports[s.ctx.target].enabled = False
        with self.assertRaisesRegex(Error, "E6003"):
            s.run(":alternative")
        self.assertEqual(s.run(":alternative"), "∅")
        s.run("description lab")
        self.review(s)
        s.run(":rollback")
        self.assertEqual(s.run(":alternative"), "∅")

    def test_sessions_are_independent(self):
        s = self.lab()
        w = Workspace(s)
        text = self.review(s)
        w.send(":new huawei")
        self.assertEqual(w.send(":alternative"), "∅")
        w.send(":use 1")
        self.assertEqual(w.send(":alternative"), text)
