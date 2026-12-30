"""Only parse closed, synthetic patterns of global IPv4 routing tables."""
import unittest

from juicenetcli.errors import Error
from juicenetcli.route_status import lookup, read_routes

IOS_ROUTES = """Codes: L - local, C - connected, S - static, O - OSPF
       * - candidate default
Gateway of last resort is 192.0.2.1 to network 0.0.0.0

S*    0.0.0.0/0 [1/0] via 192.0.2.1
      192.0.2.0/24 is variably subnetted, 2 subnets, 2 masks
C        192.0.2.0/24 is directly connected, GigabitEthernet0/3
L        192.0.2.33/32 is directly connected, GigabitEthernet0/3
O IA  198.51.100.0/24 [110/10] via 192.0.2.9, 00:03:11, GigabitEthernet0/3
                       [110/10] via 192.0.2.8, 00:03:12, GigabitEthernet0/3
S     198.51.100.128/25 [5/0] via 192.0.2.7"""

VRP_ROUTES = """Route Flags: R - relay, D - download to fib
------------------------------------------------------------------------------
Routing Tables: Public
         Destinations : 5        Routes : 6

Destination/Mask    Proto   Pre  Cost  Flags  NextHop          Interface
0.0.0.0/0           Static   60     0    RD   192.0.2.1        GE0/0/3
192.0.2.0/24        Direct    0     0     D   192.0.2.33       GE0/0/3
192.0.2.33/32       Direct    0     0     D   127.0.0.1        InLoopBack0
198.51.100.0/24     OSPF     10    10     D   192.0.2.9        GE0/0/3
                    OSPF     10    10     D   192.0.2.8        GE0/0/3
198.51.100.128/25   Static   65     0    RD   192.0.2.7        GE0/0/3"""


class RouteStatusTests(unittest.TestCase):
    def test_longest_match_keeps_all_equal_paths_and_preserves_vendor_metrics(self):
        for vendor, data in (("huawei", VRP_ROUTES), ("cisco", IOS_ROUTES)):
            with self.subTest(vendor=vendor):
                routes = read_routes(data, vendor)
                self.assertEqual(len(routes), 6)
                for address, expected, paths in (
                    ("203.0.113.7", "0.0.0.0/0", 1),
                    ("192.0.2.32", "192.0.2.0/24", 1),
                    ("192.0.2.33", "192.0.2.33/32", 1),
                    ("198.51.100.127", "198.51.100.0/24", 2),
                    ("198.51.100.128", "198.51.100.128/25", 1),
                    ("198.51.100.255", "198.51.100.128/25", 1),
                ):
                    result = lookup(routes, address)
                    self.assertEqual([str(r.network) for r in result], [expected] * paths)
                pair = lookup(routes, "198.51.100.0")
                self.assertEqual([r.hop for r in pair], ["192.0.2.9", "192.0.2.8"])
                self.assertEqual({r.preference for r in pair}, {10 if vendor == "huawei" else 110})
                self.assertEqual({r.metric for r in pair}, {10})

    def test_vrp_singular_header_still_requires_both_counts(self):
        table = VRP_ROUTES.replace("Routing Tables", "Routing Table")
        self.assertEqual(len(read_routes(table, "huawei")), 6)
        with self.assertRaisesRegex(Error, "E4002"):
            read_routes(table.replace("Destinations", "Targets"), "huawei")

    def test_missing_destination_does_not_invent_a_default_route(self):
        data = "Gateway of last resort is not set\nC 192.0.2.0/24 is directly connected, GigabitEthernet0/1"
        with self.assertRaisesRegex(Error, "E4002"):
            lookup(read_routes(data, "cisco"), "198.51.100.1")

    def test_ios_fixed_mask_group_and_wrapped_next_hop(self):
        data = ("Gateway of last resort is not set\n"
                "    10.0.0.0/24 is subnetted, 2 subnets\n"
                "S      10.0.1.0 is directly connected, Tunnel0\n"
                "O      10.0.2.0\n           [110/10] via 192.0.2.1, 1d02h, GigabitEthernet0/2\n"
                "C 192.0.2.0/24 is directly connected, GigabitEthernet0/2")
        got = lookup(read_routes(data, "cisco"), "10.0.2.8")
        self.assertEqual(str(got[0].network), "10.0.2.0/24")
        self.assertEqual(got[0].hop, "192.0.2.1")
        self.assertEqual(got[0].port, "GigabitEthernet0/2")
        self.assertIn("10.0.2.0", got[0].raw)
        self.assertIn("via 192.0.2.1", got[0].raw)

    def test_incomplete_or_ambiguous_vrp_table_is_never_accepted(self):
        candidates = [
            VRP_ROUTES.replace("Destinations : 5", "Destinations : 6"),
            VRP_ROUTES.replace("Routes : 6", "Routes : 5"),
            VRP_ROUTES.replace("Routing Tables: Public", "Routing Tables: blue"),
            VRP_ROUTES.replace("Proto   Pre", "Pre   Proto"),
            VRP_ROUTES.replace("Destination/Mask", "Prefix"),
            VRP_ROUTES.replace("192.0.2.9", "192.0.2.8"),
            VRP_ROUTES.replace("OSPF", "UNKNOWN"),
            VRP_ROUTES.replace("RD", "R?"),
            VRP_ROUTES.replace("198.51.100.128/25", "198.51.100.129/25"),
            VRP_ROUTES.replace("192.0.2.33/32", "192.0.2.33/33"),
            VRP_ROUTES.replace("192.0.2.9", "192.0.2.259"),
            VRP_ROUTES.replace("Static   65", "Static  999"),
            VRP_ROUTES.replace("GE0/0/3", "GE0/0/"),
            VRP_ROUTES.rsplit(" ", 1)[0],
            VRP_ROUTES + "\nunaudited",
            VRP_ROUTES + "\n" + VRP_ROUTES,
        ]
        for n, sample in enumerate(candidates):
            with self.subTest(case=n), self.assertRaisesRegex(Error, "E4002"):
                read_routes(sample, "huawei")

    def test_reject_unknown_prefixes_truncation_and_unbound_paths_on_ios(self):
        candidates = [
            IOS_ROUTES.replace("Gateway of last resort", "Gateway unknown"),
            IOS_ROUTES.replace("2 subnets", "3 subnets"),
            IOS_ROUTES.replace("2 masks", "1 masks"),
            IOS_ROUTES.replace("192.0.2.33/32", "192.0.3.33/32"),
            IOS_ROUTES.replace("192.0.2.0/24 is variably", "192.0.3.0/24 is variably"),
            IOS_ROUTES.replace("192.0.2.0/24 is directly", "192.0.2.33/32 is directly"),
            IOS_ROUTES.replace("L        192.0.2.33/32", "L        192.0.2.33"),
            IOS_ROUTES.replace("192.0.2.9", "192.0.2.8"),
            IOS_ROUTES.replace("O IA", "unknown"),
            IOS_ROUTES.replace("192.0.2.7", "999.0.2.2"),
            IOS_ROUTES.replace("[5/0]", "[5/]"),
            IOS_ROUTES.replace("198.51.100.128/25", "198.51.100.128/0"),
            IOS_ROUTES.replace("192.0.2.33/32", "192.0.2.33/24"),
            IOS_ROUTES + "\nO 198.51.100.128/25",
            IOS_ROUTES + "\nUNKNOWN VIA",
            IOS_ROUTES + "\n--More--",
            IOS_ROUTES + "\n" + IOS_ROUTES,
            "Gateway of last resort is not set\n   [1/0] via 192.0.2.1",
            "Gateway of last resort is not set\nS 192.0.2.0 [1/0] via 192.0.2.1",
            ("Gateway of last resort is not set\n   10.0.0.0/24 is subnetted, 1 subnets\n"
             "S 192.0.2.0 [1/0] via 192.0.2.1"),
        ]
        for n, sample in enumerate(candidates):
            with self.subTest(case=n), self.assertRaisesRegex(Error, "E4002"):
                read_routes(sample, "cisco")
