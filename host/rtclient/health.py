"""The G474's HEALTH frames as sp2-daemon decodes them (`health` events): the history and the freshness judgement (host/machine/silence.py), and
the daemon's own drop counts that ride them. The machine names the frame's message type, the watch that writes its log rows, and the drop counts
its daemon tells."""

from __future__ import annotations

import math
import threading
from collections import deque
from collections.abc import Callable
from typing import Any, Protocol

from host.base.clock import Clock
from host.base.eventlog import EventLog
from host.base.linkvocab import FanState, MpwrState
from host.machine.silence import HostSilence, current as silence_current, of as silence_of

# the HEALTH frames all() keeps: the G474 sends 10 Hz, so about 7 minutes
HEALTH_KEEP = 4096
# the drop count every daemon tells: its key in the event and in `stats`, and why it rises
TELEM_DROPPED = ("telem_dropped", "the daemon's telemetry ring had no room for a snapshot")


class Watch(Protocol):
    """The log rows of what the HEALTH frames and the drive diagnoses say (host/link/linkwatch.py LinkWatch)."""

    def connected(self) -> None: ...

    def on_diag(self, ev: dict[str, Any]) -> None: ...

    def on_health(self, now: float, m: Any) -> None: ...


class HealthFeed:
    def __init__(
        self,
        log: EventLog,
        clock: Clock,
        watch: Watch,
        message: Callable[..., Any],
        drops: tuple[tuple[str, str], ...] = (TELEM_DROPPED,),
    ) -> None:
        self.log, self.clock, self._watch, self._message = log, clock, watch, message
        # (host s, HealthMsg), oldest first; the host s is None while untimed: no link offset yet
        self._health_rx: deque[tuple[float | None, Any]] = deque(maxlen=HEALTH_KEEP)
        # the daemon's own drop counts, told with each HEALTH frame (#1675): 0 until a frame tells them, shown in `stats` and logged on each rise
        self._causes = dict(drops)
        self.drops = dict.fromkeys(self._causes, 0)
        self._lock = threading.Lock()

    def clear(self) -> None:
        with self._lock:
            self._health_rx.clear()

    def connected(self) -> None:
        self._watch.connected()  # the first HEALTH of a connection is a boot report (Watch.connected)

    def on_diag(self, ev: dict[str, Any]) -> None:
        self._watch.on_diag(ev)

    def take(self, ev: dict[str, Any], link_off: float | None) -> None:
        """A decoded HEALTH frame from sp2-daemon: its fields are the HealthMsg fields the log keeps (host/link/linkwatch.py `row`); lists come
        as JSON arrays and are read as tuples, the fan and motor tails as their states. A frame the host cannot read is logged, never dropped
        silently. The frame is kept for all(), current() and silence().

        Its host time is the daemon's receipt on link time (`rx_link_s`: the serial read that carried the frame, on the clock the telemetry's
        `link_s` is stamped with) mapped onto the host clock with the link offset (`link_off`, RtMachine's, the mapping its clock theta takes), so it lands
        on the host clock on SIM as on REAL. A frame the ring or the socket held reads as old as it waited, never as the current state (#1420).
        A frame with no receipt (`rx_s`) is logged and refused; its daemon drop counts are still taken first (`_daemon_counts`), so a refused
        frame does not hide a drop (#1675). A frame whose link receipt is missing or not finite, or that arrives before any
        telemetry has set the offset, is kept untimed (None): its named legs hold at any age, and it measures no silence (#1346)."""
        self._daemon_counts(ev)
        rx = ev.get("rx_s")
        if not isinstance(rx, (int, float)) or isinstance(rx, bool) or not math.isfinite(rx):
            self.log.add("linkwatch_error", where="rt_health", error=f"no usable rx_s in a health frame: {rx!r}")
            return
        rx_link = ev.get("rx_link_s")
        # no telemetry since open: no offset maps this receipt, so its host time is unknown (None). The frame is kept untimed (#1346 Boss ruling):
        # its named legs hold at any age (the ambiguity is latched board state), its delta is None (only a timed, fresh HEALTH gives one), and it
        # measures no silence (silence.current)
        stamp = (
            rx_link + link_off
            if link_off is not None
            and isinstance(rx_link, (int, float))
            and not isinstance(rx_link, bool)
            and math.isfinite(rx_link)
            else None
        )
        fields: dict[str, Any] = {
            k: tuple(v) if isinstance(v, list) else v
            for k, v in ev.items()
            if k not in ("event", "rx_s", "rx_link_s", *self._causes)
        }
        try:
            if isinstance(fields.get("fan"), dict):
                fields["fan"] = FanState(**fields["fan"])
            if isinstance(fields.get("mpwr"), dict):
                fields["mpwr"] = MpwrState(**fields["mpwr"])
            msg = self._message(**fields)
        except TypeError as e:
            self.log.add("linkwatch_error", where="rt_health", error=repr(e))
            return
        if stamp is not None:
            self._watch.on_health(stamp, msg)
        with self._lock:
            self._health_rx.append((stamp, msg))

    def _daemon_counts(self, ev: dict[str, Any]) -> None:
        """A HEALTH frame's daemon drop counts (#1675): kept beside the HealthMsg they ride, never inside it, shown in `stats`
        (the frame's host.link), and said in the log once for the frame on which a count rose, with its cause: a drop seen, not only counted."""
        for key, cause in self._causes.items():
            told = ev.get(key)
            if isinstance(told, int) and not isinstance(told, bool):
                was = self.drops[key]
                self.drops[key] = told
                if told > was:
                    self.log.add(f"rt_{key}", cause=cause, total=told, new=told - was)

    def current(self) -> tuple[float, Any] | None:
        """The last HEALTH, while it is fresh: it arrived within HEALTH_STALE_S of the host's link time (host/machine/silence.py). None: none has
        come, or the last is stale (the G474 has stopped reporting), so nothing is measured from it."""
        with self._lock:
            last = [self._health_rx[-1]] if self._health_rx else []
        return silence_current(last, self.clock.now())

    def silence(self) -> HostSilence | None:
        """The host's silence as the last fresh HEALTH says (host/machine/silence.py); None: no fresh HEALTH, so it is not measured."""
        last = self.current()
        return silence_of([last] if last is not None else [])

    def all(self) -> list[tuple[float | None, Any]]:
        """The HEALTH frames the daemon forwarded, (host s, HealthMsg), oldest first (the last HEALTH_KEEP); [] until one has come since the last clear().
        A frame that came before any telemetry has a None time (untimed: no age, so no delta and no silence; its ambiguity still holds, #1346)."""
        with self._lock:
            return list(self._health_rx)
