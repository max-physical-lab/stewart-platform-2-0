"""Temporally correlated exploration noise: per env and action dimension a 1/f^β sequence (β 1: pink, Eberhard et al., ICLR 2023
"Pink Noise Is All You Need"; β 0: white), unit variance, drawn whole per episode (FFT of shaped Gaussian spectra, as their
`colorednoise` reference does). The policy's Gaussian keeps its mean and σ: the action is μ + σ·ε_t with ε_t this sequence instead of
i.i.d. draws, and PPO scores it by the same Gaussian density (rl/overlap.py `noise`). At equal σ, pink noise moves the action in slow
excursions of bounded amplitude, where white noise averages away under a low-passed action (rl/catchres.py "ema") and random-walks
under an integrating one ("rate").
"""

from __future__ import annotations

import numpy as np


def sequence(shape: tuple[int, ...], T: int, beta: float, rng: np.random.Generator) -> np.ndarray:
    """(*shape, T) 1/f^β noise, each sequence zero-mean and unit variance."""
    f = np.fft.rfftfreq(T)
    f[0] = f[1]
    s = f ** (-beta / 2.0)
    z = (rng.standard_normal((*shape, len(f))) + 1j * rng.standard_normal((*shape, len(f)))) * s
    x = np.fft.irfft(z, n=T, axis=-1)
    x -= x.mean(-1, keepdims=True)
    return x / np.maximum(x.std(-1, keepdims=True), 1e-12)


class Colored:
    def __init__(self, n_envs: int, dim: int, beta: float = 1.0, T: int = 512, seed: int = 0):
        self.beta, self.T = beta, T
        self.rng = np.random.default_rng(seed)
        self.buf = sequence((n_envs, dim), T, beta, self.rng)
        self.t = np.zeros(n_envs, np.int64)

    def sample(self, starts: np.ndarray) -> np.ndarray:
        """(n_envs, dim) the next ε; envs whose episode starts now (`starts`, SB3's episode starts) draw a new sequence."""
        idx = np.flatnonzero(np.asarray(starts, bool) | (self.t >= self.T))
        if len(idx):
            self.buf[idx] = sequence((len(idx), self.buf.shape[1]), self.T, self.beta, self.rng)
            self.t[idx] = 0
        out = self.buf[np.arange(len(self.t)), :, self.t]
        self.t += 1
        return out
