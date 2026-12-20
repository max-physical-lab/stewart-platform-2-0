"""Camera slip alarms latch doubt and hold the machine."""

from __future__ import annotations

import logging
import threading

import numpy as np

from host import jsonlog
from host.cal.visionlimits import TRUST_PX
from host.calrun import calreads, consistency, zerocheck
from host.rules import zeros

K = 3  # rows in a row (Live: ~0.2 s at camd's 15 Hz): one row's bad pairing or a stray detection does not stop the machine
SIGMAS = 3.0  # a row's error counts past SAFE_DEG only beyond this many of its own σ (the crank's speed times the time's uncertainty)


def judged(row: dict) -> bool:
    """The row judged the legs: the board found and its pixels fitted (rms_px <= TRUST_PX)."""
    return bool(row.get("ok")) and row.get("e_deg") is not None and float(row.get("rms_px", np.inf)) <= TRUST_PX


def over(row: dict) -> set[int]:
    """The legs this row puts SAFE_DEG or more off their read, beyond its uncertainty; empty when the row is not judged."""
    if not judged(row):
        return set()
    e = np.abs(np.asarray(row["e_deg"], float)) - SIGMAS * float(row.get("sigma_deg") or 0.0)
    return {int(i) for i in np.flatnonzero(e >= zerocheck.SAFE_DEG)}


class SlipGuard:
    def __init__(self, live, k: int = K):
        self.live, self.k = live, k
        self.streak: dict[
            int, int
        ] = {}  # leg -> rows in a row over (not `run`: the Engine's drive state has that name)
        self.tripped: dict | None = None  # the last trip ({legs, e_deg, at}), for the page
        self.unwritten = False  # the last trip's marker did not reach the file: the file's `safe` is then not the flag's source (zerocheck follows the file only when this is false)
        self.lock = threading.Lock()  # the flag's: a trip sets it and the zero check clears it under this (rows come from the stream's thread and the vision thread's Measure and checks)

    def clear_if(self, machine, before) -> bool:
        """The zero check's clear (host/calrun/zerocheck.py run): `machine.zeros_unverified` set to None only while it still is `before`,
        under the lock a trip sets it under, so a trip between the check's compare and its clear is never wiped. False: it changed."""
        with self.lock:
            if machine.zeros_unverified != before:
                return False
            machine.zeros_unverified = None
            return True

    def consume(self, row: dict) -> bool:
        """True when this row trips the guard (the host held, the zeros refused and marked)."""
        legs = over(row)
        if judged(row):
            self.live.consistency.look(consistency.CAMERA, not legs)  # (one row's word; the trip below needs K)
        with self.lock:
            self.streak = {i: self.streak.get(i, 0) + 1 for i in legs}
            hit = sorted(i for i, n in self.streak.items() if n >= self.k)
            s = self.live.session
            if not hit or s is None:
                return False
            machine = s.machine
            was_blocked = machine.zeros_unverified is not None
            was_proven = zeros.trust_of(machine) is zeros.ZeroTrust.WHOLE_TURNS
            if was_blocked and not was_proven and all(self.streak[i] > self.k for i in hit):
                return False
            zeros.end_turns_proven(machine)
            if was_blocked and not was_proven:
                return False
            e = [round(float(x), 2) for x in row["e_deg"]]
            why = f"legs {hit} slipped: the camera reads them {zerocheck.SAFE_DEG:g}° or more off their encoders ({e}); holding until camera calibration"
            machine.zeros_unverified = why
            self.tripped = {"legs": hit, "e_deg": e, "at": row.get("at")}
        self.live.hold(why)
        jsonlog.event(logging.getLogger(__name__), logging.WARNING, "slip_trip", f"slip guard: {why}")
        try:
            zerocheck.adopt_rev(s, zerocheck.mark_unsafe(calreads.store(s), e, why))
            self.unwritten = False
        except Exception as err:  # noqa: BLE001 the guard never takes the stream down: the flag holds in this session either way
            self.unwritten = True
            jsonlog.event(
                logging.getLogger(__name__),
                logging.ERROR,
                "slip_marker_not_written",
                f"slip guard: the file's zeros marker not written ({type(err).__name__}: {err})",
            )
        return True
