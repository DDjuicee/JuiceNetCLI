"""Offline checks for sanitized CLI captures. No transport, journal or raw output."""
from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .capture import (
    CaptureError,
    check_version_pages,
    check_vrp_software_version,
    separate_pages,
    vrp_console_body,
)
from .errors import Error
from .expectations import ExpectationError, Expected, compare, parse_expected
from .model import Vendor
from .output import Row, review_inventory
from .parser import QUERIES
from .ssh import checked_output, config_lines, identify, unique_hostname

MAX_CAPTURE_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True, repr=False)
class VerifiedConsole:
    """Observed values for local use only. Keep separate from shareable reports."""
    model: str
    os_version: str
    vrp_software_version: str | None
    rows: tuple[Row, ...]


def _read_text(path: Path) -> str:
    try:
        if not path.is_file():
            raise Error("E1005")
        with path.open("rb") as stream:
            data = stream.read(MAX_CAPTURE_BYTES + 1)
        if len(data) > MAX_CAPTURE_BYTES:
            raise Error("E1005")
        return data.decode("utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise Error("E1005") from exc


def read_live_reference(path: Path, vendor: Vendor) -> Expected:
    """Share the offline schema and size limit without allowing unchecked page or config promises."""
    try:
        if str(path).replace("\\", "/").startswith("//") or path.is_symlink():
            raise Error("E1005")
    except OSError as exc:
        raise Error("E1005") from exc
    expected = parse_expected(_read_text(path), vendor, with_config=False, vrp_console=vendor == "huawei")
    if expected.version_page_lines is not None:
        raise Error("E1003")
    return expected


def _check_positions(raw: str, text: str) -> None:
    # CR, CRLF and LF all count as one break. Redaction may collapse a multi-line block.
    if text.count("\n") != raw.count("\n") + raw.count("\r") - raw.count("\r\n"):
        raise Error("E4002")


def _explain(comparison: dict, row_lines: list[int], config_positions: list[int],
             breaks: list[int] | None) -> None:
    """Only attach positions to differences backed by a line in the capture."""
    for diff in comparison["differences"]:
        if position := diff.get("observed_index"):
            line = row_lines[position - 1]
            diff["observed_line"] = line
            if breaks is not None:
                diff["observed_page"] = 1 + bisect_left(breaks, line)
    first = comparison["first_config_difference"]
    if first and first <= len(config_positions):
        comparison["observed_config_line"] = config_positions[first - 1]


def inspect_captures(vendor: Vendor, version: Path, brief: Path, config: Path | None = None,
                     expect: Path | None = None, *, paged_brief: bool = False, vrp_console: bool = False,
                     explain: bool = False,
                     reader: Callable[[Path], str] = _read_text,
                     on_verified: Callable[[VerifiedConsole], None] | None = None) -> dict:
    """Describe parsing evidence only. No file names, addresses, hostnames or device text."""
    commands = QUERIES[vendor]
    result = {
        "schema_version": 1, "mode": "offline", "ok": False, "expected_vendor": vendor,
        "vendor": None, "model_known": None, "version_known": None, "interfaces": None,
        "skipped": None, "rejected_lines": [], "hostname_unique": None,
    }
    stage = "expect"
    breaks = None
    version_breaks = None
    try:
        if vrp_console and (vendor != "huawei" or config is not None):
            raise Error("E1003")
        if (paged_brief or explain) and expect is None:
            raise Error("E1003")
        expected = (parse_expected(reader(expect), vendor, config is not None, vrp_console=vrp_console)
                    if expect else None)
        stage = "version"
        version_text = reader(version)
        version_counts = expected.version_page_lines if expected else None
        software = expected.vrp_software_version if expected else None
        if version_counts is not None:
            version_text, version_breaks = separate_pages(version_text)
            result["version_pages"] = len(version_breaks) + 1
        if vrp_console:
            version_text, prompt = vrp_console_body(version_text, commands["version"])
        checked_version = checked_output(commands["version"], version_text)
        profile = identify(checked_version)
        if version_counts is not None or software is not None:
            _check_positions(version_text, checked_version)
        if version_breaks is not None and version_counts is not None:
            check_version_pages(checked_version, version_breaks, version_counts)
            result["version_page_lines_checked"] = True
        observed_software = None
        if software is not None and profile.vendor == vendor:
            observed_software = check_vrp_software_version(checked_version, software)
            result["vrp_software_version_checked"] = True
        model_known = profile.model != "unknown"
        version_known = not profile.os_version.endswith(" unknown")
        result.update(vendor=profile.vendor, model_known=model_known, version_known=version_known)
        if profile.vendor != vendor or not model_known or not version_known:
            raise Error("E3003")

        stage = "brief"
        raw = reader(brief)
        if paged_brief:
            raw, breaks = separate_pages(raw)
            result["pages"] = len(breaks) + 1
        if vrp_console:
            raw, _ = vrp_console_body(raw, commands["brief"], prompt)
            result["console_prompts_matched"] = True
        text = checked_output(commands["brief"], raw)
        if paged_brief or vrp_console or explain:
            _check_positions(raw, text)
        row_lines, config_positions = [], []
        inventory = review_inventory(text, vendor, page_breaks=breaks, require_header=vrp_console,
                                     source_lines=row_lines if explain else None)
        rows, rejected = inventory.rows, inventory.rejected
        result.update(interfaces=len(rows), skipped=len(rejected), rejected_lines=rejected[:20])
        if inventory.count_error:
            raise inventory.count_error
        if inventory.status_counts_checked:
            result["status_counts_checked"] = True
        if not rows or rejected:
            raise Error("E4002")

        projection = None
        if config is not None:
            stage = "config"
            raw = reader(config)
            text = checked_output(commands["config"], raw)
            if explain:
                _check_positions(raw, text)
            lines = config_lines(text, source_lines=config_positions if explain else None)
            projection = [line.strip() for line in lines]
            result["hostname_unique"] = unique_hostname("\n".join(projection), vendor) is not None
            if not result["hostname_unique"]:
                raise Error("E3003")
        if expected is not None:
            stage = "compare"
            result["comparison"] = compare(expected, profile, rows, projection)
            if explain:
                _explain(result["comparison"], row_lines, config_positions, breaks)
            if not result["comparison"]["ok"]:
                raise Error("E6001")
    except Error as exc:
        result.update(stage=stage, error_code=exc.d.error_code)
        if explain and isinstance(exc, ExpectationError):
            result["reference_error"] = exc.details
        if isinstance(exc, CaptureError):
            result.update(reason=exc.reason, line=exc.line)
        page_breaks = version_breaks if stage == "version" else breaks
        if stage in ("brief", "version") and page_breaks is not None:
            line = result.get("line") or next(iter(result["rejected_lines"]), None)
            if line is not None:
                # A separator terminating an empty page is part of the preceding page.
                result["failed_page"] = 1 + bisect_left(page_breaks, line)
    else:
        result["ok"] = True
        if on_verified is not None and vrp_console and expected is not None:
            on_verified(VerifiedConsole(profile.model, profile.os_version, observed_software, tuple(rows)))
    return result
