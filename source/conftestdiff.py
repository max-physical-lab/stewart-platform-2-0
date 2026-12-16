"""What a change to tests/conftest.py reaches (source/affected.py): the fixtures it changed, or every test.

conftest.py was GLOBAL: any edit selected all ~380 test files (a 3 h run on felix, 11-30). Most edits touch one fixture, which reaches
only the tests that take it. Its top-level definitions are compared by AST (formatting and comments do not count):
  - a fixture, a helper or a constant whose definition differs (added or removed too) is changed, and so is every definition that
    names a changed one (to a fixed point: a fixture calling a changed helper, a fixture taking a changed fixture);
  - module-level code (imports, the environment loop, any statement that is not a def, a class or a plain assignment), a pytest hook
    (pytest_*) or an autouse fixture among the changed: every test (None) — they act on every test without being named.
`changed(old, new)` -> the changed fixtures' names, or None for every test (a file added or removed too)."""

from __future__ import annotations

import ast

MODULE = "<module>"


def _defs(tree: ast.Module) -> dict[str, ast.stmt | list[str]]:
    """Top-level name -> its definition; MODULE -> the dumps of every other statement, in order."""
    out: dict[str, ast.stmt | list[str]] = {}
    rest: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out[node.name] = node
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and all(
            isinstance(t, ast.Name) for t in (node.targets if isinstance(node, ast.Assign) else [node.target])
        ):
            for t in node.targets if isinstance(node, ast.Assign) else [node.target]:
                if isinstance(t, ast.Name):  # the guard above: every target is a Name
                    out[t.id] = node
        elif not (
            isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
        ):  # (the module's docstring: no effect)
            rest.append(ast.dump(node))
    out[MODULE] = rest
    return out


def _fixture(node) -> tuple[bool, bool]:
    """(is a fixture, is autouse)."""
    decorators = node.decorator_list if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else []
    decs = [ast.unparse(d) for d in decorators]
    fx = [d for d in decs if "fixture" in d]
    return bool(fx), any("autouse=True" in d for d in fx)


def changed(old: str | None, new: str | None) -> set[str] | None:
    if old is None or new is None:
        return None
    a, b = _defs(ast.parse(old)), _defs(ast.parse(new))
    if a[MODULE] != b[MODULE]:
        return None
    dump = lambda d, k: None if k not in d else ast.dump(d[k])
    diff = {k for k in (a.keys() | b.keys()) - {MODULE} if dump(a, k) != dump(b, k)}
    names = {
        k: {n.id for n in ast.walk(v) if isinstance(n, ast.Name)}
        | {x.arg for x in ast.walk(v) if isinstance(x, ast.arg)}
        for k, v in b.items()
        if k != MODULE and isinstance(v, ast.AST)
    }
    grew = True
    while grew:  # a definition that names a changed one is changed
        more = {k for k, ns in names.items() if k not in diff and ns & diff}
        grew, diff = bool(more), diff | more
    for k in diff:
        node = b.get(k, a.get(k))
        fx, auto = _fixture(node)
        if k.startswith("pytest_") or auto:
            return None
    return {k for k in diff if _fixture(b.get(k, a.get(k)))[0]}
