"""The G474's CAN TX FIFO (3 deep per bus, hal_can.c) in the emulated machine, and the starvation it caused: the core's slot for a drive's position read
landing on a full FIFO was refused, and asked again a whole `every` later at the same phase, 70-240 ms (bench 2026-11-26: legs 2 and 5, the third drive of a
bus, ~6 a 100 s run). The fix (a refused read asked again on the next timer tick, a position older than FW_READ_MAX asked on the slot whatever else carries
it) is the contract of firmware/g474/test/ut_read_age.c with the port refusing on purpose; here the port refuses as the board's does (frames queued, TX
completion reported), over the six SERVO42D models, in-process (host/emu/board.py Rig, a stand-in host that streams ideally: not through the pty emulator).

Since the reads moved to the gap after an F5 (12-01, fw_slots.c reply_clear) a bus's frames no longer fill the 3-deep FIFO here (0 refusals in 20 s; the
old slots 1, and neither starved without the fix: the 11-26 stall no longer reproduces in this model), so the fix is shown on a FIFO of 2: refused often,
no read starved with it, starved without it."""

from __future__ import annotations

import numpy as np
import pytest

from host.emu import board as B
from tests.g474c import mutant

SECONDS = 20.0  # the stream (the board stalled ~6 times in 100 s)
LONGEST = 0.045  # s: a position-read gap this long while ON is a stall (FW_STALL_READ)


def longest_gaps(lib=None, seconds: float = SECONDS, seed: int = 3, fifo: int = B.FIFO) -> tuple[np.ndarray, int]:
    """(each leg's longest gap between new position reads, s; the port's refusals) over `seconds` of the stream of a booted machine."""
    board = B.build(seed, "crude", booted=True, lib=lib, fifo=fifo)
    w, app, g = board.world, board.app, board.ghost
    assert g is not None
    B.run_to(board, w.p.t + 1.0, g)
    last, worst = np.array([app.get(4, i) for i in range(6)]), np.zeros(6)
    end = w.p.t + seconds
    while w.p.t < end:
        B.run_to(board, w.p.t + B.STREAM, g)
        now = np.array([app.get(4, i) for i in range(6)])
        moved = now != last
        worst = np.where(moved, np.maximum(worst, now - last), worst)
        last = np.where(moved, now, last)
    assert app.state == "on", (app.state, app.status(w.p.t)["fault"])
    return worst, int(app.count(20))


def test_the_core_as_built_never_starves_a_read_and_a_fifo_of_two_is_refused_often():
    worst, _ = longest_gaps()
    assert worst.max() < LONGEST, worst.round(3)
    worst, refused = longest_gaps(fifo=2)
    assert refused > 100, "the port never found its FIFO full: the model is not there"
    assert worst.max() < LONGEST, (refused, worst.round(3))  # (41.7 ms measured 12-01)


@pytest.mark.slow
def test_without_the_retry_and_the_age_bound_a_read_starves():
    worst, refused = longest_gaps(mutant.build(mutant.NO_READ_RETRY), fifo=2)
    print("\nMUTANT longest gaps (s)", worst.round(3), "refused", refused)
    assert worst.max() > LONGEST, (refused, worst.round(3))  # (59.7 ms measured 12-01)
