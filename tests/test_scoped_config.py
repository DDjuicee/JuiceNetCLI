"""Scoped configuration output must match an observed, unambiguous interface."""
import unittest

from juicenetcli.errors import Error
from juicenetcli.model import ALL, Context
from juicenetcli.output import interface_view
from juicenetcli.parser import parse, vlan_set
from juicenetcli.session import Session
from juicenetcli.simulator import Simulator
from juicenetcli.ssh import filtered_interface


class ScopedConfigTests(unittest.TestCase):
    def test_scoped_view_round_trips_permitted_fields_instead_of_making_new_defaults(self):
        for target, syntax, prefix, port in (
                ("huawei", "cisco", "sh run int ", "Gi0/0/"),
                ("cisco", "huawei", "dis cur int ", "GE0/")):
            device = Simulator(target, trunk=True)
            session = Session(device, syntax)
            if syntax == "cisco":
                session.run("en")
            state = device.snapshot()
            for index in (1, 2, 3, 4):
                output = session.run(prefix + port + str(index))
                self.assertIn(":raw", output)
                actual = next(n for n in state.ports if n.endswith("/" + str(index)))
                self.assertIn("interface " + actual, output)
                self.assertEqual(device.snapshot(), state)
                if index == 1:
                    expected = "switchport access vlan 1" if syntax == "cisco" else "port default vlan 1"
                    self.assertIn(expected, output)
                elif index == 2:
                    self.assertIn("trunk", output)
                    self.assertIn("10,20,30" if syntax == "cisco" else "10 20 30", output)
                elif index == 3:
                    self.assertNotIn("ip address", output)
                    self.assertNotIn("shutdown", output)
                else:
                    self.assertIn("192.0.2.2", output)

    def test_translation_preserves_the_full_vlan_set_including_none_all_and_except(self):
        for value, expected in (("none", frozenset()), ("all", ALL),
                                ("except 1,3-7,4094", ALL - {1, 3, 4, 5, 6, 7, 4094}),
                                ("1,12,30-33,4094", {1, 12, 30, 31, 32, 33, 4094})):
            native = filtered_interface("interface Gi0/9\n switchport trunk allowed vlan " + value, "GE0/9")
            converted = interface_view(native, "cisco", "huawei")
            row = next(line for line in converted.splitlines() if "VLAN =" in line)
            actual = row.split("VLAN = ")[1].strip()
            self.assertEqual(vlan_set(actual, False) if actual != "∅" else set(), expected)
            self.assertNotIn("port trunk allow-pass vlan", converted)

    def test_projected_view_uses_observed_state_even_with_a_pending_candidate(self):
        session = Session(Simulator("cisco"), "huawei", dry_run=True, lang="en")
        session.run("system-view")
        session.run("interface Gi0/1")
        session.run("shutdown")
        displayed = session.run("dis cur int GE0/1")
        self.assertIn("SIM", displayed)
        self.assertIn("actual state", displayed)
        self.assertNotIn("shutdown", displayed)
        self.assertNotIn("shutdown", session.run(":raw"))
        self.assertTrue(session.device.snapshot().ports["GigabitEthernet0/1"].enabled)
        self.assertFalse(session.preview.ports["GigabitEthernet0/1"].enabled)

    def test_only_permitted_and_unambiguous_fields_can_be_translated(self):
        header = "[filtered / 仅显示白名单字段]\ninterface GE0/0/1\n"
        for field in (" description hidden", " ip address 192.0.2.0 24", " undo ip address", " interface GE0/1",
                      " port default vlan 10\n port default vlan 20"):
            self.assertIsNone(interface_view(header + field, "huawei", "cisco"))
        ios = " switchport trunk allowed vlan 10\n switchport trunk allowed vlan 20"
        self.assertIsNone(interface_view(header + ios, "cisco", "huawei"))

    def test_preserves_literal_identifier_across_abbreviations_views_and_split_number(self):
        for ctx, line, expected in (
                (Context("cisco", "priv"), "sh run int gi0/0/1", "gi0/0/1"),
                (Context("cisco", "interface"), "do show running-config interface Vlan 10", "Vlan10"),
                (Context("huawei"), "dis cur int GE 0/1", "GE0/1"),
                (Context("huawei", "global"), "display current-configuration interface LoopBack7", "LoopBack7")):
            op = parse(line, ctx)
            self.assertEqual((op.action, op.resource, op.target), ("query", "config", expected))
            self.assertEqual(parse(line, ctx).source, line)
        self.assertFalse(parse("sh run", Context("cisco", "priv")).target)

    def test_simulator_uses_the_observed_number_and_keeps_other_ports_out_of_raw(self):
        for vendor, syntax, query, target in (
                ("huawei", "cisco", "do sh run int gi0/0/2", "GigabitEthernet0/0/2"),
                ("cisco", "huawei", "dis cur int ge0/2", "GigabitEthernet0/2")):
            device = Simulator(vendor, trunk=True)
            session = Session(device, syntax)
            if syntax == "cisco":
                session.run("en")
                session.run("conf t")
            original, ctx = device.snapshot(), session.ctx
            out = session.run(query)
            self.assertEqual((device.snapshot(), session.ctx), (original, ctx))
            for text in (out, session.run(":raw")):
                self.assertIn("interface " + target, text)
                self.assertIn("trunk", text)
                self.assertNotIn("192.0.2.2", text)
                self.assertNotIn(target[:-1] + "1", text)
            with self.assertRaises(Error) as err:
                session.run(query.replace("2", "20"))
            self.assertEqual(err.exception.d.error_code, "E4002")
            self.assertEqual(session.run(":raw"), "∅")

    def test_scoped_help_completes_interface_and_never_guesses_a_slot(self):
        session = Session(Simulator("huawei"), "cisco")
        session.run("enable")
        self.assertIn("interface", session.complete("show running-config "))
        self.assertIn("GigabitEthernet0/0/1", session.complete("sh run int "))
        with self.assertRaises(Error):
            session.run("sh run int Gi0/1")
