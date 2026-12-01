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

from ..link.wiremsg import Status
from .powerrules import View


class EncoderReads(Protocol):
    """The host's encoder reads (host/session/host.py Reading): each drive's crank angle (rad) and its rate (rad/s)."""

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
    """The served machine's status and link facts (host/machine/realmachine.py RealMachine; host/machine/absent.py AbsentMachine has the same
    four, for a device that is not plugged in)."""

    qok: int
    lost: str | None
    hold_enable: str | None

    def status(self) -> Status: ...


class CrankEngine(Protocol):
    """The crank-level rig's engine (host/cranklevel/rigengine.py Engine): its machine and its runner."""

    @property
    def m(self) -> MachineLike: ...

    @property
    def runner(self) -> RunnerFailed: ...


class RunnerFailed(Protocol):
    """The served runner's failure (host/served/realrun.py RealRunner.failed: why its host died, None while it runs)."""

    failed: str | None


def view(host: HostLike, machine: MachineLike, *, failed: str | None = None,
         lock: contextlib.AbstractContextManager[object] | None = None) -> View:
    """The platform's View: the pose the encoders give (host.reads) and the link's facts."""
    try:
        st = machine.status()
    except RuntimeError as e:  # (LinkError: no STATUS yet)
        return View("unknown", link_lost=str(e), host_dead=failed)
    with lock if lock is not None else contextlib.nullcontext():
        speed = None if host.enc is None else float(np.abs(host.enc.qd).max())
    return View(st.state, tuple(st.drives), bool(st.clearable), int(machine.qok), machine.lost,
                host.lost, host_dead=failed, crank_speed=speed, held=machine.hold_enable)


def crank(eng: CrankEngine, now: float) -> View:
    """The crank-level rig's View (host/cranklevel/rigengine.py): no platform pose, so no pose_lost. The caller holds the engine's lock."""
    failed = eng.runner.failed
    try:
        st = eng.m.status()
    except RuntimeError as e:  # (LinkError: no STATUS yet)
        return View("unknown", link_lost=str(e), host_dead=failed)
    return View(st.state, tuple(st.drives), bool(st.clearable), int(eng.m.qok), eng.m.lost,
                host_dead=failed, held=eng.m.hold_enable)
