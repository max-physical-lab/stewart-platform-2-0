"""The .py files a change can break, for lint's basedpyright on a branch: the changed files that still exist, and every repo file
that imports one of the changed files (deleted ones included). A name removed or renamed in a module is an error in its importers,
which a check of the changed files alone does not see.

    uv run python tools/pyright_scope.py <changed or deleted .py path> ...   (one path per output line)
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from source.repoindex import Index


def scope(changed: list[str]) -> list[str]:
    tracked = subprocess.run(
        ["git", "ls-files", "-z", "--", "*.py"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    files = [f for f in tracked.split("\0") if f]
    ix, hit = Index(set(files) | set(changed)), set(changed)
    out = {f for f in changed if (ROOT / f).is_file()}
    for f in files:
        if not (ROOT / f).is_file():
            continue  # (tracked but deleted in the work tree: in `hit` if it changed, never a file to check)
        try:
            tree = ast.parse((ROOT / f).read_text(), f)
        except (OSError, SyntaxError, ValueError):
            out.add(f)  # (unreadable or unparsable: let the checker say why)
            continue
        if ix.imports(f, tree) & hit:
            out.add(f)
    return sorted(out)


if __name__ == "__main__":
    print("\n".join(scope(sys.argv[1:])))
