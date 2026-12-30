"""Live views should fit an ordinary console without changing recorded data."""
import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from juicenetcli import output
from juicenetcli.output import Row, brief
from juicenetcli.session import Session
from juicenetcli.simulator import Simulator

ROWS = [
    Row("GE0/0/2", "unassigned", "*down", "down", "--"),
    Row("Vlanif14", "198.51.100.12/28", "up", "up(s)", "EXAMPLE"),
    Row("Lo20", "192.0.2.2/32", "up", "up", None),
]


class TableTests(unittest.TestCase):
    def render(self, rows, syntax, columns, selection=None, zh=True):
        with patch("juicenetcli.output._terminal_columns", return_value=columns):
            return output.display_brief(rows, syntax, selection, zh)

    def test_80_columns_keep_each_header_and_record_on_one_line(self):
        for syntax in ("cisco", "huawei"):
            for rows in (ROWS, [Row("Vlanif11", "unassigned", "down", "down")]):
                with self.subTest(syntax=syntax, rows=len(rows)):
                    fixed = brief(rows, syntax)
                    self.assertGreater(len(fixed.splitlines()[0]), 80)
                    narrow = self.render(rows, syntax, 80)
                    self.assertLess(max(map(len, narrow.splitlines())), 80)
                    self.assertEqual([s.split() for s in narrow.splitlines()], [s.split() for s in fixed.splitlines()])
                    self.assertEqual(len(narrow.splitlines()), len(rows) + 1)

    def test_wide_output_and_redirection_retain_the_previous_format_exactly(self):
        for syntax in ("cisco", "huawei"):
            fixed = brief(ROWS, syntax)
            for width in (None, 150):
                self.assertEqual(self.render(ROWS, syntax, width), fixed)
                selected = self.render(ROWS, syntax, width, ("exclude", "EXAMPLE"))
                self.assertEqual(selected.splitlines()[1:], [fixed.splitlines()[i] for i in (0, 1, 3)])
        with (redirect_stdout(io.StringIO()), patch("os.get_terminal_size") as size):
            self.assertEqual(output.display_brief(ROWS, "huawei"), brief(ROWS, "huawei"))
            size.assert_not_called()

    def test_width_is_read_per_query_and_unavailable_console_size_is_harmless(self):
        capture = io.StringIO()
        with (patch.object(sys, "stdout", capture), patch.object(capture, "isatty", return_value=True),
              patch.object(capture, "fileno", return_value=1),
              patch("os.get_terminal_size", side_effect=[os.terminal_size((80, 24)), os.terminal_size((160, 24)),
                                                         OSError(), os.terminal_size((0, 0))])):
            short = output.display_brief(ROWS, "cisco")
            self.assertLess(len(short.splitlines()[0]), 80)
            for _ in range(3):
                self.assertEqual(output.display_brief(ROWS, "cisco"), brief(ROWS, "cisco"))

    def test_compact_rows_keep_unknown_mask_admin_state_and_flags_together(self):
        rows = [Row("GigabitEthernet0/1", "192.0.2.1", "administratively down", "down"),
                Row("Vlan100", "unassigned", "up", "up")]
        text = self.render(rows, "huawei", 80)
        self.assertLess(max(map(len, text.splitlines())), 80)
        self.assertIn("192.0.2.1/?", text)
        self.assertIn("administratively down", text)
        self.assertNotIn("VPN", text)
        self.assertEqual(text.splitlines()[0].index("Physical"), text.splitlines()[1].index("administratively"))

    def test_filter_precedes_wrapping_and_no_interface_or_vpn_is_truncated(self):
        vpn = "EXAMPLE-VPN-" + "X" * 30
        rows = [Row("GigabitEthernet0/0/123.45", "192.0.2.77/27", "!down", "up(s)", vpn), *ROWS]
        text = self.render(rows, "huawei", 45, ("include", "192.0.2.77/27 !down up(s)"), zh=False)
        self.assertIn("local filter · include · 1/4", text)
        for marker in ("GigabitEthernet0/0/123.45", "192.0.2.77/27", "!down", "up(s)", vpn,
                       "IP Address/Mask", "Physical", "Protocol", "VPN"):
            self.assertIn(marker, text)
        for other in ROWS:
            self.assertNotIn(other.name, text)
        self.assertLess(max(map(len, text.splitlines())), 45)
        none = self.render(rows, "cisco", 80, ("include", "/27"))
        self.assertIn("0/4", none)
        self.assertIn("VPN (VRP)", none)
        self.assertEqual(len(none.splitlines()), 2)

    def test_east_asian_width_is_used_for_cell_padding(self):
        rows = [Row("Vlanif1", "unassigned", "up", "up", "测试网络" * 4)]
        text = self.render(rows, "huawei", 70)
        self.assertIn("测试网络" * 4, text)
        self.assertTrue(all(sum(2 if ord(c) > 127 else 1 for c in s) < 70 for s in text.splitlines()))

    def test_extremely_narrow_windows_preserve_whole_values_and_filter_counts(self):
        table = self.render(ROWS, "cisco", 14, ("include", "EXAMPLE"))
        for value in ("1/3", "IP-Address", "198.51.100.12", "Vlanif14", "up(s)", "EXAMPLE"):
            self.assertIn(value, table)
        self.assertNotIn("GE0/0/2", table)
        self.assertNotIn("/28", table)

    def test_simulation_keeps_native_raw_data_and_only_adapts_the_operator_view(self):
        session = Session(Simulator("huawei"), "cisco")
        self.addCleanup(session.journal.close)
        with patch("juicenetcli.output._terminal_columns", return_value=80):
            view = session.run("sh ip int br")
            raw = session.run(":raw")
        self.assertIn("IP-Address", view)
        self.assertLess(max(map(len, view.splitlines()[1:])), 80)
        self.assertIn("IP Address/Mask", raw)
        self.assertGreater(max(map(len, raw.splitlines())), 80)
        self.assertEqual(raw, session.run(":raw"))
