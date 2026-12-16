"""What every class of every module says about its bases and its `self` (the mixin ratchets of tests/test_repo_rules.py).

A pure function of one module's text, so tests/scanfacts.py caches it by the module's content: the ratchets judge the whole repo on every
run, and the run parses only the modules that changed since the cache was written."""

from __future__ import annotations

import ast
from collections.abc import Iterable
from typing import Any

from tests.scanfacts import scan


def _base_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Subscript):
        return _base_name(node.value)
    return None


def _own_names(cls: ast.ClassDef) -> set[str]:
    """What a class defines itself: its methods, its class-level names, and the attributes its __init__ sets. A TYPE_CHECKING declaration is
    not a definition: it reads as one to the type checker, not at run time."""
    own = set()
    for node in cls.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            own.add(node.name)
            if node.name == "__init__":
                own |= {
                    t.attr
                    for n in ast.walk(node)
                    if isinstance(n, (ast.Assign, ast.AnnAssign))
                    for t in _targets(n)
                    if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self"
                }
        elif isinstance(node, ast.Assign):
            own |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            own.add(node.target.id)
    return own


def _targets(n: ast.Assign | ast.AnnAssign) -> list[ast.expr]:
    return list(n.targets) if isinstance(n, ast.Assign) else [n.target]


def _self_reads(cls: ast.ClassDef) -> set[str]:
    return {
        n.attr
        for n in ast.walk(cls)
        if isinstance(n, ast.Attribute)
        and isinstance(n.value, ast.Name)
        and n.value.id == "self"
        and isinstance(n.ctx, ast.Load)
    }


def _heads(rel: str, tree: ast.Module) -> list[dict[str, Any]]:
    """Per class, in ast.walk order: its name and its base names."""
    return [
        {"name": node.name, "bases": [_base_name(b) for b in node.bases]}
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef)
    ]


def _bodies(rel: str, tree: ast.Module) -> list[dict[str, Any]]:
    """Per class, in ast.walk order: its name and base names, whether it defines __init__, the `self.<attr>` it reads and what it defines."""
    return [
        {
            "name": node.name,
            "bases": [_base_name(b) for b in node.bases],
            "has_init": any(isinstance(n, ast.FunctionDef) and n.name == "__init__" for n in node.body),
            "reads": sorted(_self_reads(node)),
            "own": sorted(_own_names(node)),
        }
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef)
    ]


def class_heads(files: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
    """{file: its classes' names and bases} for these files."""
    return scan(__file__, files, _heads)


def class_bodies(files: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
    """{file: its classes' facts} for these files: what the mixin-in-disguise ratchet reads."""
    return scan(__file__, files, _bodies)
