"""One structured result for a complete, read-only live inventory batch."""
import json
import sys
from collections.abc import Sequence
from ipaddress import IPv4Interface
from pathlib import Path

from . import __version__
from .errors import Error
from .expectations import Expected, compare_interfaces
from .model import Vendor
from .output import Row, brief, ip_statistics, matching_indices
from .parser import QUERIES
from .replay import read_live_reference


def _interface(row: Row) -> dict:
    address = prefix = None
    if row.address.casefold() != "unassigned":
        observed = IPv4Interface(row.address)
        address = str(observed.ip)
        if "/" in row.address:
            prefix = observed.network.prefixlen
    return {"name": row.name, "address": address, "prefix_length": prefix,
            "physical": row.physical, "protocol": row.protocol, "vpn": row.vpn}


def _mismatch_lines(report: dict, zh: bool) -> list[str]:
    if "device_fields" in report:
        return [("设备字段" if zh else "Device fields") + " · " + ", ".join(report["device_fields"])]
    labels = ("缺少", "多出", "变化") if zh else ("missing", "unexpected", "changed")
    counts = (report["missing"], report["unexpected"], report["changed"])
    lines = [" · ".join(f"{label} {n}" for label, n in zip(labels, counts, strict=True))]
    for item in report["differences"]:
        positions = []
        if "expected_index" in item:
            positions.append(("清单" if zh else "expected") + f" #{item['expected_index']}")
        if "observed_index" in item:
            positions.append(("回显" if zh else "observed") + f" #{item['observed_index']}")
        lines.append(" · ".join([*positions, ", ".join(item["fields"])]))
    remaining = sum(counts) - len(report["differences"])
    if remaining:
        lines.append(f"另有 {remaining} 项差异" if zh else f"{remaining} more differences")
    return lines


class LiveReport:
    """Buffer only validated fields. A failed batch never publishes partial inventory."""

    def __init__(self, transport: str, reference: Path | None = None, *,
                 verify_only: bool = False, stats_only: bool = False, lang: str = "zh"):
        self.transport = transport
        self.reference = reference
        self.verify_only = verify_only
        self.stats_only = stats_only
        self.lang = lang
        self.filtered_counts: list[tuple[int, int]] = []
        self.expected: Expected | None = None
        self.mismatch: dict | None = None
        self.checks = 0
        self.stage = "input"
        self.index: int | None = None
        self.device: dict = {}
        self.results: list[dict] = []

    def connect(self, vendor: Vendor, has_brief: bool) -> None:
        self.index = None
        if self.verify_only and self.reference is None:
            raise Error("E1003")
        if self.stats_only and (not has_brief or self.reference is not None or self.verify_only):
            raise Error("E1003")
        if self.reference is not None:
            if not has_brief:
                raise Error("E1003")
            self.expected = read_live_reference(self.reference, vendor)
        self.stage = "connect"

    def query(self, index: int) -> None:
        self.stage, self.index = "query", index

    def identity(self, vendor: Vendor, model: str, os_version: str,
                 vrp_software_version: str | None = None) -> None:
        self.device = {"vendor": vendor, "model": model, "os_version": os_version,
                       "vrp_software_version": vrp_software_version}
        if self.expected is not None:
            fields = ["model", "os_version"]
            if self.expected.vrp_software_version is not None:
                fields.append("vrp_software_version")
            changed = [k for k in fields if self.device[k] != getattr(self.expected, k)]
            if changed:
                self.mismatch = {"ok": False, "device_fields": changed}
                raise Error("E6001")
        if self.verify_only or self.stats_only:
            self.device = {"vendor": vendor}

    def add(self, syntax: Vendor, key: str, rows: Sequence[Row] = (),
            selection: tuple[str, str] | None = None) -> None:
        if key not in ("version", "brief"):
            raise Error("E1003")
        if (self.verify_only or self.stats_only) and key == "version":
            return
        result = {"syntax": syntax, "query": key, "native_command": QUERIES[self.device["vendor"]][key]}
        if key == "brief":
            if self.expected is not None:
                comparison = compare_interfaces(self.expected, rows)
                if not comparison["ok"]:
                    self.mismatch = comparison
                    raise Error("E6001")
                self.checks += 1
            indices = (matching_indices(brief(rows, syntax).split("\n")[1:], selection)
                       if selection else range(len(rows)))
            if self.stats_only:
                selected = [rows[i] for i in indices]
                self.results.append({"command_index": self.index, "total": len(rows), "selected": len(selected),
                                     **ip_statistics(selected)})
                return
            if self.verify_only:
                if selection and self.index is not None:
                    self.filtered_counts.append((self.index, len(indices)))
                return
            result.update(total=len(rows), filter=selection[0] if selection else None,
                          interfaces=[_interface(rows[i]) for i in indices])
        self.results.append(result)

    def _summary(self, error: dict | None) -> int:
        """Show counts and one-based positions only. Never render device or reference values."""
        zh = self.lang == "zh"
        channel = "SSH" if self.transport == "ssh" else "eNSP"
        if error is None:
            if self.expected is None:
                raise Error("E9000")
            count = len(self.expected.interfaces)
            if zh:
                fields = ["核对通过", channel, "型号和系统版本一致", f"{self.checks} 次完整核对", f"每次 {count} 个接口"]
            else:
                checks = "full check" if self.checks == 1 else "full checks"
                noun = "interface" if count == 1 else "interfaces"
                fields = ["Verification passed", channel, "Model and OS version match",
                          f"{self.checks} {checks}", f"{count} {noun} per check"]
            if self.expected.vrp_software_version is not None:
                fields.append("VRP 软件版本一致" if zh else "VRP software version matches")
            lines = [" · ".join(fields)]
            for index, selected in self.filtered_counts:
                label = "筛选后" if zh else "After filter"
                lines.append(f"-c {index} · {label} {selected}/{count}")
            print("\n".join(lines))
            return 0

        stage = error["stage"]
        if zh:
            stage = {"input": "输入", "connect": "连接", "query": "查询"}[stage]
        fields = ["核对失败" if zh else "Verification failed", channel, stage]
        if self.index is not None:
            fields.append(f"-c {self.index}")
        fields.append(error["code"])
        lines = [" · ".join(fields)]
        if error["code"] == "E6001" and self.mismatch:
            lines.extend(_mismatch_lines(self.mismatch, zh))
        print("\n".join(lines), file=sys.stderr)
        return 1

    def emit(self, code: str | None = None) -> int:
        if code is None and self.stats_only and not self.results:
            code = "E9000"
        if code is None and (self.reference is not None or self.verify_only) and (not self.checks or not self.expected):
            code = "E9000"
        success = code is None
        error = None if success else {"stage": self.stage, "code": code, "command_index": self.index}
        if self.verify_only:
            return self._summary(error)
        payload = {"schema_version": 1, "version": __version__, "transport": self.transport,
                   "ok": success, "device": self.device if success else None,
                   "results": self.results if success else [], "error": error}
        if self.stats_only:
            del payload["device"]
            payload["mode"] = "stats"
        elif success and self.expected is not None:
            payload["verification"] = {
                "ok": True, "checks": self.checks, "interfaces": len(self.expected.interfaces),
                "vrp_software_version_checked": self.expected.vrp_software_version is not None,
            }
        elif code == "E6001" and self.mismatch is not None:
            payload["verification"] = self.mismatch
        print(json.dumps(payload, ensure_ascii=True, allow_nan=False))
        return 0 if success else 1
