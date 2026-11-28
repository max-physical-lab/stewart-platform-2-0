"""The one builder of host/powerrules.py's View: what the machine and the host say at one instant.

Read by the real Session, the sim's commands, the frames (power_can) and the crank-level rig. `lock` is the tick's (the real
runner's: Host.reads reads the tick's state, as host/realsession.py has always taken it); the sim's session thread needs none.
A status the link cannot give (LinkError before the first STATUS) is a View in state "unknown": every action but Stop refused.
"""

from __future__ import annotations

import contextlib
import weakref
from typing import Any, Protocol

import numpy as np

from .powerrules import View
from .wiremsg import QOK_ALL

_HOME_Q: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()  # Host -> its crank angles at pose 0 (ik.solve(ZERO), once each)


class RealMachineLike(Protocol):  # (host/machine.py is in the signed closure: the optional link facts are read with getattr)
    def status(self) -> Any: ...


def _home_q(host) -> np.ndarray:
    q = _HOME_Q.get(host)
    if q is None:
        n = host.ik.n
        q = _HOME_Q[host] = np.asarray(host.ik.solve(np.zeros(6), np.zeros(n)), float)
    return q


def view(host, machine: RealMachineLike, *, failed=None, lock=None, rig: str = "platform") -> View:
    try:
        st = machine.status()
    except RuntimeError as e:  # (LinkError: no STATUS yet)
        return View("unknown", link_lost=str(e), reads_age=None, cranks_known=False, host_dead=failed)
    with lock if lock is not None else contextlib.nullcontext():
        got = host.reads(host.t, np.zeros(6))
        q = None if host.enc is None else np.array(host.enc.q, float)
    reads_age = tilt = crank = None
    if got is not None:
        pose, age = got
        reads_age, tilt = float(np.max(age)), float(np.abs(pose[3:5]).max())
    known = q is not None and bool(np.isfinite(q).all())
    if known:
        assert q is not None
        crank = float(np.degrees(np.abs(q - _home_q(host))).max())
    if rig != "platform" and reads_age is None and known:  # crank-level: no pose, the legs' read ages are the reads' (Status.t)
        reads_age = float(np.max(host.sync.local(host.t) - host.enc.t))
    return View(st.state, tuple(st.drives), bool(st.clearable), int(getattr(machine, "qok", QOK_ALL)), getattr(machine, "lost", None),
                host.lost, reads_age, tilt, crank, known, failed)
