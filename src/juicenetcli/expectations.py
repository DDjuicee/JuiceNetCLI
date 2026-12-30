"""Compare offline captures to an independent, explicitly scoped reference."""
import json
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import zip_longest

from .capture import VRP_NUMBER, CaptureError
from .errors import Error
from .model import Profile, Vendor
from .output import Row, invalid_row_field, inventory_key
from .ssh import config_lines, is_config_line, unique_hostname

FIELDS = ("address", "physical", "protocol", "vpn")
MAX_DETAILS = 20


class ExpectationError(Error):
    """Only schema constants and integer positions may leave the reference reader."""

    def __init__(self, reason: str, *, section: str | None = None, index: int | None = None,
                 field: str | None = None, first_index: int | None = None,
                 line: int | None = None, column: int | None = None):
        super().__init__("E1003")
        details = {"reason": reason, "section": section, "index": index, "field": field,
                   "first_index": first_index, "line": line, "column": column}
        self.details = {key: value for key, value in details.items() if value is not None}


@dataclass(frozen=True)
class Expected:
    model: str
    os_version: str
    interfaces: list[Row]
    config: list[str] | None
    version_page_lines: tuple[int, ...] | None = None
    vrp_software_version: str | None = None


def _unique_keys(pairs: list[tuple]) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ExpectationError("duplicate_key")
    return obj


def _check_keys(data: object, keys: tuple[str, ...], index: int | None = None) -> None:
    section = "interfaces" if index is not None else None
    if not isinstance(data, dict):
        raise ExpectationError("invalid_object", section=section, index=index)
    for field in keys:
        if field not in data:
            raise ExpectationError("missing_field", section=section, index=index, field=field)
    if len(data) != len(keys):
        # An unknown key may itself contain a hostname or other private text.
        raise ExpectationError("unexpected_field", section=section, index=index)


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value) and value.isprintable() and value == value.strip()


def _rows(items: object, vendor: Vendor) -> list[Row]:
    if not isinstance(items, list) or not items:
        raise ExpectationError("invalid_field", field="interfaces")
    rows = []
    seen = {}
    keys = ("name", *FIELDS)
    for index, item in enumerate(items, 1):
        _check_keys(item, keys, index)
        for field in keys:
            if not _text(item[field]) and not (field == "vpn" and item[field] is None):
                raise ExpectationError("invalid_field", section="interfaces", index=index, field=field)
        row = Row(**item)
        key = inventory_key(row.name)
        if key in seen:
            raise ExpectationError("duplicate_interface", section="interfaces", index=index,
                                   field="name", first_index=seen[key])
        if invalid := invalid_row_field(row, vendor):
            raise ExpectationError("invalid_field", section="interfaces", index=index, field=invalid)
        seen[key] = index
        rows.append(row)
    return rows


def _config(items: object, vendor: Vendor) -> list[str]:
    if not isinstance(items, list) or not items:
        raise ExpectationError("invalid_field", field="config")
    for index, command in enumerate(items, 1):
        if not _text(command) or not is_config_line(command):
            raise ExpectationError("invalid_config_item", section="config", index=index)
    text = "\n".join(items)
    if not unique_hostname(text, vendor):
        raise ExpectationError("invalid_field", field="config")
    try:
        return config_lines(text)
    except CaptureError as exc:
        raise ExpectationError("invalid_config_item", section="config", index=exc.line) from exc


def _version_pages(items: object) -> tuple[int, ...]:
    if not isinstance(items, list) or len(items) < 2:
        raise ExpectationError("invalid_field", field="version_page_lines")
    for index, count in enumerate(items, 1):
        if type(count) is not int or count < 1:
            raise ExpectationError("invalid_field", section="version_page_lines", index=index,
                                   field="version_page_lines")
    return tuple(items)


def parse_expected(raw: str, vendor: Vendor, with_config: bool, *, vrp_console: bool = False) -> Expected:
    """Reject typos, ambiguous identities and any request to compare only part of the input."""
    try:
        data = json.loads(raw, object_pairs_hook=_unique_keys)
    except json.JSONDecodeError as exc:
        # JSONDecodeError counts LF only. Retain physical lines for CR, LF and CRLF files.
        before = raw[:exc.pos].replace("\r\n", "\n").replace("\r", "\n")
        raise ExpectationError("invalid_json", line=before.count("\n") + 1,
                               column=len(before) - before.rfind("\n")) from None
    except (ValueError, RecursionError) as exc:
        raise ExpectationError("invalid_json") from exc
    keys = ("schema_version", "vendor", "model", "os_version", "interfaces")
    if with_config:
        keys += ("config",)
    elif vrp_console and vendor == "huawei" and isinstance(data, dict):
        keys += tuple(k for k in ("version_page_lines", "vrp_software_version") if k in data)
    _check_keys(data, keys)
    version = data["schema_version"]
    if type(version) is not int or version != 1:
        raise ExpectationError("invalid_field", field="schema_version")
    if data["vendor"] != vendor:
        raise ExpectationError("invalid_field", field="vendor")
    for field in ("model", "os_version"):
        if not _text(data[field]):
            raise ExpectationError("invalid_field", field=field)
    rows = _rows(data["interfaces"], vendor)
    config = _config(data["config"], vendor) if with_config else None
    pages = _version_pages(data["version_page_lines"]) if "version_page_lines" in data else None
    software = data.get("vrp_software_version")
    if "vrp_software_version" in data and (not isinstance(software, str) or not VRP_NUMBER.fullmatch(software)):
        raise ExpectationError("invalid_field", field="vrp_software_version")
    return Expected(data["model"], data["os_version"], rows, config, pages, software)


def compare_interfaces(expected: Expected, rows: Sequence[Row]) -> dict:
    """Compare complete tables by name. Never publish the reference or device values."""
    observed = {row.name.casefold(): (i, row) for i, row in enumerate(rows, 1)}
    missing = changed = 0
    differences = []
    for index, ref in enumerate(expected.interfaces, 1):
        match = observed.pop(ref.name.casefold(), None)
        if match is None:
            missing += 1
            if len(differences) < MAX_DETAILS:
                differences.append({"expected_index": index, "fields": ["missing"]})
            continue
        position, row = match
        fields = [k for k in FIELDS if getattr(ref, k) != getattr(row, k)]
        if fields:
            changed += 1
            if len(differences) < MAX_DETAILS:
                differences.append({"expected_index": index, "observed_index": position, "fields": fields})
    for position, _ in observed.values():
        if len(differences) == MAX_DETAILS:
            break
        differences.append({"observed_index": position, "fields": ["unexpected"]})
    return {
        "ok": not (missing or changed or observed), "expected_interfaces": len(expected.interfaces),
        "missing": missing, "unexpected": len(observed), "changed": changed, "differences": differences,
    }


def compare(expected: Expected, profile: Profile, rows: list[Row], config: list[str] | None) -> dict:
    """Report only fixed field names, counts and one-based positions. Never emit capture values."""
    device_fields = [k for k in ("model", "os_version") if getattr(expected, k) != getattr(profile, k)]
    table = compare_interfaces(expected, rows)
    config_matches = None
    first = None
    if expected.config is not None:
        pairs = zip_longest(expected.config, config or [])
        first = next((i for i, (a, b) in enumerate(pairs, 1) if a != b), None)
        config_matches = first is None
    return {
        **table, "ok": table["ok"] and not (device_fields or first), "device_fields": device_fields,
        "config_matches": config_matches, "first_config_difference": first,
    }
