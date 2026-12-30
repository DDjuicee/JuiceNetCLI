"""One structured result for a complete, read-only live inventory batch."""
import json
from collections.abc import Sequence
from ipaddress import IPv4Interface

from . import __version__
from .model import Vendor
from .output import Row, brief, matching_indices
from .parser import QUERIES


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

    def __init__(self, transport: str):
        self.transport = transport
        self.stage = "input"
        self.index: int | None = None
        self.device: dict = {}
        self.results: list[dict] = []

    def connect(self) -> None:
        self.stage, self.index = "connect", None

    def query(self, index: int) -> None:
        self.stage, self.index = "query", index

    def identity(self, vendor: Vendor, model: str, os_version: str,
                 vrp_software_version: str | None = None) -> None:
        self.device = {"vendor": vendor, "model": model, "os_version": os_version,
                       "vrp_software_version": vrp_software_version}

    def add(self, syntax: Vendor, key: str, rows: Sequence[Row] = (),
            selection: tuple[str, str] | None = None) -> None:
        result = {"syntax": syntax, "query": key, "native_command": QUERIES[self.device["vendor"]][key]}
        if key == "brief":
            indices = (matching_indices(brief(rows, syntax).split("\n")[1:], selection)
                       if selection else range(len(rows)))
            result.update(total=len(rows), filter=selection[0] if selection else None,
                          interfaces=[_interface(rows[i]) for i in indices])
        self.results.append(result)

    def emit(self, code: str | None = None) -> int:
        success = code is None
        error = None if success else {"stage": self.stage, "code": code, "command_index": self.index}
        print(json.dumps({"schema_version": 1, "version": __version__, "transport": self.transport,
                          "ok": success, "device": self.device if success else None,
                          "results": self.results if success else [], "error": error},
                         ensure_ascii=True, allow_nan=False))
        return 0 if success else 1
