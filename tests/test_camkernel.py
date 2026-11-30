"""balance/camkernel.py: Camera.project, diameter, point and backproject in numba against the numpy written out here (the
reference: the camera model of balance/camera.py's docstring, step by step), on balls all over the image above plates tilted
every way: the same pixel, diameter and points, bit for bit on this Mac's numpy (tests/floatcmp.py; elsewhere a forward-error
bound: the iteration contracts, so a few ulp of the pixel's scale). A strided plate normal (a C-ordered rotation's column) sums
in another order than a contiguous one, and R.T @ is numpy's dgemv (an fma chain) on a C-ordered R: both layouts are checked."""

import numpy as np

from balance.camera import Camera
from balance.kin import pose_rotation
from tests.floatcmp import EPS, same


def _unit(v):
    return v / np.linalg.norm(v)


def _pixel_of(cam, d):
    z = d @ cam.dir
    return np.array([cam.cx + cam.f * (d @ cam.right) / z, cam.cy - cam.f * (d @ cam.up) / z])


def _project(cam, p, R, iters=20):
    d = _unit(p - cam.eye)
    for _ in range(iters):
        nxt = _unit(p - cam.eye - cam._shift(d, R))
        if np.linalg.norm(nxt - d) < 1e-12:
            break
        d = nxt
    return _pixel_of(cam, d)


def _backproject(cam, px, R, x, height):
    d = cam.ray_of(px)
    q = cam.eye + cam._shift(d, R)  # a point on the ray past both slabs
    nz = R[:, 2]
    lam = (cam.plate_top + height - nz @ (q - x)) / (nz @ d)
    return R.T @ (q + lam * d - x)


def _diameter(cam, p, R, radius, px):
    d = cam.ray_of(px)
    dist = np.linalg.norm(p - cam.eye - cam._shift(d, R))
    sa, c = min(radius / dist, 1.0), d @ cam.dir
    return float(2 * cam.f * sa / np.sqrt(c * c - sa * sa))


def _point(cam, px, diam, radius, R):
    d = cam.ray_of(px)
    return cam.eye + cam._shift(d, R) + cam.distance(px, diam, radius) * d


def test_the_kernels_pixel_and_diameter_are_numpys(rig_json):
    cam, rng = Camera(rig_json), np.random.default_rng(7)
    got, ref = [], []
    for _ in range(3000):
        roll, pitch = rng.uniform(-15, 15, 2)
        R = pose_rotation(roll, pitch, rng.uniform(-20, 20))
        R = R if len(got) % 2 else np.asfortranarray(R)  # its column strided (the plant's) or not
        p = cam.center + np.array([*rng.uniform(-120, 120, 2), cam.plate_top + rng.uniform(5, 400)])
        px, x = _project(cam, p, R), cam.center + rng.uniform(-30, 30, 3)
        d = _diameter(cam, p, R, 20.0, px)
        got.append([*cam.project(p, R), cam.diameter(p, R, 20.0, px), *cam.point(px, d, 20.0, R),
                    *cam.backproject(px, R, x, 20.0)])
        ref.append([*px, d, *_point(cam, px, d, 20.0, R), *_backproject(cam, px, R, x, 20.0)])
    got, ref = np.array(got), np.array(ref)
    assert np.isfinite(ref).all()
    same(got, ref, 64 * EPS * (np.abs(ref) + cam.w), "pixel")


def test_a_shifted_camera_moves_every_pixel_by_its_offset(rig_json):
    """Camera.shifted moves the principal point: a point's pixel moves by the offset and backprojects to the same place."""
    cam, pp = Camera(rig_json), np.array([3.5, -2.0])
    sh = cam.shifted(pp)
    R, p = pose_rotation(4.0, -3.0, 10.0), cam.center + np.array([20.0, -15.0, cam.plate_top + 60.0])
    px, spx = cam.project(p, R), sh.project(p, R)
    assert np.allclose(spx - px, pp, atol=1e-9)
    assert np.allclose(sh.backproject(spx, R, cam.center, 60.0), cam.backproject(px, R, cam.center, 60.0), atol=1e-9)
    assert np.allclose(sh.K[:2, 2], [cam.cx + pp[0], cam.cy + pp[1]]) and cam.cx == cam.w / 2
