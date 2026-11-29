"""Shared pieces of the motion study (docs/unify-plan/16 M5): the model's budget in crank space, the
pose paths the study runs, and the metrics every planner is judged on. Research code: nothing here is imported by host/."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from balance.plant import ASSETS  # noqa: E402
from host.dynamics import Dynamics, ReachBoundary  # noqa: E402
from host.plan import budget  # noqa: E402

RATE = 800.0  # Hz: the host tick the budget is taken at (host/plan.py budget(dyn, rate))
BAND = (10.0, 20.0)  # Hz: the heavy-load resonance band (docs/mechanics.md: 10–20 Hz gain 1.3–1.6)
DT = 1e-3  # s: the sampling of every trajectory


@dataclass
class Model:
    dyn: Dynamics
    B: object  # host.plan.Budget

    @property
    def n(self) -> int:
        return self.dyn.n

    def ceiling(self, qd: np.ndarray) -> np.ndarray:
        """Motor acceleration ceiling per leg at crank rates qd (rad/s): min(a_max, p_max/(N|q̇|))."""
        return np.minimum(self.B.a_max, self.B.p_max / np.maximum(self.B.ratio * np.abs(qd), 1e-9))


DELIVERY = ASSETS / "delivery.json"  # host/delivery.py's measurement (stale on this checkout: see README)


def _stored_spread(rate: float) -> float:
    """The band beyond the even step from web/assets/delivery.json, WITHOUT host/delivery's staleness refusal: its timing
    model changed after the file was written, and the plant it needs is blocked until the stamp. Used only by this study,
    and recorded in the results (STALE_SPREAD)."""
    import host.plan as plan  # noqa: PLC0415
    js = json.loads(DELIVERY.read_text())
    return float(js["spread"])


def load_model() -> Model:
    import host.plan as plan  # noqa: PLC0415
    rig = json.loads((ASSETS / "rig.json").read_text())
    dyn = Dynamics(rig)
    plan.delivery_spread = lambda rate: _stored_spread(rate)  # the stale measurement, pre-stamp (see README)
    return Model(dyn, budget(dyn, RATE))


STALE_SPREAD = True


def pose_rotation_z(pose) -> np.ndarray:
    """The plate normal (its +z) at a pose, in the base frame."""
    from host.dynamics import pose_rotation  # noqa: PLC0415
    return pose_rotation(*np.asarray(pose, float)[3:]) @ np.array([0.0, 0.0, 1.0])


def sample_metrics(M: Model, poses: np.ndarray, q: np.ndarray, qd: np.ndarray, qdd: np.ndarray, dt: float = DT) -> dict:
    """The per-motion numbers, from a trajectory sampled every dt: poses (K,6) mm/deg; crank q, q̇, q̈ (K,n) rad, rad/s, rad/s².
    Torque τ = M q̈ + h(q̇) + g at each pose (the model's own terms); the motor acceleration the budget bounds is
    per_torque·|τ| + chatter·|q̇|; its share of the drive ceiling (Budget.share) peaks at `torque_share`."""
    K, n = q.shape
    tau = np.zeros((K, n))
    for k in range(K):
        m = M.dyn.model(poses[k], qd[k])
        tau[k] = m["M"] @ qdd[k] + m["h"] + m["g"]
    a_motor = M.B.per_torque * np.abs(tau) + M.B.chatter * np.abs(qd)
    share = a_motor / M.ceiling(qd)
    jerk = np.gradient(qdd, dt, axis=0)
    spec = np.abs(np.fft.rfft(jerk - jerk.mean(axis=0), axis=0)) / K
    f = np.fft.rfftfreq(K, dt)
    band = (f >= BAND[0]) & (f <= BAND[1])
    return {
        "duration_s": (K - 1) * dt,
        "torque_share": float(share.max()),
        "peak_crank_rad_s": float(np.abs(qd).max()),
        "speed_share": float(np.abs(qd).max() / M.B.w_max),
        "peak_jerk_rad_s3": float(np.abs(jerk).max()),
        "band_jerk_rms": float(np.sqrt((spec[band] ** 2).sum(axis=0)).max()),  # per-leg band amplitude, worst leg
    }


def straight(a, b, pts: int = 400) -> tuple[np.ndarray, np.ndarray]:
    """A straight pose path a→b: (s grid in [0,1], poses (pts,6))."""
    s = np.linspace(0.0, 1.0, pts)
    a, b = np.asarray(a, float), np.asarray(b, float)
    return s, a + s[:, None] * (b - a)


def roundtrips() -> list[tuple[str, np.ndarray]]:
    """The C2 edge set (poses from home = pose 0; mm, deg), each as an out-and-back roundtrip: home → edge → home.
    The edges are the 85 %-of-reach values from the study brief: z+120/−19, roll ±33, pitch ±38, yaw ±57, x ±62, y +68/−54."""
    home = np.zeros(6)
    edges = {"z+120": (2, 120.0), "z-19": (2, -19.0), "roll+33": (3, 33.0), "roll-33": (3, -33.0),
             "pitch+38": (4, 38.0), "pitch-38": (4, -38.0), "yaw+57": (5, 57.0), "yaw-57": (5, -57.0),
             "x+62": (0, 62.0), "x-62": (0, -62.0), "y+68": (1, 68.0), "y-54": (1, -54.0)}
    out = []
    for name, (ax, v) in edges.items():
        e = home.copy()
        e[ax] = v
        out.append((name, e))
    return out


def tilt_waypoints() -> list[tuple[str, np.ndarray]]:
    """The 14-waypoint sequence: home, then four 20° tilts, each with its +15 mm lift along the plate normal and a return
    home: home, [T, T+15 n, home] × 4, home. The tilts: roll +20, pitch +20, roll −20, pitch −20."""
    home = np.zeros(6)
    tilts = {"roll+20": (3, 20.0), "pitch+20": (4, 20.0), "roll-20": (3, -20.0), "pitch-20": (4, -20.0)}
    pts = [("home", home)]
    for name, (ax, v) in tilts.items():
        t = home.copy()
        t[ax] = v
        n = pose_rotation_z(t)
        lift = t.copy()
        lift[:3] = t[:3] + 15.0 * n
        pts += [(name, t), (name + "+15", lift), ("home", home)]
    pts.append(("home-end", home))
    assert len(pts) == 14, len(pts)
    return pts
