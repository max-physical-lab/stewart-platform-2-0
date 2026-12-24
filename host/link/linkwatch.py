"""What the link keeps so that a fault can be explained afterwards (2026-11-28: a fault at 13:19 was found at 14:30, and by then the raw
bytes of 13:19 were rotated away and the G474's counters were only in memory: nothing said whether the CAN buses had been erroring for
minutes, one leg or all six went silent first, or the board had rebooted).

  `health`        a HEALTH frame whose cumulative counters moved (or tec / rec changed), at most once a second, and every
                  BASELINE s whatever happens: a quiet link logs one line a minute, a troubled one a time series
  `g474_boot`     the first HEALTH of a connection, and any HEALTH whose up_ms is lower than the last one's (a reboot the link
                  never saw): the reset cause (wire.RESETS) and the uptime
  `follow_diag`   what the board read of the drive that stopped following F5 (#1866, #341): one row a diagnosis, every register with its status
                  and times (`diag_row`)
  `fault_snapshot` the moment the G474 enters `fault` or the link is lost: the last HEALTH rows at full rate (TAIL_S) and the
                  minutes before at 1 Hz (TREND_S), the status and the link counters (the bytes around the event are in the raw log, at its `t`)
Rows are plain dicts of numbers (a log line is read with grep and jq, not with this code). Nothing here raises into the link."""

from __future__ import annotations

import math
from typing import Callable

from host.base.linkvocab import DIAG_ENDS, DIAG_HOLDS, RATIO, DiagRead, FollowDiag
from host.link import wire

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
    "tgt",
)  # asks / misses move all the time; down: None on an older layout (#519); tgt: the TARGET drops (#1158)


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
        "tgt": None if m.tgt is None else list(m.tgt),
    }


# What a register's bytes say, big-endian as the drive sends them: (unit, one count in it, signed). 0x35 is the board's own `origin`; 0x90's layout is
# not documented (docs/hardware/servo42d), so only its bytes are kept. 0x39 and 0x32 count in the drive's own direction, which on a leg mounted
# mirrored is the opposite of the row's other angles: the unit says so.
DIAG_UNITS = {
    0x39: ("crank deg, drive direction", 360 / 51200 / RATIO, True),  # the position error: 51200 a motor turn
    0x32: ("motor rpm, drive direction", 1, True),
    0x3E: ("stall status", 1, False),
    0x34: ("io bits", 1, False),
}


def _finite(x: float, scale: float = 1.0, digits: int = 3) -> float | None:
    return round(x * scale, digits) if math.isfinite(x) else None


def _name(names: tuple[str, ...], code: int) -> str:
    return names[code] if code < len(names) else f"code {code}"


def _diag_status(m: FollowDiag, r: DiagRead) -> str:
    """answered; never_sent; timed_out: asked, and no answer in all the time the firmware gives a diagnosis (FW_DIAG_CAP: asked_ms against done_ms
    says how much of it this register had); cut_short: asked, and the diagnosis ended first for another reason (the row's `end`).
    never_sent is also a request the full or bus-off transmitter refused every time (HEALTH `tx_refused`), and timed_out also an answer that came
    damaged and was dropped (HEALTH `bad_crc`)."""
    if math.isfinite(r.answered):
        return "answered"
    if not math.isfinite(r.asked):
        return "never_sent"
    return "timed_out" if _name(DIAG_ENDS, m.end) == "cap" else "cut_short"


def _diag_read(m: FollowDiag, r: DiagRead) -> dict:
    status = _diag_status(m, r)
    out = {
        "reg": f"0x{r.code:02X}",
        "status": status,
        "asked_ms": _finite(r.asked - m.t, 1e3),
        "answered_ms": _finite(r.answered - m.t, 1e3),
        "raw": r.data.hex() if status == "answered" else None,
    }
    if r.code == 0x35:
        return {**out, "value": _finite(m.origin), "unit": "crank deg"}
    if r.code not in DIAG_UNITS:
        return out
    unit, one, signed = DIAG_UNITS[r.code]
    count = int.from_bytes(r.data, "big", signed=signed) if status == "answered" else math.nan
    return {**out, "value": _finite(count * one), "unit": unit}


def diag_row(m: FollowDiag) -> dict:
    """A follow fault's diagnosis as a log row. `fault_s` is the fault on the G474's clock (STATUS `now`), every `_ms` counts from it; angles are crank deg."""
    return {
        "n": m.n,
        "leg": m.leg,
        "end": _name(DIAG_ENDS, m.end),
        "hold": _name(DIAG_HOLDS, m.hold),
        "fault_s": _finite(m.t, digits=6),
        "done_ms": _finite(m.done - m.t, 1e3),
        "command_deg": _finite(m.command),
        "read_deg": _finite(m.read),
        "reads": [_diag_read(m, r) for r in m.reads],
    }


def diag_of(ev: dict) -> FollowDiag:
    """sp2-daemon's `follow_diag` event (rtcore protocol/events.rs FollowDiagEvent) as the message it was decoded from; null is NaN."""
    num = lambda x: math.nan if x is None else float(x)
    return FollowDiag(
        n=ev["n"],
        leg=ev["leg"],
        end=ev["end"],
        hold=ev["hold"],
        t=num(ev["t"]),
        done=num(ev["done"]),
        command=num(ev["command"]),
        read=num(ev["read"]),
        origin=num(ev["origin"]),
        reads=tuple(
            DiagRead(r["code"], num(r["asked"]), num(r["answered"]), bytes.fromhex(r["data"])) for r in ev["reads"]
        ),
    )


def _key(m: wire.HealthMsg) -> tuple:
    return tuple(
        getattr(m, f)
        if f in ("f5_deferred", "f5_clipped", "stray", "bad_crc", "tx_refused")
        else tuple(getattr(m, f) or ())
        for f in CUMULATIVE
    ) + (
        tuple(m.tec),
        tuple(m.rec),
    )


class LinkWatch:
    def __init__(self, log, health: Callable[[], list], stats: dict | Callable[[], dict]):
        """`health()`: the link's [(t, HealthMsg)], oldest first (RtMachine.health: takes `_health_lock`, so never call this holding it)."""
        self.log, self.health, self.stats = log, health, stats
        self.last: wire.HealthMsg | None = None
        self.last_key: tuple | None = None
        self.last_log = -math.inf
        self.last_snap = -math.inf
        self.snaps = 0
        self.last_diag: tuple[int, float] | None = None  # (n, t) of the last diagnosis logged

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

    def on_diag(self, ev: dict) -> None:
        """A follow fault's diagnosis (sp2-daemon's `follow_diag` event). The G474 sends the same one again while its fault stands: one row."""
        try:
            m = diag_of(ev)
            if (m.n, m.t) != self.last_diag:
                self.log.add("follow_diag", **diag_row(m))
                self.last_diag = (m.n, m.t)
        except Exception as e:  # noqa: BLE001 logged in the link log
            self.log.add("linkwatch_error", where="on_diag", error=repr(e))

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
            snap = self.stats() if callable(self.stats) else dict(self.stats)
            self.log.add("fault_snapshot", cause=kind, **why, health_tail=tail, health_trend=trend, link=snap)
        except Exception as e:  # noqa: BLE001 logged in the link log
            self.log.add("linkwatch_error", where="snapshot", error=repr(e))
