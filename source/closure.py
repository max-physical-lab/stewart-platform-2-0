"""The repo modules a file imports, transitively, by reading their source (any
depth of the code: a function's local import counts), and a hash of files."""

from __future__ import annotations

import ast
import hashlib
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _imported(tree):
    """Every import statement in a module, at any depth of its statements (an import is always one)."""
    todo = list(tree.body)
    while todo:
        node = todo.pop()
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            yield node
        for field in ("body", "orelse", "finalbody", "handlers", "cases"):
            todo.extend(
                getattr(node, field, ())
            )  # (c) statement nodes differ in their fields (Try: handlers; Match: cases)


def named(node, pkg) -> list[str]:
    """The dotted modules an import statement in a file of package `pkg` (a PurePath) names: `from a import b` names a and a.b
    (b may be a module); a relative import resolves against pkg."""
    if isinstance(node, ast.ImportFrom):
        base = pkg
        for _ in range(node.level - 1):
            base = base.parent
        mod = ".".join([*(base.parts if node.level else ()), *(node.module or "").split(".")]).strip(".")
        return [mod] + [f"{mod}.{a.name}" for a in node.names]
    return [a.name for a in node.names]


def direct(root: Path, f: str) -> tuple[str, ...]:
    """The repo files f (repo-relative, under root) imports directly, read now (tools/migration_gate.py reads a tree that changes under it)."""
    tree, pkg, out = ast.parse((root / f).read_text()), Path(f).parent, []
    for node in _imported(tree):
        for m in named(node, pkg):
            for cand in (m.replace(".", "/") + ".py", m.replace(".", "/") + "/__init__.py"):
                if (root / cand).exists():
                    out.append(cand)
    return tuple(out)


_direct = cache(direct)  # (imports() reads each file once per process)


def imports(roots) -> set[str]:
    """The repo files `roots` (repo-relative) import, and themselves, transitively."""
    seen, todo = set(), list(roots)
    while todo:
        f = todo.pop()
        if f in seen or not (ROOT / f).exists():
            continue
        seen.add(f)
        todo.extend(_direct(ROOT, f))
    return seen


def relative(path) -> str:
    """A file's repo-relative path (str, as imports() takes and gives)."""
    return Path(path).resolve().relative_to(ROOT).as_posix()


def fingerprint(files) -> str:
    """A hash of these repo files' names and contents (16 hex)."""
    h = hashlib.sha256()
    for f in files:
        p = ROOT / f
        if not p.exists():
            raise FileNotFoundError(f"{f}: missing (run `npm run assets`?)")
        h.update(f.encode())
        h.update(p.read_bytes())
    return h.hexdigest()[:16]


class _Strip(ast.NodeTransformer):
    """The tree without what cannot change what the code does: docstrings, annotations of parameters, returns and
    locals (a class body's field annotations stay: a dataclass or NamedTuple is made of them)."""

    def __init__(self):
        self.fields: set[int] = set()

    @staticmethod
    def _doc(node):
        b = node.body
        if (
            b
            and isinstance(b[0], ast.Expr)
            and isinstance(b[0].value, ast.Constant)
            and isinstance(b[0].value.value, str)
        ):
            node.body = b[1:] or [ast.Pass()]

    def visit_Module(self, node):
        self._doc(node)
        return self.generic_visit(node)

    def visit_ClassDef(self, node):
        self._doc(node)
        self.fields |= {id(n) for n in node.body if isinstance(n, ast.AnnAssign)}
        return self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef):
        self._doc(node)
        a = node.args
        for arg in (*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg):
            if arg is not None:
                arg.annotation = None
        node.returns = None
        return self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef):
        return self.visit_FunctionDef(node)

    def visit_AnnAssign(self, node):
        if id(node) in self.fields:
            return self.generic_visit(node)
        value = self.visit(node.value) if node.value is not None else None
        return ast.Assign(targets=[node.target], value=value, lineno=0) if value is not None else ast.Pass()


def code_fingerprint(files) -> str:
    """fingerprint() of the code itself: these repo files' names and syntax trees without docstrings and annotations
    (_Strip), so a comment, a layout change, a docstring or a type annotation leaves it as it was and any change
    to what the code does does not. For a key that says "made by this code" (twin/tessellation.py collision_stamp)."""
    h = hashlib.sha256()
    for f in files:
        p = ROOT / f
        if not p.exists():
            raise FileNotFoundError(f"{f}: missing (run `npm run assets`?)")
        h.update(f.encode())
        h.update(ast.dump(_Strip().visit(ast.parse(p.read_text()))).encode())
    return h.hexdigest()[:16]
