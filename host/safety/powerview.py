"""The one builder of host/safety/powerrules.py's View: what the machine and the host say at one instant.

Read by the real Session, the sim's commands, the frames (power_can) and the crank-level rig. `lock` is the tick's (the real
runner's: Host.reads reads the tick's state, as host/served/realsession.py has always taken it); the sim's session thread needs none.
A status the link cannot give (LinkError before the first STATUS) is a View in state "unknown": every action but Stop refused.
"""

from __future__ import annotations

import contextlib
from typing import Any, Protocol

import numpy as np

from .powerrules import View
from ..link.wiremsg import QOK_ALL

class RealMachineLike(Protocol):  # (qok and lost are real-link facts the simulated machine lacks: read with getattr)
    def status(self) -> Any: ...


def view(host, machine: RealMachineLike, *, failed=None, lock=None) -> View:
    """The platform's View: the pose the encoders give (host.reads) and the link's facts."""
    try:
        st = machine.status()
    except RuntimeError as e:  # (LinkError: no STATUS yet)
        return View("unknown", link_lost=str(e), reads_age=None, cranks_known=False, host_dead=failed)
    with lock if lock is not None else contextlib.nullcontext():
        got = host.reads(host.t, np.zeros(6))
        q = None if host.enc is None else np.array(host.enc.q, float)
        speed = None if host.enc is None else float(np.abs(host.enc.qd).max())
    reads_age = tilt = None
    if got is not None:
        pose, age = got
        reads_age, tilt = float(np.max(age)), float(np.abs(pose[3:5]).max())
    known = q is not None and bool(np.isfinite(q).all())
    return View(st.state, tuple(st.drives), bool(st.clearable), int(getattr(machine, "qok", QOK_ALL)), getattr(machine, "lost", None),
                host.lost, reads_age, tilt, known, failed, speed, getattr(machine, "hold_enable", None))


def crank(eng, now: float) -> View:
    """The crank-level rig's View (host/cranklevel/rigengine.py): no platform pose, so no tilt and no pose_lost. The reads are the last tick's
    (the engine's link time of its last status), the cranks are the status's. The caller holds the engine's lock."""
    failed = getattr(eng.runner, "failed", None)
    try:
        st = eng.m.status()
    except RuntimeError as e:  # (LinkError: no STATUS yet)
        return View("unknown", link_lost=str(e), reads_age=None, cranks_known=False, host_dead=failed)
    known = bool(np.isfinite(np.asarray(st.q, float)).all())
    age = None if eng._last_t is None else now - eng._last_t
    return View(st.state, tuple(st.drives), bool(st.clearable), int(getattr(eng.m, "qok", QOK_ALL)), getattr(eng.m, "lost", None),
                None, age, None, known, failed, None, getattr(eng.m, "hold_enable", None))
