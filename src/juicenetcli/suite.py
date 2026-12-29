"""Validate a fixed set of ten local inputs without a transport or an audit database."""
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


def inspect_suite(directory: Path) -> dict:
    inputs = _Inputs()
    cases = []
    for vendor in VENDORS:
        for layout in ("brief", "paged"):
            try:
                report = replay.inspect_captures(
                    vendor, directory / f"{vendor}-version.txt", directory / f"{vendor}-{layout}.txt",
                    directory / f"{vendor}-config.txt", directory / f"{vendor}-expect.json",
                    paged_brief=layout == "paged", reader=inputs.read,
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


def _describe(item: dict, zh: bool) -> str:
    vendor, layout = item["case"].split("-")
    name = "Cisco IOS" if vendor == "cisco" else "Huawei VRP"
    label = ("分页" if layout == "paged" else "普通") if zh else layout
    fields = [name, label]
    if item["ok"]:
        count = item["interfaces"]
        pages = item.get("pages", 1)
        fields.append(f"通过 · {count} 个接口 · {pages} 页" if zh else f"OK · {count} interfaces · {pages} pages")
    else:
        stage = item["stage"]
        stages = {"expect": "独立清单", "version": "版本", "brief": "接口摘要", "config": "配置",
                  "compare": "清单比对", "internal": "程序异常"}
        fields.extend([stages.get(stage, stage) if zh else stage, item["error_code"]])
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
    return " · ".join(fields)


def run_suite(directory: Path, *, lang: str, as_json: bool) -> int:
    result = inspect_suite(directory)
    if as_json:
        print(json.dumps(result, sort_keys=True))
    else:
        zh = lang == "zh"
        title = "离线回放 · 未连接设备" if zh else "Offline replay · No device connection"
        print(f"{title} · {result['passed']}/{result['total']}")
        for item in result["cases"]:
            print(_describe(item, zh))
    return 0 if result["ok"] else 1
