"""park on the served machine: {type: park, speed?, dry?}, a move to PARK_POSE (host/base/rigdata.py) whose end releases the drives.

The move is host/served/realmove.py's, so it is certified, stoppable and watched like any Go; a Stop, a guard trip or another mode
replaces it, and then nothing is released. `release` stays the immediate one (where the machine stands: a fault, something caught)."""

from __future__ import annotations

from host.base.linkvocab import LinkError
from host.base.rigdata import PARK_POSE, at_park
from . import realmove

SETTLE = (
    realmove.SETTLE_S
)  # s after the move's time for the encoders to say it is there (realmove.py: the one wait, a park's and a move's)


def start(live, page, msg: dict) -> None:
    """A park's start: the Go to PARK_POSE (no speed: the fixed way, host/session/homeplan.py; an explicit
    `speed` the operator's share), refused as any move is."""
    go = {"target": list(PARK_POSE), "dry": msg.get("dry") is True}
    if "speed" in msg:
        go["speed"] = msg["speed"]
    realmove.start(live, page, go, park=True)


def settle(live, session, go: realmove.Go) -> None:
    """One pass on a park's Go that has run its length (the watchdog's, host/served/realwatch.py): release once the platform is measured at
    the park pose, else look again at the next pass until SETTLE, then hold, not released, and say why. The release is the power verb's own
    halves under the runner's lock (reads, then the Stop check, then the one write: host/session/powerverb.py energize_locked), so a Stop
    admitted before that write voids it: one whose hold is not in yet (`pending`), and one that comes during the reads."""
    with session.runner.lock:
        epoch = live.stops.epoch
        if session.host.mode is not go or live.stops.pending():
            return
        pose, late = session.host.measured(), session.host.t - go.t0 - go.plan.T > SETTLE
    why = f"not at the park pose (at {[round(float(x), 1) for x in pose]})"
    if at_park(pose):
        try:
            with session.runner.lock:
                if session.host.mode is not go:  # another mode came since the pose was read: its drives stay on
                    return
                if not session.power_rules(
                    "release"
                ):  # I/O: every read comes before the Stop check (True: already off, nothing to send)
                    live.stops.check(epoch)
                    session.send_power("release", by={"page": None, "role": "host", "who": "park"})
                go.parked = pose
        except (
            ValueError,
            LinkError,
        ) as e:  # a Stop came (nothing is released: its hold stands), else refused while a crank still moves, or a leg's last read is old: ~0.1 s
            if live.stops.came_since(epoch):
                return
            why = f"release refused ({e})"
        else:
            live.hold()
            session.log.add("parked", pose=[float(x) for x in pose])
            return
    if late and live.hold(f"park: {why}: holding, not released", ends=go):
        live.idle.pin(f"park: {why}")
