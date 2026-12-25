"""The modes a `Host` runs, asked each tick (`Host.mode`): Hold(pose) and Follow(f), a scripted trajectory. host/session/host.py
re-exports them, so `from host.session.host import Hold` keeps working. The protocol they meet, `Mode`, is host.py's: it names Host, and
a mode that names Host here would close a cycle (host.py imports this module)."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

import numpy as np
from numpy.typing import ArrayLike

from kin.crank import ZERO


class Hold:
    """Hold one pose. `label`: the session mode this hold stands for (host/contract/modereg.py): "idle", or the run it was left by (a finished move
    is still `move` to the page until a Stop, host/served/realframe.py mode_of)."""

    frame = None  # (takes no camera frames)

    def __init__(self, pose: ArrayLike = ZERO, label: str = "idle"):
        self.target, self.label = np.array(pose, float), label

    def pose(self, t: float, host: object) -> np.ndarray:
        return self.target


def at_rest(session: Any) -> bool:
    """The host drives nothing: it holds. Said by what the host does, not by the mode's name: a finished move's hold keeps the label `move`, and holding
    is how every piece of work ends (#1084, #1086). A brake to rest is a Hold too (host/session/brake.py)."""
    return isinstance(session.host.mode, Hold)


@runtime_checkable
class Ends(Protocol):
    """A mode that keeps why it ended, for what is told of its end (host/served/realmove.py Go): `cut`, what ended it before its time was up;
    `dropped`, why the daemon did not carry it out."""

    cut: str | None
    dropped: str | None


def cut(host: Any, why: str | None) -> None:
    """`why` (None: its own end) ends what `host` drives, which the caller is about to replace or hold: kept on a mode that keeps it, the first alone."""
    mode = host.mode
    if isinstance(mode, Ends) and mode.cut is None:
        mode.cut = why


class Follow:
    """A trajectory f(t − t0) -> pose, t0 = its first tick; holds f(duration) after."""

    frame = None  # (takes no camera frames)
    label = "idle"  # (no session mode: a tool's trajectory)

    def __init__(self, f, duration: float = np.inf):
        self.f, self.duration, self.t0 = f, duration, None

    def pose(self, t: float, host: object) -> np.ndarray:
        self.t0 = t if self.t0 is None else self.t0
        return np.asarray(self.f(min(t - self.t0, self.duration)), float)
