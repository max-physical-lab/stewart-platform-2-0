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

The same gate holds the size budget of the two zones (#1028), judged against the newest commit that is WINDOW_DAYS old (the window's base): so a
feature day fits, unused budget is gone after WINDOW_DAYS days (no hoarding), and what is deleted is budget for the next WINDOW_DAYS days: past
the budget, delete (dead code, a second implementation, a test that repeats another) before adding. Nothing is stored: the history is the state,
so there is no file a commit could raise.
  - host/ is the debt throttle: its physical lines may not exceed the base's plus WINDOW_DAYS days of BUDGET_PER_DAY.
  - tests/ follows the product (coordinator's ruling of 2026-12-15, replacing a free-standing 1,800 lines a day): its STATEMENTS may not grow in the
    window by more than max(TESTS_PER_HOST x the host's statement growth in the same window, TESTS_FLOOR). A fix that adds nothing to host/ still
    carries its test (the floor); a test suite that outgrows what it tests has to delete first.
A statement is what no formatter can change (a call wrapped over three lines is one; ruff format's blank lines are none): a .py file's `ast.stmt`
nodes, and for a .mjs/.js file its code lines (not blank, not only a comment: prettier puts one statement on a line).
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
from collections.abc import Iterable, Iterator
from importlib import metadata
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "tools" / "complexity_baseline.json"
CC_LIMIT = 16  # the offence is cyclomatic complexity >= 16
STMT_LIMIT = 50  # ... or more than 50 statements (pylint/ruff max-statements' default)
ZONES = {"host": "host/", "tests": "tests/"}  # zone -> path prefix; its .py/.mjs/.js files (JSON, fixtures and npz are data)
ZONE_SUFFIXES = (".py", ".mjs", ".js")
# host/: half of last week's pace (2026-12-07..12-14, `git diff --shortstat` over py/mjs/js: host +14,078 = 2,011/day), the coordinator's ruling of
# 2026-12-14: the goal is to halve the growth first; lower the budget again at each weekly review (data: tools/debtreport.py). Physical lines.
BUDGET_PER_DAY = {"host": 1000}
WINDOW_DAYS = 2
# tests/ (statements; 2026-12-15, #1028). The 1,800 lines a day it had was half of a burst week's pace and had no cost behind it: the fix flow alone
# (the 12-10..12-15 history: 475 `Fixes #` commits, median +20 and mean +34 test lines each, host +9 and +21) asked for 2.7k lines a day.
# TESTS_PER_HOST = the tests-to-host ratio the repository holds: 124,415 / 56,472 = 2.2 lines on 2026-12-15 (2.28 on 12-06), and the 2-day growth of
# the two zones over 12-06..12-14 has a median ratio of 2.1 (tests have followed the product).
# TESTS_FLOOR = what a window of ordinary work adds to tests/ whatever host/ does. Measured over the 1,270 commits of 12-10..12-15, in statements: a
# fix commit adds a mean +26.4 to tests (median +17, p90 +67; 81 % of them touch tests and a third of those add no host line); the 1.67 other
# commits per fix add a mean +15.0 (55 % touch tests): 0.81 x 26.4 + 1.67 x 0.555 x 15.0 = 35 statements per fix. At 50 fixes a day (the rate the
# coordinator expects after the 12-13/14 rewrite burst; the measured one was 80) over WINDOW_DAYS that is 3,500. The host line budget caps host/'s
# own growth near 1,400 statements a window (R x that = 3,080), so this floor is the term that binds. 1,400 (14 statements a fix, the median fix's
# lines) was the first ruling: it left main 1,090 over on the day it was set. Re-measure with the per-commit statement deltas at the weekly review.
TESTS_PER_HOST = 2.2
TESTS_FLOOR = 3500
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


class Size(NamedTuple):
    lines: int  # physical lines
    stmts: int  # statements (the module docstring says what one is)


def _stmts(path: str, data: bytes) -> int:
    """One file's statements: a .py file's `ast.stmt` nodes, a .mjs/.js file's code lines (a .py file that does not parse is no program yet: its
    code lines too)."""
    if path.endswith(".py"):
        try:
            return sum(isinstance(n, ast.stmt) for n in ast.walk(ast.parse(data)))
        except (SyntaxError, ValueError):
            pass
    return sum(1 for line in data.decode(errors="replace").splitlines() if (s := line.strip()) and not s.startswith(("//", "/*", "*", "#")))


def _tally(files: Iterable[tuple[str, bytes]]) -> dict[str, Size]:
    sizes = dict.fromkeys(ZONES, Size(0, 0))
    for path, data in files:
        if zone := _zone_of(path):
            sizes[zone] = Size(sizes[zone].lines + data.count(b"\n"), sizes[zone].stmts + _stmts(path, data))
    return sizes


def zone_sizes() -> dict[str, Size]:
    """-> {zone: Size} of its py/mjs/js files in the working tree (tracked or new, not deleted)."""
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return _tally((f, (ROOT / f).read_bytes()) for f in out.splitlines() if _zone_of(f) and (ROOT / f).is_file())


def zone_sizes_at(rev: str) -> dict[str, Size]:
    """-> the same at a commit, read from its blobs (one `git cat-file --batch`)."""
    tree = subprocess.run(["git", "ls-tree", "-r", "-z", rev, "--", *ZONES.values()], cwd=ROOT, capture_output=True, check=True).stdout.decode()
    blobs = []
    for rec in filter(None, tree.split("\0")):
        meta, _, path = rec.partition("\t")
        if _zone_of(path):
            blobs.append((path, meta.split()[2]))
    raw = subprocess.run(
        ["git", "cat-file", "--batch"], cwd=ROOT, input="".join(f"{sha}\n" for _, sha in blobs).encode(), capture_output=True, check=True
    ).stdout

    def contents() -> Iterator[tuple[str, bytes]]:
        at = 0
        for path, _ in blobs:
            end = raw.index(b"\n", at)
            size = int(raw[at:end].split()[2])
            yield path, raw[end + 1 : end + 1 + size]
            at = end + 1 + size + 1

    return _tally(contents())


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


def tests_allowance(now: dict[str, Size], base: dict[str, Size]) -> int:
    """The statements tests/ may have grown by in the window: TESTS_PER_HOST x what host/ grew by in it, and at least TESTS_FLOOR."""
    return max(round(TESTS_PER_HOST * max(now["host"].stmts - base["host"].stmts, 0)), TESTS_FLOOR)


def budget_left(now: dict[str, Size], base: dict[str, Size]) -> dict[str, int]:
    """-> what each zone may still add in the window (negative: over it): host/ in lines, tests/ in statements."""
    return {
        "host": base["host"].lines + WINDOW_DAYS * BUDGET_PER_DAY["host"] - now["host"].lines,
        "tests": tests_allowance(now, base) - (now["tests"].stmts - base["tests"].stmts),
    }


def check_zones(now: dict[str, Size], base: dict[str, Size], at: str) -> list[str]:
    """-> one problem per zone over its budget in the window that began at the base commit (`at`: its name and date)."""
    left, problems = budget_left(now, base), []
    if left["host"] < 0:
        problems.append(
            f"zone host/ is {-left['host']:,} lines over its budget ({now['host'].lines:,} lines; {base['host'].lines:,} at {at} + {WINDOW_DAYS} days x "
            f"{BUDGET_PER_DAY['host']:,}): delete dead code or a second implementation before adding (#1028)"
        )
    else:
        print(f"complexity: zone host/ {now['host'].lines:,} lines, {left['host']:,} of budget left (base {base['host'].lines:,} at {at})", file=sys.stderr)
    grew, host_grew = now["tests"].stmts - base["tests"].stmts, now["host"].stmts - base["host"].stmts
    if left["tests"] < 0:
        problems.append(
            f"zone tests/ is {-left['tests']:,} statements over its allowance (grew {grew:,} statements since {at}; allowed max({TESTS_PER_HOST} x host/'s "
            f"{host_grew:,}, {TESTS_FLOOR:,}) = {tests_allowance(now, base):,}): delete a test that repeats another, or merge a hand-written stand-in into "
            "the shared kit, before adding (#1028)"
        )
    else:
        print(f"complexity: zone tests/ {now['tests'].stmts:,} statements, grew {grew:,}, {left['tests']:,} of allowance left (base at {at})", file=sys.stderr)
    return problems


def zone_problems() -> list[str]:
    base = window_base(datetime.now(UTC))
    if base is None:
        print("complexity: zone budget not judged: no commit old enough in this clone's history (shallow?)", file=sys.stderr)
        return []
    return check_zones(zone_sizes(), zone_sizes_at(base[0]), f"{base[0][:8]} {base[1]}")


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
