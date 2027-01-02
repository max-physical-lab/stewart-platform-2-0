"""The G474's CAN TX FIFO (3 deep per bus, hal_can.c) in the emulated machine, and the starvation it caused: the core's slot for a drive's position read
landing on a full FIFO was refused, and asked again a whole `every` later at the same phase, 70-240 ms (bench 2026-11-26: legs 2 and 5, the third drive of a
bus, ~6 a 100 s run). The fix (a refused read asked again on the next timer tick, a position older than FW_READ_MAX asked on the slot whatever else carries
it) is the contract of firmware/g474/test/ut_read_age.c with the port refusing on purpose; here the port refuses as the board's does (frames queued, TX
completion reported), over the six SERVO42D models, in-process (host/emu/board.py Rig, a stand-in host that streams ideally: not through the pty emulator).

Since the reads moved to the gap after an F5 (12-01, fw_slots.c reply_clear) a bus's frames no longer fill the 3-deep FIFO here, and the 11-26
stall no longer reproduces in this model in any form: on a FIFO of 2 (refused ~1,100 times in 20 s) the core as built and the core without the retry
both leave a read 65-140 ms old (seeds 3-5, 12-01, ticks on the fit's line). So this file holds what the model still shows: on the board's FIFO no
read starves (13-18 ms), and the FIFO is modelled (a FIFO of 2 refuses). The retry's own contract is ut_read_age.c's."""

from __future__ import annotations

import numpy as np

from host.emu import board as B
from hwc.motor.emu import board as shared

SECONDS = 20.0  # the stream (the board stalled ~6 times in 100 s)
LONGEST = 0.045  # s: a position-read gap this long while ON is a stall (FW_STALL_READ)


def longest_gaps(lib=None, seconds: float = SECONDS, seed: int = 3, fifo: int = shared.FIFO) -> tuple[np.ndarray, int]:
    """(each leg's longest gap between new position reads, s; the port's refusals) over `seconds` of the stream of a booted machine."""
    board = B.build(seed, "crude", booted=True, lib=lib, fifo=fifo)
    w, app, g = board.world, board.app, board.ghost
    assert g is not None
    shared.run_to(board, w.p.t + 1.0, g)
    last, worst = np.array([app.get(4, i) for i in range(6)]), np.zeros(6)
    end = w.p.t + seconds
    while w.p.t < end:
        shared.run_to(board, w.p.t + shared.STREAM, g)
        now = np.array([app.get(4, i) for i in range(6)])
        moved = now != last
        worst = np.where(moved, np.maximum(worst, now - last), worst)
        last = np.where(moved, now, last)
    assert app.state == "on", (app.state, app.status(w.p.t)["fault"])
    return worst, int(app.count(20))


def test_the_core_as_built_never_starves_a_read_and_the_fifo_is_modelled():
    worst, _ = longest_gaps()
    assert worst.max() < LONGEST, worst.round(3)  # (13-18 ms measured 12-01, seeds 3-5)
    _, refused = longest_gaps(fifo=2)
    assert refused > 100, "the port never found its FIFO full: the model is not there"
