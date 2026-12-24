"""The Python type gate: basedpyright as pyproject configures it, and the strict-typing ratchet (#160) over the paths listed in
[tool.basedpyright] strict.

One basedpyright run judges both (#920: two side by side were each a whole program, 3 GB together):
  - the files the change can break (--scope; with --all the whole repo): no type error;
  - every listed path whose pass is not stored under its current key (tools/strict_cache.py, #498): still strict-clean
    (0 errors, 0 warnings). Listed paths are strict by the config itself, so the one run is strict for them and basic for the rest.
Then a second, smaller run: every candidate (a changed .py, or with --all every tracked .py, that no listed path covers) is NOT
strict-clean. A candidate that passes strict has to be listed, so the list keeps every module that can be strict.

The list only grows by convention; this gate checks the two facts that make growth safe. No suppressions are added.

    uv run python -I tools/strict_gate.py [--all] [FILE ...] [--scope FILE ...]      (tools/lint.sh passes both)
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(
    0, str(ROOT)
)  # `python -I tools/strict_gate.py` puts neither the script's folder nor the cwd on sys.path

from tools import strict_cache

# repo folders that are not Python source (basedpyright excludes them too: pyproject [tool.basedpyright] exclude)
NOT_SOURCE = ("firmware/", "web/", "cad/", "design/out/", "docs/", "typings/", ".claude/")
# a type or pyright comment (an ignore, a mode line, a function's type comment) can hide a diagnostic or type a parameter
SUPPRESSION = re.compile(r"#\s*(type|pyright)\s*:")


def listed(cfg: dict) -> list[str]:
    return list(cfg["tool"]["basedpyright"]["strict"])


def covered(path: str, strict: list[str]) -> bool:
    return any(path == s or path.startswith(s.rstrip("/") + "/") for s in strict)


def _judged_parameters(node: ast.FunctionDef | ast.AsyncFunctionDef, method: bool) -> list[ast.arg]:
    """The parameters strict judges: a method's first one is inferred (self, cls), unless the method is a staticmethod."""
    a = node.args
    positional = [*a.posonlyargs, *a.args]
    if method and not any(isinstance(d, ast.Name) and d.id == "staticmethod" for d in node.decorator_list):
        positional = positional[1:]
    return [*positional, *a.kwonlyargs, *(p for p in (a.vararg, a.kwarg) if p is not None)]


def certainly_not_strict(source: str) -> bool:
    """True when the file cannot be strict-clean, so the candidate check need not run basedpyright on it (#473 lane B, 2026-12-07).

    A def with a parameter that has no annotation is a strict error (reportMissingParameterType), except `_` and a method's first
    parameter (inferred). Conservative: a file with a type or pyright comment, or that does not parse, returns False (checked).
    Measured against basedpyright strict: unannotated parameters, default values, *args, keyword-only, methods' other parameters,
    nested defs and base-class overrides all report; `_`, annotated methods and a fully annotated module do not.
    """
    if SUPPRESSION.search(source):
        return False
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return False
    methods = {
        id(f)
        for c in ast.walk(tree)
        if isinstance(c, ast.ClassDef)
        for f in c.body
        if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    defs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    return any(p.annotation is None and p.arg != "_" for n in defs for p in _judged_parameters(n, id(n) in methods))


def tracked_python() -> list[str]:
    out = subprocess.run(["git", "ls-files", "--", "*.py"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [f for f in out.splitlines() if not f.startswith(NOT_SOURCE)]


def check(strict: list[str], targets: list[str], cfg: dict) -> dict[str, list[str]]:
    """basedpyright over `targets` (none: the whole project) with `strict` as the strict set; -> {file: [messages]} for each file that
    fails: an error anywhere, or a warning in a strict file."""
    base = {k: v for k, v in cfg["tool"]["basedpyright"].items() if k not in ("strict", "typeCheckingMode")}
    # A per-run file in ROOT (relative paths in the config resolve against ROOT): two lint runs at once must not share a name (#473).
    with tempfile.NamedTemporaryFile(
        "w", dir=ROOT, prefix="pyrightconfig.strict.", suffix=".tmp.json", encoding="utf-8"
    ) as cfgfile:
        cfgfile.write(json.dumps({**base, "typeCheckingMode": "basic", "strict": strict}, indent=2))
        cfgfile.flush()
        proc = subprocess.run(
            ["uv", "run", "basedpyright", "-p", cfgfile.name, "--outputjson", *targets],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )  # the file is removed when the block exits, on every path
    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError:
        sys.exit(f"strict: basedpyright gave no JSON report (exit {proc.returncode}):\n{proc.stderr[-2000:]}")
    if proc.returncode not in (0, 1):  # a config or internal error: its report judges nothing
        sys.exit(f"strict: basedpyright failed (exit {proc.returncode}):\n{proc.stderr[-2000:]}")
    hits: dict[str, list[str]] = {}
    for d in report.get("generalDiagnostics", []):
        f = Path(d["file"]).resolve().relative_to(ROOT).as_posix()
        if d["severity"] == "error" or (d["severity"] == "warning" and covered(f, strict)):
            hits.setdefault(f, []).append(
                f"{d['range']['start']['line'] + 1}: {d['message'].splitlines()[0]} ({d.get('rule', 'syntax')})"
            )
    return hits


def report(hits: dict[str, list[str]], what: str, most: int) -> bool:
    for f, msgs in sorted(hits.items()):
        print(f"strict: {f} {what} ({len(msgs)}):", file=sys.stderr)
        for m in msgs[:most]:
            print(f"  {m}", file=sys.stderr)
    return bool(hits)


def stale_listed(strict: list[str]) -> tuple[bool, dict[str, str | None], list[str]]:
    """The listed paths the run must check: a path with a stored pass under its current key is not one (tools/strict_cache.py: its
    closure, the config, the lock, the stubs and the checker are unchanged). -> (a listed path is missing, the keys, the paths)."""
    existing = [p for p in strict if (ROOT / p).exists()]
    missing = [p for p in strict if p not in existing]
    if missing:
        print(f"strict: listed but missing: {missing}", file=sys.stderr)
    keys = strict_cache.keys(existing)
    todo = strict_cache.stale(keys)
    print(
        f"strict: {len(existing) - len(todo)} of {len(existing)} listed paths unchanged since their pass, not checked",
        file=sys.stderr,
    )
    return bool(missing), keys, todo


def check_types(strict: list[str], scope: list[str], cfg: dict, everything: bool = False) -> bool:
    """The one run: `scope` (`everything`: the whole project) has no type error, and every listed path exists and stays strict-clean.
    -> True when it fails."""
    missing, keys, todo = stale_listed(strict)
    targets = [] if everything else sorted({*scope, *todo})
    hits = check(strict, targets, cfg) if everything or targets else {}
    # basedpyright reports files: a listed directory passed only when no file under it has a hit
    strict_cache.store(keys, [p for p in todo if not any(covered(f, [p]) for f in hits)])
    listed_hits = {f: m for f, m in hits.items() if covered(f, strict)}
    failed = report(listed_hits, "is listed but not strict-clean", 5)
    return missing | failed | report({f: m for f, m in hits.items() if f not in listed_hits}, "has type errors", 50)


def check_candidates(candidates: list[str], cfg: dict) -> bool:
    """2: a candidate that passes strict must be listed. -> True when one does."""
    if not candidates:
        return False
    hits = check(candidates, candidates, cfg)
    clean = [f for f in candidates if f not in hits]
    for f in clean:
        print(f"strict: {f} passes strict with 0 diagnostics: add it to [tool.basedpyright] strict", file=sys.stderr)
    return bool(clean)


def main(argv: list[str]) -> int:
    all_files = "--all" in argv
    cut = argv.index("--scope") if "--scope" in argv else len(argv)
    changed, scope = [a for a in argv[:cut] if a != "--all"], argv[cut + 1 :]
    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    strict = listed(cfg)
    pool = tracked_python() if all_files else [f for f in changed if f.endswith(".py") and (ROOT / f).is_file()]
    candidates = sorted({f for f in pool if not covered(f, strict) and not f.startswith(NOT_SOURCE)})
    checked = [f for f in candidates if not certainly_not_strict((ROOT / f).read_text(encoding="utf-8"))]
    failed = check_types(strict, scope, cfg, all_files)
    failed |= check_candidates(
        checked, cfg
    )  # after it, not beside it: the peak is the larger of the two, not their sum
    print(
        f"strict: {len(strict)} listed paths, {len(checked)} of {len(candidates)} candidates checked"
        + (" (failed)" if failed else ""),
        file=sys.stderr,
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
