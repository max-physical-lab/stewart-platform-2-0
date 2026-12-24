"""The `stream` verb's one handler: a pose target, followed as it comes.

The stream filter is the simulation's (host/session/streammode.py, host/rules/streambudget.py stream_filter): a pose with no budget, the edge of reach
or a gravity limit, is refused before anything moves. The key is `target`. `omega` (optional, rad/s, host/rules/streamband.py) sets the filter's
bandwidth from this target on; left out, the filter keeps its own.
"""

from __future__ import annotations

from host.cal import zerogate
from host.base.poseio import as_pose
from host.rules import streamband
from host.safety import certify
from host.session.streammode import Stream


def stream(live, page, msg: dict) -> None:
    """The served platform's stream: refused (ValueError) before anything changes unless the machine is on with its pose known and the
    stream budget holds where it rests. Every target is walked on the simulation's wall (host/served/realwall.py: the same Safety) and the host
    follows only what the walk certified, through the simulation's filter (its budget at the setpoint's own pose, as the simulation's: a
    target past what it holds is stopped short there, never refused whole). A running stream takes the new target; otherwise it is anchored
    where the host rests (outside the wall: refused, as the simulation's), installed (live.drive), and only then fed by the wall."""
    if (why := zerogate.drive_gate(live)) is not None:  # (a running stream's next target too)
        raise ValueError(f"stream: {why}")
    target = as_pose(msg.get("target"))
    omega = None if msg.get("omega") is None else streamband.check(msg["omega"])
    wall, s = live.wall, live.session
    if wall is None:
        raise ValueError("stream: the motion space is unavailable")
    # each target as it arrived (link s; `ask`, the page's command count: its gaps are the coalesced ones; #390, not the event log: 60 a
    # second). Kept before the walk's refusals; an omega out of range is refused before it, as no target
    if (rec := live.recs.session_rec) is not None:
        rec.arrived(round(s.clock.now(), 6), msg.get("ask"), target.tolist(), omega)
    epoch = (
        live.admitted_epoch()
    )  # (a re-target is a command too: one admitted before a Stop is refused, the Stop wins)
    with (
        s.runner.lock
    ):  # (the retarget under the runner's lock too: lock order runner -> wall, as realwall._follow takes it)
        running = isinstance(s.host.mode, Stream) and s.host.mode is wall.mode
        if running:
            live.stops.check(epoch)
            s.require_on()  # (a re-target drives too: not on a machine that left `on` or whose pose is lost; under the lock, so no settling)
            wall.stream(target)
            if (
                omega is not None
            ):  # (after the walk took the target: a refused one changes nothing; the tick reads it under this lock)
                s.host.mode.filter.omega = omega
            return
    # certifies nothing in the worker, yet it waits (for the hold's setpoint, and the filter's first build): under a Watch as every start is, so
    # a Stop is never "nothing runs" meanwhile and a Release or `mode idle` ends it
    watch = live.planning = certify.Watch({"kind": "stream", "name": "stream", "mode": "stream"})
    try:
        s.require_on(settle=True, still=watch)
        s.ready()
        with s.runner.lock:
            since = s.host.setpoint.copy()
        filt = _filter(s, since)
        if watch.stopped:
            raise ValueError(f"stream: not run: {watch.why}")
        if omega is not None:
            filt.omega = omega
        mode = Stream(filt, s.runner.next)  # holds at `since` until the wall's first certified pose
        wall.anchor(since)
        live.drive(
            page, mode, None, since, epoch
        )  # (the mode's own label: the frames say Stream, and a Hold after it keeps it)
    finally:
        live.planning = None
    wall.feed(mode, target)


def _filter(session, since):
    """The simulation's stream filter at `since` (its dynamics model loaded here, in the command thread, never in the tick's), refused
    where its budget does not hold: past reach, or where gravity alone takes a drive's room (the filter would have no answer to start on)."""
    from host.rules.streambudget import (
        GravityLimit,
        stream_filter,
    )  # a simulator: loaded when a stream starts, not at import

    filt = stream_filter(session.ready()[0].rig, session.runner.rate, since)
    try:
        held = filt.budget.at(since)
    except GravityLimit as e:
        raise ValueError(f"stream: no stream budget where the machine rests ({e}): move it home first") from e
    if held is None:
        raise ValueError("stream: no stream budget where the machine rests (the edge of reach): move it home first")
    return filt
