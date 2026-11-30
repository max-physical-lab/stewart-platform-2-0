import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from build123d import Box, Location

from core.rot import rot
from twin.mass import combine, solid_props
from twin.materials import density, materials

I3 = (np.eye(3), np.zeros(3))


def box_tensor(a, b, c, vol):
    return vol / 12 * np.diag([b * b + c * c, a * a + c * c, a * a + b * b])


def test_box_props_include_products_of_inertia():
    # rotated off its principal axes: the tensor is R·diag·Rᵀ, signs included
    shape = (Location((5, -3, 2), (0, 0, 30)) * Box(10, 20, 30)).solid().wrapped
    vol, c, inertia = solid_props(shape)
    assert abs(vol - 6000) < 1e-6 and np.allclose(c, [5, -3, 2])
    r = rot([0, 0, 1], np.radians(30))
    assert np.allclose(inertia, r @ box_tensor(10, 20, 30, 6000) @ r.T, rtol=1e-9)


def test_combine_two_boxes_parallel_axis():
    vol, c, inertia = solid_props(Box(10, 10, 10).solid().wrapped)
    d = np.array([30.0, 0, 40])  # off-axis: exercises the -m·d⊗d products
    body = combine([(vol, c, inertia, 1.0, I3), (vol, c, inertia, 1.0, (np.eye(3), d))])
    m1 = 1000 * 1e-6  # 1000 mm³ at 1 g/cm³ = 1 g
    assert abs(body["mass"] - 2 * m1) < 1e-12
    assert np.allclose(body["pos"], d / 2 * 1e-3)
    h = d / 2 * 1e-3  # each cube sits h from the common center of mass
    own = m1 * 100 / 6 * 1e-6  # one cube's central inertia, kg·m²
    want = 2 * (own * np.eye(3) + m1 * ((h @ h) * np.eye(3) - np.outer(h, h)))
    assert np.allclose(body["inertia"], want, rtol=1e-9, atol=1e-18)
    assert body["inertia"][0, 2] < 0


def test_combine_rotates_into_body_frame():
    vol, c, inertia = solid_props(Box(10, 20, 30).solid().wrapped)
    r = rot([1, 0, 0], np.pi / 2)  # y <-> z
    body = combine([(vol, c, inertia, density("metal"), (r, np.zeros(3)))])
    # extents become x=10, y=30, z=20; mm⁵·g/cm³ -> kg·m² is 1e-12
    k = 6000 / 12 * density("metal") * 1e-12
    assert np.allclose(body["inertia"], np.diag([1300, 500, 1000]) * k, atol=1e-15)


def test_density_by_finish():
    # twin/materials.py, which twin/massmodel.py weighs with too: matte = print × fill
    assert density("matte") == pytest.approx(materials()["print"]["density"] * materials()["print"]["fill"])
    assert materials()["print"]["fill"] == 0.5  # the parts' infill (user, 2026-10-17)
    assert density("rod") == 2.7 and density("metal") == 7.85 and density("clear") == 1.19
    with pytest.raises(ValueError, match="no density"):
        density("motor")  # drive parts are not weighed


def test_the_materials_table_loads_without_occt():
    # twin/massmodel.py and the design workers import it in fresh processes: OCP costs ~6 s there
    code = "import sys, twin.materials, twin.massmodel; assert 'OCP' not in sys.modules, 'OCP'"
    subprocess.run([sys.executable, "-c", code], check=True, cwd=Path(__file__).resolve().parent.parent)
