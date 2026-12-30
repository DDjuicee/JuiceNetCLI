"""Loss and recovery of read-only sessions, with synthetic responses only."""
import io
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from juicenetcli.audit import Journal
from juicenetcli.errors import Error
from juicenetcli.main import main
from juicenetcli.model import Support
from juicenetcli.session import Session
from juicenetcli.simulator import Simulator
from juicenetcli.ssh import OpenSSH, Remote
from juicenetcli.terminal import Workspace

IOS = "Cisco IOS XE Software, Version 17.9.1\nModel Number : C9200L"
VRP = "VRP (R) software, Version 5.0\nHuawei S5700 uptime is 1 day"


class Replies:
    host = "lab.example.invalid"

    def __init__(self, cisco=False):
        self.log = []
        self.table = {
            "show version": IOS if cisco else Error("E5002"),
            "display version": VRP,
            "show ip interface brief": "Gi0/1 unassigned YES unset up up",
            "display ip interface brief": "GE0/0/1 unassigned up up",
            "show running-config": "hostname OLD",
            "display current-configuration": "sysname OLD",
        }

    def query(self, command):
        self.log.append(command)
        reply = self.table[command]
        if isinstance(reply, BaseException):
            raise reply
        return reply


class ReconnectTests(unittest.TestCase):
    def setUp(self):
        self.transport = Replies()
        self.journal = Journal()
        self.addCleanup(self.journal.close)
        self.session = Session(Remote(self.transport), "cisco", journal=self.journal)
        self.workspace = Workspace(self.session)
        self.send = self.workspace.send

    def drop(self):
        self.transport.table["display interface"] = Error("E2001")
        with self.assertRaisesRegex(Error, "E2001") as caught:
            self.send("do show interfaces" if self.session.ctx.view == "global" else "show interfaces")
        self.assertIn(":reconnect", caught.exception.d.render())
        self.assertEqual(self.transport.log.count("display interface"), 1)
        self.transport.log.clear()

    def test_original_diagnostic_survives_profile_expiry_only_for_the_failed_read(self):
        self.transport.table["display interface"] = Error("E2001")
        with self.assertRaisesRegex(Error, "E2001") as caught:
            self.send("show interfaces")
        diagnostic = caught.exception.d
        self.assertEqual((diagnostic.target_vendor, diagnostic.target_model, diagnostic.target_os_version),
                         ("huawei", "S5700", "VRP Version 5.0"))
        self.assertEqual(self.session.profile.model, "unknown")
        with self.assertRaisesRegex(Error, "E2003") as offline:
            self.send("show version")
        self.assertEqual(offline.exception.d.target_model, "unknown")

    def test_no_implicit_switch_and_no_cached_output_after_timeout(self):
        self.send(":new huawei")
        self.send(":use 1")
        self.send("enable")
        self.send("configure terminal")
        self.assertIn("OLD", self.send("hostname FUTURE"))
        self.assertIn("GE0/0/1", self.send("do show ip interface brief"))
        self.drop()
        self.assertIs(self.workspace.current, self.session)
        self.assertIn("OFFLINE", self.send(":sessions"))
        self.assertIn(":reconnect", self.send(":device info"))
        self.assertNotIn("OLD", self.session.prompt())
        self.assertNotIn("S5700", self.send(":device info"))
        self.assertEqual(self.send(":raw"), "∅")
        self.assertEqual(self.send(":plan"), "∅")
        self.assertEqual(self.session.ctx.view, "user")
        self.assertFalse(self.session.device.snapshot().ports)
        self.assertFalse(self.session.device.brief_rows)
        self.assertEqual(set(self.session.profile.features.values()), {Support.UNKNOWN})
        self.assertEqual(self.session.complete(":rec"), [":reconnect"])
        self.assertFalse(self.session.complete("show"))
        for command in ("enable", "show version", "show interfaces"):
            with self.assertRaisesRegex(Error, "E2003"):
                self.send(command)
        self.assertEqual(self.transport.log, [])
        self.send(":use 2")
        self.assertTrue(self.workspace.current.device.simulation)
        self.send(":use 1")
        self.send(":disconnect")
        self.assertEqual(list(self.workspace.sessions), [2])

    def test_reconnect_refreshes_only_allowed_reads_and_preserves_user_settings(self):
        self.send(":errors brief")
        self.send(":lang en")
        self.drop()
        self.transport.table.update({"display current-configuration": "sysname NEW",
                                     "display ip interface brief": "GE0/0/5 unassigned up up"})
        result = self.send(":reconnect")
        self.assertIn("NEW", result)
        self.assertIn("SSH READ-ONLY", result)
        self.assertEqual(self.transport.log, ["display version", "display ip interface brief",
                                              "display current-configuration"])
        self.assertEqual((self.session.lang, self.session.errors, self.session.ctx.syntax),
                         ("en", "brief", "cisco"))
        self.assertEqual(list(self.session.device.snapshot().ports), ["GE0/0/5"])
        self.assertFalse(self.session.profile.writable)
        self.assertTrue(self.session.dry_run)
        self.assertIn("reconnected", self.send(":audit"))
        self.transport.log.clear()
        self.send("enable")
        self.send("configure terminal")
        with self.assertRaisesRegex(Error, "E3003"):
            self.send("vlan 25")
        self.assertFalse(self.transport.log)

    def test_changed_or_unknown_identity_stops_before_other_probes(self):
        self.drop()
        for reply in (IOS, VRP.replace("5700", "5720"), VRP.replace("5.0", "6.0"),
                      VRP.replace("5.0", "5.0SPC100"), VRP.replace("5.0", "5.0/ALT"),
                      "VRP (R) software, Version 5.0", "unrecognized"):
            self.transport.table["display version"] = reply
            with self.assertRaisesRegex(Error, "E2005"):
                self.send(":reconnect")
            self.assertEqual(self.transport.log, ["display version"])
            self.transport.log.clear()
            self.assertFalse(self.session.device.connected)
            self.assertNotIn("OLD", self.send(":device info"))
        self.transport.table["display version"] = VRP
        self.assertIn("SSH READ-ONLY", self.send(":reconnect"))

    def test_quidway_switch_reconnect_rechecks_the_model_suffix_before_any_other_read(self):
        source = ("VRP (R) software, Version 5.130 (S5700 V200R009C01)\n"
                  "Quidway S5700-28C-HI Routing Switch uptime is 2 hours")
        self.transport.table["display version"] = source
        device = Remote(self.transport)
        self.assertEqual(device.profile.model, "S5700-28C-HI")
        self.transport.table["display interface"] = Error("E2001")
        with self.assertRaisesRegex(Error, "E2001"):
            device.read("ports")
        self.transport.log.clear()
        self.transport.table["display version"] = source.replace("-HI", "-SI")
        with self.assertRaisesRegex(Error, "E2005"):
            device.reconnect()
        self.assertEqual(self.transport.log, ["display version"])
        self.assertFalse(device.connected)
        self.transport.table["display version"] = source.replace("2 hours", "3 hours")
        self.assertEqual(device.reconnect().profile.model, "S5700-28C-HI")

    def test_live_version_change_stops_the_session(self):
        self.send("show ip interface brief")
        self.transport.table["display version"] = IOS
        with self.assertRaisesRegex(Error, "E2005"):
            self.send("show version")
        self.assertIn("OFFLINE", self.session.prompt())
        self.assertFalse(self.session.device.snapshot().ports)
        self.assertEqual(self.send(":raw"), "∅")

    def test_partial_reconnect_never_publishes_an_intermediate_snapshot(self):
        self.drop()
        self.transport.table["display current-configuration"] = Error("E2003")
        with self.assertRaisesRegex(Error, "E2003"):
            self.send(":reconnect")
        self.assertFalse(self.session.device.snapshot().ports)
        self.assertFalse(self.session.device.connected)
        self.transport.table["display current-configuration"] = Error("E5002")
        self.transport.table["display ip interface brief"] = Error("E4002")
        result = self.send(":reconnect")
        self.assertIn("inventory UNKNOWN", result)
        self.assertNotIn("OLD", result)
        self.assertTrue(self.session.device.connected)
        self.assertEqual(self.session.profile.support("hostname"), Support.UNKNOWN)

    def test_identity_probe_cannot_bypass_host_key_or_authentication_errors(self):
        self.drop()
        for code in ("E2004", "E2002", "E2001", "E5002", "E4002"):
            self.transport.table["display version"] = Error(code)
            with self.assertRaisesRegex(Error, code):
                self.send(":reconnect")
            self.assertEqual(self.transport.log, ["display version"])
            self.transport.log.clear()
            self.assertFalse(self.session.device.connected)

    def test_same_target_and_key_checks_with_no_transport_fallback(self):
        ssh = OpenSSH("lab.example.invalid", port=2222, user="reader", timeout=7)

        def reply(text):
            return subprocess.CompletedProcess([], 0, text.encode(), b"")

        initial = [reply(IOS), reply("Gi0/1 unassigned YES unset up up"), reply("hostname OLD")]
        failed = subprocess.CompletedProcess([], 255, b"", b"Host key verification failed.")
        with patch("subprocess.run", side_effect=[*initial, failed, failed, *initial]) as child:
            session = Session(Remote(ssh), journal=self.journal)
            for command in ("show interfaces", ":reconnect"):
                with self.assertRaisesRegex(Error, "E2004"):
                    session.run(command)
                self.assertTrue(session.offline)
            self.assertIn("lab.example.invalid:2222", session.run(":device info"))
            self.assertIn("SSH READ-ONLY", session.run(":reconnect"))
            calls = [call.args[0] for call in child.call_args_list]
            self.assertEqual([args[-1] for args in calls[3:]], ["show interfaces", "show version",
                             "show version", "show ip interface brief", "show running-config"])
            for args in calls:
                self.assertEqual(args[:-1], ssh.args)
                self.assertIn("StrictHostKeyChecking=yes", args)
            self.assertIn("lab.example.invalid:2222", self.journal.devices())

    def test_unavailable_audit_cannot_silently_restore_connection(self):
        self.drop()
        with (
            patch.object(self.journal, "record", side_effect=[None, Error("E7004")]),
            self.assertRaisesRegex(Error, "E7004"),
        ):
            self.send(":reconnect")
        self.assertTrue(self.session.offline)
        self.assertFalse(self.session.device.snapshot().ports)
        self.assertEqual(self.send(":raw"), "∅")

    def test_interrupt_is_not_an_implicit_retry(self):
        self.transport.table["display interface"] = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.send("show interfaces")
        self.assertIn("OFFLINE", self.session.prompt())
        self.assertFalse(self.session.device.snapshot().ports)
        self.assertEqual(self.transport.log.count("display interface"), 1)

    def test_cisco_model_and_version_suffixes_stop_before_inventory(self):
        replies = Replies(cisco=True)
        session = Session(Remote(replies), journal=self.journal)
        replies.table["show interfaces"] = Error("E2001")
        with self.assertRaisesRegex(Error, "E2001"):
            session.run("show interfaces")
        for reply in (IOS + "/ALT", IOS + "@ALT\ncisco C9200L processor",
                      IOS + "\nModel Number : C9200L/ALT", IOS.replace("17.9.1", "17.9.1/ALT")):
            replies.table["show version"] = reply
            replies.log.clear()
            with self.assertRaisesRegex(Error, "E2005"):
                session.run(":reconnect")
            self.assertEqual(replies.log, ["show version"])
            self.assertTrue(session.offline)

    def test_cisco_reconnect_does_not_try_vrp(self):
        replies = Replies(cisco=True)
        session = Session(Remote(replies), "huawei", journal=self.journal)
        replies.table["show interfaces"] = Error("E2003")
        with self.assertRaisesRegex(Error, "E2003"):
            session.run("display interface")
        replies.log.clear()
        session.run(":reconnect")
        self.assertEqual(replies.log, ["show version", "show ip interface brief", "show running-config"])
        self.assertEqual(session.ctx.syntax, "huawei")
        self.assertFalse(session.profile.writable)

    def test_connected_and_simulated_sessions_do_not_reconnect(self):
        self.transport.log.clear()
        for s in (self.session, Session(Simulator("huawei"), journal=self.journal)):
            self.assertNotIn(":reconnect", s.complete(":rec"))
            with self.assertRaisesRegex(Error, "E1002"):
                s.run(":reconnect")
        self.assertFalse(self.transport.log)

    def test_scripts_stop_on_connection_loss_without_retry(self):
        self.transport.log.clear()
        self.transport.table["display interface"] = Error("E2003")
        with (
            patch("sys.argv", ["jncli", "connect", self.transport.host, "--ephemeral"]),
            patch("sys.stdin", io.StringIO("display interface\n:reconnect\ndisplay version\n")),
            patch("juicenetcli.ssh.OpenSSH.query", side_effect=self.transport.query),
            redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(main(), 1)
        self.assertEqual(self.transport.log.count("display version"), 1)
        self.assertEqual(self.transport.log[-1], "display interface")

    def test_missing_interface_clears_the_virtual_interface_prompt(self):
        for command in ("enable", "configure terminal", "interface GE0/0/1"):
            self.send(command)
        self.transport.table["display ip interface brief"] = "GE0/0/2 unassigned up up"
        self.send("do show ip interface brief")
        self.assertEqual(self.session.ctx.view, "global")
        self.assertFalse(self.session.ctx.target)
