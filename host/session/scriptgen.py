"""Generated scripts for the served machine (host/served/realscripts.py): continuous motions of the platform as offsets about home, each a
host/session/scripts.py `Script`, at rest on home at both ends (a smoothstep fade of `ramp` s). `amp` is each axis's peak (x, y, z mm,
roll, pitch, yaw deg); one number is every axis.

  wave(amp, hz, secs, mix, seed, ramp)   per axis a sum of `mix` sines at hz, hz·φ, hz·φ², … (φ the golden ratio: never in step)
  brown(amp, fc, secs, seed, ramp)       Brownian noise (1/f², a colored-noise helper) low-passed at `fc` Hz
  chirp(amp, f0, f1, secs, ramp)         a sine sweeping f0 -> f1 Hz on every axis given

Discrete motion is the host's `move` (host/served/realmove.py), not a script. How fast a script may turn a crank is the one speed rule of a
start (host/served/realscripts.py): `crank_motion` measures it (the fastest crank and its largest acceleration), `speed` finds the slow-down
that holds both caps, `stretched` slows a script down to it (the same path, in more time: speed / k, acceleration / k²)."""

from __future__ import annotations

import numpy as np
from scipy import signal
from scipy.interpolate import CubicSpline


from host.rules.scriptmath import Script
from core.profile import smoothstep

PHI = (1 + 5**0.5) / 2


def sequence(shape: tuple[int, ...], T: int, beta: float, rng: np.random.Generator) -> np.ndarray:
    """(*shape, T) 1/f^β noise, each sequence zero-mean and unit variance."""
    f = np.fft.rfftfreq(T)
    f[0] = f[1]
    z = (rng.standard_normal((*shape, len(f))) + 1j * rng.standard_normal((*shape, len(f)))) * f ** (-beta / 2.0)
    x = np.fft.irfft(z, n=T, axis=-1)
    x -= x.mean(-1, keepdims=True)
    return x / np.maximum(x.std(-1, keepdims=True), 1e-12)


NOISE_DT = 0.01  # s: a noise script's own sampling (interpolated between)


def six(v) -> np.ndarray:
    a = np.broadcast_to(np.asarray(v, float), 6).copy()
    if not np.all(np.isfinite(a)) or (a < 0).any():
        raise ValueError(f"amp {v!r}: one number or six, ≥ 0")
    return a


def fade(t: float, secs: float, ramp: float) -> float:
    return smoothstep(t / ramp) * smoothstep((secs - t) / ramp) if ramp > 0 else 1.0


def check_ramp(secs: float, ramp: float) -> None:
    if not secs > 0 or not 0 < ramp <= secs / 2:
        raise ValueError(f"secs {secs!r}, ramp {ramp!r}: want secs > 0, 0 < ramp ≤ secs/2 (it starts and ends at rest on home)")


def wave(amp, hz: float, secs: float, mix: int = 1, seed: int = 0, ramp: float = 2.0) -> Script:
    check_ramp(secs, ramp)
    if not hz > 0 or not 1 <= mix <= 6:
        raise ValueError(f"wave hz {hz!r}, mix {mix!r}: want hz > 0, 1 ≤ mix ≤ 6")
    a, ph = six(amp), np.random.default_rng(seed).uniform(0, 2 * np.pi, (int(mix), 6))
    f, w = hz * PHI ** np.arange(mix), PHI ** -np.arange(mix)
    norm = w.sum()

    def trajectory(t: float) -> np.ndarray:
        s = (w[:, None] * np.sin(2 * np.pi * f[:, None] * t + ph)).sum(0) / norm
        return a * s * fade(t, secs, ramp)

    return Script(f"wave {hz:g} Hz ×{mix}, {secs:g} s", trajectory, secs)


def _sampled(x: np.ndarray, secs: float):
    """The path through a noise script's samples (NOISE_DT apart), smooth (a cubic spline: C², its acceleration the samples' own). Not a
    straight line between them: its velocity steps at every sample, which the speed rule's second difference at FINE × the tick reads as
    the step over its own spacing, 64 × the path's acceleration (12-05: a 3× brown at 2 Hz was slowed 2.54× for 31,905 deg/s² of crank,
    its smooth path's under the cap), and which the drives are sent as a kink every sample (#383)."""
    spline = CubicSpline(np.linspace(0.0, secs, len(x)), x, axis=0)
    return lambda u: np.asarray(spline(min(max(float(u), 0.0), secs)), float)


def brown(amp, fc: float, secs: float, seed: int = 0, ramp: float = 2.0) -> Script:
    check_ramp(secs, ramp)
    if not 0 < fc < 0.5 / NOISE_DT:
        raise ValueError(f"brown fc {fc!r}: want 0 < fc < {0.5 / NOISE_DT:g} Hz")
    n = int(round(secs / NOISE_DT)) + 1
    x = signal.sosfiltfilt(signal.butter(2, fc, fs=1 / NOISE_DT, output="sos"), sequence((6,), n, 2.0, np.random.default_rng(seed)).T, axis=0)
    x = (x - x.mean(0)) * np.array([fade(i * NOISE_DT, secs, ramp) for i in range(n)])[:, None]
    m = np.abs(CubicSpline(np.linspace(0.0, secs, n), x, axis=0)(np.linspace(0.0, secs, 8 * n))).max(0)  # (the path's peak, between samples too)
    x = x / np.where(m > 0, m, 1.0) * six(amp)
    return Script(f"brown ≤{fc:g} Hz, {secs:g} s, seed {seed}", _sampled(x, secs), secs)


def chirp(amp, f0: float, f1: float, secs: float, ramp: float = 2.0) -> Script:
    check_ramp(secs, ramp)
    if not (f0 > 0 and f1 > 0):
        raise ValueError(f"chirp f0 {f0!r}, f1 {f1!r}: want > 0 Hz")
    a = six(amp)

    def trajectory(t: float) -> np.ndarray:
        return a * float(signal.chirp(t, f0, secs, f1, method="linear", phi=-90)) * fade(t, secs, ramp)

    return Script(f"chirp {f0:g}→{f1:g} Hz, {secs:g} s", trajectory, secs)
