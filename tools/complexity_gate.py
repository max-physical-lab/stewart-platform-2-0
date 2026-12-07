"""The function size and complexity ratchet (#162).

A function is over the limit when its McCabe complexity (radon, cyclomatic) is >= CC_LIMIT or it has more than STMT_LIMIT
statements. Today's offenders are listed in tools/complexity_baseline.json; the gate fails on
  - a new offender (not in the baseline),
  - a grown one (its complexity or length above the baseline's),
  - a stale entry (no longer an offender: remove it, so the baseline only shrinks).

    uv run python -I tools/complexity_gate.py            the gate (tools/lint.sh)
    uv run python -I tools/complexity_gate.py --write    shrink the baseline to the current values; never adds or grows one

radon's JSON gives each function's and each closure's line span (lineno..endline) and complexity. The length is the BODY:
from the first statement after the docstring to the end, so the signature's layout (one parameter per line once it passes the
line length: ruff format) and the docstring do not count.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "tools" / "complexity_baseline.json"
CC_LIMIT = 16  # the offence is cyclomatic complexity >= 16
STMT_LIMIT = 50  # ... or more than 50 statements (pylint/ruff max-statements' default)
NOT_SOURCE = ("firmware/", "web/", "cad/", "design/out/", "docs/", "typings/", ".claude/")


def tracked_python() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", "*.py"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    return [f for f in out.splitlines() if not f.startswith(NOT_SOURCE)]


def measure() -> dict[str, dict[str, int]]:
    """-> {"file::qualname": {"cc": .., "stmts": ..}} for every function over a limit (0 when that one is under)."""
    files = tracked_python()
    proc = subprocess.run(["uv", "run", "radon", "cc", "-j", "-s", *files], cwd=ROOT, capture_output=True, text=True)
    if proc.returncode != 0 or not proc.stdout.strip():
        sys.exit(f"complexity: radon failed (exit {proc.returncode}): {proc.stderr[-2000:]}")
    report = json.loads(proc.stdout)
    found: dict[str, dict[str, int]] = {}

    trees: dict[str, dict[int, int]] = {}

    def statements(file: str, lineno: int) -> int:
        """Statements in the function defined at `lineno` (nested ones included, its docstring not): a measure ruff format cannot change,
        unlike physical lines (a call it wraps over three lines is still one statement). pylint's and ruff's max-statements (PLR0915) count."""
        if file not in trees:
            counts: dict[int, int] = {}
            for node in ast.walk(ast.parse((ROOT / file).read_text(encoding="utf-8"))):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    body = node.body
                    doc = bool(body) and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str)
                    n = sum(isinstance(x, ast.stmt) for x in ast.walk(node)) - 1 - int(doc)
                    for at in (node.lineno, *(d.lineno for d in node.decorator_list)):
                        counts[at] = n
            trees[file] = counts
        return trees[file].get(lineno, 0)

    def visit(file: str, name: str, unit: dict) -> None:
        cc = int(unit["complexity"])
        stmts = statements(file, int(unit["lineno"]))
        if cc < CC_LIMIT and stmts <= STMT_LIMIT:
            return
        found[f"{file}::{name}"] = {"cc": cc if cc >= CC_LIMIT else 0, "stmts": stmts if stmts > STMT_LIMIT else 0}

    for file, units in report.items():
        for unit in units:
            if unit["type"] == "class":
                # radon lists a class's methods as `method` units with `classname`; the class itself only as a container
                continue
            owner = unit.get("classname")
            name = f"{owner}.{unit['name']}" if owner else unit["name"]
            visit(file, name, unit)
            for closure in unit.get("closures", []):
                visit(file, f"{name}.{closure['name']}", closure)
    return found


def write_baseline(current: dict[str, dict[str, int]]) -> int:
    """Shrink only: an entry the code no longer violates leaves, a value only goes down. The first write records today's list."""
    if not BASELINE.exists():
        kept = dict(current)
    else:
        baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
        grown = [k for k in current if k not in baseline]
        if grown:
            print(f"complexity: refusing to add {len(grown)} new offender(s); fix them:", file=sys.stderr)
            for k in grown:
                print(f"  {k} {current[k]}", file=sys.stderr)
            return 1
        kept = {
            k: {m: min(base[m], current[k][m]) if base[m] and current[k][m] else 0 for m in ("cc", "stmts")} for k, base in baseline.items() if k in current
        }
    BASELINE.write_text(json.dumps(dict(sorted(kept.items())), indent=1) + "\n", encoding="utf-8")
    print(f"complexity: baseline -> {len(kept)} entries", file=sys.stderr)
    return 0


def check(current: dict[str, dict[str, int]]) -> list[str]:
    """-> the problems: a new offender, a grown one, a stale baseline entry."""
    baseline: dict[str, dict[str, int]] = json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.exists() else {}
    problems = []
    for key, cur in sorted(current.items()):
        if key not in baseline:
            problems.append(f"new offender {key}: cc {cur['cc'] or '<16'}, statements {cur['stmts'] or '<=50'}")
            continue
        for m, label in (("cc", "complexity"), ("stmts", "statements")):
            if cur[m] and cur[m] > baseline[key][m]:
                problems.append(f"{key} grew: {label} {baseline[key][m]} -> {cur[m]}")
    problems += [f"{key} is no longer an offender: remove it (tools/complexity_gate.py --write)" for key in sorted(baseline) if key not in current]
    return problems


def main(argv: list[str]) -> int:
    current = measure()
    if "--write" in argv:
        return write_baseline(current)
    problems = check(current)
    for p in problems:
        print(f"complexity: {p}", file=sys.stderr)
    print(f"complexity: {len(current)} offenders" + (" (failed)" if problems else ""), file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
