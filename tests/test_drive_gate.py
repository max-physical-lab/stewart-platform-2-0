"""The one gate of the driving verbs (host/cal/zerogate.py drive_gate): a host stall (#1149), and what its refusals say of motion (#1132)."""

import threading
import time
from types import SimpleNamespace

import pytest

from host.base.stallwatch import StallWatch
from host.cal import zerogate
from host.calrun import tiltwatch
from tests.livestub import live_stub, session_stub


def _live(kind: str, *stalls: tuple[float, float, str]):
    session = session_stub()
    live = live_stub(session=session, spec=SimpleNamespace(kind=kind), vision=None)
    for ago, ms, who in stalls:
        session.runner.stalls.recent.append((time.perf_counter() - ago, ms, who))
    return live


def test_a_300_ms_stall_refuses_a_driving_verb_and_says_when_it_is_over():
    why = zerogate.drive_gate(_live("real", (10.0, 300.0, "real-link")))
    assert why is not None and "300 ms (real-link)" in why and "10 s ago" in why and "until 50 s from now" in why


@pytest.mark.parametrize("stall", [(10.0, 240.0, "real-link"), (61.0, 8850.0, "process")])
def test_a_short_or_old_stall_refuses_nothing(stall):
    assert zerogate.drive_gate(_live("real", stall)) is None


def test_an_emulated_machines_stall_is_the_test_computers_load():
    assert zerogate.drive_gate(_live("emu", (1.0, 900.0, "process"))) is None


def test_the_stall_watch_keeps_a_silent_link_reader_and_not_the_tick_thread():
    quiet = time.perf_counter()
    w = StallWatch(lambda **kw: None)
    w.beats = {"real-link": lambda: quiet, "host-tick": lambda: quiet}
    w.start()
    try:
        deadline = time.monotonic() + 10.0
        while (got := w.over(zerogate.HOST_QUIET_S, 60.0)) is None and time.monotonic() < deadline:
            threading.Event().wait(0.05)
    finally:
        w.stop()
    assert got is not None and got[2] == "real-link" and got[0] >= zerogate.HOST_QUIET_S * 1e3
    assert not any(who == "host-tick" for _, _, who in w.recent)


def test_what_a_refusal_and_the_tilt_watch_say_of_motion_is_so():
    """#1132: the zeros check moves nothing (host/calrun/zerocheck.py); measuring the level again does."""
    live = _live("emu")
    live.vision = SimpleNamespace(check_zeros=lambda: None)
    live.session.machine.zeros_unverified = "zeros unverified: a test"
    why = zerogate.drive_gate(live)
    assert why is not None and "nothing moves" in why and "moves each leg" not in why
    assert "# moves the platform" in tiltwatch.REMEASURE
