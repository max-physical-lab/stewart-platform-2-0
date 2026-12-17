"""The slip guard (#374): a crank that slips past its encoder after the zero check (the gearbox output, the crank's clamp) is invisible to the
encoders, so the camera judges it while the machine moves. Every row of the vision calibration's stream (whatever the page's Live) and every
Measure still (host/camera/visioncal.py `_guard`) is read here. The rule is the Enable gate's (host/calrun/zerocheck.py SAFE_DEG), applied
continuously: K rows in a row that each put the same leg SAFE_DEG or more off its read, beyond the row's own uncertainty (3 σ), each with
the board's pixels fitted (rms_px ≤ TRUST_PX), mean the leg is not where the host drives it. The guard then holds the host at once, and
only then asks the plate IMU whether the claim can be denied (#585, at rest): a hold is safe and never moves, so nothing waits before it
(#1120: in #1109 the gravity window ran first, under load, and the hold came 6.85 s after the third bad row). A denied claim leaves the
machine held where it is, the zeros as they were. Otherwise the guard marks the zeros unsafe in the file (so a restart remembers); Enable
and driving are then refused until the zero check passes again (zerocheck.run).

12-05 (REAL, record plate-1205c): leg 2 read 9 to 62° off for 50 stills after a check that passed at 0.07°, and nothing stopped the record.

    guard = SlipGuard(live); guard.consume(row)   (row: {ok, e_deg, rms_px, sigma_deg?}; Measure's stills have no sigma: 0)
"""

from __future__ import annotations

import logging
import math
import threading
import time

import numpy as np

from host import jsonlog
from host.cal import imucal
from host.cal.visionlimits import TRUST_PX
from host.calrun import calreads, consistency, zerocheck
from host.rules import zeros
from host.session.basicmodes import at_rest

K = 3  # rows in a row (Live: ~0.2 s at camd's 15 Hz): one row's bad pairing or a stray detection does not stop the machine
CLAIM_X_CLEAN = 3.0  # at rest, a claim that puts the plate's tilt this many floors (slipsolve.CLEAN_DEG) from the IMU's gravity, the reads fitting it, is the camera's, not a slip
DENY_S = 60.0  # s a denied claim is not held for nor asked of the IMU again (a board taken off the plate keeps claiming: one hold and one gravity window a minute, not one a row)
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
        self.denied: dict | None = (
            None  # the last claim the IMU's gravity denied ({legs, e_deg, reads_deg, claim_deg, at}): no trip, for the page
        )
        self._denied_at = -math.inf  # monotonic s of that denial
        self._held: tuple[float, tuple] | None = (
            None  # (monotonic s, the still gravity window) of the last claim's read (imu_tilts)
        )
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
            if (
                not hit or s is None or s.machine.zeros_unverified is not None
            ):  # (already refused: the check that clears it is the zero check's)
                return False
        e = [round(float(x), 2) for x in row["e_deg"]]
        if self._denied_recently(
            hit
        ):  # (the same claim the IMU denied, still at rest: no second hold, no second window)
            return False
        rest = at_rest(s)  # (before the hold: a claim made while something drove is the camera's, as it always was)
        self.live.hold(
            f"legs {hit}: the camera reads them {zerocheck.SAFE_DEG:g}° or more off their encoders ({e}); holding while the plate IMU judges it"
        )
        if rest and self._imu_denies(
            hit, e
        ):  # (after the hold, outside the lock: a gravity window is about a second, unbounded under load)
            return False
        with self.lock:
            if s.machine.zeros_unverified is not None:  # (a trip or the check changed it while the IMU was read)
                return False
            why = f"legs {hit} slipped: the camera reads them {zerocheck.SAFE_DEG:g}° or more off their encoders ({e}); holding, Enable refused until the zero check passes"
            # the doubt ends the turns-proven state first: a proof taken before this trip is void (host/rules/zeros.py)
            zeros.end_turns_proven(s.machine)
            s.machine.zeros_unverified = why
            self.tripped = {"legs": hit, "e_deg": e, "at": row.get("at")}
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

    def imu_tilts(self, e_deg) -> tuple[float, float] | None:
        """The plate IMU against a camera's claim (#585):
        one still gravity window now, or the last one while it still speaks (restwindow.REUSE_S, with the stream reading as running), then the tilt
        residual of the reads and of the reads plus `e_deg` (the camera's per-leg offsets), inf where the claimed pose does not close. None: no window
        to be had (the plate, the stream or the calibration is someone else's): the claim stands unjudged."""
        from host.calrun import (
            restwindow,
            slipsolve,
        )  # lazy: scipy, numba (the vision thread's module load stays light)

        s = self.live.session
        st = s.machine.status()
        why, held = restwindow.due(self.live, st), None
        if why is None and not imucal.stale(calreads.store(s).history()):
            got = restwindow.gravity_window(s, st)
            if isinstance(got, str):
                why = got
            else:
                held = got
                self._held = (time.monotonic(), got)
        if (
            held is None and why == "stream" and self._held is not None
        ):  # the last window still speaks while the stream reads as running
            at, last = self._held
            moved = np.degrees(np.abs(np.asarray(st.q, float) + s.calib.zero_error - last[1])).max()
            if (
                time.monotonic() - at <= restwindow.REUSE_S
                and at_rest(s)
                and not st.fault
                and moved <= restwindow.STILL_DEG
            ):
                held = last
        if held is None:
            return None
        cal, q1, f = held
        obs = [slipsolve.Obs.of(cal, q1, f)]
        return slipsolve.tilt_rms(s.host.cad, cal, obs), slipsolve.tilt_rms(
            s.host.cad, cal, obs, tuple(range(len(q1))), np.radians(np.asarray(e_deg, float))
        )

    def _denied_recently(self, hit: list[int]) -> bool:
        """The same claim the IMU denied less than DENY_S ago, and the plate still at rest: the last answer holds (a board taken off the plate
        keeps claiming: one hold and one gravity window a minute, not one a row)."""
        with self.lock:
            same = (
                time.monotonic() - self._denied_at < DENY_S and self.denied is not None and self.denied["legs"] == hit
            )
        return same and at_rest(self.live.session)

    def _imu_denies(self, hit: list[int], e: list[float]) -> bool:
        """The plate IMU against the camera's claim (#585: a person took the calibration board off, the camera read 11° or more off on two legs, the
        plate and its reads had not moved, the machine was off). At rest, with the IMU's still window (restwindow): the reads fit gravity and the claimed pose
        does not (a tilt-blind claim, yaw or height, the IMU cannot deny: it trips as before). While anything drives, or when no hold can be taken, the
        camera's word stands. Asked after the guard's hold, only for a claim made at rest. True: the claim is denied (kept in `denied` for the
        page), nothing trips: the machine stays held where it is."""
        from host.calrun import slipsolve  # lazy: scipy, numba (the vision thread's module load stays light)

        now = time.monotonic()
        try:
            tilts = self.imu_tilts(e)
        except Exception:  # noqa: BLE001 the guard never takes the stream down: an IMU that cannot be read is no denial
            return False
        if tilts is None:
            return False
        reads, claim = tilts
        if not (
            reads <= slipsolve.CLEAN_DEG and not claim < CLAIM_X_CLEAN * slipsolve.CLEAN_DEG
        ):  # (a claim that does not close a pose, inf, is not under CLAIM_DEG either)
            return False
        with self.lock:
            self._denied_at = now
            self.denied = {
                "legs": hit,
                "e_deg": e,
                "reads_deg": round(reads, 3),
                "claim_deg": None if math.isinf(claim) else round(claim, 3),
                "at": time.time(),
            }
        jsonlog.event(
            logging.getLogger(__name__),
            logging.WARNING,
            "slip_claim_denied",
            f"slip guard: the camera reads legs {hit} off ({e}); the plate IMU feels the reads' pose to {reads:.2f}° and the claim's to {claim:.1f}°: no trip",
        )
        return True
