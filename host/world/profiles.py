"""The time shapes of the world's disturbances (host/world/disturb.py): a unit
series s(t) sampled every K plant steps, held between (plant/external.py),
that a magnitude and a direction make a force, a torque or the base's
acceleration. Each is deterministic in its parameters (and its seed).

- tap: a half sine over `ms`, normalized so Σ s·K·dt = 1 exactly: the
  magnitude is the impulse (N·s; N·m·s; m/s for the base).
- push: a smoothstep rise over `rise` s, `hold` s at 1, the same fall:
  the magnitude is the level (N; N·m; m/s²). rise 0: a step load.
- sine: sin(2π f t) for `T` s, its ends faded over min(T/10, 0.5 s) (a
  sudden start is a tap of its own): the magnitude is the amplitude.
- chirp: a logarithmic sweep f0 → f1 over `T` s, phase continuous, ends
  faded over 5 %: the magnitude is the amplitude (the chirp of the battery:
  the frequency response, measured with the battery tool since removed).
- hold: a smoothstep rise over `rise` s, then the level until stopped (a hand that stays pressed).
- stream: one row, the level the page sends while it is held (host/world/disturb.py `stream`); starts at 0.
- wind: band-limited noise of rms 1 (exactly, before its fades), flat PSD in
  [lo, hi] Hz (1/(hi − lo) per Hz: the magnitude² times it is the level),
  random phases from `seed`, plus `mean` (× the rms), both faded in and out:
  the magnitude is the gusts' rms.
"""

from __future__ import annotations

import math

import numpy as np
from core.profile import smoothstep
from host.base.refused import is_number

SHAPES = ("tap", "push", "sine", "chirp", "wind", "hold", "stream")
OPEN = ("hold", "stream")  # no end of their own: held until stopped
MAX_ROWS = 60_000
MAX_T = 60.0  # s: the longest a profile runs
CHIRP_FADE = 0.05  # of T: a chirp's fades in and out


def _k(T: float, dt: float, f_max: float = 0.0) -> int:
    """Steps per row: the coarsest of 1, 2, 5, 10 with ≥ 40 rows a cycle of f_max, within MAX_ROWS."""
    for k in (10, 5, 2, 1):
        if (f_max == 0 or 1 / (f_max * k * dt) >= 40) and T / (k * dt) <= MAX_ROWS:
            return k
    raise ValueError(f"{T:g} s up to {f_max:g} Hz: more than {MAX_ROWS} rows (shorter, or slower)")


def _fade(t: np.ndarray, T: float, w: float) -> np.ndarray:
    """A raised-cosine fade in over the first w s and out over the last."""
    if w <= 0:
        return np.ones_like(t)
    a = np.clip(np.minimum(t, T - t) / w, 0, 1)
    return 0.5 - 0.5 * np.cos(np.pi * a)


def _num(p: dict, k: str, lo: float, hi: float) -> float:
    x = p.get(k)
    if not (is_number(x) and lo <= x <= hi):
        raise ValueError(f"{k} {x!r}: want a number in [{lo:g}, {hi:g}]")
    return float(x)


def series(shape: str, p: dict, dt: float) -> tuple[np.ndarray, int, float]:
    """(s per row, steps per row K, duration s) of `shape` with parameters p."""
    nyq = 1 / (40 * dt)  # Hz: the fastest sine with 40 rows a cycle at K = 1 (250 Hz at the plant's 1e-4 s)
    if shape == "tap":
        n = max(1, round(_num(p, "ms", 0.2, 50) * 1e-3 / dt))
        s = np.sin(np.pi * (np.arange(n) + 0.5) / n)
        return s / (s.sum() * dt), 1, n * dt
    if shape == "push":
        rise, hold = _num(p, "rise", 0, 5), _num(p, "hold", 0, MAX_T)
        T = 2 * rise + hold
        if T <= 0:
            raise ValueError("push: rise or hold must be > 0")
        k = _k(T, dt)
        t = (np.arange(max(1, round(T / (k * dt)))) + 0.5) * k * dt
        u = np.clip(np.minimum(t, T - t) / rise, 0, 1) if rise > 0 else np.ones_like(t)
        return smoothstep(u), k, len(t) * k * dt
    if shape == "hold":
        rise = _num(p, "rise", 0.0, 5)
        n = max(1, round(rise / dt)) if rise > 0 else 1
        u = np.clip((np.arange(n) + 1.0) / n, 0, 1)
        return smoothstep(u), 1, n * dt  # the last row (1) is held
    if shape == "stream":
        return np.zeros(1), 1, dt
    if shape == "sine":
        f, T = _num(p, "f", 0.05, nyq), _num(p, "T", 0.05, MAX_T)
        k = _k(T, dt, f)
        t = (np.arange(round(T / (k * dt))) + 0.5) * k * dt
        return np.sin(2 * np.pi * f * t) * _fade(t, T, min(T / 10, 0.5)), k, len(t) * k * dt
    if shape == "chirp":
        f0, f1, T = _num(p, "f0", 0.05, nyq), _num(p, "f1", 0.05, nyq), _num(p, "T", 0.5, MAX_T)
        k = _k(T, dt, max(f0, f1))
        t = (np.arange(round(T / (k * dt))) + 0.5) * k * dt
        phase = 2 * np.pi * f0 * t if f0 == f1 else 2 * np.pi * f0 * T / math.log(f1 / f0) * np.expm1(t / T * math.log(f1 / f0))
        return np.sin(phase) * _fade(t, T, CHIRP_FADE * T), k, len(t) * k * dt
    if shape == "wind":
        T, mean = _num(p, "T", 0.5, MAX_T), _num(p, "mean", -10, 10)
        lo, hi = _num(p, "lo", 0.01, nyq), _num(p, "hi", 0.02, nyq)
        if hi <= lo:
            raise ValueError("wind: want lo < hi")
        k = _k(T, dt, hi)
        n = round(T / (k * dt))
        t = (np.arange(n) + 0.5) * k * dt
        f = np.fft.rfftfreq(n, k * dt)
        band = (f >= lo) & (f <= hi)
        if not band.any():
            raise ValueError(f"wind: no frequency of a {T:g} s record in [{lo:g}, {hi:g}] Hz")
        rng = np.random.default_rng(int(p["seed"]))
        spec = np.zeros(len(f), complex)
        spec[band] = np.exp(2j * np.pi * rng.random(band.sum()))
        noise = np.fft.irfft(spec, n)
        noise /= np.sqrt(np.mean(noise ** 2))
        return (mean + noise) * _fade(t, T, min(0.3, T / 10)), k, n * k * dt
    raise ValueError(f"shape {shape!r}: one of {SHAPES}")
