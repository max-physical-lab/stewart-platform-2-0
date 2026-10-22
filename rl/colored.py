"""Temporally colored exploration noise (Eberhard et al. 2023, "Pink noise is all you need"): per env and action
dimension a unit-variance Gaussian sequence with power ∝ 1/f^β (β = 1: pink; 0: white), generated a chunk at a
time by FFT (Timmer & König 1995) and restarted at an episode's end. The action's marginal stays N(mean, σ²), so
PPO's log-probabilities and ratio are unchanged; only successive samples correlate (less energy spent shaking
the drives at 100 Hz, more on the slow moves that carry the ball).
"""

from __future__ import annotations

import numpy as np


def powerlaw(rng: np.random.Generator, shape: tuple, n: int, beta: float) -> np.ndarray:
    """(*shape, n) unit-variance Gaussian sequences with PSD ∝ f^−β (the DC bin zeroed)."""
    f = np.fft.rfftfreq(n)
    s = np.zeros_like(f)
    s[1:] = f[1:] ** (-beta / 2)
    spec = (rng.standard_normal((*shape, len(f))) + 1j * rng.standard_normal((*shape, len(f)))) * s
    if n % 2 == 0:
        spec[..., -1] = spec[..., -1].real * np.sqrt(2)  # the Nyquist bin is real
    x = np.fft.irfft(spec, n)
    return x / x.std(axis=-1, keepdims=True)


class Colored:
    """next() -> (envs, dim) the noise of this step; reset(idx) restarts those envs' sequences."""

    def __init__(self, envs: int, dim: int, beta: float = 1.0, chunk: int = 1024, seed: int = 0):
        self.rng, self.beta, self.chunk = np.random.default_rng(seed), beta, chunk
        self.buf = powerlaw(self.rng, (envs, dim), chunk, beta)
        self.t = np.zeros(envs, np.int64)

    def next(self) -> np.ndarray:
        over = np.flatnonzero(self.t >= self.chunk)
        if len(over):
            self.reset(over)
        out = self.buf[np.arange(len(self.t)), :, self.t]
        self.t += 1
        return out

    def reset(self, idx) -> None:
        idx = np.asarray(idx)
        if len(idx):
            self.buf[idx] = powerlaw(self.rng, (len(idx), self.buf.shape[1]), self.chunk, self.beta)
            self.t[idx] = 0
