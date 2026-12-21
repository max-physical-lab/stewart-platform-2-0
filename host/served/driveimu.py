"""The drive's share of the plate IMU's stream (#1673): an Enable holds the ESP's stream for as long as the machine is driven.

The moving-gyro alarm (rtcore engine/gyro.rs) is armed only while the machine is `on`, and it has samples only while something holds the
ESP's stream. A recording holds it (host/served/recimu.py); the drive holds it too, through the same `recimu.begin` hold: one more count on the
ESP's `espaux.Share`, the same starter, and the stream goes off when the last count is gone. So a recording and the drive each keep their own
share of one stream, and neither can stop the other's.

`take` is the Enable's (host/served/realsession.py `send_power`), `drop` the Release's or the Stop's. `watch` is the watchdog's pass
(host/served/realhold.py) and drops the hold when the host no longer says the machine is driven without either verb: a fault, a reboot, a lost
link. `close` gives it up with the session. Each returns the hold it took or gave up (None: none), so its start and stop can be waited for.
"""

from __future__ import annotations

import threading

from host.served import recimu


class DriveHold:
    """The drive's hold on its machine's IMU stream: at most one at a time, taken by `take` and given up by `drop`, `watch` or `close`."""

    def __init__(self) -> None:
        self._lk = threading.Lock()
        self._hold: recimu.ImuStream | None = None

    def take(self, machine) -> recimu.ImuStream | None:
        """Hold the stream of a machine whose Enable was just written. None when a hold is taken already, or the machine has no ESP link."""
        with self._lk:
            if self._hold is not None:
                return None
            self._hold = recimu.begin(machine)
            return self._hold

    def drop(self) -> recimu.ImuStream | None:
        """Give the hold up. The stream goes off when no recording holds it; the stop is sent on a thread of its own, not waited for."""
        with self._lk:
            hold, self._hold = self._hold, None
        if hold is not None:
            hold.stop()
        return hold

    def watch(self, host, now: float) -> recimu.ImuStream | None:
        """Drop the hold once the host's word is that the machine is not driven: not `on` or `enabling`, and no Enable it took still pending.
        An Enable is pending only until its window passes: `host.enable_until` is the deadline it set on the session clock, and `now` is that
        clock. Presence alone would not do: on the served path nothing clears `enable_until` (the host is mirrored from telemetry, and the
        `Host._tick` that clears it does not run), so a fault after one Enable would never drop the hold. Called under the runner's lock.
        Returns the hold dropped, if any."""
        if self._hold is None:
            return None
        if host.power in ("on", "enabling") or (host.enable_until is not None and now <= host.enable_until):
            return None
        return self.drop()

    def close(self) -> None:
        """The session is closed: the hold is given up and its stop waited for (bounded, `ImuStream.settle`)."""
        if (hold := self.drop()) is not None:
            hold.settle()
