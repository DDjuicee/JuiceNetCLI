"""Offline acceptance of synthetic captures. No network, local history or raw transcript output."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from juicenetcli.main import main
from juicenetcli.replay import inspect_captures

SAMPLES = Path(__file__).parents[1] / "examples" / "replay"
CONSOLE = SAMPLES.parent / "vrp-console"
VRP_COUNTS = (
    "The number of interface that is UP in Physical is 1\n"
    "The number of interface that is DOWN in Physical is 1\n"
    "The number of interface that is UP in Protocol is 1\n"
    "The number of interface that is DOWN in Protocol is 1\n"
)


class ReplayTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "private-capture.txt"

    def test_repeated_capture_paths_are_refused_without_reading_or_printing_them(self):
        files = {"version": "version.txt", "brief": "brief.txt", "config": "config.txt", "expect": "expect.json"}
        for kind, filename in files.items():
            for reverse in (True, False):
                option = f"--{kind}-file"
                other = [f"--{k}-file={SAMPLES / ('cisco-' + name)}" for k, name in files.items() if k != kind]
                values = [str(self.path), str(SAMPLES / ("cisco-" + filename))]
                if reverse:
                    values.reverse()
                argv = ["jncli", "replay", "--vendor", "cisco", *other, option, values[0], f"{option}={values[1]}"]
                out, err = io.StringIO(), io.StringIO()
                with (
                    self.subTest(option=option, reverse=reverse),
                    patch("sys.argv", argv), patch("juicenetcli.replay.inspect_captures") as inspect,
                    redirect_stdout(out), redirect_stderr(err), self.assertRaises(SystemExit) as caught,
                ):
                    main()
                self.assertEqual(caught.exception.code, 2)
                inspect.assert_not_called()
                self.assertIn(option + " accepts only one file", err.getvalue())
                self.assertNotIn("private-capture", err.getvalue())
                self.assertNotIn("cisco-", err.getvalue())
                self.assertEqual(out.getvalue(), "")

    def check(self, vendor="cisco", *, version=None, brief=None, config=None, expect=None, error=None,
              paged=False, console=False, explain=False):
        argv = ["jncli", "replay", "--vendor", vendor,
                "--version-file", str(version or SAMPLES / f"{vendor}-version.txt"),
                "--brief-file", str(brief or SAMPLES / f"{vendor}-brief.txt")]
        if config is not None:
            argv += ["--config-file", str(config)]
        if expect is not None:
            argv += ["--expect-file", str(expect)]
        if paged:
            argv.append("--paged-brief")
        if console:
            argv.append("--vrp-console")
        if explain:
            argv.append("--explain")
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
        for value in ("192.0.2.", "198.51.100.", "EXAMPLE-", "private-capture", "private-value",
                      "GigabitEthernet", "Vlanif", "C9200L", "17.9.1", "GE0/0", "S5700", "VRP"):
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

    def console(self, version=None, brief=None, *, expect=True, paged=False, error=None):
        paths = {}
        for name, body in (("version", version), ("brief", brief)):
            path = CONSOLE / f"huawei-{name}.txt"
            if body is not None:
                path = self.path.with_name(f"private-capture-{name}.txt")
                path.write_bytes(body.encode("utf-8-sig"))
            paths[name] = path
        reference = CONSOLE / "huawei-expect.json" if expect else None
        return self.check("huawei", **paths, console=True, expect=reference, paged=paged, error=error)

    def test_console_checks_matching_commands_prompts_and_an_independent_inventory(self):
        result = self.console()
        self.assertEqual(result["interfaces"], 2)
        self.assertTrue(result["console_prompts_matched"])
        self.assertTrue(result["status_counts_checked"])
        self.assertTrue(result["comparison"]["ok"])
        self.assertNotIn("comparison", self.console(expect=False))
        old = self.check("huawei", version=CONSOLE / "huawei-version.txt", brief=CONSOLE / "huawei-brief.txt",
                         error="E4002")
        self.assertEqual(old["rejected_lines"], [12])
        self.assertNotIn("console_prompts_matched", old)

    def test_console_allows_ansi_style_bom_crlf_and_horizontal_spacing(self):
        version = (CONSOLE / "huawei-version.txt").read_text("utf8")
        brief = (CONSOLE / "huawei-brief.txt").read_text("utf8")
        version = "\r\n  " + version.replace("display version", "\tDiSPLAY   VERSION ").replace("\n", "\r\n")
        brief = brief.replace("<EXAMPLE-SW>", "\x1b[32m<EXAMPLE-SW>\x1b[0m  ").replace("\n", "\r")
        self.assertTrue(self.console(version, brief + " \r")["comparison"]["ok"])

    def test_console_rejects_swapped_sessions_and_incomplete_boundaries(self):
        brief = (CONSOLE / "huawei-brief.txt").read_text("utf8")
        version = (CONSOLE / "huawei-version.txt").read_text("utf8")
        for field, body, reason, line in (
            ("version", brief, "invalid_console_command", 1),
            ("brief", version, "invalid_console_command", 1),
            ("brief", brief.replace("<EXAMPLE-SW>", "<private-value>"), "console_prompt_mismatch", 1),
            ("brief", brief.replace("<EXAMPLE-SW>", "<example-sw>"), "console_prompt_mismatch", 1),
            ("version", version.replace("2 hours\n<EXAMPLE-SW>", "2 hours\n<LAB2>"),
             "console_prompt_mismatch", 5),
            ("brief", brief.replace("<EXAMPLE-SW>", "[EXAMPLE-SW]"), "invalid_console_command", 1),
            ("brief", brief.replace("brief\n", "brief | include up\n"), "invalid_console_command", 1),
            ("brief", brief.rsplit("<", 1)[0], "missing_console_prompt", 12),
            ("brief", brief.rstrip() + "display version", "unexpected_console_prompt", 12),
            ("brief", brief.rstrip() + "\nprivate-value", "unexpected_console_prompt", 12),
            ("version", version.replace("2 hours", "2 hours<LAB2>"), "unexpected_console_prompt", 4),
            ("version", "<EXAMPLE-SW>display version\n", "missing_console_prompt", 2),
            ("version", "\n \n", "invalid_console_command", 1),
            ("version", version.replace("Huawei ", "<EXAMPLE-SW>display version\nHuawei "),
             "unexpected_console_prompt", 2),
            ("version", version.replace("VRP (R)", "[LAB2]display version\nVRP (R)"),
             "unexpected_console_prompt", 3),
            ("brief", brief.replace("*down:", "<EXAMPLE-SW>\n*down:"), "unexpected_console_prompt", 2),
        ):
            with self.subTest(field=field, reason=reason, line=line):
                report = self.console(**{field: body}, error="E4002")
                self.assertEqual((report["stage"], report["reason"], report["line"]), (field, reason, line))
                self.assertNotIn("comparison", report)

    def test_console_requires_a_header_and_keeps_the_unmodified_input_positions(self):
        brief = (CONSOLE / "huawei-brief.txt").read_text("utf8")
        no_header = "<EXAMPLE-SW>display ip interface brief\nNULL0 unassigned up up(s)\n<EXAMPLE-SW>"
        result = self.console(brief=no_header, expect=False, error="E4002")
        self.assertEqual((result["reason"], result["line"]), ("missing_header", 2))
        result = self.console(brief="\n" + brief.replace("up(s)", "bad"), error="E4002")
        self.assertEqual(result["rejected_lines"], [11])
        result = self.console(brief=brief.replace("Vlanif10", "Vlanif30"), error="E6001")
        self.assertEqual(result["comparison"]["missing"], 1)
        self.assertTrue(result["console_prompts_matched"])

    def test_console_does_not_hide_terminal_errors_or_advance_a_pager(self):
        version = (CONSOLE / "huawei-version.txt").read_text("utf8")
        brief = (CONSOLE / "huawei-brief.txt").read_text("utf8")
        for bad, reason, line in (
            (version.replace("display version", "display version\x08"), "invalid_terminal_data", 1),
            (version.replace("VRP (R)", "---- More ----\nVRP (R)"), "pagination", 3),
            (version.replace("VRP (R)", "[output truncated]\nVRP (R)"), "truncated", 3),
        ):
            result = self.console(version=bad, error="E4002")
            self.assertEqual((result["reason"], result["line"]), (reason, line))
        error = version.replace("VRP (R)", "Error: private-value\nVRP (R)")
        self.assertEqual(self.console(version=error, error="E5002")["stage"], "version")
        paged = brief.replace("Vlanif10", "---- More ----\nVlanif10")
        self.assertEqual(self.console(brief=paged, error="E4002")["reason"], "pagination")
        self.assertEqual(self.console(brief=paged, expect=False, paged=True, error="E1003")["stage"], "expect")
        self.assertEqual(self.console(brief=paged, paged=True)["pages"], 2)
        bad = paged.replace("192.0.2.10/24", "invalid")
        report = self.console(brief=bad, paged=True, error="E4002")
        self.assertEqual((report["failed_page"], report["rejected_lines"]), (2, [12]))

    def test_software_field_is_exclusive_to_vrp_console_replay(self):
        ref = json.loads((CONSOLE / "huawei-expect.json").read_text("utf8"))
        self.path.write_text(json.dumps({**ref, "vrp_software_version": "5.130"}), encoding="utf8")
        v, b = CONSOLE / "huawei-version.txt", CONSOLE / "huawei-brief.txt"
        result = self.check("huawei", version=v, brief=b, console=True, expect=self.path)
        self.assertTrue(result["vrp_software_version_checked"])
        for vendor in ("huawei", "cisco"):
            for config in (None, SAMPLES / f"{vendor}-config.txt"):
                ref = json.loads((SAMPLES / f"{vendor}-expect.json").read_text("utf8"))
                if not config:
                    del ref["config"]
                ref["vrp_software_version"] = "5.130"
                self.path.write_text(json.dumps(ref), encoding="utf8")
                err = self.check(vendor, expect=self.path, config=config, error="E1003", explain=True)
                self.assertEqual(err["reference_error"], {"reason": "unexpected_field"})

    def test_version_page_lines_are_only_accepted_with_a_vrp_console_reference(self):
        v = self.path.with_name("version.txt")
        raw = (CONSOLE / "huawei-version.txt").read_text("utf8")
        v.write_text(raw.replace("Quidway", "---- More ----\nQuidway"), encoding="utf8")
        ref = json.loads((CONSOLE / "huawei-expect.json").read_text("utf8"))
        self.path.write_text(json.dumps({**ref, "version_page_lines": [2, 1]}), encoding="utf8")
        plain = self.check("huawei", version=v, expect=self.path, error="E1003", explain=True)
        self.assertEqual(plain["reference_error"], {"reason": "unexpected_field"})
        brief = CONSOLE / "huawei-brief.txt"
        result = self.check("huawei", version=v, brief=brief, console=True, expect=self.path)
        self.assertTrue(result["version_page_lines_checked"])
        self.assertEqual(result["version_pages"], 2)
        self.assertNotIn("pages", result)
        for expect in (None, CONSOLE / "huawei-expect.json"):
            report = self.check("huawei", version=v, brief=brief, console=True, expect=expect, error="E4002")
            self.assertEqual(report["reason"], "pagination")
            self.assertNotIn("version_pages", report)
        ref = json.loads((SAMPLES / "cisco-expect.json").read_text("utf8"))
        self.path.write_text(json.dumps({**ref, "version_page_lines": [2, 1]}), encoding="utf8")
        report = self.check("cisco", expect=self.path, config=SAMPLES / "cisco-config.txt",
                            error="E1003", explain=True)
        self.assertEqual(report["reference_error"], {"reason": "unexpected_field"})

    def test_console_rejects_other_vendors_and_configuration_paths_before_io(self):
        for opts in (["--vendor", "cisco"], ["--vendor", "huawei", "--config-file", "private-capture"]):
            args = ["jncli", "replay", "--vrp-console", *opts,
                    "--version-file", "private-capture", "--brief-file", "private-capture"]
            err = io.StringIO()
            with (patch("sys.argv", args), patch("juicenetcli.replay.inspect_captures") as inspect,
                  redirect_stderr(err), self.assertRaises(SystemExit) as caught):
                main()
            self.assertEqual(caught.exception.code, 2)
            inspect.assert_not_called()
            self.assertIn("--vrp-console requires", err.getvalue())
            self.assertNotIn("private-capture", err.getvalue())

    def test_console_keeps_pager_boundary_checks_outside_the_prompt_pair(self):
        brief = (CONSOLE / "huawei-brief.txt").read_text("utf8")
        for body in ("--More--\n" + brief, brief.rstrip() + "\n--More--"):
            result = self.console(brief=body, paged=True, error="E4002")
            self.assertEqual(result["reason"], "empty_page")
            self.assertNotIn("comparison", result)
        bad = brief.replace("Vlanif10", "--More--\n<EXAMPLE-SW>display version\nVlanif10")
        result = self.console(brief=bad, paged=True, error="E4002")
        self.assertEqual((result["reason"], result["failed_page"], result["line"]),
                         ("unexpected_console_prompt", 2, 12))

    def test_optional_config_and_utf8_bom(self):
        self.path.write_text("GE0/0/1 unassigned up up --\n", encoding="utf-8-sig")
        report = self.check("huawei", brief=self.path)
        self.assertIsNone(report["hostname_unique"])
        self.assertEqual(report["interfaces"], 1)

    def test_wrong_vendor_or_unidentified_version(self):
        self.assertEqual(self.check(version=SAMPLES / "huawei-version.txt", error="E3003")["stage"], "version")
        self.path.write_text("unknown device private-value", encoding="utf8")
        self.check(version=self.path, error="E3003")

    def test_vrp_switch_uptime_identifies_the_full_model_not_the_family_or_board(self):
        banner = ("Huawei Versatile Routing Platform Software\n"
                  "VRP (R) software, Version 5.130 (S5700 V200R009C01SPC012)\n")
        model = "Quidway S5700-28C-HI Routing Switch uptime is 2 hours\n"
        board = ("LAB1 1(Master) : uptime is 1 hour\n"
                 "Software Version : VRP (R) software, Version 3.1 (V100R001C01)\n")
        version = self.path.with_name("version.txt")
        version.write_text(banner + model + board, encoding="utf8")
        expected = self.expected("huawei")
        expected.update(model="S5700-28C-HI", os_version="VRP V200R009C01SPC012")
        result = self.compare(expected, vendor="huawei", version=version)
        self.assertTrue(result["comparison"]["ok"])
        expected["model"] = "S5700"
        diff = self.compare(expected, vendor="huawei", version=version, error="E6001")
        self.assertEqual(diff["comparison"]["device_fields"], ["model"])
        for bad in (board, model.replace("-HI", "@HI"), model + model.replace("-HI", "-SI"),
                    model + "Huawei S5700 uptime is 1 hour", model.replace("uptime", "uptimeLabel")):
            version.write_text(banner + bad, encoding="utf8")
            report = self.check("huawei", version=version, error="E3003")
            self.assertFalse(report["model_known"])

    def test_invalid_or_swapped_header_cannot_supply_usable_rows(self):
        for vendor, data in (
            ("cisco", "Interface IP-Address OK? Method Protocol Status\nGi0/1 unassigned YES unset up down"),
            ("huawei", "Interface IP Address/Mask Protocol Physical\nGE0/0/1 unassigned up down"),
        ):
            self.path.write_text(data, encoding="utf8")
            report = self.check(vendor, brief=self.path, error="E4002")
            self.assertEqual(report["interfaces"], 0)
            self.assertEqual(report["rejected_lines"], [1, 2])

    def test_clipped_first_header_column_cannot_reverse_status_meanings(self):
        for vendor, header, row in (
            ("cisco", "IP-Address OK? Method Protocol Status", "Gi0/1 unassigned YES unset up down"),
            ("huawei", "IP Address/Mask Protocol Physical VPN", "GE0/0/1 unassigned up down --"),
        ):
            with self.subTest(vendor=vendor):
                self.path.write_text(f"{header.lower()}\n{row}", encoding="utf8")
                report = self.check(vendor, brief=self.path, error="E4002")
                self.assertEqual((report["interfaces"], report["rejected_lines"]), (0, [1, 2]))
                self.assertNotIn("comparison", report)
                self.path.write_text("IP brief summary\n" + row, encoding="utf8")
                self.assertEqual(self.check(vendor, brief=self.path)["interfaces"], 1)

    def test_incomplete_rows_after_start_are_never_silently_dropped(self):
        for vendor in ("cisco", "huawei"):
            sample = (SAMPLES / f"{vendor}-brief.txt").read_text(encoding="utf8")
            self.path.write_text(sample.rstrip() + "\nGE0/0/\n", encoding="utf8")
            report = self.check(vendor, brief=self.path, error="E4002")
            self.assertEqual((report["interfaces"], report["rejected_lines"]), (2, [4]))

    def test_headerless_vrp_excerpts_cannot_switch_layout_mid_table(self):
        a, b = "GE0/0/1 unassigned up up --", "GE0/0/2 unassigned down down"
        for first, last in ((a, b), (b, a)):
            self.path.write_text(first + "\n" + last, encoding="utf8")
            report = self.check("huawei", brief=self.path, error="E4002")
            self.assertEqual(report["rejected_lines"], [2])

    def test_repeated_header_requires_explicit_pagination(self):
        sample = (SAMPLES / "cisco-brief.txt").read_text(encoding="utf8").splitlines()
        self.path.write_text("\n".join([sample[0], sample[1], sample[0], sample[2]]), encoding="utf8")
        report = self.check("cisco", brief=self.path, error="E4002")
        self.assertEqual(report["rejected_lines"], [3, 4])

    def test_same_port_aliases_report_the_second_source_line(self):
        for vendor, header, tail in (
            ("cisco", "Interface IP-Address OK? Method Status Protocol", " unassigned YES manual up up"),
            ("huawei", "Interface IP Address/Mask Physical Protocol", " unassigned up up"),
        ):
            with self.subTest(vendor=vendor):
                self.path.write_text("\n".join([header, "Gi0/1" + tail, "", "GE0/1" + tail]), encoding="utf8")
                report = self.check(vendor, brief=self.path, error="E4002")
                self.assertEqual(report["stage"], "brief")
                self.assertEqual(report["rejected_lines"], [4])
                self.assertEqual(report["interfaces"], 1)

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

    def test_extended_prompts_and_truncation_never_pass_default_replay(self):
        source = (SAMPLES / "huawei-brief.txt").read_text("utf8")
        for marker, reason in (
            ("---- More ( Press 'Q' to break ) ----", "pagination"),
            ("--\x1b[7mMore\x1b[0m--", "pagination"),
            (" - More - ", "pagination"),
            ("--Mo\u200bre--", "invalid_terminal_data"),
            ("Press any key to continue...", "pagination"),
            ("--More-- token=private-value", "pagination"),
            ("[output truncated]", "truncated"),
            ("% Output truncated", "truncated"),
            ("... output truncated ...", "truncated"),
            ("\x00", "invalid_terminal_data"),
        ):
            self.path.write_text(source + marker, encoding="utf8")
            report = self.check("huawei", brief=self.path, error="E4002")
            self.assertEqual((report["stage"], report["reason"], report["line"]), ("brief", reason, 4))
            self.assertNotIn("comparison", report)

    def paged(self, vendor="huawei", *, source=None, error=None):
        brief = SAMPLES / f"{vendor}-paged.txt"
        if source is not None:
            self.path.write_text(source, encoding="utf-8-sig")
            brief = self.path
        return self.check(vendor, brief=brief, config=SAMPLES / f"{vendor}-config.txt",
                          expect=SAMPLES / f"{vendor}-expect.json", paged=True, error=error)

    def test_both_vendors_require_explicit_paged_mode_and_independent_reference(self):
        for vendor in ("huawei", "cisco"):
            brief = SAMPLES / f"{vendor}-paged.txt"
            self.assertEqual(self.check(vendor, brief=brief, error="E4002")["reason"], "pagination")
            self.assertEqual(self.check(vendor, brief=brief, paged=True, error="E1003")["stage"], "expect")
            report = self.paged(vendor)
            self.assertEqual((report["pages"], report["interfaces"]), (2, 2))
            self.assertTrue(report["comparison"]["ok"])

    def test_failed_page_and_received_page_count_survive_an_error(self):
        header, first, last = (SAMPLES / "huawei-brief.txt").read_text("utf8").splitlines()
        page = f"{header}\n{first}"
        for raw, reason, pages, failed, line in (
            (f"{page}\n--More--\n{header}", "empty_page", 2, 2, 4),
            (f"{page}\n--More--", "empty_page", 2, 2, 4),
            (f"{page}\n--More--\n--More--\n{last}", "empty_page", 3, 2, 4),
            (f"{page}\n--More--\n{header.lower()} extra\n{last}", "inconsistent_header", 2, 2, 4),
            (f"{page}\n--More--\n{last}\n[output truncated]", "truncated", 2, 2, 5),
            (page, "missing_page_break", 1, 1, 1),
        ):
            report = self.paged(source=raw, error="E4002")
            self.assertEqual((report["reason"], report["pages"], report["failed_page"], report["line"]),
                             (reason, pages, failed, line))
        report = self.paged(source=f"{page}\n--More--\n{first}", error="E4002")
        self.assertEqual((report["failed_page"], report["rejected_lines"]), (2, [4]))
        self.assertNotIn("failed_page", self.paged())
        self.assertNotIn("pages", self.check())

    def test_page_boundaries_preserve_input_line_numbers_and_detect_duplicates(self):
        header, first, last = (SAMPLES / "huawei-brief.txt").read_text("utf8").splitlines()
        for damaged in (first.lower(), "GE0/0/9 unassigned up up", "private-value", "???", "GE0/0/9 invalid"):
            text = f"{header}\n{first}\n---- More ----\n\n{last}\n{damaged}"
            report = self.paged(source=text, error="E4002")
            self.assertEqual(report["rejected_lines"], [6])
            self.assertNotIn("comparison", report)

    def test_only_standalone_markers_between_complete_pages(self):
        header, first, last = (SAMPLES / "cisco-brief.txt").read_text("utf8").splitlines()
        page = f"{header}\n{first}"
        for text in (f"{page}\n--More--", f"--More--\n{page}", f"{page}\n--More--\n\n--More--\n{last}",
                     f"{page}\n--More--\n{header}", f"{page}\n--More--\n{header}\n--More--\n{last}",
                     f"{page} --More--\n{last}", f"{page}\nPress any key to continue...\n{last}",
                     f"{page}\n--More--\n{last}\n[output truncated]", f"{first}\n--More--\n{last}",
                     f"{page}\n{last}"):
            report = self.paged("cisco", source=text, error="E4002")
            self.assertEqual(report["stage"], "brief")
            self.assertNotIn("comparison", report)

    def test_color_and_repeated_headers_do_not_change_the_counts(self):
        header, first, last = (SAMPLES / "cisco-brief.txt").read_text("utf8").splitlines()
        source = f"{header}\r{first}\r  --\x1b[7mMore\x1b[0m-- \r{header.lower()}\r{last}"
        report = self.paged("cisco", source=source)
        self.assertEqual((report["pages"], report["skipped"]), (2, 0))

    def test_changed_vpn_header_cannot_hide_column_loss(self):
        header, first, last = (SAMPLES / "huawei-brief.txt").read_text("utf8").splitlines()
        text = "\n".join([header, first, "--More--", header.removesuffix("VPN"), last.split("EXAMPLE")[0]])
        report = self.paged(source=text, error="E4002")
        self.assertEqual(report["line"], 4)
        self.assertNotIn("comparison", report)

    def test_paged_mode_never_skips_reference_differences(self):
        raw = (SAMPLES / "huawei-paged.txt").read_text("utf8").replace("Vlanif10", "Vlanif20")
        diff = self.paged(source=raw, error="E6001")["comparison"]
        self.assertEqual((diff["missing"], diff["unexpected"]), (1, 1))

    def test_three_pages_preserve_header_and_flag_a_missing_middle_port(self):
        header, first, last = (SAMPLES / "huawei-brief.txt").read_text("utf8").splitlines()
        middle = first.replace("GE0/0/1", "GE0/0/2")
        text = f"{header}\n{first}\n--More--\n{middle}\n--More--\n{header}\n{last}"
        expected = self.expected("huawei")
        expected["interfaces"].insert(1, {**expected["interfaces"][0], "name": "GE0/0/2"})
        ref = self.path.with_name("reference.json")
        ref.write_text(json.dumps(expected), encoding="utf8")
        self.path.write_text(text, encoding="utf8")
        opts = {"brief": self.path, "config": SAMPLES / "huawei-config.txt", "expect": ref, "paged": True}
        result = self.check("huawei", **opts)
        self.assertEqual((result["pages"], result["interfaces"]), (3, 3))
        self.path.write_text(text.replace(f"{middle}\n--More--\n", ""), encoding="utf8")
        result = self.check("huawei", **opts, error="E6001")
        self.assertEqual(result["comparison"]["missing"], 1)
        self.assertEqual(result["comparison"]["differences"][0]["expected_index"], 2)

    def test_terminal_prompts_in_a_closed_banner_are_not_real_page_breaks(self):
        raw = "hostname Lab\nbanner motd #\n--More--\n#\n"
        self.path.write_text(raw, encoding="utf8")
        self.assertTrue(self.check(config=self.path)["hostname_unique"])
        self.path.write_text(raw + "[output truncated]\n", encoding="utf8")
        result = self.check(config=self.path, error="E4002")
        self.assertEqual((result["line"], result["reason"]), (5, "truncated"))

    def test_paged_mode_does_not_relax_version_or_config_checks(self):
        for field in ("version", "config"):
            body = (SAMPLES / f"cisco-{field}.txt").read_text("utf8")
            self.path.write_text(body + "--More--\nprivate-value", encoding="utf8")
            args = {"config": SAMPLES / "cisco-config.txt", field: self.path}
            report = self.check(paged=True, brief=SAMPLES / "cisco-paged.txt",
                                expect=SAMPLES / "cisco-expect.json", error="E4002", **args)
            self.assertEqual((report["stage"], report["reason"]), (field, "pagination"))

    def test_rejection_on_later_page_is_not_a_success(self):
        text = (SAMPLES / "huawei-paged.txt").read_text("utf8")
        report = self.paged(source=text + "% Invalid input token=private-value\n", error="E5002")
        self.assertNotIn("comparison", report)

    def test_truncated_interface_before_a_table_is_also_reported(self):
        cases = (("cisco", "Gi0/", "Gi0/1 unassigned YES unset up up"),
                 ("huawei", "GE0/0/", "GE0/0/2 unassigned up up"),
                 ("huawei", "10GE1/0/1.", "10GE1/0/2 unassigned up up"))
        for vendor, broken, row in cases:
            for position in (0, 1):
                lines = [row]
                lines.insert(position, broken)
                self.path.write_text("\n".join(lines), encoding="utf8")
                report = self.check(vendor, brief=self.path, error="E4002")
                self.assertEqual((report["interfaces"], report["rejected_lines"]), (1, [position + 1]))
            body = (SAMPLES / f"{vendor}-brief.txt").read_text("utf8")
            self.path.write_text(f"{broken}\n{body}", encoding="utf8")
            report = self.check(vendor, brief=self.path, error="E4002")
            self.assertEqual(report["rejected_lines"], [1])

    def test_clipped_first_row_fails_even_if_the_remaining_rows_match(self):
        for vendor, fragment in (
            ("cisco", "192.0.2.99 YES manual up up"),
            ("cisco", "unassigned NO unset administratively down down"),
            ("huawei", "unassigned *down down --"),
            ("huawei", "198.51.100.2/24 up up(s) EXAMPLE-VPN"),
        ):
            raw = (SAMPLES / f"{vendor}-brief.txt").read_text("utf8")
            for body in (raw, raw.split("\n", 1)[1]):
                with self.subTest(vendor=vendor, fragment=fragment, header=body == raw):
                    self.path.write_text("\n  " + fragment + "\n" + body, encoding="utf8")
                    report = self.check(vendor, brief=self.path, config=SAMPLES / f"{vendor}-config.txt",
                                        expect=SAMPLES / f"{vendor}-expect.json", error="E4002")
                    self.assertEqual(report["stage"], "brief")
                    self.assertEqual(report["interfaces"], 2)
                    self.assertEqual(report["rejected_lines"], [2])
                    self.assertNotIn("comparison", report)

    def test_introductory_text_and_legend_before_the_header(self):
        body = (SAMPLES / "huawei-brief.txt").read_text("utf8")
        self.path.write_text("IP brief summary\n*down: administratively down\n(s): spoofing\n" + body,
                             encoding="utf8")
        self.assertEqual(self.check("huawei", brief=self.path)["interfaces"], 2)

    def test_vrp_status_counts_check_every_column_including_marked_states(self):
        table = (SAMPLES / "huawei-brief.txt").read_text("utf8")
        legend = "*down: administratively down\n(s): spoofing\n"
        counts = VRP_COUNTS.replace("Physical", "PHYSICAL").replace(" is ", "\tis  ")
        self.path.write_text(legend + counts + "\n" + table, encoding="utf-8-sig")
        result = self.check("huawei", brief=self.path)
        self.assertIs(result["status_counts_checked"], True)
        self.assertEqual((result["interfaces"], result["skipped"]), (2, 0))
        self.assertNotIn("status_counts_checked", self.check("huawei"))
        self.assertNotIn("status_counts_checked", self.check())

    def test_vrp_status_counts_detect_lost_rows_and_equal_size_status_changes(self):
        header, first, last = (SAMPLES / "huawei-brief.txt").read_text("utf8").splitlines()
        for rows, line in (
            ([first], 1), ([last], 2), ([first, last.replace("up(s)", "down")], 3),
            ([first, last, "GE0/0/9 unassigned down down --"], 2),
        ):
            with self.subTest(line=line, count=len(rows)):
                self.path.write_text(VRP_COUNTS + "\n".join([header, *rows]), encoding="utf8")
                result = self.check("huawei", brief=self.path, error="E4002")
                self.assertEqual((result["reason"], result["line"]), ("status_count_mismatch", line))
                self.assertEqual((result["interfaces"], result["skipped"]), (len(rows), 0))
                self.assertNotIn("comparison", result)

    def test_vrp_count_block_requires_four_unique_numbers_and_a_header(self):
        table = (SAMPLES / "huawei-brief.txt").read_text("utf8")
        first, rest = VRP_COUNTS.split("\n", 1)
        for prefix, body, reason, line in (
            (rest, table, "incomplete_status_counts", 1),
            (VRP_COUNTS + first + "\n", table, "duplicate_status_count", 5),
            (first[:-1] + "private-value\n" + rest, table, "invalid_status_count", 1),
            (first[:-1] + "9" * 5000 + "\n" + rest, table, "invalid_status_count", 1),
            (VRP_COUNTS, table.split("\n", 1)[1], "missing_header", 1),
        ):
            with self.subTest(reason=reason):
                self.path.write_text("\n" + prefix + body, encoding="utf8")
                result = self.check("huawei", brief=self.path, error="E4002")
                self.assertEqual((result["reason"], result["line"]), (reason, line + 1))

    def test_vrp_counts_do_not_hide_bad_rows_or_replace_the_reference(self):
        body = (SAMPLES / "huawei-brief.txt").read_text("utf8")
        opts = {"brief": self.path, "config": SAMPLES / "huawei-config.txt",
                "expect": SAMPLES / "huawei-expect.json"}
        self.path.write_text(VRP_COUNTS + body.replace("up(s)", "unknown"), encoding="utf8")
        result = self.check("huawei", error="E4002", **opts)
        self.assertEqual(result["rejected_lines"], [7])
        self.assertNotIn("comparison", result)
        self.path.write_text(VRP_COUNTS + body.replace("Vlanif10", "Vlanif20"), encoding="utf8")
        result = self.check("huawei", error="E6001", **opts)
        self.assertTrue(result["status_counts_checked"])
        self.assertEqual(result["comparison"]["missing"], 1)

    def test_vrp_counts_track_distinct_distributions_and_every_declared_field(self):
        table = ("Interface IP Address/Mask Physical Protocol\n"
                 "NULL0 unassigned up up(s)\nGE0/0/2 unassigned up down\n")
        counts = VRP_COUNTS.replace("UP in Physical is 1", "UP in Physical is 2").replace(
            "DOWN in Physical is 1", "DOWN in Physical is 0")
        self.path.write_text(counts + table, encoding="utf8")
        self.assertTrue(self.check("huawei", brief=self.path)["status_counts_checked"])
        for index in range(4):
            with self.subTest(index=index):
                lines = counts.splitlines()
                lines[index] = lines[index][:-1] + "5"
                self.path.write_text("\n".join([*lines, table]), encoding="utf8")
                report = self.check("huawei", brief=self.path, error="E4002")
                self.assertEqual((report["reason"], report["line"]), ("status_count_mismatch", index + 1))

    def test_vrp_down_prefixes_do_not_hide_missing_names_in_headerless_input(self):
        for flag in ("^down", "!down", "^DOWN", "!Down"):
            with self.subTest(flag=flag):
                self.path.write_text(f"unassigned {flag} down\nVlanif7 unassigned up up\n", encoding="utf8")
                result = self.check("huawei", brief=self.path, error="E4002")
                self.assertEqual((result["interfaces"], result["rejected_lines"]), (1, [1]))

    def test_vrp_first_page_counts_describe_the_whole_capture(self):
        body = (SAMPLES / "huawei-paged.txt").read_text("utf8")
        prefix = "*down: administratively down\n(s): spoofing\n" + VRP_COUNTS + "\n"
        result = self.paged(source=prefix + body)
        self.assertEqual((result["pages"], result["status_counts_checked"]), (2, True))
        result = self.paged(source=prefix + body.replace("up(s)", "down"), error="E4002")
        self.assertEqual((result["failed_page"], result["line"]), (1, 5))
        self.assertEqual(result["reason"], "status_count_mismatch")
        for bad in ("unassigned *down down --", "GE0/0/", "private-value", "(s): private-value"):
            with self.subTest(bad=bad):
                result = self.paged(source=bad + "\n" + prefix + body, error="E4002")
                self.assertEqual(result["line"], 1)
        result = self.paged(source=prefix + body.replace("Vlanif10", "unknown"), error="E4002")
        self.assertEqual((result["failed_page"], result["rejected_lines"]), (2, [12]))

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

    def test_ambiguous_and_unanchored_version_is_not_evidence(self):
        for source in ("ROM: Version 3.0\nCisco IOS Software\nModel Number : C9200L",
                       "Cisco IOS Software, Version 15.0\nModel Number : C9200L\nModel Number : C9300",
                       "Cisco IOS Software, Version 15.0\nCisco IOS Software, Version 15.1\ncisco C9200L"):
            self.path.write_text(source, encoding="utf8")
            self.assertEqual(self.check(version=self.path, error="E3003")["stage"], "version")

    def test_incomplete_banner_and_indented_duplicate_name(self):
        for cfg, error in (("hostname A\nbanner motd ^C\nhostname B", "E4002"),
                           ("hostname A\n  hostname B\n", "E3003")):
            self.path.write_text(cfg, encoding="utf8")
            self.assertEqual(self.check(config=self.path, error=error)["stage"], "config")

    def test_banner_boundary_survives_sensitive_first_line(self):
        for vendor, banner, fake in (("cisco", "banner motd #password", "hostname FAKE"),
                                     ("huawei", "header login information #token=x", "sysname FAKE")):
            self.path.write_text(f"{banner}\n{fake}\n#\n", encoding="utf8")
            result = self.check(vendor, config=self.path, error="E3003")
            self.assertFalse(result["hostname_unique"])

    def expected(self, vendor="cisco"):
        return json.loads((SAMPLES / f"{vendor}-expect.json").read_text("utf8"))

    def compare(self, expected, *, vendor="cisco", config=True, **kwargs):
        self.path.write_text(json.dumps(expected), encoding="utf-8-sig")
        return self.check(vendor, config=SAMPLES / f"{vendor}-config.txt" if config else None,
                          expect=self.path, **kwargs)

    def test_interface_commands_require_a_current_interface_in_both_inputs(self):
        for boundary in ("!", "#", "Exit", "quit", "RETURN", "end", "vlan 22", "banner motd ^Ctext^C",
                         "vlan batch 10 20", "undo vlan batch 22", "ip route-static 203.0.113.0 24 198.51.100.2",
                         "ip route 203.0.113.0 255.255.255.0 198.51.100.2", "NO IP ROUTE 0.0.0.0 0.0.0.0 192.0.2.1"):
            with self.subTest(boundary=boundary):
                self.path.write_text("hostname LAB\ninterface Vlan10\n  " + boundary + "\n shutdown\n",
                                     encoding="utf8")
                report = self.check(config=self.path, error="E4002")
                self.assertEqual((report["reason"], report["line"]), ("missing_interface", 4))
        for orphan in ("ip address 192.0.2.1 24", "switchport access vlan 20", "port link-type access",
                       "undo port trunk allow-pass vlan 1", "no shutdown"):
            expected = self.expected()
            expected["config"] = ["hostname LAB", orphan]
            self.assertEqual(self.compare(expected, error="E1003")["stage"], "expect")

    def test_spacing_cannot_move_shutdown_to_another_interface(self):
        expected = self.expected()
        expected["config"] = ["hostname  LAB", "interface GigabitEthernet0/1", "shutdown"]
        ref = self.path.with_suffix(".json")
        ref.write_text(json.dumps(expected), encoding="utf8")
        raw = "hostname\tLAB\ninterface GigabitEthernet0/1\ninterface  GigabitEthernet0/2\n shutdown\n"
        self.path.write_text(raw, encoding="utf8")
        diff = self.check(config=self.path, expect=ref, error="E6001")["comparison"]
        self.assertEqual(diff["first_config_difference"], 3)
        expected["config"].insert(2, "interface GigabitEthernet0/2")
        ref.write_text(json.dumps(expected), encoding="utf8")
        self.assertTrue(self.check(config=self.path, expect=ref)["comparison"]["config_matches"])

    def test_malformed_scope_is_not_silently_dropped(self):
        for item in ("interface", "interface GE0/0/", "interface A private-value", "hostname",
                     "hostname private-value invalid", "interface password"):
            self.path.write_text(f"hostname A\ninterface Vlan10\n{item}\n shutdown\n", encoding="utf8")
            self.assertEqual(self.check(config=self.path, error="E4002")["stage"], "config")
        self.path.write_text("sysname A\nsysname \t B\n", encoding="utf8")
        self.check("huawei", config=self.path, error="E3003")

    def test_missing_vlan_keyword_cannot_hide_a_truncated_setting(self):
        for vendor, fragments in (
            ("cisco", ("switchport access", "switchport trunk", "switchport trunk native",
                       "SWITCHPORT   TRUNK\tALLOWED")),
            ("huawei", ("port default", "port trunk", "port trunk allow-pass", "port trunk pvid",
                        "undo port trunk", "undo port trunk allow-pass", "undo port trunk pvid")),
        ):
            original = (SAMPLES / f"{vendor}-config.txt").read_text("utf8").rstrip("\n")
            expect = SAMPLES / f"{vendor}-expect.json"
            for fragment in fragments:
                with self.subTest(fragment=fragment):
                    self.path.write_text(original + "\n\n " + fragment + " \n", encoding="utf8")
                    report = self.check(vendor, config=self.path, expect=expect, error="E4002")
                    self.assertEqual((report["stage"], report["reason"]), ("config", "invalid_config_line"))
                    self.assertEqual(report["line"], len(original.splitlines()) + 2)
                    self.assertNotIn("comparison", report)

    def test_unrelated_trunk_settings_and_banner_content_still_stay_out_of_scope(self):
        original = (SAMPLES / "cisco-config.txt").read_text("utf8")
        self.path.write_text(original + "\n switchport trunk encapsulation dot1q\n"
                             "banner motd ^C\nswitchport trunk allowed\n^C\n", encoding="utf8")
        self.check(config=self.path, expect=SAMPLES / "cisco-expect.json")

    def test_projected_command_fragments_do_not_disappear_from_comparison(self):
        cases = (
            "switchport trunk allowed vlan add", "switchport trunk allowed vlan 10,",
            "switchport trunk allowed vlan 30-15", "port trunk allow-pass vlan 10 to",
            "undo port trunk allow-pass vlan 30 to 20", "port trunk pvid vlan 4095",
            "vlan 0", "switchport mode", "ip address 192.0.2.1", "ip address 192.0.2.1 33",
            "ip address 999.0.0.1 24", "ip address 192.0.2.1 0.0.0.255",
        )
        raw = (SAMPLES / "cisco-config.txt").read_text("utf8")
        for cmd in cases:
            self.path.write_text(raw + " " + cmd + "\n", encoding="utf8")
            report = self.check(config=self.path, expect=SAMPLES / "cisco-expect.json", error="E4002")
            self.assertEqual((report["stage"], report["reason"]), ("config", "invalid_config_line"))
            self.assertEqual(report["line"], len(raw.splitlines()) + 1)
            self.assertNotIn("comparison", report)
            expected = self.expected()
            expected["config"].append(cmd)
            self.assertEqual(self.compare(expected, error="E1003")["stage"], "expect")

    def test_description_and_banner_contents_cannot_trigger_projection_errors(self):
        sample = (SAMPLES / "cisco-config.txt").read_text("utf8")
        self.path.write_text(sample + "banner motd #\nip address 1\n#\n description vlan 9999\n", encoding="utf8")
        report = self.check(config=self.path, expect=SAMPLES / "cisco-expect.json")
        self.assertTrue(report["comparison"]["config_matches"])

    def test_independent_baseline_and_unordered_ports(self):
        for vendor in ("cisco", "huawei"):
            expected = self.expected(vendor)
            expected["interfaces"].reverse()
            expected["interfaces"][0]["name"] = expected["interfaces"][0]["name"].upper()
            result = self.compare(expected, vendor=vendor)
            self.assertTrue(result["comparison"]["config_matches"])
            self.assertEqual(result["comparison"]["expected_interfaces"], 2)
            self.assertEqual(result["comparison"]["differences"], [])
            del expected["config"]
            self.assertIsNone(self.compare(expected, vendor=vendor, config=False)["comparison"]["config_matches"])
        self.assertNotIn("comparison", self.check())

    def test_missing_and_extra_ports_with_matching_counts(self):
        expected = self.expected()
        expected["interfaces"][0]["name"] = "GigabitEthernet0/99"
        report = self.compare(expected, error="E6001")
        self.assertEqual(report["stage"], "compare")
        diff = report["comparison"]
        self.assertEqual((diff["missing"], diff["unexpected"], diff["changed"]), (1, 1, 0))
        self.assertEqual(diff["differences"], [{"expected_index": 1, "fields": ["missing"]},
                                              {"observed_index": 1, "fields": ["unexpected"]}])

    def test_explain_tracks_original_paged_console_lines_even_when_reference_order_differs(self):
        raw = (CONSOLE / "huawei-brief.txt").read_text("utf8")
        header = raw.splitlines()[8]
        raw = raw.replace("Vlanif10", f"---- More ----\n\n{header}\nVlanif10")
        raw = raw.replace("192.0.2.10/24", "192.0.2.10/25").replace("NULL0", "NULL9")
        self.path.write_bytes(("\n" + raw.replace("\n", "\r\n")).encode("utf-8-sig"))
        opts = {"version": CONSOLE / "huawei-version.txt", "brief": self.path,
                "expect": CONSOLE / "huawei-expect.json", "console": True, "paged": True}
        report = self.check("huawei", explain=True, error="E6001", **opts)
        self.assertEqual(report["comparison"]["differences"], [
            {"expected_index": 1, "observed_index": 2, "fields": ["address"],
             "observed_line": 15, "observed_page": 2},
            {"expected_index": 2, "fields": ["missing"]},
            {"observed_index": 1, "fields": ["unexpected"], "observed_line": 11, "observed_page": 1},
        ])
        self.assertNotIn("failed_page", report)
        old = self.check("huawei", error="E6001", **opts)
        self.assertNotIn("observed_line", old["comparison"]["differences"][0])

    def test_explain_maps_the_first_config_difference_past_banners_and_unprojected_rows(self):
        expected = self.expected()
        expected["interfaces"][1]["physical"] = "down"
        expected["config"][-1] = "ip address 192.0.2.1 25"
        config = self.path.with_name("fragment.txt")
        source = (SAMPLES / "cisco-config.txt").read_text("utf8")
        source = source.replace(" ip address", " description private-value\n\n ip address")
        config.write_bytes(source.replace("\n", "\r").encode("utf8"))
        ref = self.path.with_name("ref.json")
        ref.write_text(json.dumps(expected), encoding="utf8")
        result = self.check(config=config, expect=ref, explain=True, error="E6001")
        diff = result["comparison"]
        self.assertEqual((diff["first_config_difference"], diff["observed_config_line"]), (3, 8))
        self.assertEqual(diff["differences"], [
            {"expected_index": 2, "observed_index": 2, "fields": ["physical"], "observed_line": 3}])
        config.write_text(source.split(" ip address")[0], encoding="utf8")
        diff = self.check(config=config, expect=ref, explain=True, error="E6001")["comparison"]
        self.assertEqual(diff["first_config_difference"], 3)
        self.assertNotIn("observed_config_line", diff)

    def test_explain_limits_detail_without_losing_line_numbers_or_extra_port_count(self):
        raw = (SAMPLES / "cisco-brief.txt").read_text("utf8").rstrip()
        lines = [f"Gi0/1/{i} unassigned YES unset down down" for i in range(25)]
        brief = self.path.with_name("brief.txt")
        brief.write_bytes(("\r" + raw.replace("\n", "\r") + "\r\r" + "\r\r".join(lines)).encode("utf8"))
        expected = self.expected()
        diff = self.compare(expected, brief=brief, error="E6001", explain=True)["comparison"]
        self.assertEqual((diff["unexpected"], len(diff["differences"])), (25, 20))
        self.assertEqual([d["observed_line"] for d in diff["differences"]], list(range(6, 46, 2)))

    def test_explain_keeps_rejected_rows_out_of_comparison_and_never_guesses_after_redaction(self):
        brief = self.path.with_name("brief.txt")
        brief.write_text("Gi0/1 unassigned YES unset down\n", encoding="utf8")
        result = self.compare(self.expected(), brief=brief, error="E4002", explain=True)
        self.assertEqual(result["rejected_lines"], [1])
        self.assertNotIn("comparison", result)
        config = self.path.with_name("config.txt")
        source = (SAMPLES / "cisco-config.txt").read_text("utf8")
        config.write_text("-----BEGIN TEST KEY-----\nprivate-value\n-----END TEST KEY-----\n" + source,
                          encoding="utf8")
        report = self.check(config=config, expect=SAMPLES / "cisco-expect.json", explain=True, error="E4002")
        self.assertEqual(report["stage"], "config")
        self.assertNotIn("comparison", report)

    def test_explain_requires_an_independent_reference_before_opening_files(self):
        args = ["jncli", "replay", "--vendor", "huawei", "--version-file", "private-value",
                "--brief-file", "private-capture", "--explain"]
        err = io.StringIO()
        with (patch("sys.argv", args), patch("juicenetcli.replay.inspect_captures") as inspect,
              redirect_stderr(err), self.assertRaises(SystemExit) as caught):
            main()
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("--explain requires --expect-file", err.getvalue())
        self.assertNotIn("private-", err.getvalue())
        inspect.assert_not_called()

    def test_silent_omission_in_capture(self):
        brief = self.path.with_name("partial.txt")
        brief.write_text("GigabitEthernet0/1 unassigned YES unset administratively down down\n", encoding="utf8")
        self.assertTrue(self.check(brief=brief)["ok"])
        diff = self.compare(self.expected(), brief=brief, error="E6001")["comparison"]
        self.assertEqual((diff["missing"], diff["unexpected"]), (1, 0))
        self.assertEqual(diff["differences"][0]["expected_index"], 2)

    def test_field_drift_reports_only_positions_and_field_names(self):
        expected = self.expected("huawei")
        expected["model"] = "S5720"
        expected["os_version"] = "VRP Version 5.1"
        expected["config"][-1] = "ip address 198.51.100.1 25"
        expected["interfaces"][1].update(address="198.51.100.1/25", physical="down",
                                          protocol="down", vpn="private-value")
        diff = self.compare(expected, vendor="huawei", error="E6001")["comparison"]
        self.assertEqual(diff["device_fields"], ["model", "os_version"])
        self.assertFalse(diff["config_matches"])
        self.assertEqual(diff["first_config_difference"], 3)
        self.assertEqual(diff["changed"], 1)
        self.assertEqual(diff["differences"], [{"observed_index": 2, "expected_index": 2,
                                               "fields": ["address", "physical", "protocol", "vpn"]}])

    def test_invalid_expectations_never_fall_back_to_parse_only(self):
        good = self.expected()
        first = good["interfaces"][0]
        for bad in ([], {}, {**good, "vendor": "huawei"}, {**good, "schema_version": True},
                    {**good, "private-value": 1}, {**good, "config": []}, {**good, "interfaces": []},
                    {**good, "config": ["hostname A", "description private-value"]},
                    {**good, "config": ["hostname A", "banner motd #"]},
                    {**good, "interfaces": [first, {**first, "name": first["name"].upper()}]},
                    {**good, "interfaces": [{**first, "address": "999.1.2.3"}]},
                    {**good, "interfaces": [{**first, "vpn": {"private-value": 1}}]},
                    {**good, "interfaces": [{**first, "status": "up"}]}):
            self.assertEqual(self.compare(bad, error="E1003")["stage"], "expect")
        self.compare(good, config=False, error="E1003")
        del good["config"]
        self.compare(good, error="E1003")
        self.check(expect=self.path.with_name("absent"), error="E1005")

    def test_reference_details_are_opt_in_and_never_derived_from_unknown_keys(self):
        original = self.expected()
        cases = [
            ([], {"reason": "invalid_object"}),
            ({**original, "private-value": 1}, {"reason": "unexpected_field"}),
            ({**original, "vendor": "private-value"}, {"reason": "invalid_field", "field": "vendor"}),
            ({**original, "interfaces": [None]}, {"reason": "invalid_object", "section": "interfaces", "index": 1}),
            ({**original, "config": ["hostname EXAMPLE-IOS", "private-value"]},
             {"reason": "invalid_config_item", "section": "config", "index": 2}),
            ({**original, "config": ["hostname EXAMPLE-IOS", "shutdown"]},
             {"reason": "invalid_config_item", "section": "config", "index": 2}),
        ]
        for data, detail in cases:
            with self.subTest(detail=detail):
                self.path.write_text(json.dumps(data), encoding="utf8")
                args = {"config": SAMPLES / "cisco-config.txt", "expect": self.path, "error": "E1003"}
                basic = self.check(**args)
                explained = self.check(**args, explain=True)
                self.assertEqual(explained.pop("reference_error"), detail)
                self.assertEqual(explained, basic)
                self.assertIsNone(basic["vendor"])
                self.assertNotIn("comparison", basic)

    def test_unlocatable_reference_errors_do_not_guess_source_positions(self):
        self.path.write_text('{"private-value": 1, "private-value": 2}', encoding="utf8")
        report = self.check(expect=self.path, explain=True, error="E1003")
        self.assertEqual(report["reference_error"], {"reason": "duplicate_key"})
        with patch("juicenetcli.expectations.json.loads", side_effect=RecursionError):
            report = inspect_captures("cisco", self.path, self.path, expect=self.path, explain=True)
        self.assertEqual((report["ok"], report["stage"], report["error_code"]), (False, "expect", "E1003"))
        self.assertEqual(report["reference_error"], {"reason": "invalid_json"})
        report = self.check(expect=self.path.with_name("absent"), explain=True, error="E1005")
        self.assertNotIn("reference_error", report)

    def test_deep_reference_preserves_the_json_decoders_failure_location_when_available(self):
        # Some Python builds reach the end of this input. Others hit a nesting limit first.
        raw = "[" * 2000
        self.path.write_text(raw, encoding="utf8")
        with self.assertRaises((json.JSONDecodeError, RecursionError)) as raised:
            json.loads(raw)
        expected = {"reason": "invalid_json"}
        if isinstance(raised.exception, json.JSONDecodeError):
            expected.update(line=1, column=len(raw) + 1)
        report = self.check(expect=self.path, explain=True, error="E1003")
        self.assertEqual(report["stage"], "expect")
        self.assertEqual(report["reference_error"], expected)

    def test_invalid_json_and_duplicate_keys(self):
        good = json.dumps(self.expected())
        for raw in ("{", "[" * 2000, '{"schema_version":1,' + good[1:],
                    good.replace('"name":', '"name":"private-value","name":')):
            self.path.write_text(raw, encoding="utf8")
            report = self.check(config=SAMPLES / "cisco-config.txt", expect=self.path, error="E1003")
            self.assertEqual(report["stage"], "expect")

    def test_many_missing_ports_bound_details_without_truncating_counts(self):
        expected = self.expected()
        expected["interfaces"].extend({**expected["interfaces"][0], "name": f"GigabitEthernet1/{i}"}
                                      for i in range(50))
        diff = self.compare(expected, error="E6001")["comparison"]
        self.assertEqual(diff["missing"], 50)
        self.assertEqual(len(diff["differences"]), 20)

    def test_malformed_capture_keeps_original_stage_with_expectations(self):
        self.path.write_text("Vlan10 192.0.2.1 YES\n", encoding="utf8")
        result = self.check(brief=self.path, config=SAMPLES / "cisco-config.txt",
                            expect=SAMPLES / "cisco-expect.json", error="E4002")
        self.assertEqual(result["stage"], "brief")
        self.assertEqual(result["rejected_lines"], [1])
        self.assertNotIn("comparison", result)

    def test_cisco_trunk_exclusions_are_compared_and_cannot_be_truncated(self):
        data = self.expected()
        cmd = "switchport trunk allowed vlan except 10,20-30"
        data["config"] += ["interface GigabitEthernet0/1", cmd]
        ref = self.path.with_suffix(".json")
        ref.write_text(json.dumps(data), encoding="utf8")
        block = "\n".join(data["config"])
        self.path.write_text(block, encoding="utf8")
        self.check(config=self.path, expect=ref)
        for suffix in ("", "none", "all", "30-20", "20,5000", "10,20-30\n,40"):
            self.path.write_text(block.removesuffix("10,20-30") + suffix, encoding="utf8")
            report = self.check(config=self.path, expect=ref, error="E4002")
            self.assertEqual(report["reason"], "invalid_config_line")

    def test_replay_never_loses_a_wrapped_trunk_list_tail(self):
        for vendor, command, tail in (
            ("huawei", "port trunk allow-pass vlan 10 20", "30 40"),
            ("huawei", "undo port trunk allow-pass vlan 10 20", "TO 40"),
            ("cisco", "switchport trunk allowed vlan 10,20", ",30,40"),
            ("cisco", "switchport trunk allowed vlan add 10", "-30,40"),
            ("cisco", "switchport trunk allowed vlan remove 20", "30"),
        ):
            with self.subTest(command=command):
                data = self.expected(vendor)
                data["config"] += ["interface GE0/0/1", command]
                ref = self.path.with_suffix(".json")
                ref.write_text(json.dumps(data), encoding="utf8")
                block = "\n".join(data["config"]) + "\n"
                self.path.write_text(block + "   " + tail + "\n", encoding="utf8")
                result = self.check(vendor, config=self.path, expect=ref, error="E4002")
                self.assertEqual((result["reason"], result["line"]), ("invalid_config_line", len(data["config"]) + 1))
                self.path.write_text(block + " description 30 40\nbanner motd ^C\n30 40\n^C\n", encoding="utf8")
                self.check(vendor, config=self.path, expect=ref)

    def test_trunk_config_comparison_preserves_order_and_detects_lost_tail(self):
        data = self.expected("huawei")
        data["config"] += ["interface GE0/0/1", "port link-type trunk", "port trunk allow-pass vlan 10 20"]
        capture = self.path.with_name("config.txt")
        ref = self.path.with_name("expect.json")
        ref.write_text(json.dumps(data), encoding="utf8")
        capture.write_text("\n ".join(data["config"]), encoding="utf8")
        self.check("huawei", config=capture, expect=ref)
        for changed, pos in ((data["config"][:-1], 6), (data["config"] + ["shutdown"], 7),
                             (data["config"][:-2] + list(reversed(data["config"][-2:])), 5)):
            capture.write_text("\n".join(changed), encoding="utf8")
            report = self.check("huawei", config=capture, expect=ref, error="E6001")
            self.assertEqual(report["comparison"]["first_config_difference"], pos)
