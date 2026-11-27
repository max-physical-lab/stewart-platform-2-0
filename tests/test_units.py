"""host/units.py: the shared gravity constants equal the closure files' own definitions (drift fails here).

balance/estimator.py and balance/ctlkernel.py are in the 155-file closure and cannot import host/units.py, so their
G_MM literals are read from the AST instead of imported (no heavy import, no edit to the closure files).
"""

import ast
from pathlib import Path

from host import units
from host.camtilt import G_MM as CAMTILT_G_MM
from host.ballcaps import G as BALLCAPS_G

ROOT = Path(__file__).resolve().parents[1]


def _module_constant(rel: str, name: str) -> float:
    tree = ast.parse((ROOT / rel).read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            value = node.value
            assert isinstance(value, ast.Constant), f"{rel}:{name} is not a literal"
            return float(value.value)
    raise AssertionError(f"{rel} defines no {name}")


def test_g_mm_matches_the_closure_definitions():
    assert units.G_MM == _module_constant("balance/estimator.py", "G_MM") == 9810.0
    assert units.G_MM == _module_constant("balance/ctlkernel.py", "G_MM")


def test_host_modules_reexport_the_shared_constants():
    assert CAMTILT_G_MM is units.G_MM
    assert BALLCAPS_G is units.G_M == 9.81
