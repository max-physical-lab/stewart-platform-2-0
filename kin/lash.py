"""The transmission's backlash as the identified legs carry it (12-01, the vision calibration's model: CAD's legs, each crank's zero,
each drive's backlash). Leg i's crank sits beta_i/2 to the side its gravity load holds it on, off the angle its encoder implies:

    crank = encoder + beta/2 · tanh(load(pose) / BAND)

load: the crank torque that holds a downward force on the plate, J^-T [0, 0, -1, 0, 0, 0] (J = dq/dpose, rad per mm and deg; its sign is
the side, its size how firmly). Measured against the full gravity model (plate and legs, mech/dynamics.py) over the record geom-1201d's
poses and 300 drawn from the task box: the same side for 99.8%, the others within 0.025 N·m of none (no side either way).
The tanh: a side's change is a ramp, not a step (a step of beta in one tick is an acceleration the guard stops: host/safety/accel.py);
the controlled scan along a load's reversal (geom-1201d, legs 3-5) had each change within |load| < ~5 (leg 3's not repeatable inside).

LashIK wraps the legs' CrankIK (kin/mech.py ik_of: zeros and geometry) so that every reader of encoder angles sees the backlash:
reach/solve give the encoders' angles for a pose, forward the pose for the encoders' (the host, the judge, the identification)."""

from __future__ import annotations

import numpy as np

BAND = 2.0  # load units: a side's change spread over about ±2·BAND (the scan's ±4)
SD = float(np.radians(3.0))  # the identification's prior on a leg's beta (rad): about its measured 0.7-2.3 deg
DOWN = np.array([0.0, 0.0, -1.0, 0.0, 0.0, 0.0])


def load(ik, pose) -> np.ndarray:
    """(6,) the crank torque holding a downward force on the plate at `pose` (sign: the side), by `ik`'s legs."""
    return np.linalg.solve(np.asarray(ik.jacobian(np.asarray(pose, float)), float).T, DOWN)


class LashIK:
    """A CrankIK whose angles are the encoders' with each drive's backlash `beta` (rad, 6) taken in. Geometry and the rest: the CrankIK's."""

    def __init__(self, ik, beta):
        self.geo, self.beta = ik, np.asarray(beta, float)

    def __getattr__(self, name):  # (center, n, pivot, c, e1, e2, upper, w, branch: the legs' geometry)
        return getattr(self.geo, name)

    def offset(self, pose) -> np.ndarray:
        """(6,) crank − encoder (rad) at `pose`: zero where a leg does not reach (no load there to rest on)."""
        try:
            return self.beta / 2 * np.tanh(load(self.geo, pose) / BAND)
        except (ValueError, np.linalg.LinAlgError):
            return np.zeros_like(self.beta)

    def reach(self, pose, prev=None, branch=None) -> tuple[np.ndarray, np.ndarray]:
        q, ok = self.geo.reach(pose, prev, branch)
        return (q - self.offset(pose), ok) if ok.all() else (q, ok)

    def solve(self, pose, prev=None, branch=None) -> np.ndarray:
        return self.geo.solve(pose, prev, branch) - self.offset(pose)

    def jacobian(self, pose, prev=None, branch=None) -> np.ndarray:
        """The legs' dq/dx (the backlash's own slope left out: beta/2 over a load change of ~2·BAND, against the crank's)."""
        return self.geo.jacobian(pose, prev, branch)

    def forward(self, q, guess=None, tol: float = 1e-10, iters: int = 12, chord: bool = True) -> np.ndarray:
        """The pose for encoder angles q: the legs' FK of q + offset, the offset at the pose found (twice: it moves little with the pose)."""
        q = np.asarray(q, float)
        x = np.zeros(6) if guess is None else np.asarray(guess, float)
        for _ in range(2):
            x = self.geo.forward(q + self.offset(x), x, tol, iters, chord)
        return x

    def folded(self, q, guesses, tol: float = 1e-10, steps: int = 40):
        return self.geo.folded(np.asarray(q, float) + self.offset(guesses[0]), guesses, tol, steps)
