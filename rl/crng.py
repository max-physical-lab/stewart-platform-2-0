"""Counter-based random numbers: a pure function of (key, counter), so any backend (numba now, JAX later) draws
the same numbers in any order and in parallel, with no generator state to carry or split.

splitmix64's finalizer over key ⊕ counter·φ (φ = 2⁶⁴/golden ratio) gives 64 well-mixed bits; uniform takes the top
53. normal: Box–Muller on the uniforms at 2·counter and 2·counter + 1 (the cosine branch).
"""

from __future__ import annotations

import math

import numba
import numpy as np

from source.jitcache import fresh

fresh(__file__)

PHI = np.uint64(0x9E3779B97F4A7C15)
M1, M2 = np.uint64(0xBF58476D1CE4E5B9), np.uint64(0x94D049BB133111EB)


@numba.njit(cache=True, inline="always")
def bits(key, counter):
    z = np.uint64(key) ^ (np.uint64(counter) * PHI)
    z = (z ^ (z >> np.uint64(30))) * M1
    z = (z ^ (z >> np.uint64(27))) * M2
    return z ^ (z >> np.uint64(31))


@numba.njit(cache=True, inline="always")
def uniform(key, counter):
    """(0, 1)."""
    return (float(bits(key, counter) >> np.uint64(11)) + 0.5) * (1.0 / 9007199254740992.0)


@numba.njit(cache=True, inline="always")
def normal(key, counter):
    u1, u2 = uniform(key, 2 * counter), uniform(key, 2 * counter + 1)
    return math.sqrt(-2.0 * math.log(u1)) * math.cos(2.0 * math.pi * u2)


@numba.njit(cache=True, parallel=True)
def normals(keys, start, steps, width, out):
    """out (n, steps, width): normal(keys[i], (start + s)·width + j)."""
    for i in numba.prange(keys.shape[0]):
        for s in range(steps):
            for j in range(width):
                out[i, s, j] = normal(keys[i], (start + s) * width + j)
    return out
