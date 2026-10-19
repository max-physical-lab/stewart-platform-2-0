"""balance/camkernel.py: Camera.project and Camera.diameter in numba against their numpy (project_py,
diameter_py), on balls all over the image above plates tilted every way: the same pixel and diameter, bit for bit on this Mac's numpy (tests/floatcmp.py;
elsewhere a forward-error bound: the iteration contracts, so a few ulp of the pixel's scale). A strided
plate normal (a C-ordered rotation's column) sums in another order than a contiguous one: both are checked."""

import numpy as np

from balance.camera import Camera
from balance.kin import pose_rotation
from tests.floatcmp import EPS, same


def test_the_kernels_pixel_and_diameter_are_numpys(rig_json):
    cam, rng = Camera(rig_json), np.random.default_rng(7)
    got, ref = [], []
    for _ in range(3000):
        roll, pitch = rng.uniform(-15, 15, 2)
        R = pose_rotation(roll, pitch, rng.uniform(-20, 20))
        R = R if len(got) % 2 else np.asfortranarray(R)  # its column strided (the plant's) or not
        p = cam.center + np.array([*rng.uniform(-120, 120, 2), cam.plate_top + rng.uniform(5, 400)])
        px = cam.project_py(p, R)
        got.append([*cam.project(p, R), cam.diameter(p, R, 20.0, px)])
        ref.append([*px, cam.diameter_py(p, R, 20.0, px)])
    got, ref = np.array(got), np.array(ref)
    assert np.isfinite(ref).all()
    same(got, ref, 64 * EPS * (np.abs(ref) + cam.w), "pixel")
