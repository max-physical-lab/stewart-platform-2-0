"""Random rays from home for the wall tests (tests/test_wall.py, tests/test_stream_chain.py): directions uniform
on the error ball's measure, a degree weighted by what it turns a part at ρ."""

import math

import numpy as np

from space.error import ERR

RHO = ERR["rho"] * math.pi / 180  # mm per degree at the error ball's radius


def rays(n: int, seed: int) -> np.ndarray:
    """n directions uniform on the [mm, deg·RHO] sphere, in pose units."""
    g = np.random.default_rng(seed).standard_normal((n, 6))
    g /= np.linalg.norm(g, axis=1, keepdims=True)
    g[:, 3:] /= RHO
    return g


