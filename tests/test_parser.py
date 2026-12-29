import unittest

from juicenetcli.errors import Error, clean
from juicenetcli.model import Context, Port, Profile, State
from juicenetcli.parser import offers, parse, vlan_set
from juicenetcli.views import navigate


class ParserTests(unittest.TestCase):
    def setUp(self):
        self.c = Context("cisco", "interface", "p1")
        self.h = Context("huawei", "interface", "p1")
        self.profile = Profile("cisco", "mock", "mock", {}, {"gi2": "GigabitEthernet2"})

    def test_port_alias_completion_uses_only_live_canonical_entries(self):
        ctx = Context("huawei", "global")
        name = "GigabitEthernet2"
        self.profile.aliases.update({"g2": name, "gi21": "GigabitEthernet21"})
        self.assertEqual(offers(ctx, "int gi2", self.profile, [name]), [name])
        self.assertEqual(offers(ctx, "interface G", self.profile, [name]), [name])
        self.assertFalse(offers(ctx, "interface gi2", self.profile, []))
        self.assertFalse(offers(ctx, "interface gi21", self.profile, [name]))
        self.assertFalse(offers(Context("huawei"), "int gi2", self.profile, [name]))

    def test_zero_block_is_not_an_endpoint_but_default_routes_are_supported(self):
        for ctx, mask, route in ((self.c, "255.255.255.255", "ip route 0.0.0.0 0.0.0.0"),
                                 (self.h, "32", "ip route-static 0.0.0.0 0")):
            glob = Context(ctx.syntax, "global")
            for address in ("0.0.0.1", "0.1.2.3", "0.255.255.255"):
                with self.assertRaisesRegex(Error, "E1003"):
                    parse(f"ip address {address} {mask}", ctx)
                with self.assertRaisesRegex(Error, "E1003"):
                    parse(f"{route} {address}", glob)
            self.assertEqual(parse(f"{route} 198.51.100.2", glob).target, "0.0.0.0/0")
            self.assertEqual(parse(f"ip address 1.0.0.0 {mask}", ctx).value, "1.0.0.0/32")

    def test_limited_broadcast_is_not_an_interface_address_even_with_a_host_mask(self):
        for ctx, mask31, mask32 in ((self.c, "255.255.255.254", "255.255.255.255"), (self.h, "31", "32")):
            for mask in (mask31, mask32):
                with self.assertRaisesRegex(Error, "E1003"):
                    parse(f"ip address 255.255.255.255 {mask}", ctx)
            for address in ("192.0.2.0", "192.0.2.1"):
                value = parse(f"ip address {address} {mask31}", ctx).value
                self.assertEqual(value, f"{address}/31")
            self.assertEqual(parse(f"ip address 192.0.2.255 {mask32}", ctx).value,
                             "192.0.2.255/32")

    def test_semantics(self):
        for a, b in [("sw acc vlan 10", "p d v 10"), ("no shut", "undo shu"),
                     ("ip add 192.0.2.1 255.255.255.0", "ip add 192.0.2.1 24")]:
            x, y = parse(a, self.c), parse(b, self.h)
            self.assertEqual((x.prop, x.value, x.target), (y.prop, y.value, y.target))

    def test_replace(self):
        self.assertEqual(parse("sw tr al vl 10,40", self.c).action, "replace")
        self.assertEqual(parse("p t a v 10 40", self.h).action, "add")
        self.assertEqual(vlan_set("10,20-23", True), vlan_set("10 20 to 23", False))

    def test_invalid_vlan_highlights_the_exact_member_or_range_end(self):
        for ctx, line, wrong in (
            (Context("huawei", "global"), "vlan batch 1 5000", "5000"),
            (Context("huawei", "global"), "  vlan batch 10  To\t5000", "5000"),
            (Context("cisco", "global"), "vlan 10,5000", "5000"),
            (self.c, "sw tr al vl add   10,20-5000", "5000"),
            (self.c, "sw tr al vl remove 1,20-1", "1"),
            (self.h, "p t a v 10 20 to 10", "10"),
            (self.h, "undo port trunk allow-pass vlan 10 20 abc", "abc"),
            (self.h, "port trunk allow-pass vlan 1 to", ""),
            (self.c, "sw tr al vl 10,", ""),
        ):
            with self.subTest(line=line), self.assertRaisesRegex(Error, "E1003") as caught:
                parse(line, ctx)
            self.assertEqual(caught.exception.d.source_span, (len(line) - len(wrong), len(line)))

    def test_valid_lists_keep_vendor_syntax_and_spacing(self):
        expected = frozenset({1, 10, 11, 12, 4094})
        self.assertEqual(parse("sw tr al vl add   1,10-12,4094", self.c).value, expected)
        self.assertEqual(parse("p t a v 1  10\tTO 12   4094", self.h).value, expected)
        for text in ("1,,10", "1-", "1--10", ",1", "1,"):
            with self.assertRaises(ValueError):
                vlan_set(text, True)
        for text in ("1 to", "1 to 2 to 3", "to 3", "1,2", "1-2"):
            with self.assertRaises(ValueError):
                vlan_set(text, False)

    def test_errors(self):
        for line, view, code, where in [
            ("  interfce Gi0/1", "global", "E1001", "interfce"),
            ("vlan 5000", "global", "E1003", "5000"),
            ("switchport mode trunk", "priv", "E1002", "switchport mode"),
            ("s", "interface", "E1004", "s"), ("router ospf 1", "global", "E4001", "router"),
        ]:
            with self.assertRaisesRegex(Error, code) as e:
                parse(line, Context("cisco", view))
            d = e.exception.d
            self.assertEqual(line[slice(*d.source_span)], where)
            self.assertIn("配置状态", d.render())
            self.assertIn("Configuration", d.render("en"))
            if code == "E1001":
                self.assertIn("  interface Gi0/1", d.suggestions)

    def test_bad_arguments(self):
        for line in ("ip address 192.0.2.0 255.255.255.0", "ip address 1.2.3.4 0.0.0.255",
                     "shutdown now", "switchport trunk allowed vlan 10-2", "description bad\nreboot",
                     "switchport access vlan 1,2", "switchport mode other", "shutdown;reload"):
            with self.assertRaises(Error, msg=line):
                parse(line, self.c)

    def test_help_and_views(self):
        self.assertIn("trunk", offers(self.c, "sw m ", self.profile, []))
        self.assertNotIn("configure", offers(self.c, "", self.profile, []))
        state = State("SW", {"GigabitEthernet2": Port(2)})
        ctx = Context("cisco")
        for line, prompt in [("en", "SW#"), ("conf t", "SW(config)#"), ("int gi2", "SW(config-if)#"),
                             ("exit", "SW(config)#"), ("end", "SW#")]:
            ctx = navigate(ctx, parse(line, ctx), self.profile, state)
            self.assertEqual(ctx.prompt("SW"), prompt)

    def test_redaction(self):
        self.assertEqual(clean("username <sensitive>"), "[redacted]")
        self.assertEqual(clean("port trunk allow-pass vlan 10"), "port trunk allow-pass vlan 10")
        self.assertEqual(clean("description username-lab"), "description username-lab")
        self.assertEqual(parse("hostname Lab.01", Context("cisco", "global")).value, "Lab.01")
        with self.assertRaisesRegex(Error, "E1003"):
            parse("vlan batch 10,20", Context("huawei", "global"))
