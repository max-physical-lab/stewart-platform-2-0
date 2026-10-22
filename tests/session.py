"""A live session (host/live.py) driven by a test the way its own thread drives it (host/clock.py run),
and the machine collapsed onto its parts, written once and restored per test (tests/conftest.py
`collapse`). The tests in this directory share these; none keeps a copy of the loop."""

from __future__ import annotations

import time
from pathlib import Path

from host import clock, snapshot, world
from host.live import Live


class Logged(Live):
    """A Live whose messages are kept in `out` (the `emit` the test gave it)."""
    out: list


YAW = [0, 0, 0, 0, 0, 38.75]  # where streaming yaw stopped live (tests/test_contacts.py): released there, the machine collapses


def drive(live: Live, seconds: float) -> dict:
    """`seconds` of simulated time spent as clock.run spends it: in chunks of clock.TICK (its pace at real time,
    never one jump), each the commands first, a ball that reached the table parked, the plant advanced, the
    power followed (tests/test_harness.py pins this order to clock.run's). Always one chunk, however short (0 s
    applies what is waiting). Returns the frame the loop would send next; it is not emitted."""
    end, step = live.plant.t + seconds, clock.TICK * live.k
    while True:
        live._commands()
        if world.fell(live.plant) and live.mode == "balance":
            live.emit({"type": "error", "message": "the ball fell off the machine"})
        live.runner.advance(min(live.plant.t + step, end))
        live._power()
        if live.plant.t >= end - 1e-9:
            return live._frame()


def wait_for(cond, timeout: float = 30.0) -> bool:
    """Whether `cond` holds within `timeout` s (monotonic), polled every 10 ms: a test that waits fails, it does not hang."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def move_time(live: Live) -> float:
    """The duration (s) of the move the session is on."""
    plan = live.motion.plan
    assert plan is not None
    return plan.T


def collapse(rig_json: dict, path: Path) -> None:
    """The machine moved to YAW, let go, and enabled where it fell onto its parts (outside the motion
    space: tests/test_host_release.py), written to `path` (host/snapshot.py)."""
    s = Live(rig_json, lambda m: None, powered=True, seed=0)
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": YAW, "speed": 0.5})
    drive(s, move_time(s) + 0.5)  # the move, then at rest
    s._apply({"type": "power", "action": "release"})
    drive(s, 2.5)
    s._apply({"type": "power", "action": "enable"})
    drive(s, 0.3)
    snapshot.save(s, path)


def restored(rig_json: dict, path: Path, out: list | None = None, **kw) -> Live:
    """A session that goes on from `path` bit for bit (tests/test_host_snapshot.py); its messages go to `out`."""
    head = snapshot.head(path)
    assert head is not None, "the collapse snapshot is not this code's"
    live = Live(rig_json, (out if out is not None else []).append, ball=head["ball"], powered=head["on"], seed=0, **kw)
    snapshot.restore(live, path)
    return live
