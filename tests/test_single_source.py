"""Every truth has one definition.

One grep rule per row of the single-source table: which tracked files may
define the thing, and how many. KNOWN lists the duplicates still standing;
like tests/test_repo_rules.py's OVER it is exact and only shrinks: a new duplicate fails, and so
does a fixed one still listed (drop it). KNOWN is empty.
"""

from __future__ import annotations

import ast
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import cast

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("*.py", "*.js", "*.mjs", "*.sh")  # any source file may add a duplicate


@dataclass(frozen=True)
class Rule:
    pattern: str  # a line regex (Python re, per line)
    globs: tuple[str, ...]  # git ls-files pathspecs it searches
    most: int = 1  # files allowed to match
    only: tuple[str, ...] = ()  # when set: the files allowed (most of them may match)
    skip: tuple[str, ...] = ()  # path prefixes left out (tests restate values on purpose)


PY = ("*.py",)
RULES: dict[str, Rule] = {
    "TURN": Rule(r"^TURN\s*=\s*2\s*\*", PY),  # 2π/16, one crank turn; the test copy counts too
    "MM": Rule(r"^MM\s*=\s*1e-3", PY, only=("core/units.py",), skip=("tests/",)),  # m per mm: core/units.py
    "record name pattern": Rule(r"\[A-Za-z0-9_\.-\]\{0,63\}", PY, only=("core/paths.py",), skip=("tests/",)),
    "MODES": Rule(
        r"""^MODES\s*=[^"'\n]*\s*["'](idle|hold|balance|stream|move|script)["']""", PY, only=("host/contract/modereg.py",)
    ),  # (the dict's first key may be on the next line: ruff format)
    "mode sets": Rule(r"^(RUNS|TILT_MODES|TRIAL_MODES)\s*=\s*\(", PY, most=0),  # derived from MODES' flags (host/contract/modereg.py), never re-listed
    "ACTIONS": Rule(r"^ACTIONS = ", PY, only=("host/link/wiremsg.py",)),
    "const CAN": Rule(r"\bconst CAN\b", ("web/*.js", "web/*.mjs", "web/*.html"), most=0),
    "calibration_sha": Rule(r"^def sha\b", ("host/*.py",)),  # host/cal/calstore.py sha() is the one calibration hash
    "th_q/theta_of": Rule(r"^def (to_crank|to_target|th_q|theta_of)\b", PY, only=("host/rules/rigmap.py",)),  # the one rig map (host/rules/rigmap.py)
    "FIRST_SCALE": Rule(r"^FIRST_SCALE\s*=", ("host/*.py",), only=("host/safety/ladder.py",)),
    "RUNG": Rule(r"^RUNG\s*=", ("host/*.py",), only=("host/safety/ladder.py",)),
    "KFSpec()": Rule(r"KFSpec\(\)", ("host/*.py",), only=("host/session/modectx.py",)),
    "machine IPs": Rule(
        r"100\.118\.39\.104|100\.79\.106\.79", ("*.py", "*.sh", "*.mjs", "*.js", "deploy/endpoints.json"), only=("deploy/endpoints.json",), skip=("tests/",)
    ),  # tests pin the values they check
    # The dev hub's port is endpoints.json's `dev`. .claude/launch.json is allowed its literal: the preview tool reads that
    # file itself and cannot import core/paths or read endpoints.json.
    "dev port": Rule(
        r"\b8710\b",
        ("*.py", "*.sh", "*.mjs", "*.js", "deploy/endpoints.json", ".claude/launch.json"),
        most=2,
        only=("deploy/endpoints.json", ".claude/launch.json"),
        skip=("tests/",),
    ),
}

# rule -> (the step that removes the duplicates, the files that match today). Exact; only shrinks.
KNOWN: dict[str, tuple[str, set[str]]] = {}


def tracked(globs: tuple[str, ...]) -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z", "--", *globs], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [f for f in out.split("\0") if f and (ROOT / f).is_file()]


def matches(rule: Rule) -> set[str]:
    rx = re.compile(rule.pattern, re.M)
    files = [f for f in tracked(rule.globs) if not f.startswith(rule.skip)]
    return {f for f in files if rx.search((ROOT / f).read_text(errors="replace"))}


def broken(rule: Rule, hits: set[str]) -> bool:
    return len(hits) > rule.most or (bool(rule.only) and not hits <= set(rule.only))


def check(rules: dict[str, Rule], known: dict[str, tuple[str, set[str]]], hit) -> list[str]:
    errors = []
    for name, rule in rules.items():
        hits = hit(rule)
        if not broken(rule, hits):
            if name in known:
                errors.append(f"{name}: single source now ({sorted(hits)}): drop it from KNOWN")
            continue
        listed = known.get(name, ("", set()))[1]
        if hits - listed - set(rule.only):  # (the owner(s) of an `only` rule are the one allowed match)
            errors.append(f"{name}: new duplicate {sorted(hits - listed - set(rule.only))} (allowed: {rule.only or rule.most})")
        if listed - hits:
            errors.append(f"{name}: fixed {sorted(listed - hits)}: drop from KNOWN")
    errors += [f"{name}: KNOWN names no rule" for name in set(known) - set(rules)]
    return errors


def test_one_definition_each() -> None:
    errors = check(RULES, KNOWN, matches)
    assert not errors, "\n".join(errors)


def test_every_rule_finds_its_owner() -> None:
    """A pattern that matches nothing guards nothing (a typo, a rename): each rule sees at least its owner."""
    blind = [n for n, r in RULES.items() if r.most and not matches(r)]
    assert not blind, f"rules matching no file: {blind}"


def test_check_catches_new_and_fixed() -> None:
    """The mechanism itself, on fake hits: a new duplicate and a stale KNOWN entry both fail."""
    rules = {"X": Rule("x", PY), "Y": Rule("y", PY, only=("a.py",))}
    hits = {"x": {"a.py", "b.py", "c.py"}, "y": {"a.py"}}
    errs = check(rules, {"X": ("P9", {"a.py", "b.py"}), "Y": ("P9", {"a.py", "z.py"})}, lambda r: hits[r.pattern])
    assert any("X: new duplicate ['c.py']" in e for e in errs) and any("Y: single source now" in e for e in errs)
    assert not check(rules, {"X": ("P9", {"a.py", "b.py", "c.py"})}, lambda r: hits[r.pattern])


def first_known() -> dict[str, tuple[str, set[str]]]:
    """KNOWN as this file was first committed (or as it is now, before that commit exists)."""
    rel = Path(__file__).resolve().relative_to(ROOT).as_posix()
    log = subprocess.run(["git", "log", "--diff-filter=A", "--format=%H", "--", rel], cwd=ROOT, capture_output=True, text=True, check=True)
    shas = log.stdout.split()
    if not shas:
        return KNOWN
    src = subprocess.run(["git", "show", f"{shas[-1]}:{rel}"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    value = next(n.value for n in ast.parse(src).body if isinstance(n, ast.AnnAssign) and getattr(n.target, "id", "") == "KNOWN" and n.value)
    known = cast(dict[str, tuple[str, set[str]]], ast.literal_eval(value))
    return {k: (step, {RENAMED.get(f, f) for f in files}) for k, (step, files) in known.items()}


RENAMED = {"host/legs/safety.py": "host/rules/admit.py"}  # a file that moved: the same duplicate under its new name, not a new one


def test_known_only_shrinks() -> None:
    """KNOWN never gains a rule or a file over its first commit: debt is paid down, not added to."""
    first = first_known()
    grown = {k: sorted(files - first.get(k, ("", set()))[1]) for k, (_, files) in KNOWN.items()}
    grown = {k: v for k, v in grown.items() if v}
    assert not grown, f"KNOWN grew over its first commit (fix the duplicate instead): {grown}"
