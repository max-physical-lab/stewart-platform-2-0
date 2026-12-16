"""core/durable.py is hw-console's hwc.ops.durable (its behavior is tested there, in hw-console's own durable tests). Here:
test_one_atomic_replace_implementation: no production module of this repo renames over a file (every atomic write goes through the one
writer), and core.durable is that writer, not a copy of it."""

import ast
from pathlib import Path

import pytest

from core import durable

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("*.py",)  # the scan reads every production module: any Python change can add a rename over a file
RENAME_ATTRS = {"rename", "renames"}  # Path.rename, os.rename, os.renames: any receiver
OS_MOVES = {"replace", "rename", "renames"}  # the os functions that rename over a file
SHUTIL_MOVES = {"move"}


def _production_files():
    """Every production .py of the checkout: no tests, no hidden (.claude, .git) or virtual-env directories."""
    for p in sorted(ROOT.rglob("*.py")):
        rel = p.relative_to(ROOT)
        if any(part.startswith(".") or part in ("tests", "node_modules") for part in rel.parts):
            continue
        yield rel


def _bindings(tree: ast.AST):
    """What the module binds: `import os as o` -> o is os; `from os import replace as r` -> r is os.replace; `from os import *` -> the
    names os/shutil move with, bare. Returns (module aliases, from-imported names, star-imported modules)."""
    modules, names, stars = (
        {"os": "os", "shutil": "shutil"},
        {},
        set(),
    )  # (the bare names count even unimported: getattr(os, ...))
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.name in ("os", "shutil"):
                    modules[a.asname or a.name] = a.name
        elif isinstance(n, ast.ImportFrom) and n.module in ("os", "shutil"):
            for a in n.names:
                if a.name == "*":
                    stars.add(n.module)
                else:
                    names[a.asname or a.name] = (n.module, a.name)
    return modules, names, stars


def _is_move(module: str, attr: str) -> bool:
    return (module == "os" and attr in OS_MOVES) or (module == "shutil" and attr in SHUTIL_MOVES)


def _rename_calls(tree: ast.AST):
    """A rename over a file, however it is spelled: .rename/.renames on any receiver; os or shutil moves through a module alias, a
    from-import (alias included), or a star import; getattr(os|shutil, "replace"|...); Path.replace(target=...) by keyword; and a
    one-argument .replace(x) (Path.replace takes its target as the one positional; str.replace takes two). dataclasses.replace is
    excluded by its receiver. Production has no one-argument .replace call, so the rule costs nothing there."""
    modules, names, stars = _bindings(tree)
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if isinstance(f, ast.Attribute):
            recv = f.value.id if isinstance(f.value, ast.Name) else None
            if f.attr in RENAME_ATTRS:
                yield n
            elif recv in modules and _is_move(modules[recv], f.attr):
                yield n
            elif (
                f.attr == "replace"
                and recv != "dataclasses"
                and (any(k.arg == "target" for k in n.keywords) or (len(n.args) == 1 and not n.keywords))
            ):
                yield n
        elif isinstance(f, ast.Name):
            if f.id in names and _is_move(*names[f.id]):
                yield n
            elif any(f.id in OS_MOVES if m == "os" else f.id in SHUTIL_MOVES for m in stars):
                yield n
            elif f.id == "getattr" and len(n.args) == 2 and isinstance(n.args[0], ast.Name) and n.args[0].id in modules:
                name = n.args[1]
                if (
                    isinstance(name, ast.Constant)
                    and isinstance(name.value, str)
                    and _is_move(modules[n.args[0].id], name.value)
                ):
                    yield n


def test_one_atomic_replace_implementation():
    hits = []
    for rel in _production_files():
        tree = ast.parse((ROOT / rel).read_text(), str(rel))
        hits += [f"{rel.as_posix()}:{n.lineno}" for n in _rename_calls(tree)]
    assert hits == [], (
        "rename over a file in this repo (use durable.replace_file / write_file / AtomicWriter): " + ", ".join(hits)
    )


@pytest.mark.parametrize(
    "src",
    [
        "import os as o\no.replace(a, b)",
        "from os import replace as r\nr(a, b)",
        "from os import *\nreplace(a, b)",
        "import shutil as sh\nsh.move(a, b)",
        "from shutil import move\nmove(a, b)",
        "getattr(os, 'replace')(a, b)",
        "p.replace(target=q)",
        "p.replace(q)",
        "p.rename(q)",
    ],
)
def test_the_guard_catches_every_spelling_of_a_rename(src):
    assert len(list(_rename_calls(ast.parse(src)))) == 1, src


@pytest.mark.parametrize("src", ["s.replace('a', 'b')", "dataclasses.replace(obj, x=1)", "os.path.join(a, b)"])
def test_the_guard_leaves_string_and_dataclass_replace_alone(src):
    assert list(_rename_calls(ast.parse(src))) == [], src


def test_core_durable_is_hwcs_writer():
    from hwc.ops import durable as impl

    for name in durable.__all__:
        assert getattr(durable, name) is getattr(impl, name), name
    assert (
        "os.replace" not in Path(durable.__file__).read_text()
    )  # (nothing here renames: the guard above has no exemption)
