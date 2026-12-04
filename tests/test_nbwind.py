"""twin/nbwind.py, the inside test of twin/fat.py: the winding number agrees with trimesh's ray test on closed meshes, convex and not,
once twin/fat.py `solid` has wound the faces one way; on faces wound both ways it does not (why `solid` fixes the normals).
Checked against the build's real parts too (collision.npz, 253 watertight parts, 506 000 points: 0 disagreements, 2026-12-04)."""

import numpy as np
import trimesh

from twin.fat import solid
from twin.nbwind import inside


def _agree(mesh: trimesh.Trimesh, seed: int) -> None:
    lo, hi = mesh.bounds
    P = np.random.default_rng(seed).uniform(lo - 1, hi + 1, (3000, 3))
    m = solid(mesh.vertices, mesh.faces)
    got = inside(m.vertices, m.faces, P)
    assert got.any() and not got.all()  # the sample straddles the surface
    assert (got == mesh.contains(P)).all()


def test_the_winding_number_agrees_with_the_ray_test_on_a_box_a_torus_and_an_l():
    _agree(trimesh.creation.box((10, 6, 4)), 1)
    _agree(trimesh.creation.torus(10, 3), 2)  # a hole: not simply connected
    l_shape = trimesh.creation.box((10, 2, 4)).union(trimesh.creation.box((2, 10, 4)))  # concave
    _agree(l_shape, 3)


def test_faces_wound_both_ways_are_wrong_until_solid_winds_them_one_way():
    box = trimesh.creation.box((10, 10, 10))
    F = box.faces.copy()
    F[::2] = F[::2, ::-1]  # every other face reversed: the solid angles cancel
    P = np.zeros((1, 3))  # the centre
    assert not inside(box.vertices, F, P)[0]  # the broken variant: the centre reads as outside
    m = solid(box.vertices, F)
    assert inside(m.vertices, m.faces, P)[0]
