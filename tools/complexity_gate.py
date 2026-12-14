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

The same gate holds the net-line budget per zone (#1028): host/ and tests/ may not grow faster than BUDGET_PER_DAY. Lines now must be at most the
zone's lines at the newest commit that is WINDOW_DAYS old, plus WINDOW_DAYS days of budget. So a feature day fits, unused budget is gone
after WINDOW_DAYS days (no hoarding), and lines deleted are budget for the next WINDOW_DAYS days: past the budget, delete (dead code, a second
implementation, a test that repeats another) before adding. Nothing is stored: the history is the state, so there is no file a commit could raise.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
import tempfile
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "tools" / "complexity_baseline.json"
CC_LIMIT = 16  # the offence is cyclomatic complexity >= 16
STMT_LIMIT = 50  # ... or more than 50 statements (pylint/ruff max-statements' default)
ZONES = {"host": "host/", "tests": "tests/"}  # zone -> path prefix; physical lines of its .py/.mjs/.js files (JSON, fixtures and npz are data)
ZONE_SUFFIXES = (".py", ".mjs", ".js")
# Half of last week's pace (2026-12-07..12-14, `git diff --shortstat` over py/mjs/js: host +14,078 = 2,011/day, tests +25,661 = 3,666/day), the
# coordinator's ruling of 2026-12-14: the goal is to halve the growth first; lower the budget again at each weekly review (data: tools/debtreport.py).
BUDGET_PER_DAY = {"host": 1000, "tests": 1800}
WINDOW_DAYS = 2
# The window never reaches back before the gate existed, or the first run would judge the week before it (drop this line after 2026-12-16).
ADOPTED = datetime(2026, 12, 14, 5, 40, tzinfo=UTC)
NOT_SOURCE = ("firmware/", "web/", "cad/", "design/out/", "docs/", "typings/", ".claude/")


def tracked_python() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", "*.py"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    return [f for f in out.splitlines() if not f.startswith(NOT_SOURCE)]


def _statements(file: str) -> dict[int, int]:
    """{line of a def (and of its decorators): statements in it} for one file: nested ones included, its docstring not: a measure ruff format
    cannot change, unlike physical lines (a call it wraps over three lines is still one statement). pylint's and ruff's max-statements (PLR0915)."""
    counts: dict[int, int] = {}
    for node in ast.walk(ast.parse((ROOT / file).read_text(encoding="utf-8"))):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            doc = bool(body) and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str)
            n = sum(isinstance(x, ast.stmt) for x in ast.walk(node)) - 1 - int(doc)
            for at in (node.lineno, *(d.lineno for d in node.decorator_list)):
                counts[at] = n
    return counts


def _offenders(file: str, units: list[dict]) -> dict[str, dict[str, int]]:
    """{qualname: {"cc", "stmts"}} for each function of one file over a limit (0 when that one is under): a pure function of the file's text."""
    found: dict[str, dict[str, int]] = {}
    stmts_at = _statements(file)

    def visit(name: str, unit: dict) -> None:
        cc = int(unit["complexity"])
        stmts = stmts_at.get(int(unit["lineno"]), 0)
        if cc < CC_LIMIT and stmts <= STMT_LIMIT:
            return
        found[name] = {"cc": cc if cc >= CC_LIMIT else 0, "stmts": stmts if stmts > STMT_LIMIT else 0}

    for unit in units:
        if unit["type"] == "class":
            # radon lists a class's methods as `method` units with `classname`; the class itself only as a container
            continue
        owner = unit.get("classname")
        name = f"{owner}.{unit['name']}" if owner else unit["name"]
        visit(name, unit)
        for closure in unit.get("closures", []):
            visit(f"{name}.{closure['name']}", closure)
    return found


def _zone_of(path: str) -> str | None:
    return next((z for z, prefix in ZONES.items() if path.startswith(prefix) and path.endswith(ZONE_SUFFIXES)), None)


def zone_lines() -> dict[str, int]:
    """-> {zone: physical lines of its py/mjs/js files} in the working tree (tracked or new, not deleted)."""
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    lines = dict.fromkeys(ZONES, 0)
    for f in out.splitlines():
        zone = _zone_of(f)
        if zone and (ROOT / f).is_file():
            lines[zone] += (ROOT / f).read_bytes().count(b"\n")
    return lines


def zone_lines_at(rev: str) -> dict[str, int]:
    """-> the same count at a commit, read from its blobs (one `git cat-file --batch`)."""
    tree = subprocess.run(["git", "ls-tree", "-r", "-z", rev, "--", *ZONES.values()], cwd=ROOT, capture_output=True, check=True).stdout.decode()
    blobs = []
    for rec in filter(None, tree.split("\0")):
        meta, _, path = rec.partition("\t")
        zone = _zone_of(path)
        if zone:
            blobs.append((zone, meta.split()[2]))
    raw = subprocess.run(
        ["git", "cat-file", "--batch"], cwd=ROOT, input="".join(f"{sha}\n" for _, sha in blobs).encode(), capture_output=True, check=True
    ).stdout
    lines = dict.fromkeys(ZONES, 0)
    at = 0
    for zone, _ in blobs:
        end = raw.index(b"\n", at)
        size = int(raw[at:end].split()[2])
        lines[zone] += raw[end + 1 : end + 1 + size].count(b"\n")
        at = end + 1 + size + 1
    return lines


def window_base(now: datetime) -> tuple[str, str] | None:
    """-> (commit, its date) of the newest commit on origin/main (else HEAD) that is WINDOW_DAYS old, never older than ADOPTED; None when the
    history has none (a shallow clone)."""
    since = max(now - timedelta(days=WINDOW_DAYS), ADOPTED).isoformat()
    for ref in ("origin/main", "HEAD"):
        proc = subprocess.run(["git", "log", "-1", f"--before={since}", "--format=%H %cs", ref], cwd=ROOT, capture_output=True, text=True)
        if proc.returncode == 0 and proc.stdout.strip():
            sha, day = proc.stdout.split()
            return sha, day
    return None


def check_zones(lines: dict[str, int], base: dict[str, int], at: str) -> list[str]:
    """-> one problem per zone whose lines are over the window's base plus WINDOW_DAYS days of budget."""
    problems = []
    for zone, n in lines.items():
        cap = base[zone] + WINDOW_DAYS * BUDGET_PER_DAY[zone]
        if n > cap:
            problems.append(
                f"zone {zone}/ is {n - cap:,} lines over its budget ({n:,} lines; {base[zone]:,} at {at} + {WINDOW_DAYS} days x {BUDGET_PER_DAY[zone]:,}): "
                "delete dead code, a second implementation or a repeated test before adding (#1028)"
            )
        else:
            print(f"complexity: zone {zone}/ {n:,} lines, {cap - n:,} of budget left (base {base[zone]:,} at {at})", file=sys.stderr)
    return problems


def zone_problems() -> list[str]:
    base = window_base(datetime.now(UTC))
    if base is None:
        print("complexity: zone budget not judged: no commit old enough in this clone's history (shallow?)", file=sys.stderr)
        return []
    return check_zones(zone_lines(), zone_lines_at(base[0]), f"{base[0][:8]} {base[1]}")


def _cache_path() -> Path:
    """This machine's cache of per-file results, keyed by what a result is a function of: radon's version and this file's code."""
    key = hashlib.sha256(f"{metadata.version('radon')} {Path(__file__).read_bytes().decode()}".encode()).hexdigest()[:16]
    return Path(os.environ.get("SP2_COMPLEXITY_CACHE") or Path.home() / ".cache" / "sp2-complexity") / f"{key}.json"


def _load(path: Path) -> dict[str, dict[str, dict[str, int]]]:
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        return {}


def _store(path: Path, fresh: dict[str, dict[str, dict[str, int]]]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        for old in path.parent.glob("*.json"):  # (another radon or gate code: dead)
            old.unlink(missing_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(fresh, fh)
        os.replace(tmp, path)
    except OSError:
        pass  # (a read-only home: the next run is cold)


def _radon(todo: list[str]) -> dict[str, list[dict]]:
    proc = subprocess.run([sys.executable, "-I", "-m", "radon", "cc", "-j", "-s", *todo], cwd=ROOT, capture_output=True, text=True)
    if proc.returncode != 0 or not proc.stdout.strip():
        sys.exit(f"complexity: radon failed (exit {proc.returncode}): {proc.stderr[-2000:]}")
    return json.loads(proc.stdout)


def measure() -> dict[str, dict[str, int]]:
    """-> {"file::qualname": {"cc": .., "stmts": ..}} for every function over a limit (0 when that one is under). Radon and the statement
    count run only on the files whose bytes were not measured before (a result is a function of one file's text): a one-file change costs
    one file, and the answer is the cold run's."""
    files = [f for f in tracked_python() if (ROOT / f).is_file()]  # (a tracked file deleted in the tree has no offender)
    shas = {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest()[:20] for f in files}
    path = _cache_path()
    cached = _load(path)
    todo = [f for f in files if shas[f] not in cached]
    report = _radon(todo) if todo else {}
    for f in todo:
        cached[shas[f]] = _offenders(f, report.get(f, []))
    fresh = {shas[f]: cached[shas[f]] for f in files}  # (a file's old text leaves the cache)
    if fresh != cached or not path.is_file():
        _store(path, fresh)
    return {f"{f}::{name}": v for f in files for name, v in fresh[shas[f]].items()}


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
    problems = check(current) + zone_problems()
    for p in problems:
        print(f"complexity: {p}", file=sys.stderr)
    print(f"complexity: {len(current)} offenders, {len(ZONES)} zones" + (" (failed)" if problems else ""), file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
