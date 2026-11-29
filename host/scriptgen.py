"""Generated scripts for the served machine (host/realscripts.py): continuous motions of the platform as offsets about home, each a
host/scripts.py `Script`, at rest on home at both ends (a smoothstep fade of `ramp` s). `amp` is each axis's peak (x, y, z mm,
roll, pitch, yaw deg); one number is every axis.

  wave(amp, hz, secs, mix, seed, ramp)   per axis a sum of `mix` sines at hz, hz·φ, hz·φ², … (φ the golden ratio: never in step)
  brown(amp, fc, secs, seed, ramp)       Brownian noise (1/f², rl/colored.py) low-passed at `fc` Hz
  chirp(amp, f0, f1, secs, ramp)         a sine sweeping f0 -> f1 Hz on every axis given

Discrete motion is the host's `move` (host/realmove.py), not a script. How fast a script may turn a crank is the one speed rule of a
start (host/realscripts.py): `crank_motion` measures it (the fastest crank and its largest acceleration, X68), `speed` finds the slow-down
that holds both caps, `stretched` slows a script down to it (the same path, in more time: speed / k, acceleration / k²)."""

from __future__ import annotations

import numpy as np
from scipy import signal


from .accel_bound import A_LIM, within
from .accel_check import peak_accel
from .scripts import Script, smoothstep

PHI = (1 + 5**0.5) / 2


def sequence(shape: tuple[int, ...], T: int, beta: float, rng: np.random.Generator) -> np.ndarray:
    """(*shape, T) 1/f^β noise, each sequence zero-mean and unit variance."""
    f = np.fft.rfftfreq(T)
    f[0] = f[1]
    z = (rng.standard_normal((*shape, len(f))) + 1j * rng.standard_normal((*shape, len(f)))) * f ** (-beta / 2.0)
    x = np.fft.irfft(z, n=T, axis=-1)
    x -= x.mean(-1, keepdims=True)
    return x / np.maximum(x.std(-1, keepdims=True), 1e-12)
DT = 0.01  # s: a noise script's own sampling (interpolated between)


def _six(v) -> np.ndarray:
    a = np.broadcast_to(np.asarray(v, float), 6).copy()
    if not np.all(np.isfinite(a)) or (a < 0).any():
        raise ValueError(f"amp {v!r}: one number or six, ≥ 0")
    return a


def _fade(t: float, secs: float, ramp: float) -> float:
    return smoothstep(t / ramp) * smoothstep((secs - t) / ramp) if ramp > 0 else 1.0


def _check(secs: float, ramp: float) -> None:
    if not secs > 0 or not 0 < ramp <= secs / 2:
        raise ValueError(f"secs {secs!r}, ramp {ramp!r}: want secs > 0, 0 < ramp ≤ secs/2 (it starts and ends at rest on home)")


def wave(amp, hz: float, secs: float, mix: int = 1, seed: int = 0, ramp: float = 2.0) -> Script:
    _check(secs, ramp)
    if not hz > 0 or not 1 <= mix <= 6:
        raise ValueError(f"wave hz {hz!r}, mix {mix!r}: want hz > 0, 1 ≤ mix ≤ 6")
    a, ph = _six(amp), np.random.default_rng(seed).uniform(0, 2 * np.pi, (int(mix), 6))
    f, w = hz * PHI ** np.arange(mix), PHI ** -np.arange(mix)
    norm = w.sum()

    def trajectory(t: float) -> np.ndarray:
        s = (w[:, None] * np.sin(2 * np.pi * f[:, None] * t + ph)).sum(0) / norm
        return a * s * _fade(t, secs, ramp)
    return Script(f"wave {hz:g} Hz ×{mix}, {secs:g} s", trajectory, secs)


def _sampled(x: np.ndarray, secs: float):
    t = np.linspace(0.0, secs, len(x))
    return lambda u: np.array([np.interp(u, t, x[:, i]) for i in range(6)])


def brown(amp, fc: float, secs: float, seed: int = 0, ramp: float = 2.0) -> Script:
    _check(secs, ramp)
    if not 0 < fc < 0.5 / DT:
        raise ValueError(f"brown fc {fc!r}: want 0 < fc < {0.5 / DT:g} Hz")
    n = int(round(secs / DT)) + 1
    x = signal.sosfiltfilt(signal.butter(2, fc, fs=1 / DT, output="sos"), sequence((6,), n, 2.0, np.random.default_rng(seed)).T, axis=0)
    x = (x - x.mean(0)) * np.array([_fade(i * DT, secs, ramp) for i in range(n)])[:, None]
    m = np.abs(x).max(0)
    x = x / np.where(m > 0, m, 1.0) * _six(amp)
    return Script(f"brown ≤{fc:g} Hz, {secs:g} s, seed {seed}", _sampled(x, secs), secs)


def chirp(amp, f0: float, f1: float, secs: float, ramp: float = 2.0) -> Script:
    _check(secs, ramp)
    if not (f0 > 0 and f1 > 0):
        raise ValueError(f"chirp f0 {f0!r}, f1 {f1!r}: want > 0 Hz")
    a = _six(amp)

    def trajectory(t: float) -> np.ndarray:
        return a * float(signal.chirp(t, f0, secs, f1, method="linear", phi=-90)) * _fade(t, secs, ramp)
    return Script(f"chirp {f0:g}→{f1:g} Hz, {secs:g} s", trajectory, secs)


def crank_motion(script: Script, home, rate: float, crank_q) -> tuple[float, float]:
    """(the fastest crank turn deg/s, the largest crank acceleration deg/s²) of `script` about `home`, sampled at the host's `rate` as the
    runtime guard sees the commanded cranks (host/realrun.py: accel_check.peak_accel, the rest before and after counted: the way home arrives
    at rest, the script fades to it); `crank_q(pose)` the cranks (rad) or None."""
    home, dt = np.asarray(home, float), 1.0 / rate
    th = []
    for i in range(int(script.duration * rate) + 1):
        q = crank_q(home + script.trajectory(i * dt))
        if q is None:
            raise ValueError(f"{script.label}: out of reach at {i * dt:.2f} s")
        th.append(np.degrees(q))
    path = np.array(th)
    v = float(np.abs(np.diff(path, axis=0)).max() / dt) if len(path) > 1 else 0.0
    return v, peak_accel(path, dt)[0]


_DYN: list = []  # the planner's Dynamics, built once per process (the certify worker's)
ACCEL_TRIES = 4  # stretches measured again before a script is refused (each closes the sampled ratio left: one or two in practice)


def speed(script: Script, home, rate: float, vmax: float | None) -> dict:
    """{peak: `script`'s fastest crank (deg/s), cap: min(vmax, the host's ceiling) (vmax 0 or None: the ceiling), k: the slow-down to it (≥ 1)}.
    The ceiling is the planner's (host/plan.py `budget` w_max: Dynamics.rpm_max through the drive's ratio): one speed rule for moves and scripts."""
    from balance.servo import RPM  # noqa: PLC0415 — (the worker's: the session never builds a Dynamics for this)

    from .dynamics import Dynamics  # noqa: PLC0415
    from .realtwin import rig_of  # noqa: PLC0415

    if not _DYN:
        _DYN.append(Dynamics(rig_of()))
    dyn = _DYN[0]
    ceiling = float(np.degrees(dyn.rpm_max * RPM / dyn.drive["ratio"]))
    cap = min(ceiling, vmax or ceiling)
    peak, acc = crank_motion(script, home, rate, dyn.crank_q)
    # 11-30: the speed rule alone let an Excite ×0.25 command 5,840 deg/s² and the runtime guard stopped the host (X68): a script is
    # certified at the acceleration cap too. Stretching by k divides it by k² for the continuous path; sampled at the tick it is not exact,
    # so the stretched script is measured again and k grows by the ratio left until the tick's own number holds (no margin)
    k = max(1.0, peak / cap, float(np.sqrt(acc / A_LIM)))
    for _ in range(ACCEL_TRIES):
        got = crank_motion(stretched(script, k), home, rate, dyn.crank_q)[1] if k > 1.0 else acc
        if within(got):
            return {"peak": peak, "cap": cap, "k": k, "accel": acc}
        k *= float(np.sqrt(got / A_LIM))
    raise ValueError(f"{script.label}: its crank acceleration {acc:,.0f} deg/s² stays over {A_LIM:,.0f} deg/s² when slowed (×{k:.2f})")


def stretched(script: Script, k: float) -> Script:
    """`script` k times slower (k ≥ 1): the same path."""
    if k <= 1.0:
        return script
    return Script(f"{script.label} (×{k:.2f} slower: the speed cap)", lambda t: script.trajectory(t / k), script.duration * k)
