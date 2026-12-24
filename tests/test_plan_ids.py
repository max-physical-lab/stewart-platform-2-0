"""No audit or plan identifiers in comments, docstrings or messages of code and tests.

The ids (D74, W5, M6, A58, "audit A30a", "unify-plan") name items of a plan that is gone: a reader cannot look them up, and
the text should say what the code does. A history pointer, when one is needed, is a commit sha (git log is the record).
Scanned: the comment and string tokens of every tracked .py, .c, .h, .js, .mjs and .sh file. Not scanned: identifiers (D0 and
A0 are variables), docs/ (they cite commits), and this file (it spells the pattern out).
"""

from __future__ import annotations

import io
import re
import tokenize
from pathlib import Path

from tests import helpers
from tests.scanfacts import scan

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("*.py", "*.c", "*.h", "*.js", "*.mjs", "*.sh")
SELF = "tests/test_plan_ids.py"
SUFFIXES = tuple(g.removeprefix("*") for g in SELECTED_BY)

# A plan id: a letter from the plan's families and a number, optionally one suffix letter (A30a); or the retired plan's name.
PLAN_ID = re.compile(r"(?<![A-Za-z0-9_])(?:[DWMA]\d{1,3}[a-z]?|unify-plan)(?![A-Za-z0-9_])")

# Genuine tokens that match the pattern, by reason. Global: they mean the same thing wherever they occur.
ALLOW_TOKENS: dict[str, str] = {
    "M3": "ISO metric thread M3: screw size of the clearance holes, socket heads and seats",
    "M12": "M12 lens mount: the camera's focal lengths (plant/cameras.py)",
    "A2": "pin A2 of the G474 board's header, and the debug console's UART (firmware/g474/include/board.h)",
    "A3": "pin A3 of the G474 board's header (firmware/g474/include/board.h)",
}

# (file, token) pairs that are genuine in that file only, by reason.
ALLOW_PAIRS: dict[tuple[str, str], str] = {
    ("firmware/g474/include/board.h", "D0"): "header pin D0 (the board's connector label, not a plan item)",
    ("firmware/g474/include/board.h", "D1"): "header pin D1 (the board's connector label, not a plan item)",
}


def tracked() -> list[str]:
    return [
        f for f in helpers.tracked(*SUFFIXES) if f != SELF
    ]  # the repo's own files: vendored code is not ours to scan


def comment_lines(path: str, text: str) -> list[tuple[int, str]]:
    """(line, text) for each comment or string token; line-level comment scanning for the C and JS files, where a
    string literal can hold `//` (a URL) and a `#` is a colour; the Python tokenizer and shell `#` lines are exact."""
    if path.endswith(".py"):
        toks = tokenize.generate_tokens(io.StringIO(text).readline)
        return [(t.start[0], t.string) for t in toks if t.type in (tokenize.COMMENT, tokenize.STRING)]
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if path.endswith(".sh"):
            if s.startswith("#"):
                out.append((n, s))
            continue
        if s.startswith(("*", "/*", "//")):
            out.append((n, s))
        elif "//" in line:
            out.append((n, line[line.index("//") :]))
    return out


def _plan_matches(rel: str, text: str) -> list[tuple[int, str]]:
    """(line, token) of every plan-id match in one file's comments and strings, allowed or not (a pure function of its text: tests/scanfacts.py
    caches it by content)."""
    return [(n, m.group(0)) for n, chunk in comment_lines(rel, text) for m in PLAN_ID.finditer(chunk)]


def _matches() -> dict[str, list[tuple[int, str]]]:
    return scan(__file__, tracked(), _plan_matches, text=True, data=("ALLOW_TOKENS", "ALLOW_PAIRS"))


def hits() -> list[tuple[str, int, str]]:
    return [
        (f, n, tok)
        for f, ms in _matches().items()
        for n, tok in ms
        if tok not in ALLOW_TOKENS and (f, tok) not in ALLOW_PAIRS
    ]


def test_no_plan_ids_in_comments_or_messages() -> None:
    found = hits()
    assert not found, (
        "plan ids in comments or strings (say what the code does; a commit sha for history): "
        + "; ".join(f"{f}:{n} {tok}" for f, n, tok in found)
    )


def _seen() -> set[tuple[str, str]]:
    """(file, token) for every plan-id match in a comment or string, allowed or not."""
    return {(f, tok) for f, ms in _matches().items() for _, tok in ms}


def test_the_allow_lists_are_still_needed() -> None:
    """Each allowance must match something: a token that no longer occurs is deleted, not kept as a blanket pass."""
    seen = _seen()
    stale_tokens = sorted(t for t in ALLOW_TOKENS if not any(tok == t for _, tok in seen))
    stale_pairs = sorted(p for p in ALLOW_PAIRS if p not in seen)
    assert not stale_tokens and not stale_pairs, (stale_tokens, stale_pairs)
