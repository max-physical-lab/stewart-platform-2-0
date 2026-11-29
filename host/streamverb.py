"""The `stream` verb's one handler (P1.14b2; docs/unify-plan/12 §3.3): a pose or theta target, followed as it comes.

The backend is the machine and rig (host/backends.py `where`): the simulated machine (the certified stream of host/commands.py's session:
the gate, the motion's filter), the crank-level rig (host/rigverbs.py stream: the one stream filter on the rig's budget), and the real
platform, whose stream is refused until its budget table is produced and loaded (Lane E's module; the realcmd stream wiring follows it).
The key is `target` on every rig (the wire's `pose` key is retired, P1.14b2).
"""

from __future__ import annotations

from . import rigverbs, verbs
from .backends import SIM, where
from .poseio import as_pose


def stream(live, page, msg: dict) -> None:
    machine, rig = where(live)
    if machine == SIM:
        _sim(live, page, msg)
    elif rig == verbs.CRANK:
        with live.crank.lock:
            live.crank.note = rigverbs.stream(live.crank, msg)
    else:
        raise ValueError("stream: the platform's stream is not on the real machine yet (the sim's is; its budget table is Lane E's)")


def _sim(live, page, msg: dict) -> None:
    if live.mode != "stream":
        raise ValueError("stream: switch to Stream first")
    if live.entering is None and live.motion.plan is not None:  # a move running under the stream: to its end
        live.entering = live.motion.plan.end
    if live.entering is not None:  # on the way (into the space, or a move's): the latest target waits (_power)
        live.held, live.target_by = as_pose(msg["target"]), page
        return
    if not live.safety.anchored:  # a refused start or a dead gate since: anew where the host rests
        live.safety.start(rest(live))
    streamed(live, live.safety.stream(as_pose(msg["target"])))  # as far as the space lets it (maybe later)
    live.target_by = page


def rest(live):
    """Where the host comes to rest: the stream filter's target (a certified pose: the last
    one streamed, a move's end) while it streams or moves, else its setpoint."""
    h = live.host
    return live.motion.target() if h.mode is live.motion else h.setpoint


def streamed(live, pose) -> None:
    """A certified stream pose (None: not back yet, host/wallgate.py) to the host, while it streams."""
    if pose is not None and live.mode == "stream" and live.entering is None:
        live.motion.stream(pose)
