"""Every type suppression names its rule and states its reason on the same line (#160, CLAUDE.md rule 8).

    x = f()  # pyright: ignore[reportArgumentType]  # why the checker is wrong here
    y = g()  # type: ignore[arg-type] — why the checker is wrong here

A suppression with no bracketed rule, or with no reason after the bracket, fails the gate. A blanket `# type: ignore` (no code)
is also ruff's PGH003 (pyproject [tool.ruff.lint] select); this gate checks the rule and the reason for both forms, over every
tracked or untracked .py file (a comment is read by tokenize, so a `# type: ignore` inside a string does not count).

    uv run python -I tools/suppression_gate.py      (tools/lint.sh)
"""

from __future__ import annotations

import io
import re
import subprocess
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUPPRESSION = re.compile(r"#\s*(pyright|type):\s*ignore(\[[^\]]*\])?(.*)")
REASON = re.compile(r"[A-Za-z一-鿿]{2,}")  # a reason has words; separators (#, —, --, :, parentheses) alone do not count
# Sites another session is reworking (host/served, host/calrun: the Stop-path rework, #195–#200): they keep their suppressions until it lands.
# Remove an entry when its line is fixed; a new entry needs the coordinator's word.
PENDING = {"host/calrun/boardrec.py:116", "host/served/realsensor.py:95", "host/served/realsensor.py:99"}


def python_files() -> list[str]:
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", "*.py"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return sorted(f for f in out.splitlines() if (ROOT / f).is_file())


def problems(path: str) -> list[str]:
    """-> one message per suppression in `path` that lacks its rule or its reason."""
    source = (ROOT / path).read_text(encoding="utf-8")
    found: list[str] = []
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type != tokenize.COMMENT:
            continue
        m = SUPPRESSION.match(tok.string)
        if not m:
            continue
        line = tok.start[0]
        if f"{path}:{line}" in PENDING:
            continue
        if not m.group(2) or not m.group(2)[1:-1].strip():
            found.append(f"{path}:{line}: suppression names no rule: write [rule] after the ignore")
        elif not REASON.search(m.group(3)):
            found.append(f"{path}:{line}: suppression {m.group(2)} has no reason on its line")
    return found


def main() -> int:
    found = [msg for f in python_files() for msg in problems(f)]
    for msg in found:
        print(f"suppression: {msg}", file=sys.stderr)
    if found:
        print(f"suppression: {len(found)} suppression(s) without a rule or a reason (failed)", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
