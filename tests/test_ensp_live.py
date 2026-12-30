"""An operator's commands reach a synthetic eNSP peer only as two fixed VRP queries."""
import io
import json
import os
import socket
import struct
import tempfile
import unittest
from collections import deque
from contextlib import redirect_stderr, redirect_stdout
from itertools import product
from pathlib import Path
from unittest.mock import patch

from juicenetcli import ensp_windows, replay
from juicenetcli.errors import Error
from juicenetcli.main import main
from juicenetcli.parser import parse_console_query

SAMPLE = Path(__file__).parents[1] / "examples" / "vrp-console"
PROMPT = b"<EXAMPLE-SW>"
VERSION = b"display version\r\n"
BRIEF = b"display ip interface brief\r\n"
PORT = 3627
DEVICE = f'<dev id="a" name="Edge7" model="S5700" com_port="{PORT}"/>'
PROJECT = f'<topo><devices>{DEVICE}<dev id="b" name="PC" model="PC" com_port="0"/></devices><lines/></topo>'


def reply(key):
    data = (SAMPLE / f"huawei-{key}.txt").read_bytes().replace(b"\r\n", b"\n").strip()
    return data.removeprefix(PROMPT).replace(b"\n", b"\r\n")


class Peer:
    def __init__(self, initial=b"", *, version=None, brief=None, fragment=False):
        self.pending = deque([initial]) if initial else deque()
        self.responses = {b"\r\n": b"\r\n" + PROMPT, VERSION: reply("version") if version is None else version,
                          BRIEF: reply("brief") if brief is None else brief}
        self.sent = []
        self.fragment = fragment
        self.closed = False
        self.address = None

    def connect(self, address):
        self.address = address

    def getsockname(self):
        return "127.0.0.1", 51601

    def getpeername(self):
        return self.address

    def settimeout(self, seconds):
        if not 0 < seconds <= 12:
            raise AssertionError("Every operation needs a deadline")

    def sendall(self, data):
        self.sent.append(data)
        if data.startswith(b"\xff"):
            return
        response = self.responses[data]
        if self.fragment:
            self.pending.extend(bytes([v]) for v in response)
        else:
            self.pending.append(response)

    def recv(self, limit):
        if not self.pending:
            raise TimeoutError
        data = self.pending.popleft()
        if len(data) > limit:
            self.pending.appendleft(data[limit:])
        return data[:limit]

    def close(self):
        self.closed = True


class LiveConsoleTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.project = self.root / "实验 private-folder.topo"
        self.project.write_text(PROJECT, encoding="utf8")
        self.env = {"JNCLI_HOME": str(self.root / "audit")}

    def cli(self, *commands, peer=None, extra=(), status=0, node="Edge7", stdin="", owners=(41, 41),
            open_peer=True, tty=False, expected_peers=2):
        peer = Peer() if peer is None else peer
        args = ["jncli", "ensp-connect", str(self.project), "--node", node, *extra]
        for command in commands:
            args.extend(["-c", command])
        out, err = io.StringIO(), io.StringIO()
        stream = io.StringIO(stdin)
        before = self.project.read_bytes()
        with (
            patch.dict(os.environ, self.env), patch("sys.argv", args), patch("sys.stdin", stream),
            patch.object(stream, "isatty", return_value=tty),
            patch("juicenetcli.ensp_live.client_pid", side_effect=owners) as owner,
            patch("socket.socket", return_value=peer) as dial,
            patch("subprocess.Popen") as child, patch("juicenetcli.main.Journal") as journal,
            patch("juicenetcli.ssh.OpenSSH") as ssh, patch("juicenetcli.replay._read_text", wraps=replay._read_text) as disk,
            patch("juicenetcli.simulator.Simulator.execute") as writes,
            redirect_stdout(out), redirect_stderr(err),
        ):
            self.assertEqual(main(), status, out.getvalue() + err.getvalue())
        if open_peer:
            dial.assert_called_once_with(socket.AF_INET, socket.SOCK_STREAM)
            self.assertEqual(peer.address, ("127.0.0.1", PORT))
            self.assertTrue(peer.closed)
            self.assertEqual([call.args for call in owner.call_args_list], [(PORT,), (PORT, 51601)][:expected_peers])
        else:
            dial.assert_not_called()
        if "--expect-file" not in args:
            disk.assert_not_called()
        elif disk.called:
            disk.assert_called_once_with(Path(args[args.index("--expect-file") + 1]))
        for mock in (child, journal, ssh, writes):
            mock.assert_not_called()
        self.assertEqual(self.project.read_bytes(), before)
        self.assertFalse((self.root / "audit").exists())
        output = out.getvalue() + err.getvalue()
        for value in ("private-folder", "private-value", "EXAMPLE-SW", str(self.root), "Traceback"):
            self.assertNotIn(value, output)
        return output

    def expected_file(self, **updates):
        reference = self.root / "private-value.json"
        data = json.loads((SAMPLE / "huawei-expect.json").read_bytes())
        data.update(vrp_software_version="5.130")
        data.update(updates)
        reference.write_text(json.dumps(data), encoding="utf8")
        return ("--json", "--expect-file", str(reference))

    def test_port_overviews_are_not_ip_summaries_on_the_local_console(self):
        for command in ("show interfaces status", "dis int br", "display interface brief | inc down"):
            text = self.cli("sh ver", command, open_peer=False, status=1)
            self.assertIn("E1003", text)
            self.assertNotIn("Protocol", text)

    def test_single_ip_interface_is_local_exact_and_uses_only_the_two_known_reads(self):
        for command, syntax in (("sh ip int Vlan10 br", "cisco"), ("show ip interface Vlan 10 brief", "cisco"),
                                ("dis ip int Vlanif10", "huawei"), ("display ip interface Vlanif 10", "huawei")):
            with self.subTest(command=command):
                peer = Peer(initial=PROMPT, fragment=True)
                output = self.cli(command, peer=peer, extra=("--syntax", syntax))
                self.assertEqual(peer.sent, [VERSION, BRIEF])
                self.assertIn("Vlanif10", output)
                self.assertIn("单接口", output)
                self.assertIn("192.0.2.10", output)
                self.assertNotIn("NULL0", output)
                self.assertIsNone(parse_console_query(command, allow_short=True))
                self.assertIsNone(parse_console_query(command))

    def test_single_ip_interface_compares_and_remembers_unselected_rows(self):
        peer = Peer(initial=PROMPT)
        out = self.cli(peer=peer, tty=True, stdin=(
            "sh ip int Vlan10 br\ndis ip int NULL0\n:changes\n:exit\n"))
        self.assertIn("筛选前] 2 → 2", out)
        self.assertIn("新增 0 · 消失 0 · 变化 0", out)
        self.assertEqual(peer.sent, [VERSION, BRIEF, BRIEF])
        peer = Peer(initial=PROMPT)
        doc = json.loads(self.cli("sh ip int NULL0 b", "dis ip int Vlanif 10",
                                  extra=self.expected_file(), peer=peer))
        self.assertEqual(peer.sent, [VERSION, BRIEF, BRIEF])
        for result, name in zip(doc["results"], ("NULL0", "Vlanif10"), strict=True):
            self.assertEqual(result["total"], 2)
            self.assertEqual(result["filter"], "interface")
            self.assertEqual([r["name"] for r in result["interfaces"]], [name])
        changed = reply("brief").replace(b"192.0.2.10", b"192.0.2.11")
        out = self.cli("sh ip int NULL0 br", status=1, extra=self.expected_file(),
                       peer=Peer(initial=PROMPT, brief=changed))
        self.assertEqual(json.loads(out)["error"]["code"], "E6001")
        self.assertNotIn("192.0.2", out)

    def test_single_ip_interface_errors_hide_table_and_prevalidate_input(self):
        for bad in ("sh ip int Vlan10", "dis ip int Vlanif 10 brief", "sh ip int Vlan1 br | inc up",
                    "dis ip int Gi1/0/1;save", "sh i int Vlan10 br", "sh ip in Vlan10 br",
                    "d ip int Vlanif10", "sh ip int vlan １０ br", "dis ip int a/0", "sh ip int 10 b",
                    "sh ip int Vlan 10 b extra", "sh ip int Vlanif1 br\nsh ver", "dis ip int 10"):
            with self.subTest(bad=bad):
                out = self.cli("sh ver", bad, status=1, open_peer=False)
                self.assertIn("E1003", out)
        self.assertIn("E1003", self.cli("dis ip int NULL0", extra=("--syntax", "cisco"), status=1, open_peer=False))
        for options in ((), ("--json",), ("--verify-only", *self.expected_file()[1:])):
            peer = Peer(initial=PROMPT)
            output = self.cli("sh ip int Vlan1 br", status=1, peer=peer, extra=options)
            self.assertIn("E4002", output)
            self.assertNotIn("Vlanif10", output)
            self.assertNotIn("192.0.2", output)
            self.assertEqual(peer.sent, [VERSION, BRIEF])

    def test_single_ip_interface_hints_do_not_require_a_connection(self):
        from juicenetcli.parser import console_offers
        for prefix, answer in (("sh ip int Vlan10 ", "brief"), ("sh ip int Vlan 10 b", "brief"),
                               ("sh ip int Gi0/1 br ", "<cr>"), ("dis ip int Vlanif 10 ", "<cr>")):
            self.assertEqual(console_offers(prefix, None), [answer])
        for bad in ("sh i int Vlan1 ", "sh ip int Vlan1 br | ", "dis ip int Vlanif1 | ", "sh ip int GE1/ "):
            self.assertFalse(console_offers(bad, None))
        out = self.cli(tty=True, stdin="sh ip int Vlan10 ?\ndis ip int Vlanif10 ?\n:exit\n", open_peer=False)
        self.assertIn("brief", out)
        self.assertIn("<cr>", out)

    def test_pinned_comparison_uses_first_full_table_until_removed_and_never_reads_by_itself(self):
        from juicenetcli.parser import console_offers
        self.assertEqual(console_offers(":changes p", None), [":changes pin"])
        self.assertEqual(console_offers(":changes u", None), [":changes unpin"])
        self.assertEqual(console_offers(":changes pin ", None), [])
        peer = Peer(initial=PROMPT, fragment=True)
        out = self.cli(tty=True, peer=peer, stdin=(
            ":changes pin\nsh ip int Vlan10 br\n:changes pin\n:changes\n:changes pin\n"
            "dis ip int br | inc EMPTY\nsh ip int br | inc NEVER\n:changes\n:changes unpin\n:changes\n"
            ":changes pin\n:changes clear\n:changes\n:changes unpin\n:exit\n"))
        self.assertIn("请先查询", out)
        self.assertIn("已固定", out)
        self.assertIn("已有固定基准", out)
        self.assertIn("固定基准 · 筛选前] 2 → 2", out)
        self.assertIn("IP 接口摘要 · 筛选前] 2 → 2", out)
        self.assertEqual(out.count("新增 0 · 消失 0 · 变化 0"), 2)
        self.assertIn("还需查询 2 次", out)
        self.assertIn("没有固定基准", out)
        self.assertNotIn("NULL0", out)
        self.assertEqual(peer.sent, [VERSION, BRIEF, BRIEF, BRIEF])

    def test_pin_controls_do_not_connect_or_enter_noninteractive_queries(self):
        out = self.cli(tty=True, stdin=":changes pin\n:changes unpin\n:exit\n", open_peer=False, extra=("--lang", "en"))
        self.assertIn("Read", out)
        self.assertIn("No pinned", out)
        for command in (":changes pin", ":changes unpin"):
            self.assertIn("E1003", self.cli(command, open_peer=False, status=1))
            self.assertIn("E1003", self.cli(stdin=command + "\n", open_peer=False, status=1))

    def test_stats_only_skips_identity_and_counts_full_filtered_and_empty_selections(self):
        peer = Peer(initial=PROMPT)
        out = self.cli("sh ver", "dis ip int br", "sh ip int br | inc down", "dis ip int br | inc PRIVATE",
                       peer=peer, extra=("--stats-only",))
        self.assertEqual(peer.sent, [VERSION, BRIEF, BRIEF, BRIEF])
        doc = json.loads(out)
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["mode"], "stats")
        self.assertEqual(doc["transport"], "ensp")
        self.assertNotIn("device", doc)
        self.assertEqual(len(doc["results"]), 3)
        for index, (item, up, down) in enumerate(zip(doc["results"], (1, 0, 0), (1, 1, 0)), 2):
            counts = {"up": up, "down": down}
            self.assertEqual(item, {"command_index": index, "total": 2, "selected": up + down,
                                    "physical": counts, "protocol": counts, "admin_down": down, "unassigned": up})
        for value in ("NULL0", "192.0.", "EXAMPLE", "S5700", "5.130", "PRIVATE", "Edge7", "127.0.0.1"):
            self.assertNotIn(value, out)

    def test_stats_only_requires_an_ip_read_before_console_and_checks_every_row(self):
        flag = ("--stats-only",)
        no_ip = json.loads(self.cli("sh ver", status=1, open_peer=False, extra=flag))
        self.assertEqual(no_ip["error"], {"stage": "input", "code": "E1003", "command_index": None})
        peer = Peer(initial=PROMPT, brief=reply("brief").replace(b"192.0.2.10/24", b"invalid"))
        broken = json.loads(self.cli("dis ip int br | inc up", peer=peer, status=1, extra=flag))
        self.assertEqual(broken["error"], {"stage": "query", "code": "E4002", "command_index": 1})
        self.assertEqual(broken["results"], [])
        self.assertNotIn("device", broken)

    def test_local_stats_never_read_or_print_interface_values_and_ignore_the_filter(self):
        from juicenetcli.parser import console_offers
        self.assertEqual(console_offers(":sta", None), [":stats"])
        peer = Peer(initial=PROMPT, fragment=True)
        out = self.cli(tty=True, peer=peer, stdin=(
            ":stats\ndis ip int br | inc NEVER\n:stats\n:stats\n:changes clear\n:stats\n:exit\n"))
        self.assertEqual(peer.sent, [VERSION, BRIEF])
        self.assertEqual(out.count("请先查询 IP 接口摘要"), 2)
        self.assertEqual(out.count("[最近一次 IP 摘要 · 筛选前] 2 个接口"), 2)
        self.assertEqual(out.count("物理 · up 1 · down 1"), 2)
        self.assertEqual(out.count("协议 · up 1 · down 1"), 2)
        self.assertEqual(out.count("管理关闭 1 · 未分配地址 1"), 2)
        for marker in ("Vlanif10", "192.0.2.", "NULL0", "EXAMPLE"):
            self.assertNotIn(marker, out)

    def test_local_stats_need_a_terminal_and_cannot_open_the_console(self):
        out = self.cli(tty=True, stdin="?\n:stats\n:exit\n", open_peer=False, extra=("--lang", "en"))
        self.assertIn(":stats counts the latest full summary", out)
        self.assertIn("Read the IP interface summary first", out)
        self.assertIn("E1003", self.cli(":stats", open_peer=False, status=1))
        self.assertIn("E1003", self.cli(stdin=":stats\n", open_peer=False, status=1))

    def test_specific_port_status_queries_remain_outside_the_live_console(self):
        for query in ("sh int Gi0/0/7", "display interface GigabitEthernet 0/0/7"):
            with self.subTest(query=query):
                out = self.cli("sh ver", query, status=1, open_peer=False)
                self.assertIn("E1003", out)
                self.assertNotIn("GigabitEthernet0", out)

    def test_terminal_adapts_each_prompt_without_affecting_counts_or_wire_commands(self):
        peer = Peer(initial=PROMPT)
        with patch("juicenetcli.output._terminal_columns", side_effect=[80, 160]):
            text = self.cli("sh ip int br", "dis ip int br | inc down", peer=peer)
        headers = [line for line in text.splitlines() if line.startswith("Interface ")]
        self.assertEqual(len(headers), 2)
        self.assertLess(len(headers[0]), 80)
        self.assertGreater(len(headers[1]), 80)
        self.assertIn("1/2", text)
        self.assertEqual(peer.sent, [VERSION, BRIEF, BRIEF])

    def test_structured_or_summary_output_does_not_consult_terminal_size(self):
        with patch("juicenetcli.output._terminal_columns", side_effect=AssertionError("no terminal access")):
            for flag in ("--json", "--verify-only"):
                out = self.cli("sh ip int br | inc down", extra=(flag, *self.expected_file()[1:]))
                if flag == "--json":
                    doc = json.loads(out)
                    self.assertEqual(len(doc["results"][0]["interfaces"]), 1)
                else:
                    self.assertIn("1/2", out)

    def test_verify_only_checks_full_live_tables_without_publishing_values(self):
        peer = Peer(initial=PROMPT)
        options = ("--verify-only", *self.expected_file()[1:])
        out = self.cli("sh ver", "sh ip int br | inc down", "dis ip int br | inc PRIVATE", peer=peer, extra=options)
        self.assertEqual(peer.sent, [VERSION, BRIEF, BRIEF])
        for text in ("eNSP", "核对通过", "2 次完整核对", "2 个接口", "VRP 软件版本一致", "-c 2", "1/2", "-c 3", "0/2"):
            self.assertIn(text, out)
        for value in ("NULL0", "unassigned", "EXAMPLE", "S5700", "5.130", "PRIVATE", "Edge7", "127.0.0.1"):
            self.assertNotIn(value, out)

    def test_verify_only_checks_software_only_if_explicitly_provided(self):
        options = ("--verify-only", "--expect-file", str(SAMPLE / "huawei-expect.json"), "--lang", "en")
        out = self.cli("sh ip int br", extra=options)
        self.assertIn("Verification passed", out)
        self.assertIn("2 interfaces", out)
        self.assertNotIn("VRP", out)
        self.assertNotIn("NULL0", out)

    def test_verify_only_signals_a_failed_version_probe_without_interface_io(self):
        peer = Peer(initial=PROMPT)
        extra = ("--verify-only", *self.expected_file(model="PRIVATE-3")[1:])
        out = self.cli("sh ip int br", extra=extra, peer=peer, status=1)
        self.assertEqual(peer.sent, [VERSION])
        for value in ("E6001", "核对失败", "-c 1", "model"):
            self.assertIn(value, out)
        for marker in ("核对通过", "S5700", "PRIVATE", "5.130"):
            self.assertNotIn(marker, out)

    def test_verify_only_rejects_invalid_reference_or_query_before_opening(self):
        options = ("--verify-only", "--expect-file", str(self.root / "private-value.json"))
        for text, code in (("sh ip int br", "E1005"), ("sh ver", "E1003"), ("display vlan", "E1003")):
            out = self.cli(text, extra=options, status=1, open_peer=False)
            self.assertIn(code, out)
            self.assertIn("核对失败", out)
            self.assertIn("输入", out)

    def test_live_reference_for_both_syntaxes_is_checked_before_filtering_without_more_commands(self):
        peer = Peer(initial=PROMPT)
        out = self.cli("sh ip int br | inc down", "dis ip int br | inc absent", peer=peer, extra=self.expected_file())
        doc = json.loads(out)
        self.assertEqual(peer.sent, [VERSION, BRIEF, BRIEF])
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["verification"], {"ok": True, "interfaces": 2, "checks": 2,
                                                "vrp_software_version_checked": True})
        self.assertEqual(len(doc["results"][0]["interfaces"]), 1)
        self.assertEqual(doc["results"][1]["interfaces"], [])
        self.assertNotIn("NULL0", out)

    def test_live_reference_does_not_claim_unrequested_software_evidence(self):
        peer = Peer(initial=PROMPT)
        extra = ("--json", "--expect-file", str(SAMPLE / "huawei-expect.json"))
        doc = json.loads(self.cli("sh ip int br", peer=peer, extra=extra))
        self.assertFalse(doc["verification"]["vrp_software_version_checked"])
        self.assertEqual(doc["device"]["vrp_software_version"], "5.130")
        self.assertEqual(peer.sent, [VERSION, BRIEF])

    def test_live_reference_enforces_utf8_and_the_raw_byte_limit_before_opening_console(self):
        for data in (b"\xff\xfe", b" " * (2 * 1024 * 1024 + 1)):
            extra = self.expected_file()
            Path(extra[-1]).write_bytes(data)
            doc = json.loads(self.cli("sh ip int br", status=1, open_peer=False, extra=extra))
            self.assertEqual(doc["error"], {"stage": "input", "code": "E1005", "command_index": None})

    def test_live_reference_for_unrelated_software_or_chassis_stops_after_the_probe(self):
        for field, value in (("vrp_software_version", "5.13"), ("model", "PRIVATE-3"),
                             ("os_version", "VRP V200R000C00")):
            with self.subTest(field=field):
                peer = Peer(initial=PROMPT)
                out = self.cli("sh ip int br", peer=peer, status=1, extra=self.expected_file(**{field: value}))
                doc = json.loads(out)
                self.assertEqual(doc["error"], {"code": "E6001", "stage": "query", "command_index": 1})
                self.assertEqual(peer.sent, [VERSION])
                self.assertIsNone(doc["device"])
                self.assertEqual(doc["results"], [])
                self.assertEqual(doc["verification"]["device_fields"], [field])
                self.assertNotIn(value, out)
                self.assertNotIn("S5700", out)

    def test_live_reference_finds_change_in_filtered_out_interface_and_hides_every_value(self):
        peer = Peer(initial=PROMPT, brief=reply("brief").replace(b"up(s)", b"up"))
        out = self.cli("sh ver", "sh ip int br | inc Vlanif10", "sh ver", peer=peer,
                       status=1, extra=self.expected_file())
        doc = json.loads(out)
        self.assertEqual(peer.sent, [VERSION, BRIEF])
        self.assertEqual(doc["error"], {"code": "E6001", "stage": "query", "command_index": 2})
        self.assertEqual(doc["verification"]["changed"], 1)
        self.assertEqual(doc["verification"]["differences"][0]["fields"], ["protocol"])
        self.assertNotIn("S5700", out)
        self.assertNotIn("Vlanif", out)
        self.assertNotIn("NULL0", out)
        self.assertFalse(doc["results"])

    def test_live_reference_requires_full_inventory_and_will_not_ignore_extra_promises(self):
        for args, commands in (({}, ["sh ver"]), ({"config": []}, ["dis ip int br"]),
                               ({"interfaces": []}, ["sh ip int br"]),
                               ({"version_page_lines": [1, 2]}, ["sh ip int br"])):
            with self.subTest(extra=args, commands=commands):
                doc = json.loads(self.cli(*commands, status=1, open_peer=False, extra=self.expected_file(**args)))
                self.assertEqual(doc["error"]["stage"], "input")
                self.assertEqual(doc["error"]["code"], "E1003")
                self.assertEqual(doc["results"], [])

    def test_live_reference_never_opens_a_network_share_or_follows_an_indirect_file(self):
        for value in ("//share.invalid/PRIVATE.json", r"\\share.invalid\PRIVATE.json"):
            with patch("pathlib.Path.is_symlink", side_effect=AssertionError("network path accessed")):
                doc = json.loads(self.cli("sh ip int br", extra=("--json", "--expect-file", value),
                                          status=1, open_peer=False))
            self.assertEqual(doc["error"]["code"], "E1005")
            self.assertEqual(doc["error"]["stage"], "input")
        extra = self.expected_file()
        with patch("pathlib.Path.is_symlink", return_value=True):
            doc = json.loads(self.cli("sh ip int br", extra=extra, status=1, open_peer=False))
        self.assertEqual(doc["error"]["code"], "E1005")
        self.assertEqual(doc["error"]["stage"], "input")

    def test_cisco_commands_are_translated_on_the_wire_and_return_live_values(self):
        peer = Peer(fragment=True)
        output = self.cli("SHOW version", "show ip interface brief", peer=peer)
        self.assertEqual(peer.sent, [b"\r\n", VERSION, BRIEF])
        for item in ("show version", "display version", "S5700-28C-HI", "VRP V200R009C01SPC012", "5.130",
                     "show ip interface brief", "display ip interface brief", "IP-Address", "Status",
                     "192.0.2.10", "NULL0", "up(s)", "*down"):
            self.assertIn(item, output)
        for item in ("192.0.2.10/24", "Offline", "SIM ·", "未连接设备", "IOS"):
            self.assertNotIn(item, output)

    def test_direct_native_input_still_checks_the_device_before_reading_the_table(self):
        peer = Peer(initial=PROMPT)
        output = self.cli("display ip interface brief", peer=peer, extra=("--lang", "en"))
        self.assertEqual(peer.sent, [VERSION, BRIEF])
        self.assertIn("IP Address/Mask", output)
        self.assertIn("192.0.2.10/24", output)
        self.assertIn("read-only", output)
        self.assertNotIn("S5700-28C-HI", output)

    def test_each_command_gets_a_fresh_reply_including_repeats_and_mixed_syntax(self):
        peer = Peer(initial=PROMPT)
        output = self.cli(peer=peer, stdin="show version\nshow version\nshow ip interface brief\n"
                          "display ip interface brief\n:exit\n", tty=True)
        self.assertEqual(peer.sent, [VERSION, VERSION, BRIEF, BRIEF])
        self.assertEqual(output.count("S5700-28C-HI"), 2)
        self.assertEqual(output.count("NULL0"), 2)
        self.assertEqual(output.count("192.0.2.10/24"), 1)

    def test_cisco_short_forms_send_full_commands_and_render_the_cisco_table(self):
        peer = Peer(fragment=True)
        out = self.cli(" Sh\tVER ", "sh ip int br", extra=("--syntax", "cisco"), peer=peer)
        self.assertEqual(peer.sent, [b"\r\n", VERSION, BRIEF])
        self.assertIn("show version  →  display version", out)
        self.assertIn("show ip interface brief  →  display ip interface brief", out)
        self.assertIn("IP-Address", out)
        self.assertNotIn("192.0.2.10/24", out)

    def test_huawei_short_forms_preserve_the_mask_and_probe_before_a_first_brief(self):
        peer = Peer(initial=PROMPT)
        out = self.cli(peer=peer, stdin="Dis IP int B\ndisp ver\nquit\n", extra=("--syntax", "huawei"))
        self.assertEqual(peer.sent, [VERSION, BRIEF, VERSION])
        self.assertIn("192.0.2.10/24", out)
        self.assertNotIn("→", out)

    def test_auto_syntax_supports_mixed_abbreviations_without_changing_vendor(self):
        peer = Peer(initial=PROMPT)
        out = self.cli(peer=peer, tty=True, stdin="sh ve\ndis ip int bri\nsho ip interf b\nexit\n")
        self.assertEqual(peer.sent, [VERSION, BRIEF, BRIEF])
        self.assertEqual(out.count("192.0.2.10/24"), 1)
        self.assertEqual(out.count("NULL0"), 2)

    def test_console_hints_stay_in_the_selected_grammar(self):
        from juicenetcli.parser import console_offers

        cases = [
            ("", None, [":changes", ":exit", ":stats", "display", "show"]),
            ("", "cisco", [":changes", ":exit", ":stats", "show"]),
            (" ", "huawei", [":changes", ":exit", ":stats", "display"]),
            (":ch", None, [":changes"]), (":changes c", None, [":changes clear"]),
            ("   :e", None, [":exit"]), ("S", None, ["show"]),
            ("sh ", "cisco", ["ip", "version"]), ("Dis\tI", "huawei", ["ip"]),
            ("show  ip i", None, ["interface"]), ("sh ip INT ", None, ["brief"]),
            ("dis ip int b ", None, ["<cr>", "|"]), ("sh ver ", "cisco", ["<cr>"]),
            ("sh ip int br|", None, ["exclude", "include"]),
            ("dis ip int b | e", None, ["exclude"]), ("dis ip int b|inc ", None, ["<text>"]),
            ("dis ip int b|inc up(s)", "huawei", ["<cr>"]),
            ("sh ver | ", None, []), ("sh ip int br | in ", None, []),
            ("sh ip int br|inc x|", None, []), ("sh ip int br|inc $", None, []),
            ("sh ", "huawei", []), ("dis ", "cisco", []), ("s ", None, []),
            ("d ", None, []), ("sh i ", None, []), ("sh ip i ", None, []),
            ("sh ver  x", None, []), ("sh in", None, []), ("sh ip int br x", None, []),
            ("dis ip route", None, []), ("sh \x1b", None, []), (" " * 1025, None, []),
        ]
        for prefix, syntax, expected in cases:
            with self.subTest(prefix=prefix[:60], syntax=syntax):
                self.assertEqual(console_offers(prefix, syntax), expected)

    def test_terminal_question_suffix_is_help_and_never_connects(self):
        out = self.cli(stdin="sh ?\nsh ip int ?\nsh ve ?\nsh ip int b|?\n:exit\n", tty=True, open_peer=False)
        for hint in ("ip  version", "brief", "<cr>", "exclude  include"):
            self.assertIn(hint, out)
        self.assertNotIn("E1003", out)
        out = self.cli(stdin="dis ?\nquit\n", tty=True, extra=("--syntax", "cisco"), open_peer=False)
        self.assertNotIn("ip  version", out)
        for line in ("sh ver?", "sh ip int br ?", "dis ip int b|inc ?"):
            self.assertIn("E1003", self.cli(line, status=1, open_peer=False))
            self.assertIn("E1003", self.cli(stdin=line + "\n", status=1, open_peer=False))

    def test_windows_console_tab_arrow_history_and_no_sensitive_filter_recall(self):
        import sys
        from types import SimpleNamespace

        peer = Peer(initial=PROMPT)
        keys = ("s\tv\t\r"                 # show version
                "sh ip i\tb\t\r"           # show ip interface brief
                "dis ip int br|i\tNEVERKEEP\r"
                "bad-typing\r"             # not recorded
                "\xe0H\r"                  # last unfiltered IP summary
                "dis ver\xe0H\xe0P\r"      # restore the draft
                ":e\t\r")
        console = SimpleNamespace(getwch=iter(keys).__next__)
        with patch.dict(sys.modules, {"msvcrt": console}), patch("juicenetcli.ensp_live._edit_enabled", return_value=True):
            out = self.cli(tty=True, peer=peer)
        self.assertEqual(peer.sent, [VERSION, BRIEF, BRIEF, BRIEF, VERSION])
        self.assertEqual(out.count("E1003"), 1)
        self.assertIn("0/", out)
        self.assertNotIn("NEVERKEEP", out.split("E1003")[-1])

    def test_windows_console_help_cancel_and_exit_never_send_an_unconfirmed_line(self):
        import sys
        from types import SimpleNamespace

        for keys in ("s\tv\t?\r:exit\r", "sh ver\x04", "sh ver\x1a", "sh \x01ver\r:exit\r",
                     "dis ip int b|inc x?\rquit\r", "sh ver" + " " * 1020 + "\r:exit\r"):
            with self.subTest(keys=keys[:25]), patch.dict(sys.modules, {"msvcrt": SimpleNamespace(
                    getwch=iter(keys).__next__)}), patch("juicenetcli.ensp_live._edit_enabled", return_value=True):
                self.cli(tty=True, open_peer=False)

    def test_redirected_streams_never_activate_windows_key_reader(self):
        with patch("juicenetcli.ensp_live.windows_line", side_effect=AssertionError("no key reads")):
            self.cli(stdin="sh\tver\nquit\n")
            self.cli(tty=True, stdin="sh ver\nexit\n")
            self.cli("sh ver")

    def test_alias_duplicates_fail_full_table_checks_before_selection(self):
        for first, second in (("Vlanif10", "Vlan10"), ("GE0/0/1", "GigabitEthernet0/0/1"),
                              ("Gi0/0/1.3", "GE0/0/1.3"), ("Lo2", "Loopback2")):
            payload = reply("brief").replace(b"Vlanif10", second.encode()).replace(b"NULL0", first.encode())
            for opts in ((), ("--json",), ("--verify-only", *self.expected_file()[1:])):
                with self.subTest(names=(first, second), flag=opts[:1]):
                    peer = Peer(initial=PROMPT, brief=payload)
                    out = self.cli("sh ip int br | inc MISSING", status=1, peer=peer, extra=opts)
                    self.assertEqual(peer.sent, [VERSION, BRIEF])
                    self.assertIn("E4002", out)
                    for token in (first, second, "0/2", "192.0.2.10"):
                        self.assertNotIn(token, out)

    def test_alias_collisions_in_a_reference_fail_before_contact(self):
        rows = json.loads((SAMPLE / "huawei-expect.json").read_bytes())["interfaces"]
        for a, b in (("Gi0/1", "ge0/1"), ("Gig0/1", "GigabitEthernet0/1"),
                     ("Vlanif33", "Vlan33"), ("Loopback7", "Lo7")):
            items = [dict(rows[0], name=a), dict(rows[1], name=b)]
            options = self.expected_file(interfaces=items)
            for mode in ("--json", "--verify-only"):
                with self.subTest(mode=mode, names=(a, b)):
                    out = self.cli("dis ip int br", status=1, open_peer=False, extra=(mode, *options[1:]))
                    self.assertIn("E1003", out)
                    self.assertNotIn(a, out)
                    self.assertNotIn(b, out)

    def test_alias_checks_do_not_renumber_or_relax_exact_reference_matching(self):
        for first, second in (("GE0/1", "Gi0/0/1"), ("GE0/1", "Gi0/1.2"), ("GE0/1", "Gig0/10"),
                              ("GE0/1", "10GE0/1"), ("GE0/1", "GE0/01"), ("Vlanif1", "Lo1")):
            with self.subTest(names=(first, second)):
                payload = reply("brief").replace(b"NULL0", first.encode()).replace(b"Vlanif10", second.encode())
                data = self.cli("dis ip int br", extra=("--json",), peer=Peer(initial=PROMPT, brief=payload))
                rows = json.loads(data)["results"][0]["interfaces"]
                self.assertEqual([r["name"] for r in rows], [first, second])
        changed = reply("brief").replace(b"Vlanif10", b"Vlan10")
        out = self.cli("sh ip int br", status=1, peer=Peer(initial=PROMPT, brief=changed), extra=self.expected_file())
        self.assertIn("E6001", out)

    def test_change_report_is_local_and_compares_unfiltered_rows_in_both_syntaxes(self):
        peer = Peer(initial=PROMPT)
        first = reply("brief")
        second = first.replace(b"192.0.2.10/24", b"192.0.2.11/24").replace(b"Vlanif10", b"VLANIF10")
        replies = iter([first, second, second])
        send = peer.sendall

        def answer(data):
            if data == BRIEF:
                peer.responses[BRIEF] = next(replies)
            send(data)

        peer.sendall = answer
        out = self.cli(peer=peer, tty=True, stdin=(
            ":changes\nsh ip int br | inc NEVER\n:changes\ndis ver\n"
            "dis ip int br | inc NEVER\n:changes\n:changes\n"
            "sh ip int br | inc NEVER\n:changes\n:changes clear\n:changes\n:exit\n"))
        self.assertEqual(peer.sent, [VERSION, BRIEF, VERSION, BRIEF, BRIEF])
        self.assertEqual(out.count("还需查询 2 次"), 2)
        self.assertIn("还需查询 1 次", out)
        self.assertEqual(out.count("IP 地址变化"), 2)
        self.assertEqual(out.count("新增 0 · 消失 0 · 变化 1"), 2)
        self.assertIn("新增 0 · 消失 0 · 变化 0", out)
        self.assertIn("已清除", out)
        self.assertNotIn("192.0.2.", out)

    def test_change_commands_alone_never_connect_or_enter_batch_syntax(self):
        for syntax, yes, no in (("cisco", "sh ip int br", "dis ip int br"),
                                ("huawei", "dis ip int br", "sh ip int br")):
            tip = self.cli(tty=True, stdin=":changes\n:exit\n", extra=("--syntax", syntax), open_peer=False)
            self.assertIn(yes, tip)
            self.assertNotIn(no, tip)
        out = self.cli(tty=True, stdin=":changes\n:changes clear\n:exit\n", extra=("--lang", "en"), open_peer=False)
        self.assertIn("summary twice", out)
        self.assertIn("observations cleared", out)
        for line in (":changes", ":changes clear"):
            self.assertIn("E1003", self.cli("sh ver", line, open_peer=False, status=1))
            self.assertIn("E1003", self.cli(stdin=line + "\n", open_peer=False, status=1))

    def test_short_form_help_obeys_the_selected_syntax_without_a_connection(self):
        for vendor, yes, no in (("cisco", "sh ip int br", "dis ip int br"),
                                ("huawei", "dis ip int br", "sh ip int br")):
            out = self.cli(tty=True, stdin="?\n:exit\n", extra=("--syntax", vendor), open_peer=False)
            self.assertIn(yes, out)
            self.assertNotIn(no, out)

    def test_short_forms_cannot_cross_an_explicit_input_syntax(self):
        for syntax, bad in (("cisco", "dis ver"), ("huawei", "sh ip int br")):
            out = self.cli(bad, extra=("--syntax", syntax), status=1, open_peer=False)
            self.assertIn("E1003", out)

    def test_short_script_rejects_ambiguous_input_without_sending_or_resuming(self):
        peer = Peer(initial=PROMPT)
        out = self.cli(stdin="sh ver\nsh v\nsh ip int br\n", peer=peer, status=1, extra=("--lang", "en"))
        self.assertEqual(peer.sent, [VERSION])
        self.assertIn("Script line 2", out)
        self.assertIn("E1003", out)

    def test_all_supported_prefixes_are_live_only_and_keep_the_same_intent(self):
        for syntax, verb, size in (("cisco", "show", 2), ("huawei", "display", 3)):
            for key, tail, minimum in (("version", "version", (2,)), ("brief", "ip interface brief", (2, 3, 1))):
                full = f"{verb} {tail}"
                forms = [[word[:n] for n in range(low, len(word) + 1)]
                         for word, low in zip(full.split(), (size, *minimum), strict=True)]
                for parts in product(*forms):
                    command = " ".join(parts)
                    self.assertEqual(parse_console_query(command, allow_short=True), (syntax, key), command)
                    expected = (syntax, key) if command == full else None
                    self.assertEqual(parse_console_query(command), expected, command)

    def test_whole_argument_list_is_checked_before_opening_any_socket(self):
        for bad in ("sh v", "dis v", "s ver", "di ver", "sh i int br", "sh ip in br", "dis ip int",
                    "sh ver extra", "sh ip int br | i up", "dis ver;dis vlan", "sh ver\rdis ver", "sh ip int b\u200b",
                    "sh vlan", "sh run", "dis cur", "display vlan", "display current-configuration", "show running-config", "enable",
                    "system-view", "configure terminal", "undo shutdown", "show version | private-value",
                    "show version\nsystem-view", "password private-value", "show ip route", "show version\x00",
                    "show\u00a0version", "", " " * 1025 + "show version"):
            with self.subTest(command=bad):
                output = self.cli("show version", bad, status=1, open_peer=False)
                self.assertIn("E1003", output)
        self.assertIn("E1003", self.cli("display version", extra=("--syntax", "cisco"), status=1, open_peer=False))

    def test_local_include_selects_cisco_rows_after_formatting_without_extra_wire_text(self):
        peer = Peer(initial=PROMPT, fragment=True)
        out = self.cli("sh ip int br | include *down", peer=peer, extra=("--lang", "en"))
        self.assertEqual(peer.sent, [VERSION, BRIEF])
        self.assertIn("include · 1/2", out)
        self.assertIn("IP-Address", out)
        self.assertIn("Vlanif10", out)
        self.assertNotIn("192.0.2.10/24", out)
        self.assertNotIn("NULL0", out)

    def test_json_reports_real_columns_and_version_in_requested_order(self):
        peer = Peer(initial=PROMPT, fragment=True)
        out = self.cli("sh ver", "sh ip int br | include Vlan", "dis ip int br | exc unassigned",
                       peer=peer, extra=("--json",))
        self.assertEqual(peer.sent, [VERSION, BRIEF, BRIEF])
        self.assertEqual(len(out.splitlines()), 1)
        doc = json.loads(out)
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["transport"], "ensp")
        self.assertEqual(doc["device"], {"vendor": "huawei", "model": "S5700-28C-HI",
                                         "os_version": "VRP V200R009C01SPC012", "vrp_software_version": "5.130"})
        version, cisco, vrp = doc["results"]
        self.assertEqual(version["query"], "version")
        self.assertEqual([cisco["syntax"], vrp["syntax"]], ["cisco", "huawei"])
        self.assertEqual(cisco["interfaces"], vrp["interfaces"])
        self.assertEqual(cisco["total"], 2)
        self.assertEqual(cisco["interfaces"], [
            {"name": "Vlanif10", "address": "192.0.2.10", "prefix_length": 24,
             "physical": "*down", "protocol": "down", "vpn": None}])
        self.assertNotIn("NULL0", out)
        self.assertNotIn("Edge7", out)
        self.assertNotIn("127.0.0.1", out)

    def test_json_only_brief_uses_hidden_identity_probe_without_extra_result(self):
        peer = Peer(initial=PROMPT)
        out = self.cli("sh ip int br", peer=peer, extra=("--json", "--lang", "en"))
        self.assertEqual(peer.sent, [VERSION, BRIEF])
        self.assertEqual(len(json.loads(out)["results"]), 1)
        self.assertEqual(json.loads(out)["results"][0]["interfaces"][0]["protocol"], "up(s)")

    def test_json_error_before_and_after_starting_a_query_never_prints_partial_data(self):
        invalid = json.loads(self.cli("sh ver", "private-value", status=1, open_peer=False, extra=("--json",)))
        self.assertEqual(invalid["error"], {"stage": "input", "code": "E1003", "command_index": 2})
        peer = Peer(initial=PROMPT, brief=reply("brief").replace(b"192.0.2.10/24", b"invalid"))
        broken = json.loads(self.cli("sh ver", "sh ip int br", "sh ver", peer=peer,
                                     status=1, extra=("--json",)))
        self.assertEqual(peer.sent, [VERSION, BRIEF])
        self.assertEqual(broken["error"], {"stage": "query", "code": "E4002", "command_index": 2})
        for failure in (invalid, broken):
            self.assertFalse(failure["ok"])
            self.assertIsNone(failure["device"])
            self.assertEqual(failure["results"], [])
            self.assertNotIn("S5700", json.dumps(failure))

    def test_json_owner_check_error_hides_node_and_does_not_read_socket(self):
        out = self.cli("sh ip int br", owners=(None,), open_peer=False, status=1, extra=("--json",))
        self.assertEqual(json.loads(out)["error"], {"stage": "connect", "code": "E2006", "command_index": None})
        self.assertNotIn("Edge7", out)

    def test_local_exclude_in_vrp_and_empty_selection_keep_the_header(self):
        peer = Peer(initial=PROMPT)
        out = self.cli(peer=peer, stdin="dis ip int br|EXC unassigned\nsh ip int br | inc /24\n:exit\n")
        self.assertEqual(peer.sent, [VERSION, BRIEF, BRIEF])
        self.assertIn("exclude · 1/2", out)
        self.assertIn("IP Address/Mask", out)
        self.assertIn("192.0.2.10/24", out)
        self.assertIn("include · 0/2", out)
        self.assertIn("IP-Address", out)
        self.assertEqual(out.count("Vlanif10"), 1)
        self.assertNotIn("NULL0", out)

    def test_filter_cannot_hide_a_broken_row_or_drop_a_bad_footer(self):
        peer = Peer(initial=PROMPT, brief=reply("brief").replace(b"192.0.2.10/24", b"wrong"))
        out = self.cli("sh ip int br | inc NULL0", peer=peer, status=1)
        self.assertEqual(peer.sent, [VERSION, BRIEF])
        self.assertIn("E4002", out)
        self.assertNotIn("NULL0", out)

    def test_invalid_filter_is_rejected_before_connect_and_never_disclosed(self):
        for bad in ("sh ver | inc VRP", "show ip int br | begin Ethernet", "dis ip int br | include",
                    "dis ip int br | inc x | exc y", "sh ip int br | exc x; show version",
                    "sh ip int br | inc private-value\nexit", "sh ip int br | inc x" + " " * 1024,
                    "sh ip int br | inc \u200bx", "sh ip int br | include password private-value"):
            with self.subTest(bad=bad):
                out = self.cli("sh ver", bad, open_peer=False, status=1)
                self.assertIn("E1003", out)
        out = self.cli(tty=True, stdin="?\nquit\n", open_peer=False)
        self.assertIn("include", out)
        self.assertIn("exclude", out)

    def test_no_connection_without_an_unambiguous_local_console_declaration(self):
        for body, node in (
            (PROJECT, "Other"), (PROJECT, "PC"), (PROJECT, ""), ("<topo/>", "Edge7"),
            (PROJECT.replace('name="PC"', 'name="Edge7"'), "Edge7"),
            (PROJECT.replace('model="PC"', 'model="Cloud"'), "Edge7"),
            (PROJECT.replace('com_port="0"', f'com_port="{PORT}"'), "Edge7"),
            (PROJECT.replace("S5700", "unsupported"), "Edge7"),
            (PROJECT.replace(str(PORT), "0"), "Edge7"), (PROJECT.replace(str(PORT), "65536"), "Edge7"),
            (PROJECT.replace(str(PORT), "22"), "Edge7"), (PROJECT.replace(str(PORT), "1.0"), "Edge7"),
            ("<!DOCTYPE topo>" + PROJECT, "Edge7"),
        ):
            with self.subTest(body=body, node=node):
                self.project.write_text(body, encoding="utf8")
                self.assertIn("E1003", self.cli("show version", node=node, status=1, open_peer=False))

    def test_listener_and_established_peer_must_belong_to_the_same_ensp_client(self):
        for owners in ((None,), (41, None), (41, 42), (OSError("private-value"),)):
            with self.subTest(owners=owners):
                peer = Peer()
                output = self.cli("show version", peer=peer, owners=owners, status=1, open_peer=len(owners) == 2)
                self.assertIn("E2006", output)
                self.assertNotIn("SSH", output)
                self.assertEqual(peer.sent, [])

    def test_login_confirmation_configuration_or_busy_console_never_gets_a_command(self):
        for initial in (b"Password: ", b"Login: ", b"Username:", b"[EXAMPLE-SW]", b"Continue? [Y/N]",
                        b"private-value\r\n" + PROMPT, PROMPT + b"part", b"\xff\xfa\x18"):
            with self.subTest(initial=initial):
                peer = Peer(initial=initial)
                output = self.cli("show version", peer=peer, status=1)
                self.assertIn("E", output)
                self.assertEqual(peer.sent, [])
                self.assertNotIn("S5700", output)

    def test_mismatched_or_partial_version_never_allows_a_second_command(self):
        version = reply("version")
        for body in (version.replace(b"S5700", b"S3700"), version.replace(b"VRP (R)", b"VRX (R)"),
                     version.replace(b"display version", b"display vlan"), version.replace(PROMPT, b"<OTHER>"),
                     version.removesuffix(PROMPT), version.replace(PROMPT, b"---- More ----"),
                     version.replace(PROMPT, b"Password:"), b"", b"private-value\r\n" + PROMPT,
                     version + b"\r\nprivate-value\r\n" + PROMPT, version.replace(b"VRP", b"\x08VRP")):
            with self.subTest(size=len(body)):
                peer = Peer(initial=PROMPT, version=body)
                output = self.cli("show version", "show ip interface brief", peer=peer, status=1)
                self.assertEqual(peer.sent, [VERSION])
                self.assertNotIn("V200R", output)
                self.assertNotIn("NULL0", output)

    def test_invalid_interface_output_never_falls_back_to_raw_or_partial_rows(self):
        brief = reply("brief")
        for body in (brief.replace(b"up(s)", b"down "), brief.replace(b"NULL0", b"Vlanif10"),
                     brief.replace(b"IP Address/Mask", b"IP Address"), brief.replace(PROMPT, b"[OTHER]"),
                     brief.replace(PROMPT, b"---- More ----"), brief + b"private-value"):
            with self.subTest(size=len(body)):
                peer = Peer(initial=PROMPT, brief=body)
                output = self.cli("show ip interface brief", peer=peer, status=1)
                self.assertEqual(peer.sent, [VERSION, BRIEF])
                self.assertNotIn("NULL0", output)
                self.assertNotIn("192.0.2.", output)

    def test_pipe_errors_have_source_lines_and_never_forward_text_or_implicitly_reconnect(self):
        peer = Peer()
        out = self.cli(stdin="show version\nprivate-value\nshow ip interface brief\n", status=1, peer=peer)
        self.assertIn("E1003", out)
        self.assertIn("2", out)
        self.assertEqual(peer.sent, [b"\r\n", VERSION])
        self.assertIn("E1003", self.cli(stdin="", open_peer=False, status=1))
        self.assertIn("E1003", self.cli(stdin="system-view\n", open_peer=False, status=1))

    def test_console_option_negotiation_is_declined_and_never_interpreted_as_user_input(self):
        peer = Peer()
        peer.pending.extend((b"\xff", b"\xfb", b"\x01", b"\xff\xfd", b"\x03", PROMPT))
        self.cli("show version", peer=peer)
        self.assertEqual(peer.sent, [b"\xff\xfe\x01", b"\xff\xfc\x03", VERSION])

    def test_console_response_size_is_bounded(self):
        peer = Peer(initial=PROMPT, version=VERSION + b"x" * (2 * 1024 * 1024) + b"\r\n" + PROMPT)
        self.assertIn("E4002", self.cli("show version", peer=peer, status=1))
        self.assertEqual(peer.sent, [VERSION])

    def test_regular_file_exit_and_tty_cancellation_are_checked_without_forwarding_tails(self):
        peer = Peer(initial=PROMPT)
        with patch("juicenetcli.main._regular_file", return_value=True):
            out = self.cli(stdin="show version\n:exit\nprivate-value\n", peer=peer, status=1, extra=("--lang", "en"))
        self.assertIn("Script line 3", out)
        self.assertIn("E1002", out)
        self.assertEqual(peer.sent, [VERSION])
        self.cli(stdin="?\n:exit\n", tty=True, open_peer=False)
        peer = Peer(initial=PROMPT)
        out = self.cli(stdin="system-view\nshow version\nexit\n", peer=peer, tty=True)
        self.assertEqual(peer.sent, [VERSION])
        self.assertIn("E1003", out)

    def test_changed_running_version_and_unsolicited_command_echo_end_the_session(self):
        peer = Peer(initial=PROMPT)
        original = peer.sendall

        def change_after_first(data):
            original(data)
            peer.responses[VERSION] = reply("version").replace(b"5.130", b"5.131")

        peer.sendall = change_after_first
        output = self.cli("show version", "display version", "show ip interface brief", peer=peer, status=1)
        self.assertIn("E2005", output)
        self.assertNotIn("5.131", output)
        self.assertEqual(peer.sent, [VERSION, VERSION])
        peer = Peer(initial=PROMPT)
        peer.pending.extend((b"",))
        self.cli("show version", peer=peer, status=1)
        self.assertEqual(peer.sent, [])

    def test_wrong_endpoint_initial_negotiation_or_timeout_is_never_retried(self):
        peer = Peer()
        with patch.object(peer, "getpeername", return_value=("192.0.2.1", PORT)):
            self.assertIn("E2006", self.cli("show version", peer=peer, status=1, expected_peers=1))
            self.assertEqual(peer.sent, [])
        peer = Peer(initial=b"\xff\xfd")
        self.assertIn("E4002", self.cli("show version", peer=peer, status=1))
        self.assertEqual(peer.sent, [])
        peer = Peer(initial=b"Username: ")
        self.assertIn("E2007", self.cli("show version", peer=peer, status=1))
        self.assertEqual(peer.sent, [])
        peer = Peer()
        peer.sendall = peer.sent.append
        self.assertIn("E2006", self.cli("show version", peer=peer, status=1))
        self.assertEqual(peer.sent, [b"\r\n"])

    def test_live_transport_is_closed_to_any_other_driver_command(self):
        from juicenetcli.ensp_live import _read

        peer = Peer()
        with self.assertRaisesRegex(Error, "E7002"):
            _read(peer, PROMPT, "config")
        with (patch("juicenetcli.drivers.Driver.query", return_value="system-view"),
              self.assertRaisesRegex(Error, "E7002")):
            _read(peer, PROMPT, "version")
        self.assertEqual(peer.sent, [])


class LocalConsoleOwnershipTests(unittest.TestCase):
    @staticmethod
    def record(state, local="127.0.0.1", peer="127.0.0.1", port=PORT, remote=51601, pid=41):
        return struct.pack("<I4s4s4s4sI", state, socket.inet_aton(local), port.to_bytes(2, "big"),
                           socket.inet_aton(peer), remote.to_bytes(2, "big"), pid)

    @staticmethod
    def table(*records):
        return struct.pack("<I", len(records)) + b"".join(records)

    def test_only_accept_the_matching_listener_and_the_server_side_of_that_connection(self):
        table = self.table(self.record(2, "0.0.0.0"), self.record(5), self.record(5, remote=51602, pid=53),
                           self.record(5, local="192.0.2.1", pid=53), self.record(5, peer="192.0.2.2", pid=53),
                           self.record(2, port=PORT + 1, pid=53))
        self.assertEqual(ensp_windows._owner(table, PORT, None), 41)
        self.assertEqual(ensp_windows._owner(table, PORT, 51601), 41)
        self.assertEqual(ensp_windows._owner(table, PORT, 51602), 53)
        self.assertIsNone(ensp_windows._owner(table, PORT, 51603))
        for invalid in (self.table(self.record(2), self.record(2)), b"", table[:-1], self.table(self.record(5))):
            self.assertIsNone(ensp_windows._owner(invalid, PORT, None))

    def test_unsupported_platform_or_non_ensp_image_prevents_opening_a_channel(self):
        with patch.object(ensp_windows.sys, "platform", "linux"), patch.object(ensp_windows, "_tcp_table") as table:
            self.assertIsNone(ensp_windows.client_pid(PORT))
            table.assert_not_called()
        with (patch.object(ensp_windows.sys, "platform", "win32"),
              patch.object(ensp_windows, "_tcp_table", return_value=self.table(self.record(2))),
              patch.object(ensp_windows, "_client_image", return_value=False) as verify):
            self.assertIsNone(ensp_windows.client_pid(PORT))
            verify.assert_called_once_with(41)
