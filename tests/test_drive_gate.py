"""The one gate of the driving verbs (host/cal/zerogate.py drive_gate): a host stall (#1149), and what its refusals say of motion (#1132)."""

import threading
import time
from copy import replace
from types import SimpleNamespace

import pytest

from host.base.stallwatch import StallWatch
from host.cal import zerogate
from host.calrun import consistency, tiltwatch
from host.rtclient.protocol import TELEMETRY_BYTES, decode_telemetry
from host.served import rtrun
from host.session.host import Hold
from tests.livestub import live_stub, session_stub
from tests.manualclock import ManualClock


def _live(kind: str):
    session = session_stub(host=SimpleNamespace(mode=Hold(label="idle")))
    return live_stub(session=session, spec=SimpleNamespace(kind=kind), vision=None)


def _stall_feed(monkeypatch, kind: str):
    live = _live(kind)
    clock = ManualClock()
    monkeypatch.setattr(rtrun, "time", SimpleNamespace(monotonic=clock.now))
    snap = decode_telemetry(bytes(TELEMETRY_BYTES))

    def report(ms: float) -> None:
        live.session.runner.on_telemetry(replace(snap, jitter_max_ms=ms))

    return live, clock, report


def _stall_live(monkeypatch, kind: str, ago: float, ms: float):
    live, clock, report = _stall_feed(monkeypatch, kind)
    report(ms)
    clock.t += ago
    return live


def test_a_300_ms_stall_refuses_a_driving_verb_and_says_when_it_is_over(monkeypatch):
    why = zerogate.drive_gate(_stall_live(monkeypatch, "real", 10.0, 300.0))
    assert why is not None and "300 ms (sp2-daemon)" in why and "10 s ago" in why and "until 50 s from now" in why


@pytest.mark.parametrize("ago, ms", [(10.0, 240.0), (61.0, 8850.0)])
def test_a_short_or_old_stall_refuses_nothing(monkeypatch, ago, ms):
    assert zerogate.drive_gate(_stall_live(monkeypatch, "real", ago, ms)) is None


def test_a_later_short_stall_does_not_shorten_or_renew_the_hold(monkeypatch):
    live, clock, report = _stall_feed(monkeypatch, "real")
    report(300.0)
    first = zerogate.hold_off(live)
    assert first is not None and first["s"] == 60.0

    clock.t += 1.0
    report(50.0)
    assert live.session.runner.period.summary()["max_ms"] == 50.0
    hold = zerogate.hold_off(live)
    assert hold is not None and hold["s"] == 59.0, (first, hold)
    why = zerogate.drive_gate(live)
    assert why is not None and "300 ms (sp2-daemon)" in why and "until 59 s from now" in why
    assert zerogate.drive_gate(live, installing=True) is not None

    clock.t += 59.0
    assert zerogate.hold_off(live) is None and zerogate.drive_gate(live) is None


def test_a_smaller_stall_at_the_limit_renews_the_hold(monkeypatch):
    live, clock, report = _stall_feed(monkeypatch, "real")
    report(249.999)
    assert zerogate.hold_off(live) is None and zerogate.drive_gate(live) is None

    report(300.0)
    clock.t += 10.0
    report(250.0)
    hold = zerogate.hold_off(live)
    assert hold is not None and hold["s"] == 60.0 and "250 ms (sp2-daemon)" in hold["why"]

    clock.t += 59.5
    hold = zerogate.hold_off(live)
    assert hold is not None and hold["s"] == 0.5 and zerogate.drive_gate(live) is not None

    clock.t += 0.5
    assert zerogate.hold_off(live) is None and zerogate.drive_gate(live) is None


def test_an_emulated_machines_stall_is_the_test_computers_load(monkeypatch):
    assert zerogate.drive_gate(_stall_live(monkeypatch, "emu", 1.0, 900.0)) is None


def test_the_stall_watch_keeps_a_silent_link_reader_and_not_the_tick_thread():
    quiet = time.perf_counter()
    w = StallWatch(
        lambda **kw: None, stall_s=60.0
    )  # (a loaded test computer's own late passes would restart the grace: #1200)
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


def _resting(looks: tuple = (), mode=None):
    """A live whose host holds, with a consistency clock a test moves: (live, now, the asks for a look)."""
    now, asked = [1000.0], []
    seen = consistency.Consistency(clock=lambda: now[0])
    for watch, agreed in looks:
        seen.look(watch, agreed)
    session = session_stub(host=SimpleNamespace(mode=Hold(label="idle") if mode is None else mode))
    live = live_stub(session=session, consistency=seen, tilt=SimpleNamespace(on=True, look_now=lambda: asked.append(1)))
    return live, now, asked


def test_a_motion_from_rest_needs_a_fresh_verdict_and_asks_for_the_look(monkeypatch):
    monkeypatch.setattr(consistency, "blind", lambda live: None)
    live, now, asked = _resting(looks=(("imu", True),))
    assert live.consistency.refusal(live) is None and not asked
    now[0] += consistency.FRESH_S + 1.0
    why = live.consistency.refusal(live)
    assert why is not None and "31 s old" in why and "again in a moment" in why and asked == [1]


def test_nothing_is_refused_where_no_watch_can_look_or_while_something_drives(monkeypatch):
    live, _now, asked = _resting()
    monkeypatch.setattr(consistency, "blind", lambda live: "the IMU is not calibrated")
    assert live.consistency.refusal(live) is None and not asked
    monkeypatch.setattr(consistency, "blind", lambda live: None)
    driving, _now, asked = _resting(mode=SimpleNamespace())
    assert driving.consistency.refusal(driving) is None and not asked


def test_a_camera_that_has_been_judging_is_not_blind_and_an_off_tilt_watch_is():
    live, now, _asked = _resting(looks=(("camera", False),))
    live.tilt = None
    assert consistency.blind(live) is None  # (it looked: it can look)
    now[0] += consistency.FRESH_S + 1.0
    assert consistency.blind(live) == "the IMU tilt watch is off"


def test_the_crank_rig_has_no_plate_to_check(monkeypatch):
    """The watches judge the platform's pose: a crank run is not held for a verdict no watch can give (#1120)."""
    monkeypatch.setattr(consistency, "blind", lambda live: None)
    live, _, asked = _resting()
    live.crank = SimpleNamespace()
    assert live.consistency.refusal(live) is None and not asked


def test_a_verdict_that_went_stale_while_the_start_was_certified_refuses_the_install(monkeypatch):
    """#1185: admission to install can take CERTIFY_S (120 s) against FRESH_S (~30 s): a camera or IMU that went quiet meanwhile is not driven on."""
    monkeypatch.setattr(consistency, "blind", lambda live: None)
    live, now, asked = _resting(looks=(("imu", True),))
    live.spec, live.vision = SimpleNamespace(kind="emu"), None
    assert zerogate.drive_gate(live) is None
    now[0] += consistency.FRESH_S + 1
    why = zerogate.drive_gate(live, installing=True)
    assert why is not None and "not freshly checked" in why and not asked, (
        "refused from memory: nothing is asked for under the lock"
    )


def test_an_install_keeps_the_admissions_excuse_where_no_watch_can_look(monkeypatch):
    """#1185: where admission passed because no watch can look (a re-measure of the IMU itself drives), the install passes too, and reads nothing."""
    monkeypatch.setattr(consistency, "blind", lambda live: "the IMU is not calibrated")
    live, _, _ = _resting()
    live.spec, live.vision = SimpleNamespace(kind="emu"), None
    assert zerogate.drive_gate(live) is None
    monkeypatch.setattr(consistency, "blind", lambda live: pytest.fail("read under the runner's lock"))
    assert zerogate.drive_gate(live, installing=True) is None


def test_the_stall_window_is_served_as_how_long_it_still_runs_and_why(monkeypatch):
    """jobdesk#104: /api/deploy says it (`hold_off`), so the bench's queue does not start a holder only to have its first motion refused."""
    wall = time.time()
    monkeypatch.setattr(
        zerogate, "time", SimpleNamespace(time=lambda: wall, localtime=time.localtime, strftime=time.strftime)
    )
    live = _stall_live(monkeypatch, "real", 12.0, 469.0)
    off = zerogate.hold_off(live)
    assert off is not None and off["s"] == pytest.approx(48.0, abs=0.5) and off["why"] == zerogate.stalled(live)
    assert "469 ms (sp2-daemon)" in off["why"]
    assert zerogate.hold_off(_stall_live(monkeypatch, "real", 61.0, 8850.0)) is None  # (the window is over)
    assert zerogate.hold_off(_stall_live(monkeypatch, "real", 5.0, 240.0)) is None  # (under the board's silence limit)
    assert zerogate.hold_off(_stall_live(monkeypatch, "emu", 1.0, 900.0)) is None
