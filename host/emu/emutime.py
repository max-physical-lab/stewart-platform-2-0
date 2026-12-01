"""The emulated machine's time: sim.timescale on an emu session scales its link clock (host/link/linkio.py Clock, a file the
emulator's process reads: --clock), so the host's tick and the emulator's world run at one scale, and sim.state reports its pause and scale.
A real machine's time is the world's: none of this."""

from __future__ import annotations

import math

from host.link.linkio import MAX_K


def timescale(live, page, msg: dict) -> None:
    """sim.timescale: link seconds per wall second, now or from the resume (0 < k ≤ MAX_K)."""
    k = float(msg["k"])
    if not (math.isfinite(k) and 0 < k <= MAX_K):
        raise ValueError(f"timescale {msg['k']!r}: want 0 < k ≤ {MAX_K:g}")
    live.session.clock.rate(k)


def state(clock) -> dict:
    """The frame's and hello's `paused` and `k` (a real machine's clock: never paused, k 1)."""
    return {"paused": clock.scale == 0, "k": clock.k}
