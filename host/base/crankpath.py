"""A pose path through the crank IK: the sampled crank angles of a path (host/safety/accel.py's cap reads them, and
host/cal/zerogate.py's planned-rate bound). Pure: the IK is asked through the Reacher it is given."""

from collections.abc import Iterable
from typing import Protocol

import numpy as np
from numpy.typing import ArrayLike, NDArray


class Reach(Protocol):
    """The crank IK's reach (kin/crank.py CrankIK.reach): the crank angles (rad) of a pose on the branch `prev` keeps, and per leg
    whether it closes."""

    def __call__(
        self, pose: NDArray[np.float64], prev: NDArray[np.float64] | None = None
    ) -> tuple[NDArray[np.float64], NDArray[np.bool_]]: ...


class Reacher(Protocol):
    """An object with the crank IK's reach (kin/crank.py CrankIK): the paths are walked through it."""

    reach: Reach


def crank_path(ik: Reacher, poses: Iterable[ArrayLike], rate: float) -> NDArray[np.float64]:
    """K×6 crank angles (deg) of a pose path sampled at the tick (rate, Hz), through the IK in its own branch (prev keeps it continuous).
    ValueError naming the sample where a leg cannot close."""
    prev: NDArray[np.float64] | None = None
    out: list[NDArray[np.float64]] = []
    for k, pose in enumerate(poses):
        q, ok = ik.reach(np.asarray(pose, float), prev=prev)
        if not ok.all():
            raise ValueError(
                f"the path leaves the crank's reach at t = {k / rate:.4f} s (leg {int(np.flatnonzero(~ok)[0])})"
            )
        out.append(np.degrees(q))
        prev = q
    return np.array(out)
