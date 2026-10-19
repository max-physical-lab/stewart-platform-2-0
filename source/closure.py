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
            todo.extend(getattr(node, field, ()))


@cache
def _direct(root: Path, f: str) -> tuple[str, ...]:
    """The repo files f (repo-relative, under root) imports directly."""
    tree, pkg, out = ast.parse((root / f).read_text()), Path(f).parent, []
    for node in _imported(tree):
        if isinstance(node, ast.ImportFrom):
            base = pkg
            for _ in range(node.level - 1):
                base = base.parent
            mod = ".".join([*(base.parts if node.level else ()), *(node.module or "").split(".")]).strip(".")
            names = [mod] + [f"{mod}.{a.name}" for a in node.names]
        else:
            names = [a.name for a in node.names]
        for m in names:
            for cand in (m.replace(".", "/") + ".py", m.replace(".", "/") + "/__init__.py"):
                if (root / cand).exists():
                    out.append(cand)
    return tuple(out)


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
