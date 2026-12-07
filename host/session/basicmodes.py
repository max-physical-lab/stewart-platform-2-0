"""The modes a `Host` runs, asked each tick (`Host.mode`): Hold(pose) and Follow(f), a scripted trajectory. host/session/host.py
re-exports them, so `from host.session.host import Hold` keeps working."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Protocol

import numpy as np
from numpy.typing import ArrayLike

from kin.crank import ZERO

if TYPE_CHECKING:
    from host.session.host import Host


class Mode(Protocol):
    """What the host asks its mode each tick. `frame`: the camera frames it takes (host/session/modes.py Balance), None for a mode that takes none."""

    @property
    def frame(self) -> Callable[[Any, Host], None] | None: ...

    def pose(self, t: float, host: Host) -> np.ndarray: ...


class Hold:
    """Hold one pose."""

    frame = None  # (takes no camera frames)

    def __init__(self, pose: ArrayLike = ZERO):
        self.target = np.array(pose, float)

    def pose(self, t: float, host: Host) -> np.ndarray:
        return self.target


class Follow:
    """A trajectory f(t − t0) -> pose, t0 = its first tick; holds f(duration) after."""

    frame = None  # (takes no camera frames)

    def __init__(self, f, duration: float = np.inf):
        self.f, self.duration, self.t0 = f, duration, None

    def pose(self, t: float, host: Host) -> np.ndarray:
        self.t0 = t if self.t0 is None else self.t0
        return np.asarray(self.f(min(t - self.t0, self.duration)), float)
