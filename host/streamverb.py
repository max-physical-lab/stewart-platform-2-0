"""The `stream` verb's one handler (P1.14b2; docs/unify-plan/12 §3.3): a pose or theta target, followed as it comes.

The backend is the machine and rig (host/backends.py `where`): the simulated machine (the certified stream of host/commands.py's session:
the gate, the motion's filter), the crank-level rig (host/rig/rigverbs.py stream: the one stream filter on the rig's budget), and the real
platform (host/served/realstream.py: the simulation's stream filter, host/streambudget.py stream_filter; a pose with no budget, the edge of reach
or a gravity limit, is refused before anything moves). The key is `target` on every rig (the wire's `pose` key is retired, P1.14b2).
"""

from __future__ import annotations

from .rig import rigverbs
from . import verbs
from .backends import SIM, where
from .poseio import as_pose
from .served.realstream import Stream


def stream(live, page, msg: dict) -> None:
    machine, rig = where(live)
    if machine == SIM:
        _sim(live, page, msg)
    elif rig == verbs.CRANK:
        with live.crank.lock:
            live.crank.note = rigverbs.stream(live.crank, msg)
    else:
        _platform(live, page, msg)


def _platform(live, page, msg: dict) -> None:
    """The served platform's stream: refused (ValueError) before anything changes unless the machine is on with its pose known and the
    stream budget holds where it rests. Every target is walked on the simulation's wall (host/served/realwall.py: the same Safety) and the host
    follows only what the walk certified, through the simulation's filter (its budget at the setpoint's own pose, as the simulation's: a
    target past what it holds is stopped short there, never refused whole). A running stream takes the new target; otherwise it is anchored
    where the host rests (outside the wall: refused, as the simulation's) and installed (live.drive)."""
    target = as_pose(msg.get("target"))
    wall, s = live.wall, live.session
    if wall is None:
        raise ValueError("stream: this rig has no motion space to walk (the crank-level rig)")
    with s.runner.lock:
        running = isinstance(s.host.mode, Stream) and s.host.mode is wall.mode
    if running:
        wall.stream(target)
        return
    s.require_on()
    s.ready()
    epoch = live._stop_epoch  # (a Stop from now on voids this stream, even after an Enable: `drive`)
    with s.runner.lock:
        since = s.host.setpoint.copy()
    mode = Stream(_filter(s, since), s.runner.next)  # holds at `since` until the wall's first certified pose
    wall.anchor(mode, since)
    live.drive(page, mode, None, since, epoch)
    s.mode = "stream"  # (the session's label, as a Go's "move" and a script's "script": the frames say Stream, and a Hold after it keeps it)
    wall.stream(target)


def _filter(session, since):
    """The simulation's stream filter at `since` (its dynamics model loaded here, in the command thread, never in the tick's), refused
    where its budget does not hold: past reach, or where gravity alone takes a drive's room (the filter would have no answer to start on)."""
    from .streambudget import GravityLimit, stream_filter  # a simulator: loaded when a stream starts, not at import

    filt = stream_filter(session.ready()[0].rig, session.runner.rate, since)
    try:
        held = filt.budget.at(since)
    except GravityLimit as e:
        raise ValueError(f"stream: no stream budget where the machine rests ({e}): move it home first") from e
    if held is None:
        raise ValueError("stream: no stream budget where the machine rests (the edge of reach): move it home first")
    return filt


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
    """A certified stream pose (None: not back yet, host/safety/wallgate.py) to the host, while it streams."""
    if pose is not None and live.mode == "stream" and live.entering is None:
        live.motion.stream(pose)
