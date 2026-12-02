"""The power verb's one handler: enable, release, stop, clear, reboot, and recover (the crank-level rig's
ladder). The backend is the rig (host/session/backends.py rig_kind_of): the crank-level rig (host/cranklevel/rigverbs.py power, under the engine's lock) or the
platform (host/served/realsession.py Session.power: the rules of host/safety/powerrules.py before the machine). Every verb but Enable ends what drove the machine, whether or not the G474 took it (the host
holds where it is): the platform's hold after the action, never a mode still running toward a target.
"""

from __future__ import annotations

import threading

from host.cranklevel import rigverbs
from host.link import wire
from host.cal import zerogate
from host.safety import powerrules
from host.session.backends import rig_kind_of


STOP_WAIT_S = 0.2  # the most a power Stop waits for the engine's lock before the state follows on its own thread (its G474 stop is already sent)


def _settle_then_stop(eng, leg) -> None:
    """The Stop's settle and the stop itself, the stop never skipped: the settle never raises, and the power stop runs in the finally (round 7 P5)."""
    try:
        eng.settle_trim()
    finally:
        rigverbs.crank_power(eng, "stop", leg)


def _stop_state(eng, leg) -> None:
    """A crank power Stop's engine state, applied when the lock frees (the zero that held it ends): settle, then the stop."""
    with eng.lock:
        _settle_then_stop(eng, leg)


def power(live, msg: dict) -> None:
    action = msg.get("action")
    rig = rig_kind_of(live)
    if action == "recover":
        if rig != powerrules.CRANK:
            raise ValueError("power recover: this machine is not a crank-level rig")
        epoch = live.admitted_epoch()  # (a Stop admitted after this command voids the recovery, even when it waited on the lock: check_stop)
        with live.crank.lock:
            live.check_stop(epoch)
            live.crank.note = rigverbs.run(live.crank, "recover", msg)
        return
    leg = msg.get("leg")
    if action == "enable" and (why := zerogate.gate(live)) is not None:  # a re-zero's zeros are checked by a still first (host/calrun/zerocheck.py)
        raise ValueError(f"enable: {why}")
    if action not in wire.ACTIONS:
        raise ValueError(f"power: {action!r}: one of {wire.ACTIONS}")
    if rig == powerrules.CRANK:  # the crank-level rig: its engine's own enable, release, stop (host/cranklevel/rigverbs.py power)
        if action == "stop":
            live.crank.request_stop("operator (page)")  # the G474 is told before any wait on the engine's lock (request_stop)
            if not live.crank.lock.acquire(timeout=STOP_WAIT_S):  # a zero holds the lock: its end applies the engine's state (the thread below)
                eng = live.crank  # (under the session guard: a death of this thread ends the session, it is not silent)
                threading.Thread(target=live._guarded(lambda: _stop_state(eng, leg), "crank-stop-state"), daemon=True,
                                 name="crank-stop-state").start()
                return
            try:
                _settle_then_stop(live.crank, leg)  # the trim's zero settles to what the machine applied, in the Stop's own lock section
            finally:
                live.crank.lock.release()
            live.crank.settle_refusal()  # a zero that was not saved: said after the machine is stopped
            return
        with live.crank.lock:
            rigverbs.crank_power(live.crank, action, leg)
        return
    try:
        live.session.drive_power(action, leg=leg)
    finally:
        if action != "enable":
            live.hold()
