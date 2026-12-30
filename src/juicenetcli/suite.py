"""Check named local captures without a transport or an audit database."""
import json
from pathlib import Path

from . import __version__, replay
from .errors import Error
from .model import Vendor

VENDORS: tuple[Vendor, ...] = ("cisco", "huawei")


class _Inputs:
    """Reuse the first read of each shared input, including failures, for this invocation."""

    def __init__(self):
        self.contents: dict[Path, str | None] = {}

    def read(self, path: Path) -> str:
        if path not in self.contents:
            try:
                self.contents[path] = None if path.is_symlink() else replay._read_text(path)
            except (Error, OSError):
                self.contents[path] = None
        value = self.contents[path]
        if value is None:
            raise Error("E1005")
        return value


def inspect_suite(directory: Path, *, explain: bool = False) -> dict:
    inputs = _Inputs()
    cases = []
    for vendor in VENDORS:
        for layout in ("brief", "paged"):
            try:
                report = replay.inspect_captures(
                    vendor, directory / f"{vendor}-version.txt", directory / f"{vendor}-{layout}.txt",
                    directory / f"{vendor}-config.txt", directory / f"{vendor}-expect.json",
                    paged_brief=layout == "paged", reader=inputs.read, explain=explain,
                )
                comparison = report.get("comparison") or {}
                if report["ok"] and not (comparison.get("ok") and comparison.get("config_matches")):
                    report.update(ok=False, stage="compare", error_code="E6001")
            except Exception:  # noqa: BLE001 - Keep paths, device data and parser details out of the report.
                report = {"ok": False, "stage": "internal", "error_code": "E9000"}
            cases.append({"case": f"{vendor}-{layout}", **report})
    passed = sum(item["ok"] for item in cases)
    return {"schema_version": 1, "version": __version__, "mode": "offline", "ok": passed == 4,
            "passed": passed, "total": len(cases), "cases": cases}


def _reference_location(detail: dict, zh: bool) -> list[str]:
    labels = {
        "invalid_json": ("JSON 格式有误", "invalid JSON"),
        "duplicate_key": ("JSON 键重复", "duplicate JSON key"),
        "invalid_object": ("此处需要 JSON 对象", "expected a JSON object"),
        "missing_field": ("缺少字段", "missing field"),
        "unexpected_field": ("含多余字段", "unexpected field"),
        "invalid_field": ("字段值无效", "invalid field"),
        "duplicate_interface": ("接口名重复", "duplicate interface"),
        "invalid_config_item": ("配置项无效", "invalid configuration item"),
    }
    parts = []
    if line := detail.get("line"):
        column = detail["column"]
        parts.append(f"第 {line} 行，第 {column} 列" if zh else f"line {line}, column {column}")
    if index := detail.get("index"):
        if detail["section"] == "config":
            parts.append(f"配置第 {index} 项" if zh else f"config item {index}")
        elif detail["section"] == "version_page_lines":
            parts.append(f"版本第 {index} 页" if zh else f"version page {index}")
        else:
            parts.append(f"接口第 {index} 项" if zh else f"interface item {index}")
    description = labels[detail["reason"]][0 if zh else 1]
    if field := detail.get("field"):
        description += " " + field
    parts.append(description)
    if first := detail.get("first_index"):
        parts.append(f"首次出现在第 {first} 项" if zh else f"first at item {first}")
    return parts


def _describe(item: dict, zh: bool, *, explain: bool = False) -> str:
    vendor, layout = item["case"].split("-")
    name = "Cisco IOS" if vendor == "cisco" else "Huawei VRP"
    label = ("分页" if layout == "paged" else "普通") if zh else layout
    if item.get("version_page_lines_checked"):
        label += "摘要" if zh else " brief"
    fields = [name, label]
    if item["ok"]:
        count = item["interfaces"]
        pages = item.get("pages", 1)
        if zh:
            fields.append(f"通过 · {count} 个接口 · {pages} 页")
        else:
            ports = "interface" if count == 1 else "interfaces"
            page_label = "page" if pages == 1 else "pages"
            fields.append(f"OK · {count} {ports} · {pages} {page_label}")
        if item.get("version_page_lines_checked"):
            total = item["version_pages"]
            fields.append(f"版本 {total} 页，逐页行数一致" if zh else
                          f"Version output {total} pages, line counts match")
        if item.get("vrp_software_version_checked"):
            fields.append("VRP 软件版本一致" if zh else "VRP software version matches")
    else:
        stage = item["stage"]
        stages = {"expect": "独立清单", "version": "版本", "brief": "接口摘要", "config": "配置",
                  "compare": "清单比对", "internal": "程序异常"}
        fields.extend([stages.get(stage, stage) if zh else stage, item["error_code"]])
        if explain and item.get("reference_error"):
            fields.extend(_reference_location(item["reference_error"], zh))
        if page := item.get("failed_page"):
            fields.append(f"第 {page} 页" if zh else f"page {page}")
        if line := item.get("line") or next(iter(item.get("rejected_lines", [])), None):
            fields.append(f"第 {line} 行" if zh else f"line {line}")
        diff = item.get("comparison") or {}
        for key, title in (("missing", "缺少接口"), ("unexpected", "多出接口"), ("changed", "接口变化")):
            if diff.get(key):
                fields.append(f"{title if zh else key} {diff[key]}")
        if diff.get("device_fields"):
            fields.append("型号或版本不同" if zh else "identity mismatch")
        if pos := diff.get("first_config_difference"):
            fields.append(f"配置投影第 {pos} 行" if zh else f"config projection line {pos}")
        if pos := diff.get("observed_config_line"):
            fields.append(f"配置原文第 {pos} 行" if zh else f"config source line {pos}")
        if explain:
            return "\n".join([" · ".join(fields), *_locations(diff, zh)])
    return " · ".join(fields)


def _locations(comparison: dict, zh: bool) -> list[str]:
    details = []
    labels = {"address": "地址", "physical": "物理状态", "protocol": "协议状态", "vpn": "VPN",
              "missing": "缺少接口", "unexpected": "多出接口"}
    for difference in comparison.get("differences", []):
        parts = []
        if index := difference.get("expected_index"):
            parts.append(f"清单第 {index} 项" if zh else f"reference item {index}")
        if page := difference.get("observed_page"):
            parts.append(f"第 {page} 页" if zh else f"page {page}")
        if line := difference.get("observed_line"):
            parts.append(f"摘要第 {line} 行" if zh else f"brief line {line}")
        parts.append("、".join(f"{labels[field]} ({field})" for field in difference["fields"])
                     if zh else ", ".join(difference["fields"]))
        details.append("  " + " · ".join(parts))
    total = sum(comparison.get(key, 0) for key in ("missing", "changed", "unexpected"))
    if total > len(details):
        details.append(f"  仅列出前 {len(details)} 项，共 {total} 项接口差异。" if zh else
                       f"  Showing the first {len(details)} of {total} interface differences.")
    return details


def run_suite(directory: Path, *, lang: str, as_json: bool, explain: bool = False) -> int:
    result = inspect_suite(directory, explain=explain)
    if as_json:
        print(json.dumps(result, sort_keys=True))
    else:
        zh = lang == "zh"
        title = "离线回放 · 未连接设备" if zh else "Offline replay · No device connection"
        print(f"{title} · {result['passed']}/{result['total']}")
        for item in result["cases"]:
            print(_describe(item, zh, explain=explain))
    return 0 if result["ok"] else 1


def inspect_ensp(directory: Path, *, paged: bool = False) -> dict:
    """Require two complete VRP user-view exchanges and a configuration-free reference."""
    report, _ = load_ensp(directory, paged=paged)
    return report


def load_ensp(directory: Path, *, paged: bool = False) -> tuple[dict, replay.VerifiedConsole | None]:
    """Check once and keep the corresponding observed values out of the public report."""
    case = "huawei-paged" if paged else "huawei-brief"
    header = {"schema_version": 1, "version": __version__, "mode": "offline", "case": case}
    observed: list[replay.VerifiedConsole] = []
    try:
        if str(directory).replace("\\", "/").startswith("//") or directory.is_symlink():
            return {**header, "ok": False, "stage": "expect", "error_code": "E1005"}, None
        result = replay.inspect_captures(
            "huawei", directory / "huawei-version.txt", directory / f"{case}.txt",
            expect=directory / "huawei-expect.json", paged_brief=paged,
            vrp_console=True, explain=True, reader=_Inputs().read, on_verified=observed.append,
        )
        comparison = result.get("comparison") or {}
        if result["ok"] and not (result.get("console_prompts_matched") and comparison.get("ok")
                                 and result.get("interfaces") and result.get("skipped") == 0
                                 and len(observed) == 1 and len(observed[0].rows) == result["interfaces"]
                                 and comparison.get("expected_interfaces") == result["interfaces"]):
            result = {"ok": False, "stage": "internal", "error_code": "E9000"}
    except Exception:  # noqa: BLE001 - Never include file names or device data from an unexpected error.
        result = {"ok": False, "stage": "internal", "error_code": "E9000"}
    return {**header, **result}, observed[0] if result["ok"] else None


def _ensp_hint(report: dict, zh: bool) -> str:
    stage, reason = report["stage"], report.get("reason")
    if report["error_code"] == "E1005":
        files = f"huawei-version.txt  {report['case']}.txt  huawei-expect.json"
        return (f"同一目录需有以下三个文件，每个文件均须可读、采用 UTF-8 且不超过 2 MiB。\n{files}" if zh else
                f"Keep these three readable UTF-8 files together, each at most 2 MiB.\n{files}")
    if stage == "expect":
        if report.get("reference_error"):
            return ("请按独立记录修正清单，再重新核对。清单中应省略 config。" if zh else
                    "Correct the reference using independent records and try again. Omit config.")
        return ("检查独立清单的型号、版本和接口字段，省略 config。" if zh else
                "Check the reference model, version and interfaces. Omit config.")
    if stage == "compare":
        return ("请独立复核设备和接口记录。" if zh else "Recheck the device and interface records independently.")
    if stage == "version" and reason and "vrp_software" in reason:
        return ("请逐字核对唯一一行 VRP (R) software 中的数字版本及清单 vrp_software_version。" if zh else
                "Check vrp_software_version against the exact number on the single VRP (R) software line.")
    if reason == "pagination" and stage == "brief" and report["case"] == "huawei-brief":
        return ("保留完整分页，另存为 huawei-paged.txt 并使用 --paged-brief。" if zh else
                "Keep every page in huawei-paged.txt and use --paged-brief.")
    if reason == "pagination" and stage == "version":
        return ("默认版本文件需要完整的单页回显。若实际分页，请保留独立分页行，按控制台记录填写 version_page_lines。"
                if zh else "Keep standalone page breaks and record version_page_lines from the console.")
    if stage == "version" and reason in (
        "missing_page_break", "empty_page", "duplicate_version_page", "obscured_version_line",
        "version_page_count_mismatch", "version_page_length_mismatch",
    ):
        return ("请按原记录核对版本各页和 version_page_lines。只数非空正文，保留分页行。" if zh else
                "Check version_page_lines against the original screens. Count nonempty body lines only.")
    if reason and "console" in reason:
        return ("核对完整查询命令和首尾提示符，两份文件须来自同一设备。" if zh else
                "Check both complete commands and the opening and closing prompts on the same device.")
    if stage == "version":
        return ("请核对完整的软件版本行和机箱型号行。" if zh else
                "Check the complete software banner and chassis model line.")
    if stage == "brief":
        return ("请核对表头、统计行和各页接口记录，保留异常行。" if zh else
                "Check the header, counters and each page of interfaces. Preserve any malformed lines.")
    return "检查未完成，请保留脱敏样本。" if zh else "Check incomplete. Keep the sanitized files."


def run_ensp(directory: Path, *, paged: bool = False, lang: str = "zh", as_json: bool = False) -> int:
    report = inspect_ensp(directory, paged=paged)
    if as_json:
        print(json.dumps(report, sort_keys=True))
        return 0 if report["ok"] else 1
    zh = lang == "zh"
    title = "华为 eNSP · 只核对本地文件，未连接设备" if zh else "Huawei eNSP · Local files only. No device connection"
    print(f"JuiceNetCLI {__version__} · {title}")
    if report["ok"]:
        print(_describe(report, zh, explain=True))
        print("查询命令和提示符已核对，型号、版本和接口与独立清单一致。" if zh else
              "Commands and prompts checked. Model, version and interfaces match the independent reference.")
        if report.get("status_counts_checked"):
            print("四项状态计数一致。" if zh else "All four status counts match.")
        else:
            print("未提供状态计数。" if zh else "No status counts supplied.")
        return 0
    return print_ensp_error(report, zh)


def print_ensp_error(report: dict, zh: bool) -> int:
    print(("未通过 · " if zh else "Failed · ") + _describe(report, zh, explain=True))
    paths = {"version": "huawei-version.txt", "brief": report["case"] + ".txt", "expect": "huawei-expect.json"}
    if name := paths.get(report["stage"]):
        print(" · ".join(filter(None, (name, report.get("reason")))))
    if report.get("skipped") is not None:
        count, rejected = report["interfaces"], report["skipped"]
        print(f"解析 {count} 个接口，拒绝 {rejected} 行。" if zh else
              f"Interfaces parsed {count} · Lines rejected {rejected}")
    print(_ensp_hint(report, zh))
    return 1
