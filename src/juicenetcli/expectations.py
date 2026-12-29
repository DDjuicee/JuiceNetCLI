"""Compare offline captures to an independent, explicitly scoped reference."""
import json
from dataclasses import dataclass
from itertools import zip_longest

from .capture import CaptureError
from .errors import Error
from .model import Profile, Vendor
from .output import Row, valid_row
from .ssh import config_lines, is_config_line, unique_hostname

FIELDS = ("address", "physical", "protocol", "vpn")
MAX_DETAILS = 20


@dataclass(frozen=True)
class Expected:
    model: str
    os_version: str
    interfaces: list[Row]
    config: list[str] | None


def _unique_keys(pairs: list[tuple]) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise Error("E1003")
    return obj


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value) and value.isprintable() and value == value.strip()


def parse_expected(raw: str, vendor: Vendor, with_config: bool) -> Expected:
    """Reject typos, ambiguous identities and any request to compare only part of the input."""
    try:
        data = json.loads(raw, object_pairs_hook=_unique_keys)
    except (ValueError, RecursionError) as exc:
        raise Error("E1003") from exc
    keys = {"schema_version", "vendor", "model", "os_version", "interfaces"}
    if with_config:
        keys.add("config")
    if not isinstance(data, dict) or set(data) != keys:
        raise Error("E1003")
    version = data["schema_version"]
    if type(version) is not int or version != 1 or data["vendor"] != vendor:
        raise Error("E1003")
    if not _text(data["model"]) or not _text(data["os_version"]):
        raise Error("E1003")

    if not isinstance(data["interfaces"], list) or not data["interfaces"]:
        raise Error("E1003")
    rows = []
    seen = set()
    for item in data["interfaces"]:
        if not isinstance(item, dict) or set(item) != {"name", *FIELDS}:
            raise Error("E1003")
        if not all(_text(value) or (key == "vpn" and value is None) for key, value in item.items()):
            raise Error("E1003")
        row = Row(**item)
        key = row.name.casefold()
        if key in seen or not valid_row(row, vendor):
            raise Error("E1003")
        rows.append(row)
        seen.add(key)

    config = data.get("config")
    if with_config:
        if not isinstance(config, list) or not config or not all(map(_text, config)):
            raise Error("E1003")
        text = "\n".join(config)
        # Do not silently discard an unsupported expectation through the projection filter.
        if not unique_hostname(text, vendor) or not all(map(is_config_line, config)):
            raise Error("E1003")
        try:
            config = config_lines(text)
        except CaptureError as exc:
            raise Error("E1003") from exc
    return Expected(data["model"], data["os_version"], rows, config)


def compare(expected: Expected, profile: Profile, rows: list[Row], config: list[str] | None) -> dict:
    """Report only fixed field names, counts and one-based positions. Never emit capture values."""
    device_fields = [k for k in ("model", "os_version") if getattr(expected, k) != getattr(profile, k)]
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

    config_matches = None
    first = None
    if expected.config is not None:
        pairs = zip_longest(expected.config, config or [])
        first = next((i for i, (a, b) in enumerate(pairs, 1) if a != b), None)
        config_matches = first is None
    return {
        "ok": not (device_fields or missing or changed or observed or first),
        "device_fields": device_fields, "expected_interfaces": len(expected.interfaces),
        "missing": missing, "unexpected": len(observed), "changed": changed, "differences": differences,
        "config_matches": config_matches, "first_config_difference": first,
    }
