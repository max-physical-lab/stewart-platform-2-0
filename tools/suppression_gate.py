"""Every type suppression and every noqa names its rule and states its reason on the same line (#160, #197; CLAUDE.md rule 8).

    x = f()  # pyright: ignore[reportArgumentType]  # why the checker is wrong here
    y = g()  # type: ignore[arg-type] — why the checker is wrong here
    z = h()  # noqa: B023 why the linter is wrong here

A suppression with no bracketed rule, or with no reason after the bracket, fails the gate; so does a blanket `# type: ignore` or
`# noqa` (no code) — ruff's PGH003 and the blanket noqa. This gate checks the rule and the reason for every form, over every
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
NOQA = re.compile(r"#\s*noqa\b(:\s*[A-Z]+[0-9]+(?:\s*,\s*[A-Z]+[0-9]+)*)?(.*)")
REASON = re.compile(
    r"[A-Za-z一-鿿]{2,}"
)  # a reason has words; separators (#, —, --, :, parentheses) alone do not count
# Sites another session is reworking: they keep their suppressions until it lands. Empty: none is pending.
# Remove an entry when its line is fixed; a new entry needs the coordinator's word.
PENDING: set[str] = set()


def python_files() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", "*.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return sorted(f for f in out.splitlines() if (ROOT / f).is_file())


def _parse(comment: str) -> tuple[str, str, str] | None:
    """-> (label, rule, reason) for a type suppression or a noqa comment; None for any other comment."""
    m = SUPPRESSION.match(comment)
    if m:
        rule = (m.group(2) or "")[1:-1].strip()
        return f"{m.group(1)}: ignore[{rule}]", rule, m.group(3)
    n = NOQA.search(comment)  # ruff reads a noqa anywhere in the comment, so the gate does too
    if n:
        rule = (n.group(1) or "").lstrip(": ").strip()
        return (
            f"noqa: {rule}",
            rule,
            comment[: n.start()] + n.group(2),
        )  # the reason may stand before the noqa or after its codes
    return None


def problems(path: str) -> list[str]:
    """-> one message per suppression in `path` that lacks its rule or its reason."""
    source = (ROOT / path).read_text(encoding="utf-8")
    found: list[str] = []
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type != tokenize.COMMENT:
            continue
        parsed = _parse(tok.string)
        if parsed is None:
            continue
        line = tok.start[0]
        if f"{path}:{line}" in PENDING:
            continue
        label, rule, reason = parsed
        if not rule:
            found.append(
                f"{path}:{line}: suppression names no rule: write [rule] after the ignore, or the code after noqa"
            )
        elif not REASON.search(reason):
            found.append(f"{path}:{line}: suppression {label} has no reason on its line")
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
