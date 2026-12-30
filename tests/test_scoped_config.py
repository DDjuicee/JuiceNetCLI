"""Scoped configuration output must match an observed, unambiguous interface."""
import unittest

from juicenetcli.errors import Error
from juicenetcli.model import Context
from juicenetcli.parser import parse
from juicenetcli.session import Session
from juicenetcli.simulator import Simulator


class ScopedConfigTests(unittest.TestCase):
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
