import numpy as np
from build123d import Axis, Box, Cylinder, Location

from twin.features import cylinder_axes


def test_cylinder_axis_located_and_grouped():
    # Box with a through hole along X at (y=5, z=7): one coaxial group.
    body = Box(40, 20, 20) - Location((0, 5, 7)) * Cylinder(3, 60).rotate(Axis.Y, 90)
    groups = cylinder_axes(body.solid())
    assert len(groups) == 1
    g = groups[0]
    np.testing.assert_allclose(g["dir"], [1, 0, 0], atol=1e-12)
    np.testing.assert_allclose(g["foot"][1:], [5, 7], atol=1e-9)
    assert g["radii"] == [3.0]


def test_separate_parallel_axes_stay_separate():
    body = Box(40, 20, 20)
    for y in (-5, 5):
        body -= Location((0, y, 0)) * Cylinder(2, 60).rotate(Axis.Y, 90)
    assert len(cylinder_axes(body.solid())) == 2
