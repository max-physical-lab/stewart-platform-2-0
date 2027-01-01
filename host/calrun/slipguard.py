"""Camera slip alarms latch doubt and hold the machine.

A row counts only against the zeros its encoder read was calibrated with (`current`): one exposed before a zero write judges the old zeros."""

from __future__ import annotations

import logging
import math
import threading
import time

import numpy as np

from hwc.ops import jsonlog
from host.cal.visionlimits import TRUST_PX
from host.link.calmodel import TURN
from host.calrun import calreads, consistency, zerocheck
from host.machine.machine import SLIPPED
from host.rules import zeros

K = 3  # rows in a row (Live: ~0.2 s at camd's 15 Hz): one row's bad pairing or a stray detection does not stop the machine
# deg of crank a sound leg does not turn on its motor. Between two stills with the plate in the same place, sound legs read 0.6 apart at the most (1972
# pairs of REAL's, 12-14 to 12-25; 0.3 in 99 of 100)
SLID_DEG = 1.0
REZEROED_DEG = 1.0  # deg: a zero that moved this much is a new zero; a smaller step refines the same one
SIGMAS = 3.0  # a row's error counts past its limit only beyond this many of its own σ (the crank's speed times the time's uncertainty)


def slid(before, after) -> dict[int, float]:
    """The legs that turned on their motors, by how far (deg of crank), read off the zeros (rad) a calibration found and those it left: a leg whose
    zero moved SLID_DEG more than the six legs' middle one. What moved them all alike is the camera's or the plate's, no leg's."""
    d = np.asarray(after, float) - np.asarray(before, float)
    d = np.degrees(
        d - TURN * np.round(d / TURN)
    )  # (a zero is a fraction of a turn: past half of one it comes back from the other side)
    d -= np.median(d)
    return {int(i): round(float(d[i]), 1) for i in np.flatnonzero(np.abs(d) > SLID_DEG)}


def judged(row: dict) -> bool:
    """The row judged the legs: the board found and its pixels fitted (rms_px <= TRUST_PX)."""
    return bool(row.get("ok")) and row.get("e_deg") is not None and float(row.get("rms_px", np.inf)) <= TRUST_PX


def over(row: dict) -> set[int]:
    """The legs this row puts off their read by the camera's limit at its pose (zerocheck.row_limit), beyond its uncertainty; empty when the row
    is not judged."""
    if not judged(row):
        return set()
    e = np.abs(np.asarray(row["e_deg"], float)) - SIGMAS * float(row.get("sigma_deg") or 0.0)
    return {int(i) for i in np.flatnonzero(e >= zerocheck.row_limit(row))}


class SlipGuard:
    def __init__(self, live, k: int = K):
        self.live, self.k = live, k
        self.streak: dict[
            int, int
        ] = {}  # leg -> rows in a row over (not `run`: the Engine's drive state has that name)
        self.tripped: dict | None = None  # the last trip ({legs, e_deg, at, why}), for the page
        self._zeros: tuple | None = None  # the (turns, zero) in force at the last row
        self._since = -math.inf  # monotonic: rows exposed before this were read with other zeros
        self.lock = threading.Lock()  # the trip's: a trip sets the flag under it (rows come from the stream's thread and the vision thread's Measure and checks)

    def current(self, row: dict) -> bool:
        """Whether this streamed row (its `t_exp`) was read with the zeros in force now."""
        s = self.live.session
        if s is None or (calib := s.calib) is None:
            return True  # (nothing to compare with: `consume` judges nothing without a session either)
        now = (tuple(calib.turns), np.asarray(calib.zero, float))
        with self.lock:
            was, self._zeros = self._zeros, now
            if was is not None and (was[0] != now[0] or np.abs(was[1] - now[1]).max() >= math.radians(REZEROED_DEG)):
                self._since, self.streak = time.monotonic(), {}
            return float(row["t_exp"]) > self._since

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
            if calreads.store(s).read().get("pending"):  # a re-zero is between the board's relabel and its publish
                self.streak = {}
                return False
            machine = s.machine
            # A doubt already standing says nothing new once every hit leg has tripped before; otherwise a slip takes back whole turns proven earlier.
            doubted = (
                machine.zeros_unverified is not None and zeros.trust_of(machine) is not zeros.ZeroTrust.WHOLE_TURNS
            )
            if doubted and all(self.streak[i] > self.k for i in hit):
                return False
            zeros.end_turns_proven(machine)
            if doubted:
                return False
            e = [round(float(x), 2) for x in row["e_deg"]]
            why = f"legs {hit} {SLIPPED} {zerocheck.row_limit(row):g}° or more off their encoders ({e}); the zeros are doubted until a camera still writes them"
            machine.zeros_unverified = why
            self.tripped = {"legs": hit, "e_deg": e, "at": row.get("at"), "why": why}
        self.live.hold(why)
        jsonlog.event(logging.getLogger(__name__), logging.WARNING, "slip_trip", f"slip guard: {why}")
        try:
            zerocheck.adopt_rev(s, zerocheck.mark_unsafe(calreads.store(s), hit, why))
        except Exception as err:  # noqa: BLE001 the guard never takes the stream down: the flag holds in this session either way
            jsonlog.event(
                logging.getLogger(__name__),
                logging.ERROR,
                "slip_marker_not_written",
                f"slip guard: the file's zeros marker not written ({type(err).__name__}: {err})",
            )
        return True
