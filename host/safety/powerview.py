"""The one builder of host/safety/powerrules.py's View: what the machine and the host say at one instant.

Read by the real Session, the sim's commands, the frames (power_can). `lock` is the tick's (the real
runner's: the encoder reads are the tick's state, as host/served/realsession.py has always taken it); the sim's session thread needs none.
A status the link cannot give (LinkError before the first STATUS) is a View in state "unknown": every action but Stop refused.
"""

from __future__ import annotations

import contextlib
import math
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from ..machine.machine import SLIPPED, MachineView
from .powerrules import View


class EncoderReads(Protocol):
    """The host's encoder reads (host/session/host.py Reading): each drive's read time (G474 s; NaN: no read), crank angle (rad) and rate
    (rad/s; NaN: not known)."""

    @property
    def t(self) -> NDArray[np.float64]: ...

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


class Viewed(MachineView, Protocol):
    """A session's machine: its link's view and why its zeros are doubted."""

    zeros_unverified: str | None


def fastest_crank(enc: EncoderReads) -> float | None:
    """The fastest crank among the legs that read (None: none does): one unread leg (NaN) must not hide the others' speed from the at-rest
    refusal (NaN > REST is False). A leg that reads with no speed yet (its first read) is not known to be at rest: inf. A leg that reads no
    more is left out: its rate stays the one of its last two reads (Reading.update) and would say for ever that it moves (#1968)."""
    reads, mag = np.isfinite(enc.t), np.abs(enc.qd)
    if (reads & ~np.isfinite(mag)).any():
        return math.inf
    return float(mag[reads].max()) if reads.any() else None


def view(
    host: HostLike,
    machine: Viewed,
    *,
    failed: str | None = None,
    lock: contextlib.AbstractContextManager[object] | None = None,
    recal: tuple[int, ...] | None = None,
) -> View:
    """The platform's View: the pose the encoders give (host.reads) and the link's facts."""
    try:
        st = machine.status()
    except RuntimeError:  # (LinkError: no STATUS yet)
        return View("unknown", host_dead=failed)
    with lock if lock is not None else contextlib.nullcontext():
        speed = None if host.enc is None else fastest_crank(host.enc)
        pose_lost = (
            host.lost
        )  # (one instant: a tick between the speed and the pose pairs two readings that never held together, #1982)
    unread = tuple(
        i for i in range(len(st.q)) if not (np.isfinite(st.q[i]) and np.isfinite(st.t[i]))
    )  # (host/session/ready.py unread, which this layer does not import)
    return View(
        st.state,
        tuple(st.drives),
        bool(st.clearable),
        int(machine.qok),
        pose_lost=host.lost,
        host_dead=failed,
        crank_speed=speed,
        unread=unread,
        held=machine.hold_enable,
        motor=machine.motor_supply(),
        link=machine.lost,
        recal=recal,
        doubted=machine.zeros_unverified is not None,
        slipped=SLIPPED in (machine.zeros_unverified or ""),
    )
