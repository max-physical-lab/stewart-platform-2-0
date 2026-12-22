"""The IMU tilt watch: detect only (the calibration rewrite, phase 1; threshold from #992).

One look is a window of reads: each read's crank angles (the encoders) and the accelerometer's raw reading. The look's residual is the angle
(deg) between the look's mean gravity as the plate IMU sees it and the look's mean gravity the FK of the reads predicts, both in the plate
frame. The look is judged on a uniform RATE_HZ grid, and the grid's EDGE points at each end are cut (the second difference's one-sided ends).
The prediction uses the CAD FK (the rig's geometry, never the zeros) and subtracts the IMU's own acceleration (the second difference of its
place along the FK), so a moving plate does not read as tilt. A residual over the threshold is a hold over; CONFIRM_HOLDS holds in a row is a doubt. A slip is a doubt
after 3 consecutive looks over 1.5 deg, and one look at or under 1.5 resets the streak. A 10 deg one-leg error reads at least 1.61 deg at every
sampled pose (#992: the smallest of 36000 pose/leg/sign samples, with noise), so it is over the threshold wherever the sweep reached.
The watch never gates or drives: the machine's zeros state (host/cal/zerosstate.py) is what it feeds. A look where the reads close no pose says
nothing about gravity: it is `unclosed`, and it neither counts as clean nor resets.

The mean is taken over vectors, not over per-sample angles (#994): on a vibrating plate the per-sample angle is always positive and would
never average out; the vectors do. THRESHOLD_DEG is measured on recorded REAL tapes (#992; 2821 healthy looks, 0.78 h, ONE IMU reference): the
highest 3-in-a-row residual of a healthy look is 0.80 deg (a single look reaches 1.31), so at 1.5 the streak headroom is 0.70 deg. CONFIRM_HOLDS
counts 3 in a row, so single-look headroom is not the margin that counts. At 1.5 every whole-turn slip (22.5/45 deg, 1-2 legs) that closes a pose
is flagged; at 2.0 the L2-22.5 + L3-22.5 slip never is. Re-measure on a second IMU before trusting that margin. Without the
motion term the sweeps reach 4.85 deg, so the term is part of the measurement, not an option. An unset threshold makes the watch refuse to
judge."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from core.units import G_MM
from host.cal import imucal
from host.base.rigdata import FK_STARTS
from kin.crank import forward_unique, pose_rotation

OK = "ok"
SUSPECT = "suspect"  # over the threshold, not yet confirmed
DOUBT = "doubt"  # CONFIRM_HOLDS holds over the threshold in a row
UNCLOSED = "unclosed"  # the reads close no pose: no judgement about gravity

THRESHOLD_DEG = 1.5  # deg: the residual a clean look may show (#992: healthy 3-in-a-row max 0.80 deg over 2821 looks, one IMU; 2.0 misses L2-22.5+L3-22.5)
CONFIRM_HOLDS = 3  # holds in a row over the threshold that make a doubt (the K of the 3-in-a-row rule)
RATE_HZ = 200.0  # Hz: the uniform grid a look is judged on (#992's table is 200 Hz; the reads arrive at uneven times)
EDGE = 8  # grid points cut at each end of a look (40 ms at 200 Hz): the one-sided ends of the second difference (#994)


class Kinematics(Protocol):
    """The FK a look reads through: crank angles (rad) -> pose [x, y, z mm, roll, pitch, yaw deg], Newton from `guess` (kin.crank.CrankIK)."""

    def forward(self, q: NDArray[np.float64], guess: NDArray[np.float64]) -> NDArray[np.float64]: ...


@dataclass(frozen=True)
class Injection:
    """A detector-only zero offset per leg (deg of crank angle): the watch's believed zeros differ from the control zeros, for a live test of the
    watch. It moves the watch's input only; the control, the motion and the zeros state never see it (a fault-injection hook, the coordinator's)."""

    offsets_deg: tuple[float, ...]  # one per leg, legs 0..5

    def __post_init__(self) -> None:
        if len(self.offsets_deg) != 6 or not all(math.isfinite(x) for x in self.offsets_deg):
            raise ValueError(f"an injection needs six finite offsets, one per leg; got {self.offsets_deg}")

    @staticmethod
    def parse(spec: str) -> Injection:
        """`leg=deg,...` (e.g. `2=10` or `0=10,3=-5`): a leg not named gets 0. ValueError on a bad leg, a repeated leg, or nothing named."""
        offsets = [0.0] * 6
        named: set[int] = set()
        for part in spec.split(","):
            leg_s, sep, deg_s = part.strip().partition("=")
            if not sep:
                raise ValueError(f"an injection is `leg=deg`; got {part.strip()!r}")
            leg = int(leg_s)
            if not 0 <= leg < 6 or leg in named:
                raise ValueError(f"an injection names each leg 0..5 once; got leg {leg}")
            deg = float(deg_s)
            if not math.isfinite(deg):
                raise ValueError(f"an injection's offset is a finite deg; got {deg_s!r}")
            offsets[leg] = deg
            named.add(leg)
        if not named:
            raise ValueError("an injection names at least one leg")
        return Injection(tuple(offsets))

    def apply(self, q: NDArray[np.float64]) -> NDArray[np.float64]:
        """The believed crank angles (rad): the reads plus the offsets, as a new array (the reads are not changed)."""
        return np.asarray(q, float) + np.radians(np.asarray(self.offsets_deg, float))


@dataclass(frozen=True)
class Watch:
    threshold_deg: float | None = THRESHOLD_DEG
    streak: int = 0
    inject: Injection | None = (
        None  # set by a live test only; cleared on restart (the watch is in memory, never persisted)
    )


def label(status: str, w: Watch) -> str:
    """The status as the watch raises it: prefixed `injected` while an injection is active, so no one reads it as a real doubt."""
    return f"injected {status}" if w.inject is not None else status


def may_doubt(w: Watch) -> bool:
    """Whether a doubt this watch raises may write doubted zeros: never while an injection is active."""
    return w.inject is None


def step(w: Watch, residual_deg: float) -> tuple[Watch, str]:
    """One look's residual (deg; inf: the reads close no pose) -> (the watch after it, its status)."""
    if w.threshold_deg is None:
        raise ValueError("the tilt watch has no threshold: THRESHOLD_DEG (#992) is its only setting")
    if math.isinf(residual_deg):
        return w, label(UNCLOSED, w)
    streak = w.streak + 1 if residual_deg > w.threshold_deg else 0
    status = DOUBT if streak >= CONFIRM_HOLDS else SUSPECT if streak else OK
    return replace(w, streak=streak), label(status, w)


def look_residual(
    cal: imucal.Cal,
    ik: Kinematics,
    t: NDArray[np.float64],
    q: NDArray[np.float64],
    f: NDArray[np.float64],
    *,
    fresh: bool,
    inject: Injection | None = None,
) -> tuple[float, NDArray[np.float64] | None]:
    """One look's tilt residual (deg; inf: the reads close no pose) and its direction: the small rotation (deg, about the plate's x and y) that
    takes the vertical the reads' FK predicts onto the one the accelerometer measures (None when no pose closes). The direction is what tells
    a lean of the plate from a model's error afterwards (#1085: a residual logged without it could not be decomposed).

    t (n,) s, increasing, n >= 3; q (n, 6) rad: the crank angles the encoders read; f (n, 3) g: the accelerometer's raw reading in its own
    axes. `fresh` is whether the IMU calibration still stands against the zeros (imucal.stale): a stale calibration is refused, not judged.
    The lever arm `cal.r_mm` (the IMU's place in the plate frame, mm) is required: it is what the motion term is built from. `inject` (a live
    test's, `Watch.inject`) moves the believed crank angles only: the reads themselves are not changed."""
    if not fresh:
        raise ValueError(
            "the IMU calibration is stale (older than the zeros): measure it again (imurec level) before the tilt watch judges"
        )
    if cal.r_mm is None:
        raise ValueError(
            "the IMU's place on the plate (the lever arm r_mm) is not stored: the tilt watch cannot subtract the motion without it"
        )
    t, q, f = np.asarray(t, float), np.asarray(q, float), np.asarray(f, float)
    if t.ndim != 1 or len(t) < 3 or not np.all(np.diff(t) > 0):
        raise ValueError("a look needs at least 3 reads at strictly increasing times")
    if q.shape != (len(t), 6) or f.shape != (len(t), 3):
        raise ValueError(
            f"a look needs q (n, 6) and f (n, 3) for its n reads; got {q.shape} and {f.shape} for n = {len(t)}"
        )
    if inject is not None:
        q = inject.apply(q)
    tg, qg, fg = _on_grid(t, q, f)
    if len(tg) <= 2 * EDGE:
        raise ValueError(
            f"a look needs more than {2 * EDGE} grid points at {RATE_HZ:.0f} Hz: this one spans {t[-1] - t[0]:.3f} s"
        )
    try:  # CAD FK: [x, y, z mm, roll, pitch, yaw deg] per grid point, from pose 0 and the far seeds (#1085), the one pose they agree on (#1093)
        grid = np.array([forward_unique(ik, qi, FK_STARTS) for qi in qg])
    except ValueError:
        return math.inf, None
    rot = np.stack([pose_rotation(p[3], p[4], p[5]) for p in grid])  # (n, 3, 3): plate -> base
    place = grid[:, :3] + np.einsum("nij,j->ni", rot, cal.r_mm)  # mm: the IMU in the base frame
    dt = 1.0 / RATE_HZ
    accel = (
        np.gradient(np.gradient(place, dt, axis=0, edge_order=2), dt, axis=0, edge_order=2) / G_MM
    )  # g: the IMU's own acceleration
    predicted = np.einsum(
        "nji,nj->ni", rot, cal.up + accel
    )  # R^T (up + a/g): what the accelerometer reads, in the plate frame
    measured = cal.specific_force(fg) @ cal.A.T  # the same, from the reading: (A s) in the plate frame
    k = slice(EDGE, -EDGE)
    p: NDArray[np.float64] = np.asarray(predicted[k].mean(0), float)
    m: NDArray[np.float64] = np.asarray(measured[k].mean(0), float)
    u, v = p / np.linalg.norm(p), m / np.linalg.norm(m)
    turn: NDArray[np.float64] = np.degrees(
        np.array([u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2]])
    )  # (small angles: the cross product's x, y are the rotation's)
    return float(_angle_deg(p[None], m[None])[0]), turn


def look_residual_deg(
    cal: imucal.Cal,
    ik: Kinematics,
    t: NDArray[np.float64],
    q: NDArray[np.float64],
    f: NDArray[np.float64],
    *,
    fresh: bool,
    inject: Injection | None = None,
) -> float:
    """`look_residual`'s angle alone (deg; inf: the reads close no pose)."""
    return look_residual(cal, ik, t, q, f, fresh=fresh, inject=inject)[0]


def _on_grid(
    t: NDArray[np.float64], q: NDArray[np.float64], f: NDArray[np.float64]
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    """The reads on the uniform RATE_HZ grid over the look: the crank angles interpolated; the accelerometer averaged over the reads nearest
    each grid point, and a grid point with none interpolated from its neighbours (the link's arrival times are not uniform)."""
    n = math.floor((float(t[-1]) - float(t[0])) * RATE_HZ) + 1
    tg: NDArray[np.float64] = float(t[0]) + np.arange(n, dtype=np.float64) / RATE_HZ
    qg: NDArray[np.float64] = np.empty((n, q.shape[1]), dtype=np.float64)
    for j in range(q.shape[1]):
        qg[:, j] = np.interp(tg, t, q[:, j])
    nearest: NDArray[np.intp] = np.clip(np.rint((t - t[0]) * RATE_HZ).astype(np.intp), 0, n - 1)
    sums: NDArray[np.float64] = np.zeros((n, 3), dtype=np.float64)
    counts: NDArray[np.float64] = np.zeros(n, dtype=np.float64)
    np.add.at(sums, nearest, f)
    np.add.at(counts, nearest, 1.0)
    have = counts > 0
    if have.sum() < 2:
        raise ValueError("a look needs accelerometer reads across it: at least two grid points have one")
    fg: NDArray[np.float64] = np.empty((n, 3), dtype=np.float64)
    for c in range(3):
        fg[:, c] = np.interp(tg, tg[have], sums[have, c] / counts[have])
    return tg, qg, fg


def _angle_deg(a: NDArray[np.float64], b: NDArray[np.float64]) -> NDArray[np.float64]:
    """deg between each row of a and the matching row of b."""
    a = a / np.linalg.norm(a, axis=1, keepdims=True)
    b = b / np.linalg.norm(b, axis=1, keepdims=True)
    return np.degrees(np.arccos(np.clip(np.sum(a * b, axis=1), -1.0, 1.0)))
