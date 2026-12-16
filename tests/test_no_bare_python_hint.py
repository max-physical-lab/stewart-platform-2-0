"""CLAUDE.md rule 1 (`python`/`python3` never bare, `uv run` always): a hint the system prints for someone to copy never starts a command with the bare
interpreter (#813: slipwatch's REMEASURE). argparse's `prog=` names the module in its usage line and is not a command to copy."""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BARE = re.compile(r"(?<!uv run )(?<![\w./-])python3? (-m |[\w./-]+\.py)")


def _skipped(tree: ast.AST) -> set[int]:
    """The ids of the nodes that are not hints: docstrings and what a `prog=` keyword or a `PROG` assignment holds."""
    skip: set[int] = set()
    for n in ast.walk(tree):
        if (
            isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and n.body
            and isinstance(n.body[0], ast.Expr)
        ):
            skip.add(id(n.body[0].value))
        if isinstance(n, ast.keyword) and n.arg == "prog":
            skip.update(id(x) for x in ast.walk(n.value))
        if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "PROG" for t in n.targets):
            skip.update(id(x) for x in ast.walk(n.value))
    return skip


def _strings(tree: ast.AST) -> list[tuple[int, str]]:
    """(line, text) of every string constant that is not a docstring or a `prog=` / `PROG` value."""
    skip = _skipped(tree)
    return [
        (n.lineno, n.value)
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in skip
    ]


def test_no_string_in_host_tells_someone_to_run_a_bare_python():
    found = []
    for path in sorted((ROOT / "host").rglob("*.py")):
        for line, text in _strings(ast.parse(path.read_text())):
            if BARE.search(text):
                found.append(f"{path.relative_to(ROOT)}:{line}: {text[:80]!r}")
    assert not found, "write `uv run python …`: " + "; ".join(found)


def test_the_guard_sees_the_one_it_was_written_for():
    assert BARE.search("python -m host.analysis.imurec level NAME") and not BARE.search(
        "uv run python -m host.analysis.imurec level NAME"
    )
