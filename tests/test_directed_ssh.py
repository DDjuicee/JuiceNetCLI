"""End-to-end CLI through OpenSSH argument construction with synthetic device replies only."""
import io
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from juicenetcli.errors import Error
from juicenetcli.main import main
from juicenetcli.model import Support
from juicenetcli.parser import QUERIES
from juicenetcli.session import Session
from juicenetcli.ssh import Remote

FIXTURES = Path(__file__).parents[1] / "examples" / "replay"


def sample(vendor, key):
    return (FIXTURES / f"{vendor}-{key}.txt").read_text("utf8")


class DirectedTransport:
    host = "edge.example.invalid"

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
    def cli(self, vendor, data, *, extra=(), status=0, banner=None, by_file=False):
        device = DirectedTransport(vendor)
        calls = []

        def execute(argv, **kwargs):
            calls.append((argv, kwargs))
            text = device.query(argv[-1])
            if len(calls) == 1 and banner is not None:
                text = banner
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
