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
