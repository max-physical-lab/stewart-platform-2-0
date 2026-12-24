"""A Session's report: its state for an agent (`next`: the power verbs that take now, in the order that leads back to `on`, host/safety/powerrules.py).

Split from host/served/realsession.py (Session.report calls it): a read of the machine, the host and the runner, nothing written."""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from host.rtclient import env as rtenv
from host.rtclient.machine import RtMachine
from host.served import realturn
from host.session import hostframe
from host.session.basicmodes import at_rest

if TYPE_CHECKING:
    from host.served.realsession import Session


def runner_of(machine: object, emulated: bool) -> dict:
    """Which runner drives a session's machine (#1285, #1383): `runner` (rtcore | python).
    For rtcore, the fields describe the daemon the machine launched with, not a later resolution:
    `daemon` (the key, None when not known), `daemon_source` (env | cache | root), and `daemon_stale`
    (its fault and fix; None when current), and the launch record: `daemon_sha` (the checkout's commit then), `daemon_launch_key` (the key that
    commit needs, so the daemon's own key can be compared with it) and `daemon_sha256` (its bytes). `runner_why` is the reason the startup line logs.
    The machine's class is the truth."""
    found = machine.binary if isinstance(machine, RtMachine) else None
    return {
        "runner": "python" if found is None else "rtcore",
        "daemon": None if found is None else found.key,
        "daemon_source": None if found is None else found.source,
        "daemon_stale": None if found is None else found.stale,
        "daemon_sha": None if found is None else found.sha,
        "daemon_launch_key": None if found is None else found.launch_key,
        "daemon_sha256": None if found is None else found.sha256,
        "runner_why": rtenv.runner_reason("emu" if emulated else "real", found=found),
    }


def report(s: Session) -> dict:
    """The session's state: the machine's, the host's pose and the runner's (tick jitter, failure, the camera)."""
    st = s.machine.status()
    silence = s.machine.host_silence()
    with s.runner.lock:
        pose = s.host.measured()
    recal = hostframe.recal_legs(s.calib, s.keeper)
    steps = hostframe.next_steps(
        s.host,
        s.machine,
        "real",
        failed=s.runner.failed,
        lock=s.runner.lock,
        recal=recal,
        waiting=s.waiting,
        back=st.back,
    )
    waiting = realturn.waiting_view(s)
    camera = None if s.runner.sensor is None else s.runner.sensor.report()
    # what a lost camera stopped keeps its label, and only holds
    held = camera is not None and camera["fault"] is not None and at_rest(s)
    # #1285: the runner in use and its daemon's key, in every status
    which = runner_of(s.machine, s.emulator is not None)
    return {
        "t": round(s.clock.now(), 3),
        **which,
        "state": st.state,
        "drives": list(st.drives),
        "fault": st.fault,
        "clearable": st.clearable,
        # the host's silence as its last HEALTH says: quiet while it is live (the drives hold at the measured pose, nothing faulted or released),
        # why what the machine does and what ends it; quiet null and why "not measured" until a HEALTH has come (host/machine/silence.py)
        **hostframe.silence_fields(silence),
        "next": realturn.next_commands(steps, waiting, st.back),
        "waiting": waiting,
        "mode": "idle" if held else s.mode,
        "pose": np.round(pose, 3).tolist(),
        "lost": s.host.lost,
        "q_deg": np.round(np.degrees(st.q), 3).tolist(),
        "link": dict(s.machine.stats),
        "tick": s.runner.jitter(),
        "failed": s.runner.failed,
        "tripped": s.runner.tripped,
        "camera": camera,
    }
