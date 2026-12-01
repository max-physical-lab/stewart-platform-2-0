"""The one builder of host/safety/powerrules.py's View: what the machine and the host say at one instant.

Read by the real Session, the sim's commands, the frames (power_can) and the crank-level rig. `lock` is the tick's (the real
runner's: the encoder reads are the tick's state, as host/served/realsession.py has always taken it); the sim's session thread needs none.
A status the link cannot give (LinkError before the first STATUS) is a View in state "unknown": every action but Stop refused.
"""

from __future__ import annotations

import contextlib
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from ..link.wiremsg import QOK_ALL
from ..machine import Status
from .powerrules import View


class EncoderReads(Protocol):
    """The host's encoder reads (host/host.py Reading): each drive's crank angle (rad) and its rate (rad/s)."""

    @property
    def q(self) -> NDArray[np.float64]: ...

    @property
    def qd(self) -> NDArray[np.float64]: ...


class HostLike(Protocol):
    """What the view reads off the host: the reason its pose is lost (None: it has one) and its encoder reads."""

    @property
    def lost(self) -> str | None: ...

    @property
    def enc(self) -> EncoderReads | None: ...


class MachineLike(Protocol):
    """The machine's status (host/machine.py Machine). The real link's facts (qok, lost, hold_enable) and the simulated machine's lack
    of them are read with getattr."""

    def status(self) -> Status: ...


class CrankEngine(Protocol):
    """The crank-level rig's engine (host/cranklevel/rigengine.py Engine): its machine and its runner."""

    @property
    def m(self) -> MachineLike: ...

    @property
    def runner(self) -> object: ...


def view(host: HostLike, machine: MachineLike, *, failed: str | None = None,
         lock: contextlib.AbstractContextManager[object] | None = None) -> View:
    """The platform's View: the pose the encoders give (host.reads) and the link's facts."""
    try:
        st = machine.status()
    except RuntimeError as e:  # (LinkError: no STATUS yet)
        return View("unknown", link_lost=str(e), host_dead=failed)
    with lock if lock is not None else contextlib.nullcontext():
        speed = None if host.enc is None else float(np.abs(host.enc.qd).max())
    return View(st.state, tuple(st.drives), bool(st.clearable), int(getattr(machine, "qok", QOK_ALL)), getattr(machine, "lost", None),
                host.lost, host_dead=failed, crank_speed=speed, held=getattr(machine, "hold_enable", None))


def crank(eng: CrankEngine, now: float) -> View:
    """The crank-level rig's View (host/cranklevel/rigengine.py): no platform pose, so no pose_lost. The caller holds the engine's lock."""
    failed = getattr(eng.runner, "failed", None)
    try:
        st = eng.m.status()
    except RuntimeError as e:  # (LinkError: no STATUS yet)
        return View("unknown", link_lost=str(e), host_dead=failed)
    return View(st.state, tuple(st.drives), bool(st.clearable), int(getattr(eng.m, "qok", QOK_ALL)), getattr(eng.m, "lost", None),
                host_dead=failed, held=getattr(eng.m, "hold_enable", None))
