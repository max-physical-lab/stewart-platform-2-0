"""The slip guard (#374): a crank that slips past its encoder after the zero check (the gearbox output, the crank's clamp) is invisible to the
encoders, so the camera judges it while the machine moves. Every row of the vision calibration's stream (whatever the page's Live) and every
Measure still (host/camera/visioncal.py `_guard`) is read here. The rule is the Enable gate's (host/calrun/zerocheck.py SAFE_DEG), applied
continuously: K rows in a row that each put the same leg SAFE_DEG or more off its read, beyond the row's own uncertainty (3 σ), each with
the board's pixels fitted (rms_px ≤ TRUST_PX), mean the leg is not where the host drives it. The guard then holds the host, and
marks the zeros unsafe in the file (so a restart remembers). Enable and driving are then refused until the zero check passes again
(zerocheck.run).

12-05 (REAL, record plate-1205c): leg 2 read 9 to 62° off for 50 stills after a check that passed at 0.07°, and nothing stopped the record.

    guard = SlipGuard(live); guard.consume(row)   (row: {ok, e_deg, rms_px, sigma_deg?}; Measure's stills have no sigma: 0)
"""

from __future__ import annotations

import logging
import threading

import numpy as np

from host import jsonlog
from host.cal.skiprule import TRUST_PX
from host.calrun import calreads, zerocheck

K = 3  # rows in a row (Live: ~0.2 s at camd's 15 Hz): one row's bad pairing or a stray detection does not stop the machine
SIGMAS = 3.0  # a row's error counts past SAFE_DEG only beyond this many of its own σ (the crank's speed times the time's uncertainty)


def over(row: dict) -> set[int]:
    """The legs this row puts SAFE_DEG or more off their read, beyond its uncertainty; empty when the row is not judged or its pixels do
    not fit."""
    if not row.get("ok") or row.get("e_deg") is None or not float(row.get("rms_px", np.inf)) <= TRUST_PX:
        return set()
    e = np.abs(np.asarray(row["e_deg"], float)) - SIGMAS * float(row.get("sigma_deg") or 0.0)
    return {int(i) for i in np.flatnonzero(e >= zerocheck.SAFE_DEG)}


class SlipGuard:
    def __init__(self, live, k: int = K):
        self.live, self.k = live, k
        self.streak: dict[int, int] = {}  # leg -> rows in a row over (not `run`: the Engine's drive state has that name)
        self.tripped: dict | None = None  # the last trip ({legs, e_deg, at}), for the page
        self.unwritten = False  # the last trip's marker did not reach the file: the file's `safe` is then not the flag's source (zerocheck follows the file only when this is false)
        self.lock = (
            threading.Lock()
        )  # the flag's: a trip sets it and the zero check clears it under this (rows come from the stream's thread and the vision thread's Measure and checks)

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
        with self.lock:
            self.streak = {i: self.streak.get(i, 0) + 1 for i in legs}
            hit = sorted(i for i, n in self.streak.items() if n >= self.k)
            s = self.live.session
            if not hit or s is None or s.machine.zeros_unverified is not None:  # (already refused: the check that clears it is the zero check's)
                return False
            e = [round(float(x), 2) for x in row["e_deg"]]
            why = f"legs {hit} slipped: the camera reads them {zerocheck.SAFE_DEG:g}° or more off their encoders ({e}); holding, Enable refused until the zero check passes"
            s.machine.zeros_unverified = why
            self.tripped = {"legs": hit, "e_deg": e, "at": row.get("at")}
        self.live.hold(why)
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
