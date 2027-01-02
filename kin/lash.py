"""The transmission's backlash as the identified legs carry it (12-01, the vision calibration's model: CAD's legs, each crank's zero,
each drive's backlash). Leg i's crank sits beta_i/2 to the side its gravity load holds it on, off the angle its encoder implies:

    crank = encoder + beta/2 · tanh(load(pose) / BAND)

load: the crank torque that holds a downward force on the plate, J^-T [0, 0, -1, 0, 0, 0] (J = dq/dpose, rad per mm and deg; its sign is
the side, its size how firmly), by statics: each rod a two-force member (a U joint at the crank, a ball at the plate), the six rod forces
balance a unit force down at the plate's center (one 6×6 solve), a crank's torque its rod's force on the crank's arm about its axis
(equal to J^-T of the finite-difference Jacobian to 1e-8, at a twelfth of its IK calls). Measured against the full gravity model
(plate and legs, mech/dynamics.py) over the record geom-1201d's and 300 drawn from the task box: the same side for 99.8%, the others within 0.025 N·m of none (no side either way).
The tanh: a side's change is a ramp, not a step (a step of beta in one tick is an acceleration the guard stops: host/safety/accel.py);
the controlled scan along a load's reversal (geom-1201d, legs 3-5) had each change within |load| < ~5 (leg 3's not repeatable inside).

LashIK wraps the legs' CrankIK (kin/mech.py ik_of: zeros and geometry) so that a reader of a still's encoder angles sees the backlash:
reach/solve give the encoders' angles for a pose, forward the pose for the encoders' (the judge, the identification, the recorder). The
host does not drive through it: it takes the backlash as part of its trim's target (host/session/host.py use_ik, _retrim), ramped within the
trim's share of the acceleration cap (host/rules/level.py; at speed a static load is not the drive's, and a ramp crossing the band at a fast
move's pace would ask ~2500 deg/s² of the cap's 5000). Statics needs every rod: a pose where a leg does not reach, or a singular one, is
unreachable for every leg here (no load to say where a backlash rests)."""

from __future__ import annotations

import numpy as np

from . import crankkernel as KK

BAND = 2.0  # load units: a side's change spread over about ±2·BAND (the scan's ±4)
DOWN = np.array([0.0, 0.0, -1.0, 0.0, 0.0, 0.0])
FK_PASSES, FK_TOL = (
    3,
    1e-8,
)  # forward's passes (the offset moves ~0.02 of beta per mm: 1e-2 → 1e-6 → 1e-10 rad), and the rad it must reach
GEOMETRY = (
    "center",
    "n",
    "pivot",
    "c",
    "e1",
    "e2",
    "w",
    "rod",
    "upper",
    "branch",
)  # what LashIK reads through to its legs


def load(ik, pose, q=None) -> np.ndarray:
    """(6,) the crank torque holding a downward force on the plate at `pose` (sign: the side), by `ik`'s legs (a CrankIK: its own crank
    angles q at the pose, reached here when not given). ValueError where a leg does not reach; LinAlgError at a singular pose."""
    pose = np.asarray(pose, float)
    if q is None:
        q, ok = ik.reach(pose)
        if not ok.all():
            raise ValueError(f"load: a leg does not reach {np.round(pose, 2).tolist()}")
    return KK.load(
        np.ascontiguousarray(q, float), np.ascontiguousarray(pose), ik.center, DOWN, ik._K, ik.w
    )  # the rod forces on the plate that balance the unit force, as each crank's torque


def crank_ik(ik):
    """The CrankIK under `ik`: a LashIK wraps one (`.geo`); a CrankIK is its own."""
    return ik.geo if isinstance(ik, LashIK) else ik


class LashIK:
    """A CrankIK whose angles are the encoders' with each drive's backlash `beta` (rad, 6) taken in. Geometry and the rest: the CrankIK's."""

    def __init__(self, ik, beta):
        self.geo, self.beta = ik, np.asarray(beta, float)

    def __getattr__(
        self, name
    ):  # the legs' geometry only: an IK method not here would read encoder angles as the legs' own
        if name in GEOMETRY:
            return getattr(self.geo, name)
        raise AttributeError(f"LashIK has no {name!r} (the legs' CrankIK: .geo)")

    def offset(self, pose, q=None) -> np.ndarray:
        """(6,) crank − encoder (rad) at `pose` (q: the legs' crank angles there with every leg reached, if known; else reached here).
        ValueError where a leg does not reach or the pose is singular (no load there to rest on)."""
        try:
            return self.beta / 2 * np.tanh(load(self.geo, pose, q) / BAND)
        except np.linalg.LinAlgError as e:
            raise ValueError(
                f"backlash: a singular pose {np.round(np.asarray(pose, float), 2).tolist()} (no load to rest on)"
            ) from e

    def offset_at(self, quat, mm) -> np.ndarray:
        """`offset` for a plate at the quaternion `quat` (w, x, y, z) and `mm` off its center, compiled."""
        g = self.geo
        try:
            ok, off = KK.offset_at(
                np.ascontiguousarray(quat),
                np.ascontiguousarray(mm),
                g.center,
                g._K,
                g.branch,
                DOWN,
                g.w,
                self.beta,
                BAND,
            )
        except np.linalg.LinAlgError as e:
            raise ValueError("backlash: a singular pose (no load to rest on)") from e
        if not ok:
            raise ValueError("backlash: a leg does not reach (no load to rest on)")
        return off

    def reach(self, pose, prev=None, branch=None) -> tuple[np.ndarray, np.ndarray]:
        """(encoder angles, ok per leg); ok False for every leg where any one does not reach or the pose is singular (the backlash's side
        needs every rod's force), the angles then the legs' own (prev's fallback where one does not close)."""
        q, ok = self.geo.reach(pose, prev, branch)
        if not ok.all():
            return q, np.zeros_like(ok)
        try:
            return q - self.offset(pose, q), ok
        except ValueError:
            return q, np.zeros_like(ok)

    def solve(self, pose, prev=None, branch=None) -> np.ndarray:
        q = self.geo.solve(pose, prev, branch)
        return q - self.offset(pose, q)

    def jacobian(self, pose, branch=None) -> np.ndarray:
        """The legs' dq/dx (the backlash's own slope left out: beta/2 over a load change of ~2·BAND, against the crank's)."""
        return self.geo.jacobian(pose, branch)

    def forward(self, q, guess=None, tol: float = 1e-10, iters: int = 12) -> np.ndarray:
        """The pose for encoder angles q: the legs' FK of q + offset, the offset at the pose found (twice: it moves little with the pose)."""
        q = np.asarray(q, float)
        x = np.zeros(6) if guess is None else np.asarray(guess, float)
        for _ in range(FK_PASSES):
            x = self.geo.forward(q + self.offset(x), x, tol, iters)
        if not (r := np.abs(self.reach(x)[0] - q)).max() <= FK_TOL:  # (not `>`: a NaN is no pose)
            raise ValueError(
                f"backlash FK: {FK_PASSES} passes leave {np.degrees(r.max()):.2e} deg (> {np.degrees(FK_TOL):.0e}) at q = {list(q)}"
            )
        return x

    # (no `folded`: legs past their toggle are off the branch the statics is on)
