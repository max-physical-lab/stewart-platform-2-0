"""A test module that walks the checkout (a glob under the repo's root, `os.walk`, `git ls-files`) declares what it reads: SELECTED_BY.

source/affected.py finds a test through its imports and the files its strings name. The files a walk finds are neither, so an undeclared scan
is not selected for a change it judges: tools/ship.sh lands the change, and the scan goes red on main (#1973).

Not seen: a walk in a helper of another module (the module that calls it declares), and `iterdir` (here it lists build products and scratch
folders, no sources)."""

from __future__ import annotations

import ast
from collections.abc import Iterator

from source.affected import declared
from tests.helpers import tracked
from tests.scanfacts import scan

SELECTED_BY = ("tests/*.py",)
WALKS = {"glob", "rglob", "walk"}


def _of_the_checkout(e: ast.expr, names: set[str]) -> bool:
    """Whether a path is built from `__file__`, from a name that is, or from a module's path constant (`paths.ROOT`)."""
    return any(
        (isinstance(n, ast.Name) and (n.id == "__file__" or n.id in names))
        or (isinstance(n, ast.Attribute) and n.attr.isupper())
        for n in ast.walk(e)
    )


def _bindings(tree: ast.Module) -> Iterator[tuple[str, ast.expr]]:
    """(name, expression) of each assignment, and of each argument of a call to one of the module's own functions."""
    params = {n.name: [a.arg for a in n.args.args] for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign):
            yield from ((t.id, n.value) for t in n.targets if isinstance(t, ast.Name))
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
            yield from zip(params.get(n.func.id, ()), n.args, strict=False)


def _checkout_names(tree: ast.Module) -> set[str]:
    names = {
        a.asname or a.name
        for n in ast.walk(tree)
        if isinstance(n, ast.ImportFrom)
        for a in n.names
        if (a.asname or a.name).isupper()
    }
    pairs = list(_bindings(tree))
    while more := {name for name, value in pairs if name not in names and _of_the_checkout(value, names)}:
        names |= more
    return names


def _is_walk(n: ast.expr, names: set[str], listed: set[str]) -> bool:
    if isinstance(n, ast.List):
        return any(isinstance(e, ast.Constant) and e.value == "ls-files" for e in n.elts)
    if not isinstance(n, ast.Call):
        return False
    called = ast.unparse(n.func)
    if called in listed:
        return True
    if not isinstance(n.func, ast.Attribute) or n.func.attr not in WALKS:
        return False
    return _of_the_checkout(n.args[0] if called == "os.walk" and n.args else n.func.value, names)


def walks(tree: ast.Module) -> list[int]:
    """The lines where the module walks the checkout."""
    names = _checkout_names(tree)
    helpers = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == "tests.helpers"]
    listed = {a.asname or a.name for n in helpers for a in n.names if a.name == "tracked"} | {"helpers.tracked"}
    return sorted(n.lineno for n in ast.walk(tree) if isinstance(n, ast.expr) and _is_walk(n, names, listed))


def _undeclared(_rel: str, tree: ast.Module) -> list[int]:
    return [] if declared(tree) else walks(tree)


def test_a_test_that_walks_the_checkout_declares_what_it_reads() -> None:
    files = [f for f in tracked(".py") if f.startswith("tests/test_")]
    bad = {f: lines for f, lines in scan(__file__, files, _undeclared).items() if lines}
    assert not bad, f"add SELECTED_BY = (the globs it walks) (source/affected.py), file: lines: {bad}"


def test_the_walks_it_sees_and_the_ones_that_are_not_of_the_checkout() -> None:
    root = "from pathlib import Path\nROOT = Path(__file__).resolve().parent.parent\n"
    seen = [
        root + "HOST = ROOT / 'host'\nfiles = HOST.rglob('*.py')\n",
        root
        + "def found(src):\n    return src.glob('*.c')\ndef both(top):\n    return found(top / 'src')\nboth(ROOT)\n",
        root + "import os\nfor d in os.walk(ROOT):\n    pass\n",
        "from core import paths\nfiles = (paths.ROOT / 'tests').glob('*.py')\n",
        "def test_it():\n    from host.server import WEB\n    assert list(WEB.glob('*.html'))\n",
        "import subprocess\nsubprocess.run(['git', 'ls-files', '*.py'])\n",
        "from tests.helpers import tracked\nfiles = tracked('.py')\n",
        "from tests import helpers\nfiles = helpers.tracked('.py')\n",
    ]
    assert [len(walks(ast.parse(src))) for src in seen] == [1] * len(seen)
    others = [
        root + "def test_it(tmp_path):\n    assert not list(tmp_path.glob('*.json'))\n",
        root + "import os\ndef test_it(tmp_path):\n    assert list(os.walk(tmp_path))\n",
        "def tracked():\n    return 1\nassert tracked()\n",
    ]
    assert [walks(ast.parse(src)) for src in others] == [[]] * len(others)
