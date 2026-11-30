"""core/units.py: gravity has one definition; the models that need it import it (no literal of their own)."""

import ast
from pathlib import Path

import pytest

from core import units

ROOT = Path(__file__).resolve().parents[1]


def test_g_mm_is_g_m_in_mm():
    assert units.G_M == 9.81 and units.G_MM == 9810.0


@pytest.mark.parametrize("rel", ["balance/estimator.py", "balance/ctlkernel.py", "balance/flight.py", "balance/validate.py", "mech/model.py",
                                 "mech/dynamics.py", "host/ballcaps.py"])
def test_no_module_writes_its_own_gravity(rel):
    for node in ast.walk(ast.parse((ROOT / rel).read_text())):
        if isinstance(node, ast.Constant) and node.value in (9.81, 9810.0, 9810):
            raise AssertionError(f"{rel}:{node.lineno}: a gravity literal (core/units.py owns it)")
