"""Terminal output checks shared by read-only queries and local replay."""
import re

from .errors import Error

# Only remove style sequences. Cursor movement and destructive edits are ambiguous.
_STYLE = re.compile(r"\x1b\[[0-9;:]*m")
_MORE = re.compile(r"(?<!-)-{2,}[ \t]*more\b|^-[ \t]*more[ \t]*-$", re.IGNORECASE)
_SEPARATOR = re.compile(
    r"-{2,}[ \t]*more[ \t]*(?:\([ \t]*press[ \t]+['\"]?q['\"]?[ \t]+to[ \t]+break[ \t]*\)[ \t]*)?-{2,}",
    re.IGNORECASE,
)
_CONTINUE = re.compile(
    r"^(?:press\s+(?:any\s+key|<?(?:space|enter|return)>?)\s+to\s+continue\b|more\s*:)",
    re.IGNORECASE,
)
_TRUNCATED = re.compile(
    r"^[%!.<\[\s-]*(?:(?:command\s+)?output\s+(?:(?:has\s+been|is|was)\s+)?)?truncated\b",
    re.IGNORECASE,
)
_VRP_PROMPT = re.compile(r"<[A-Za-z0-9][A-Za-z0-9_.-]{0,63}>")
VRP_BANNER = re.compile(
    r"^[ \t]*(?:Huawei Versatile Routing Platform|VRP \(R\) software)\b.*$", re.MULTILINE | re.IGNORECASE,
)
VRP_NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+)+")
_VRP_SOFTWARE = re.compile(r"[ \t]*VRP \(R\) software\b", re.ASCII | re.IGNORECASE)
_VRP_RELEASE = re.compile(
    r"[ \t]*,[ \t]*Version[ \t]+([^ \t()]+)(?:[ \t]+\([^()\n]+\))?[ \t]*", re.ASCII | re.IGNORECASE,
)


class CaptureError(Error):
    """Expose a fixed reason and one-based position without showing device text."""

    def __init__(self, reason: str, line: int, *, code: str = "E4002"):
        super().__init__(code, f"{reason} / line {line}")
        self.reason = reason
        self.line = line


def normalize(output: str) -> str:
    return _STYLE.sub("", output.replace("\r\n", "\n").replace("\r", "\n"))


def pager_prompt(line: str) -> bool:
    return bool(_MORE.search(line) or _CONTINUE.match(line))


def check_terminal(text: str) -> None:
    """Detect prompts before a sensitive line can disappear during redaction."""
    for number, raw in enumerate(text.split("\n"), 1):
        line = raw.strip()
        if pager_prompt(line):
            raise CaptureError("pagination", number)
        if _TRUNCATED.match(line):
            raise CaptureError("truncated", number)
        if "\ufffd" in raw or not raw.replace("\t", "").isprintable():
            raise CaptureError("invalid_terminal_data", number)


def separate_pages(raw: str) -> tuple[str, list[int]]:
    """Only for explicitly paged offline captures. Preserve original line positions."""
    lines = normalize(raw).split("\n")
    breaks = []
    for index, line in enumerate(lines):
        if _SEPARATOR.fullmatch(line.strip(" \t")):
            breaks.append(index + 1)
            lines[index] = ""
    return "\n".join(lines), breaks


def _vrp_software_line(text: str, *, legacy: str | None = None) -> tuple[int, str]:
    anchor = found = None
    for number, line in enumerate(text.split("\n"), 1):
        if anchor is None and VRP_BANNER.fullmatch(line):
            anchor = number
        if not (banner := _VRP_SOFTWARE.match(line)):
            continue
        if found is not None:
            raise CaptureError("duplicate_vrp_software_line", number)
        release = _VRP_RELEASE.fullmatch(line, banner.end())
        if (not release or (not VRP_NUMBER.fullmatch(release[1]) and release[1] != legacy)
                or re.search(r"\bVersion\b", line[release.end(1):], re.IGNORECASE | re.ASCII)):
            raise CaptureError("invalid_vrp_software_line", number)
        found = number, release[1]
    if found is None:
        raise CaptureError("missing_vrp_software_line", anchor or 1)
    return found


def ssh_vrp_number(text: str, os_version: str) -> str | None:
    """An optional numeric banner is distinct from a complete software-only release with a suffix."""
    match = re.fullmatch(r"VRP Version ([0-9]+(?:\.[0-9]+)+[A-Za-z][\w.-]*)", os_version, re.ASCII)
    legacy = match[1] if match else None
    try:
        _, token = _vrp_software_line(text, legacy=legacy)
    except CaptureError as exc:
        if exc.reason == "missing_vrp_software_line":
            return None
        raise
    return None if token == legacy else token


def check_vrp_software_version(text: str, expected: str | None) -> str:
    """Check the software number separately from the preferred product release."""
    found = _vrp_software_line(text)
    if expected is not None and found[1] != expected:
        raise CaptureError("vrp_software_version_mismatch", found[0], code="E6001")
    return found[1]


def check_version_pages(text: str, breaks: list[int], expected: tuple[int, ...]) -> None:
    """Check the prompt-free text against counts independently recorded for each screen."""
    if not breaks:
        raise CaptureError("missing_page_break", 1)
    if len(breaks) + 1 != len(expected):
        # First unexpected separator, or start of the last page when separators are missing.
        line = breaks[len(expected) - 1] if len(breaks) >= len(expected) else breaks[-1] + 1
        raise CaptureError("version_page_count_mismatch", line, code="E6001")
    lines = text.split("\n")
    seen = set()
    start = 0
    for end, count in zip([*breaks, len(lines) + 1], expected, strict=True):
        page = []
        first = None
        for index in range(start, end - 1):
            line = lines[index].strip()
            if not line:
                continue
            if line == "[redacted]":
                raise CaptureError("obscured_version_line", index + 1)
            if re.fullmatch(r"\.{3,}|…+", line):
                raise CaptureError("truncated", index + 1)
            if first is None:
                first = index + 1
                if start == 0 and not VRP_BANNER.fullmatch(line):
                    raise CaptureError("missing_version_header", first)
            page.append(line)
        if first is None:
            raise CaptureError("empty_page", end if end <= len(lines) else start + 1)
        signature = tuple(page)
        if signature in seen:
            raise CaptureError("duplicate_version_page", first)
        seen.add(signature)
        if len(page) != count:
            raise CaptureError("version_page_length_mismatch", first, code="E6001")
        start = end


def vrp_console_body(raw: str, command: str, expected_prompt: str | None = None) -> tuple[str, str]:
    """Validate one saved user-view exchange and blank its edges without moving any data."""
    text = normalize(raw)
    check_terminal(text)
    lines = text.split("\n")
    start = next((i for i, line in enumerate(lines) if line.strip(" \t")), None)
    if start is None:
        raise CaptureError("invalid_console_command", 1)
    opening = lines[start].strip(" \t")
    match = _VRP_PROMPT.match(opening)
    if not match or not opening.isascii() or " ".join(opening[match.end():].lower().split()) != command:
        raise CaptureError("invalid_console_command", start + 1)
    prompt = match.group()
    if expected_prompt is not None and prompt != expected_prompt:
        raise CaptureError("console_prompt_mismatch", start + 1)

    end = len(lines) - 1
    while end > start and not lines[end].strip(" \t"):
        end -= 1
    for i in range(start + 1, end):
        if lines[i].lstrip(" \t").startswith(("<", "[")) or _VRP_PROMPT.search(lines[i]):
            raise CaptureError("unexpected_console_prompt", i + 1)
    closing = lines[end].strip(" \t")
    if not _VRP_PROMPT.fullmatch(closing):
        if end != start and (closing.startswith(("<", "[")) or _VRP_PROMPT.search(closing)):
            raise CaptureError("unexpected_console_prompt", end + 1)
        raise CaptureError("missing_console_prompt", end + 2)
    if closing != prompt:
        raise CaptureError("console_prompt_mismatch", end + 1)
    lines[start] = lines[end] = ""
    return "\n".join(lines), prompt
