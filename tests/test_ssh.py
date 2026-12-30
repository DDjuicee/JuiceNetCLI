"""Synthetic transcripts only. Never contact a network."""
import io
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from juicenetcli.errors import Error
from juicenetcli.main import main
from juicenetcli.model import Support
from juicenetcli.output import parse_brief
from juicenetcli.session import Session
from juicenetcli.ssh import OpenSSH, Remote, filtered_config, identify
from juicenetcli.terminal import Workspace


class LabTransport:
    host = "lab.example.invalid"

    def __init__(self):
        self.log = []

    def query(self, command):
        self.log.append(command)
        if command == "show version":
            raise Error("E5002")
        return {"display version": "Huawei Versatile Routing Platform\nVRP (R) software, Version 5.0\n"
                                   "Huawei S5700 uptime is 1 day",
                "display current-configuration": "sysname LAB\n#",
                "display ip interface brief": "Interface IP Address/Mask Physical Protocol\n"
                                              "GE0/0/5 198.51.100.7/24 up up"}[command]


class SSHTests(unittest.TestCase):
    def test_checkpoint_commands_never_contact_an_ssh_device(self):
        transport = LabTransport()
        session = Session(Remote(transport))
        self.addCleanup(session.journal.close)
        transport.log.clear()
        self.assertFalse(session.complete(":check"))
        for cmd in (":checkpoint", ":checkpoint clear", ":restore preview", ":restore 000000"):
            with self.assertRaisesRegex(Error, "E7001"):
                session.run(cmd)
        self.assertFalse(transport.log)

    def test_no_gateway_assumptions_on_a_read_only_device(self):
        transport = LabTransport()
        session = Session(Remote(transport), "cisco")
        self.addCleanup(session.journal.close)
        transport.log.clear()
        for cmd in ("en", "conf t", "int GE0/0/5"):
            session.run(cmd)
        with self.assertRaisesRegex(Error, "E3003"):
            session.run("standby 1 ip 198.51.100.254")
        self.assertEqual(session.run(":alternative"), "∅")
        self.assertFalse(transport.log)

    def test_simulation_preview_never_queries_a_remote(self):
        transport = LabTransport()
        session = Session(Remote(transport), "cisco")
        self.addCleanup(session.journal.close)
        transport.log.clear()
        self.assertFalse(session.complete(":pre"))
        for cmd in (":preview", ":preview config", ":preview ports", ":route-impact"):
            with self.assertRaisesRegex(Error, "E1002"):
                session.run(cmd)
        self.assertFalse(transport.log)

    def test_new_lab_is_writable_without_changing_ssh_session(self):
        transport = LabTransport()
        ssh = Session(Remote(transport), "cisco", lang="en")
        workspace = Workspace(ssh)
        workspace.send(":errors brief")
        before = ssh.device.snapshot()
        transport.log.clear()

        for vendor in ("cisco", "huawei"):
            workspace.send(":new " + vendor)
            lab = workspace.current
            self.assertEqual((lab.mode, lab.profile.vendor), ("SIMULATION", vendor))
            self.assertEqual((lab.ctx.syntax, lab.lang, lab.errors), ("cisco", "en", "brief"))
            self.assertIs(lab.journal, ssh.journal)
            self.assertNotEqual(lab.id, ssh.id)
            self.assertNotIn(10, lab.device.snapshot().vlans)
            for line in ("enable", "configure terminal", "vlan 10", ":verify"):
                workspace.send(line)
            self.assertIn(10, lab.device.snapshot().vlans)
            workspace.send(":use 1")
            self.assertIs(workspace.current, ssh)
            self.assertEqual(ssh.mode, "SSH READ-ONLY")
            self.assertFalse(ssh.profile.writable)
            self.assertEqual(ssh.device.snapshot(), before)

        workspace.send("enable")
        workspace.send("configure terminal")
        with self.assertRaisesRegex(Error, "E3003"):
            workspace.send("vlan 10")
        self.assertFalse(transport.log)

    def test_connect_diagnostics_before_and_after_identification(self):
        timeout = subprocess.TimeoutExpired([], 5)
        version = subprocess.CompletedProcess(
            [], 0, b"Cisco IOS XE Software, Version 17.9.1\nModel Number : C9200L", b"")
        for replies, vendor, model in (([timeout], "UNKNOWN", "UNKNOWN"),
                                       ([version, timeout], "cisco", "C9200L")):
            err = io.StringIO()
            with (
                patch("sys.argv", ["jncli", "connect", "lab.example.invalid", "--syntax", "huawei",
                                   "--port", "2222", "--ephemeral"]),
                patch("subprocess.run", side_effect=replies),
                redirect_stdout(io.StringIO()), redirect_stderr(err)
            ):
                self.assertEqual(main(), 1)
            text = err.getvalue()
            for expected in ("E2001", "Huawei VRP", "connect", "transport", vendor, model,
                             "已确认", "可能原因"):
                self.assertIn(expected, text)
            self.assertEqual(text.count("lab.example.invalid:2222"), 1)

    def test_pagination_is_not_a_successful_read(self):
        ssh = OpenSSH("lab.example.invalid")
        result = subprocess.CompletedProcess([], 0, b"GE0/0/1 192.0.2.1/24 up up\n---- More ----", b"")
        with patch("subprocess.run", return_value=result), self.assertRaisesRegex(Error, "E4002"):
            ssh.query("display ip interface brief")

    def test_incomplete_markers_stop_ssh_once_without_answering_the_prompt(self):
        ssh = OpenSSH("lab.example.invalid")
        for suffix in (b"---- More ( Press 'Q' to break ) ----", b"--\x1b[7mMore\x1b[0m--",
                       b"Press any key to continue...", b"[output truncated]", b"\x00", b"\xff"):
            reply = subprocess.CompletedProcess([], 0, b"GE0/0/1 unassigned up up\n" + suffix, b"")
            with patch("subprocess.run", return_value=reply) as child, self.assertRaisesRegex(Error, "E4002"):
                ssh.query("display ip interface brief")
            child.assert_called_once()
            self.assertEqual(child.call_args.kwargs["stdin"], subprocess.DEVNULL)

    def test_device_names_containing_more_are_not_pagination(self):
        ssh = OpenSSH("lab.example.invalid")
        reply = subprocess.CompletedProcess([], 0, b"hostname branch-more-core\n", b"")
        with patch("subprocess.run", return_value=reply):
            self.assertEqual(ssh.query("show running-config"), "hostname branch-more-core")

    def test_paginated_identification_does_not_trigger_a_second_vendor_probe(self):
        reply = subprocess.CompletedProcess([], 0, b"Cisco IOS Software, Version 15.0\n--More--", b"")
        with patch("subprocess.run", return_value=reply) as child, self.assertRaisesRegex(Error, "E4002"):
            Remote(OpenSSH("lab.example.invalid"))
        child.assert_called_once()

    def test_timeout_with_a_pager_stays_a_timeout_without_echoing_partial_data(self):
        failure = subprocess.TimeoutExpired([], 7, output=b"private-value\n--\x1b[7mMore\x1b[0m--")
        with patch("subprocess.run", side_effect=failure) as child, self.assertRaisesRegex(Error, "E2001") as err:
            Remote(OpenSSH("lab.example.invalid"))
        child.assert_called_once()
        self.assertIn("分页", err.exception.d.render())
        self.assertNotIn("private-value", err.exception.d.render(mode="debug"))

    def test_failure_does_not_echo_free_text_from_a_device(self):
        reply = subprocess.CompletedProcess([], 0, b"% Invalid input private-value", b"")
        with patch("subprocess.run", return_value=reply), self.assertRaisesRegex(Error, "E5002") as raised:
            OpenSSH("lab.example.invalid").query("show version")
        self.assertNotIn("private-value", raised.exception.d.render(mode="debug"))

    def test_bad_live_page_clears_evidence_and_raw_cache(self):
        def reply(data):
            return subprocess.CompletedProcess([], 0, data.encode(), b"")

        version = reply("Cisco IOS XE Software, Version 17.9.1\nModel Number : C9200L")
        body = "Gi0/1 unassigned YES unset up up\n"
        data = [version, reply(body), reply("hostname Lab"), reply(body),
                reply(body + "Press any key to continue...\n")]
        with patch("subprocess.run", side_effect=data) as child:
            session = Session(Remote(OpenSSH("lab.example.invalid")))
            self.assertIn("Gi0/1", session.run("show ip interface brief"))
            with self.assertRaisesRegex(Error, "E4002"):
                session.run("show ip interface brief")
            self.assertEqual(session.run(":raw"), "∅")
            self.assertFalse(session.device.snapshot().ports)
            self.assertEqual(session.profile.support("brief"), Support.UNKNOWN)
            self.assertEqual(child.call_count, 5)

    def test_address_without_interface_marks_partial_inventory_unknown(self):
        device = Remote(LabTransport())
        session = Session(device, "cisco", strict_queries=True)
        self.addCleanup(session.journal.close)
        raw = "unassigned *down down --\nGE0/0/2 unassigned up up --"
        with (patch.object(device.transport, "query", return_value=raw),
              self.assertRaisesRegex(Error, "E4002")):
            session.run("show ip interface brief")
        self.assertEqual(device.profile.support("brief"), Support.UNKNOWN)
        self.assertEqual(list(device.snapshot().ports), ["GE0/0/2"])
        self.assertIn("*down", session.run(":raw"))

    def test_leading_interface_fragment_marks_live_inventory_incomplete(self):
        transport = LabTransport()
        remote = Remote(transport)
        raw = "GE0/0/\nGE0/0/2 unassigned up up"
        with patch.object(transport, "query", return_value=raw):
            remote.read("brief")
        self.assertIn("skipped 1", remote.inventory_warning)
        self.assertEqual(remote.profile.support("brief"), Support.UNKNOWN)
        self.assertEqual(list(remote.snapshot().ports), ["GE0/0/2"])

    def test_vrp_down_prefixes_preserve_physical_reasons_and_keep_read_only_queries_strict(self):
        device = Remote(LabTransport())
        session = Session(device, "cisco", strict_queries=True)
        self.addCleanup(session.journal.close)
        raw = ("Interface IP Address/Mask Physical Protocol VPN\n"
               "GE0/0/1 unassigned ^DOWN down --\nGE0/0/2 unassigned !down down LAB")
        with patch.object(device.transport, "query", return_value=raw):
            rendered = session.run("show ip interface brief")
        self.assertIn("^DOWN", rendered)
        self.assertIn("!down", rendered)
        self.assertEqual([row.physical for row in device.brief_rows], ["^DOWN", "!down"])
        self.assertEqual(device.profile.support("brief"), Support.YES)
        self.assertFalse(device.profile.writable)
        for bad in ("^up", "!up", "^!down", "!!down", "!down(s)", "down !down"):
            with self.subTest(bad=bad), patch.object(device.transport, "query",
                                                      return_value=raw.replace("^DOWN", bad)):
                with self.assertRaisesRegex(Error, "E4002"):
                    session.run("show ip interface brief")
                self.assertEqual(device.profile.support("brief"), Support.UNKNOWN)
                self.assertFalse(device.profile.writable)
        for flag in ("^down", "!down"):
            self.assertFalse(parse_brief(f"Gi0/1 unassigned YES unset {flag} down", "cisco"))
            self.assertFalse(parse_brief(f"Gi0/1 unassigned YES unset down {flag}", "cisco"))
            self.assertFalse(parse_brief(f"GE0/0/1 unassigned up {flag}", "huawei"))

    def test_vrp_counts_mark_partial_inventory_unknown_and_fail_script_queries(self):
        device = Remote(LabTransport())
        session = Session(device, "cisco")
        self.addCleanup(session.journal.close)
        raw = ("The number of interface that is UP in Physical is 1\n"
               "The number of interface that is DOWN in Physical is 0\n"
               "The number of interface that is UP in Protocol is 0\n"
               "The number of interface that is DOWN in Protocol is 1\n"
               "Interface IP Address/Mask Physical Protocol\nNULL0 unassigned up up(s)")
        with patch.object(device.transport, "query", return_value=raw):
            output = session.run("show ip interface brief")
            self.assertIn("E4002", output)
            self.assertIn("status_count_mismatch", output)
            self.assertIn("NULL0", output)
            self.assertEqual(device.profile.support("brief"), Support.UNKNOWN)
            session.strict_queries = True
            with self.assertRaisesRegex(Error, "E4002"):
                session.run("show ip interface brief")
        with patch.object(device.transport, "query", return_value=raw.replace("up(s)", "down")):
            session.run("show ip interface brief")
        self.assertEqual(device.profile.support("brief"), Support.YES)
        self.assertFalse(device.inventory_warning)

    def test_partial_brief_never_silently_looks_complete(self):
        t = LabTransport()
        d = Remote(t)
        s = Session(d, "cisco")
        partial = ("Interface IP Address/Mask Physical Protocol VPN\n"
                   "GE0/0/1 192.0.2.1/24 *down down --\n"
                   "GE0/0/2 192.0.2.2/24 up --\nGE0/0/3 unassigned up\n")
        with patch.object(t, "query", return_value=partial):
            out = s.run("show ip interface brief")
        self.assertIn("E4002", out)
        self.assertIn("GE0/0/1", out)
        self.assertIn("GE0/0/2", s.run(":raw"))
        self.assertEqual(set(d.snapshot().ports), {"GE0/0/1"})
        self.assertEqual(d.profile.support("brief"), Support.UNKNOWN)
        with patch.object(t, "query", side_effect=Error("E4002")), self.assertRaisesRegex(Error, "E4002"):
            s.run("show ip interface brief")
        self.assertFalse(d.snapshot().ports)
        self.assertEqual(s.run(":raw"), "∅")
        self.assertIn("UNKNOWN", s.summary())
        s.run("show ip interface brief")
        self.assertEqual(set(d.snapshot().ports), {"GE0/0/5"})
        self.assertEqual(d.profile.support("brief"), Support.YES)
        self.assertFalse(d.inventory_warning)

    def test_script_fails_on_partial_inventory_before_next_command(self):
        sample = "GE0/0/1 192.0.2.1/24 up up --\nGE0/0/2 unassigned up\n"
        calls = []
        transport = LabTransport()

        def reply(command):
            calls.append(command)
            if command == "display ip interface brief":
                return sample
            return transport.query(command)

        out, err = io.StringIO(), io.StringIO()
        with (
            patch("sys.argv", ["jncli", "connect", transport.host, "--ephemeral"]),
            patch("sys.stdin", io.StringIO("# saved query\n\ndisplay ip interface brief\ndisplay version\n")),
            patch.object(OpenSSH, "query", side_effect=reply),
            redirect_stdout(out), redirect_stderr(err),
        ):
            status = main()
        self.assertEqual(status, 1)
        self.assertIn("E4002", err.getvalue())
        self.assertIn("脚本第 3 行", err.getvalue())
        self.assertNotIn("192.0.2.1", err.getvalue())
        self.assertEqual(calls.count("display version"), 1)
        self.assertEqual(calls.count("display ip interface brief"), 2)

    def test_brief_rejects_shifted_rows_and_preserves_status_flags(self):
        raw = ("GE0/0/1 192.0.2.1/24 up up(s) VPN-A\n"
               "GE0/0/2 192.0.2.2/24 up VPN-B\n"
               "GE0/0/3 unassigned up\n"
               "GE0/0/4 192.0.2.4/44 up up\n")
        self.assertEqual([(r.name, r.protocol) for r in parse_brief(raw, "huawei")],
                         [("GE0/0/1", "up(s)")])
        self.assertFalse(parse_brief("Gi0/1 unassigned YES unset administratively down", "cisco"))
        self.assertFalse(parse_brief("Gi0/2 unassigned YES unset up up trailing", "cisco"))

    def test_numbered_interface_prefixes_survive_inventory_and_navigation(self):
        transport = LabTransport()
        device = Remote(transport)
        sample = ("Vlanif10 192.0.2.1/24 up up --\n"
                  "10GE1/0/1 unassigned up up --\n100GE1/0/2 unassigned down down --")
        session = Session(device)
        with patch.object(transport, "query", return_value=sample):
            self.assertIn("10GE1/0/1", session.run("display ip interface brief"))
        self.assertEqual(len(device.snapshot().ports), 3)
        session.run("system-view")
        session.run("interface 100GE1/0/2")
        self.assertEqual(session.ctx.target, "100GE1/0/2")
        with self.assertRaisesRegex(Error, "E3003"):
            session.run("shutdown")

    def test_truncated_trunk_declaration_invalidates_cached_configuration(self):
        device = Remote(LabTransport())
        device.read("config")
        self.assertEqual(device.snapshot().hostname, "LAB")
        sample = "sysname LAB\ninterface GE0/0/2\n undo port trunk allow-pass\n"
        with (patch.object(device.transport, "query", return_value=sample),
              self.assertRaisesRegex(Error, "E4002")):
            device.read("config")
        self.assertEqual(device.profile.support("hostname"), Support.UNKNOWN)
        self.assertEqual(device.snapshot().hostname, device.transport.host)

    def test_configuration_spacing_and_incomplete_boundary(self):
        remote = Remote(LabTransport())
        raw = "sysname   LAB\ninterface\tGE0/0/2\n port   link-type\t trunk\n description private-value"
        with patch.object(remote.transport, "query", return_value=raw):
            output = remote.read("config")
            self.assertIn("interface GE0/0/2\n port link-type trunk", output)
            self.assertNotIn("private-value", output)
            self.assertEqual(remote.snapshot().hostname, "LAB")
        with (
            patch.object(remote.transport, "query", return_value=raw + "\ninterface\n shutdown"),
            self.assertRaisesRegex(Error, "E4002"),
        ):
            remote.read("config")
        self.assertEqual(remote.profile.support("hostname"), Support.UNKNOWN)
        self.assertEqual(remote.snapshot().hostname, remote.transport.host)

    def test_only_explicit_boundaries_close_the_projected_interface(self):
        raw = ("hostname Lab\ninterface Vlan10\n description text\n ! comment\n\n shutdown\n!\n"
               "interface Vlan20\n ip address 192.0.2.1 24")
        self.assertIn("interface Vlan10\n shutdown\ninterface Vlan20", filtered_config(raw))
        with self.assertRaisesRegex(Error, "E4002"):
            filtered_config(raw + "\n #\n port default vlan 30")

    def test_config_addresses_and_banner_body(self):
        raw = filtered_config("hostname Lab\nbanner motd ^C\nhostname Fake\ninterface Vlan999\n^C\n"
                              "interface Vlan2\n ip address 192.0.2.1 255.255.255.0\n"
                              " ip address 198.51.100.1 24\n description sensitive\n")
        self.assertIn("hostname Lab", raw)
        self.assertIn("192.0.2.1 255.255.255.0", raw)
        self.assertIn("198.51.100.1 24", raw)
        self.assertNotIn("Fake", raw)
        self.assertNotIn("Vlan999", raw)
        self.assertNotIn("sensitive", raw)

    def test_banner_boundaries_precede_line_redaction_in_openssh(self):
        ssh = OpenSSH("lab.example.invalid")
        for body in (b"banner motd #password\nhostname FAKE\npassword#\n",
                     b"banner motd \x03\nhostname FAKE\n\x03\n"):
            result = subprocess.CompletedProcess([], 0, body + b"hostname ACTUAL\n", b"")
            with patch("subprocess.run", return_value=result):
                reply = filtered_config(ssh.query("show running-config"))
            self.assertNotIn("FAKE", reply)
            self.assertIn("hostname ACTUAL", reply)

    def test_missing_interface_clears_previous_ssh_preview_without_transport(self):
        transport = LabTransport()
        s = Session(Remote(transport), "cisco")
        self.addCleanup(s.journal.close)
        for cmd in ("en", "conf t", "hostname Lab2"):
            s.run(cmd)
        self.assertIn("Lab2", s.run(":plan"))
        before = transport.log.copy()
        with self.assertRaisesRegex(Error, "E3003"):
            s.run("interface GE0/0/99")
        self.assertEqual(s.run(":plan"), "∅")
        self.assertEqual(s.run(":diff"), "∅")
        self.assertEqual(transport.log, before)

    def test_parse_failure_clears_obsolete_remote_preview_without_a_query(self):
        transport = LabTransport()
        s = Session(Remote(transport), "cisco")
        self.addCleanup(s.journal.close)
        for cmd in ("en", "conf t", "hostname Lab2"):
            s.run(cmd)
        self.assertIn("Lab2", s.run(":plan"))
        before = transport.log.copy()
        with self.assertRaisesRegex(Error, "E1003"):
            s.run("vlan 5000")
        self.assertEqual(s.run(":plan"), "∅")
        self.assertEqual(transport.log, before)

    def test_unreliable_hostname_invalidates_preview(self):
        transport = LabTransport()
        session = Session(Remote(transport), "cisco")
        session.run("en")
        session.run("conf t")
        self.assertIn("LAB → New", session.run("hostname New"))
        with patch.object(transport, "query", return_value="sysname One\nsysname Two"):
            session.run("do show running-config")
            self.assertEqual(session.run(":plan"), "∅")
            with self.assertRaisesRegex(Error, "E3003"):
                session.run("hostname New")
        self.assertEqual(session.profile.support("hostname"), Support.UNKNOWN)
        self.assertEqual(session.device.snapshot().hostname, transport.host)
        self.assertFalse(session.profile.writable)

    def test_read_only_do_show_uses_only_target_query(self):
        t = LabTransport()
        s = Session(Remote(t), "cisco")
        s.run("en")
        s.run("conf t")
        t.log.clear()
        self.assertIn("GE0/0/5", s.run("do show ip interface brief"))
        for cmd in ("do configure terminal", "do show version | include foo", ":rollback preview"):
            with self.assertRaises(Error):
                s.run(cmd)
        self.assertEqual(t.log, ["display ip interface brief"])

    def test_simulated_label_exception_does_not_expose_ssh_output(self):
        transport = LabTransport()
        session = Session(Remote(transport), "cisco")
        for label in ("snmp-server-lab", "token-lab"):
            with patch.object(transport, "query", return_value="GE0/0/1 " + label):
                self.assertIn("[redacted]", session.run("show interfaces"))
            self.assertEqual(session.run(":raw"), "[redacted]")

    def test_strict(self):
        with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, b"OK", b"")) as call:
            ssh = OpenSSH("lab.example.invalid")
            self.assertEqual(ssh.query("show version"), "OK")
            args = call.call_args.args[0]
            self.assertIn("StrictHostKeyChecking=yes", args)
            self.assertIn("BatchMode=yes", args)
            self.assertFalse(call.call_args.kwargs["shell"])
            with self.assertRaisesRegex(Error, "E7002"):
                ssh.query("show version\nreboot")
            self.assertEqual(call.call_count, 1)

    def test_target_validation(self):
        for host in ("-oProxyCommand=x", "example/abc", "ab cd", "a:b", "u@foo"):
            with self.assertRaisesRegex(Error, "E1003"):
                OpenSSH(host)

    def test_failures(self):
        ssh = OpenSSH("lab.example.invalid")
        for msg, code in [(b"Host key verification failed.", "E2004"), (b"Permission denied", "E2002"),
                          (b"Connection refused", "E2003")]:
            result = subprocess.CompletedProcess([], 255, b"", msg)
            with patch("subprocess.run", return_value=result), self.assertRaisesRegex(Error, code):
                ssh.query("show version")
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired([], 5)) as call:
            with self.assertRaisesRegex(Error, "E2001") as raised:
                ssh.query("show version")
            self.assertEqual(call.call_count, 1)
            rendered = raised.exception.d.render()
            self.assertIn("已确认", rendered)
            self.assertIn("可能原因", rendered)
            self.assertTrue(raised.exception.d.possible_causes)

    def test_no_simulated_privilege(self):
        t = LabTransport()
        d = Remote(t)
        self.assertEqual(d.profile.vendor, "huawei")
        self.assertEqual(d.profile.model, "S5700")
        self.assertEqual(d.snapshot().hostname, "LAB")
        self.assertEqual(d.profile.support("vlan"), Support.UNKNOWN)
        s = Session(d, "cisco")
        s.run("en")
        self.assertIn("198.51.100.7 ", s.run("show ip interface brief"))
        self.assertIn("/24", s.run(":raw"))
        s.run("conf t")
        self.assertIn("sysname East", s.run("hostname East"))
        with self.assertRaisesRegex(Error, "E3003"):
            s.run("vlan 10")
        s.run("int GE0/0/5")
        with self.assertRaisesRegex(Error, "E3003"):
            s.run("shutdown")
        self.assertFalse(d.profile.writable)
        self.assertTrue(all(x.startswith(("show ", "display ")) for x in t.log))

    def test_os_unknown(self):
        with self.assertRaisesRegex(Error, "E3003"):
            identify("unknown network software")
        p = identify("Cisco IOS XE Software, Version 17.9.1\nModel Number : C9200L")
        self.assertEqual((p.vendor, p.model, p.os_version), ("cisco", "C9200L", "IOS XE 17.9.1"))

    def test_identification_retains_significant_suffixes(self):
        vrp = "VRP (R) software, Version 5.0SPC100\nHuawei S5700 uptime is 1 day"
        self.assertEqual(identify(vrp).os_version, "VRP Version 5.0SPC100")
        ios = "Cisco IOS XE Software, Version 17.9.1\nModel Number : C9200L/ALT"
        self.assertEqual(identify(ios).model, "C9200L/ALT")
        self.assertEqual(identify(ios.replace("/ALT", "@ALT")).model, "unknown")
        product = vrp.replace("SPC100", " (S5700 V200R019C10SPC500/ALT)")
        self.assertTrue(identify(product).os_version.endswith(" unknown"))

    def test_vrp_switch_model_lines_require_an_independent_software_banner(self):
        for model, line in (
            ("S5700-28C-HI", "Quidway S5700-28C-HI Routing Switch"),
            ("S12708", "  HUAWEI\tS12708  Terabit Routing Switch"),
            ("S3328TP-EI", "quidway S3328TP-EI routing switch"),
            ("S5700", "S5700 Ethernet Switch"),
            ("AR2220", "Huawei AR2220 Router"),
        ):
            with self.subTest(model=model):
                text = line + " uptime is 1 hour"
                with self.assertRaisesRegex(Error, "E3003"):
                    identify(text)
                profile = identify("VRP (R) software, Version 5.130\n" + text)
                self.assertEqual((profile.vendor, profile.model), ("huawei", model))
        for line in ("Other S5700 Routing Switch", "Quidway S5700 Strange Switch",
                     "HUAWEI S12708 Terabit Router", "LOG: Quidway S5700 Routing Switch"):
            self.assertEqual(identify("VRP (R) software, Version 5.130\n" + line + " uptime").model, "unknown")

    def test_release_comes_from_the_identified_software(self):
        rom = "ROM: Version 12.1\n"
        ios = "Cisco IOS Software, LAB Software (LAB-TEST), Version 15.2(7)E, RELEASE SOFTWARE\n"
        xe = "Cisco IOS-XE Software, Version 17.09.04a\n"
        vrp = "VRP (R) software, Version 5.170 (S5700 V200R019C10SPC500)\nHuawei S5700 uptime is 1 day"
        self.assertEqual(identify(rom + ios).os_version, "IOS 15.2(7)E")
        self.assertEqual(identify(rom + ios + xe).os_version, "IOS XE 17.09.04a")
        self.assertEqual(identify(rom + vrp).os_version, "VRP V200R019C10SPC500")
        for reply in ("Cisco IOS Software", "Cisco IOS Software, Version unavailable",
                      "Huawei Versatile Routing Platform"):
            self.assertTrue(identify(rom + reply).os_version.endswith(" unknown"))

    def test_inventory_uses_the_declared_mask_and_vpn_columns(self):
        header = "Interface IP Address/Mask Physical Protocol VPN\n"
        for row in ("GE0/0/1 unassigned up up", "GE0/0/1 192.0.2.1 up up --",
                    "GE0/0/1 unassigned up up -- extra", "GE0/0/1 unassigned up up -- extra more"):
            self.assertFalse(parse_brief(header + row, "huawei"), row)
        self.assertFalse(parse_brief(header.replace(" VPN", "") + "GE0/0/1 unassigned up up --", "huawei"))

    def test_vpn_column_survives_both_display_syntaxes(self):
        device = Remote(LabTransport())
        session = Session(device, "cisco")
        self.addCleanup(session.journal.close)
        sample = ("Interface IP Address/Mask Physical Protocol VPN\n"
                  "GE0/0/1 unassigned *down down --\nGE0/0/2 192.0.2.1/24 up up(s) LAB")
        with patch.object(device.transport, "query", return_value=sample):
            ios = session.run("show ip interface brief")
            session.run(":syntax huawei")
            vrp = session.run("display ip interface brief")
        self.assertIn("VPN (VRP)", ios)
        self.assertIn("192.0.2.1/24", vrp)
        for report in (ios, vrp):
            self.assertEqual(report.splitlines()[-2].split()[-2:], ["down", "--"])
            self.assertEqual(report.splitlines()[-1].split()[-2:], ["up(s)", "LAB"])
        self.assertNotIn("VPN", session.run("display ip interface brief"))

    def test_shifted_header_invalidates_cached_ports_and_script_query(self):
        device = Remote(LabTransport())
        session = Session(device, "cisco", strict_queries=True)
        self.addCleanup(session.journal.close)
        self.assertTrue(device.snapshot().ports)
        sample = "Interface IP Address/Mask Protocol Physical\nGE0/0/1 192.0.2.1/24 up down"
        with (patch.object(device.transport, "query", return_value=sample),
              self.assertRaisesRegex(Error, "E4002")):
            session.run("show ip interface brief")
        self.assertEqual(device.profile.support("brief"), Support.UNKNOWN)
        self.assertFalse(device.snapshot().ports)
        self.assertIn("Protocol Physical", session.run(":raw"))

    def test_clipped_header_does_not_reuse_or_replace_cached_ports(self):
        device = Remote(LabTransport())
        session = Session(device, "cisco", strict_queries=True)
        self.addCleanup(session.journal.close)
        self.assertTrue(device.snapshot().ports)
        sample = "IP Address/Mask Protocol Physical VPN\nGE0/0/1 192.0.2.1/24 up down --"
        with (patch.object(device.transport, "query", return_value=sample),
              self.assertRaisesRegex(Error, "E4002")):
            session.run("show ip interface brief")
        self.assertFalse(device.snapshot().ports)
        self.assertEqual(device.profile.support("brief"), Support.UNKNOWN)
        self.assertIn("Protocol Physical", session.run(":raw"))

    def test_vpn_and_protocol_are_independent_fields(self):
        header = "Interface IP Address/Mask Physical Protocol VPN\n"
        rows = parse_brief(header + "GE0/0/1 unassigned up up --\nGE0/0/2 192.0.2.1/24 up up(s) LAB", "huawei")
        self.assertEqual([r.vpn for r in rows], ["--", "LAB"])
        self.assertIsNone(parse_brief("GE0/0/1 unassigned up up", "huawei")[0].vpn)

    def test_bad_vpn_column_invalidates_live_inventory(self):
        transport = LabTransport()
        device = Remote(transport)
        session = Session(device, strict_queries=True)
        sample = "Interface IP Address/Mask Physical Protocol VPN\nGE0/0/1 unassigned up up\n"
        with patch.object(transport, "query", return_value=sample), self.assertRaisesRegex(Error, "E4002"):
            session.run("display ip interface brief")
        self.assertEqual(device.profile.support("brief"), Support.UNKNOWN)
        self.assertFalse(device.snapshot().ports)
        self.assertFalse(device.profile.writable)

    def test_config_projection(self):
        raw = filtered_config("hostname Lab\ninterface Vlan2\nusername [sensitive]\n arbitrary data\n"
                              " port trunk allow-pass vlan 10 20\n port trunk pvid vlan 10")
        self.assertIn("interface Vlan2", raw)
        self.assertIn("port trunk allow-pass vlan 10 20", raw)
        self.assertIn("port trunk pvid vlan 10", raw)
        self.assertNotIn("sensitive", raw)
        self.assertNotIn("arbitrary", raw)

    def test_brief_vpn_column(self):
        rows = parse_brief("Interface IP Address/Mask Physical Protocol VPN\n"
                           "GE0/0/1 10.0.0.1/24 up up --\n", "huawei")
        self.assertEqual([(row.physical, row.protocol) for row in rows], [("up", "up")])
        cisco = parse_brief(
            "Interface IP-Address OK? Method Status Protocol\n"
            "GigabitEthernet0/1 unassigned YES unset administratively down down\n",
            "cisco")
        self.assertEqual(cisco[0].physical, "administratively down")
