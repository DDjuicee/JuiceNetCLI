import unittest

from juicenetcli.errors import Error
from juicenetcli.session import Session
from juicenetcli.simulator import Simulator


def run(session, *lines):
    return [session.run(line) for line in lines]


class SessionTests(unittest.TestCase):
    def test_filter_is_local_literal_case_sensitive_and_does_not_modify_state(self):
        session = Session(Simulator("huawei"), "cisco")
        self.addCleanup(session.journal.close)
        initial = session.device.snapshot()
        all_rows = session.run("sh ip int br")
        first = all_rows.splitlines()[2].split()[0]
        result = session.run("sh ip int br | INC " + first)
        self.assertIn("include · 1/4", result)
        self.assertIn(first, result)
        self.assertIn("include · 0/4", session.run("sh ip int br | inc " + first.upper()))
        self.assertIn("include · 0/4", session.run("sh ip int br | inc .*"))
        self.assertIn("exclude · 3/4", session.run("sh ip int br | exc " + first))
        self.assertEqual(session.run("sh ip int br"), all_rows)
        self.assertEqual(session.device.snapshot(), initial)

    def test_filtered_do_query_retains_view_and_suggests_filter_keywords(self):
        session = Session(Simulator("cisco"), "cisco")
        self.addCleanup(session.journal.close)
        run(session, "en", "conf t", "int Gi0/1")
        before = session.ctx
        self.assertEqual(session.complete("do sh ip int br | "), ["exclude", "include"])
        self.assertEqual(session.complete("do sh ip int br | in"), ["include"])
        self.assertEqual(session.complete("do sh ver | "), [])
        self.assertIn("include · 3/4", session.run("do sh ip int br | include unassigned"))
        self.assertIn("192.0.2.2", session.run("do sh ip int br | exclude unassigned"))
        self.assertEqual(session.ctx, before)
        with self.assertRaisesRegex(Error, "E1003"):
            session.run("shutdown | inc down")
        self.assertEqual(session.ctx, before)

    def test_unknown_interface_invalidates_readback_but_not_recovery(self):
        for vendor, syntax, setup, back, missing in (
                ("huawei", "cisco", ("en", "conf t"), "exit", "GE0/0/99"),
                ("cisco", "huawei", ("sys",), "quit", "Gi0/99")):
            for preview in (False, True):
                with self.subTest(vendor=vendor, preview=preview):
                    s = Session(Simulator(vendor), syntax, dry_run=preview)
                    self.addCleanup(s.journal.close)
                    original = s.device.snapshot()
                    if not preview:
                        s.run(":checkpoint")
                    run(s, *setup, "vlan 47", back)
                    self.assertIn("47", s.run(":plan"))
                    if not preview:
                        s.run(":verify")
                    before = s.device.trace.copy()
                    with self.assertRaisesRegex(Error, "E3002"):
                        s.run("interface " + missing)
                    self.assertEqual(s.ctx.view, "global")
                    self.assertEqual(run(s, ":plan", ":diff"), ["∅", "∅"])
                    with self.assertRaisesRegex(Error, "E6004"):
                        s.run(":verify")
                    self.assertEqual(s.device.trace, before)
                    if preview:
                        self.assertIn(47, s.effective().vlans)
                        self.assertIn("47", s.run(":preview"))
                        s.run(":discard")
                    else:
                        self.assertEqual(s.point.depth, 1)
                        self.assertIn("47", s.run(":rollback preview"))
                        run(s, ":rollback", ":verify")
                        self.assertEqual(s.point.depth, 0)
                    self.assertEqual(s.device.snapshot(), original)

    def test_interface_help_completes_the_short_names_used_in_the_lessons(self):
        for target, syntax, setup, alias, extension in (
                ("huawei", "cisco", ("en", "conf t"), "GE0/0/", "0/0/"),
                ("cisco", "huawei", ("sys",), "Gi0/", "0/")):
            lab = Session(Simulator(target), syntax)
            self.addCleanup(lab.journal.close)
            run(lab, *setup)
            names = ["GigabitEthernet" + extension + str(n) for n in range(1, 5)]
            prefix = "int " + alias
            self.assertEqual(lab.run(prefix + "?").split(), names)
            self.assertEqual(lab.complete(prefix + "1"), names[:1])
            self.assertEqual(lab.ctx.view, "global")
            self.assertEqual(lab.device.trace, [])
            lab.run(prefix + "1")
            self.assertEqual(lab.ctx.target, names[0])

    def test_invalid_broadcast_address_does_not_create_a_plan_or_mutate_the_lab(self):
        for vendor, syntax, commands, mask in (
                ("huawei", "cisco", ("en", "conf t", "int GE0/0/3"), "255.255.255.255"),
                ("cisco", "huawei", ("system-view", "interface Gi0/3"), "31")):
            s = Session(Simulator(vendor), syntax)
            self.addCleanup(s.journal.close)
            run(s, *commands)
            before = s.device.snapshot()
            with self.assertRaisesRegex(Error, "E1003"):
                s.run(f"ip address 255.255.255.255 {mask}")
            self.assertEqual(s.device.snapshot(), before)
            self.assertFalse(s.device.trace)
            self.assertIsNone(s.pending)
            self.assertFalse(s.undos)

    def test_bidirectional(self):
        a, b = Session(Simulator("huawei"), "cisco"), Session(Simulator("cisco"), "huawei")
        run(a, "en", "conf t", "vlan 55", "name Students", "exit", "int GE0/0/1",
            "sw mode access", "sw acc vlan 55", "description Lab", "end")
        run(b, "sys", "vlan 55", "name Students", "quit", "int Gi0/1",
            "port link-type access", "port default vlan 55", "description Lab", "return")
        for s in a, b:
            state = s.device.snapshot()
            self.assertEqual(state.vlans[55], "Students")
            p = next(iter(state.ports.values()))
            self.assertEqual((p.mode, p.access_vlan, p.description), ("access", 55, "Lab"))
            self.assertIn("SIM", s.run(":verify"))
        self.assertIn("GigabitEthernet0/0/1", a.run("show vlan"))
        self.assertIn("GigabitEthernet0/1", b.run("display vlan"))

    def test_switch_context(self):
        s = Session(Simulator("cisco"))
        run(s, "en", "conf t", "int gi0/1", ":syntax huawei")
        self.assertEqual(s.prompt(), "<Switch>")
        self.assertFalse(s.ctx.target)
        self.assertEqual(s.device.view, "priv")
        with self.assertRaisesRegex(Error, "E1002"):
            s.run("shutdown")

    def test_do_show_stays_in_configuration_view(self):
        s = Session(Simulator("huawei"), "cisco")
        run(s, "en", "conf t", "vlan 55")
        self.assertIn("55", s.run("do show vlan"))
        run(s, "exit", "int ge0/0/1")
        before = s.ctx
        self.assertIn("display ip interface brief", s.run("do sh ip int br"))
        self.assertEqual(s.ctx, before)
        self.assertIn("show", s.complete("do "))
        self.assertEqual(s.complete("do sh ip "), ["interface", "route"])
        with self.assertRaises(Error):
            s.run("do shutdown")
        self.assertIsNone(s.pending)
        self.assertTrue(s.device.state.ports[before.target].enabled)

    def test_mixed_language_credentials_never_enter_the_lab(self):
        for target, syntax, setup, query in (
            ("huawei", "cisco", ("en", "conf t", "int GE0/0/1"), "do show running-config"),
            ("cisco", "huawei", ("sys", "int Gi0/1"), "display current-configuration"),
        ):
            s = Session(Simulator(target), syntax)
            self.addCleanup(s.journal.close)
            run(s, *setup, "description 机柜东侧")
            state, trace = s.device.snapshot(), list(s.device.trace)
            for field in ("机柜token=", "机柜password ", "community值 ", "中文ｔｏｋｅｎ＝",
                          "token-lab 机柜token=", "机柜API_KEY="):
                with self.assertRaisesRegex(Error, "E7002") as caught:
                    s.run("desc " + field + "private-value")
                self.assertNotIn("private-value", caught.exception.d.render("en", "debug"))
            self.assertEqual(s.device.snapshot(), state)
            self.assertEqual(s.device.trace, trace)
            self.assertNotIn("private-value", s.run(":history"))
            self.assertIn("机柜东侧", s.run(query))

    def test_description_abbreviations_keep_the_exact_lab_exceptions(self):
        s = Session(Simulator("cisco"))
        self.addCleanup(s.journal.close)
        run(s, "en", "conf t", "int Gi0/1")
        for label in ("token-lab", "snmp-server-lab", "username-lab"):
            for cmd in ("desc", "descri", "descriptio", "description"):
                s.run(f"{cmd} {label}")
                self.assertIn(label, s.run("do show running-config"))
                with self.assertRaisesRegex(Error, "E7002"):
                    s.run(f"{cmd} {label} token=private-value")
        self.assertNotIn("private-value", s.run(":history"))

    def test_sensitive_values_stay_out_of_history_and_device(self):
        s = Session(Simulator("huawei"))
        run(s, "sys", "int ge0/0/1", "description username-lab")
        with self.assertRaisesRegex(Error, "E7002") as err:
            s.run("description password example-value")
        self.assertNotIn("example-value", err.exception.d.render("en", "debug"))
        self.assertNotIn("example-value", s.run(":history"))
        self.assertNotIn("example-value", s.run("display current-configuration"))
        self.assertEqual(s.device.state.ports[s.ctx.target].description, "username-lab")

    def test_snmp_label_is_allowed_but_credentials_remain_redacted(self):
        s = Session(Simulator("huawei"), "cisco")
        run(s, "en", "conf t", "int ge0/0/1", "description snmp-server-lab", ":verify")
        self.assertIn("description snmp-server-lab", s.run("do show running-config"))
        for command in (":diff", ":plan", "do show interfaces", ":raw"):
            self.assertIn("snmp-server-lab", s.run(command))
        for line in ("description snmp-server community example-value",
                     "description snmp-server-lab=example-value",
                     "description snmp-server-lab token=example-value",
                     "snmp-server community example-value"):
            with self.assertRaisesRegex(Error, "E7002") as err:
                s.run(line)
            self.assertNotIn("example-value", err.exception.d.render("en", "debug"))
        self.assertNotIn("example-value", s.run(":history"))
        self.assertEqual(s.device.snapshot().ports[s.ctx.target].description, "snmp-server-lab")

    def test_token_lab_is_an_exact_description_not_a_token_prefix(self):
        for target, syntax, setup, ports, config in (
            ("huawei", "cisco", ("en", "conf t", "int ge0/0/1"),
             "do show interfaces", "do show running-config"),
            ("cisco", "huawei", ("sys", "int gi0/1"), "display interface", "display current-configuration"),
        ):
            s = Session(Simulator(target), syntax)
            run(s, *setup, "description token-lab", ":verify")
            for command in (":plan", ":diff", ports, ":raw", config, ":history"):
                self.assertIn("token-lab", s.run(command))
            for value in ("token=example-value", "token example-value", "token-example-value",
                          "token-lab=example-value", "token-lab example-value",
                          "token-lab-example-value", "token-lab community example-value"):
                with self.assertRaisesRegex(Error, "E7002") as err:
                    s.run("description " + value)
                self.assertNotIn("example-value", err.exception.d.render("en", "debug"))
            self.assertNotIn("example-value", s.run(":history"))
            port = s.ctx.target
            self.assertEqual(s.device.snapshot().ports[port].description, "token-lab")
            s.run(":rollback")
            self.assertEqual(s.device.snapshot().ports[port].description, "")

    def test_confirm(self):
        s = Session(Simulator("huawei", trunk=True), "cisco")
        run(s, "en", "conf t", "int ge0/0/2", "sw tr al vlan 10,40")
        self.assertIn("20,30", s.run(":diff"))
        self.assertFalse(s.device.trace)
        with self.assertRaisesRegex(Error, "E7003"):
            s.run(":apply wrong")
        with self.assertRaisesRegex(Error, "E7003"):
            s.run(":syntax native")
        s.run(":apply " + s.code)
        self.assertEqual(s.device.snapshot().ports[s.ctx.target].allowed, {10, 40})
        s.run(":rollback")
        self.assertEqual(s.device.snapshot().ports["GigabitEthernet0/0/2"].allowed, {10, 20, 30})

    def test_dry_run(self):
        s = Session(Simulator("huawei"), "cisco", dry_run=True)
        before = s.device.snapshot()
        run(s, "en", "conf t", "vlan 45", "name Foo", "exit", "int ge0/0/1", "sw acc vlan 45")
        self.assertEqual(s.preview.ports[s.ctx.target].access_vlan, 45)
        self.assertEqual(s.device.snapshot(), before)
        self.assertFalse(s.device.trace)
        with self.assertRaisesRegex(Error, "E7001"):
            s.run(":rollback")

    def test_privilege(self):
        s = Session(Simulator("huawei", writable=False), "cisco")
        run(s, "en", "conf t")
        with self.assertRaisesRegex(Error, "E7001"):
            s.run("vlan 123")

    def test_no_silent_replacement(self):
        s = Session(Simulator("huawei"), "cisco")
        run(s, "en", "conf t", "int ge0/0/3")
        with self.assertRaisesRegex(Error, "E3001"):
            s.run("standby 1 ip 198.51.100.1")
        self.assertIn("VRRP", s.run(":alternative"))
        self.assertFalse(s.device.trace)
        self.assertIsNone(s.pending)

    def test_ip_route(self):
        for vendor in "cisco", "huawei":
            s = Session(Simulator(vendor), "huawei" if vendor == "cisco" else "cisco")
            if vendor == "cisco":
                run(s, "sys", "int gi0/3", "ip add 10.0.0.1 24", "quit",
                    "ip route-static 10.20.0.0 16 10.0.0.2")
            else:
                run(s, "en", "conf t", "int ge0/0/3", "ip add 10.0.0.1 255.255.255.0", "exit",
                    "ip route 10.20.0.0 255.255.0.0 10.0.0.2")
            self.assertEqual(s.device.state.routes, {("10.20.0.0/16", "10.0.0.2")})
            s.run(":rollback")
            self.assertFalse(s.device.state.routes)
        self.assertIn("最近一次", Session(Simulator("cisco")).run(":help"))
