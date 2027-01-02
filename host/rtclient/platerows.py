"""The link log's rows only a tilting plate's daemon tells (the pose tube, the moving-gyro alarm), beside the rows every machine has
(eventrows.py), with this host's thermal level and stall picture."""

from __future__ import annotations

from typing import Any

from core import cpuuse
from host.base import stallctx
from hwc.motor.eventlog import EventLog

from hwc.motor.eventrows import EventRows
from hwc.motor.protocol import GYRO_STATES


class PlateRows(EventRows):
    def __init__(self, log: EventLog) -> None:
        super().__init__(log, cpuuse.thermal(), stallctx.Snapshot)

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
