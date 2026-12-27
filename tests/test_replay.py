"""Offline acceptance of synthetic captures. No network, local history or raw transcript output."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from juicenetcli.main import main

SAMPLES = Path(__file__).parents[1] / "examples" / "replay"


class ReplayTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "private-capture.txt"

    def check(self, vendor="cisco", *, version=None, brief=None, config=None, error=None):
        argv = ["jncli", "replay", "--vendor", vendor,
                "--version-file", str(version or SAMPLES / f"{vendor}-version.txt"),
                "--brief-file", str(brief or SAMPLES / f"{vendor}-brief.txt")]
        if config is not None:
            argv += ["--config-file", str(config)]
        out, err = io.StringIO(), io.StringIO()
        with (
            patch("sys.argv", argv),
            patch("juicenetcli.main.Journal") as journal,
            patch("subprocess.run") as child,
            redirect_stdout(out), redirect_stderr(err),
        ):
            status = main()
        child.assert_not_called()
        journal.assert_not_called()
        self.assertEqual(err.getvalue(), "")
        self.assertEqual(status, 1 if error else 0, out.getvalue())
        for value in ("192.0.2.", "198.51.100.", "EXAMPLE-", "private-capture", "private-value"):
            self.assertNotIn(value, out.getvalue())
        report = json.loads(out.getvalue())
        self.assertEqual(report["mode"], "offline")
        self.assertEqual(report["ok"], error is None)
        self.assertEqual(report.get("error_code"), error)
        return report

    def test_both_vendor_samples(self):
        for vendor in ("huawei", "cisco"):
            report = self.check(vendor, config=SAMPLES / f"{vendor}-config.txt")
            self.assertEqual(report["vendor"], vendor)
            self.assertEqual(report["interfaces"], 2)
            self.assertTrue(report["hostname_unique"])
            self.assertEqual(report["skipped"], 0)

    def test_optional_config_and_utf8_bom(self):
        self.path.write_text("GE0/0/1 unassigned up up --\n", encoding="utf-8-sig")
        report = self.check("huawei", brief=self.path)
        self.assertIsNone(report["hostname_unique"])
        self.assertEqual(report["interfaces"], 1)

    def test_wrong_vendor_or_unidentified_version(self):
        self.assertEqual(self.check(version=SAMPLES / "huawei-version.txt", error="E3003")["stage"], "version")
        self.path.write_text("unknown device private-value", encoding="utf8")
        self.check(version=self.path, error="E3003")

    def test_malformed_duplicate_and_redacted_rows(self):
        self.path.write_text("\nInterface IP Address/Mask Physical Protocol VPN\n"
                             "GE0/0/1 192.0.2.1/24 up up --\n"
                             "GE0/0/2 unassigned up\n"
                             "ge0/0/1 unassigned down down\n"
                             "GE0/0/3 unassigned up up token=private-value\n", encoding="utf8")
        report = self.check("huawei", brief=self.path, error="E4002")
        self.assertEqual(report["stage"], "brief")
        self.assertEqual(report["interfaces"], 1)
        self.assertEqual(report["skipped"], 3)
        self.assertEqual(report["rejected_lines"], [4, 5, 6])

    def test_empty_paged_or_rejected_reply(self):
        for content, code in (("", "E4002"), ("header only", "E4002"),
                              ("GE0/0/1 unassigned up up\n---- More ----", "E4002"),
                              ("% Invalid input private-value", "E5002")):
            self.path.write_text(content, encoding="utf8")
            self.check("huawei", brief=self.path, error=code)

    def test_unrecognized_name_with_an_address_is_not_silently_lost(self):
        self.path.write_text("GE0/0/1 unassigned up up --\n??? 192.0.2.9/24 down down --\n",
                             encoding="utf8")
        report = self.check("huawei", brief=self.path, error="E4002")
        self.assertEqual(report["rejected_lines"], [2])

    def test_ambiguous_or_missing_name(self):
        for cfg in ("sysname A\nsysname B\n", "header login information #\nsysname B\n#"):
            self.path.write_text(cfg, encoding="utf8")
            report = self.check("huawei", config=self.path, error="E3003")
            self.assertFalse(report["hostname_unique"])
            self.assertEqual(report["stage"], "config")

    def test_bad_local_files(self):
        self.check(brief=self.path, error="E1005")
        self.path.write_bytes(b"\xff\xfe\xff")
        self.check(brief=self.path, error="E1005")
        self.path.write_bytes(b"x" * (2 * 1024 * 1024 + 1))
        self.check(brief=self.path, error="E1005")
