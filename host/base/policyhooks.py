"""What a Balance policy (host/session/modes.py `Policy`: a plain callable (t, estimate) -> pose) may offer beyond being called: each a runtime
Protocol, so `isinstance` says whether it does (a missing attribute is never read as a default). Here, below the layers that ask
(host/session, host/emu, host/served)."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

import numpy as np

from control.loopmargin import LoopMargin
from kin.tilt import TiltCone


@runtime_checkable
class Goals(Protocol):
    """A policy that names where it rests the ball at time t (mm, plate); one without rests it at the centre."""

    def goal(self, t: float) -> np.ndarray: ...


@runtime_checkable
class Targets(Protocol):
    """A policy that can be told where the ball is to go (control/balancer.py Balancer): the target `r`, a point to rest at or a path to follow from t0
    on, one that `check_path` did not refuse (ValueError, with the numbers)."""

    r: np.ndarray

    def set_target(self, xy) -> None: ...

    def check_path(self, path, reach: float) -> None: ...

    def set_path(self, path, t0: float) -> None: ...


@runtime_checkable
class Follows(Protocol):
    """A policy that says which path the ball is led along now (control/reference.py Path; None: none)."""

    path: Any


@runtime_checkable
class Throws(Protocol):
    """A policy that can take the ball through a point at a velocity (mm, mm/s) and let go of it there."""

    def throw(self, xy, v) -> None: ...


@runtime_checkable
class Coasts(Protocol):
    """A policy that can say where the ball of an estimate would be, and how fast (mm, mm/s), once the plate has gone to rest from now on, and whether
    it has (`est`: no ball, and the bias to rest against)."""

    def coast(self, est: dict) -> tuple[np.ndarray, np.ndarray]: ...

    def rests(self, est: dict) -> bool: ...


@runtime_checkable
class Coned(Protocol):
    """A host mode whose every pose near its base lies in one certified tilt cone (kin/tilt.py TiltCone); None: nothing certified but its chords."""

    cone: TiltCone | None


@runtime_checkable
class StateFeedback(Protocol):
    """A policy that is a linear feedback law (control/balancer.py Balancer): its gains (None: not bound yet), the shaper's corner (rad/s) and the
    drives' lag (s), which say how late its command may reach the plate (control/loopmargin.py)."""

    K: Any
    omega: float
    lag: float


@runtime_checkable
class Policed(Protocol):
    """A host mode that runs a policy (host/session/modes.py Balance)."""

    policy: Any


@runtime_checkable
class ClosesLoop(Protocol):
    """A host mode whose next command depends on what the plate did with the last ones (host/session/modes.py Balance). A mode without it (a Go, a
    script, a hand's stream) sends poses that mean the same however late the plate is in them."""

    def loop_margin(self) -> LoopMargin | None:
        """How old the command the plate follows may be, and one turn of the loop; None while no loop is closed."""
        ...
