"""The IMU tilt watch: detect only (the calibration rewrite, phase 1; threshold from #992).

One look is a window of reads: each read's crank angles (the encoders) and the accelerometer's raw reading. The look's residual is the mean
angle (deg) between the gravity the plate IMU sees and the gravity the FK of the reads predicts, both in the plate frame. The prediction uses
the CAD FK (the rig's geometry, never the zeros) and subtracts the IMU's own acceleration (the second difference of its place along the FK),
so a moving plate does not read as tilt. A residual over the threshold is a hold over; CONFIRM_HOLDS in a row is a doubt. The watch never
gates or drives: the machine's zeros state (host/rules/zeros.py) is what it feeds. A look where the reads close no pose says nothing about
gravity: it is `unclosed`, and it neither counts as clean nor resets.

THRESHOLD_DEG is measured in sim (#992): at 2.0 deg the healthy side keeps 0.77 deg of headroom, and a 10 deg one-leg zero error is missed in
0 of 20000 samples with 3 looks in a row. At 1.5 the headroom was only 0.27 deg. Without the motion term the sweeps reach 4.85 deg, so the
term is part of the measurement, not an option. An unset threshold makes the watch refuse to judge."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Protocol

import numpy as np

from core.units import G_MM
from host.cal import imucal
from kin.crank import pose_rotation

OK = "ok"
SUSPECT = "suspect"  # over the threshold, not yet confirmed
DOUBT = "doubt"  # CONFIRM_HOLDS holds over the threshold in a row
UNCLOSED = "unclosed"  # the reads close no pose: no judgement about gravity

THRESHOLD_DEG = 2.0  # deg: the residual a clean look may show (#992, 2.0: healthy headroom 0.77 deg; 1.5 had 0.27)
CONFIRM_HOLDS = 3  # holds in a row over the threshold that make a doubt (the slip sentinel's K, kept)


class Kinematics(Protocol):
    """The FK a look reads through: crank angles (rad) -> pose [x, y, z mm, roll, pitch, yaw deg] (kin.crank.CrankIK)."""

    def forward(self, q: np.ndarray) -> np.ndarray: ...


@dataclass(frozen=True)
class Watch:
    threshold_deg: float | None = THRESHOLD_DEG
    streak: int = 0


def step(w: Watch, residual_deg: float) -> tuple[Watch, str]:
    """One look's residual (deg; inf: the reads close no pose) -> (the watch after it, its status)."""
    if w.threshold_deg is None:
        raise ValueError("the tilt watch has no threshold: THRESHOLD_DEG (#992) is its only setting")
    if math.isinf(residual_deg):
        return w, UNCLOSED
    streak = w.streak + 1 if residual_deg > w.threshold_deg else 0
    status = DOUBT if streak >= CONFIRM_HOLDS else SUSPECT if streak else OK
    return replace(w, streak=streak), status


def look_residual_deg(cal: imucal.Cal, ik: Kinematics, t: np.ndarray, q: np.ndarray, f: np.ndarray, *, fresh: bool) -> float:
    """One look's tilt residual (deg; inf: the reads close no pose).

    t (n,) s, increasing, n >= 3; q (n, 6) rad: the crank angles the encoders read; f (n, 3) g: the accelerometer's raw reading in its own
    axes. `fresh` is whether the IMU calibration still stands against the zeros (imucal.stale): a stale calibration is refused, not judged.
    The lever arm `cal.r_mm` (the IMU's place in the plate frame, mm) is required: it is what the motion term is built from."""
    if not fresh:
        raise ValueError("the IMU calibration is stale (older than the zeros): measure it again (imurec level) before the tilt watch judges")
    if cal.r_mm is None:
        raise ValueError("the IMU's place on the plate (the lever arm r_mm) is not stored: the tilt watch cannot subtract the motion without it")
    t, q, f = np.asarray(t, float), np.asarray(q, float), np.asarray(f, float)
    if t.ndim != 1 or len(t) < 3 or not np.all(np.diff(t) > 0):
        raise ValueError("a look needs at least 3 reads at strictly increasing times")
    if q.shape != (len(t), 6) or f.shape != (len(t), 3):
        raise ValueError(f"a look needs q (n, 6) and f (n, 3) for its n reads; got {q.shape} and {f.shape} for n = {len(t)}")
    try:
        poses = np.array([ik.forward(qi) for qi in q])  # CAD FK: [x, y, z mm, roll, pitch, yaw deg] per read
    except ValueError:
        return math.inf
    rot = np.stack([pose_rotation(p[3], p[4], p[5]) for p in poses])  # (n, 3, 3): plate -> base
    place = poses[:, :3] + np.einsum("nij,j->ni", rot, cal.r_mm)  # mm: the IMU in the base frame
    accel = np.gradient(np.gradient(place, t, axis=0, edge_order=2), t, axis=0, edge_order=2) / G_MM  # g: the IMU's own acceleration
    predicted = np.einsum("nji,nj->ni", rot, cal.up + accel)  # R^T (up + a/g): what the accelerometer reads, in the plate frame
    measured = cal.specific_force(f) @ cal.A.T  # the same, from the reading: (A s) in the plate frame
    return float(np.mean(_angle_deg(predicted, measured)))


def _angle_deg(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """deg between each row of a and the matching row of b."""
    a = a / np.linalg.norm(a, axis=1, keepdims=True)
    b = b / np.linalg.norm(b, axis=1, keepdims=True)
    return np.degrees(np.arccos(np.clip(np.sum(a * b, axis=1), -1.0, 1.0)))
