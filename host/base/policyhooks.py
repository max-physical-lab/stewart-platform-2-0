"""What a Balance policy (host/session/modes.py `Policy`: a plain callable (t, estimate) -> pose) may offer beyond being called: each a runtime
Protocol, so `isinstance` says whether it does (a missing attribute is never read as a default). Here, below the layers that ask
(host/session, host/emu, host/served)."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

import numpy as np

from kin.tilt import TiltCone


@runtime_checkable
class Goals(Protocol):
    """A policy that names where it rests the ball at time t (mm, plate); one without rests it at the centre."""

    def goal(self, t: float) -> np.ndarray: ...


@runtime_checkable
class Targets(Protocol):
    """A policy whose rest point can be moved (control/balancer.py Balancer): the target `r` and `set_target`."""

    r: np.ndarray

    def set_target(self, xy) -> None: ...


@runtime_checkable
class Coned(Protocol):
    """A host mode whose every pose near its base lies in one certified tilt cone (kin/tilt.py TiltCone); None: nothing certified but its chords."""

    cone: TiltCone | None


@runtime_checkable
class Policed(Protocol):
    """A host mode that runs a policy (host/session/modes.py Balance)."""

    policy: Any
