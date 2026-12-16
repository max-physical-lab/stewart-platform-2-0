"""A ratchet on the three-argument `getattr(obj, name, default)` in production code. A default hides an attribute that is missing (an
unknown machine kind once read as a default and was accepted), so each attribute is either set where its object is built, or the call
is one of the few where absence is legitimate: a computed name, an argparse namespace, a platform constant, a thread-local, an optional
plugin hook, an AST node whose fields differ by type. Each one left carries a `(c)` comment saying which. The counts are exact: a file
above its allowance fails (a new hidden default), and one below it fails too (lower the allowance with the code). Both only go down."""

from __future__ import annotations

import ast
from pathlib import Path

from tests.scanfacts import scan

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("*.py",)  # the AST scan reads every production module (source/affected.py)
PKGS = (
    "core",
    "kin",
    "host",
    "plant",
    "control",
    "evals",
    "space",
    "twin",
    "ident",
    "bench",
    "vision",
    "mech",
    "tools",
    "source",
)
ALLOWED = {  # file -> the (c) calls it keeps
    "evals/scenarios.py": 1,  # a policy from outside may have `attach`
    "host/tools/calcli.py": 1,  # argparse: `--by` exists on some subcommands only
    "source/closure.py": 1,  # AST statement nodes differ in their fields
    "source/imported.py": 1,  # builtin modules have no `__file__`
}


def _getattr_calls(rel: str, tree: ast.Module) -> list[int]:
    """The lines of the three-argument getattr calls in one module (a pure function of its text: tests/scanfacts.py caches it by content)."""
    return [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "getattr"
        and len(node.args) == 3
    ]


def _counts() -> dict[str, list[int]]:
    files = [
        p.relative_to(ROOT).as_posix()
        for pkg in PKGS
        for p in sorted((ROOT / pkg).rglob("*.py"))
        if not ({".venv", "node_modules", "tests"} & set(p.parts))
    ]
    return {rel: lines for rel, lines in scan(__file__, files, _getattr_calls, data=("ALLOWED",)).items() if lines}


def test_getattr_defaults_only_go_down():
    counts = _counts()
    more = {
        f"{f}:{','.join(map(str, lines))}": f"{len(lines)} calls, allowed {ALLOWED.get(f, 0)}"
        for f, lines in counts.items()
        if len(lines) > ALLOWED.get(f, 0)
    }
    less = {f: (len(counts.get(f, [])), n) for f, n in ALLOWED.items() if len(counts.get(f, [])) < n}
    assert not more, (
        f"a new three-argument getattr(obj, name, default) hides a missing attribute: set the attribute where the object is built, or if absence is "
        f"legitimate add `# (c) why` on the call and raise ALLOWED in tests/test_getattr_ratchet.py: {more}"
    )
    assert not less, (
        f"lower the allowance in ALLOWED (tests/test_getattr_ratchet.py) to the new counts, (now, allowed): {less}"
    )
