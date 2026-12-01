"""core/units.py: gravity has one definition; no production module writes its own literal (every package module is scanned, as
tests/test_imports.py enumerates them)."""

import ast

import pytest

from core import units
from tests.test_imports import ROOT, modules


def test_g_mm_is_g_m_in_mm():
    assert units.G_M == 9.81 and units.G_MM == 9810.0


def _source(name: str):
    path = ROOT / (name.replace(".", "/") + ".py")
    return path if path.is_file() else ROOT / name.replace(".", "/") / "__init__.py"


@pytest.mark.parametrize("name", [n for n in modules() if _source(n).relative_to(ROOT).as_posix() != "core/units.py"])
def test_no_module_writes_its_own_gravity(name):
    rel = _source(name).relative_to(ROOT).as_posix()
    for node in ast.walk(ast.parse(_source(name).read_text())):
        if isinstance(node, ast.Constant) and node.value in (9.81, 9810.0, 9810):
            raise AssertionError(f"{rel}:{node.lineno}: a gravity literal (core/units.py owns it)")
