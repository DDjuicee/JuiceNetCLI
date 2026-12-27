"""Offline checks for sanitized CLI captures. No transport, journal or raw output."""
from pathlib import Path

from .errors import Error
from .model import Vendor
from .output import inspect_inventory
from .parser import QUERIES
from .ssh import checked_output, filtered_config, identify, unique_hostname

MAX_CAPTURE_BYTES = 2 * 1024 * 1024


def _read(path: Path, command: str) -> str:
    try:
        if not path.is_file():
            raise Error("E1005")
        with path.open("rb") as stream:
            data = stream.read(MAX_CAPTURE_BYTES + 1)
        if len(data) > MAX_CAPTURE_BYTES:
            raise Error("E1005")
        text = data.decode("utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise Error("E1005") from exc
    return checked_output(command, text)


def inspect_captures(vendor: Vendor, version: Path, brief: Path, config: Path | None = None) -> dict:
    """Describe parsing evidence only. No file names, addresses, hostnames or device text."""
    commands = QUERIES[vendor]
    result = {
        "schema_version": 1, "mode": "offline", "ok": False, "expected_vendor": vendor,
        "vendor": None, "model_known": None, "version_known": None, "interfaces": None,
        "skipped": None, "rejected_lines": [], "hostname_unique": None,
    }
    stage = "version"
    try:
        profile = identify(_read(version, commands["version"]))
        model_known = profile.model != "unknown"
        version_known = not profile.os_version.endswith(" unknown")
        result.update(vendor=profile.vendor, model_known=model_known, version_known=version_known)
        if profile.vendor != vendor or not model_known or not version_known:
            raise Error("E3003")

        stage = "brief"
        rows, rejected = inspect_inventory(_read(brief, commands["brief"]), vendor)
        result.update(interfaces=len(rows), skipped=len(rejected), rejected_lines=rejected[:20])
        if not rows or rejected:
            raise Error("E4002")

        if config is not None:
            stage = "config"
            projection = filtered_config(_read(config, commands["config"]))
            result["hostname_unique"] = unique_hostname(projection, vendor) is not None
            if not result["hostname_unique"]:
                raise Error("E3003")
    except Error as exc:
        result.update(stage=stage, error_code=exc.d.error_code)
    else:
        result["ok"] = True
    return result
