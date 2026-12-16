"""A plate IMU's record made from a known truth: what host/cal/imudyn.py must recover (tests/test_imudyn.py), and the dry run of the
campaign's analysis (host/analysis/imurec.py analyse --synthetic).

The truth moves the plate (sines and holds on every axis), reads it the way the hardware does (the encoders' poses at the G474's ~100 Hz
per leg: here a pose per `enc_dt`, the cranks' 14-bit quantisation as a pose error; the IMU at `imu_dt` on the ESP's own clock, offset
and drifting, its stamp wrapped mod 100 s and every line arriving after a random delay) and makes the sensor's errors (mount, place,
sensitivity, bias, white noise, a lag). The plate's rate and accelerations are the truth's own, on a fine grid: not the smoothing the
estimator uses."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.spatial.transform import Rotation

G0 = 9.80665


@dataclass(frozen=True)
class Truth:
    A: np.ndarray  # (3, 3) sensor axes in the plate's frame
    r: np.ndarray  # mm
    level: np.ndarray = field(default_factory=lambda: np.radians([0.3, -0.2]))
    kg: np.ndarray = field(default_factory=lambda: np.array([1.02, 0.98, 1.01]))
    bg: np.ndarray = field(default_factory=lambda: np.radians([0.8, -1.5, 0.4]))  # rad/s
    ka: np.ndarray = field(
        default_factory=lambda: np.array([0.98, 1.03, 0.99])
    )  # (within the datasheet's ±3%: the bench 12-04, c1204e, 0.99 1.04 0.99)
    ba: np.ndarray = field(default_factory=lambda: np.array([0.02, -0.03, 0.05]))  # g
    lag: float = 0.004  # s: the sensor's (its filter, the I2C read) behind its stamp
    esp0: float = 1234.567  # s: the ESP's clock at host 0
    drift: float = 30e-6  # s/s
    noise_g: float = np.radians(0.05)  # rad/s per sample
    noise_a: float = 0.004  # g per sample


HOLD_SPAN = np.array(
    [15, 15, 10, 12, 12, 15.0]
)  # mm, deg: the holds' poses, uniform within (the task space: ±25 mm, ±15°, yaw ±20°)


def trajectory(
    t: np.ndarray, secs_move: float = 8.0, secs_hold: float = 2.0, seed: int = 1, moves=(1, 1, 1, 1, 1, 1)
) -> np.ndarray:
    """(n, 6) poses: alternate holds (at a random pose within HOLD_SPAN) and moves (sums of sines, 0.3-4 Hz, on every axis, ±10 mm, ±5°), smooth at the
    joins (a raised cosine), back at pose 0 at the end. `moves` scales each axis's motion, holds and waves (0: the record leaves it alone, as the bench's one-axis chirp records do)."""
    rng = np.random.default_rng(seed)
    amp = np.array([10, 10, 6, 5, 5, 6.0]) * np.asarray(moves, float)
    period = secs_move + secs_hold
    out = np.zeros((len(t), 6))
    n_seg = int(np.ceil(t[-1] / period)) + 1
    rest = (
        [np.zeros(6)]
        + [rng.uniform(-1, 1, 6) * HOLD_SPAN * np.asarray(moves, float) for _ in range(n_seg - 2)]
        + [np.zeros(6)]
    )
    freqs = rng.uniform(0.3, 4.0, (n_seg, 6, 3))
    phase = rng.uniform(0, 2 * np.pi, (n_seg, 6, 3))
    a = rng.uniform(0.2, 0.5, (n_seg, 6, 3)) * amp[None, :, None]
    for i, tt in enumerate(t):
        s, u = divmod(tt, period)
        s = int(s)
        if u < secs_hold:
            out[i] = rest[s]
            continue
        x = (u - secs_hold) / secs_move
        blend = 0.5 - 0.5 * np.cos(np.pi * x)
        env = np.sin(np.pi * x) ** 2
        wave = (a[s] * np.sin(2 * np.pi * freqs[s] * (u - secs_hold) + phase[s])).sum(axis=1) - (
            a[s] * np.sin(phase[s])
        ).sum(axis=1)
        out[i] = (1 - blend) * rest[s] + blend * rest[min(s + 1, len(rest) - 1)] + env * wave
    return out


def _attitude(pose):
    return Rotation.from_euler("ZYX", pose[:, [5, 4, 3]], degrees=True)


def record(
    truth: Truth,
    secs: float = 60.0,
    enc_dt: float = 0.005,
    imu_dt: float = 0.001,
    seed: int = 2,
    fine: float = 2e-4,
    moves=(1, 1, 1, 1, 1, 1),
):
    """-> dict: enc_t (host s), enc_pose (n, 6) (quantised); imu stamp (s mod 100), arrive (host s), f (g), w (rad/s)."""
    rng = np.random.default_rng(seed)
    tf = np.arange(0, secs, fine)
    pf = trajectory(tf, seed=seed, moves=moves)
    R = _attitude(pf)
    rel = (R[:-1].inv() * R[1:]).as_rotvec() / fine
    w = np.vstack([rel, rel[-1:]])
    al = np.gradient(w, fine, axis=0)
    acc = np.gradient(np.gradient(pf[:, :3] * 1e-3, fine, axis=0), fine, axis=0)
    v = Rotation.from_rotvec([truth.level[0], truth.level[1], 0]).apply([0, 0, 1.0])
    r = truth.r * 1e-3
    s = R.inv().apply(acc / G0 + v) + (np.cross(al, r) + np.cross(w, np.cross(w, r))) / G0
    # the IMU's samples on its own clock: sample i taken at host time ti, stamped ESP time (ti + lag)·(1 + drift) + esp0
    ti = np.arange(0.5, secs - 0.5, imu_dt)
    take = ti - truth.lag
    wi = np.column_stack([np.interp(take, tf, w[:, j]) for j in range(3)])
    si = np.column_stack([np.interp(take, tf, s[:, j]) for j in range(3)])
    gyro = truth.kg * (wi @ truth.A) + truth.bg + rng.normal(0, truth.noise_g, wi.shape)
    accel = truth.ka * (si @ truth.A) + truth.ba + rng.normal(0, truth.noise_a, si.shape)
    esp = ti * (1 + truth.drift) + truth.esp0
    stamp = np.round(np.mod(esp, 100.0) * 1e5) * 1e-5
    arrive = ti + 0.002 + rng.exponential(0.003, ti.size)
    # the encoders: poses at enc_dt, each crank's encoder step (14 bits on the motor, 16:1: 0.0014° of crank, ~3 µm at its 108.6 mm) as a pose quantum of ~0.002° and ~3 µm
    te = np.arange(0, secs, enc_dt)
    pe = np.column_stack([np.interp(te, tf, pf[:, j]) for j in range(6)])
    q = np.array([0.003, 0.003, 0.003, 0.002, 0.002, 0.002])
    pe = np.round(pe / q) * q  # (a quantisation: still at a hold, a staircase in motion)
    return {"enc_t": te, "enc_pose": pe, "stamp": stamp, "arrive": arrive, "f": accel, "w": gyro, "true_t": ti}
