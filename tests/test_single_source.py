"""Goal 6 of the unification (docs/unify-plan/10 §10.1 X1): every truth has one definition.

One grep rule per row of the single-source table (docs/unify-plan/02): which tracked files may
define the thing, and how many. KNOWN lists today's duplicates with the step that removes them;
like tests/test_repo_rules.py's OVER it is exact and only shrinks: a new duplicate fails, and so
does a fixed one still listed (drop it). At M6 KNOWN is {}.
"""

from __future__ import annotations

import ast
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("*.py", "*.js", "*.mjs", "*.sh", "lab")  # any source file may add a duplicate


@dataclass(frozen=True)
class Rule:
    pattern: str  # a line regex (Python re, per line)
    globs: tuple[str, ...]  # git ls-files pathspecs it searches
    most: int = 1  # files allowed to match
    only: tuple[str, ...] = ()  # when set: the owner(s), the files allowed (most of them may match); KNOWN lists the others
    skip: tuple[str, ...] = ()  # path prefixes left out (tests restate values on purpose)


PY = ("*.py",)
RULES: dict[str, Rule] = {
    "TURN": Rule(r"^TURN\s*=\s*2\s*\*", PY, only=("host/calib.py",)),  # 2π/16, one crank turn; 03 F13 counts the test copy too
    "MODES": Rule(r"""^MODES\s*=.*["'](idle|hold|balance|stream|move|script)["']""", PY, only=("host/modereg.py",)),
    "ACTIONS": Rule(r'^ACTIONS = \("enable"', PY, only=("host/wiremsg.py",)),
    "const CAN": Rule(r"\bconst CAN\b", ("web/*.js", "web/*.mjs", "web/*.html"), most=0),
    "calibration_sha": Rule(r"^def calibration_sha\b", PY),
    "th_q/theta_of": Rule(r"^def (th_q|theta_of)\b", PY),
    "marker 0.75": Rule(r"marker\s*=\s*0\.75 \*", PY),
    "glide lambda": Rule(r"lambda sp: plan_path", ("host/*.py",), only=("host/modectx.py",)),
    "KFSpec()": Rule(r"KFSpec\(\)", ("host/*.py",), only=("host/modectx.py",)),
    "FIRST_SCALE": Rule(r"^FIRST_SCALE\s*=", ("host/*.py",), only=("host/ladder.py",)),
    "RUNG": Rule(r"^RUNG\s*=", ("host/*.py",), only=("host/ladder.py",)),
    "machine IPs": Rule(r"100\.118\.39\.104|100\.79\.106\.79", ("*.py", "*.sh", "*.mjs", "*.js", "lab"),
                        only=("deploy/endpoints.json",), skip=("tests/",)),  # 07 P4.1c: tests pin the values they check
}

# rule -> (the step that removes the duplicates, the files that match today besides the rule's owner). Exact; only shrinks.
KNOWN: dict[str, tuple[str, set[str]]] = {
    "TURN": ("P0 (host/calib.py)", {"host/emu/rig.py", "host/rezero.py", "ident/boardhome.py", "tests/test_g474c_app.py"}),
    "MODES": ("P1.4", {"host/realframe.py", "host/realsession.py", "host/trial.py"}),
    "const CAN": ("P1.8", {"web/control/power.js", "web/zmove/main.js"}),
    "calibration_sha": ("P4.3b", {"host/legs/run.py", "host/realrecord.py"}),
    "th_q/theta_of": ("P3.1", {"host/legs/safety.py", "ident/boardcal.py", "ident/boardrun.py"}),
    "marker 0.75": ("P3.1", {"ident/boardcal.py", "vision/backing.py", "vision/camd.py", "vision/target.py"}),
    "KFSpec()": ("P5.1 real half (realsession); host/modes.py's default is in the signed closure: stamp day",
                 {"host/modes.py", "host/realsession.py"}),
    "machine IPs": ("P4.1b/P4.1c", {"host/server.py", "ident/boardrun.py", "ident/skipwatch.py", "tools/felix-lib.sh",
                                    "tools/pgperf.mjs", "tools/where.sh", "vision/camd.py"}),
}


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
        listed, hits = known.get(name, ("", set()))[1], hits - set(rule.only)  # KNOWN: the files besides the owner
        if hits - listed:
            errors.append(f"{name}: new duplicate {sorted(hits - listed)} (allowed: {rule.only or rule.most})")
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
    return ast.literal_eval(value)


def test_known_only_shrinks() -> None:
    """KNOWN never gains a rule or a file over its first commit: debt is paid down, not added to."""
    first = first_known()
    grown = {k: sorted(files - first.get(k, ("", set()))[1]) for k, (_, files) in KNOWN.items()}
    grown = {k: v for k, v in grown.items() if v}
    assert not grown, f"KNOWN grew over its first commit (fix the duplicate instead): {grown}"
