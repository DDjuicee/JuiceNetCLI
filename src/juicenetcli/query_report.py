"""One structured result for a complete, read-only live inventory batch."""
import json
from collections.abc import Sequence
from ipaddress import IPv4Interface
from pathlib import Path

from . import __version__
from .errors import Error
from .expectations import Expected, compare_interfaces
from .model import Vendor
from .output import Row, brief, matching_indices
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


class LiveReport:
    """Buffer only validated fields. A failed batch never publishes partial inventory."""

    def __init__(self, transport: str, reference: Path | None = None):
        self.transport = transport
        self.reference = reference
        self.expected: Expected | None = None
        self.mismatch: dict | None = None
        self.checks = 0
        self.stage = "input"
        self.index: int | None = None
        self.device: dict = {}
        self.results: list[dict] = []

    def connect(self, vendor: Vendor, has_brief: bool) -> None:
        self.index = None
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

    def add(self, syntax: Vendor, key: str, rows: Sequence[Row] = (),
            selection: tuple[str, str] | None = None) -> None:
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
            result.update(total=len(rows), filter=selection[0] if selection else None,
                          interfaces=[_interface(rows[i]) for i in indices])
        self.results.append(result)

    def emit(self, code: str | None = None) -> int:
        if code is None and self.reference is not None and not self.checks:
            code = "E9000"
        success = code is None
        error = None if success else {"stage": self.stage, "code": code, "command_index": self.index}
        payload = {"schema_version": 1, "version": __version__, "transport": self.transport,
                   "ok": success, "device": self.device if success else None,
                   "results": self.results if success else [], "error": error}
        if success and self.expected is not None:
            payload["verification"] = {
                "ok": True, "checks": self.checks, "interfaces": len(self.expected.interfaces),
                "vrp_software_version_checked": self.expected.vrp_software_version is not None,
            }
        elif code == "E6001" and self.mismatch is not None:
            payload["verification"] = self.mismatch
        print(json.dumps(payload, ensure_ascii=True, allow_nan=False))
        return 0 if success else 1
