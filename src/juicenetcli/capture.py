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


class CaptureError(Error):
    """Expose a fixed reason and one-based position without showing device text."""

    def __init__(self, reason: str, line: int):
        super().__init__("E4002", f"{reason} / line {line}")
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
    """Only for local IP summaries. Keep the physical lines for diagnostics."""
    lines = normalize(raw).split("\n")
    breaks = []
    for index, line in enumerate(lines):
        if _SEPARATOR.fullmatch(line.strip(" \t")):
            breaks.append(index + 1)
            lines[index] = ""
    return "\n".join(lines), breaks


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
