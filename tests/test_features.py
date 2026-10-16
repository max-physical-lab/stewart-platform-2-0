from build123d import Axis, Box, Cylinder, Location, Sphere

from twin.features import cylinder_axes, sphere_centers


def test_cylinder_axis_located_and_grouped():
    # Box with a through hole along X at (y=5, z=7): one coaxial group.
    body = Box(40, 20, 20) - Location((0, 5, 7)) * Cylinder(3, 60).rotate(Axis.Y, 90)
    groups = cylinder_axes(body.solid())
    assert len(groups) == 1
    g = groups[0]
    assert g["dir"] == [1.0, 0.0, 0.0]
    assert abs(g["foot"][1] - 5) < 1e-6 and abs(g["foot"][2] - 7) < 1e-6
    assert g["radii"] == [3.0]


def test_sphere_center():
    s = Location((1, 2, 3)) * Sphere(4)
    (c,) = sphere_centers(s.solid())
    assert c["center"] == [1.0, 2.0, 3.0] and c["radius"] == 4.0
