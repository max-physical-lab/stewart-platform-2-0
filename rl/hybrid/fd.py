"""Finite differences of the real env: groups of identical envs (one env's whole state copied over its group, the
step's random draws shared within a group), so a group's rows differ only by the action they are given."""

from __future__ import annotations

import numpy as np


def replicate(env, src: np.ndarray, size: int) -> None:
    """Rows src[g]·… : env row src[g] copied over rows g·size … (g + 1)·size − 1 (every per-env array of the env and
    its parts; the rows' MuJoCo model with them)."""
    B = env.num_envs
    dst = np.arange(B)
    s = np.repeat(np.asarray(src), size)
    parts = [env, env.res, env.kf, env.enc, env.ep, env.lv]
    for obj in parts:
        for name, v in vars(obj).items():
            if isinstance(v, np.ndarray) and v.ndim and v.shape[0] == B and name != "template":
                v[dst] = v[s]
    env.models_env = [env.models_env[i] for i in s]


class Tiled:
    """A Generator whose draws of shape (B, …) repeat one draw per group of `size` rows."""

    def __init__(self, rng: np.random.Generator, size: int):
        self.rng, self.size = rng, size

    def _shape(self, size):
        size = (size,) if isinstance(size, int) else tuple(size)
        return (size[0] // self.size, *size[1:])

    def uniform(self, low=0.0, high=1.0, size=None):
        if size is None:
            return self.rng.uniform(low, high)
        return np.repeat(self.rng.uniform(low, high, self._shape(size)), self.size, axis=0)

    def standard_normal(self, size=None):
        if size is None:
            return self.rng.standard_normal()
        return np.repeat(self.rng.standard_normal(self._shape(size)), self.size, axis=0)
