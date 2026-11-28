"""Continuous motions as offsets (N × 6) about a centre, in whichever space they are given in (pose: mm, deg; θ: deg per leg).

Each starts and ends at rest on the centre: a smoothstep fade of `ramp` s at both ends.
  wave    per axis a sum of `mix` sines at f, f·φ, f·φ², … (φ the golden ratio: never in step), random phases, peak `amp`
  brown   Brownian noise (1/f², rl/colored.py) low-passed at `fc` Hz (bounded speed), scaled to peak `amp`
  chirp   per axis a sine sweeping f0 -> f1 Hz, peak `amp`
  load    a file: {"dt": s, "theta" | "pose": [[6] …]} (continuous) or {"points": [[6] …], "space": "theta" | "pose"} (discrete)"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from scipy import signal

from rl.colored import sequence

PHI = (1 + 5**0.5) / 2


def fade(n: int, dt: float, ramp: float) -> np.ndarray:
    """(n,) 0 -> 1 -> 0, smoothstep over `ramp` s at each end."""
    t = np.arange(n) * dt
    u = np.clip(np.minimum(t, t[-1] - t) / ramp, 0.0, 1.0) if ramp > 0 else np.ones(n)
    return u * u * (3 - 2 * u)


def _peak(x: np.ndarray, amp: np.ndarray) -> np.ndarray:
    m = np.abs(x).max(0)
    return x / np.where(m > 0, m, 1.0) * amp


def wave(T: float, dt: float, amp, hz, mix: int = 1, seed: int = 0, ramp: float = 2.0) -> np.ndarray:
    rng, n = np.random.default_rng(seed), int(round(T / dt)) + 1
    t, amp, hz = np.arange(n) * dt, np.broadcast_to(np.asarray(amp, float), 6), np.broadcast_to(np.asarray(hz, float), 6)
    x = np.zeros((n, 6))
    for k in range(mix):
        x += np.sin(2 * np.pi * (hz * PHI**k)[None] * t[:, None] + rng.uniform(0, 2 * np.pi, 6)[None]) / PHI**k
    return _peak(x, amp) * fade(n, dt, ramp)[:, None]


def brown(T: float, dt: float, amp, fc: float = 0.5, seed: int = 0, ramp: float = 2.0) -> np.ndarray:
    n = int(round(T / dt)) + 1
    x = sequence((6,), n, 2.0, np.random.default_rng(seed)).T
    x = signal.sosfiltfilt(signal.butter(2, fc, fs=1 / dt, output="sos"), x, axis=0)
    w = fade(n, dt, ramp)[:, None]
    return _peak((x - x.mean(0)) * w, np.broadcast_to(np.asarray(amp, float), 6))


def chirp(T: float, dt: float, amp, f0: float, f1: float, ramp: float = 2.0) -> np.ndarray:
    n = int(round(T / dt)) + 1
    s = signal.chirp(np.arange(n) * dt, f0, T, f1, method="linear", phi=-90)
    return np.broadcast_to(np.asarray(amp, float), 6)[None] * (s * fade(n, dt, ramp))[:, None]


def load(path: Path) -> dict:
    """A motion file: {"dt", "theta" | "pose"} or {"points", "space"}; the arrays as (n, 6)."""
    d = json.loads(Path(path).read_text())
    for k in ("theta", "pose", "points"):
        if k in d:
            a = np.asarray(d[k], float)
            if a.ndim != 2 or a.shape[1] != 6:
                raise ValueError(f"{path}: {k} must be n × 6, got {a.shape}")
            d[k] = a
    return d
