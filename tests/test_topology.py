"""Synthetic topology descriptions, never actual lab projects or device settings."""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from juicenetcli import __version__
from juicenetcli.main import main

DEVICES = """
<dev id="id-FIRST" model="AR2220" name="private-router" settings="sensitive-value">
  <slot><interface count="1" interfacename="GE"/></slot>
  <slot><interface count="2" interfacename="Serial"/><interfaceMap data="private-map"/></slot>
</dev>
<dev id="id-SECOND" model="S3700" system_mac="private-mac">
  <slot><interface count="6" interfacename="Ethernet"/></slot>
</dev>
<dev id="id-THIRD" model="private-model"><slot/></dev>
"""
LINES = """
<line srcDeviceID="id-FIRST" destDeviceID="id-SECOND">
  <interfacePair srcIndex="0" tarIndex="4" lineName="private-line"/>
  <interfacePair srcIndex="2" tarIndex="1"/>
</line>
"""


def project(devices=DEVICES, lines=LINES):
    return (f'<topo><devices>{devices}</devices><lines>{lines}</lines>'
            '<shapes/><txttips><txttip text="private-note"/></txttips></topo>')


class TopologyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private-project-")
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.file = self.folder / "练习 private-path.topo"

    def cli(self, *args, status=0):
        out, err = io.StringIO(), io.StringIO()
        before = {p: p.read_bytes() for p in self.folder.iterdir() if p.is_file()}
        with (
            patch("sys.argv", ["jncli", "ensp-topology", str(self.file), *args]),
            patch.dict(os.environ, JNCLI_HOME=str(self.folder / "audit")),
            patch("juicenetcli.main.Journal") as journal, patch("subprocess.Popen") as child,
            patch("socket.socket.connect") as connect, patch("juicenetcli.ssh.OpenSSH") as ssh,
            redirect_stdout(out), redirect_stderr(err),
        ):
            self.assertEqual(main(), status, out.getvalue() + err.getvalue())
        self.assertEqual(err.getvalue(), "")
        for mock in (journal, child, connect, ssh):
            mock.assert_not_called()
        self.assertFalse((self.folder / "audit").exists())
        self.assertEqual(before, {p: p.read_bytes() for p in self.folder.iterdir() if p.is_file()})
        for marker in ("private-", "sensitive-value", "id-FIRST", "id-SECOND", "id-THIRD", "练习"):
            self.assertNotIn(marker, out.getvalue())
        return out.getvalue()

    def report(self, data, *, ok=True):
        self.file.write_bytes(data if isinstance(data, bytes) else data.encode("utf8"))
        report = json.loads(self.cli("--json", status=0 if ok else 1))
        self.assertIs(report["ok"], ok)
        self.assertEqual(report["version"], __version__)
        self.assertEqual(report["mode"], "offline")
        self.assertFalse(report["device_checked"])
        self.assertFalse(report["isolation_verified"])
        return report

    def test_parallel_pairs_and_empty_slots_are_counted_without_copying_names_or_configuration(self):
        report = self.report(project())
        self.assertEqual((report["devices"], report["links"], report["cloud_nodes"]), (3, 2, 0))
        self.assertEqual(report["nodes"], [
            {"index": 1, "model": "AR2220", "ports": 3, "linked_ports": 2},
            {"index": 2, "model": "S3700", "ports": 6, "linked_ports": 2},
            {"index": 3, "model": "other", "ports": 0, "linked_ports": 0},
        ])
        self.assertIn("3 个节点", self.cli())
        self.assertIn("2 条连线", self.cli())
        self.assertIn("未验证", self.cli())
        self.assertIn("No device connection", self.cli("--lang", "en"))

    def test_cloud_and_unconnected_nodes_are_visible_without_asserting_isolation(self):
        cloud = '<dev id="cloud" model="Cloud"><slot><interface count="0"/></slot></dev>'
        report = self.report(project(DEVICES + cloud, ""))
        self.assertEqual((report["links"], report["cloud_nodes"], report["devices"]), (0, 1, 4))
        self.assertEqual([n["linked_ports"] for n in report["nodes"]], [0, 0, 0, 0])
        self.assertIn("Cloud", self.cli())
        self.assertIn("bindings", self.cli("--lang", "en"))

    def test_legacy_unicode_declarations_and_bom_use_the_same_graph(self):
        baseline = self.report(project())
        body = project().replace("private-note", "机密测试")
        declared = '<?xml version="1.0" encoding="UNICODE" ?>\r\n' + body
        for data in (body.encode("utf-8-sig"), declared.encode("gb18030"), declared.encode("utf8"),
                     declared.replace("UNICODE", "GBK").encode("gbk"),
                     declared.replace("UNICODE", "GB18030").encode("gb18030"),
                     declared.replace("UNICODE", "UTF-8").encode("utf-8-sig")):
            with self.subTest(length=len(data)):
                self.assertEqual(self.report(data), baseline)
                self.assertNotIn("机密测试", self.cli())

    def test_reversed_edges_share_the_same_port_inventory(self):
        reverse = ('<line srcDeviceID="id-SECOND" destDeviceID="id-FIRST">'
                   '<interfacePair srcIndex="0" tarIndex="1"/></line>')
        good = self.report(project(lines=LINES + reverse))
        self.assertEqual(good["links"], 3)
        self.assertEqual([n["linked_ports"] for n in good["nodes"]], [3, 3, 0])
        for field, value in (("srcIndex", 1), ("tarIndex", 0)):
            with self.subTest(field=field):
                invalid = reverse.replace(f'{field}="{1 - value}"', f'{field}="{value}"')
                result = self.report(project(lines=LINES + invalid), ok=False)
                self.assertEqual(result["reason"], "reused_port")
                self.assertEqual((result["link_group"], result["pair"]), (2, 1))
                self.assertIn("连线组 2", self.cli(status=1))
                self.assertIn("pair 1", self.cli("--lang", "en", status=1))

    def test_declared_entities_and_unrecognized_content_are_not_processed(self):
        for payload, reason in (
            ('<!DOCTYPE topo [<!ENTITY x "private-text">]>' + project(), "unsupported_xml"),
            ('<!DOCTYPE topo SYSTEM "private-path">' + project(), "unsupported_xml"),
            (project().replace("<slot/>", "<slot>private-text</slot>"), "invalid_structure"),
            (project().replace("<shapes/>", "<shapes><dev/></shapes>"), "invalid_structure"),
            (project().replace('count="1"', 'count="９"'), "invalid_number"),
            (project().replace('count="1"', 'count="' + "1" * 5000 + '"'), "invalid_number"),
        ):
            with self.subTest(reason=reason):
                self.assertEqual(self.report(payload, ok=False)["reason"], reason)
        with patch("juicenetcli.topology._inventory", side_effect=RuntimeError("private-details")):
            self.assertEqual(self.report(project(), ok=False)["error_code"], "E9000")

    def test_invalid_edges_never_produce_partial_inventories(self):
        for bad, reason, pair in (
            (LINES.replace("id-SECOND", "private-unknown"), "unknown_node", None),
            (LINES.replace('tarIndex="1"', 'tarIndex="6"'), "port_out_of_range", 2),
            (LINES.replace('tarIndex="1"', 'tarIndex="4"'), "reused_port", 2),
            (LINES.replace('srcIndex="2"', 'srcIndex="00"'), "reused_port", 2),
            (LINES.replace('srcIndex="0"', 'srcIndex="-1"'), "invalid_number", 1),
            (LINES.replace('tarIndex="4"', ''), "invalid_number", 1),
            ('<line srcDeviceID="id-FIRST" destDeviceID="id-SECOND"/>', "empty_link", None),
        ):
            with self.subTest(reason=reason):
                result = self.report(project(lines=bad), ok=False)
                self.assertEqual((result["error_code"], result["reason"]), ("E1003", reason))
                self.assertEqual((result["link_group"], result.get("pair")), (1, pair))
                self.assertNotIn("nodes", result)
                self.assertNotIn("links", result)
                self.assertIn("E1003", self.cli(status=1))

    def test_rejects_missing_or_duplicate_nodes_and_unrecognized_structures(self):
        for raw, reason in (
            (project(DEVICES.replace("id-SECOND", "id-FIRST")), "duplicate_node"),
            (project(DEVICES.replace('id="id-FIRST"', '')), "invalid_node"),
            (project(DEVICES.replace('count="1"', 'count="private-value"')), "invalid_number"),
            (project(DEVICES.replace('model="AR2220"', '')), "invalid_node"),
            (project("", ""), "empty_topology"),
            (project().replace("<lines>", "<lines/><lines>"), "invalid_structure"),
            (project().replace("interfacePair", "private-other"), "invalid_structure"),
            ("<topo><devices/></topo>", "invalid_structure"),
            ("<private-root/>", "invalid_structure"),
            ("<topo>\n<devices></topo>", "invalid_xml"),
            ("<!DOCTYPE topo>" + project(), "unsupported_xml"),
            ('<?xml version="1.0" encoding="private-codec"?>' + project(), "unsupported_encoding"),
        ):
            with self.subTest(reason=reason):
                result = self.report(raw, ok=False)
                self.assertEqual((result["error_code"], result["reason"]), ("E1003", reason))
                self.assertNotIn("nodes", result)

    def test_limits_and_input_failures_do_not_leak_paths(self):
        self.assertEqual(json.loads(self.cli("--json", status=1))["error_code"], "E1005")
        body = project().encode("utf8")
        data = body.ljust(2 * 1024 * 1024)
        self.assertEqual(self.report(data)["devices"], 3)
        for invalid in (data + b" ", b"\xff\xfe", b"\x80"):
            self.assertEqual(self.report(invalid, ok=False)["error_code"], "E1005")
        self.file.write_bytes(body)
        with patch.object(Path, "is_symlink", return_value=True):
            self.assertEqual(json.loads(self.cli("--json", status=1))["error_code"], "E1005")
        many = project().replace("<shapes/>", "<shapes>" + "<shape/>" * 33000 + "</shapes>")
        self.assertEqual(self.report(many, ok=False)["reason"], "too_many_elements")

    def test_one_project_file_is_read_once_without_opening_referenced_paths(self):
        self.file.write_text(project().replace("sensitive-value", "private-disk.efz"), encoding="utf8")
        original = Path.open
        with patch.object(Path, "open", autospec=True, side_effect=original) as opened:
            from juicenetcli.topology import inspect_topology

            result = inspect_topology(self.file)
        self.assertTrue(result["ok"])
        opened.assert_called_once_with(self.file, "rb")

    def test_explicit_network_paths_are_refused_before_filesystem_access(self):
        from juicenetcli.topology import inspect_topology

        for value in ("//private-share/folder/lab.topo", r"\\private-share\folder\lab.topo"):
            with patch.object(Path, "is_file") as file, patch.object(Path, "is_symlink") as link:
                result = inspect_topology(Path(value))
            file.assert_not_called()
            link.assert_not_called()
            self.assertFalse(result["ok"])
            self.assertEqual(result["error_code"], "E1005")
