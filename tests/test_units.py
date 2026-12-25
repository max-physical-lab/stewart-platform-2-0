"""core/units.py: gravity, in metres and in millimetres."""

from core import units


def test_g_mm_is_g_m_in_mm():
    assert units.G_M == 9.81 and units.G_MM == 9810.0
