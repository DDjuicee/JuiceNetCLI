"""Offline Huawei lab checks use only synthetic console exchanges and a separate reference."""
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from juicenetcli import __version__, replay
from juicenetcli.main import main

SAMPLES = Path(__file__).parents[1] / "examples" / "vrp-console"


class EnspChecks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="private-folder-")
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name) / "实验 一"
        shutil.copytree(SAMPLES, self.directory)
        self.version = self.directory / "huawei-version.txt"
        self.brief = self.directory / "huawei-brief.txt"
        self.paged = self.directory / "huawei-paged.txt"
        self.expect = self.directory / "huawei-expect.json"

    def cli(self, *args, status=0):
        out, err = io.StringIO(), io.StringIO()
        argv = ["jncli", "ensp-check", str(self.directory), *args]
        with (
            patch("sys.argv", argv),
            patch.dict(os.environ, JNCLI_HOME=str(self.directory / "audit")),
            patch("subprocess.Popen") as child, patch("socket.socket.connect") as connect,
            patch("juicenetcli.main.Journal") as journal, patch("juicenetcli.ssh.OpenSSH") as transport,
            redirect_stdout(out), redirect_stderr(err),
        ):
            self.assertEqual(main(), status, out.getvalue() + err.getvalue())
        for mock in (child, connect, journal, transport):
            mock.assert_not_called()
        self.assertFalse((self.directory / "audit").exists())
        self.assertEqual(err.getvalue(), "")
        for secret in ("private-folder", "实验 一", "EXAMPLE", "S5700", "5.130", "NULL0", "Vlanif",
                       "192.0.2.", "private-value", "V200R", "unassigned"):
            self.assertNotIn(secret, out.getvalue())
        return out.getvalue()

    def test_only_three_named_files_are_read_once_and_no_files_are_written(self):
        for name in ("huawei-config.txt", "huawei-paged.txt", "other.txt"):
            (self.directory / name).write_text("private-value", encoding="utf8")
        before = {p: p.read_bytes() for p in self.directory.iterdir()}
        with patch("juicenetcli.replay._read_text", wraps=replay._read_text) as read:
            report = json.loads(self.cli("--json"))
        self.assertCountEqual([c.args[0] for c in read.call_args_list], [self.version, self.brief, self.expect])
        self.assertEqual(before, {p: p.read_bytes() for p in self.directory.iterdir()})
        self.assertEqual((report["mode"], report["version"], report["case"]),
                         ("offline", __version__, "huawei-brief"))
        self.assertTrue(report["ok"] and report["comparison"]["ok"])
        self.assertIsNone(report["comparison"]["config_matches"])
        self.assertTrue(report["console_prompts_matched"] and report["status_counts_checked"])
        self.assertEqual((report["interfaces"], report["skipped"]), (2, 0))
        zh = self.cli()
        self.assertIn("只核对本地文件", zh)
        self.assertIn("2 个接口", zh)
        self.assertIn("四项状态计数一致", zh)
        self.assertIn("独立清单一致", zh)
        en = self.cli("--lang", "en")
        self.assertIn("No device connection", en)
        self.assertIn("independent reference", en)

    def test_missing_or_invalid_reference_is_never_a_parse_only_success(self):
        self.expect.unlink()
        output = self.cli(status=1)
        for text in ("未通过", "huawei-expect.json", "huawei-version.txt", "huawei-brief.txt"):
            self.assertIn(text, output)
        self.assertNotIn("huawei-paged.txt", output)
        result = json.loads(self.cli("--json", status=1))
        self.assertEqual((result["stage"], result["error_code"]), ("expect", "E1005"))
        self.assertIsNone(result["interfaces"])
        for contents in (b'{"model": "private-value"}', b"\xff", b"A" * (2 * 1024 * 1024 + 1)):
            self.expect.write_bytes(contents)
            report = json.loads(self.cli("--json", status=1))
            self.assertEqual(report["stage"], "expect")
            self.assertNotIn("comparison", report)

    def test_reference_json_positions_use_original_line_breaks_and_never_include_input(self):
        for newline in ("\n", "\r\n", "\r"):
            with self.subTest(newline=repr(newline)):
                bad = newline.join(("{", '  "private-value": 1,', '  "私": ?', "}"))
                self.expect.write_bytes(bad.encode("utf-8-sig"))
                with patch("juicenetcli.replay._read_text", wraps=replay._read_text) as read:
                    report = json.loads(self.cli("--json", status=1))
                read.assert_called_once_with(self.expect)
                self.assertEqual((report["stage"], report["error_code"]), ("expect", "E1003"))
                self.assertEqual(report["reference_error"], {"reason": "invalid_json", "line": 3, "column": 8})
                self.assertNotIn("私", json.dumps(report, ensure_ascii=False))
                output = self.cli(status=1)
                self.assertIn("第 3 行", output)
                self.assertIn("第 8 列", output)
                self.assertNotIn("已核对", output)
                self.assertIn("column 8", self.cli("--lang", "en", status=1))

    def test_reference_diagnostics_show_only_fixed_fields_and_one_based_item_numbers(self):
        ref = json.loads(self.expect.read_text("utf8"))
        first = ref["interfaces"][0]
        second = ref["interfaces"][1]
        for field, value in (("name", "private-value"), ("address", "192.0.2.1/35"),
                             ("physical", "private-value"), ("protocol", False), ("vpn", ["private-value"])):
            with self.subTest(field=field):
                ref["interfaces"][1] = {**second, field: value}
                self.expect.write_text(json.dumps(ref), encoding="utf8")
                report = json.loads(self.cli("--json", status=1))
                self.assertEqual(report["reference_error"], {"reason": "invalid_field", "section": "interfaces",
                                                            "index": 2, "field": field})
                self.assertNotIn("comparison", report)
                self.assertNotIn("line", report)
        ref["interfaces"][1] = {**second, "name": first["name"].upper()}
        self.expect.write_text(json.dumps(ref), encoding="utf8")
        detail = json.loads(self.cli("--json", status=1))["reference_error"]
        self.assertEqual(detail, {"reason": "duplicate_interface", "section": "interfaces", "field": "name",
                                  "index": 2, "first_index": 1})
        self.assertIn("接口第 2 项", self.cli(status=1))
        self.assertIn("first at item 1", self.cli("--lang", "en", status=1))

    def test_large_reference_can_be_corrected_without_using_device_output_as_the_answer(self):
        ref = json.loads(self.expect.read_text("utf8"))
        ref["interfaces"] = [dict(ref["interfaces"][1], name=f"Vlanif{i}") for i in range(1, 501)]
        item = ref["interfaces"][394]
        item["private-value"] = "private-value"
        for reason in ("unexpected_field", "missing_field"):
            self.expect.write_text(json.dumps(ref), encoding="utf8")
            detail = json.loads(self.cli("--json", status=1))["reference_error"]
            self.assertEqual(detail["index"], 395)
            self.assertEqual(detail["reason"], reason)
            if reason == "unexpected_field":
                self.assertNotIn("field", detail)
                del item["vpn"]
            else:
                self.assertEqual(detail["field"], "vpn")
                self.assertIn("接口第 395 项", self.cli(status=1))

    def test_plain_and_paged_are_never_substituted_for_each_other(self):
        self.assertIn("huawei-paged.txt", self.cli("--paged-brief", status=1))
        raw = self.brief.read_text("utf8")
        self.paged.write_text(raw, encoding="utf8")
        self.assertIn("missing_page_break", self.cli("--paged-brief", status=1))
        self.paged.write_text(raw.replace("Vlanif10", "---- More ----\nVlanif10"), encoding="utf8")
        self.brief.unlink()
        self.assertIn("huawei-brief.txt", self.cli(status=1))
        report = json.loads(self.cli("--paged-brief", "--json"))
        self.assertEqual((report["case"], report["pages"]), ("huawei-paged", 2))
        self.assertTrue(report["comparison"]["ok"])
        self.paged.write_text(self.paged.read_text("utf8").replace("/24", "/25"), encoding="utf8")
        output = self.cli("--paged-brief", status=1)
        self.assertIn("E6001", output)
        self.assertIn("清单第 1 项 · 第 2 页 · 摘要第 12 行", output)
        self.assertIn("address", output)

    def test_vrp_physical_down_reasons_are_checked_and_compared_verbatim_on_both_layouts(self):
        original = self.brief.read_text("utf8")
        ref = json.loads(self.expect.read_text("utf8"))
        for flag, legend in (("^down", "standby"), ("!down", "FIB overload down")):
            with self.subTest(flag=flag):
                body = original.replace("*down: administratively down", f"{flag}: {legend}")
                body = body.replace("*down", flag)
                self.brief.write_text(body, encoding="utf8")
                self.paged.write_text(body.replace("Vlanif10", "---- More ----\nVlanif10"), encoding="utf8")
                ref["interfaces"][0]["physical"] = flag
                self.expect.write_text(json.dumps(ref), encoding="utf8")
                for args, pages in (([], None), (["--paged-brief"], 2)):
                    report = json.loads(self.cli("--json", *args))
                    self.assertTrue(report["ok"] and report["status_counts_checked"])
                    self.assertTrue(report["comparison"]["ok"])
                    self.assertEqual((report["interfaces"], report["skipped"]), (2, 0))
                    self.assertEqual(report.get("pages"), pages)
                ref["interfaces"][0]["physical"] = "down"
                self.expect.write_text(json.dumps(ref), encoding="utf8")
                mismatch = json.loads(self.cli("--paged-brief", "--json", status=1))
                self.assertEqual(mismatch["error_code"], "E6001")
                self.assertEqual(mismatch["comparison"]["differences"], [
                    {"expected_index": 1, "observed_index": 2, "fields": ["physical"],
                     "observed_line": 12, "observed_page": 2}
                ])
                self.brief.write_text(body.replace("DOWN in Physical is 1", "DOWN in Physical is 0"),
                                      encoding="utf8")
                error = json.loads(self.cli("--json", status=1))
                self.assertEqual((error["reason"], error["line"]), ("status_count_mismatch", 5))

    def test_vrp_down_prefixes_cannot_qualify_up_or_the_protocol_column(self):
        ref = json.loads(self.expect.read_text("utf8"))
        row = ref["interfaces"][0].copy()
        for field, value in (("physical", "^up"), ("physical", "!UP"), ("physical", "*!down"),
                             ("physical", "!down(s)"), ("protocol", "^down"), ("protocol", "!down")):
            with self.subTest(field=field, value=value):
                ref["interfaces"][0] = {**row, field: value}
                self.expect.write_text(json.dumps(ref), encoding="utf8")
                result = json.loads(self.cli("--json", status=1))
                self.assertEqual((result["stage"], result["error_code"]), ("expect", "E1003"))
                self.assertEqual(result["reference_error"]["field"], field)

    def test_control_boundaries_and_counter_conflicts_are_explained_without_raw_values(self):
        raw = self.brief.read_text("utf8")
        self.brief.write_text(raw.replace("EXAMPLE-SW", "private-value"), encoding="utf8")
        self.assertIn("console_prompt_mismatch", self.cli(status=1))
        self.brief.write_text(raw.replace("up(s)", "down"), encoding="utf8")
        output = self.cli(status=1)
        self.assertIn("status_count_mismatch", output)
        self.assertIn("第 6 行", output)
        self.assertNotIn("独立清单一致", output)
        self.brief.write_text(raw.replace("up(s)", "private-value"), encoding="utf8")
        self.assertIn("拒绝 1 行", self.cli(status=1))
        self.brief.write_text(raw.replace("Vlanif10", "---- More ----\nVlanif10"), encoding="utf8")
        self.assertIn("--paged-brief", self.cli(status=1))
        self.version.write_text(self.version.read_text("utf8").replace("display version", "display vlan"),
                                encoding="utf8")
        output = self.cli(status=1)
        self.assertIn("huawei-version.txt", output)
        self.assertIn("invalid_console_command", output)
        self.assertNotIn("--paged-brief", output)
        self.version.write_text("---- More ----\n", encoding="utf8")
        self.assertIn("版本文件需要完整的单页回显", self.cli(status=1))

    def record_software(self, number, **extra):
        ref = json.loads((SAMPLES / "huawei-expect.json").read_text("utf8"))
        ref.update(vrp_software_version=number, **extra)
        self.expect.write_text(json.dumps(ref), encoding="utf8")

    def test_software_product_and_chassis_are_checked_independently(self):
        self.assertNotIn("vrp_software_version_checked", json.loads(self.cli("--json")))
        self.record_software("5.130")
        report = json.loads(self.cli("--json"))
        self.assertTrue(report["vrp_software_version_checked"] and report["comparison"]["ok"])
        self.assertIn("VRP 软件版本一致", self.cli())
        self.assertIn("VRP software version matches", self.cli("--lang", "en"))
        original = self.version.read_text("utf8")
        for old, new, field in (("V200R009", "V200R019", "os_version"), ("-HI", "-SI", "model")):
            with self.subTest(field=field):
                self.version.write_text(original.replace(old, new), encoding="utf8")
                err = json.loads(self.cli("--json", status=1))
                self.assertTrue(err["vrp_software_version_checked"])
                self.assertEqual((err["stage"], err["error_code"]), ("compare", "E6001"))
                self.assertEqual(err["comparison"]["device_fields"], [field])

    def test_software_mismatch_with_same_product_stops_before_the_brief(self):
        self.record_software("5.13")
        with patch("juicenetcli.replay._read_text", wraps=replay._read_text) as read:
            err = json.loads(self.cli("--json", status=1))
        self.assertEqual([call.args[0] for call in read.call_args_list], [self.expect, self.version])
        self.assertEqual((err["stage"], err["error_code"], err["line"]), ("version", "E6001", 3))
        self.assertEqual(err["reason"], "vrp_software_version_mismatch")
        self.assertNotIn("vrp_software_version_checked", err)
        self.assertNotIn("comparison", err)
        self.assertNotIn("5.13", self.cli(status=1))
        self.assertIn("vrp_software_version", self.cli("--lang", "en", status=1))

    def test_software_reference_requires_a_dotted_ascii_string_before_io(self):
        for value in (None, [], {}, False, 5, 5.13, "", "5", ".5", "5.", "5..13", "5.13 ",
                      "5.13\n", " 5.13", "５.１３", "Version 5.13", "5.13x", "private-value"):
            with self.subTest(value=value):
                self.record_software(value)
                with patch("juicenetcli.replay._read_text", wraps=replay._read_text) as read:
                    err = json.loads(self.cli("--json", status=1))
                read.assert_called_once_with(self.expect)
                self.assertEqual((err["stage"], err["error_code"]), ("expect", "E1003"))
                self.assertEqual(err["reference_error"],
                                 {"reason": "invalid_field", "field": "vrp_software_version"})

    def test_software_ignores_unrelated_versions_and_rejects_damaged_or_duplicate_banners(self):
        self.record_software("5.130")
        lines = self.version.read_text("utf8").splitlines()
        banner = lines[2]
        body = lines[:2] + ["BootROM Version 5.130", "PCB Version 5.130"]
        for candidate, reason, line in (
            ([], "missing_vrp_software_line", 2),
            ([banner, banner], "duplicate_vrp_software_line", 6),
            ([banner, banner.replace("5.130", "8.11")], "duplicate_vrp_software_line", 6),
            ([banner.replace("5.130", "private-value")], "invalid_vrp_software_line", 5),
            ([banner.replace("5.130", "5.130x")], "invalid_vrp_software_line", 5),
            ([banner + " Version 5.130"], "invalid_vrp_software_line", 5),
            ([banner.replace("5.130", "5.130, Version 5.131")], "invalid_vrp_software_line", 5),
            ([banner.replace("(S5700 ", "(S5700 Version 8.01 ")], "invalid_vrp_software_line", 5),
        ):
            with self.subTest(reason=reason, line=line):
                self.version.write_bytes("\r\n".join(body + candidate + lines[3:]).encode("utf-8-sig"))
                result = json.loads(self.cli("--json", status=1))
                self.assertEqual((result["stage"], result["error_code"]), ("version", "E4002"))
                self.assertEqual((result["reason"], result["line"]), (reason, line))
                self.assertNotIn("vrp_software_version_checked", result)

    def test_software_works_with_both_pagers_and_preserves_mixed_source_line_endings(self):
        self.record_software("5.130", version_page_lines=[1, 2])
        version = self.version.read_text("utf8").replace("VRP (R)", "---- More ----\n\nVRP (R)")
        self.version.write_bytes(("\r\n" + version.replace(", Version ", ",\tversion  ")).encode("utf-8-sig"))
        brief = self.brief.read_text("utf8").replace("\n", "\r\n").replace("\r\n\r\n", "\n\r\n")
        self.paged.write_bytes(brief.replace("Vlanif10", "---- More ----\r\nVlanif10").encode())
        ok = json.loads(self.cli("--paged-brief", "--json"))
        self.assertTrue(ok["version_page_lines_checked"] and ok["vrp_software_version_checked"])
        self.assertEqual((ok["version_pages"], ok["pages"]), (2, 2))
        self.record_software("8.200", version_page_lines=[1, 2])
        err = json.loads(self.cli("--paged-brief", "--json", status=1))
        self.assertEqual((err["failed_page"], err["line"], err["stage"]), (2, 6, "version"))
        self.assertNotIn("pages", err)
        self.assertNotIn("8.200", json.dumps(err))

    def test_software_numeric_only_and_multi_component_versions_remain_exact(self):
        raw = self.version.read_text("utf8").replace("5.130 (S5700 V200R009C01SPC012)", "8.02.013")
        self.version.write_text(raw, encoding="utf8")
        self.record_software("8.02.013", os_version="VRP Version 8.02.013")
        result = json.loads(self.cli("--json"))
        self.assertTrue(result["vrp_software_version_checked"])
        self.assertNotIn("8.02.013", json.dumps(result))
        self.record_software("8.2.013", os_version="VRP Version 8.02.013")
        self.assertEqual(json.loads(self.cli("--json", status=1))["error_code"], "E6001")

    def version_pages(self, expected):
        ref = json.loads((SAMPLES / "huawei-expect.json").read_text("utf8"))
        ref["version_page_lines"] = expected
        self.expect.write_text(json.dumps(ref), encoding="utf8")
        version = (SAMPLES / "huawei-version.txt").read_text("utf8")
        return version.replace("Quidway", "---- More ----\nQuidway")

    def test_version_page_reference_is_validated_before_any_device_text_is_read(self):
        for bad in (None, False, 2, [], [3], [2, 0], [2, -1], [2, True], [2, 1.0], [2, "private-value"],
                    [2, {}], {"private-value": 1}):
            with self.subTest(bad=bad):
                self.version_pages(bad)
                with patch("juicenetcli.replay._read_text", wraps=replay._read_text) as read:
                    error = json.loads(self.cli("--json", status=1))
                read.assert_called_once_with(self.expect)
                self.assertEqual((error["stage"], error["error_code"]), ("expect", "E1003"))
                self.assertEqual(error["reference_error"]["field"], "version_page_lines")
                if isinstance(bad, list) and len(bad) == 2:
                    self.assertEqual(error["reference_error"]["index"], 2)
                    self.assertIn("版本第 2 页", self.cli(status=1))
                    self.assertIn("version page 2", self.cli("--lang", "en", status=1))

    def test_version_and_brief_pages_are_counted_and_located_independently(self):
        version = self.version_pages([2, 1, 1]).replace(
            "---- More ----", "\t\u001b[7m---- More ----\u001b[0m\n\t").replace(
            "2 hours", "2 hours\n---- More ----\nprivate-value")
        self.version.write_bytes(("\n" + version.replace("\n", "\r\n")).encode("utf-8-sig"))
        brief = self.brief.read_text("utf8").replace("Vlanif10", "---- More ----\nVlanif10")
        self.paged.write_text(brief, encoding="utf8")
        for opts, pages in (([], None), (["--paged-brief"], 2)):
            with self.subTest(opts=opts):
                with patch("juicenetcli.replay._read_text", wraps=replay._read_text) as read:
                    report = json.loads(self.cli("--json", *opts))
                self.assertEqual(read.call_count, 3)
                self.assertTrue(report["version_page_lines_checked"])
                self.assertEqual((report["version_pages"], report.get("pages")), (3, pages))
                self.assertTrue(report["console_prompts_matched"] and report["comparison"]["ok"])
                self.assertIn("版本 3 页", self.cli(*opts))
                self.assertIn("Version output 3 pages", self.cli("--lang", "en", *opts))
        self.paged.write_text(brief.replace("192.0.2.10/24", "invalid"), encoding="utf8")
        error = json.loads(self.cli("--paged-brief", "--json", status=1))
        self.assertEqual((error["stage"], error["failed_page"], error["rejected_lines"]), ("brief", 2, [12]))
        self.assertEqual((error["version_pages"], error["pages"]), (3, 2))
        self.assertTrue(error["version_page_lines_checked"])

    def test_version_page_differences_stop_before_the_brief_and_use_original_line_numbers(self):
        for counts, reason, line, page in (
            ([1, 2], "version_page_length_mismatch", 2, 1),
            ([2, 2], "version_page_length_mismatch", 5, 2),
            ([2, 1, 1], "version_page_count_mismatch", 5, 2),
        ):
            with self.subTest(counts=counts):
                self.version.write_text(self.version_pages(counts), encoding="utf8")
                with patch("juicenetcli.replay._read_text", wraps=replay._read_text) as read:
                    error = json.loads(self.cli("--json", status=1))
                self.assertEqual([c.args[0] for c in read.call_args_list], [self.expect, self.version])
                self.assertEqual((error["stage"], error["error_code"]), ("version", "E6001"))
                self.assertEqual((error["reason"], error["line"], error["failed_page"]), (reason, line, page))
                self.assertNotIn("version_page_lines_checked", error)
                self.assertNotIn("comparison", error)
                self.assertIn("version_page_lines", self.cli(status=1))
        body = self.version_pages([2, 1]).replace("2 hours", "2 hours\n---- More ----\nprivate-value")
        self.version.write_text(body, encoding="utf8")
        report = json.loads(self.cli("--json", status=1))
        self.assertEqual((report["reason"], report["line"]), ("version_page_count_mismatch", 6))

    def test_version_checks_reject_bad_boundaries_repeats_and_embedded_prompts(self):
        original = self.version_pages([2, 1])
        marker = "---- More ----"
        for text, counts, reason, line, page in (
            (original.replace(marker, ""), [2, 1], "missing_page_break", 1, 1),
            (original.replace(marker, marker + "\n" + marker), [2, 1, 1], "empty_page", 5, 2),
            (marker + "\n" + original, [1, 2, 1], "empty_page", 1, 1),
            (original.rstrip() + "\n" + marker, [2, 1, 1], "empty_page", 8, 3),
            (original.replace(marker, "x" + marker), [2, 1], "pagination", 4, 1),
            (original.replace("Quidway", "Truncated\nQuidway"), [2, 2], "truncated", 5, 2),
            (original.replace("Quidway", "<EXAMPLE-SW>\nQuidway"), [2, 2], "unexpected_console_prompt", 5, 2),
            (original.replace("Quidway", "\x08Quidway"), [2, 1], "invalid_terminal_data", 5, 2),
            (original.replace("2 hours", "2 hours\n" + marker + "\n" + original.splitlines()[4]),
             [2, 1, 1], "duplicate_version_page", 7, 3),
        ):
            with self.subTest(reason=reason, line=line):
                self.version_pages(counts)
                self.version.write_text(text, encoding="utf8")
                item = json.loads(self.cli("--json", status=1))
                self.assertEqual((item["stage"], item["error_code"]), ("version", "E4002"))
                self.assertEqual((item["reason"], item["line"], item["failed_page"]), (reason, line, page))
                self.assertNotIn("comparison", item)

    def test_version_page_counts_never_replace_identity_command_or_prompt_checks(self):
        body = self.version_pages([2, 1])
        for changed, code in (
            (body.replace("S5700-28C-HI", "S5700-28C-EI"), "E6001"),
            (body.replace("Quidway", "Error: private-value\nQuidway"), "E5002"),
            (body.replace("display version", "display vlan"), "E4002"),
            (body.replace("EXAMPLE-SW", "OTHER-SW"), "E4002"),
            (body.replace("Quidway", "Cisco IOS Software, Version 1\nQuidway"), "E3003"),
        ):
            with self.subTest(code=code, size=len(changed)):
                self.version.write_text(changed, encoding="utf8")
                error = json.loads(self.cli("--json", status=1))
                self.assertEqual(error["error_code"], code)
                if code == "E6001":
                    self.assertEqual(error["stage"], "compare")
                    self.assertEqual(error["comparison"]["device_fields"], ["model"])

    def test_version_screen_order_and_omission_markers_are_not_validated_by_line_count_alone(self):
        original = self.version_pages([2, 1])
        lines = original.splitlines()
        reversed_pages = "\n".join([lines[0], lines[4], lines[3], lines[1], lines[2], lines[5]])
        for body, counts, reason, line in (
            (reversed_pages, [1, 2], "missing_version_header", 2),
            (original.replace("Quidway", "...\nQuidway"), [2, 2], "truncated", 5),
            (original.replace("Quidway", "……\nQuidway"), [2, 2], "truncated", 5),
            (original.replace("Quidway", "password private-value\nQuidway"), [2, 2],
             "obscured_version_line", 5),
        ):
            with self.subTest(reason=reason, length=len(body)):
                self.version_pages(counts)
                self.version.write_text(body, encoding="utf8")
                report = json.loads(self.cli("--json", status=1))
                self.assertEqual((report["error_code"], report["reason"], report["line"]),
                                 ("E4002", reason, line))
                self.assertNotIn("version_page_lines_checked", report)

    def test_plain_body_is_not_an_implicit_fallback_and_symlink_files_are_not_read(self):
        self.brief.write_text("Interface IP Address/Mask Physical Protocol\nNULL0 unassigned up up(s)",
                              encoding="utf8")
        report = json.loads(self.cli("--json", status=1))
        self.assertEqual(report["reason"], "invalid_console_command")
        with patch.object(Path, "is_symlink", return_value=True), patch("juicenetcli.replay._read_text") as read:
            self.assertIn("E1005", self.cli(status=1))
            read.assert_not_called()

    def test_no_counters_is_distinct_from_having_verified_them(self):
        body = self.brief.read_text("utf8").splitlines()
        self.brief.write_text("\n".join(line for line in body if not line.startswith("The number")),
                              encoding="utf8")
        self.assertIn("未提供状态计数", self.cli())
        self.assertNotIn("status_counts_checked", json.loads(self.cli("--json")))

    def test_incomplete_or_failed_internal_comparisons_never_print_success(self):
        for report in ({"ok": True}, {"ok": True, "console_prompts_matched": True},
                       {"ok": True, "comparison": {"ok": True}}):
            with patch("juicenetcli.replay.inspect_captures", return_value=report):
                self.assertFalse(json.loads(self.cli("--json", status=1))["ok"])
        with patch("juicenetcli.replay.inspect_captures", side_effect=RuntimeError("private-value")):
            self.assertIn("E9000", self.cli(status=1))
