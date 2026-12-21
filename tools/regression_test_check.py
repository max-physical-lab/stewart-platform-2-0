"""#156: a bug-fix commit must bring its regression test. For each commit in a range whose message says `Fixes #N` and that changes
production code (any file outside tests/, docs/ and .github/ that is not prose, a lockfile or an image), the commit must also change a test file (under tests/, or a
test file: test_*.py, a node test file under tests, a Rust integration test under rtcore/**/tests/, or a firmware ut_* test) or carry a `No-test: <reason>` trailer. Otherwise the check fails, naming the commit.

    uv run python -I tools/regression_test_check.py <base> <head>      # the commits of base..head
    exit 0 every fix commit is covered; 1 a commit is not (named on stderr); 2 usage or git failure

The rule is judged on each pushed range only, so history before the check is not re-judged.
"""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass

FIX = re.compile(r"\bFixes #\d+\b", re.IGNORECASE)
NO_TEST = re.compile(r"^No-test:[ \t]*(\S.*)$", re.MULTILINE)
TEST_NAME = re.compile(r"(^|/)test_[^/]*\.py$|\.test\.(mjs|cjs|js)$|^rtcore/.*/tests/.*\.rs$|^firmware/[^/]+/test/ut_")
EXEMPT = ("tests/", "docs/", ".github/")  # CI definitions are checked by running them, not by a pytest
NOT_CODE = (
    ".md",
    ".lock",
    "package-lock.json",
    ".jpg",
    ".png",
)  # prose, lockfiles (a dependency bump is audited by deps.yml) and images


@dataclass(frozen=True)
class Commit:
    sha: str
    subject: str
    message: str
    files: tuple[str, ...]


def is_test(path: str) -> bool:
    return path.startswith("tests/") or bool(TEST_NAME.search(path))


def is_production(path: str) -> bool:
    return not (path.startswith(EXEMPT) or path.endswith(NOT_CODE))


def violation(c: Commit) -> str | None:
    """The complaint for `c`, or None when it is covered (not a fix, no production change, a test changed, or a No-test trailer)."""
    if not FIX.search(c.message):
        return None
    prod = [f for f in c.files if is_production(f)]
    if not prod or any(is_test(f) for f in c.files):
        return None
    if (m := NO_TEST.search(c.message)) and m.group(1).strip():
        return None
    return f"{c.sha[:12]} {c.subject!r}: a fix (Fixes #N) changes production code ({', '.join(prod[:3])}) with no test file changed: add a regression test, or a `No-test: <reason>` trailer"


def commits(base: str, head: str) -> list[Commit]:
    """The commits of base..head, oldest first, each with its message and the files it changes (git's view, no rename detection)."""
    rev = subprocess.run(
        ["git", "rev-list", "--reverse", f"{base}..{head}"], capture_output=True, text=True, check=True
    )
    out = []
    for sha in rev.stdout.split():
        msg = subprocess.run(
            ["git", "log", "-1", "--format=%B", sha], capture_output=True, text=True, check=True
        ).stdout
        subject = msg.splitlines()[0] if msg else ""
        files = subprocess.run(
            ["git", "diff-tree", "--no-commit-id", "--name-only", "-r", "--no-renames", "--root", sha],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()
        out.append(Commit(sha, subject, msg, tuple(files)))
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: uv run python -I tools/regression_test_check.py <base> <head>", file=sys.stderr)
        return 2
    try:
        cs = commits(*argv)
    except subprocess.CalledProcessError as e:
        print(f"regression_test_check: git failed: {e.stderr.strip()}", file=sys.stderr)
        return 2
    bad = [v for c in cs if (v := violation(c))]
    for v in bad:
        print(v, file=sys.stderr)
    if not bad:
        print(f"regression_test_check: {len(cs)} commits, every fix commit carries its test")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
