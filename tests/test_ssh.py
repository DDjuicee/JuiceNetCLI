"""Synthetic transcripts only. Never contact a network."""
import subprocess
import unittest
from unittest.mock import patch

from juicenetcli.errors import Error
from juicenetcli.model import Support
from juicenetcli.session import Session
from juicenetcli.ssh import OpenSSH, Remote, identify, filtered_config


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
            with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 255, b"", msg)):
                with self.assertRaisesRegex(Error, code):
                    ssh.query("show version")
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired([], 5)) as call:
            with self.assertRaisesRegex(Error, "E2001"):
                ssh.query("show version")
            self.assertEqual(call.call_count, 1)

    def test_no_simulated_privilege(self):
        t = LabTransport()
        d = Remote(t)
        self.assertEqual(d.profile.vendor, "huawei")
        self.assertEqual(d.profile.model, "S5700")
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

    def test_config_projection(self):
        raw = filtered_config("hostname Lab\ninterface Vlan2\nusername [sensitive]\n arbitrary data")
        self.assertIn("interface Vlan2", raw)
        self.assertNotIn("sensitive", raw)
        self.assertNotIn("arbitrary", raw)
