"""park on the served machine: {type: park, speed?, dry?}, a move to PARK_POSE (host/base/rigdata.py) whose end releases the drives.

The move is host/served/realmove.py's, so it is certified, stoppable and watched like any Go; a Stop, a guard trip or another mode
replaces it, and then nothing is released. `release` stays the immediate one (where the machine stands: a fault, something caught)."""

from __future__ import annotations

from host.base.rigdata import PARK_POSE, WAY_SPEED, at_park
from . import realmove

SETTLE = (
    realmove.SETTLE_S
)  # s after the move's time for the encoders to say it is there (realmove.py: the one wait, a park's and a move's)


def start(live, page, msg: dict, epoch: int | None = None) -> None:
    """A park's start: the Go to PARK_POSE at `speed` (WAY_SPEED), refused as any move is. `epoch`: realmove.start's (the idle park's, which runs no
    command)."""
    go = {"target": list(PARK_POSE), "speed": msg.get("speed", WAY_SPEED), "dry": msg.get("dry") is True}
    realmove.start(live, page, go, park=True, epoch=epoch)


def settle(live, session, go: realmove.Go) -> None:
    """One pass on a park's Go that has run its length (the watchdog's, host/served/realhold.py): release once the platform is measured at
    the park pose, else look again at the next pass until SETTLE, then hold, not released, and say why. The release is the power verb's own
    halves under the runner's lock (reads, then the Stop check, then the one write: host/session/powerverb.py energize_locked), so a Stop
    admitted since the mode was read, even during the reads, voids it."""
    with session.runner.lock:
        if session.host.mode is not go:  # a Stop came since the watchdog's reading
            return
        epoch = live.stops.admitted_epoch(None)  # (this thread runs no command: the count now)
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
                    session.send_power("release")
                go.parked = pose
        except ValueError as e:  # a Stop came (nothing is released: its hold stands), else refused while a crank still moves, or a leg's last read is old: ~0.1 s
            if live.stops.came_since(epoch):
                return
            why = f"release refused ({e})"
        else:
            live.hold()
            session.log.add("parked", pose=[float(x) for x in pose])
            return
    if late:
        live.idle.pin(f"park: {why}")
        live.hold(f"park: {why}: holding, not released")
