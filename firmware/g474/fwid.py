"""The G474 firmware identity (FW_ID): crc32 over the sources as the compiler reads them, plus the build flags.

Comments do not count and whitespace does not count: a comment-only or reformatting edit keeps the id, so it
neither forces a re-flash nor restamps the calibration (meta.fw). String and character literals are kept verbatim,
so a `//` or `/*` inside a literal is text. extra.py (the PlatformIO build) is the only place that computes the id;
tests/test_fw_id.py holds it. The host never derives an expected id: it compares the board's report with meta.fw.
Standard library only: extra.py runs under PlatformIO's own Python.
"""

from __future__ import annotations

import re
import zlib
from pathlib import Path

SOURCES = ("core/*", "src/*", "include/*")  # relative to the project (firmware/g474), in this order before sorting

# One match per token: a literal (kept), a run of blanks and comments (one space), a newline (kept).
_TOKEN = re.compile(r"\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|(?:[ \t\r\f\v]+|/\*.*?\*/|//[^\n]*)+|\n", re.S)
_SPLICE = re.compile(r"\\[ \t]*\r?\n")  # a backslash at a line's end joins the next line (C translation phase 2)


def _token(m: re.Match) -> str:
    t = m.group()
    return t if t[0] in "\"'" or t == "\n" else " "


def normalise(text: str) -> str:
    """The source without comments, blanks collapsed, indentation and blank lines dropped, a line break kept only where
    a preprocessor directive ends (C outside a directive reads a newline as a space); the literals verbatim. Line
    splices are joined first, as the compiler does, so a `//` that continues is still a comment."""
    joined = _TOKEN.sub(_token, _SPLICE.sub("", text))
    pieces = []
    for s in (line.strip() for line in joined.split("\n")):
        if s:
            pieces.append(f"\n{s}\n" if s.startswith("#") else f" {s}")
    return "\n".join(line.strip() for line in "".join(pieces).split("\n") if line.strip())


def fw_id(project: Path, flags, extra=()) -> int:
    """crc32 of the normalised sources (`SOURCES`, sorted by path; then `extra`, the build's own machine and board headers) and then of the build flags (each `repr`, sorted)."""
    crc = 0
    for p in sorted(f for pattern in SOURCES for f in project.glob(pattern)):
        crc = zlib.crc32(
            normalise(p.read_bytes().decode("utf-8", "surrogateescape")).encode("utf-8", "surrogateescape"), crc
        )
    for rel in extra:
        p = project / rel
        crc = zlib.crc32(
            normalise(p.read_bytes().decode("utf-8", "surrogateescape")).encode("utf-8", "surrogateescape"), crc
        )
    crc = zlib.crc32(" ".join(sorted(repr(d) for d in flags)).encode(), crc)
    return crc
