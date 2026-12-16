"""A Session's report: its state for an agent (`next`: the power verbs that take now, in the order that leads back to `on`, host/safety/powerrules.py).

Split from host/served/realsession.py (Session.report calls it): a read of the machine, the host and the runner, nothing written."""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from host.served import realturn
from host.session import hostframe

if TYPE_CHECKING:
    from host.served.realsession import Session


def report(s: Session) -> dict:
    """The session's state: the machine's, the host's pose and the runner's (tick jitter, failure, the camera)."""
    st = s.machine.status()
    silence = s.machine.host_silence()
    with s.runner.lock:
        pose = s.host.measured()
    recal = hostframe.recal_legs(s.calib, s.keeper)
    steps = hostframe.next_steps(s.host, s.machine, "real", failed=s.runner.failed, lock=s.runner.lock, recal=recal)
    waiting = realturn.waiting_view(s)
    return {
        "t": round(s.clock.now(), 3),
        "state": st.state,
        "drives": list(st.drives),
        "fault": st.fault,
        "clearable": st.clearable,
        "quiet": bool(
            silence and silence.quiet
        ),  # the host is silent now: the drives hold at the measured pose, nothing faulted or released (host/machine/silence.py)
        "why": None
        if silence is None
        else silence.why,  # while the host is silent: what the machine does and what ends it
        "next": realturn.next_commands(steps, waiting, st.back),
        "waiting": waiting,
        "mode": s.mode if s.runner.sensor_fault is None else "idle",
        "pose": np.round(pose, 3).tolist(),
        "lost": s.host.lost,
        "q_deg": np.round(np.degrees(st.q), 3).tolist(),
        "link": dict(s.machine.stats),
        "tick": s.runner.jitter(),
        "failed": s.runner.failed,
        "tripped": s.runner.tripped,
        "camera": None if s.runner.sensor is None else s.runner.sensor.report(),
        "camera_fault": s.runner.sensor_fault,
    }
