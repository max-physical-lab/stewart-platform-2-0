"""CLAUDE.md rule 7 (STEP files are never hand-edited; #1277): a commit that changes a STEP file under cad/ must say where it came from with a
`Shapr3D-export:` or `Vendor-model:` trailer. Like tools/regression_test_check.py, it judges each pushed range, in CI (lint.yml).

    uv run python -I tools/step_trailer_check.py <base> <head>   # exit 0 ok; 1 a commit lacks the trailer (named); 2 usage or git failure
"""

from __future__ import annotations

import re
import subprocess
import sys

STEP = re.compile(r"^cad/.*\.step$")
TRAILER = re.compile(r"^(Shapr3D-export|Vendor-model):\s*\S", re.M)


def _git(cwd: str | None, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


def violations(base: str, head: str, cwd: str | None = None) -> list[str]:
    """The commits of base..head that change a cad/*.step file without the trailer."""
    bad = []
    for c in _git(cwd, "rev-list", "--reverse", f"{base}..{head}").split():
        files = _git(cwd, "diff-tree", "--no-commit-id", "--name-only", "-r", "--root", c).splitlines()
        if any(STEP.match(f) for f in files) and not TRAILER.search(_git(cwd, "log", "-1", "--format=%B", c)):
            bad.append(c)
    return bad


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: step_trailer_check.py <base> <head>", file=sys.stderr)
        return 2
    try:
        bad = violations(argv[0], argv[1])
    except subprocess.CalledProcessError as err:
        print(f"step_trailer_check: git failed: {err.stderr}", file=sys.stderr)
        return 2
    for c in bad:
        print(
            f"step_trailer_check: {c[:12]} changes cad/*.step without a `Shapr3D-export:` or `Vendor-model:` trailer",
            file=sys.stderr,
        )
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
