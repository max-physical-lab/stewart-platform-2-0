"""A ratchet on the three-argument `getattr(obj, name, default)` in production code. A default hides an attribute that is missing (an
unknown machine kind once read as a default and was accepted), so each attribute is either set where its object is built, or the call
is one of the few where absence is legitimate: a computed name, an argparse namespace, a platform constant, a thread-local, an optional
plugin hook, an AST node whose fields differ by type. Each one left carries a `(c)` comment saying which. The counts are exact: a file
above its allowance fails (a new hidden default), and one below it fails too (lower the allowance with the code). Both only go down."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("*.py",)  # the AST scan reads every production module (source/affected.py)
PKGS = ("core", "kin", "host", "plant", "control", "evals", "space", "twin", "ident", "bench", "vision", "mech", "tools", "source")
ALLOWED = {  # file -> the (c) calls it keeps
    "core/durable.py": 1,  # F_FULLFSYNC: a macOS-only constant
    "evals/scenarios.py": 1,  # a policy from outside may have `attach`
    "host/tools/calcli.py": 1,  # argparse: `--by` exists on some subcommands only
    "host/client/cli.py": 3,  # argparse namespaces: computed dests, and `row` on subcommands without a verb
    "host/session/modes.py": 1,  # a policy from outside may have `see`
    "source/closure.py": 1,  # AST statement nodes differ in their fields
    "source/imported.py": 1,  # builtin modules have no `__file__`
    "space/collide.py": 1,  # a thread-local, unset until its first query
}


def _counts() -> dict[str, int]:
    out: dict[str, int] = {}
    for pkg in PKGS:
        for p in sorted((ROOT / pkg).rglob("*.py")):
            rel = p.relative_to(ROOT).as_posix()
            if {".venv", "node_modules", "tests"} & set(p.parts):
                continue
            tree = ast.parse(p.read_text(encoding="utf-8"), rel)
            n = sum(
                1
                for node in ast.walk(tree)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr" and len(node.args) == 3
            )
            if n:
                out[rel] = n
    return out


def test_getattr_defaults_only_go_down():
    counts = _counts()
    more = {f: (n, ALLOWED.get(f, 0)) for f, n in counts.items() if n > ALLOWED.get(f, 0)}
    less = {f: (counts.get(f, 0), n) for f, n in ALLOWED.items() if counts.get(f, 0) < n}
    assert not more, f"new three-argument getattr (set the attribute where the object is built): {more}"
    assert not less, f"lower the allowance in ALLOWED to the new counts: {less}"
