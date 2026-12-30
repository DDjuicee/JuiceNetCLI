"""End-to-end CLI through OpenSSH argument construction with synthetic device replies only."""
import io
import json
import os
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from juicenetcli import __version__
from juicenetcli.errors import Error
from juicenetcli.main import main
from juicenetcli.model import Support
from juicenetcli.parser import QUERIES
from juicenetcli.session import Session
from juicenetcli.simulator import Simulator
from juicenetcli.ssh import Remote

FIXTURES = Path(__file__).parents[1] / "examples" / "replay"


def sample(vendor, key):
    return (FIXTURES / f"{vendor}-{key}.txt").read_text("utf8")


VRP_PORTS = """GigabitEthernet 0/0/7 current state : UP (ifindex: 14)
Line protocol current state : DOWN
Description: operator-private-a
  CPU-determined text 192.0.2.88
GigabitEthernet0/0/70 current state : DOWN
Line protocol current state : DOWN
Description: operator-private-b
Vlanif20 current state : UP
Line protocol current state : UP (spoofing)
  IP address 203.0.113.77
10GE1/0/5 current state : Administratively DOWN
Line protocol current state : DOWN"""

IOS_PORTS = """GigabitEthernet0/7 is down, line protocol is down (notconnect)
  Hardware is synthetic, address is 0000.0000.1234
  Description: operator-private-a
GigabitEthernet0/70 is up, line protocol is up (connected)
  Description: operator-private-b
Vlan20 is administratively down, line protocol is down
  Internet address is 192.0.2.44/24
Loopback55 is up, line protocol is up (spoofing)"""


class DirectedTransport:
    host = "edge.example.invalid"
    destination = "edge.example.invalid:22"

    def __init__(self, vendor):
        self.vendor = vendor
        self.commands = []
        self.version = sample(vendor, "version")
        self.fail = None

    def query(self, command):
        self.commands.append(command)
        if self.fail:
            raise Error(self.fail)
        native = QUERIES[self.vendor]
        if command == native["version"]:
            return self.version
        if command == native["brief"]:
            return sample(self.vendor, "brief")
        if command == native["config"]:
            return sample(self.vendor, "config")
        if command in native.values():
            return "Operational output"
        raise Error("E5002")


class DirectedSSHTests(unittest.TestCase):
    def cli(self, vendor, data, *, extra=(), status=0, banner=None, by_file=False, replies=None):
        device = DirectedTransport(vendor)
        calls = []

        def execute(argv, **kwargs):
            calls.append((argv, kwargs))
            text = device.query(argv[-1])
            if len(calls) == 1 and banner is not None:
                text = banner
            if replies and len(calls) in replies:
                text = replies[len(calls)]
            return subprocess.CompletedProcess(argv, 0, text.encode("utf8"), b"")

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            hosts = directory / "known hosts"
            hosts.write_text("", encoding="utf8")
            argv = ["jncli", "connect", device.host, "-u", "operator", "-p", "2222", "--target", vendor,
                    "--known-hosts", str(hosts), "--ephemeral", "--no-banner", "--basic-terminal", *extra]
            if by_file:
                path = directory / "commands.txt"
                path.write_text(data, encoding="utf-8-sig")
                argv.extend(("--file", str(path)))
                data = ""
            out, err = io.StringIO(), io.StringIO()
            with (patch.dict(os.environ, JNCLI_HOME=str(directory / "unused")),
                  patch("sys.argv", argv), patch("sys.stdin", io.StringIO(data)),
                  patch("juicenetcli.ssh.subprocess.run", side_effect=execute),
                  patch("socket.socket.connect") as network, patch("juicenetcli.simulator.Simulator.execute") as sim,
                  redirect_stdout(out), redirect_stderr(err)):
                self.assertEqual(main(), status, out.getvalue() + err.getvalue())
            network.assert_not_called()
            sim.assert_not_called()
            self.assertFalse((directory / "unused").exists())
            for args, options in calls:
                self.assertEqual(args[:4], ["ssh", "-F", "none", "-T"])
                self.assertIn("StrictHostKeyChecking=yes", args)
                self.assertIn("BatchMode=yes", args)
                self.assertIn("ClearAllForwardings=yes", args)
                self.assertIn("PreferredAuthentications=publickey", args)
                self.assertIn(f'UserKnownHostsFile="{hosts.resolve().as_posix()}"', args)
                self.assertEqual(args[args.index("-p") + 1], "2222")
                self.assertEqual(args[-4:-1], ["-l", "operator", device.host])
                self.assertIn(args[-1], QUERIES[vendor].values())
                self.assertIs(options["shell"], False)
                self.assertIs(options["stdin"], subprocess.DEVNULL)
        return device.commands, out.getvalue(), err.getvalue()

    def batch(self, vendor, *commands, options=(), **kwargs):
        extra = [*options]
        for line in commands:
            extra.extend(("-c", line))
        return self.cli(vendor, "private-value\n", extra=extra, **kwargs)

    def test_one_shot_uses_the_version_probe_once_and_never_reads_stdin_or_enters_shell(self):
        with patch("juicenetcli.main.shell") as loop:
            log, out, err = self.batch("huawei", "sh ver", "sh ip int br", "show vlan", "sh ip ro")
        self.assertEqual(log, ["display version", "display ip interface brief", "display vlan",
                               "display ip routing-table"])
        self.assertEqual(err, "")
        self.assertIn("VRP (R) software", out)
        self.assertIn("IP-Address", out)
        self.assertIn("198.51.100.1", out)
        for text in ("198.51.100.1/24", "private-value", ":help", ":plan"):
            self.assertNotIn(text, out)
        loop.assert_not_called()

    def test_reverse_one_shot_converts_the_table_and_preserves_unknowns(self):
        log, out, err = self.batch("cisco", "dis ip int br", "disp int", "dis ver", "dis ip rou",
                                   options=("--lang", "en"))
        self.assertEqual(log, ["show version", "show ip interface brief", "show interfaces",
                               "show version", "show ip route"])
        self.assertIn("IP Address/Mask", out)
        self.assertIn("192.0.2.1/?", out)
        self.assertIn("IOS XE", out)
        self.assertNotIn(":help", out)
        self.assertEqual(err, "")

    def test_one_shot_does_not_cache_a_second_version_or_reuse_a_probe_after_other_reads(self):
        for target, version, brief in (("cisco", "show version", "show ip interface brief"),
                                       ("huawei", "display version", "display ip interface brief")):
            log, _, _ = self.batch(target, version, version, brief, version, options=("--syntax", "native"))
            self.assertEqual(log, [version, version, brief, version])
            other = "huawei" if target == "cisco" else "cisco"
            log, out, err = self.batch(target, brief, version, brief, options=("--syntax", target),
                                       replies={3: sample(other, "version")}, status=1)
            self.assertEqual(log, [version, brief, version])
            self.assertIn("E2005", err)
            self.assertIn("-c 2", err)
            self.assertEqual(out.count("Interface "), 1)

    def test_one_shot_requires_explicit_configuration_query_and_local_enable_for_cisco_input(self):
        log, out, _ = self.batch("huawei", "en", "sh run", "disable", "sh ver")
        self.assertEqual(log, ["display version", "display current-configuration", "display version"])
        self.assertIn("sysname EXAMPLE-VRP", out)
        self.assertNotIn("BANNER-ONLY", out)
        log, out, _ = self.batch("cisco", "dis cur")
        self.assertEqual(log, ["show version", "show running-config"])
        self.assertIn("hostname EXAMPLE-IOS", out)
        self.assertNotIn("BANNER-ONLY", out)

    def test_one_shot_validates_the_whole_list_before_connecting_or_opening_a_journal(self):
        commands = (
            ("sh ver", "conf t"), ("sh ver", "show running-config"), ("en", "conf t"), ("en",),
            ("sh ver", "sh ver\nsh ver"), ("sh ver", "display version"), ("sh ver", "sh v"),
            ("sh ver", "show version | private-value"), ("sh ver", "sh ver; sh ver"),
            ("sh ver", ":syntax huawei"), ("sh ver", ":exit"), ("sh ver", "show ?"),
            ("sh ver", "password private-value"), ("sh ver", "show\u00a0version"),
            ("sh ver", ""), ("sh ver", " " * 1025 + "sh ver"),
        )
        for batch in commands:
            with (self.subTest(case=batch), patch("juicenetcli.ssh.OpenSSH") as ssh,
                  patch("juicenetcli.main.Journal") as journal):
                log, out, err = self.batch("huawei", *batch, status=1)
                self.assertEqual(log, [])
                self.assertEqual(out, "")
                self.assertIn("-c " + str(len(batch)), err)
                self.assertNotIn("private-value", err)
                ssh.assert_not_called()
                journal.assert_not_called()

    def test_one_shot_target_and_file_conflicts_are_rejected_before_io(self):
        for options in ([], ["--target", "cisco", "--file", "absent.txt"],
                        ["--file", "absent.txt", "--target", "cisco"]):
            argv = ["jncli", "connect", "edge.example.invalid", "--command", "dis ver", *options]
            with (self.subTest(options=options), patch("sys.argv", argv),
                  patch("juicenetcli.ssh.OpenSSH") as ssh, patch("juicenetcli.main.Journal") as journal,
                  redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as stop):
                main()
            self.assertEqual(stop.exception.code, 2)
            self.assertIn("--file" if options else "--target", err.getvalue())
            ssh.assert_not_called()
            journal.assert_not_called()

    def test_one_shot_stops_at_a_rejection_without_partial_table_or_remaining_queries(self):
        for reply, code in (("Error: Permission denied", "E5002"), ("---- More ----", "E4002"),
                            ("not an interface table", "E4002")):
            log, out, err = self.batch("huawei", "sh ver", "sh ip int br", "sh int",
                                       replies={2: reply}, status=1)
            self.assertEqual(log, ["display version", "display ip interface brief"])
            self.assertIn("-c 2", err)
            self.assertIn(code, err)
            self.assertNotIn("IP-Address", out)
            self.assertNotIn("not an interface table", out + err)

    def test_one_shot_probe_failure_stops_before_the_first_requested_read(self):
        log, out, err = self.batch("cisco", "dis ip int br", banner=sample("huawei", "version"), status=1)
        self.assertEqual(log, ["show version"])
        self.assertEqual(out, "")
        self.assertIn("E2005", err)

    def test_link_overview_uses_only_the_existing_interface_command_in_both_directions(self):
        cases = (
            ("huawei", ("en", "sh int status"), VRP_PORTS, ("Port", "Status", "Protocol", "ifindex", "14")),
            ("cisco", ("dis int br",), IOS_PORTS, ("Interface", "PHY", "Protocol", "Reason", "notconnect")),
        )
        for vendor, commands, response, expected in cases:
            with self.subTest(target=vendor):
                wire, out, err = self.batch(vendor, *commands, replies={2: response})
                self.assertEqual(wire, [QUERIES[vendor]["version"], QUERIES[vendor]["ports"]])
                self.assertFalse(err)
                self.assertIn("状态摘录 · 4", out)
                for item in expected:
                    self.assertIn(item, out)
                for item in ("192.0.2.", "203.0.113.", "private", "Description", "Hardware", "Speed", "Duplex"):
                    self.assertNotIn(item, out)

    def test_link_overview_keeps_only_validated_state_headers_in_raw(self):
        device = DirectedTransport("huawei")
        session = Session(Remote(device, target="huawei"), "cisco", lang="en")
        self.addCleanup(session.journal.close)
        self.assertNotIn("status", session.complete("sh int "))
        with self.assertRaisesRegex(Error, "E1002"):
            session.run("sh int status")
        session.run("enable")
        self.assertIn("status", session.complete("sh int "))
        self.assertEqual(session.complete("sh int stat | inc"), ["include"])
        self.assertFalse(session.complete("sh int | inc"))
        self.assertEqual(device.commands, ["display version"])
        with patch.object(device, "query", return_value=VRP_PORTS) as wire:
            view = session.run("sh int stat | inc 10GE")
            self.assertIn("1/4", view)
            self.assertIn("administratively down", view)
            self.assertIn("10GE1/0/5", view)
            self.assertNotIn("GigabitEthernet", view)
            wire.assert_called_once_with("display interface")
        raw = session.run(":raw")
        self.assertEqual(raw.splitlines(), [s for s in VRP_PORTS.splitlines() if "current state" in s])
        self.assertNotIn("private", raw)
        self.assertFalse(session.device.snapshot().ports)
        self.assertEqual(session.profile.support("brief"), Support.UNKNOWN)

    def test_link_overview_does_not_use_query_reports_or_launch_arbitrary_variants(self):
        for target, commands in (("huawei", ("enable", "sh int stat")),
                                  ("cisco", ("dis int br",))):
            for extra in (("--json",), ("--verify-only", "--expect-file", str(self.reference_path(target)))):
                wire, out, err = self.batch(target, *commands, options=extra, status=1)
                self.assertFalse(wire)
                self.assertIn("E1003", err + out)
            for suffix in (" | other 1", " | inc down | exc up", " Gi0/1", " ; show version", " | inc $HOME"):
                tail = [*commands[:-1], commands[-1] + suffix]
                wire, out, err = self.batch(target, *tail, status=1)
                self.assertFalse(wire or out)
                self.assertIn("-c", err)

    def test_link_overview_filter_is_literal_even_when_it_resembles_a_pattern(self):
        wire, out, err = self.batch("cisco", "dis int br | inc .*", replies={2: IOS_PORTS})
        self.assertEqual(wire, ["show version", "show interfaces"])
        self.assertIn("include · 0/4", out)
        self.assertNotIn("Loopback", out)
        self.assertNotIn("GigabitEthernet", out)
        self.assertFalse(err)

    def test_link_overview_rejects_incomplete_or_ambiguous_tables_even_when_filtered_out(self):
        for response in (VRP_PORTS + "\nGE0/0/7 current state : UP\nLine protocol current state : UP",
                         VRP_PORTS + "\nGE0/0/8 current state : DOWN",
                         VRP_PORTS + "\nGE0/0/8",
                         VRP_PORTS + "\nGE0/0/8 current sta",
                         VRP_PORTS + "\nGE0/0/8 current state : UP\nLine protocol",
                         VRP_PORTS + "\n---- More ----", IOS_PORTS, "no usable state",
                         VRP_PORTS + "\nLine protocol current state : UP"):
            with self.subTest(ordinal=len(response)):
                log, out, err = self.batch("huawei", "enable", "sh int status | inc 10GE", "sh ver",
                                           replies={2: response}, status=1)
                self.assertEqual(log, ["display version", "display interface"])
                self.assertFalse(out)
                self.assertIn("E4002", err)
                self.assertNotIn("private", err)

    def test_link_overview_reversed_filter_and_admin_state_keep_protocol_separate(self):
        log, out, err = self.batch("cisco", "dis int brief | inc down", "dis int brief | exc up",
                                   replies={2: IOS_PORTS, 3: IOS_PORTS}, options=("--lang", "en"))
        self.assertEqual(log, ["show version", "show interfaces", "show interfaces"])
        self.assertFalse(err)
        self.assertEqual(out.count("2/4"), 2)
        self.assertEqual(out.count("Vlan20"), 2)
        self.assertEqual(out.count("*down"), 2)
        self.assertIn("notconnect", out)
        self.assertNotIn("Loopback55", out)
        self.assertNotIn("/70", out)

    def test_link_overview_never_turns_a_simulation_admin_state_into_a_link_observation(self):
        for vendor, syntax, command in (("huawei", "cisco", "sh int stat"), ("cisco", "huawei", "dis int br")):
            session = Session(Simulator(vendor), syntax)
            self.addCleanup(session.journal.close)
            if syntax == "cisco":
                session.run("enable")
            view = session.run(command)
            self.assertIn("SIM", view)
            self.assertIn("Admin", view)
            self.assertIn("Protocol", view)
            self.assertEqual(view.count("enabled"), 4)
            self.assertNotIn("connected", view)
            self.assertGreaterEqual(view.count("?"), 8)
            self.assertEqual(session.run(command + " | inc absent").count("0/4"), 1)
            self.assertFalse(session.device.trace)

    def test_scoped_port_status_uses_no_arbitrary_text_or_interface_name_on_the_wire(self):
        cases = [
            ("huawei", "show interfaces Gi0/0/7", VRP_PORTS, "GigabitEthernet0/0/7 is up, line protocol is down"),
            ("huawei", "sh int gig 0/0/7", VRP_PORTS, "GigabitEthernet0/0/7 is up, line protocol is down"),
            ("huawei", "sh int Vlan20", VRP_PORTS, "Vlanif20 is up, line protocol is up (spoofing)"),
            ("huawei", "sh int 10GE1/0/5", VRP_PORTS, "10GE1/0/5 is administratively down, line protocol is down"),
            ("cisco", "display interface GE 0/7", IOS_PORTS, "GigabitEthernet0/7 current state : DOWN"),
            ("cisco", "dis int Vlanif20", IOS_PORTS, "Vlan20 current state : Administratively DOWN"),
            ("cisco", "dis int Lo55", IOS_PORTS, "Loopback55 current state : UP"),
        ]
        for target, command, response, status in cases:
            with self.subTest(target=target, command=command):
                log, out, err = self.batch(target, command, replies={2: response})
                self.assertEqual(log, [QUERIES[target]["version"], QUERIES[target]["ports"]])
                self.assertFalse(err)
                self.assertIn(status, out)
                self.assertIn("单接口状态", out)
                if target == "cisco":
                    self.assertIn("Line protocol current state", out)
                for secret in ("private", "192.0.2.", "203.0.113.", "0000.0000", "/70 ", "Description"):
                    self.assertNotIn(secret, out + err)

    def test_scoped_port_status_retains_only_native_status_lines_in_raw(self):
        for target, syntax, command, response, expected in (
            ("huawei", "cisco", "sh int Gi0/0/7", VRP_PORTS, "\n".join(VRP_PORTS.splitlines()[:2])),
            ("cisco", "huawei", "dis int GE0/7", IOS_PORTS, IOS_PORTS.splitlines()[0]),
        ):
            with self.subTest(target=target):
                transport = DirectedTransport(target)
                session = Session(Remote(transport, target=target), syntax, lang="en")
                self.addCleanup(session.journal.close)
                with patch.object(transport, "query", return_value=response) as wire:
                    result = session.run(command)
                self.assertIn("one interface", result)
                self.assertIn("ifindex: 14" if target == "huawei" else "notconnect", result)
                self.assertEqual(session.run(":raw"), expected)
                self.assertFalse(session.device.snapshot().ports)
                self.assertEqual(session.profile.support("ports"), Support.YES)
                wire.assert_called_once_with(QUERIES[target]["ports"])
                session.run(":syntax native")
                with patch.object(transport, "query", return_value=response):
                    native = session.run(QUERIES[target]["ports"] + " " + command.split()[-1])
                self.assertIn(expected, native)
                self.assertNotIn("private", native)
                self.assertNotIn("/70 ", native)

    def test_scoped_port_status_rejects_ambiguous_or_incomplete_headers_and_clears_previous_raw(self):
        first, second = VRP_PORTS.splitlines()[:2]
        ios = IOS_PORTS.splitlines()[0]
        cases = [
            ("huawei", "sh int Gi0/7", VRP_PORTS),
            ("huawei", "sh int Gi0/0/7.2", VRP_PORTS),
            ("huawei", "sh int Gi0/0/7", VRP_PORTS + "\nGE0/0/7 current state : UP\n" + second),
            ("huawei", "sh int Gi0/0/7", first),
            ("huawei", "sh int Gi0/0/7", first + "\nDescription: private\n" + second),
            ("huawei", "sh int Gi0/0/7", first + "\n" + second + "\n" + second),
            ("huawei", "sh int Gi0/0/7", first + "\nLine protocol current state : UNKNOWN"),
            ("huawei", "sh int Gi0/0/7", " " + first + "\n" + second),
            ("huawei", "sh int Gi0/0/7", first + "\n" + second + "\n" + ios),
            ("huawei", "sh int Gi0/0/7", "Description: " + first + "\n" + second),
            ("huawei", "sh int Gi0/0/7", VRP_PORTS + "\nGE0/0/7 current state : ?"),
            ("cisco", "dis int GE0/7", IOS_PORTS + "\nGi0/7 is up, line protocol is up"),
            ("cisco", "dis int GE0/7", "  " + ios),
            ("cisco", "dis int GE0/7", "GigabitEthernet0/7 is down"),
            ("cisco", "dis int GE0/7", "GigabitEthernet0/7 is administratively down, line protocol is up"),
            ("cisco", "dis int GE0/7", ios + " private-value"),
            ("cisco", "dis int GE0/7", ios.replace("notconnect", "private-value")),
            ("cisco", "dis int GE0/7", IOS_PORTS + "\nGi0/7 is incomplete"),
            ("cisco", "dis int GE0/7", ios + "\n--More--"),
        ]
        for n, (target, command, response) in enumerate(cases):
            with self.subTest(target=target, command=command, ordinal=n):
                log, out, err = self.batch(target, command, replies={2: response}, status=1)
                self.assertEqual(log, [QUERIES[target]["version"], QUERIES[target]["ports"]])
                self.assertFalse(out)
                self.assertIn("E4002", err)
                self.assertNotIn("private-value", err)
        transport = DirectedTransport("huawei")
        session = Session(Remote(transport, target="huawei"), "cisco")
        self.addCleanup(session.journal.close)
        with patch.object(transport, "query", side_effect=[VRP_PORTS, first]):
            session.run("sh int Gi0/0/7")
            self.assertIn("ifindex", session.run(":raw"))
            with self.assertRaisesRegex(Error, "E4002"):
                session.run("sh int Gi0/0/7")
            self.assertEqual(session.run(":raw"), "∅")
            self.assertEqual(session.profile.support("ports"), Support.UNKNOWN)

    def test_scoped_port_status_invalid_identifiers_reject_the_whole_batch_before_ssh(self):
        for target, version, phrase in (("huawei", "sh ver", "sh int"), ("cisco", "dis ver", "dis int")):
            for value in ("status" if target == "cisco" else "brief", "detail", "GE", "0/7",
                          "Gi0/7,Gi0/8", "GE0/0/", "GE0/1/2; save",
                          "GE0/7 | inc up", "GE00/7 range", "-oTest", "Gi0/7\nexit", "Gi０/7"):
                with self.subTest(target=target, value=value):
                    log, out, err = self.batch(target, version, phrase + " " + value, status=1)
                    self.assertFalse(log or out)
                    self.assertIn("-c 2", err)
            for options in (("--json",), ("--verify-only", "--expect-file", str(self.reference_path(target)))):
                log, out, err = self.batch(target, phrase + " GE0/7", options=options, status=1)
                self.assertFalse(log)
                self.assertIn("E1003", err + out)

    def test_scoped_port_status_help_and_local_views_do_not_read_without_an_explicit_query(self):
        transport = DirectedTransport("huawei")
        session = Session(Remote(transport, target="huawei"), "cisco")
        self.addCleanup(session.journal.close)
        self.assertIn("<cr>", session.complete("sh int "))
        self.assertIn("<type><number>", session.complete("sh int "))
        self.assertEqual(transport.commands, ["display version"])
        session.run("sh ip int br")
        self.assertIn("GE0/0/1", session.complete("sh int "))
        session.run("en")
        session.run("conf t")
        last = session.ctx
        self.assertIn("GE0/0/1", session.complete("do sh int "))
        with patch.object(transport, "query", return_value=VRP_PORTS) as wire:
            text = session.run("do sh int Gig0/0/7")
            self.assertIn("line protocol is down", text)
            self.assertEqual(session.ctx, last)
            wire.assert_called_once_with("display interface")
        self.assertEqual(transport.commands, ["display version", "display ip interface brief"])

    def test_port_status_keeps_simulation_scoped_without_inventing_link_status(self):
        for target, syntax, query, actual in (
            ("huawei", "cisco", "sh int Gi0/0/1", "GigabitEthernet0/0/1"),
            ("cisco", "huawei", "dis int GE0/1", "GigabitEthernet0/1"),
        ):
            with self.subTest(target=target):
                session = Session(Simulator(target), syntax)
                self.addCleanup(session.journal.close)
                before = session.device.snapshot()
                text = session.run(query)
                raw = session.run(":raw")
                for value in (text, raw):
                    self.assertIn(actual, value)
                    self.assertIn("enabled", value)
                    self.assertNotIn(actual[:-1] + "2", value)
                    self.assertNotIn("protocol", value.lower())
                self.assertIn("SIM", text)
                with self.assertRaisesRegex(Error, "E4002"):
                    session.run(query + "9")
                self.assertEqual(session.run(":raw"), "∅")
                self.assertEqual(session.device.snapshot(), before)
                self.assertFalse(session.device.trace)

    def test_scoped_config_sends_only_the_native_fixed_query_and_uses_the_real_port_name(self):
        cases = (("huawei", ("en", "sh run int VlAn 10"), "display current-configuration", "Vlanif10"),
                 ("cisco", ("dis cur int Vlanif10",), "show running-config", "Vlan10"))
        for target, inputs, native, name in cases:
            with self.subTest(vendor=target):
                log, out, err = self.batch(target, *inputs)
                self.assertEqual(log, [QUERIES[target]["version"], native])
                self.assertEqual(err, "")
                self.assertIn(native, out)
                self.assertIn("interface " + name, out)
                self.assertIn(" ip address ", out)
                for hidden in ("EXAMPLE-", "hostname ", "sysname ", "BANNER-ONLY", "Vlan999"):
                    self.assertNotIn(hidden, out)

    def test_scoped_filtered_config_never_returns_a_second_interface_even_in_raw(self):
        for target, query, port in (
                ("huawei", "enable\nshow running-config interface Gi0/0/1", "GE0/0/1"),
                ("cisco", "display current-configuration interface GigabitEthernet 0/1", "GigabitEthernet0/1")):
            config = ("banner motd ^C\ninterface " + port + "\n ip address 192.0.2.99 24\n^C\n"
                      "interface Loopback0\n ip address 192.0.2.2 32\n!\ninterface " + port + "\n"
                      " description private-value\n shutdown\n!\ninterface Loopback9\n ip address 192.0.2.9 32")
            log, out, err = self.cli(target, query + "\n:raw\n:exit\n", replies={2: config})
            self.assertEqual(log, [QUERIES[target]["version"], QUERIES[target]["config"]])
            self.assertEqual(out.count("interface " + port), 2)
            self.assertEqual(out.count(" shutdown"), 2)
            for hidden in ("Loopback", "192.0.2.", "private-value", "description"):
                self.assertNotIn(hidden, out + err)

    def test_scoped_config_does_not_guess_ports_or_silently_pick_one_of_two_aliases(self):
        for text in ("interface GigabitEthernet0/1\n shutdown", "interface GE0/0/10\n shutdown",
                     "interface GE0/0/1.1\n shutdown", "interface GE0/0/1\n shutdown\ninterface gi0/0/1",
                     "interface GE0/0/1\n shutdown\n#\ninterface GE0/0/1\n undo shutdown",
                     "interface GE0/0/1\n shutdown\n#\n interface GigabitEthernet0/0/1\n undo shutdown",
                     "interface GE0/0/1\n description hidden\n  shutdown",
                     "interface GE0/0/1\n shutdown\nrouter ospf 1\n shutdown",
                     "interface GE0/0/1\n shutdown\n#\n shutdown"):
            with self.subTest(config=text):
                log, out, err = self.batch("huawei", "en", "sh run int gi0/0/1", "sh ver",
                                           replies={2: text}, status=1)
                self.assertEqual(log, ["display version", "display current-configuration"])
                self.assertIn("E4002", err)
                self.assertEqual(out, "")

    def test_scoped_config_requires_privileged_view_and_one_literal_name_before_connect(self):
        for commands in [("sh run int Gi0/0/1",), ("en", "sh run int"), ("en", "sh run int Gi"),
                         ("en", "sh run int Gi0/0/1 extra"), ("en", "sh run int Gi0/0/1;shutdown"),
                         ("en", "sh run int Gi0/0/1 | inc down"), ("en", "sh run int Gi0/0/-1")]:
            with self.subTest(commands=commands):
                log, out, err = self.batch("huawei", *commands, status=1)
                self.assertEqual((log, out), ([], ""))
                self.assertIn("E100", err)
        log, report = self.inventory_json("cisco", "dis cur int Vlanif10", status=1)
        self.assertEqual(log, [])
        self.assertFalse(report["ok"])

    def test_scoped_config_error_clears_previous_raw_selection_and_hostname_proof(self):
        transport = DirectedTransport("huawei")
        remote = Remote(transport, target="huawei")
        session = Session(remote, "cisco")
        session.run("enable")
        self.assertIn("EXAMPLE-VRP", session.run("sh run"))
        self.assertIn("Vlanif10", session.run("sh run int Vlan10"))
        self.assertEqual(remote.profile.support("hostname"), Support.UNKNOWN)
        self.assertNotIn("EXAMPLE-VRP", session.run(":raw"))
        with self.assertRaises(Error):
            session.run("sh run int Vlan100")
        self.assertEqual(session.run(":raw"), "∅")

    def test_scoped_huawei_access_fields_follow_cisco_syntax_with_filtered_native_still_in_raw(self):
        config = ("sysname LAB\ninterface GE0/0/1\n port link-type access\n port default vlan 27\n"
                  " undo shutdown\n description private-value\n#\n")
        calls, out, err = self.batch("huawei", "enable", "sh run int Gi0/0/1", replies={2: config})
        self.assertEqual(calls, ["display version", "display current-configuration"])
        self.assertFalse(err)
        self.assertIn("interface GE0/0/1\n switchport mode access\n switchport access vlan 27\n no shutdown", out)
        self.assertIn("Huawei VRP → Cisco IOS", out)
        self.assertIn(":raw", out)
        self.assertNotIn("port default vlan", out)
        both = self.cli("huawei", "enable\nsh run int Gi0/0/1\n:raw\n:exit\n", replies={2: config})[1]
        self.assertEqual(both.count("port default vlan 27"), 1)
        self.assertEqual(both.count("switchport access vlan 27"), 1)
        self.assertNotIn("private-value", both)

    def test_scoped_cisco_fields_follow_vrp_without_renumbering_the_real_interface(self):
        config = ("interface GigabitEthernet0/1\n switchport mode access\n switchport access vlan 4094\n"
                  " no shutdown\n!\n")
        log, out, _ = self.batch("cisco", "dis cur int GE0/1", replies={2: config}, options=("--lang", "en"))
        self.assertEqual(log, ["show version", "show running-config"])
        self.assertIn("Cisco IOS → Huawei VRP", out)
        self.assertIn("interface GigabitEthernet0/1\n port link-type access\n port default vlan 4094\n undo shutdown", out)
        self.assertNotIn("switchport access", out)
        self.assertIn("read-only", out)

    def test_scoped_ip_masks_have_the_same_network_and_only_observed_fields_are_rendered(self):
        _, cisco, _ = self.batch("huawei", "en", "sh run int Vlan10")
        _, vrp, _ = self.batch("cisco", "dis cur int Vlanif10")
        self.assertIn("ip address 198.51.100.1 255.255.255.0", cisco)
        self.assertIn("ip address 192.0.2.1 24", vrp)
        for output in (cisco, vrp):
            self.assertNotIn("shutdown", output)
            self.assertNotIn("access", output)
        _, original, _ = self.batch("huawei", "dis cur int Vlanif10", options=("--syntax", "native"))
        self.assertIn("ip address 198.51.100.1 24", original)
        self.assertNotIn("→", original)

    def test_scoped_trunk_rendering_preserves_list_operations_without_claiming_egress_behavior(self):
        vrp = ("interface GE0/0/7\n port link-type trunk\n port trunk pvid vlan 20\n"
               " port trunk allow-pass vlan 20 to 23 100\n undo port trunk allow-pass vlan 1\n#")
        ios = ("interface Gi0/7\n switchport mode trunk\n switchport trunk native vlan 20\n"
               " switchport trunk allowed vlan 20-23,100\n switchport trunk allowed vlan add 200\n"
               " switchport trunk allowed vlan remove 100\n!")
        _, out, _ = self.batch("huawei", "en", "sh run int Gi0/0/7", replies={2: vrp})
        self.assertIn("switchport mode trunk", out)
        self.assertIn("switchport trunk allowed vlan add 20-23,100", out)
        self.assertIn("switchport trunk allowed vlan remove 1", out)
        self.assertIn("PVID 20", out)
        self.assertIn("Native VLAN ?", out)
        self.assertNotIn("switchport trunk native vlan 20", out)
        _, out, _ = self.batch("cisco", "dis cur int GE0/7", replies={2: ios})
        self.assertIn("port link-type trunk", out)
        self.assertIn("Native VLAN 20", out)
        self.assertIn("PVID ?", out)
        self.assertIn("VLAN = 20 to 23 100", out)
        self.assertNotIn("port trunk allow-pass vlan 20 to", out)
        self.assertIn(" port trunk allow-pass vlan 200", out)
        self.assertIn(" undo port trunk allow-pass vlan 100", out)

    def test_untranslatable_or_inconsistent_fields_fall_back_as_one_unit(self):
        for invalid in (" switchport mode access", " shutdown\n undo shutdown", " port link-type access"):
            config = "interface GE0/1\n port link-type trunk\n" + invalid + "\n#"
            _, output, _ = self.batch("huawei", "en", "sh run int Gi0/1", replies={2: config},
                                      options=("--lang", "en"))
            self.assertIn("untranslated", output)
            self.assertNotIn("switchport mode trunk", output)
            self.assertIn(" port link-type trunk", output)

    def test_ssh_vrp_keeps_the_software_number_separate_from_product_and_rom_versions(self):
        product = sample("huawei", "version").replace("5.0", "5.0130 (S5700 V200R009C01SPC012)")
        reply = "ROM: Version 12.1\n" + product + "BIOS Version 8.1\n"
        calls, report = self.inventory_json("huawei", "sh ver", "sh ip int br", banner=reply)
        self.assertEqual(calls, ["display version", "display ip interface brief"])
        self.assertEqual(report["device"]["os_version"], "VRP V200R009C01SPC012")
        self.assertEqual(report["device"]["vrp_software_version"], "5.0130")
        _, output, _ = self.cli("huawei", ":device info\n:exit\n", banner=reply)
        self.assertIn("VRP V200R009C01SPC012", output)
        self.assertIn("5.0130", output)
        self.assertNotIn("12.1", output)
        _, simple = self.inventory_json("huawei", "sh ver")
        self.assertEqual(simple["device"]["vrp_software_version"], "5.0")

    def test_ssh_vrp_preserves_version_only_suffixes_without_inventing_a_number(self):
        reply = sample("huawei", "version").replace("5.0", "5.0SPC100")
        _, report = self.inventory_json("huawei", "sh ver", banner=reply)
        self.assertEqual(report["device"]["os_version"], "VRP Version 5.0SPC100")
        self.assertIsNone(report["device"]["vrp_software_version"])
        reply = "Huawei Versatile Routing Platform V200R019C10\nHuawei S5700 uptime is 1 day"
        _, missing = self.inventory_json("huawei", "sh ver", banner=reply)
        self.assertIsNone(missing["device"]["vrp_software_version"])

    def test_ssh_vrp_legacy_banner_still_rejects_duplicate_tokens_and_broken_punctuation(self):
        for text in ("VRP (R) software, Version 5.0SPC100 Version 5.0SPC100",
                     "VRP (R) software Version 5.0SPC100"):
            reply = text + "\nHuawei S5700 uptime is 1 day"
            _, report = self.inventory_json("huawei", "sh ver", banner=reply, status=1)
            self.assertEqual(report["error"]["code"], "E2005")

    def test_ssh_vrp_refuses_two_software_lines_or_malformed_numbers_behind_the_same_product(self):
        product = sample("huawei", "version").replace("5.0", "5.130 (S5700 V200R009C01SPC012)")
        for broken in (product + product, product.replace("5.130", "5..13"), product.replace("5.130", "unknown"),
                       product + "VRP (R) software, Version 5.131\n"):
            with self.subTest(version=broken):
                log, report = self.inventory_json("huawei", "sh ip int br", status=1, banner=broken)
                self.assertEqual(log, ["display version"])
                self.assertEqual(report["error"], {"stage": "connect", "command_index": None, "code": "E2005"})

    def test_ssh_vrp_software_change_inside_batch_invalidates_every_previous_result(self):
        product = sample("huawei", "version").replace("5.0", "5.130 (S5700 V200R009C01SPC012)")
        for wrong in ("5.131", "5.13", "5.130.0"):
            log, report = self.inventory_json("huawei", "sh ver", "sh ip int br", "sh ver", "sh ip int br",
                                              banner=product, replies={3: product.replace("5.130", wrong)}, status=1)
            self.assertEqual(log, ["display version", "display ip interface brief", "display version"])
            self.assertEqual(report["error"], {"stage": "query", "command_index": 3, "code": "E2005"})
            self.assertIsNone(report["device"])
            self.assertEqual(report["results"], [])

    def test_ssh_vrp_reconnect_pins_original_software_even_after_the_profile_expires(self):
        baseline = sample("huawei", "version").replace("5.0", "5.130 (S5700 V200R009C01SPC012)")
        for target in ("huawei", None):
            transport = DirectedTransport("huawei")
            transport.version = baseline
            session = Session(Remote(transport, target=target), "cisco")
            self.addCleanup(session.journal.close)
            self.assertEqual(session.profile.vrp_software_version, "5.130")
            transport.version = baseline.replace("5.130", "5.131")
            with self.assertRaisesRegex(Error, "E2005"):
                session.run("sh ver")
            self.assertTrue(session.offline)
            self.assertIsNone(session.profile.vrp_software_version)
            self.assertNotIn("5.130", session.run(":device info"))
            missing = "Huawei Versatile Routing Platform V200R009C01SPC012\nHuawei S5700 uptime is 1 day"
            for wrong in (transport.version, missing):
                transport.version = wrong
                transport.commands.clear()
                with self.assertRaisesRegex(Error, "E2005"):
                    session.run(":reconnect")
                self.assertEqual(transport.commands, ["display version"])
                self.assertTrue(session.offline)
            transport.version = baseline
            session.run(":reconnect")
            self.assertFalse(session.offline)
            self.assertEqual(session.profile.vrp_software_version, "5.130")

    def reference_path(self, vendor, *, update=None):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "private-value.json"
        doc = json.loads((FIXTURES / f"{vendor}-expect.json").read_bytes())
        doc.pop("config")
        if vendor == "huawei":
            doc["vrp_software_version"] = "5.0"
        if update:
            update(doc)
        path.write_text(json.dumps(doc), encoding="utf-8-sig")
        return path

    def test_live_reference_checks_all_rows_even_if_everything_is_excluded(self):
        for target, command in (("huawei", "sh ip int br"), ("cisco", "dis ip int br")):
            path = self.reference_path(target, update=lambda doc: doc["interfaces"].reverse())
            calls, doc = self.inventory_json(target, command + " | inc PRIVATE", command + " | inc down",
                                              options=("--expect-file", str(path)))
            self.assertEqual(calls, [QUERIES[target]["version"], QUERIES[target]["brief"], QUERIES[target]["brief"]])
            self.assertEqual(doc["verification"], {"ok": True, "checks": 2, "interfaces": 2,
                                                    "vrp_software_version_checked": target == "huawei"})
            self.assertEqual(doc["results"][0]["interfaces"], [])
            self.assertEqual(len(doc["results"][1]["interfaces"]), 1)

    def test_live_reference_rejects_bad_input_before_ssh_or_journal(self):
        for problem in ("wrong_vendor", "config", "pages", "bad_json", "empty", "missing", "no_inventory"):
            with (self.subTest(problem=problem), patch("juicenetcli.main.Journal") as log,
                  patch("juicenetcli.ssh.OpenSSH") as ssh):
                path = self.reference_path("huawei" if problem == "wrong_vendor" else "cisco")
                ref = json.loads(path.read_bytes())
                if problem == "config":
                    ref["config"] = []
                if problem == "pages":
                    ref["version_page_lines"] = [3]
                if problem == "empty":
                    ref["interfaces"] = []
                path.write_text("private-value" if problem == "bad_json" else json.dumps(ref), encoding="utf8")
                args = ("--expect-file", str(path.parent / "missing") if problem == "missing" else str(path))
                query = "dis ver" if problem == "no_inventory" else "dis ip int br"
                _, result = self.inventory_json("cisco", query, status=1, options=args)
                self.assertEqual(result["error"]["stage"], "input")
                self.assertEqual(result["error"]["code"], "E1005" if problem == "missing" else "E1003")
                self.assertFalse(result["results"])
                ssh.assert_not_called()
                log.assert_not_called()

    def test_live_reference_stops_at_identity_drift_without_asking_for_interfaces(self):
        path = self.reference_path("huawei", update=lambda doc: doc.update(vrp_software_version="5.00"))
        calls, result = self.inventory_json("huawei", "sh ip int br", status=1, options=("--expect-file", str(path)))
        self.assertEqual(calls, ["display version"])
        self.assertEqual(result["error"], {"stage": "connect", "code": "E6001", "command_index": None})
        self.assertEqual(result["verification"]["device_fields"], ["vrp_software_version"])
        self.assertFalse(result["verification"]["ok"])
        self.assertIsNone(result["device"])
        self.assertNotIn("5.00", json.dumps(result))

    def test_live_reference_drift_on_later_hidden_row_discards_prior_results_and_values(self):
        path = self.reference_path("huawei")
        changed = sample("huawei", "brief").replace("198.51.100.1/24", "198.51.100.10/24")
        calls, result = self.inventory_json("huawei", "sh ip int br", "sh ip int br | inc down", "sh ver",
                                             replies={3: changed}, status=1, options=("--expect-file", str(path)))
        self.assertEqual(calls, ["display version", "display ip interface brief", "display ip interface brief"])
        self.assertEqual(result["error"], {"stage": "query", "command_index": 2, "code": "E6001"})
        self.assertEqual(result["results"], [])
        self.assertIsNone(result["device"])
        self.assertEqual(result["verification"]["changed"], 1)
        self.assertEqual(result["verification"]["differences"],
                         [{"expected_index": 2, "observed_index": 2, "fields": ["address"]}])
        for value in ("198.51.100", "EXAMPLE-VPN", "Vlanif", "S5700"):
            self.assertNotIn(value, json.dumps(result))

    def test_small_terminal_adjusts_the_visible_inventory_but_never_raw_or_json(self):
        for target, syntax, command in (("huawei", "cisco", "sh ip int br"), ("cisco", "huawei", "dis ip int br")):
            transport = DirectedTransport(target)
            session = Session(Remote(transport, target=target), syntax)
            self.addCleanup(session.journal.close)
            with self.subTest(target=target), patch("juicenetcli.output._terminal_columns", return_value=80):
                result = session.run(command + " | inc down")
                self.assertIn("1/2", result)
                self.assertIn("Protocol", result)
                self.assertLess(max(map(len, result.splitlines()[1:])), 80)
                self.assertEqual(session.run(":raw").strip(), sample(target, "brief").strip())
                self.assertEqual(transport.commands, [QUERIES[target]["version"], QUERIES[target]["brief"]])
            with patch("juicenetcli.output._terminal_columns", side_effect=AssertionError("JSON is independent")):
                calls, report = self.inventory_json(target, command + " | inc down")
            self.assertEqual(len(calls), 2)
            self.assertEqual(len(report["results"][0]["interfaces"]), 1)

    def test_verify_only_shows_counts_without_device_fields_or_connection_details(self):
        for target, command, language in (("huawei", "sh ip int br", "zh"), ("cisco", "dis ip int br", "en")):
            with self.subTest(target=target):
                options = ("--verify-only", "--expect-file", str(self.reference_path(target)), "--lang", language)
                log, out, err = self.batch(target, command + " | inc PRIVATE", command + " | inc down", options=options)
                self.assertEqual(log, [QUERIES[target][k] for k in ("version", "brief", "brief")])
                self.assertEqual(err, "")
                self.assertIn("核对通过" if language == "zh" else "Verification passed", out)
                self.assertIn("2 次完整核对" if language == "zh" else "2 full checks", out)
                self.assertIn("2 个接口" if language == "zh" else "2 interfaces", out)
                self.assertIn("SSH", out)
                self.assertIn("-c 1", out)
                self.assertIn("0/2", out)
                self.assertIn("1/2", out)
                self.assertEqual("VRP" in out, target == "huawei")
                for marker in ("192.0.2.", "198.51.100.", "EXAMPLE", "private-value", "PRIVATE",
                               "S5700", "GigabitEthernet", "Vlan", "unassigned", "operator", "2222", "5.0"):
                    self.assertNotIn(marker, out)

    def test_verify_only_prints_no_success_if_later_omitted_row_differs(self):
        original = sample("huawei", "brief")
        changed = original.replace("198.51.100.1/24", "198.51.100.10/24").replace("EXAMPLE-VPN", "PRIVATE")
        options = ("--verify-only", "--expect-file", str(self.reference_path("huawei")))
        log, out, err = self.batch("huawei", "sh ip int br", "sh ip int br | inc down", "sh ver",
                                   replies={3: changed}, status=1, options=options)
        self.assertEqual(log, ["display version", "display ip interface brief", "display ip interface brief"])
        self.assertEqual(out, "")
        for text in ("核对失败", "-c 2", "E6001", "变化 1", "清单 #2", "回显 #2", "address", "vpn"):
            self.assertIn(text, err)
        for marker in ("198.51.100", "PRIVATE", "EXAMPLE", "Vlanif", "S5700", "通过", "-c 1"):
            self.assertNotIn(marker, err)

    def test_verify_only_identifies_the_unmatched_device_field_without_disclosing_either_value(self):
        options = ("--verify-only", "--lang", "en", "--expect-file",
                   str(self.reference_path("huawei", update=lambda d: d.update(vrp_software_version="5.00"))))
        log, out, err = self.batch("huawei", "sh ip int br", options=options, status=1)
        self.assertEqual(log, ["display version"])
        self.assertEqual(out, "")
        for text in ("Verification failed", "connect", "E6001", "vrp_software_version"):
            self.assertIn(text, err)
        for marker in ("5.0", "S5700", "private-value", "operator", "2222"):
            self.assertNotIn(marker, err)

    def test_verify_only_distinguishes_missing_and_extra_interfaces(self):
        def rename(doc):
            doc["interfaces"][0]["name"] = "Loopback987"

        options = ("--verify-only", "--lang", "en", "--expect-file", str(self.reference_path("cisco", update=rename)))
        log, out, err = self.batch("cisco", "dis ip int br", options=options, status=1)
        self.assertEqual(log, ["show version", "show ip interface brief"])
        self.assertFalse(out)
        for text in ("missing 1", "unexpected 1", "changed 0", "expected #1", "observed #1"):
            self.assertIn(text, err)
        self.assertNotIn("Loopback", err)
        self.assertNotIn("GigabitEthernet", err)

    def test_verify_only_caps_details_without_losing_the_total(self):
        def extend(doc):
            first = doc["interfaces"][0]
            doc["interfaces"].extend(dict(first, name=f"Loopback{i}") for i in range(24))

        for language in ("en", "zh"):
            with self.subTest(language=language):
                options = ("--verify-only", "--lang", language, "--expect-file",
                           str(self.reference_path("huawei", update=extend)))
                log, out, err = self.batch("huawei", "sh ip int br", options=options, status=1)
                self.assertEqual(log, ["display version", "display ip interface brief"])
                self.assertFalse(out)
                self.assertIn("缺少 24" if language == "zh" else "missing 24", err)
                self.assertIn("另有 4 项差异" if language == "zh" else "4 more differences", err)
                self.assertIn("#22", err)
                self.assertNotIn("#23", err)
                self.assertNotIn("Loopback", err)

    def test_duplicate_interface_alias_in_one_full_ssh_table_cannot_hide_behind_a_filter(self):
        for target, query, original, replacement in (
            ("huawei", "sh ip int br", "Vlanif10", "GigabitEthernet0/0/1"),
            ("cisco", "dis ip int br", "Vlan10", "GE0/1"),
        ):
            bad = sample(target, "brief").replace(original, replacement)
            native = QUERIES[target]
            for mode in ("--verify-only", "--json"):
                with self.subTest(target=target, mode=mode):
                    options = (mode, "--expect-file", str(self.reference_path(target)))
                    log, out, err = self.batch(target, query + " | inc NOTHING", query, status=1,
                                               options=options, replies={2: bad})
                    self.assertEqual(log, [native["version"], native["brief"]])
                    self.assertIn("E4002", out + err)
                    for token in (replacement, original, "NOTHING", "0/2"):
                        self.assertNotIn(token, out + err)

    def test_verify_only_rejects_an_incomplete_inventory_and_drops_the_filtered_counts(self):
        options = ("--verify-only", "--lang", "en", "--expect-file", str(self.reference_path("huawei")))
        bad = sample("huawei", "brief") + "\nLoopback411 PRIVATE\n"
        log, out, err = self.batch("huawei", "sh ip int br | inc down", "sh ip int br", "sh ver",
                                   options=options, replies={3: bad}, status=1)
        self.assertEqual(log, ["display version", "display ip interface brief", "display ip interface brief"])
        self.assertEqual(out, "")
        self.assertIn("E4002", err)
        self.assertIn("-c 2", err)
        for marker in ("1/2", "Loopback", "PRIVATE", "Vlanif", "S5700"):
            self.assertNotIn(marker, err)

    def test_verify_only_stops_unsupported_requests_before_either_transport(self):
        path = "private-value.json"
        for args in (["connect", "edge.example.invalid", "--target", "huawei"],
                     ["ensp-connect", "missing.topo", "--node", "Unknown"]):
            for options in (["-c", "sh ip int br"], ["--expect-file", path],
                            ["-c", "sh ip int br", "--json", "--expect-file", path]):
                with (patch("sys.argv", ["jncli", *args, "--verify-only", *options]),
                      patch("juicenetcli.ssh.OpenSSH") as ssh, patch("juicenetcli.main.Journal") as journal,
                      patch("socket.socket") as sock, redirect_stderr(io.StringIO()) as err,
                      self.assertRaises(SystemExit) as status):
                    main()
                self.assertEqual(status.exception.code, 2)
                self.assertIn("--verify-only", err.getvalue())
                self.assertNotIn("private-value", err.getvalue())
                ssh.assert_not_called()
                journal.assert_not_called()
                sock.assert_not_called()

    def test_verify_only_does_not_accept_configuration_or_skip_inventory(self):
        for commands in (("sh ver",), ("sh ip int br", "enable", "sh run"), ("sh ip int br", "sh int")):
            options = ("--verify-only", "--expect-file", str(self.reference_path("huawei")))
            log, out, err = self.batch("huawei", *commands, options=options, status=1)
            self.assertFalse(log or out)
            self.assertIn("E1003", err)
            self.assertIn("输入", err)

    def test_live_reference_argument_usage_must_not_fall_back_to_interactive_input(self):
        path = "private-value.json"
        for args in (["connect", "edge.example.invalid", "--target", "huawei"],
                     ["ensp-connect", "missing.topo", "--node", "Unknown"]):
            for options in (["-c", "sh ip int br", "--expect-file", path],
                            ["--json", "-c", "sh ip int br", "--expect-file", path, "--expect-file", path]):
                with (patch("sys.argv", ["jncli", *args, *options]), patch("juicenetcli.ssh.OpenSSH") as ssh,
                      patch("juicenetcli.main.Journal") as journal, patch("socket.socket") as sock,
                      redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as status):
                    main()
                self.assertEqual(status.exception.code, 2)
                self.assertIn("--expect-file", err.getvalue())
                self.assertNotIn("private-value", err.getvalue())
                ssh.assert_not_called()
                journal.assert_not_called()
                sock.assert_not_called()

    def inventory_json(self, target, *commands, options=(), **kwargs):
        log, out, err = self.batch(target, *commands, options=("--json", *options), **kwargs)
        self.assertEqual(err, "")
        self.assertEqual(len(out.splitlines()), 1)
        doc = json.loads(out)
        self.assertEqual(doc["schema_version"], 1)
        self.assertEqual(doc["version"], __version__)
        self.assertEqual(doc["transport"], "ssh")
        self.assertIs(doc["ok"], not kwargs.get("status"))
        for word in ("edge.example.invalid", "operator", "known hosts", "private-value", "Traceback", "raw"):
            self.assertNotIn(word, out)
        return log, doc

    def test_json_reports_selected_huawei_interfaces_without_losing_the_observed_prefix(self):
        log, doc = self.inventory_json("huawei", "sh ver", "sh ip int br | inc EXAMPLE-VPN", "sh ip int br")
        self.assertEqual(log, ["display version"] + ["display ip interface brief"] * 2)
        self.assertEqual(doc["device"]["vendor"], "huawei")
        self.assertEqual(doc["device"]["model"], "S5700")
        self.assertIsNone(doc["error"])
        version, filtered, all_rows = doc["results"]
        self.assertEqual(version, {"syntax": "cisco", "query": "version", "native_command": "display version"})
        self.assertEqual(filtered["native_command"], "display ip interface brief")
        self.assertEqual(filtered["query"], "brief")
        self.assertEqual(filtered["total"], 2)
        self.assertEqual(filtered["filter"], "include")
        self.assertEqual(filtered["interfaces"], [
            {"name": "Vlanif10", "address": "198.51.100.1", "prefix_length": 24, "physical": "up",
             "protocol": "up(s)", "vpn": "EXAMPLE-VPN"}])
        self.assertIsNone(all_rows["filter"])
        self.assertEqual(len(all_rows["interfaces"]), 2)
        self.assertIsNone(all_rows["interfaces"][0]["address"])
        self.assertIsNone(all_rows["interfaces"][0]["prefix_length"])
        self.assertEqual(all_rows["interfaces"][0]["physical"], "*down")

    def test_json_reports_unknown_cisco_mask_and_retains_cross_vendor_status(self):
        log, zh = self.inventory_json("cisco", "dis ip int br", "dis ip int br | inc missing")
        _, en = self.inventory_json("cisco", "dis ip int br", "dis ip int br | inc missing",
                                    options=("--lang", "en"))
        self.assertEqual(zh, en)
        self.assertEqual(log, ["show version", "show ip interface brief", "show ip interface brief"])
        self.assertEqual(zh["device"]["vendor"], "cisco")
        self.assertEqual(zh["device"]["model"], "C9200L")
        self.assertEqual(zh["device"]["os_version"], "IOS XE 17.9.1")
        self.assertIsNone(zh["device"]["vrp_software_version"])
        first, empty = zh["results"]
        self.assertEqual(first["syntax"], "huawei")
        self.assertEqual(first["interfaces"][0]["physical"], "administratively down")
        self.assertEqual(first["interfaces"][1]["address"], "192.0.2.1")
        self.assertIsNone(first["interfaces"][1]["prefix_length"])
        self.assertIsNone(first["interfaces"][1]["vpn"])
        self.assertEqual(empty["total"], 2)
        self.assertEqual(empty["interfaces"], [])
        self.assertNotIn("missing", json.dumps(zh))

    def test_json_validates_all_commands_before_connecting_and_never_accepts_config(self):
        for vendor, first, rejected in (("cisco", "dis ver", "dis cur"), ("huawei", "sh ver", "en"),
                                        ("huawei", "sh ver", "sh int"), ("cisco", "dis ver", "private-value")):
            with (self.subTest(vendor=vendor, rejected=rejected), patch("juicenetcli.main.Journal") as audit,
                  patch("juicenetcli.ssh.OpenSSH") as ssh):
                log, result = self.inventory_json(vendor, first, rejected, status=1)
                self.assertEqual(log, [])
                self.assertEqual(result["results"], [])
                self.assertIsNone(result["device"])
                self.assertEqual(result["error"]["stage"], "input")
                self.assertEqual(result["error"]["command_index"], 2)
                self.assertTrue(result["error"]["code"].startswith("E"))
                ssh.assert_not_called()
                audit.assert_not_called()

    def test_json_reports_probe_failure_without_vendor_hints_or_a_transcript(self):
        log, result = self.inventory_json("huawei", "sh ip int br", status=1, banner=sample("cisco", "version"))
        self.assertEqual(log, ["display version"])
        self.assertEqual(result["error"], {"stage": "connect", "code": "E2005", "command_index": None})
        self.assertEqual(result["results"], [])
        self.assertIsNone(result["device"])

    def test_json_discards_previous_values_and_stops_at_first_malformed_read(self):
        for reply in (sample("huawei", "brief").split("\n", 1)[1], "---- More ----",
                      sample("huawei", "brief") + "\nmalformed tail"):
            log, result = self.inventory_json("huawei", "sh ip int br", "sh ip int br", "sh ver",
                                              replies={3: reply}, status=1)
            self.assertEqual(log, ["display version"] + ["display ip interface brief"] * 2)
            self.assertEqual(result["error"], {"stage": "query", "code": "E4002", "command_index": 2})
            self.assertEqual(result["results"], [])
            self.assertIsNone(result["device"])
            self.assertNotIn("198.51.100.1", json.dumps(result))

    def test_live_json_requires_explicit_noninteractive_commands_for_both_transports(self):
        for args in (["connect", "edge.example.invalid", "--target", "huawei"],
                     ["ensp-connect", "missing.topo", "--node", "Unknown"]):
            with (patch("sys.argv", ["jncli", *args, "--json"]), patch("juicenetcli.ssh.OpenSSH") as ssh,
                  patch("juicenetcli.main.Journal") as journal, patch("socket.socket") as sock,
                  redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as raised):
                main()
            self.assertEqual(raised.exception.code, 2)
            self.assertIn("--command", err.getvalue())
            ssh.assert_not_called()
            journal.assert_not_called()
            sock.assert_not_called()

    def test_one_shot_default_audit_keeps_events_but_no_command_text_or_replies(self):
        argv = ["jncli", "connect", "edge.example.invalid", "--target", "huawei",
                "--command", "sh ver", "-c", "sh ip int br"]
        transport = DirectedTransport("huawei")
        with tempfile.TemporaryDirectory() as tmp:
            with (patch.dict(os.environ, JNCLI_HOME=tmp), patch("sys.argv", argv),
                  patch("juicenetcli.ssh.OpenSSH", return_value=transport),
                  patch("juicenetcli.main.shell") as loop, patch("sys.stdin", None),
                  redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err):
                self.assertEqual(main(), 0, err.getvalue())
            loop.assert_not_called()
            self.assertEqual(transport.commands, ["display version", "display ip interface brief"])
            self.assertNotIn("Developed by", out.getvalue())
            self.assertIn("198.51.100.1", out.getvalue())
            db = sqlite3.connect(Path(tmp) / "audit.sqlite3")
            try:
                self.assertEqual(db.execute("SELECT vendor FROM devices").fetchall(), [("huawei",)])
                events = db.execute("SELECT event FROM events ORDER BY rowid").fetchall()
                self.assertEqual([x for x, in events if x.startswith("query.")], ["query.version", "query.brief"])
                for token in ("sh ip int br", "198.51.100.1", "EXAMPLE-VPN", "VRP (R)"):
                    self.assertNotIn(token, str(db.execute("SELECT * FROM events").fetchall()))
            finally:
                db.close()

    def test_one_shot_local_filter_does_not_change_ssh_command_or_export_other_rows(self):
        cases = (
            ("huawei", "sh ip int br | inc EXAMPLE-VPN", "display ip interface brief", "Vlanif10", "GE0/0/1"),
            ("cisco", "dis ip int br|include administratively down", "show ip interface brief",
             "GigabitEthernet0/1", "Vlan10"),
        )
        for vendor, line, native, included, excluded in cases:
            with self.subTest(vendor=vendor):
                log, out, err = self.batch(vendor, line)
                self.assertEqual(log, [QUERIES[vendor]["version"], native])
                self.assertIn("include · 1/2", out)
                self.assertIn(included, out)
                self.assertNotIn(excluded, out)
                self.assertEqual(err, "")

    def test_filter_operates_on_the_current_rendering_without_pruning_inventory_or_raw(self):
        t = DirectedTransport("huawei")
        s = Session(Remote(t, target="huawei"), "cisco")
        self.addCleanup(s.journal.close)
        out = s.run("show ip interface brief | exclude unassigned")
        self.assertIn("exclude · 1/2", out)
        self.assertNotIn("GE0/0/1", out)
        self.assertEqual(set(s.device.snapshot().ports), {"GE0/0/1", "Vlanif10"})
        self.assertIn("GE0/0/1", s.run(":raw"))
        self.assertIn("198.51.100.1/24", s.run(":raw"))
        self.assertIn("include · 0/2", s.run("sh ip int br | inc /24"))
        s.run(":syntax huawei")
        self.assertIn("include · 1/2", s.run("dis ip int br | inc /24"))
        self.assertEqual(t.commands, ["display version"] + ["display ip interface brief"] * 3)

    def test_interactive_filters_cannot_turn_an_incomplete_ssh_table_into_a_success(self):
        class Partial(DirectedTransport):
            def query(self, command):
                output = super().query(command)
                if command == "show ip interface brief":
                    output = output.replace("192.0.2.1", "invalid")
                return output
        t = Partial("cisco")
        s = Session(Remote(t, target="cisco"), "huawei", strict_queries=False)
        self.addCleanup(s.journal.close)
        with self.assertRaisesRegex(Error, "E4002"):
            s.run("dis ip int br | include down")
        self.assertEqual(s.profile.support("brief"), Support.UNKNOWN)
        self.assertEqual(t.commands, ["show version", "show ip interface brief"])

    def test_filter_on_configuration_or_any_other_request_never_reaches_ssh(self):
        with patch("juicenetcli.ssh.OpenSSH") as ssh:
            for line in ("sh run | inc hostname", "sh int | exc down", "sh ver | include IOS",
                         "sh ip int br | include up | exclude down", "sh ip int br | redirect name"):
                with self.subTest(command=line):
                    log, _, err = self.batch("huawei", "en", line, status=1)
                    self.assertEqual(log, [])
                    self.assertIn("-c 2", err)
            ssh.assert_not_called()

    def test_filter_requires_a_header_even_if_individual_rows_look_valid(self):
        for vendor, line in (("cisco", "dis ip int br | inc up"), ("huawei", "sh ip int br | exc unassigned")):
            body = sample(vendor, "brief").split("\n", 1)[1]
            log, out, err = self.batch(vendor, line, replies={2: body}, status=1)
            self.assertEqual(len(log), 2)
            self.assertEqual(out, "")
            self.assertIn("E4002", err)

    def test_huawei_target_starts_in_cisco_and_only_receives_requested_vrp_commands(self):
        log, out, err = self.cli("huawei", "show ip interface brief\nshow vlan\nshow interfaces\n"
                                "show ip route\nshow version\n:exit\n")
        self.assertEqual(log, ["display version", "display ip interface brief", "display vlan",
                               "display interface", "display ip routing-table", "display version"])
        for item in ("Cisco IOS", "IP-Address", "Vlanif10", "198.51.100.1", "up(s)", "EXAMPLE-VPN"):
            self.assertIn(item, out)
        self.assertNotIn("198.51.100.1/24", out)
        self.assertEqual(err, "")

    def test_cisco_target_starts_in_vrp_and_only_receives_requested_ios_commands(self):
        log, out, err = self.cli("cisco", "display ip interface brief\ndisplay vlan\ndisplay interface\n"
                                 "display ip routing-table\ndisplay version\n:exit\n",
                                 extra=("--lang", "en"), by_file=True)
        self.assertEqual(log, ["show version", "show ip interface brief", "show vlan", "show interfaces",
                               "show ip route", "show version"])
        for item in ("Huawei VRP", "IP Address/Mask", "Vlan10", "192.0.2.1/?", "administratively down"):
            self.assertIn(item, out)
        self.assertEqual(err, "")

    def test_explicit_native_and_runtime_syntax_switch_do_not_change_the_target(self):
        for target, first, second in (("cisco", "show version", "display version"),
                                      ("huawei", "display version", "show version")):
            other = "huawei" if target == "cisco" else "cisco"
            for selected in ("native", target):
                with self.subTest(target=target, selected=selected):
                    script = f"{first}\n:syntax {other}\n{second}\n:exit\n"
                    log, _, err = self.cli(target, script, extra=("--syntax", selected))
                    self.assertEqual(log, [first] * 3)
                    self.assertEqual(err, "")

    def test_configuration_query_needs_an_operator_command_and_never_sends_enable(self):
        for vendor, script, expected in (
            ("cisco", "display current-configuration\n:exit\n", "hostname EXAMPLE-IOS"),
            ("huawei", "enable\nshow running-config\n:exit\n", "sysname EXAMPLE-VRP"),
        ):
            with self.subTest(vendor=vendor):
                log, out, err = self.cli(vendor, script)
                self.assertEqual(log, [QUERIES[vendor]["version"], QUERIES[vendor]["config"]])
                self.assertIn(expected, out)
                self.assertNotIn("BANNER-ONLY", out)
                self.assertEqual(err, "")

    def test_disagreeing_reconnect_target_or_unknown_target_never_reaches_ssh(self):
        transport = DirectedTransport("cisco")
        with self.assertRaisesRegex(Error, "E2005"):
            Remote(transport, target="huawei", expected=("cisco", "C9200L", "IOS XE 17.9.1"))
        with self.assertRaisesRegex(Error, "E1003"):
            Remote(transport, target="other")
        self.assertEqual(transport.commands, [])

    def test_unexpected_vendor_missing_chassis_or_release_stops_after_one_probe(self):
        for target, other in (("huawei", "cisco"), ("cisco", "huawei")):
            for reply in (sample(other, "version"), "unidentified private-value",
                          sample(target, "version").splitlines()[0], "Model Number : private-value"):
                with self.subTest(target=target, reply=reply):
                    log, out, err = self.cli(target, ":device info\n", banner=reply, status=1)
                    self.assertEqual(log, [QUERIES[target]["version"]])
                    self.assertIn("E2005", err)
                    self.assertNotIn("private-value", out + err)

    def test_authorization_and_pagination_failures_do_not_trigger_vendor_fallback(self):
        for vendor in ("huawei", "cisco"):
            for message, code in (("Error: Permission denied", "E5002"), ("---- More ----", "E4002")):
                with self.subTest(vendor=vendor, code=code):
                    log, _, err = self.cli(vendor, ":exit\n", banner=message, status=1)
                    self.assertEqual(log, [QUERIES[vendor]["version"]])
                    self.assertIn(code, err)

    def test_duplicate_target_is_rejected_before_transport_and_audit(self):
        with (patch("sys.argv", ["jncli", "connect", "lab.invalid", "--target", "cisco", "--target", "huawei"]),
              patch("juicenetcli.ssh.OpenSSH") as ssh, patch("juicenetcli.main.Journal") as journal,
              redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as stopped):
            main()
        self.assertEqual(stopped.exception.code, 2)
        self.assertIn("--target accepts only one", err.getvalue())
        ssh.assert_not_called()
        journal.assert_not_called()

    def test_alias_navigation_and_help_use_only_the_most_recent_checked_ip_table(self):
        for target, syntax, go, brief, entries, back in (
            ("huawei", "cisco", ("en", "conf t"), "do sh ip int br | inc NOTHING",
             (("Gi0/0/1", "GE0/0/1"), ("Vlan10", "Vlanif10"), ("Gig0/0/1", "GE0/0/1")), "exit"),
            ("cisco", "huawei", ("sys",), "dis ip int br",
             (("GE0/1", "GigabitEthernet0/1"), ("Vlanif10", "Vlan10"), ("Gi0/1", "GigabitEthernet0/1")), "quit"),
        ):
            with self.subTest(target=target):
                t = DirectedTransport(target)
                s = Session(Remote(t, target=target), syntax)
                self.addCleanup(s.journal.close)
                for command in go:
                    s.run(command)
                with self.assertRaisesRegex(Error, "E3003") as caught:
                    s.run("int " + entries[0][0])
                self.assertIn(("do show" if syntax == "cisco" else "display") + " ip interface brief",
                              caught.exception.d.suggestions)
                self.assertEqual(t.commands, [QUERIES[target]["version"]])
                s.run(brief)
                before = t.commands.copy()
                for requested, actual in entries:
                    self.assertIn(actual, s.complete("int " + requested))
                    self.assertIn(actual, s.run("int " + requested + "?"))
                    self.assertEqual(s.ctx.view, "global")
                    out = s.run("int " + requested)
                    self.assertIn(actual, out)
                    self.assertEqual((s.ctx.view, s.ctx.target), ("interface", actual))
                    self.assertIn("Interface       " + actual, s.run(":device info"))
                    s.run(back)
                    self.assertNotIn("Interface       ", s.run(":device info"))
                for wrong in ("GE0/01", "GE0/0/10", "GE0/1.2", "10GE0/1", "GE0/0/1:1", "Lo10"):
                    with self.assertRaisesRegex(Error, "E3003"):
                        s.run("int " + wrong)
                self.assertEqual(t.commands, before)
                self.assertFalse(s.profile.writable)
                self.assertIsNone(s.pending)

    def test_headerless_ssh_rows_keep_exact_names_without_creating_aliases(self):
        t = DirectedTransport("huawei")
        s = Session(Remote(t, target="huawei"), "cisco")
        self.addCleanup(s.journal.close)
        s.run("sh ip int br")
        self.assertIn("gi0/0/1", s.profile.aliases)
        for prefix in ("", "introduction\n"):
            with patch.object(t, "query", return_value=prefix + "GE0/0/1 unassigned up up"):
                s.run("sh ip int br")
            self.assertFalse(s.profile.aliases)
        s.run("en")
        s.run("conf t")
        with self.assertRaisesRegex(Error, "E3003"):
            s.run("int Gi0/0/1")
        s.run("int GE0/0/1")
        self.assertEqual(s.ctx.target, "GE0/0/1")

    def test_incomplete_or_conflicting_rows_revoke_aliases_and_the_local_interface_view(self):
        for bad in ("GE0/0/9 private-value", "GigabitEthernet0/0/1 unassigned up up --"):
            t = DirectedTransport("huawei")
            s = Session(Remote(t, target="huawei"), "cisco")
            self.addCleanup(s.journal.close)
            for line in ("sh ip int br", "en", "conf t", "int GE0/0/1"):
                s.run(line)
            with patch.object(t, "query", return_value=sample("huawei", "brief") + "\n" + bad):
                self.assertIn("UNKNOWN", s.run("do sh ip int br"))
            self.assertEqual(s.ctx.view, "global")
            self.assertNotIn("GE0/0/1", s.complete("int "))
            self.assertIn("GE0/0/1", s.device.snapshot().ports)
            self.assertFalse(s.profile.aliases)
            for name in ("GE0/0/1", "Gi0/0/1"):
                with self.assertRaisesRegex(Error, "E3003"):
                    s.run("int " + name)
            s.run("do sh ip int br")
            self.assertIn("GE0/0/1", s.run("int Gi0/0/1"))

    def test_stale_aliases_are_removed_on_partial_read_failed_read_and_disconnect(self):
        t = DirectedTransport("cisco")
        s = Session(Remote(t, target="cisco"), "huawei")
        self.addCleanup(s.journal.close)
        s.run("dis ip int br")
        self.assertIn("GigabitEthernet0/1", s.complete("dis int GE"))
        new = sample("cisco", "brief").replace("GigabitEthernet0/1", "Loopback2")
        with patch.object(t, "query", return_value=new):
            s.run("dis ip int br")
        self.assertNotIn("ge0/1", s.profile.aliases)
        self.assertIn("Loopback2", s.complete("dis int Lo"))
        t.fail = "E5002"
        with self.assertRaisesRegex(Error, "E5002"):
            s.run("dis ip int br")
        self.assertFalse(s.profile.aliases)
        t.fail = None
        s.run("dis ip int br")
        t.fail = "E2001"
        with self.assertRaisesRegex(Error, "E2001"):
            s.run("dis int")
        self.assertFalse(s.profile.aliases)
        self.assertTrue(s.offline)

    def test_huawei_display_this_only_reads_the_selected_cisco_interface(self):
        data = "dis ip int br\nsys\nint GE0/1\ndis th\n:raw\n:exit\n"
        raw = ("hostname PrivateName\ninterface Gi0/1\n description private-note\n"
               " switchport mode access\n switchport access vlan 73\n no shutdown\n!\n"
               "interface Gi0/11\n switchport access vlan 222\n!\n")
        calls, out, err = self.cli("cisco", data, replies={3: raw})
        self.assertEqual(calls, ["show version", "show ip interface brief", "show running-config"])
        self.assertFalse(err)
        self.assertIn("port default vlan 73", out)
        self.assertIn("undo shutdown", out)
        self.assertEqual(out.count("switchport access vlan 73"), 1)
        for secret in ("PrivateName", "private-note", "Gi0/11", "vlan 222"):
            self.assertNotIn(secret, out)

    def test_interface_shortcuts_use_current_view_and_independent_scoped_reads(self):
        for target, syntax, steps, expected, alt, port, native, reason in (
            ("huawei", "cisco", ("sh ip int br", "en", "conf t", "int Gi0/0/1"),
             "GE0/0/1", "GE0/0/11", VRP_PORTS.replace("0/0/7", "0/0/1"), "undo shutdown", "no shutdown"),
            ("cisco", "huawei", ("dis ip int br", "sys", "int GE0/1"),
             "GigabitEthernet0/1", "GigabitEthernet0/11", IOS_PORTS.replace("0/7", "0/1"), "no shutdown", "undo shutdown"),
        ):
            with self.subTest(target=target):
                t = DirectedTransport(target)
                s = Session(Remote(t, target=target), syntax)
                self.addCleanup(s.journal.close)
                self.assertNotIn(":interface config", s.complete(":interface"))
                for line in steps:
                    s.run(line)
                self.assertEqual(sorted(s.complete(":inter")), [":interface config", ":interface status"])
                block = f"interface {expected}\n {native}\n!\ninterface {alt}\n shutdown"
                with patch.object(t, "query", return_value=block) as call:
                    self.assertIn(reason, s.run(":interface config"))
                    call.assert_called_once_with(QUERIES[target]["config"])
                self.assertNotIn(alt, s.run(":raw"))
                self.assertIn(native, s.run(":raw"))
                with patch.object(t, "query", return_value=port) as call:
                    self.assertIn("0/1", s.run(":interface status"))
                    call.assert_called_once_with(QUERIES[target]["ports"])
                self.assertNotIn("Description", s.run(":raw"))
                self.assertEqual(s.ctx.target, expected)
                self.assertIsNone(s.pending)
                self.assertFalse(s.device.profile.writable)
                self.assertEqual(s.run(":plan"), "∅")

    def test_selected_queries_reject_ambiguous_or_missing_scope_without_raw_fallback(self):
        t = DirectedTransport("cisco")
        s = Session(Remote(t, target="cisco"), "huawei")
        self.addCleanup(s.journal.close)
        for line in ("dis ip int br", "sys", "int GE0/1"):
            s.run(line)
        self.assertIn("this", s.complete("dis t"))
        for line in ("dis this", ":interface config", ":interface status"):
            with (patch.object(t, "query", return_value="interface Gi0/11\n shutdown"),
                  self.assertRaisesRegex(Error, "E4002")):
                s.run(line)
            self.assertEqual(s.run(":raw"), "∅")
        self.assertEqual(s.ctx.view, "interface")
        s.run("quit")
        self.assertNotIn("this", s.complete("dis "))
        for line in ("dis this", ":interface config", ":interface status", "dis this Gi0/1",
                     ":interface config other", ":interface status | inc up"):
            with self.assertRaises(Error):
                s.run(line)
        self.assertEqual(t.commands, ["show version", "show ip interface brief"])

    def test_selected_query_cannot_reuse_a_disconnected_or_outdated_interface(self):
        t = DirectedTransport("cisco")
        s = Session(Remote(t, target="cisco"), "huawei")
        self.addCleanup(s.journal.close)
        for line in ("dis ip int br", "sys", "int GE0/1"):
            s.run(line)
        s.device.read("brief")
        t.fail = "E5002"
        with self.assertRaisesRegex(Error, "E5002"):
            s.run("dis this")
        self.assertEqual(s.run(":raw"), "∅")
        self.assertEqual(t.commands[-1], "show running-config")
        t.fail = "E2001"
        with self.assertRaisesRegex(Error, "E2001"):
            s.run(":interface status")
        self.assertTrue(s.offline)
        before = t.commands.copy()
        for command in (":interface config", ":interface status", "dis this"):
            with self.assertRaisesRegex(Error, "E2003"):
                s.run(command)
        self.assertEqual(t.commands, before)
        self.assertNotIn(":interface config", s.complete(":interface "))

    def test_selected_query_needs_the_same_interface_in_the_latest_inventory(self):
        t = DirectedTransport("cisco")
        s = Session(Remote(t, target="cisco"), "huawei")
        self.addCleanup(s.journal.close)
        for line in ("dis ip int br", "sys", "int GE0/1"):
            s.run(line)
        with patch.object(t, "query", return_value=sample("cisco", "brief").replace("0/1", "0/2")):
            s.device.read("brief")
        before = t.commands.copy()
        for command in ("display this", ":interface status", ":interface config"):
            with self.assertRaisesRegex(Error, "E3003"):
                s.run(command)
            self.assertEqual(s.run(":raw"), "∅")
        self.assertEqual(t.commands, before)

    def test_selected_query_in_a_stateless_batch_cannot_request_full_config(self):
        for line in ("display this", ":interface config", ":interface status"):
            calls, out, err = self.batch("cisco", "dis ver", line, status=1)
            self.assertEqual(calls, [])
            self.assertNotIn("show running-config", out + err)

    def test_current_interface_shortcuts_do_not_bypass_local_confirmation(self):
        s = Session(Simulator("cisco"), "huawei", manual=True)
        self.addCleanup(s.journal.close)
        for command in ("sys", "int Gi0/1"):
            s.run(command)
        self.assertIn("interface", s.run("dis this"))
        self.assertIn("0/1", s.run(":interface status"))
        s.run("description local-test")
        self.assertIsNotNone(s.pending)
        before = s.device.snapshot()
        for line in ("dis this", ":interface status", ":interface config"):
            with self.assertRaisesRegex(Error, "E7003"):
                s.run(line)
            self.assertIsNotNone(s.pending)
        self.assertEqual(before, s.device.snapshot())

    def access_session(self, target, *, name=None, address="unassigned", up=False, header=True,
                       physical=None, protocol=None, vpn="--", mode="access", extra="", admin=None):
        ios = target == "cisco"
        name = name or ("GigabitEthernet0/7" if ios else "GE0/0/7")
        t = DirectedTransport(target)
        s = Session(Remote(t, target=target), "huawei" if ios else "cisco")
        self.addCleanup(s.journal.close)
        fields = ("Interface IP-Address OK? Method Status Protocol" if ios else
                  "Interface IP Address/Mask Physical Protocol VPN")
        link = physical or ("up" if up else "administratively down" if ios else "*down")
        value = protocol or ("up" if up else "down")
        row = f"{name} {address} " + ("YES unset " if ios else "") + f"{link} {value}" + ("" if ios else " " + vpn)
        with patch.object(t, "query", return_value=(fields + "\n" if header else "") + row):
            s.run("dis ip int br" if ios else "sh ip int br")
        for line in (("sys",) if ios else ("en", "conf t")):
            s.run(line)
        s.run("int " + name)
        mode_cmd = ("switchport mode " if ios else "port link-type ") + mode
        state = (("no shutdown" if ios else "undo shutdown") if up else "shutdown") if admin is None else admin
        block = f"interface {name}\n {mode_cmd}\n {state}\n{extra}\n!"
        return s, t, block

    def test_access_vlan_preview_requires_config_then_unfiltered_membership_and_consumes_both(self):
        for target in ("cisco", "huawei"):
            ios = target == "cisco"
            extra = " switchport access vlan 20" if ios else " port default vlan 20"
            display = "dis vlan brief" if ios else "do sh vlan brief"
            command = "port default vlan" if ios else "switchport access vlan"
            native = "switchport access vlan" if ios else "port default vlan"
            table = ("VLAN Name Status Ports\n20 users active Gi0/7\n40 data active" if ios else
                     "VID Type Ports\n20 common UT:GE0/0/7(U)\n40 common")
            for new in (20, 40):
                with self.subTest(target=target, vlan=new):
                    s, transport, block = self.access_session(target, up=True, extra=extra)
                    with patch.object(transport, "query", side_effect=[block, table]) as wire:
                        s.run(":interface config")
                        s.run(display)
                        result = s.run(f"{command} {new}")
                        self.assertIn("SSH DRY-RUN", result)
                        self.assertIn("write blocked", result)
                        self.assertIn(f"Access VLAN 20 → {new}", result)
                        self.assertIn("∅" if new == 20 else f"{native} {new}", result)
                        self.assertNotIn("users", result)
                        self.assertIn("UNKNOWN", result)
                        self.assertEqual(s.run(":plan"), result)
                        self.assertEqual(s.run(":raw"), "∅")
                        self.assertFalse(s.pending)
                        self.assertFalse(s.profile.writable)
                        with self.assertRaisesRegex(Error, "E3003"):
                            s.run(f"{command} 40")
                        with self.assertRaisesRegex(Error, "E7003"):
                            s.run(":apply")
                        self.assertEqual([c.args[0] for c in wire.call_args_list],
                                         [QUERIES[target]["config"], QUERIES[target]["vlans"]])

    def test_access_vlan_preview_refuses_inconsistent_evidence_or_missing_target_vlan(self):
        for target in ("cisco", "huawei"):
            ios = target == "cisco"
            extra = " switchport access vlan 20" if ios else " port default vlan 20"
            display = "dis vl br" if ios else "do sh vl br"
            command = "port default vlan 40" if ios else "switchport access vlan 40"
            table = ("VLAN Name Status Ports\n20 users active Gi0/7\n40 data active" if ios else
                     "VID Type Ports\n20 common UT:GE0/0/7(U)\n40 common")
            port = "Gi0/7" if ios else "UT:GE0/0/7(U)"
            wrong = ([table.replace("data active", "data suspend"), table.replace("users active", "users suspend")]
                     if ios else [table.replace("UT:", "TG:"), table.replace("(U)", "(D)")])
            for bad in [*wrong, table.replace("20 ", "30 "), table.replace("40 ", "41 "),
                        table.replace(port, ""), table.replace("0/7", "0/70"), table + " " + port]:
                s, transport, block = self.access_session(target, up=True, extra=extra)
                with patch.object(transport, "query", side_effect=[block, bad]) as wire:
                    s.run(":interface config")
                    s.run(display)
                    with self.assertRaisesRegex(Error, "E3003"):
                        s.run(command)
                    self.assertEqual(wire.call_count, 2)
                    self.assertFalse(s.pending or s.ssh_preview)
            for change in ({"extra": ""}, {"mode": "trunk"}, {"address": "192.0.2.1" if ios else "192.0.2.1/24"},
                           {"extra": extra + "\n" + extra}, {"admin": ""}):
                s, transport, block = self.access_session(target, **({"up": True, "extra": extra} | change))
                with patch.object(transport, "query", side_effect=[block, table]) as wire:
                    try:
                        s.run(":interface config")
                    except Error as exc:
                        self.assertEqual(exc.d.error_code, "E4002")
                    s.run(display)
                    with self.assertRaisesRegex(Error, "E3003"):
                        s.run(command)
                    self.assertEqual(wire.call_count, 2)

    def test_access_vlan_preview_rejects_wrong_order_filtered_tables_and_stale_reads(self):
        table = "VID Type Ports\n20 common UT:GE0/0/7(D)\n40 common"
        config, brief = ":interface config", "do sh vlan br"
        for before in ([], [config], [brief], [brief, config], [config, brief + " | inc 20"],
                       [config, "do sh vlan id 20"], [config, brief, brief], [config, brief, config],
                       [config, brief, "do sh ver"], [config, brief, "exit", "int GE0/0/7"]):
            with self.subTest(commands=before):
                s, transport, block = self.access_session("huawei", extra=" port default vlan 20")
                replies = [block if x == config else transport.version if x == "do sh ver" else table
                           for x in before if x.startswith((":", "do "))]
                with patch.object(transport, "query", side_effect=replies) as wire:
                    for step in before:
                        s.run(step)
                    with self.assertRaisesRegex(Error, "E3003"):
                        s.run("switchport access vlan 40")
                    self.assertEqual(wire.call_count, len(replies))
                    self.assertFalse(s.pending or s.ssh_preview)

    def test_access_vlan_evidence_cannot_be_reused_for_administrative_state(self):
        s, transport, block = self.access_session("cisco", extra=" switchport access vlan 20")
        table = "VLAN Name Status Ports\n20 users active Gi0/7\n40 data active"
        with patch.object(transport, "query", side_effect=[block, table]) as wire:
            s.run("dis this")
            s.run("dis vl br")
            with self.assertRaisesRegex(Error, "E3003"):
                s.run("undo shutdown")
            with self.assertRaisesRegex(Error, "E3003"):
                s.run("port default vlan 40")
            self.assertEqual(wire.call_count, 2)

    def test_access_vlan_preview_actual_cli_has_no_implicit_reads_or_device_writes(self):
        for target in ("huawei", "cisco"):
            ios = target == "cisco"
            before = "dis ip int br\nsys\nint GE0/7\ndis th\ndis vl br" if ios else (
                "sh ip int br\nen\nconf t\nint Gi0/0/7\n:interface config\ndo sh vl br")
            change = "port default vlan 40" if ios else "switchport access vlan 40"
            preview = "switchport access vlan 40" if ios else "port default vlan 40"
            summary = ("Interface IP-Address OK? Method Status Protocol\nGi0/7 unassigned YES unset up up"
                       if ios else "Interface IP Address/Mask Physical Protocol\nGE0/0/7 unassigned up up")
            block = ("interface Gi0/7\n switchport mode access\n switchport access vlan 20\n no shutdown\n!" if ios else
                     "interface GE0/0/7\n port link-type access\n port default vlan 20\n undo shutdown\n#")
            table = ("VLAN Name Status Ports\n20 users active Gi0/7\n40 data active" if ios else
                     "VID Type Ports\n20 common UT:GE0/0/7(U)\n40 common")
            wire, output, errors = self.cli(target, f"{before}\n{change}\n:plan\n:apply 123456\n",
                                            replies={2: summary, 3: block, 4: table}, status=1)
            self.assertEqual(wire, [QUERIES[target][key] for key in ("version", "brief", "config", "vlans")])
            self.assertEqual(output.count("write blocked"), 2)
            self.assertEqual(output.count(preview), 2)
            self.assertIn("E7003", errors)
            self.assertNotIn("PENDING", output)

    def test_access_vlan_preview_clears_after_bad_table_or_rejected_preview(self):
        for bad in (True, False):
            s, transport, block = self.access_session("huawei", extra=" port default vlan 20")
            table = "VID Type Ports\n20 common UT:GE0/0/7(D)\n40 common"
            if bad:
                table += "\n40 common"
            with patch.object(transport, "query", side_effect=[block, table]) as wire:
                s.run(":interface config")
                if bad:
                    with self.assertRaisesRegex(Error, "E4002"):
                        s.run("do sh vl br")
                else:
                    s.run("do sh vl br")
                    with self.assertRaisesRegex(Error, "E3003"):
                        s.run("switchport access vlan 41")
                with self.assertRaisesRegex(Error, "E3003"):
                    s.run("switchport access vlan 40")
                self.assertEqual(s.run(":plan"), "∅")
                self.assertEqual(wire.call_count, 2)

    def test_access_vlan_preview_cannot_cross_a_workspace_switch(self):
        from juicenetcli.terminal import Workspace

        table = "VID Type Ports\n20 common UT:GE0/0/7(D)\n40 common"
        s, transport, block = self.access_session("huawei", extra=" port default vlan 20")
        w = Workspace(s)
        with patch.object(transport, "query", side_effect=[block, table] * 3) as wire:
            for switch in (":new cisco", ":use 2"):
                w.send(":interface config")
                w.send("do sh vl br")
                w.send(switch)
                self.assertTrue(w.current.device.simulation)
                w.send(":use 1")
                with self.assertRaisesRegex(Error, "E3003"):
                    w.send("switchport access vlan 40")
            w.send(":interface config")
            w.send("do sh vl br")
            w.send("switchport access vlan 40")
            w.send(":use 2")
            w.send(":use 1")
            self.assertEqual(w.send(":plan"), "∅")
            self.assertEqual(wire.call_count, 6)

    def test_admin_preview_uses_explicit_scoped_reads_once_and_never_calls_the_device(self):
        for target in ("huawei", "cisco"):
            for before in (True, False):
                for after in (True, False):
                    with self.subTest(target=target, before=before, after=after):
                        ios = target == "cisco"
                        s, t, block = self.access_session(target, up=before)
                        action = (("undo shut" if ios else "no shut") if after else "shut")
                        with self.assertRaisesRegex(Error, "E3003") as missing:
                            s.run(action)
                        self.assertIn("Access", missing.exception.d.render("zh"))
                        self.assertIn(":interface config", missing.exception.d.render("en"))
                        with patch.object(t, "query", return_value=block) as read:
                            s.run("dis th" if ios else ":interface config")
                            read.assert_called_once_with(QUERIES[target]["config"])
                        with patch.object(t, "query", side_effect=AssertionError("no implicit SSH call")):
                            result = s.run(action)
                            self.assertIn("SSH DRY-RUN", result)
                            self.assertIn("write blocked", result)
                            self.assertIn(s.ctx.target, result)
                            native = ("no shutdown" if ios else "undo shutdown") if after else "shutdown"
                            self.assertIn(target + " · " + ("∅" if before == after else native), result)
                            self.assertEqual(result, s.run(":plan"))
                            self.assertEqual(result, s.run(":diff"))
                            self.assertFalse(s.pending)
                            self.assertFalse(s.code)
                            self.assertFalse(s.profile.writable)
                            with self.assertRaisesRegex(Error, "E7003"):
                                s.run(":apply 123456")
                            with self.assertRaisesRegex(Error, "E3003"):
                                s.run(action)
                            self.assertEqual(s.run(":plan"), "∅")

    def test_admin_change_script_cannot_send_native_writes_or_consume_a_confirmation(self):
        for target in ("huawei", "cisco"):
            ios = target == "cisco"
            name = "Gi0/1" if ios else "GE0/0/1"
            mode = "switchport mode access" if ios else "port link-type access"
            config = f"interface {name}\n {mode}\n shutdown\n!\n"
            data = ("dis ip int br\nsys\nint GE0/1\ndis this\nundo shutdown\n" if ios else
                    "sh ip int br\nen\nconf t\nint Gi0/0/1\n:interface config\nno shutdown\n")
            data += ":plan\n:apply 123456\n"
            log, out, err = self.cli(target, data, status=1, replies={3: config})
            self.assertEqual(log, [QUERIES[target][k] for k in ("version", "brief", "config")])
            self.assertEqual(out.count("write blocked"), 2)
            self.assertIn(target + " · " + ("no shutdown" if ios else "undo shutdown"), out)
            self.assertIn("E7003", err)

    def test_admin_preview_does_not_reuse_full_config_or_another_ports_data(self):
        for scoped in (False, True):
            s, t, block = self.access_session("huawei")
            command = "do sh run"
            if scoped:
                command += " int GE0/0/17"
                block += "\ninterface GE0/0/17\n port link-type access\n shutdown\n#"
            with patch.object(t, "query", return_value=block):
                s.run(command)
            with self.assertRaisesRegex(Error, "E3003"):
                s.run("no shut")
            self.assertEqual(s.run(":plan"), "∅")

    def test_admin_preview_expires_when_leaving_or_refreshing_interface(self):
        for line in ("exit", "do sh ver", ":discard", "do sh ip int br"):
            with self.subTest(line=line):
                s, t, block = self.access_session("huawei")
                with patch.object(t, "query", return_value=block):
                    s.run(":interface config")
                self.assertIn("write blocked", s.run("no shut"))
                s.run(line)
                self.assertEqual(s.run(":diff"), "∅")

    def test_admin_preview_refuses_unknown_ambiguous_or_out_of_scope_ports(self):
        for options in ({"name": "MEth9/8/7"}, {"name": "Loopback7"}, {"name": "Vlanif7"},
                        {"name": "GE0/0/7.2"}, {"name": "GE0/7:1"}, {"name": "10GE0/7"},
                        {"name": "GE7"}, {"name": "GE0/1/2/3"}, {"address": "192.0.2.5/24"},
                        {"mode": "trunk"}, {"extra": " ip address 192.0.2.4 24"},
                        {"extra": " undo shutdown"}, {"extra": " shutdown"}, {"extra": " port link-type access"},
                        {"extra": " port trunk pvid vlan 10"}, {"header": False}, {"admin": ""},
                        {"admin": "no shutdown"}, {"vpn": "BRANCH"}, {"up": True, "physical": "*down"},
                        {"physical": "down"}, {"physical": "up"}, {"protocol": "up"}):
            with self.subTest(options=options):
                s, t, block = self.access_session("huawei", **options)
                with patch.object(t, "query", return_value=block):
                    s.run(":interface config")
                with (patch.object(t, "query", side_effect=AssertionError("no implicit read")),
                      self.assertRaisesRegex(Error, "E3003")):
                    s.run("no shutdown")
                self.assertEqual(s.run(":plan"), "∅")

    def test_admin_preview_cannot_use_a_different_context_or_an_old_port_read(self):
        for steps in (("exit", "int GE0/0/7"), ("do sh ver",), ("do sh ip int br",),
                      (":discard", "en", "conf t", "int GE0/0/7"), ("do sh run",), ("bad command",)):
            with self.subTest(steps=steps):
                s, t, block = self.access_session("huawei")
                with patch.object(t, "query", return_value=block):
                    s.run(":interface config")
                for line in steps:
                    if line == "bad command":
                        with self.assertRaises(Error):
                            s.run(line)
                    elif line == "do sh ip int br":
                        with patch.object(t, "query", return_value=sample("huawei", "brief").replace("0/0/1", "0/0/7")):
                            s.run(line)
                    else:
                        s.run(line)
                with self.assertRaisesRegex(Error, "E3003"):
                    s.run("no shut")
                self.assertEqual(s.run(":plan"), "∅")

    def test_changes_require_two_complete_tables_and_never_mix_in_partial_ssh_data(self):
        t = DirectedTransport("huawei")
        s = Session(Remote(t, target="huawei"), "cisco", lang="en")
        self.addCleanup(s.journal.close)
        start = sample("huawei", "brief")
        revised = (start.replace("GE0/0/1", "GE0/0/9").replace("up(s)", "down").replace("EXAMPLE-VPN", "PRIVATE")
                   .replace("198.51.100.1/24", "198.51.100.20/24"))
        s.run("sh ip int br | inc NO_MATCH")
        s.run(":syntax huawei")
        with patch.object(t, "query", return_value=revised):
            s.run("dis ip int br | inc NO_MATCH")
        raw = s.run(":raw")
        previous = t.commands.copy()
        text = s.run(":changes")
        self.assertIn("added 1 · removed 1 · changed 1", text)
        self.assertIn("+ GE0/0/9", text)
        self.assertIn("- GE0/0/1", text)
        self.assertIn("Protocol up(s) → down", text)
        self.assertIn("IP address changed", text)
        self.assertIn("VPN changed", text)
        for old in ("PRIVATE", "EXAMPLE-VPN", "198.51.100."):
            self.assertNotIn(old, text)
        self.assertEqual(raw, s.run(":raw"))
        self.assertEqual(t.commands, previous)
        for invalid in ("GE0/0/1 unassigned up up", "noise", start + "\nGE0/0/9 invalid"):
            with patch.object(t, "query", return_value=invalid):
                s.run("dis ip int br")
            self.assertIn("summary twice", s.run(":changes"))
            s.run("dis ip int br")
            self.assertIn("once more", s.run(":changes"))
        t.fail = "E5002"
        with self.assertRaisesRegex(Error, "E5002"):
            s.run("dis ip int br")
        self.assertIn("summary twice", s.run(":changes"))

    def test_changes_remain_session_local_and_cannot_survive_disconnect(self):
        t = DirectedTransport("cisco")
        s = Session(Remote(t, target="cisco"), "huawei")
        other = Session(Remote(DirectedTransport("cisco"), target="cisco"), "huawei")
        self.addCleanup(s.journal.close)
        self.addCleanup(other.journal.close)
        for _ in range(2):
            s.run("dis ip int br")
        self.assertIn("变化 0", s.run(":changes"))
        self.assertIn("还需查询 2 次", other.run(":changes"))
        self.assertIn(":changes clear", s.complete(":changes "))
        t.fail = "E2001"
        with self.assertRaisesRegex(Error, "E2001"):
            s.run("dis ver")
        self.assertEqual(s.complete(":changes"), [])
        with self.assertRaisesRegex(Error, "E2003"):
            s.run(":changes")
        t.fail = None
        s.run(":reconnect")
        self.assertIn("还需查询 2 次", s.run(":changes"))

    def test_local_changes_are_bounded_and_count_hidden_differences(self):
        from juicenetcli.interface_changes import InterfaceChanges
        from juicenetcli.output import Row

        changes = InterfaceChanges()
        for physical in ("up", "down"):
            changes.observe([Row(f"Gi0/{n}", "unassigned", physical, "down") for n in range(49)])
        report = changes.report(False)
        self.assertIn("changed 49", report)
        self.assertEqual(report.count("PHY up → down"), 20)
        self.assertIn("29 more", report)
        changes.observe([])
        self.assertIn("twice", changes.report(False))

    def test_simulator_observations_compare_the_actual_snapshot(self):
        s = Session(Simulator("cisco"), "huawei")
        self.addCleanup(s.journal.close)
        s.run("dis ip int br")
        s.run("dis ip int br | inc NEVER")
        self.assertIn("4 → 4", s.run(":changes"))
        self.assertIn("SIM", s.run(":changes"))
        self.assertIn("变化 0", s.run(":changes"))
        s.run(":changes clear")
        self.assertIn("还需查询 2 次", s.run(":changes"))
        s.run(":syntax cisco")
        s.run("enable")
        s.run("conf t")
        self.assertIn("do sh ip int br", s.run(":changes"))

    def test_vlan_id_reads_only_the_native_table_and_limits_both_views(self):
        vrp = ("The total number of vlans is : 3\nVID Type Ports\n------------------\n"
               "1 common UT:GE0/0/1(D)\n10 common TG:GE0/0/5(U) GE0/0/6(D)\n"
               "              GE0/0/7(U)\n          UT:Eth-Trunk8(D)\n100 common\n"
               "VID Status Property MAC-LRN Statistics Description\n10 enable private-value")
        ios = ("VLAN Name Status Ports\n---- ------------ --------- ----------------\n"
               "1 default active Gi0/1\n10 staff active Gi0/5, Gi0/6\n"
               "                         Gi0/7, Po8\n1002 fddi-default act/unsup\n"
               "VLAN Type SAID MTU Parent RingNo\n10 private-value")
        for target, command, table, header, line, raw, other in (
            ("huawei", "sh vl id 10", vrp, "VLAN 10", "GE0/0/6  tagged  down", "TG:GE0/0/5(U)", "GE0/0/1"),
            ("cisco", "dis vl 0010", ios, "VID 10", "Gi0/6  ?  ?", "10 staff active Gi0/5", "Gi0/1"),
        ):
            with self.subTest(target=target):
                wire, out, err = self.cli(target, command + "\n:raw\n", replies={2: table})
                self.assertEqual(wire, [QUERIES[target]["version"], QUERIES[target]["vlans"]])
                self.assertIn(header, out)
                self.assertIn(line, out)
                self.assertIn(raw, out)
                self.assertNotIn(other, out)
                self.assertNotIn("private-value", out + err)
                if target == "huawei":
                    self.assertIn("Eth-Trunk8  untagged  down", out)
                    self.assertIn("GE0/0/7  tagged  up", out)
                else:
                    self.assertIn("Po8  ?  ?", out)
                    self.assertIn("staff", out)
                    self.assertNotIn("untagged", out)

    def test_vlan_id_accepts_vid_ports_and_local_do_but_never_assumes_membership(self):
        table = "VID Ports\n1 UT:100GE1/0/9(D)\n4094\n"
        wire, out, err = self.cli("huawei", "enable\nconf t\ndo sh vlan id 4094\n", replies={2: table})
        self.assertFalse(err)
        self.assertEqual(wire, ["display version", "display vlan"])
        self.assertIn("VLAN 4094", out)
        self.assertIn("未列出端口", out)
        self.assertNotIn("100GE", out)
        wire, out, err = self.cli("cisco", "sys\ndis vl 1\n", replies={2: "VLAN Name Status Ports\n1 default active"})
        self.assertFalse(err)
        self.assertEqual(wire, ["show version", "show vlan"])
        self.assertIn("未列出端口", out)

    def test_vlan_id_fails_closed_on_ambiguous_rows_and_forgets_prior_raw(self):
        vrp = "VID Type Ports\n10 common TG:GE1/0/2(U)\n"
        ios = "VLAN Name Status Ports\n10 staff active Gi1/0/2\n"
        for target, command, rows in (
            ("huawei", "sh vl id 10", [vrp + "10 common", vrp * 2, vrp + "  UT:Gi1/0/2(U)",
                                      vrp + "1 common GE2/0/4(U)", vrp + "  TG:", vrp.replace("(U)", "(X)"),
                                      vrp.replace("10 common", "100 common"), vrp.replace("10 common", "10"),
                                      "The total number of vlans is : 2\n" + vrp, vrp + "private-value"]),
            ("cisco", "dis vlan 10", [ios + "10 staff active", ios * 2, ios + "  GE1/0/2",
                                      ios + "  Gi2/0/9,", ios + "1 default missing", ios + "  private-value",
                                      ios.replace("10 staff", "100 staff"), ios.splitlines()[1],
                                      ios + "4095 private-value active", ios + "    Gi1/0/2, Gi1/0/4"]),
        ):
            for n, table in enumerate(rows):
                with self.subTest(target=target, n=n):
                    wire, out, err = self.batch(target, command, replies={2: table}, status=1)
                    self.assertEqual(wire, [QUERIES[target]["version"], QUERIES[target]["vlans"]])
                    self.assertFalse(out)
                    self.assertIn("E4002", err)
                    self.assertNotIn("private-value", err)
        transport = DirectedTransport("huawei")
        session = Session(Remote(transport, target="huawei"), "cisco")
        self.addCleanup(session.journal.close)
        with patch.object(transport, "query", side_effect=[vrp, vrp * 2]):
            session.run("sh vlan id 10")
            self.assertIn("GE1/0/2", session.run(":raw"))
            with self.assertRaisesRegex(Error, "E4002"):
                session.run("sh vlan id 10")
            self.assertEqual(session.run(":raw"), "∅")
            self.assertEqual(session.profile.support("vlans"), Support.UNKNOWN)

    def test_vlan_id_invalid_forms_stop_before_ssh(self):
        for target, version, prefix in (("huawei", "sh ver", "sh vl id "), ("cisco", "dis ver", "dis vl ")):
            for value in ("0", "4095", "-1", "00001", "１０", "10,12", "10 to 12", "1 | inc up", "1;exit", "1\nsave"):
                wire, out, err = self.batch(target, version, prefix + value, status=1)
                self.assertFalse(wire or out)
                self.assertIn("-c 2", err)
            wire, out, err = self.batch(target, prefix + "10", options=("--json",), status=1)
            self.assertFalse(wire)
            self.assertEqual(json.loads(out)["results"], [])
        wire, out, err = self.batch("huawei", "sh vl id", status=1)
        self.assertFalse(wire or out)

    def test_vlan_id_simulator_limits_copied_state_only(self):
        for target, syntax, command in (("huawei", "cisco", "sh vl id "), ("cisco", "huawei", "dis vl ")):
            session = Session(Simulator(target), syntax)
            self.addCleanup(session.journal.close)
            before = session.device.snapshot()
            self.assertIn("SIM", session.run(command + "1"))
            self.assertEqual(len(session.run(":raw").splitlines()), 2)
            with self.assertRaisesRegex(Error, "E4002"):
                session.run(command + "4094")
            self.assertEqual(session.run(":raw"), "∅")
            self.assertEqual(session.device.snapshot(), before)

    def test_vlan_brief_matches_whole_vlans_across_wrapped_lines_and_retains_tagging(self):
        vrp = ("VID Type Ports\n1 common UT:GE0/0/1(U)\n10 common TG:GE0/0/5(U)\n"
               "           GE0/0/6(D)\n        UT:GE0/0/7(U)\n100 common\n"
               "VID Status Property MAC-LRN Statistics Description\n10 enable private-value")
        ios = ("VLAN Name Status Ports\n1 default active Gi0/1\n10 staff active Gi0/5, Gi0/6\n"
               "                         Gi0/7, Po8\n1002 fddi-default act/unsup\nVLAN Type SAID MTU\n10 private-value")
        for target, before, query, table, ports, excluded in (
            ("huawei", ("en",), "sh vl br | inc down", vrp, "TG:GE0/0/5(up), TG:GE0/0/6(down), UT:GE0/0/7(up)", "GE0/0/1"),
            ("cisco", (), "dis vl br | inc Po8", ios, "Gi0/5, Gi0/6, Gi0/7, Po8", "Gi0/1"),
        ):
            with self.subTest(target=target):
                wire, out, err = self.batch(target, *before, query, replies={2: table})
                self.assertEqual(wire, [QUERIES[target]["version"], QUERIES[target]["vlans"]])
                self.assertIn("include · 1/3", out)
                self.assertIn(ports, out)
                self.assertNotIn(excluded, out)
                self.assertNotIn("private-value", out + err)
                flattened = [" ".join(line.split()) for line in out.splitlines()]
                self.assertEqual(flattened[-2], ("VLAN" if target == "huawei" else "VID") + " Name Status Ports")
                self.assertEqual(flattened[-1], ("10 ? ? " if target == "huawei" else "10 staff active ") + ports)
                if target == "cisco":
                    self.assertNotIn("TG:", out)
                wire, out, err = self.cli(target, "\n".join((*before, query, ":raw", "")), replies={2: table})
                self.assertEqual(len(wire), 2)
                self.assertIn(excluded, out)
                self.assertNotIn("private-value", out + err)

    def test_vlan_brief_rejects_bad_hidden_records_and_preserves_plain_table_queries(self):
        for target, prefix, before, table in (
            ("huawei", "sh vl", ("en",), "VID Ports\n1 UT:GE1/0/1(U)\n2 TG:GE2/0/1(X)"),
            ("cisco", "dis vl", (), "VLAN Name Status Ports\n1 default active Gi0/1\n2 alt active Gi0/2,GE0/2"),
        ):
            wire, out, err = self.batch(target, *before, prefix + " br | inc MISSING", replies={2: table}, status=1)
            self.assertEqual(len(wire), 2)
            self.assertFalse(out)
            self.assertIn("E4002", err)
            wire, out, err = self.batch(target, prefix, replies={2: table})
            self.assertIn(table, out)
            self.assertEqual(len(wire), 2)
            wire, out, err = self.batch(target, *before, prefix + " br", options=("--json",), status=1)
            self.assertFalse(wire)
            self.assertEqual(json.loads(out)["results"], [])
            wire, out, err = self.batch(target, *before, prefix + " br 10", status=1)
            self.assertFalse(wire or out)
        wire, out, err = self.batch("huawei", "sh vl br", status=1)
        self.assertFalse(wire or out)
        self.assertIn("E1002", err)

    def test_vlan_brief_does_not_infer_empty_vlan_status_or_name(self):
        table = "The total number of vlans is : 2\nVID Ports\n4000\n1 UT:GE1/0/5(U)"
        _, out, err = self.cli("huawei", "en\nconf t\ndo sh vl br | exc GE1\n", replies={2: table})
        self.assertIn("exclude · 1/2", out)
        self.assertIn("4000 ? ? -", " ".join(out.split()))
        self.assertNotIn("active", out + err)

    def test_vlan_brief_simulation_and_completion_avoid_observed_state_claims(self):
        for target, syntax, query in (("huawei", "cisco", "sh vl br"), ("cisco", "huawei", "dis vl br")):
            session = Session(Simulator(target), syntax)
            self.addCleanup(session.journal.close)
            if syntax == "cisco":
                session.run("enable")
            before = session.device.snapshot()
            self.assertIn("brief", session.complete(query[:-2]))
            self.assertIn("include", session.complete(query + " | i"))
            self.assertNotIn("include", session.complete(query[:-2] + " | i"))
            out = session.run(query + " | inc MISSING")
            self.assertIn("SIM", out)
            self.assertIn("include · 0/", out)
            self.assertNotIn("GigabitEthernet", out)
            self.assertIn("GigabitEthernet", session.run(":raw"))
            self.assertEqual(before, session.device.snapshot())

    def test_single_ip_interface_scopes_raw_and_checks_every_record(self):
        for target, command, port, other in (
            ("huawei", "sh ip int Gi0/0/1 br", "GE0/0/1", "Vlanif10"),
            ("cisco", "dis ip int GE 0/1", "GigabitEthernet0/1", "Vlan10"),
        ):
            with self.subTest(target=target):
                wire, out, err = self.cli(target, command + "\n:raw\n")
                self.assertEqual(wire, [QUERIES[target]["version"], QUERIES[target]["brief"]])
                self.assertEqual(out.count(port), 2)
                self.assertNotIn(other, out + err)
                self.assertNotIn("EXAMPLE-VPN", out + err)
                wire, out, err = self.batch(target, command, options=("--json",))
                result = json.loads(out)["results"][0]
                self.assertEqual((result["total"], result["filter"]), (2, "interface"))
                self.assertEqual([r["name"] for r in result["interfaces"]], [port])
                data = sample(target, "brief")
                for table in (data.replace(other, "GE9/0/"), data + "\n" + data.splitlines()[-1],
                              "\n".join(data.splitlines()[1:]), data.replace(port, port + "0")):
                    wire, out, err = self.batch(target, command, replies={2: table}, status=1)
                    self.assertEqual(len(wire), 2)
                    self.assertFalse(out)
                    self.assertIn("E4002", err)

    def test_single_ip_interface_never_reuses_raw_and_does_not_select_by_substring(self):
        for target, syntax, command, missing in (
            ("huawei", "cisco", "sh ip int Vlan10 br", "sh ip int Vlan1 br"),
            ("cisco", "huawei", "dis ip int Vlanif10", "dis ip int Vlanif1"),
        ):
            transport = DirectedTransport(target)
            s = Session(Remote(transport, target=target), syntax)
            self.addCleanup(s.journal.close)
            self.assertIn("单接口", s.run(command))
            self.assertIn("Vlan", s.run(":raw"))
            with self.assertRaisesRegex(Error, "E4002"):
                s.run(missing)
            self.assertEqual(s.run(":raw"), "∅")
            self.assertEqual(transport.commands, [QUERIES[target]["version"], *[QUERIES[target]["brief"]] * 2])
            for bad in (command + " | inc up", command + " extra", command + ";save"):
                wire, out, err = self.batch(target, bad, status=1)
                self.assertFalse(wire or out)
                self.assertIn("-c 1", err)

    def test_single_ip_interface_local_config_views_and_simulation(self):
        for target, syntax, before, command, name in (
            ("huawei", "cisco", ("enable", "conf t"), "do sh ip int Gi0/0/1 br", "GigabitEthernet0/0/1"),
            ("cisco", "huawei", ("sys",), "dis ip int GE0/1", "GigabitEthernet0/1"),
        ):
            wire, out, err = self.cli(target, "\n".join((*before, command, "")))
            self.assertEqual(len(wire), 2)
            self.assertIn("单接口", out)
            self.assertNotIn("Vlan", out + err)
            s = Session(Simulator(target), syntax)
            self.addCleanup(s.journal.close)
            for line in before:
                s.run(line)
            state = s.device.snapshot()
            self.assertEqual(s.complete(command + " "), ["<cr>"])
            if syntax == "cisco":
                self.assertEqual(s.complete("do sh ip int Gi 0/0/1 b"), ["brief"])
            view = s.run(command)
            self.assertIn("SIM", view)
            self.assertIn(name, view)
            self.assertIn(name, s.run(":raw"))
            self.assertNotIn(name[:-1] + "2", s.run(":raw"))
            self.assertEqual(s.device.snapshot(), state)

    def test_route_lookup_only_sends_an_allowlisted_read_and_limits_both_views(self):
        vrp = ("Routing Tables: Public\nDestinations : 3 Routes : 3\n"
               "Destination/Mask Proto Pre Cost Flags NextHop Interface\n"
               "0.0.0.0/0 Static 60 0 RD 192.0.2.1 GE1/0/3\n"
               "198.51.100.0/24 Static 63 8 RD 192.0.2.2 GE1/0/4\n"
               "198.51.100.128/25 OSPF 10 7 D 192.0.2.3 GE1/0/5")
        ios = ("Gateway of last resort is 192.0.2.1 to network 0.0.0.0\n"
               "S* 0.0.0.0/0 [1/0] via 192.0.2.1\n"
               "S 198.51.100.0/24 [3/8] via 192.0.2.2, Gi1/4\n"
               "O 198.51.100.128/25 [110/7] via 192.0.2.3, 00:03:00, Gi1/5")
        for target, query, table, label, source in (
            ("huawei", "sh ip ro 198.51.100.128", vrp, "Prefix", "VRP Pre"),
            ("cisco", "dis ip rou 198.51.100.128", ios, "Destination/Mask", "IOS AD"),
        ):
            wire, out, err = self.cli(target, query + "\n:raw\n", replies={2: table})
            self.assertEqual(wire, [QUERIES[target]["version"], QUERIES[target]["routes"]])
            self.assertEqual(out.count("198.51.100.128/25"), 2)
            self.assertEqual(out.count("192.0.2.3"), 2)
            self.assertIn(label, out)
            self.assertIn(source, out)
            self.assertNotIn("192.0.2.2", out + err)
            self.assertNotIn("0.0.0.0/0", out + err)
            wire, out, err = self.batch(target, query, replies={2: table + "\nprivate-value"}, status=1)
            self.assertFalse(out)
            self.assertIn("E4002", err)
            self.assertNotIn("private-value", err)
            wire, out, err = self.batch(target, QUERIES["cisco" if target == "huawei" else "huawei"]["routes"],
                                        replies={2: table})
            self.assertIn(table, out)
            self.assertEqual(len(wire), 2)

    def test_route_lookup_rejects_invalid_input_before_opening_ssh(self):
        for target, prefix in (("huawei", "sh ip ro "), ("cisco", "dis ip rou ")):
            for bad in ("192.0.2", "010.2.3.4", "10.0.0.256", "10.0.0.1; save", "10.0.0.1 | inc up",
                        "example.invalid", "2001:db8::1", "-1", "1\nexit"):
                wire, out, err = self.batch(target, prefix + bad, status=1)
                self.assertFalse(wire or out)
                self.assertIn("-c 1", err)
            wire, out, err = self.batch(target, prefix + "192.0.2.1", options=("--json",), status=1)
            self.assertFalse(wire)
            self.assertEqual(json.loads(out)["results"], [])

    def test_route_lookup_forgets_raw_after_failure_and_never_mutates_the_simulator(self):
        table = "Gateway of last resort is not set\nC 192.0.2.0/24 is directly connected, Gi0/7"
        transport = DirectedTransport("cisco")
        session = Session(Remote(transport, target="cisco"), "huawei")
        self.addCleanup(session.journal.close)
        with patch.object(transport, "query", side_effect=[table, table]):
            session.run("sys")
            session.run("display ip routing-table 192.0.2.5")
            self.assertIn("Gi0/7", session.run(":raw"))
            with self.assertRaisesRegex(Error, "E4002"):
                session.run("display ip routing-table 198.51.100.1")
            self.assertEqual(session.run(":raw"), "∅")
        sim = Simulator("huawei")
        state = sim.snapshot()
        state.routes = {("0.0.0.0/0", "192.0.2.1"), ("203.0.113.0/24", "192.0.2.2")}
        s = Session(sim, "cisco")
        self.addCleanup(s.journal.close)
        with patch.object(sim, "snapshot", return_value=state):
            s.run("en")
            s.run("conf t")
            out = s.run("do sh ip ro 203.0.113.47")
            self.assertIn("SIM", out)
            self.assertIn("192.0.2.2", out)
            self.assertNotIn("192.0.2.1", s.run(":raw"))
            self.assertEqual(len(state.routes), 2)

    def test_ssh_help_shows_only_local_view_actions_and_never_starts_queries(self):
        for target in ("huawei", "cisco"):
            ios = target == "huawei"
            syntax = "cisco" if ios else "huawei"
            for lang in ("zh", "en"):
                t = DirectedTransport(target)
                s = Session(Remote(t, target=target), syntax, lang=lang)
                self.addCleanup(s.journal.close)
                help_text = s.run(":help")
                self.assertIn("SSH", help_text)
                self.assertIn("sh ip int br" if ios else "dis ip int br", help_text)
                self.assertIn("sh ip ro" if ios else "dis ip rou", help_text)
                self.assertIn("sh vlan id" if ios else "dis vlan", help_text)
                self.assertIn("只读" if lang == "zh" else "read-only", help_text)
                self.assertIn("模拟器" if lang == "zh" else "simulator", help_text)
                for text in (help_text, "\n".join(s.complete(":"))):
                    for word in (":rollback", ":verify", ":apply", ":alternative", ":fault", ":route-impact"):
                        self.assertNotIn(word, text)
                for word in (":raw", ":changes", ":device info", ":sessions", ":disconnect", ":exit", ":plan"):
                    self.assertIn(word, help_text)
                self.assertNotIn(":interface config", help_text)
                self.assertNotIn("do sh", help_text)
                self.assertNotIn("sh run", help_text)
                self.assertEqual(t.commands, [QUERIES[target]["version"]])
                if ios:
                    s.run("en")
                    self.assertIn("sh run", s.run(":help"))
                    self.assertIn("sh vl br", s.run(":help"))
                s.run("sh ip int br" if ios else "dis ip int br")
                s.run("conf t" if ios else "sys")
                self.assertIn("do sh ip int br" if ios else "dis ip int br", s.run(":help"))
                glob = s.complete("")
                for item in ("ip", "vlan", "no", "undo"):
                    self.assertNotIn(item, glob)
                self.assertIn("interface", glob)
                self.assertIn("hostname" if ios else "sysname", glob)
                s.run("int Gi0/0/1" if ios else "int GE0/1")
                help_text = s.run(":help")
                self.assertIn(":interface config", help_text)
                self.assertIn(":interface status", help_text)
                self.assertIn("do sh vl br" if ios else "dis vl br", help_text)
                self.assertIn("预览" if lang == "zh" else "preview", help_text)
                self.assertNotIn("GigabitEthernet0/1", help_text)
                self.assertNotIn("GE0/0/1", help_text)
                self.assertNotIn("description", s.complete(""))
                self.assertIn("shutdown", s.complete(""))
                self.assertEqual(s.complete("switchport " if ios else "port "), ["access" if ios else "default"])
                self.assertEqual(s.complete("no " if ios else "undo "), ["shutdown"])
                self.assertEqual(t.commands, [QUERIES[target]["version"], QUERIES[target]["brief"]])

    def test_help_follows_syntax_and_offline_state_and_keeps_simulator_commands(self):
        transport = DirectedTransport("huawei")
        s = Session(Remote(transport, target="huawei"), "cisco")
        self.addCleanup(s.journal.close)
        s.run(":syntax native")
        text = s.run(":help")
        self.assertIn("dis ip int br", text)
        self.assertNotIn("sh ip int br", text)
        transport.fail = "E2006"
        with self.assertRaisesRegex(Error, "E2006"):
            s.run("dis ver")
        help_text = s.run(":help")
        self.assertIn(":reconnect", help_text)
        self.assertNotIn("dis ip int br", help_text)
        self.assertEqual(transport.commands, ["display version"] * 2)
        sim = Session(Simulator("huawei"), "cisco")
        self.addCleanup(sim.journal.close)
        for item in (":rollback", ":apply", ":fault", ":verify"):
            self.assertIn(item, sim.run(":help"))
        sim.run("en")
        sim.run("conf t")
        self.assertIn("vlan", sim.complete(""))
        self.assertIn("ip", sim.complete(""))

    def test_ssh_interactive_starter_only_advertises_the_active_syntax_without_reading(self):
        from juicenetcli.terminal import shell

        for syntax in ("huawei", "cisco"):
            t = DirectedTransport("huawei")
            s = Session(Remote(t, target="huawei"), syntax)
            self.addCleanup(s.journal.close)
            terminal = io.StringIO("")
            out = io.StringIO()
            with (patch("sys.stdin", terminal), patch("juicenetcli.terminal.is_console", return_value=True),
                  patch("juicenetcli.terminal.reader", return_value=lambda _: ":exit"), redirect_stdout(out)):
                self.assertEqual(shell(s, terminal), 0)
            examples = out.getvalue()
            self.assertIn("sh ver" if syntax == "cisco" else "dis ver", examples)
            self.assertIn("sh ip int br" if syntax == "cisco" else "dis ip int br", examples)
            self.assertNotIn("dis ip int br" if syntax == "cisco" else "sh ip int br", examples)
            self.assertNotIn(":apply", examples)
            self.assertEqual(t.commands, ["display version"])

    def test_pinned_summary_survives_multiple_reads_and_unpin_restores_adjacent_comparisons(self):
        t = DirectedTransport("huawei")
        s = Session(Remote(t, target="huawei"), "cisco")
        self.addCleanup(s.journal.close)
        before = sample("huawei", "brief")
        middle = before.replace("198.51.100.1/24", "192.0.2.7/25")
        latest = middle.replace("EXAMPLE-VPN", "UNSHOWN")
        with patch.object(t, "query", side_effect=[before, middle, latest, latest]) as wire:
            self.assertIn(":changes pin", s.complete(":changes p"))
            self.assertIn(":changes unpin", s.complete(":changes u"))
            s.run("sh ip int Gi0/0/1 b")
            self.assertIn("2", s.run(":changes pin"))
            self.assertIn("还需查询 1 次", s.run(":changes"))
            s.run("sh ip int br | inc MISSING")
            self.assertIn("已有固定基准", s.run(":changes pin"))
            s.run("sh ip int br | inc MISSING")
            diff = s.run(":changes")
            self.assertIn("IP 地址变化", diff)
            self.assertIn("VPN 变化", diff)
            self.assertIn("固定基准", diff)
            for value in ("198.51.100.1", "192.0.2.7", "EXAMPLE-VPN", "UNSHOWN"):
                self.assertNotIn(value, diff)
            s.run(":changes unpin")
            adjacent = s.run(":changes")
            self.assertNotIn("IP 地址变化", adjacent)
            self.assertIn("VPN 变化", adjacent)
            self.assertNotIn("固定基准", adjacent)
            s.run(":changes pin")
            s.run("sh ip int br")
            self.assertIn("变化 0", s.run(":changes"))
            self.assertEqual(wire.call_count, 4)

    def test_invalid_read_or_disconnect_drops_the_pinned_snapshot_and_simulator_stays_local(self):
        t = DirectedTransport("cisco")
        s = Session(Remote(t, target="cisco"), "huawei", lang="en")
        self.addCleanup(s.journal.close)
        for failure in ("invalid", "disconnect"):
            s.run("dis ip int br")
            self.assertIn("Pinned", s.run(":changes pin"))
            if failure == "invalid":
                with patch.object(t, "query", return_value="unsupported"):
                    s.run("dis ip int br")
                self.assertIn("No pinned", s.run(":changes unpin"))
                self.assertIn("twice", s.run(":changes"))
            else:
                t.fail = "E2006"
                with self.assertRaisesRegex(Error, "E2006"):
                    s.run("dis ver")
                t.fail = None
                s.run(":reconnect")
                self.assertIn("No pinned", s.run(":changes unpin"))
        sim = Session(Simulator("cisco"), "huawei")
        self.addCleanup(sim.journal.close)
        sim.run("dis ip int br")
        self.assertIn("SIM", sim.run(":changes pin"))
        sim.run("dis ip int br")
        self.assertIn("SIM", sim.run(":changes"))
        sim.run(":changes clear")
        self.assertIn("还需查询 2 次", sim.run(":changes"))

    def test_stats_only_counts_selected_rows_in_both_directions_without_values(self):
        for target, command, port in (("huawei", "sh ip int br", "sh ip int Vlan10 br"),
                                      ("cisco", "dis ip int br", "dis ip int Vlanif10")):
            with self.subTest(target=target):
                version = "sh ver" if target == "huawei" else "dis ver"
                log, out, err = self.batch(target, version, command, command + "|inc down", port,
                                           command + " | inc ABSENT", options=("--stats-only",))
                self.assertEqual(log, [QUERIES[target]["version"]] + [QUERIES[target]["brief"]] * 4)
                self.assertFalse(err)
                self.assertEqual(len(out.splitlines()), 1)
                doc = json.loads(out)
                results = []
                for idx, up, down in ((2, 1, 1), (3, 0, 1), (4, 1, 0), (5, 0, 0)):
                    counts = {"up": up, "down": down}
                    results.append({"command_index": idx, "total": 2, "selected": up + down, "physical": counts,
                                    "protocol": counts, "admin_down": down, "unassigned": down})
                self.assertEqual(doc, {"schema_version": 1, "version": __version__, "transport": "ssh",
                                       "ok": True, "mode": "stats", "results": results, "error": None})

    def test_stats_only_drops_all_earlier_counts_after_a_failed_read(self):
        bad = sample("huawei", "brief") + "\nLoopback411 PRIVATE\n"
        log, out, err = self.batch("huawei", "sh ip int br", "sh ip int br | inc up", "sh ver",
                                   options=("--stats-only",), replies={3: bad}, status=1)
        self.assertEqual(log, ["display version", "display ip interface brief", "display ip interface brief"])
        self.assertFalse(err)
        doc = json.loads(out)
        self.assertEqual(doc, {"schema_version": 1, "version": __version__, "transport": "ssh", "ok": False,
                               "mode": "stats", "results": [],
                               "error": {"code": "E4002", "stage": "query", "command_index": 2}})

    def test_stats_only_keeps_sensitive_filter_rejection_without_leaking_the_term(self):
        log, out, err = self.batch("huawei", "sh ip int br", "sh ip int br | inc SECRET",
                                   options=("--stats-only",), status=1)
        self.assertFalse(log or err)
        self.assertNotIn("SECRET", out)
        doc = json.loads(out)
        self.assertEqual(doc["results"], [])
        self.assertEqual(doc["error"], {"code": "E7002", "stage": "input", "command_index": 2})

    def test_stats_only_needs_ip_inventory_and_refuses_other_actions_before_ssh(self):
        for commands in (("sh ver",), ("sh ip int br", "enable", "sh run"), ("sh ip int br", "sh int")):
            log, out, err = self.batch("huawei", *commands, options=("--stats-only",), status=1)
            self.assertFalse(log or err)
            doc = json.loads(out)
            self.assertFalse(doc["ok"])
            self.assertEqual(doc["error"]["stage"], "input")
            self.assertEqual(doc["error"]["code"], "E1003")
            self.assertEqual(doc["results"], [])

    def test_stats_only_rejects_incompatible_output_flags_before_both_transports(self):
        for args in (["connect", "edge.example.invalid", "--target", "huawei"],
                     ["ensp-connect", "missing.topo", "--node", "Unknown"]):
            for options in ([], ["-c", "sh ip int br", "--json"], ["-c", "sh ip int br", "--verify-only"],
                            ["-c", "sh ip int br", "--expect-file", "private-value.json"]):
                with (patch("sys.argv", ["jncli", *args, "--stats-only", *options]),
                      patch("juicenetcli.ssh.OpenSSH") as ssh, patch("juicenetcli.main.Journal") as journal,
                      patch("socket.socket") as sock, redirect_stderr(io.StringIO()) as err,
                      self.assertRaises(SystemExit) as status):
                    main()
                self.assertEqual(status.exception.code, 2)
                self.assertNotIn("private-value", err.getvalue())
                ssh.assert_not_called()
                journal.assert_not_called()
                sock.assert_not_called()

    def test_local_stats_use_last_full_ip_read_even_for_filtered_or_pinned_commands(self):
        t = DirectedTransport("huawei")
        s = Session(Remote(t, target="huawei"), "cisco")
        self.addCleanup(s.journal.close)
        before = sample("huawei", "brief")
        after = before.replace("*down", "up").replace("198.51.100.1/24", "unassigned")
        with patch.object(t, "query", side_effect=[before, after]) as wire:
            self.assertIn(":stats", s.complete(":sta"))
            self.assertIn(":stats", s.run(":help"))
            self.assertIn("请先查询", s.run(":stats"))
            s.run("sh ip int br | inc ABSENT")
            s.run(":changes pin")
            self.assertIn("管理关闭 1 · 未分配地址 1", s.run(":stats"))
            s.run("sh ip int Gi0/0/1 br")
            stats = s.run(":stats")
            self.assertEqual(stats, "[最近一次 IP 摘要 · 筛选前] 2 个接口\n物理 · up 2 · down 0\n"
                                    "协议 · up 1 · down 1\n管理关闭 0 · 未分配地址 2")
            self.assertEqual(stats, s.run(":stats"))
            self.assertIn("固定基准", s.run(":changes"))
            s.run(":changes clear")
            self.assertIn("请先查询", s.run(":stats"))
            self.assertEqual(wire.call_count, 2)

    def test_local_stats_count_ios_admin_and_clear_on_invalid_reads_and_disconnects(self):
        t = DirectedTransport("cisco")
        s = Session(Remote(t, target="cisco"), "huawei", lang="en")
        self.addCleanup(s.journal.close)
        s.run("dis ip int br")
        self.assertEqual(s.run(":stats"), "[Last IP summary · before filtering] 2 interfaces\n"
                         "Physical · up 1 · down 1\nProtocol · up 1 · down 1\nAdmin down 1 · Unassigned 1")
        with patch.object(t, "query", return_value="unsupported"):
            s.run("dis ip int br")
        self.assertIn("summary first", s.run(":stats"))
        s.run("dis ip int br")
        t.fail = "E2006"
        with self.assertRaisesRegex(Error, "E2006"):
            s.run("dis ver")
        self.assertNotIn(":stats", s.complete(":sta"))
        t.fail = None
        s.run(":reconnect")
        self.assertIn("summary first", s.run(":stats"))

    def test_local_stats_simulation_does_not_invent_link_status(self):
        for target, syntax, cmd, lang in (("cisco", "huawei", "dis ip int br", "en"),
                                          ("huawei", "cisco", "sh ip int br", "zh")):
            sim = Session(Simulator(target), syntax, lang=lang)
            self.addCleanup(sim.journal.close)
            sim.run(cmd)
            stats = sim.run(":stats")
            self.assertIn("SIM", stats)
            self.assertIn("Link state unknown" if lang == "en" else "链路状态未知", stats)
            self.assertNotIn("Protocol", stats)
            self.assertNotIn("物理", stats)

    def translate(self, target, *commands, options=(), status=0, structured=True):
        argv = ["jncli", "translate", "--target", target, *options]
        if structured:
            argv.append("--json")
        for command in commands:
            argv.extend(("-c", command))
        out, err = io.StringIO(), io.StringIO()
        with (patch("sys.argv", argv), patch("sys.stdin", None), patch("socket.socket") as sock,
              patch("juicenetcli.ssh.OpenSSH") as ssh, patch("subprocess.Popen") as proc,
              patch("juicenetcli.main.Journal") as journal, patch("juicenetcli.ensp_live.console_target") as topo,
              redirect_stdout(out), redirect_stderr(err)):
            self.assertEqual(main(), status, out.getvalue() + err.getvalue())
        for stub in (sock, ssh, proc, journal, topo):
            stub.assert_not_called()
        for value in ("PRIVATE", "192.0.2.7", "Gi0/0/1", "Traceback"):
            self.assertNotIn(value, out.getvalue() + err.getvalue())
        if not structured:
            self.assertFalse(out.getvalue() if status else err.getvalue())
            return err.getvalue() if status else out.getvalue()
        self.assertEqual(err.getvalue(), "")
        self.assertEqual(len(out.getvalue().splitlines()), 1)
        result = json.loads(out.getvalue())
        self.assertEqual(result["version"], __version__)
        self.assertEqual(result["schema_version"], 1)
        self.assertIs(result["ok"], status == 0)
        self.assertIs(result["offline"], True)
        self.assertEqual(result["transport"], "ensp" if target == "ensp" else "ssh")
        self.assertEqual(result["vendor"], "huawei" if target == "ensp" else target)
        return result

    def test_translate_predicted_reads_equal_intercepted_ssh_in_both_directions(self):
        for vendor, commands in (
            ("huawei", ["en", "sh ver", "sh ip int br | inc PRIVATE", "sh ver", "sh run", "disable", "sh ver"]),
            ("huawei", ["sh ip int Gi0/0/1 br", "sh ver", "sh ver"]),
            ("cisco", ["dis ip int br", "dis ver", "dis cur", "dis ip int Vlanif10"]),
            ("cisco", ["dis ver", "dis ver", "dis ip int br | exc unassigned"]),
        ):
            with self.subTest(vendor=vendor, commands=commands):
                doc = self.translate(vendor, *commands)
                log, _, _ = self.batch(vendor, *commands)
                self.assertEqual(doc["commands"], log)
                self.assertEqual(doc["reads_config"], QUERIES[vendor]["config"] in log)
                self.assertEqual(len(doc["steps"]), len(commands))
                for i, step in enumerate(doc["steps"], 1):
                    self.assertEqual(step["command_index"], i)
                    self.assertEqual(step["syntax"], "cisco" if vendor == "huawei" else "huawei")
                    if commands[i - 1] in ("en", "disable"):
                        self.assertIsNone(step["native_index"])
                    else:
                        self.assertIn(step["native_index"], range(1, len(log) + 1))

    def test_translate_distinguishes_local_scope_filters_and_full_device_reads(self):
        doc = self.translate("huawei", "en", "sh ver", "sh ip int Gi0/0/1 br", "sh int stat | inc down",
                             "sh vl br | exc PRIVATE", "sh vlan id 10", "sh ip ro 192.0.2.7", "sh run int Gi0/0/1")
        self.assertEqual(doc["commands"], ["display version", "display ip interface brief", "display interface",
                                           "display vlan", "display vlan", "display ip routing-table",
                                           "display current-configuration"])
        self.assertTrue(doc["reads_config"])
        self.assertEqual([s["native_index"] for s in doc["steps"]], [None, 1, 2, 3, 4, 5, 6, 7])
        self.assertEqual([s["local"] for s in doc["steps"]], [
            ["enable"], [], ["interface"], ["port_status", "include"], ["vlan_brief", "exclude"],
            ["vlan_id"], ["longest_prefix"], ["interface"]])
        text = self.translate("huawei", "en", "sh run int Gi0/0/1", structured=False)
        for token in ("离线", "完整配置", "display current-configuration", "display version", "-c 1", "-c 2"):
            self.assertIn(token, text)
        reverse = self.translate("cisco", "dis int GE0/1", "dis cur int GE0/1", options=("--lang", "en"),
                                 structured=False)
        for token in ("Offline", "full configuration", "show interfaces", "show running-config", "show version"):
            self.assertIn(token, reverse)

    def test_translate_ensp_uses_console_grammar_and_reuses_only_an_initial_version(self):
        doc = self.translate("ensp", "sh ver", "dis ip int br | inc PRIVATE", "sh ip int Vlan1 br", "dis ver")
        self.assertEqual(doc["commands"], ["display version", "display ip interface brief",
                                           "display ip interface brief", "display version"])
        self.assertEqual([s["syntax"] for s in doc["steps"]], ["cisco", "huawei", "cisco", "huawei"])
        self.assertEqual([s["local"] for s in doc["steps"]], [[], ["include"], ["interface"], []])
        doc = self.translate("ensp", "sh ip int br", "sh ver")
        self.assertEqual(doc["commands"], ["display version", "display ip interface brief", "display version"])
        self.assertEqual([s["native_index"] for s in doc["steps"]], [2, 3])
        self.assertFalse(doc["reads_config"])
        native = self.translate("cisco", "sh ip int br", options=("--syntax", "native"))
        self.assertEqual(native["commands"], ["show version", "show ip interface brief"])

    def test_translate_rejects_entire_request_without_echoing_input_or_contacting_any_target(self):
        for target, inputs, options in (
            ("ensp", ("sh ver", "sh int"), ()), ("ensp", ("dis ver", "sh ip int br"), ("--syntax", "huawei")),
            ("huawei", ("en",), ()), ("huawei", ("sh ver", "conf t"), ()),
            ("cisco", ("dis ver", "sys"), ()), ("huawei", ("sh ver", "sh run"), ()),
            ("huawei", ("sh ip int br", "sh ver; PRIVATE"), ()), ("cisco", ("dis ver", ":raw"), ()),
            ("ensp", ("sh ver", "dis ip int br | inc PRIVATE; x"), ()),
        ):
            with self.subTest(target=target, inputs=inputs):
                doc = self.translate(target, *inputs, options=options, status=1)
                self.assertEqual(doc["commands"], [])
                self.assertEqual(doc["steps"], [])
                self.assertFalse(doc["reads_config"])
                self.assertEqual(doc["error"]["command_index"], len(inputs))
                self.assertRegex(doc["error"]["code"], "^E[0-9]{4}$")
        text = self.translate("cisco", "dis ver", "dis PRIVATE", structured=False, status=1)
        self.assertIn("-c 2", text)
        self.assertNotIn("show version", text)

    def test_translate_needs_a_single_destination_and_unambiguous_batch_syntax(self):
        for options in ([], ["--target", "ensp"], ["-c", "sh ver"],
                        ["--target", "ensp", "-c", "dis ver", "--syntax", "native"],
                        ["--target", "cisco", "-c", "dis ver", "--target", "huawei"],
                        ["--target", "cisco", "-c", "dis ver", "--syntax", "huawei", "--syntax", "native"]):
            with (patch("sys.argv", ["jncli", "translate", *options]), patch("socket.socket") as sock,
                  patch("juicenetcli.main.Journal") as journal, patch("subprocess.Popen") as proc,
                  redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as status):
                main()
            self.assertEqual(status.exception.code, 2)
            sock.assert_not_called()
            journal.assert_not_called()
            proc.assert_not_called()

    def test_translate_operator_reference_examples_are_read_only_and_parseable(self):
        import shlex

        reference = Path(__file__).parents[1] / "docs" / "operator.md"
        seen = set()
        for line in reference.read_text("utf8").splitlines():
            if not line.startswith("jncli translate --target "):
                continue
            argv = shlex.split(line)
            target, args = argv[3], argv[4:]
            if args[-1] == "--json":
                args.pop()
            self.assertTrue(args and len(args) % 2 == 0)
            self.assertEqual(set(args[::2]), {"-c"})
            doc = self.translate(target, *args[1::2])
            self.assertEqual(doc["commands"][0], QUERIES[doc["vendor"]]["version"])
            self.assertLessEqual(set(doc["commands"]), set(QUERIES[doc["vendor"]].values()))
            seen.add(target)
        self.assertEqual(seen, {"huawei", "cisco", "ensp"})

    def test_unrequested_inventory_and_configuration_stay_unknown_until_explicit_reads(self):
        for vendor in ("cisco", "huawei"):
            transport = DirectedTransport(vendor)
            device = Remote(transport, target=vendor)
            self.assertFalse(device.profile.writable)
            self.assertEqual(transport.commands, [QUERIES[vendor]["version"]])
            self.assertEqual(device.brief_rows, [])
            for key in ("brief", "config", "hostname"):
                self.assertEqual(device.profile.support(key), Support.UNKNOWN)
            device.read("brief")
            self.assertEqual(len(device.brief_rows), 2)
            self.assertEqual(device.profile.support("brief"), Support.YES)
            self.assertEqual(device.profile.support("config"), Support.UNKNOWN)
            device.read("config")
            self.assertEqual(transport.commands, [QUERIES[vendor][key] for key in ("version", "brief", "config")])

    def test_reconnect_pins_original_identity_and_does_not_auto_fetch_or_replay(self):
        for vendor, syntax in (("huawei", "cisco"), ("cisco", "huawei")):
            with self.subTest(vendor=vendor):
                t = DirectedTransport(vendor)
                s = Session(Remote(t, target=vendor), syntax)
                self.addCleanup(s.journal.close)
                s.run(QUERIES[syntax]["brief"])
                t.fail = "E2003"
                with self.assertRaisesRegex(Error, "E2003"):
                    s.run(QUERIES[syntax]["vlans"])
                self.assertTrue(s.offline)
                t.fail = None
                t.commands.clear()
                s.run(":reconnect")
                self.assertFalse(s.offline)
                self.assertEqual(s.ctx.syntax, syntax)
                self.assertEqual(t.commands, [QUERIES[vendor]["version"]])
                self.assertFalse(s.device.brief_rows)
                self.assertEqual(s.profile.support("config"), Support.UNKNOWN)
                t.fail = "E2003"
                with self.assertRaisesRegex(Error, "E2003"):
                    s.run(QUERIES[syntax]["brief"])
                t.fail = None
                t.version = sample(syntax, "version")
                with self.assertRaisesRegex(Error, "E2005"):
                    s.run(":reconnect")
                self.assertTrue(s.offline)

    def test_automatic_discovery_retains_the_original_probe_and_inventory_sequence(self):
        for vendor in ("huawei", "cisco"):
            transport = DirectedTransport(vendor)
            Remote(transport)
            expected = ["show version"]
            if vendor == "huawei":
                expected.append("display version")
            expected.extend([QUERIES[vendor]["brief"], QUERIES[vendor]["config"]])
            self.assertEqual(transport.commands, expected)

    def test_rejected_syntax_and_device_writes_do_not_reach_the_transport(self):
        for target, commands in (("huawei", "configure terminal\n"), ("cisco", "system-view\nvlan 40\n")):
            with self.subTest(target=target):
                log, _, _ = self.cli(target, commands, status=1)
                self.assertEqual(log, [QUERIES[target]["version"]])
