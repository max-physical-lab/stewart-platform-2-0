"""The ratchets' allowances may only shrink, judged against BASE, not against the working tree (audit-5).

Each "only shrinks" list is a file of today's offenders. Checked against itself, a commit can raise its own allowance and pass. This
gate reads every such file at BASE (the commit lint.sh diffs from: `git show BASE:<path>`) and fails on
  - a key BASE did not have (a new offender, suppression or allowed call),
  - a number above BASE's (a count, a complexity, a statement count).
A file absent at BASE is being adopted by this commit: nothing was allowed before, so there is nothing to raise (the gate that reads it fails when it is missing). Removing an entry is always allowed; the tree-side tests say when a stale entry must go.

    uv run python -I tools/allowance_gate.py BASE       (tools/lint.sh passes its BASE)
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# path -> how its allowances are written
FILES = {
    "tools/complexity_baseline.json": "json",  # {"file::fn": {"cc": n, "stmts": n}}; tools/complexity_gate.py
    "eslint-suppressions.json": "json",  # {"file": {"rule": {"count": n}}}; eslint.config.mjs
    "firmware/g474/whitelizard.txt": "lizard",  # `file:fn1,fn2` lines; tools/lint.sh (lizard -W)
    "tests/test_getattr_ratchet.py": "python",  # ALLOWED = {file: n}
    "tests/test_private_reach_ratchet.py": "python",  # ALLOWED: dict[str, int] = {file: n}
    "tools/zone_caps.json": "json",  # {"zone": max lines}; tools/complexity_gate.py (#1028)
}


def flatten(obj: object, path: tuple[str, ...] = (), out: dict[str, int] | None = None) -> dict[str, int]:
    """Nested JSON objects -> {"a / b / leaf": number}."""
    out = {} if out is None else out
    if isinstance(obj, dict):
        for key, value in obj.items():
            flatten(value, (*path, str(key)), out)
    elif isinstance(obj, int) and not isinstance(obj, bool):
        out[" / ".join(path)] = obj
    else:
        raise ValueError(f"allowance at {' / '.join(path)} is not a count: {obj!r}")
    return out


def parse(kind: str, text: str) -> dict[str, int]:
    if kind == "json":
        return flatten(json.loads(text))
    if kind == "lizard":
        out = {}
        for line in text.splitlines():
            path, _, fns = line.strip().partition(":")
            if not path or path.startswith("#"):
                continue
            for fn in fns.split(","):
                if fn.strip():
                    out[f"{path} / {fn.strip()}"] = 1
        return out
    if kind == "python":
        return _allowed_dict(text)
    raise ValueError(f"unknown allowance format {kind!r}")


def _allowed_dict(text: str) -> dict[str, int]:
    """The module-level `ALLOWED = {file: n}` literal of a test module."""
    for node in ast.parse(text).body:
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        if any(isinstance(t, ast.Name) and t.id == "ALLOWED" for t in targets):
            return {str(k): int(v) for k, v in ast.literal_eval(value).items()}
    raise ValueError("no module-level ALLOWED dict")


def compare(base: dict[str, int], current: dict[str, int]) -> list[str]:
    """-> the problems: a key BASE did not have, or a number above BASE's."""
    problems = []
    for key, value in sorted(current.items()):
        if key not in base:
            problems.append(f"new allowance {key} = {value}")
        elif value > base[key]:
            problems.append(f"{key} raised: {base[key]} -> {value}")
    return problems


def at_base(base: str, path: str) -> str | None:
    """The file's text at BASE, or None when BASE does not have it."""
    proc = subprocess.run(["git", "show", f"{base}:{path}"], cwd=ROOT, capture_output=True, text=True)
    return proc.stdout if proc.returncode == 0 else None


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: tools/allowance_gate.py BASE", file=sys.stderr)
        return 2
    problems = []
    for path, kind in FILES.items():
        here = ROOT / path
        current = parse(kind, here.read_text(encoding="utf-8")) if here.exists() else {}
        old = at_base(argv[0], path)
        if old is not None:
            problems += [f"{path}: {p}" for p in compare(parse(kind, old) if old else {}, current)]
    for p in problems:
        print(f"allowance: {p}", file=sys.stderr)
    print(f"allowance: {len(FILES)} allowance files checked against {argv[0][:8]}" + (" (failed)" if problems else ""), file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
