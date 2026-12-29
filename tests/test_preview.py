import unittest

from juicenetcli.errors import Error
from juicenetcli.session import Session
from juicenetcli.simulator import Simulator
from juicenetcli.terminal import Workspace


class PreviewTests(unittest.TestCase):
    def open(self, vendor="huawei", syntax="cisco", **kwargs):
        s = Session(Simulator(vendor, trunk=True), syntax, dry_run=True, **kwargs)
        self.addCleanup(s.journal.close)
        for cmd in (("en", "conf t") if syntax == "cisco" else ("system-view",)):
            s.run(cmd)
        return s

    def test_cumulative_changes_and_native_config(self):
        s = self.open()
        initial = s.device.snapshot()
        for cmd in ("hostname Campus", "vlan 45", "name Blue", "exit", "interface GE0/0/1",
                    "switchport access vlan 45", "description token-lab", "shutdown"):
            s.run(cmd)
        summary = s.run(":preview")
        self.assertIn("DRY-RUN", summary)
        self.assertIn("Huawei → Campus", summary)
        self.assertIn("VLAN 45", summary)
        self.assertIn("Blue", summary)
        self.assertIn("1 → 45", summary)
        self.assertIn("token-lab", summary)
        self.assertIn("启用 → 关闭", summary)
        self.assertNotIn("Campus", s.run(":diff"))
        config = s.run(":preview config")
        self.assertIn("sysname Campus", config)
        self.assertIn("port default vlan 45", config)
        self.assertIn("description token-lab", config)
        self.assertNotIn("Campus", s.run("do show running-config"))
        self.assertEqual(s.device.snapshot(), initial)
        self.assertFalse(s.device.trace or s.undos or s.pending)
        for cmd, code in ((":verify", "E6004"), (":rollback", "E7001"), (":apply 111111", "E7003")):
            with self.assertRaisesRegex(Error, code):
                s.run(cmd)

    def test_net_changes_cancel_without_showing_intermediate_values(self):
        s = self.open()
        for cmd in ("hostname Alpha", "hostname Beta", "hostname Huawei", "vlan 50", "exit",
                    "no vlan 50", "int GE0/0/2", "sw tr al vl 10,40", "sw tr al vl 10,20,30"):
            s.run(cmd)
        self.assertEqual(s.preview, s.device.snapshot())
        result = s.run(":preview")
        self.assertIn("无净变化", result)
        for omitted in ("Beta", "VLAN 50", "10,40"):
            self.assertNotIn(omitted, result)

    def test_reverse_direction_routes_and_interface_views(self):
        s = self.open("cisco", "huawei", lang="en")
        for cmd in ("int Gi0/3", "ip address 198.51.100.1 24", "quit",
                    "ip route-static 203.0.113.0 24 198.51.100.2"):
            s.run(cmd)
        actual = s.run("display ip routing-table")
        raw = s.run(":raw")
        self.assertNotIn("203.0.113.0", actual)
        for cmd in (":preview", ":preview routes"):
            self.assertIn("203.0.113.0/24 via 198.51.100.2", s.run(cmd))
        self.assertIn("198.51.100.1/24", s.run(":preview brief"))
        self.assertIn("ip route 203.0.113.0", s.run(":preview config"))
        self.assertEqual(s.run(":raw"), raw)
        self.assertFalse(s.device.trace)

    def test_trunk_changes_and_empty_sets(self):
        s = self.open()
        s.run("int GE0/0/2")
        s.run("sw tr al vl none")
        self.assertIn("10,20,30 → ∅", s.run(":preview"))
        s.run("sw tr al vl add 40")
        s.run("sw tr native vlan 40")
        self.assertIn("10,20,30 → 40", s.run(":preview"))
        self.assertIn("PVID", s.run(":preview"))
        self.assertIn("PVID 40 allowed 40", s.run(":preview ports"))
        self.assertIn("GigabitEthernet0/0/2(T)", s.run(":preview vlans"))
        self.assertNotIn("PVID 40", s.run("do show interfaces"))

    def test_switching_mode_shows_the_target_default_list(self):
        for vendor, iface, default in (("huawei", "GE0/0/1", "1"), ("cisco", "Gi0/1", "1-4094")):
            s = self.open(vendor)
            s.run("int " + iface)
            s.run("switchport mode trunk")
            text = s.run(":preview")
            self.assertIn("access → trunk", text)
            self.assertIn("允许的 VLAN   — → " + default, text)
            self.assertIn("PVID   — → 1", text)

    def test_vlan_names_and_deletions(self):
        s = self.open()
        for cmd in ("vlan 20", "name Blue", "exit", "no vlan 40"):
            s.run(cmd)
        self.assertIn("VLAN 20   ∅ → Blue", s.run(":preview"))
        self.assertIn("- VLAN 40", s.run(":preview"))
        self.assertNotIn("vlan 40", s.run(":preview config"))

    def test_candidate_isolated_and_discarded(self):
        s = self.open()
        w = Workspace(s)
        w.send("hostname Campus")
        w.send(":new cisco")
        with self.assertRaisesRegex(Error, "E6004"):
            w.send(":preview")
        w.send(":use 1")
        self.assertIn("Campus", w.send(":preview"))
        w.send(":discard")
        with self.assertRaisesRegex(Error, "E6004"):
            w.send(":preview config")
        self.assertNotIn("Campus", w.current.prompt())
        self.assertTrue(s.dry_run)

    def test_stale_baseline_refuses_more_planning_until_discard(self):
        s = self.open()
        s.run("hostname Campus")
        s.device.state.hostname = "Other"
        for cmd in (":preview", ":preview config", ":plan", ":diff", "vlan 80"):
            with self.assertRaisesRegex(Error, "E6003"):
                s.run(cmd)
        self.assertNotIn(80, s.preview.vlans)
        s.run(":discard")
        for cmd in ("en", "conf t", "hostname Next"):
            s.run(cmd)
        self.assertIn("Other → Next", s.run(":preview"))

    def test_external_address_change_invalidates_route_plan_and_diff(self):
        lab = Simulator("cisco")
        preview = Session(lab, "huawei", dry_run=True)
        writer = Session(lab, "huawei")
        self.addCleanup(preview.journal.close)
        self.addCleanup(writer.journal.close)
        for cmd in ("sys", "int Gi0/3", "ip address 198.51.100.1 24", "quit",
                    "ip route-static 203.0.113.0 24 198.51.100.2"):
            preview.run(cmd)
        self.assertIn("198.51.100.2", preview.run(":plan"))
        for cmd in ("sys", "int Gi0/3", "ip address 10.0.0.1 24"):
            writer.run(cmd)
        changed = lab.snapshot()
        for query in (":preview routes", ":plan", ":diff"):
            with self.assertRaisesRegex(Error, "E6003") as caught:
                preview.run(query)
            self.assertIn(":discard", caught.exception.d.suggestions)
        preview.run(":discard")
        preview.run("sys")
        preview.run("ip route-static 203.0.113.0 24 10.0.0.2")
        self.assertIn("10.0.0.2", preview.run(":preview routes"))
        self.assertNotIn("198.51.100.2", preview.run(":diff"))
        self.assertEqual(lab.snapshot(), changed)

    def test_only_explicit_simulated_dry_run_allows_candidate_queries(self):
        normal = Session(Simulator("cisco"), manual=True)
        self.addCleanup(normal.journal.close)
        for cmd in ("en", "conf t", "hostname Pending"):
            normal.run(cmd)
        with self.assertRaisesRegex(Error, "E1002"):
            normal.run(":preview")
        self.assertTrue(normal.pending)
        self.assertFalse(normal.device.trace)
        self.assertFalse(normal.complete(":preview"))
        s = self.open()
        self.assertIn(":preview ports", s.complete(":pre"))
        self.assertIn(":preview", s.run(":help"))
        with self.assertRaisesRegex(Error, "E1001"):
            s.run(":preview shutdown")

    def test_failed_input_does_not_replace_last_successful_candidate(self):
        s = self.open()
        s.run("hostname Campus")
        s.run("int GE0/0/1")
        with self.assertRaisesRegex(Error, "E3004"):
            s.run("sw acc vlan 200")
        with self.assertRaisesRegex(Error, "E7002"):
            s.run("description password sensitive-value")
        self.assertIn("Campus", s.run(":preview"))
        self.assertNotIn("sensitive-value", s.run(":preview config"))
        self.assertNotIn("sensitive-value", s.run(":audit"))
