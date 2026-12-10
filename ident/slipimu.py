"""The plate IMU as a resident tripwire for a slipping crank (#487): the innovation of the IMU against the encoders' kinematics, its windowed
integral, the injected slip that tests it, and the leg-and-size localisation of its rotation step.

The model is host/cal/imudyn.py's, with the stored calibration's values (host/cal/imucal.py): the gyro w = k ⊙ (Aᵀ ω) + b, the accelerometer
f = k_a ⊙ (Aᵀ s) + b_a with s = Rᵀ(ä/g0 + v) + (α × r + ω × (ω × r))/g0. The innovations are taken in the plate's frame (A maps the sensor's
axes in, the gains and biases are removed first): ρ_ω = A((w − b)/k) − ω (rad/s) and ρ_s = A((f − b_a)/k_a) − s (g), both at the plate's time
(the IMU's sample at t + τ is the plate's at t).

A slip of crank `leg` by S rad physically moves the plate by FK(q + S·e_leg) − FK(q) while the encoders still read q: the IMU's innovation
then carries the plate's rate difference Δω = ω(q + S e) − ω(q) (and Δs likewise). The windowed integral of ρ_ω over the last W s is the
plate's rotation change Δθ(t) − Δθ(t − W): a step while the slip is inside the window, so the statistic is the step itself for W s after it.

Pure but for the host's kinematics (`ik.forward`) and the IMU model's motion (`host.cal.imudyn.motion`). The study runner is
ident/slipimu_study.py; the tests are tests/test_slipimu.py."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.signal import butter, sosfilt, sosfiltfilt
from scipy.spatial.transform import Rotation
from scipy.stats import chi2

from host.cal import imudyn as D

FS = 200.0  # Hz: the study's grid, the IMU's rate (host/analysis/imuana.py GRID = 5 ms)
RAMP_S = 0.05  # s: a slip's ramp (the crank moves against its motor over this, then sits)
PAD = 20  # samples: the motion's edge error is kept out of the window the caller reads


@dataclass(frozen=True)
class Cal:
    """The stored calibration's IMU section (host/cal/imucal.py `Cal` and its `imu` section's gyro τ and lever arm)."""

    A: np.ndarray  # (3, 3) the sensor's axes in the plate's frame (columns)
    kg: np.ndarray  # (3,) gyro sensitivity
    bg: np.ndarray  # (3,) rad/s gyro bias
    tau: float  # s: the IMU's lag behind the plate
    ka: np.ndarray  # (3,) accelerometer sensitivity
    ba: np.ndarray  # (3,) g accelerometer bias
    level: np.ndarray  # (2,) rad: the base's tilt
    r_mm: np.ndarray  # (3,) mm: the IMU's place on the plate


def cal_of(doc: dict) -> Cal:
    """The stored calibration (the calibration file's `imu` section, host/cal/imucal.py KEY)."""
    s = doc["imu"]
    return Cal(
        np.asarray(s["A"], float).reshape(3, 3),
        np.asarray(s["gyro"]["k"], float),
        np.asarray(s["gyro"]["bias_rad_s"], float),
        float(s["gyro"]["tau_s"]),
        np.asarray(s["accel"]["k"], float),
        np.asarray(s["accel"]["bias_g"], float),
        np.asarray(s["level_rad"], float),
        np.asarray(s["r_mm"], float),
    )


def lowpass(x: np.ndarray, fc: float, zero_phase: bool = False) -> np.ndarray:
    """A 2nd-order Butterworth low-pass along axis 0 at `fc` Hz: causal (what a resident detector can run) or zero-phase (analysis only)."""
    sos = butter(2, fc, btype="low", fs=FS, output="sos")
    return sosfiltfilt(sos, x, axis=0) if zero_phase else sosfilt(sos, x, axis=0)


def window_sum(x: np.ndarray, n: int) -> np.ndarray:
    """The sum over the trailing `n` samples (inclusive) at every index; the first n-1 are sums over what there is. O(1) per sample on a stream."""
    c = np.cumsum(x, axis=0)
    out = c.copy()
    out[n:] -= c[:-n]
    return out


def imu_at_plate(t_imu: np.ndarray, v_imu: np.ndarray, t_grid: np.ndarray, tau: float) -> np.ndarray:
    """The IMU's (n, 3) samples at the plate's grid times: the sample at t + τ is the plate's at t (imudyn: `Motion.data`)."""
    return np.column_stack([np.interp(t_grid + tau, t_imu, v_imu[:, j]) for j in range(3)])


def gyro_res(w_at: np.ndarray, mot: D.Motion, c: Cal) -> np.ndarray:
    """The gyro innovation in the plate's frame (rad/s): A((w − b)/k) − ω."""
    return (w_at - c.bg) / c.kg @ c.A.T - mot.w


def accel_model(mot: D.Motion, c: Cal) -> np.ndarray:
    """The specific force the plate's motion predicts at the IMU (g, plate frame): Rᵀ(ä/g0 + v) + (α × r + ω × (ω × r))/g0."""
    rt = np.transpose(mot.R, (0, 2, 1))
    v = Rotation.from_rotvec([c.level[0], c.level[1], 0.0]).apply(D.EZ)
    r = c.r_mm * 1e-3
    lin = np.einsum("nij,nj->ni", rt, mot.acc) / D.G0
    return lin + np.einsum("nij,j->ni", rt, v) + (np.cross(mot.al, r) + np.cross(mot.w, np.cross(mot.w, r))) / D.G0


def accel_res(f_at: np.ndarray, s_model: np.ndarray, c: Cal) -> np.ndarray:
    """The accelerometer innovation in the plate's frame (g): A((f − b_a)/k_a) − s."""
    return (f_at - c.ba) / c.ka @ c.A.T - s_model


def perp(x: np.ndarray, s: np.ndarray) -> np.ndarray:
    """The part of each row of x perpendicular to the matching row of s: what a tilt does to the gravity reading (the rotation's own axis
    along the reading moves nothing)."""
    n = s / np.linalg.norm(s, axis=1, keepdims=True)
    return x - np.einsum("ni,ni->n", x, n)[:, None] * n


def chain(ik, q: np.ndarray, g0: np.ndarray | None = None) -> np.ndarray:
    """The plate's pose (n, 6) for each crank row of q, each solved from the last (the branch is the previous pose's). ValueError: no pose."""
    out = np.empty((len(q), 6))
    g = np.zeros(6) if g0 is None else np.asarray(g0, float)
    for i, qi in enumerate(q):
        g = ik.forward(np.asarray(qi, float), g)
        out[i] = g
    return out


def slip_increment(ik, q_seg: np.ndarray, t_seg: np.ndarray, k0: int, leg: int, size: float, g0: np.ndarray, c: Cal):
    """What a slip of crank `leg` by `size` rad from sample k0 does to the IMU's innovation, on a segment of the encoders' cranks (m, 6) at
    grid times t_seg. The crank moves over RAMP_S, the encoders do not see it. Returns (Δω (m, 3) rad/s, Δtilt (m, 3) rad): the plate's
    rate change in the plate's frame, and the change of the accelerometer's tilt innovation (`perp` of the specific force, over |s|, the
    unslipped model's), the same units as `accel_tilt`. `g0`: the pose at the segment's first sample (the branch)."""
    m = len(t_seg)
    ramp = np.clip((np.arange(m) - k0) / (RAMP_S * FS), 0.0, 1.0)
    q_s = np.array(q_seg, float)
    q_s[:, leg] += size * ramp
    mu = D.motion(t_seg, chain(ik, q_seg, g0))
    ms = D.motion(t_seg, chain(ik, q_s, g0))
    s_u = accel_model(mu, c)
    ds = accel_model(ms, c) - s_u
    norm = np.linalg.norm(s_u, axis=1, keepdims=True)
    return ms.w - mu.w, perp(ds, s_u) / norm


def accel_tilt(res_a: np.ndarray, s_model: np.ndarray) -> np.ndarray:
    """The accelerometer's tilt innovation (rad, per sample): the part of the specific-force residual perpendicular to the model's reading,
    over the reading's size (the tilt of the gravity direction, in radians)."""
    return perp(res_a, s_model) / np.linalg.norm(s_model, axis=1, keepdims=True)


def rotvec_body(pose_u: np.ndarray, pose_s: np.ndarray) -> np.ndarray:
    """The rotation of the plate from pose_u to pose_s in its own frame (rad, rotvec of R_uᵀ R_s): what the gyro integrates."""
    ru = Rotation.from_euler("ZYX", np.asarray(pose_u, float)[[5, 4, 3]], degrees=True)
    rs = Rotation.from_euler("ZYX", np.asarray(pose_s, float)[[5, 4, 3]], degrees=True)
    return (ru.inv() * rs).as_rotvec()


def hypotheses(ik, q0: np.ndarray, pose0: np.ndarray, grid: np.ndarray) -> np.ndarray:
    """(6, len(grid), 3) rad: the body rotation the gyro would integrate if crank `leg` slipped by `grid[s]` rad at the crank q0 (pose0 its
    pose, the branch). ValueError: a hypothesis with no pose (the caller treats it as not a candidate)."""
    out = np.empty((6, len(grid), 3))
    for leg in range(6):
        for s_i, s in enumerate(grid):
            q = np.array(q0, float)
            q[leg] += s
            out[leg, s_i] = rotvec_body(pose0, ik.forward(q, pose0))
    return out


def localise(theta: np.ndarray, hyp: np.ndarray, grid: np.ndarray) -> tuple[int, float, float]:
    """The leg and the slip (rad) whose hypothesis is nearest the measured rotation step theta (rad, 3): (leg, slip, distance rad)."""
    d = np.linalg.norm(hyp - np.asarray(theta, float), axis=2)
    leg, s_i = np.unravel_index(int(np.argmin(d)), d.shape)
    return int(leg), float(grid[s_i]), float(d[leg, s_i])


def sigma_threshold(sigma: np.ndarray, window_s: float, per_hour: float = 1.0) -> float:
    """The Mahalanobis threshold on a windowed statistic with per-axis sd `sigma` whose false alarms number `per_hour` in an hour. Heuristic:
    one independent window per W s, so P(false) = per_hour·W/3600 and the normalised 3-vector's squared norm is χ²(3). Returns the
    threshold on Σ(x/σ)² (the squared form, comparable to `mahal2`)."""
    p = min(0.5, per_hour * window_s / 3600.0)
    return float(chi2.isf(p, len(sigma)))


def mahal2(s: np.ndarray, sigma: np.ndarray) -> np.ndarray:
    """Σ_axes (s/σ)² per row: the statistic `sigma_threshold` is taken against."""
    return np.sum((s / sigma) ** 2, axis=1)


def first_cross(stat: np.ndarray, thr: float, start: int, horizon: int) -> int | None:
    """The first index in [start, start + horizon) where `stat` exceeds `thr`; None if it never does."""
    seg = stat[start : start + horizon]
    hit = np.flatnonzero(seg > thr)
    return None if hit.size == 0 else start + int(hit[0])
