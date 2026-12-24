"""How a recorder drives the hub as a client (host/client): a certified Go that returns when the plate is there, a camd still, the drives' state
and release. Used by host/analysis/imurec.py, e5rec.py and currentsweep.py. Arrival is the client's own rule (host/client/api.py finish_move):
no recorder judges it for itself."""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Callable

SPEED, FRAMES = 0.5, 24  # the moves' share of the fastest; frames a still is made of (~1.6 s at 15 fps)


def space_refusal(e: Exception) -> bool:
    """The hub refused the move for the motion space (host/safety/guard.py: "... the motion space ..."), not for anything else."""
    from host.client.api import Refused  # lazy: defers aiohttp

    return isinstance(e, Refused) and "motion space" in str(e)


MOVE_TRIES = 3  # a move the hub refused for what happened while it was certified (a link loss re-aims the hold): asked again, 1 s apart


def _retryable(e: Exception) -> bool:
    """A refusal for the moment, not the move (host/served/reallive.py drive: the setpoint moved, or a Stop came, while it was certified:
    12-01, a record stopped at still 13 when a link loss on the loaded felix resynced the hold; host/served/realsession.py require_on: the
    setpoint had not come to rest yet)."""
    from host.client.api import Refused  # lazy: defers aiohttp

    return isinstance(e, Refused) and any(why in str(e) for why in ("while it was certified", "was not seen at rest"))


def _stderr(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


def _said(log: Callable[[str], None] | None) -> Callable[[str], None]:
    """The retry line's sink: the caller's `log`, else stderr (the recorders' JSON results ride stdout, so a retry never joins them)."""
    return _stderr if log is None else log


def go(c, pose, speed: float | None = None, *, log: Callable[[str], None] | None = None) -> None:
    """A certified move, returned once the plate is at `pose`. Refused for the moment (`_retryable`): asked again, up to MOVE_TRIES in all,
    each retry said once (`log`, else stderr) with the refusal and its try count.
    RuntimeError: the move ended short of the pose (the fault, loss or cancel the frames say)."""
    say = _said(log)
    target = [float(x) for x in pose]
    speed = SPEED if speed is None else speed
    for k in range(MOVE_TRIES):
        try:
            plan = c.move(target, speed)
            break
        except Exception as e:
            if not _retryable(e) or k == MOVE_TRIES - 1:
                raise
            say(json.dumps({"recdrive": "go", "refused": str(e)[:200], "try": k + 1, "tries": MOVE_TRIES}))
            time.sleep(1.0)
    got = c.finish_move(plan, target)
    if got["outcome"] != "done":
        raise RuntimeError(f"the move ended short of {[round(x, 2) for x in target]}: {got.get('why')}")


BUSY_WAIT_S = (
    2 * 3 * (4.0 + 2.0)
)  # s: the hub's own zero check holds the vision thread for up to host/calrun/trusted.py TRIES stills of
# host/camera/visionacquire.py ACQUIRE_S each plus their judging (~2 s), doubled; a still asked meanwhile is refused "busy": asked again until then


def still(c, frames: int = FRAMES, *, log: Callable[[str], None] | None = None) -> dict:
    """The hub's `cal.vision.still`. Refused while the vision thread is busy with the hub's own job (the zero check every gate asks for while
    the zeros are doubted, host/cal/zerogate.py kick; 12-05 c1205e stopped at its first hold on "busy (zerocheck)"): asked again,
    0.5 s apart, for up to BUSY_WAIT_S, each retry said once (`log`, else stderr) with the refusal and its try count."""
    from host.client.api import Refused  # lazy: defers aiohttp

    say = _said(log)
    end = time.monotonic() + BUSY_WAIT_S
    tries = 0
    while True:
        try:
            return c.ask({"type": "cal", "action": "vision.still", "frames": frames}, timeout=15.0)
        except Refused as e:
            if not str(e).startswith("busy (") or time.monotonic() > end:
                raise
            tries += 1
            say(json.dumps({"recdrive": "still", "refused": str(e)[:200], "try": tries}))
            time.sleep(0.5)


RELEASE_TRIES = 5  # a release the G474 refused for a leg whose last position read is past its 100 ms (a skipped read: leg 2 skips ~4/s on a
# loaded bus, 12-05 e5-1205 stopped at pose 0 on it): asked again, 0.2 s apart; the G474 itself asks again for unknown legs


def release(c, *, log: Callable[[str], None] | None = None) -> None:
    """`power release`, asked again while the refusal is only a leg's late position read (`not known to be at rest`), each retry said
    once (`log`, else stderr) with the refusal and its try count."""
    from host.client.api import Refused  # lazy: defers aiohttp

    say = _said(log)
    for k in range(RELEASE_TRIES):
        try:
            c.power("release", timeout=20)
            return
        except Refused as e:
            if "not known to be at rest" not in str(e) or k == RELEASE_TRIES - 1:
                raise
            say(json.dumps({"recdrive": "release", "refused": str(e)[:200], "try": k + 1, "tries": RELEASE_TRIES}))
            time.sleep(0.2)


def power_block(c) -> dict:
    """The frame's power block (state, drives, fault, clearable): what a stop names in full."""
    return dict(c.frame(fresh=True).get("host", {}).get("power") or {})


def state(c) -> str | None:
    """The drives' power state (`on`/`off`/…), or None when the frame carries none: missing stays missing, never the string "None"."""
    return power_block(c).get("state")
