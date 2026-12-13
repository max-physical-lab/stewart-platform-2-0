"""What the link keeps so that a fault can be explained afterwards (2026-11-28: a fault at 13:19 was found at 14:30, and by then the raw
bytes of 13:19 were rotated away and the G474's counters were only in memory: nothing said whether the CAN buses had been erroring for
minutes, one leg or all six went silent first, or the board had rebooted).

  `health`        a HEALTH frame whose cumulative counters moved (or tec / rec changed), at most once a second, and every
                  BASELINE s whatever happens: a quiet link logs one line a minute, a troubled one a time series
  `g474_boot`     the first HEALTH of a connection, and any HEALTH whose up_ms is lower than the last one's (a reboot the link
                  never saw): the reset cause (wire.RESETS) and the uptime
  `fault_snapshot` the moment the G474 enters `fault` or the link is lost: the last HEALTH rows at full rate (TAIL_S) and the
                  minutes before at 1 Hz (TREND_S), the status, the link counters, and the raw log's segments pinned
                  (hard-linked: rotation cannot delete them), so the bytes around the event stay until PIN_SETS newer ones push them out
Rows are plain dicts of numbers (a log line is read with grep and jq, not with this code). Nothing here raises into the link."""

from __future__ import annotations

import math
from typing import Callable

from . import wire

BASELINE, MIN_GAP = 60.0, 1.0  # s between `health` lines at least / at most
TAIL_S, TREND_S = 10.0, 300.0  # s of HEALTH kept at full rate / at 1 Hz in a snapshot
SNAP_GAP = 5.0  # s: snapshots closer than this to the last are one event (a flapping link would write a hundred)
CUMULATIVE = (
    "f5_deferred",
    "f5_clipped",
    "stray",
    "bad_crc",
    "tx_refused",
    "skips",
    "slips",
    "giveups",
    "down",
    "quiet",
)  # asks / misses move all the time; down: None on an older layout (#519)


def row(t: float, m: wire.HealthMsg) -> dict:
    """One HEALTH frame as numbers: host link s, then what it said."""
    return {
        "t": round(t, 3),
        "seq": m.seq,
        "f5_deferred": m.f5_deferred,
        "f5_clipped": m.f5_clipped,
        "stray": m.stray,
        "bad_crc": m.bad_crc,
        "tx_refused": m.tx_refused,
        "tec": list(m.tec),
        "rec": list(m.rec),
        "asks": list(m.asks),
        "misses": list(m.misses),
        "skips": list(m.skips),
        "slips": list(m.slips),
        "giveups": list(m.giveups),
        "reset": None if m.reset is None else wire.RESETS[m.reset],
        "up_ms": m.up_ms,
        "down": None if m.down is None else list(m.down),
        "quiet": None if m.quiet is None else list(m.quiet),
    }


def _key(m: wire.HealthMsg) -> tuple:
    return tuple(getattr(m, f) if f in ("f5_deferred", "f5_clipped", "stray", "bad_crc", "tx_refused") else tuple(getattr(m, f) or ()) for f in CUMULATIVE) + (
        tuple(m.tec),
        tuple(m.rec),
    )


class LinkWatch:
    def __init__(self, log, health: Callable[[], list], stats: dict | Callable[[], dict]):
        """`health()`: the link's [(t, HealthMsg)], oldest first (LinkCore.health: takes its lock, so never call this holding it)."""
        self.log, self.health, self.stats = log, health, stats
        self.last: wire.HealthMsg | None = None
        self.last_key: tuple | None = None
        self.last_log = -math.inf
        self.last_snap = -math.inf
        self.snaps = 0

    def connected(self) -> None:
        """A new connection: its first HEALTH is a boot report (the board may have restarted while we were away)."""
        self.last = self.last_key = None

    def on_health(self, now: float, m: wire.HealthMsg) -> None:
        try:
            prev, self.last = self.last, m
            if prev is None or (m.up_ms is not None and prev.up_ms is not None and m.up_ms < prev.up_ms):
                self.log.add(
                    "g474_boot",
                    reset=None if m.reset is None else wire.RESETS[m.reset],
                    up_ms=m.up_ms,
                    first=prev is None,
                    was_up_ms=None if prev is None else prev.up_ms,
                )
            key = _key(m)
            if (key != self.last_key and now - self.last_log >= MIN_GAP) or now - self.last_log >= BASELINE:
                self.last_key, self.last_log = key, now
                self.log.add("health", **{k: v for k, v in row(now, m).items() if k != "t"})
        except Exception as e:  # noqa: BLE001 observing must never take the link down
            self.log.add("linkwatch_error", where="on_health", error=repr(e))

    def snapshot(self, kind: str, **why) -> None:
        """The G474 entered fault / the link was lost: write what explains it. Not under the link's lock (health() takes it)."""
        try:
            now = self.log.clock.now()
            if now - self.last_snap < SNAP_GAP:
                self.log.add("fault_snapshot_skipped", cause=kind, since_last=round(now - self.last_snap, 2))
                return
            self.last_snap = now
            self.snaps += 1
            rows = self.health()
            tail = [row(t, m) for t, m in rows if now - t <= TAIL_S]
            trend, last_sec = [], -math.inf
            for t, m in rows:
                if TAIL_S < now - t <= TREND_S and t - last_sec >= 1.0:
                    trend.append(row(t, m))
                    last_sec = t
            pinned = self.log.pin_raw(f"{self.snaps}")
            snap = self.stats() if callable(self.stats) else dict(self.stats)
            self.log.add("fault_snapshot", cause=kind, **why, health_tail=tail, health_trend=trend, link=snap, pinned_raw=pinned)
        except Exception as e:  # noqa: BLE001 logged in the link log
            self.log.add("linkwatch_error", where="snapshot", error=repr(e))
