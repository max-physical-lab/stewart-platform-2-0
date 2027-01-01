"""The link log's rows for what sp2-daemon tells that changes nothing in the machine: its events that are only recorded (board state, tube exit,
gyro, the raw log, the watch thread) and the telemetry's whole-turn relabels."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from core import cpuuse
from host.base import stallctx
from host.base.eventlog import EventLog

from .protocol import GYRO_STATES, Telemetry

FAULT_TEXT_ROWS = 16  # fault_text rows per state: a fault text the G474 keeps rewriting is not a flood


def measured[T](value: object, kind: Callable[[Any], T]) -> T | None:
    """The daemon's field converted, or None where it sent none: a value the daemon did not measure is never 0 (rule 13)."""
    return None if value is None else kind(value)


class EventRows:
    def __init__(self, log: EventLog) -> None:
        self.log = log
        # the last frame's per-leg relabel counts and reads, for the turn_jump line
        self._relabels_seen: tuple[tuple[int, ...], tuple[float, ...]] | None = None
        # the board state the last `board_state` event told, kept across connections: the daemon
        # tells the first STATUS of each connection, so a reconnect into the same state is no change (#1546)
        self._board_state_seen: str | None = None
        # the fault text the last `board_state` event carried, and the fault_text rows the current state has written
        self._fault_text_seen: str | None = None
        self._fault_text_rows = 0
        self._thermal = cpuuse.thermal()  # read as each daemon stall arrives: the level then
        # a held silence of the link reader asks for the machine's picture here (`thread_hold`), as StallWatch asks its snapshot (#1272)
        self._snapshot = stallctx.Snapshot(self._stall_context)

    def relabels(self, snap: Telemetry) -> None:
        """A leg whose relabel count moved since the last frame is logged `turn_jump`: its read now, and the read the last frame carried (`was`: up to one telemetry period before the relabel, the read the last frame carried)."""
        seen, self._relabels_seen = self._relabels_seen, (tuple(snap.relabels), tuple(snap.q_read))
        if seen is None:
            return
        legs = [i for i, (a, b) in enumerate(zip(seen[0], snap.relabels, strict=True)) if b != a]
        if legs:
            self.log.add(
                "turn_jump",
                legs=legs,
                was=[round(float(seen[1][i]), 4) for i in legs],
                q=[round(float(snap.q_read[i]), 4) for i in legs],
            )

    def board_state(self, ev: dict[str, Any]) -> None:
        """The daemon's `board_state` (sp2-daemon `BoardState`, #1546): a state change is a `state` row (`state`, `was`, `drives`, `fault`) and
        restarts the count of this state's `fault_text` rows. The same state with a fault text other than the last one told is a `fault_text`
        row (`state`, `fault`), at most FAULT_TEXT_ROWS per state. The daemon reports a state the host last told as the same, so a reconnect
        into the state the board was in writes nothing."""
        state = str(ev["state"])
        fault = None if ev.get("fault") is None else str(ev["fault"])
        if state != self._board_state_seen:
            drives = [str(d) for d in ev.get("drives") or []]
            self.log.add("state", state=state, was=self._board_state_seen, drives=drives, fault=fault)
            self._board_state_seen = state
            self._fault_text_rows = 0
        elif fault and fault != self._fault_text_seen and self._fault_text_rows < FAULT_TEXT_ROWS:
            self._fault_text_rows += 1
            self.log.add("fault_text", state=state, fault=fault)
        self._fault_text_seen = fault

    def tube_exit(self, ev: dict[str, Any]) -> None:
        """The daemon's pose filter left the tube of certified stream targets (sp2-core `Tube::observe`, #1539): the stream the host certified
        was not followed within the certificate's error ball (space/error.py `ERR`). One row per excursion, with the pose it stood at and its
        distance (mm, the ball metric) from the chain; the frame's `tube_exits` counts every tick outside."""
        self.log.add(
            "rt_tube_exit",
            pose=[float(v) for v in ev.get("pose") or []],
            dist_mm=float(ev.get("dist_mm", float("nan"))),
        )

    def gyro_blind(self, ev: dict[str, Any]) -> None:
        """The daemon's moving-gyro alarm, driven, has been blind for longer than a gap and its refill (sp2-core `GyroAlarm::last_blind`, #1617):
        told once per blind, with the cause (`GYRO_STATES`, by the telemetry's code), the daemon's link time it began and how long it had lasted. While
        it lasts the frame's `gyro_state` says the same."""
        state = ev.get("state")
        cause = (
            GYRO_STATES[state]
            if isinstance(state, int) and not isinstance(state, bool) and 0 <= state < len(GYRO_STATES)
            else f"unknown gyro state {state}"
        )
        self.log.add(
            "gyro_blind",
            cause=cause,
            since_link_s=ev.get("since_link_s"),
            blind_s=ev.get("blind_s"),
        )

    def unknown(self, kind: Any) -> None:
        """An event this host does not know: logged, never dropped (rule 13)."""
        self.log.add("rt_event_unknown", event=str(kind))

    def raw(self, kind: str, ev: dict[str, Any]) -> None:
        """The daemon's raw link log (rtcore rawlog.rs): a segment's anchor, silence and its end, records dropped, a log that stopped. Every
        `raw_` event is logged; one this host does not know is logged as unlisted, never dropped (rule 13)."""
        if kind == "raw_segment":
            self._on_raw_segment(ev)
        elif kind in ("raw_silent", "raw_resumed"):
            self._on_raw_quiet(kind, ev)
        elif kind == "raw_dropped":
            self.log.add("raw_dropped", dropped=measured(ev.get("dropped"), int))
        elif kind == "raw_failed":
            self.log.add(
                "raw_failed",
                errors=measured(ev.get("errors"), int),
                dropped=measured(ev.get("dropped"), int),
                reason=str(ev.get("reason") or "no reason given"),
            )
        else:
            self.unknown(kind)

    def _on_raw_segment(self, ev: dict[str, Any]) -> None:
        """The daemon opened raw segment `segment` (rtcore rawlog.rs). Its anchor is the `clock` line `wall_time` maps by (host/base/eventlog.py,
        #1067): the daemon's link time at that instant (`link_t`, the raw records' clock) and this log's own (`t`, every other row's), read back
        from the monotonic clock the two processes share. On REAL each process starts its own link time, seconds apart (#1892). An anchor with a
        null field (the link clock unreadable) is logged as an error, not guessed: a link time without its wall clock maps to nothing (rule 13)."""
        fields = ("t", "wall", "mono", "scale")
        if any(ev.get(k) is None for k in fields):
            missing = [k for k in fields if ev.get(k) is None]
            self.log.add("raw_segment_untimed", segment=ev.get("segment"), missing=missing)
            return
        self.log.add(
            "clock",
            t=round(self.log.clock.now() - (time.monotonic() - float(ev["mono"])) * float(ev["scale"]), 6),
            link_t=float(ev["t"]),
            wall=float(ev["wall"]),
            mono=float(ev["mono"]),
            scale=float(ev["scale"]),
            segment=int(ev["segment"]),
        )

    def _on_raw_quiet(self, kind: str, ev: dict[str, Any]) -> None:
        """The daemon's raw log went silent with the link up (`raw_silent`: no bytes for a minute, rtcore rawlog.rs QuietWatch) or took
        bytes again (`raw_resumed`). Logged: a raw log that stops growing is a recording that is not being kept (#1319)."""
        if kind == "raw_silent":
            self.log.add("raw_silent", for_s=measured(ev.get("for_s"), float))
        else:
            self.log.add("raw_resumed")

    def watch(self, kind: str, ev: dict[str, Any]) -> None:
        """The events of the daemon's watch thread (link_watch.rs): a silence of its link reader, or a run gap of the whole daemon."""
        if kind == "process_stall":
            self._on_run_gap(ev)
        else:
            self._on_link_silence(kind, ev)

    def _on_link_silence(self, kind: Any, ev: dict[str, Any]) -> None:
        """A silence of the daemon's link reader (link_watch.rs, #1272). `thread_hold` is its hold cut: the picture of the machine is asked
        for, as StallWatch asks its snapshot, and the hold is logged with the phase the reader was in. `thread_stall` is logged: `ms` is
        exact; `open` marks the report at 1 s of a silence still going, its closing report follows at its end. A field the daemon did
        not send is None: `core_wait_ms` where the kernel does not give it, and `phase` where the watch never held the silence."""
        thread = str(ev.get("thread", ""))
        if kind == "thread_hold":
            # False where a picture was taken less than EVERY_S ago: logged, so the skip is not silent (rule 13)
            picture = self._snapshot.take(thread)
            self.log.add("thread_hold", thread=thread, phase=ev.get("phase"), picture=picture)
            return
        phase = ev.get("phase")
        self.log.add(
            "thread_stall",
            thread=thread,
            ms=measured(ev.get("ms"), float),
            open=measured(ev.get("open"), bool),
            blind_ms=measured(ev.get("blind_ms"), float),
            majflt=measured(ev.get("majflt"), int),
            csw=measured(ev.get("csw"), int),
            core_wait_ms=measured(ev.get("core_wait_ms"), float),
            stacks={thread: [] if phase is None else [str(phase)]},
            thermal=self._thermal(),
        )

    def _on_run_gap(self, ev: dict[str, Any]) -> None:
        """A run gap of the daemon (link_watch.rs RunGap, #1303): its watch thread woke `ms` late. That thread is not the RT tick (which runs
        the Mach time-constraint class on macOS, SCHED_FIFO on Linux, and may have run), so this is no "whole process not run": it is logged as
        `process_stall` with `who="rust"`, and the
        link-stall metric counts it apart from the hub's own run gaps (host/analysis/linkstall.py DAEMON). `core_wait_ms` near `ms`:
        the machine's other load held it off. A field the daemon did not send is None, never 0.
        Not observed on the RT path: the hub process's own run gaps (host/base/stallwatch.py). The hub
        still carries Stop, the pose stream, power and the lease there, but RtRunner starts no StallWatch."""
        self.log.add(
            "process_stall",
            who="rust",
            ms=measured(ev.get("ms"), float),
            majflt=measured(ev.get("majflt"), int),
            csw=measured(ev.get("csw"), int),
            core_wait_ms=measured(ev.get("core_wait_ms"), float),
            thermal=self._thermal(),
        )

    def _stall_context(self, **fields: Any) -> None:
        """The picture a held silence asked for (host/base/stallctx.py Snapshot): logged as `stall_context`, from the snapshot's thread."""
        self.log.add("stall_context", **fields)
