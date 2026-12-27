import unittest

from juicenetcli.errors import Error
from juicenetcli.session import Session
from juicenetcli.simulator import Simulator


class MatrixTests(unittest.TestCase):
    def test_trunk_replace_and_rollback_over_all_lab_vlan_subsets(self):
        # Exercise every subset of the five VLANs present in the standard trunk lab.
        vlans = (1, 10, 20, 30, 40)
        for vendor, interface in (("cisco", "Gi0/2"), ("huawei", "GE0/0/2")):
            for mask in range(1 << len(vlans)):
                target = {v for i, v in enumerate(vlans) if mask & (1 << i)}
                values = ",".join(map(str, sorted(target))) or "none"
                cmd = "switchport trunk allowed vlan " + values
                s = Session(Simulator(vendor, trunk=True), "cisco")
                before = s.device.snapshot()
                for line in ("en", "conf t", "int " + interface, cmd):
                    s.run(line)
                if s.pending:
                    s.run(":apply " + s.code)
                self.assertEqual(s.device.snapshot().ports[s.ctx.target].allowed, target, cmd)
                trace = s.device.trace.copy()
                s.run(cmd)
                self.assertEqual(s.device.trace, trace, cmd)
                self.assertIsNone(s.pending)
                if trace:
                    s.run(":rollback")
                self.assertEqual(s.device.snapshot(), before, cmd)
                s.journal.close()

    def test_query_pairs(self):
        pairs = [
            ("show version", "display version"), ("show running-config", "display current-configuration"),
            ("show vlan", "display vlan"), ("show interfaces", "display interface"),
            ("show ip interface brief", "display ip interface brief"),
            ("show ip route", "display ip routing-table"),
        ]
        for target in ("cisco", "huawei"):
            for syntax in ("cisco", "huawei"):
                s = Session(Simulator(target), syntax)
                if syntax == "cisco":
                    s.run("enable")
                for a, b in pairs:
                    result = s.run(a if syntax == "cisco" else b)
                    self.assertIn(a if target == "cisco" else b, result)
                    self.assertTrue(s.run(":raw").strip())
                self.assertFalse(s.device.trace)

    def test_trunk_bidirectional(self):
        for target in ("cisco", "huawei"):
            c = target == "cisco"
            s = Session(Simulator(target, trunk=True), "huawei" if c else "cisco")
            for line in (["system-view", "interface Gi0/2"] if c else ["en", "conf t", "int GE0/0/2"]):
                s.run(line)
            port = s.ctx.target
            for first, second, expected in (
                ("port trunk allow-pass vlan 40", "sw tr al vl add 40", {10, 20, 30, 40}),
                ("undo port trunk allow-pass vlan 20 30", "sw tr al vl remove 20,30", {10, 40}),
            ):
                s.run(first if c else second)
                if s.pending:
                    s.run(":apply " + s.code)
                self.assertEqual(s.device.snapshot().ports[port].allowed, expected)
            s.run("port trunk pvid vlan 10" if c else "sw tr native vlan 10")
            s.run(":apply " + s.code)
            self.assertEqual(s.device.snapshot().ports[port].native, 10)
            s.run(":rollback")
            self.assertEqual(s.device.snapshot().ports[port].native, 1)

    def test_default_route_and_delete(self):
        for vendor in ("cisco", "huawei"):
            s = Session(Simulator(vendor), "huawei")
            for line in ("system-view", "int " + ("Gi0/3" if vendor == "cisco" else "GE0/0/3"),
                         "ip address 198.51.100.1 24", "quit"):
                s.run(line)
            route = "ip route-static 0.0.0.0 0 198.51.100.2"
            s.run(route)
            self.assertTrue(s.pending)
            s.run(":apply " + s.code)
            self.assertIn(("0.0.0.0/0", "198.51.100.2"), s.device.snapshot().routes)
            s.run("undo " + route)
            s.run(":apply " + s.code)
            self.assertFalse(s.device.snapshot().routes)

    def test_routed_port_lifecycle(self):
        for vendor in ("cisco", "huawei"):
            s = Session(Simulator(vendor), "cisco")
            for line in ("en", "conf t", "hostname Lab", "interface " + (
                    "Gi0/3" if vendor == "cisco" else "GE0/0/3")):
                s.run(line)
            self.assertEqual(s.prompt(), "Lab(config-if)#")
            s.run("shutdown")
            s.run(":apply " + s.code)
            self.assertFalse(s.device.state.ports[s.ctx.target].enabled)
            s.run("no shutdown")
            self.assertTrue(s.device.state.ports[s.ctx.target].enabled)
            s.run("ip address 198.51.100.1 255.255.255.0")
            s.run("no ip address")
            s.run(":apply " + s.code)
            self.assertEqual(s.device.state.ports[s.ctx.target].address, "")
            s.run("description student")
            s.run("no description")
            self.assertEqual(s.device.state.ports[s.ctx.target].description, "")

    def test_future_features(self):
        for line in ("router ospf 1", "router bgp 100", "acl 2000", "aaa", "stp enable"):
            with self.assertRaisesRegex(Error, "E4001"):
                Session(Simulator("huawei")).run(line)

    def test_cisco_trunk_defaults(self):
        s = Session(Simulator("cisco"))
        for line in ("en", "conf t", "vlan 10,30", "int Gi0/2", "sw mode trunk", "sw tr al vl 10,30"):
            s.run(line)
        self.assertEqual(len(s.device.snapshot().ports[s.ctx.target].allowed), 4094)
        s.run(":apply " + s.code)
        self.assertEqual(s.device.snapshot().ports[s.ctx.target].allowed, {10, 30})
        s.run(":rollback")
        self.assertEqual(len(s.device.snapshot().ports["GigabitEthernet0/2"].allowed), 4094)
