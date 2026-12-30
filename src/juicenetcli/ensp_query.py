"""Answer two read-only intents using a single verified Huawei console capture."""
import json
import re
from pathlib import Path

from . import __version__
from .drivers import Driver
from .errors import Error, clean
from .model import Context, Vendor
from .output import brief, vrp_status_counts
from .parser import QUERIES, parse
from .replay import VerifiedConsole
from .suite import load_ensp, print_ensp_error


def _translate(line: str) -> tuple[Vendor, str] | None:
    """Only complete ASCII commands in the user view. Never forward the input."""
    if not re.fullmatch(r"[\t -~]{1,1024}", line):
        return None
    command = " ".join(line.lower().split())
    syntax: Vendor = "cisco" if command.startswith("show ") else "huawei"
    try:
        intent = parse(line, Context(syntax))
    except Error:
        return None
    if (intent.action != "query" or intent.resource not in ("version", "brief")
            or command != QUERIES[syntax][intent.resource]):
        return None
    return syntax, intent.resource


def _values(data: VerifiedConsole, syntax: Vendor, key: str, zh: bool) -> str | None:
    # Validate the fields before adding localized labels or table line breaks.
    if key == "version":
        if any(not cell.isascii() or not cell.isprintable()
               for cell in (data.model, data.os_version, data.vrp_software_version or "")):
            return None
        lines = [f"Huawei {data.model} · {data.os_version}"]
        if data.vrp_software_version is not None:
            label = "VRP 软件版本" if zh else "VRP software version"
            lines.append(f"{label}  {data.vrp_software_version}")
        text = "\n".join(lines)
    else:
        if any(not cell.isascii() or not cell.isprintable() for row in data.rows
               for cell in (row.name, row.address, row.physical, row.protocol, row.vpn or "")):
            return None
        text = brief(data.rows, syntax)
    return text if clean(text) == text else None


def run_query(directory: Path, command: str, *, paged: bool = False, lang: str = "zh",
              as_json: bool = False, show_values: bool = False) -> int:
    """Keep values out of JSON, failed comparisons and the default summary."""
    zh = lang == "zh"
    query = _translate(command)
    if query is None:
        if as_json:
            print(json.dumps({"schema_version": 1, "version": __version__, "mode": "offline", "ok": False,
                              "stage": "query", "error_code": "E1003"}, sort_keys=True))
        else:
            print("E1003 · 请完整输入以下一条查询命令。" if zh else
                  "E1003 · Enter one complete query from this list.")
            for vendor in ("cisco", "huawei"):
                print("  " + "  /  ".join(QUERIES[vendor][key] for key in ("version", "brief")))
        return 1

    syntax, key = query
    report, data = load_ensp(directory, paged=paged)
    source = QUERIES[syntax][key]
    target = Driver("huawei").query(key)
    report.update(input_syntax=syntax, query=key, command=source, mapped_command=target)
    if data is not None and key == "brief":
        report["status_counts"] = vrp_status_counts(data.rows)
    if as_json:
        print(json.dumps(report, sort_keys=True))
        return 0 if report["ok"] else 1

    title = "华为 eNSP · 离线查询，未连接设备" if zh else "Huawei eNSP · Offline query. No device connection"
    print(f"JuiceNetCLI {__version__} · {title}")
    if data is None:
        return print_ensp_error(report, zh)
    print(f"{source}  →  {target}" if source != target else target)
    values = _values(data, syntax, key, zh) if show_values else None
    if show_values and values is None:
        print("E4002 · 仅显示可安全打印的 ASCII 字段。请先脱敏。" if zh else
              "E4002 · Only printable ASCII fields can be shown. Sanitize the files first.")
        return 1
    if key == "version":
        print("华为 VRP · 型号和系统版本与清单一致。" if zh else
              "Huawei VRP · Model and system version match the reference.")
        if data.vrp_software_version is None:
            print("未单独核对 VRP 软件数字版本。" if zh else "VRP software number not separately checked.")
        elif not show_values:
            print("VRP 软件版本一致。" if zh else "VRP software version matches.")
    else:
        count = len(data.rows)
        pages = report.get("pages", 1)
        print(f"已核对 {count} 个接口 · 摘要 {pages} 页" if zh else
              f"Verified interfaces {count} · Summary pages {pages}")
        for name, counts in report["status_counts"].items():
            print(f"{name.title():<10} UP {counts['up']}   DOWN {counts['down']}")
        if not report.get("status_counts_checked"):
            print("计数来自接口记录，回显未提供统计行。" if zh else
                  "Counts computed from rows. No status totals in the capture.")
        if show_values and syntax == "cisco":
            print("按 Cisco 栏目显示，省略掩码，保留华为状态标记和已有的 VPN 列。" if zh else
                  "Cisco layout omits masks and retains VRP status markers and any VPN column.")
    if values is not None:
        print(values)
    else:
        print("默认隐藏字段值。仅在本机查看脱敏数据时加 --show-values。" if zh else
              "Values hidden. Use --show-values only for sanitized data on a private screen.")
    return 0
