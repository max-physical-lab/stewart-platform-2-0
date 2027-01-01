"""A companion of RealLive: the hub's wait for the motor power (host/served/reallive.py `companions`; started and stopped with the others). Each look
first restores a supply that was asked on and is off and a lamp whose level the board no longer reads as asked (a G474 reset:
host/session/powerverb.py restore_supply #912, restore_lamp #1781).

A G474 that answers while its drives give no read (the 24 V motor supply is off) is a present machine, not an absent one: its session stays open and
connected, and the frames say `no_motor_power` (host/safety/boardstate.py). The G474 does not sense the supply, but it pings its silent legs and reports
the drives that answer in STATUS (#412: Status.back, firmware/g474/core/fw_ping.c), so a look (host/served/realreprobe.py power_step) of such a G474 is a
status read that costs nothing and is made every FAST_PERIOD; once a drive is reported back the look recovers it (release, reboot). A G474 without the
heartbeat (a firmware from before it) never retries a leg by itself, so its only sign that the power is back is a drive answering a reboot: this thread
asks every PERIOD (an unanswered reboot costs the G474's REPLY_TIMEOUT, so a look is made about once a second). Once every leg reads, the session
finishes what its open does after ready and is drivable, with no reopen: power-on to drivable takes about a second.

Waiting costs a bounded amount: one thread asleep between looks, at most one reboot a leg each (at a growing interval where the G474 reports the
drives: host/served/reboots.py), no session built or dropped (#398 was each try building the twin and a whole session). A failure of a look is said once
per distinct reason, and the thread goes on."""

from __future__ import annotations

import logging
import threading

from hwc.ops import jsonlog
from host.session import powerverb
from . import realturn

PERIOD = 0.5  # s between looks (a look that finds the drives silent takes the G474's REPLY_TIMEOUT 0.5 s more: a cycle of ~1 s)
FAST_PERIOD = 0.1  # s between looks when the G474 reports the returns itself (Waiting.heartbeat): a look reads a status and nothing else
_LOG = logging.getLogger("host.served.realpowerup")


class Powerup:
    def __init__(self, live, period: float = PERIOD):
        self.live, self.period = live, period
        self._halt = threading.Event()
        self._said: str | None = None  # the last failure's words (said once, not every look)
        self._thread = threading.Thread(target=self._run, name="real-powerup", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def join(self, timeout: float | None = None) -> None:
        self._thread.join(timeout)

    def stop(self) -> bool:
        """Stopped: False when a look still runs after the wait, so the session keeps its port claim pending (realend.py stop_each: a companion's
        stop() returning False is one that did not stop)."""
        self._halt.set()
        if self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(2.0)
        return not self._thread.is_alive() or self._thread is threading.current_thread()

    def look(self) -> bool:
        """One look at the hub's session as it is now (a demote or an adoption swaps it): True when it was waiting and is ready now. A look
        first reads the outcome of a host camera apply already finished (`Turns.bad`'s recovery, realturn.consume_apply) before the look's
        settle can replace the session's turns, then a settle that left a leg a whole turn off starts the camera apply itself while off or
        stopped (realturn.maybe_apply, #1668)."""
        s = self.live.snapshot()[0]
        try:
            powerverb.restore_supply(s)
            if (lamp := powerverb.restore_lamp(s)) is not None:
                # (to every page: one that asked before the restore shows the level the reset left)
                self.live._out({"type": "light", "action": "get", "ok": True, "data": lamp})
            vc = self.live.vision
            if vc is not None:
                realturn.consume_apply(s, s.turns, vc)
            if s.waiting is None:
                s.await_turns()  # (a leg named ambiguous under a running session: the next look is its wait's first)
                return False
            done = s.power_step()
            if vc is not None:
                realturn.maybe_apply(s, s.turns, vc, self.live.admitted_epoch())
        except Exception as e:  # noqa: BLE001 -- a look that failed (the link down meanwhile, a keeper that could not start): said once, tried again next period
            if (why := f"{type(e).__name__}: {e}") != self._said:
                self._said = why
                jsonlog.event(
                    _LOG,
                    logging.WARNING,
                    "powerup_look_failed",
                    f"waiting for the motor power: a look failed ({why}); it is tried again",
                )
            return False
        self._said = None
        return done

    def pace(self) -> float:
        w = self.live.snapshot()[0].waiting
        return min(self.period, FAST_PERIOD) if w is not None and w.heartbeat else self.period

    def _run(self) -> None:
        while not self._halt.wait(self.pace()):
            self.look()
