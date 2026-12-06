"""A companion of RealLive: the hub's wait for the motor power (host/served/reallive.py `companions`; started and stopped with the others).

A G474 that answers while its drives give no read (the 24 V motor supply is off) is a present machine, not an absent one: its session stays open and
connected, and the frames say `no_motor_power` (host/safety/boardstate.py). The G474 never retries a silent leg by itself and does not sense the
supply, so the one sign that the power is back is a drive answering a reboot: this thread asks every PERIOD (host/served/realreprobe.py power_step;
an unanswered reboot costs the G474's REPLY_TIMEOUT, so a look is made about once a second). Once every leg reads, the session finishes what its open
does after ready and is drivable, with no reopen: power-on to drivable takes about a second or two.

Waiting costs a bounded amount: one thread asleep between looks, one reboot command each, no session built or dropped (#398 was each try building
the twin and a whole session). A failure of a look is said once per distinct reason, and the thread goes on."""

from __future__ import annotations

import logging
import threading

from host import jsonlog

PERIOD = 0.5  # s between looks (a look that finds the drives silent takes the G474's REPLY_TIMEOUT 0.5 s more: a cycle of ~1 s)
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

    def stop(self) -> None:
        self._halt.set()
        if self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(2.0)

    def look(self) -> bool:
        """One look at the hub's session as it is now (a demote or an adoption swaps it): True when it was waiting and is ready now."""
        s = self.live.snapshot()[0]
        if getattr(s, "waiting", None) is None:
            return False
        try:
            done = s.power_step()
        except Exception as e:  # noqa: BLE001 -- a look that failed (the link down meanwhile, a keeper that could not start): said once, tried again next period
            if (why := f"{type(e).__name__}: {e}") != self._said:
                self._said = why
                jsonlog.event(_LOG, logging.WARNING, "powerup_look_failed", f"waiting for the motor power: a look failed ({why}); it is tried again")
            return False
        self._said = None
        return done

    def _run(self) -> None:
        while not self._halt.wait(self.period):
            self.look()
