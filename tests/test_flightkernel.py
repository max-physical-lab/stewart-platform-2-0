"""host/flightkernel.py: a plan's surface in one compiled call is the per-substep path bit for bit (the same
compiled arithmetic, on any platform), and both are the numpy propagation they replaced (BLAS sums aside)."""

import math
from types import SimpleNamespace
from typing import Any

import numpy as np

from balance.ball import BALLS
from catching.traj import Path
from host.flight import SUB, Flight, PlanSurface


def _numpy(f, x, P, t0, t1, bounces, landed):
    """host/flight.py _propagate as it was (numpy, BLAS's F·P·Fᵀ)."""
    s, q, g = f.spec, f.spec.accel ** 2, np.array([0.0, 0, -9810.0])

    def acc(v):
        return g - f.c * math.sqrt(v.dot(v)) * v

    while t0 < t1 - 1e-12:
        h = min(SUB, t1 - t0)
        p, v = x[:3], x[3:]
        k1 = acc(v)
        k2 = acc(v + h / 2 * k1)
        k3 = acc(v + h / 2 * k2)
        k4 = acc(v + h * k3)
        p = p + h * v + h * h / 6 * (k1 + k2 + k3)
        v = v + h / 6 * (k1 + 2 * k2 + 2 * k3 + k4)
        F = np.eye(6)
        F[:3, 3:] = h * np.eye(3)
        P = F @ P @ F.T
        P[:3, :3] += q * h ** 3 / 3 * np.eye(3)
        P[:3, 3:] += q * h ** 2 / 2 * np.eye(3)
        P[3:, :3] += q * h ** 2 / 2 * np.eye(3)
        P[3:, 3:] += q * h * np.eye(3)
        t0 += h
        zs, vs = f.surface(t0)
        if landed:
            p[2], v[2] = zs + f.r, vs
            P[2, :], P[:, 2], P[5, :], P[:, 5] = 0, 0, 0, 0
            P[2, 2], P[5, 5] = 0.25, 100.0
        elif p[2] - f.r <= zs and v[2] < vs:
            rel = vs - v[2]
            p[2] = zs + f.r
            if f.e * rel < s.seat:
                landed, v[2] = True, vs
            else:
                v[2] = vs + f.e * rel
                P[5, :] *= -f.e
                P[:, 5] *= -f.e
                P[5, 5] += (s.e_sigma * rel) ** 2 + s.bounce_v ** 2
                P[2, 2] += s.bounce_z ** 2
            bounces += 1
        x = np.concatenate([p, v])
    return x, P, bounces, landed


def _mode(rng, t0: float, no_path: bool = False):
    path = None
    if not no_path:
        path = Path(float(rng.uniform(-20, 40)), t0 - rng.uniform(0, 0.2))
        for _ in range(int(rng.integers(0, 6))):
            path.to(path.t + float(rng.uniform(0.005, 0.15)), tuple(rng.uniform([-20, -400, -5000], [60, 400, 5000])))
    m = SimpleNamespace(path=path, z_off=float(rng.uniform(80, 120)))
    m._surface = lambda t: (-np.inf, 0.0) if m.path is None else (m.z_off + m.path.at(t), m.path.at(t, 1))
    return m


def test_the_plan_kernel_is_the_per_substep_path_and_the_numpy_one():
    rng = np.random.default_rng(5)
    bounced = 0
    cam: Any = None  # (the camera is a frame's: not read here)
    for n in range(400):
        t0 = float(rng.uniform(0, 2))
        m = _mode(rng, t0, no_path=n % 37 == 0)
        packed, plain = Flight(cam, BALLS["golf"], PlanSurface(m)), Flight(cam, BALLS["golf"], m._surface)
        z = (m.z_off + m.path.at(t0) if m.path else 100.0) + float(rng.uniform(-5, 300))
        x = np.array([*rng.uniform(-50, 50, 2), z, *rng.uniform(-500, 500, 2), rng.uniform(-4000, 1000)])
        A = rng.normal(size=(6, 6)) * 10 ** rng.uniform(-1, 3)
        P = A @ A.T
        t1 = t0 + float(rng.uniform(0, 0.3))
        landed = bool(n % 5 == 0)
        a = packed._propagate(x, P, t0, t1, 0, landed)
        b = plain._propagate(x, P, t0, t1, 0, landed)
        np.testing.assert_array_equal(a[0], b[0])
        np.testing.assert_array_equal(a[1], b[1])
        assert a[2:] == b[2:]
        c = _numpy(plain, x.copy(), P.copy(), t0, t1, 0, landed)
        assert a[2:] == c[2:]
        np.testing.assert_allclose(a[0], c[0], rtol=1e-12, atol=1e-9)
        np.testing.assert_allclose(a[1], c[1], rtol=1e-9, atol=1e-9 * np.abs(c[1]).max())
        bounced += a[2] > 0
    assert bounced > 20, bounced  # the contacts were exercised
