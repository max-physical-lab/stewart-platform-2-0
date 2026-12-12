"""Sources of the plate's pose: each one a measurement with parameters of its own, plugged into the identification core
(host/cal/geomsolve.py) and into the live estimate (Follow, the skip watch) the same way.

A source owns: what it observes (`Obs`), its own parameter blocks (each with a prior and a finite-difference step), the
prediction of an observation from the plate's pose (`predict`), and the pose from one observation (`estimate`). The mechanism
(kin/mech.py) owns the cranks; a source never sees a crank angle.

    host/sense/lens.py    the camera's lens: K and distortion, raw pixel <-> the model camera's ideal pixel
    host/sense/board.py   VisionBoard: lens, camera mount (permanent), target definition, target map (per printed board), placement
    host/sense/imu.py     PlateIMU: the plate's accelerometers at rest (roll and pitch against gravity): the base's level, mounts, biases

A source that cannot place a still by itself (too few corners, an IMU's roll and pitch alone) raises NotPlaceable from `estimate`; the
core then places it by the next source or the encoders. Any other error is a fault and propagates.

To come with the hardware: the IMUs' capture (a still's mean specific force, the gyros' live stream), manual references (a jig, a level).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import ArrayLike, NDArray

if TYPE_CHECKING:
    from kin.crank import CrankIK
    from kin.lash import LashIK


class NotPlaceable(ValueError):
    """A source's observation that does not fix the plate's pose by itself."""


def reached_angles(ik: CrankIK | LashIK, pose: ArrayLike, corners: int) -> NDArray[np.float64]:
    """The cranks' angles (rad) at `pose`, or NotPlaceable when a leg cannot close there (the one rule: a plate on another flat of the board's turned pose,
    which no leg reaches, is no pose to judge or to follow, whatever the corners' rms; #672). `ik`: a kin.crank.CrankIK (or kin.lash.LashIK), `corners`: how many corners gave it."""
    angles, reached = ik.reach(pose)  # pyright: ignore[reportUnknownMemberType]  # (kin's reach is annotated with a bare np.ndarray)
    if not reached.all():
        legs = ", ".join(str(i) for i in np.flatnonzero(~reached))
        raise NotPlaceable(f"no leg reaches the pose the {corners} corners give (leg {legs})")
    return angles
