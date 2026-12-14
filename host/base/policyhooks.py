"""What a Balance policy (host/session/modes.py `Policy`: a plain callable (t, estimate) -> pose) may offer beyond being called: each a runtime
Protocol, so `isinstance` says whether it does (a missing attribute is never read as a default). Here, below the layers that ask
(host/session, host/emu, host/served)."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

import numpy as np


@runtime_checkable
class Sees(Protocol):
    """A policy that reads the encoders (control/balancer.py does not: most have none)."""

    def see(self, reads) -> None: ...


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
class Regains(Protocol):
    """A policy built on the ball's acceleration gain that takes it read anew (control/balancer.py Balancer: G = 1/(1 + k))."""

    def regain(self, k: float) -> None: ...


@runtime_checkable
class Policed(Protocol):
    """A host mode that runs a policy (host/session/modes.py Balance)."""

    policy: Any
