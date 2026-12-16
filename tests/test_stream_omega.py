"""The stream filter's bandwidth as a client sets it (#390): host/rules/streamband.py's range is the filter's integration (checked here on
the kernel's own update, not restated), StreamFilter.at never steps past H_MAX/ωn, and a stream's `omega` reaches the running filter on the
platform (host/session/streamverb.py) and on the crank-level rig (host/cranklevel/rigverbs.py, rigengine.stream_target), is refused out of
range before anything changes, is recorded with each arrival and is in the frame's `stream`."""

from types import SimpleNamespace
from host.served.livestate import RecordingState
from typing import Any

import numpy as np
import pytest

from host.base.rate import HOST_HZ
from host.base.refused import Refused
from host.cranklevel import rigverbs
from host.cranklevel.rigengine import Engine
from host.rules import streamband
from host.rules.setpoint import OMEGA, StreamFilter
from host.rules.streamparts import CrankBudget
from host.session import streamverb
from host.session.streammode import Stream
from tests.livestub import live_stub, session_stub, stops_for


def _step_matrix(h: float) -> np.ndarray:
    """The kernel's free step (host/rules/setpoint_kernel.py step: v first, x from the new v) on a = −ω²x − 2ωv, at h = ω·dt (ω = 1)."""
    return np.array([[1 - h * h, h * (1 - 2 * h)], [-h, 1 - 2 * h]])


def test_the_range_is_where_the_kernels_step_settles_without_ringing():
    """Up to H_MAX the step's eigenvalues are real and in [0, 1) (no ringing); just past it one is negative (it flips sign every tick);
    past 2√2 − 2 it is below −1 (it diverges); the bound on ωn is H_MAX at the host's tick."""
    for h in np.linspace(0.01, streamband.H_MAX, 50):
        ev = np.linalg.eigvals(_step_matrix(h))
        assert np.all(np.abs(np.imag(ev)) < 1e-9) and np.all((np.real(ev) >= -1e-12) & (np.real(ev) < 1)), h
    assert np.real(np.linalg.eigvals(_step_matrix(streamband.H_MAX + 0.02))).min() < 0
    edge = 2 * np.sqrt(2) - 2
    assert (
        np.abs(np.linalg.eigvals(_step_matrix(edge - 1e-3))).max()
        < 1
        < np.abs(np.linalg.eigvals(_step_matrix(edge + 1e-3))).max()
    )
    assert streamband.OMEGA_MAX == streamband.H_MAX * HOST_HZ == 400.0
    assert OMEGA / HOST_HZ < streamband.H_MAX  # the default's tick is one step


@pytest.mark.parametrize("bad", [0, 0.5, 400.5, float("nan"), float("inf"), "fast", "80", True, None])
def test_check_refuses_what_is_outside_the_range(bad):
    with pytest.raises(ValueError, match="omega"):
        streamband.check(bad)
    assert streamband.check(80) == 80.0 and streamband.check(400) == 400.0


def _filter(omega: float, start=None) -> StreamFilter:
    return StreamFilter(
        CrankBudget(1e6, 1e9), np.zeros(6) if start is None else start, omega=omega
    )  # a budget that never binds: the spring alone


def test_a_late_tick_at_the_top_bandwidth_is_substepped_and_never_rings():
    """At ωn 400 one step over a 5 ms late tick would ring (ωn·dt 2) and diverge; in substeps of H_MAX/ωn it settles monotonically."""
    f = _filter(streamband.OMEGA_MAX)
    f.set(np.r_[1.0, np.zeros(5)])
    t, xs = 0.0, []
    for _ in range(400):
        t += 0.005
        xs.append(f.at(t)[0])
    xs = np.array(xs)
    assert np.all(np.diff(xs) >= -1e-12) and xs.max() <= 1.0 + 1e-9 and xs[-1] > 0.999


def test_a_higher_bandwidth_reaches_a_held_target_sooner():
    def t99(omega):
        f, t = _filter(omega), 0.0
        f.set(np.r_[1.0, np.zeros(5)])
        while f.at(t)[0] < 0.99:
            t += 1 / HOST_HZ
        return t

    assert t99(25) > t99(50) > t99(200)
    assert t99(50) == pytest.approx(6.6 / 50, rel=0.05)  # setpoint.py: ≈ 6.6/ωn s to 1 %


def _platform(mode, rec=None):
    session = session_stub(
        host=SimpleNamespace(mode=mode), clock=SimpleNamespace(now=lambda: 3.0), require_on=lambda *a, **k: None
    )
    walked = []
    wall = SimpleNamespace(mode=mode, stream=lambda t: walked.append(np.asarray(t).tolist()))
    live = live_stub(
        recs=RecordingState(session_rec=rec), crank=None, session=session, wall=wall, admitted_epoch=lambda: 0
    )
    live.stops = stops_for(live)
    return live, walked


def test_a_running_platform_stream_takes_omega_and_records_it_and_the_frame_says_it():
    from host.served.realrecord import ServedRecording

    mode = Stream(_filter(OMEGA), t0=0.0)
    rec = ServedRecording("w", "session", {})
    live, walked = _platform(mode, rec)
    streamverb.stream(live, 1, {"type": "stream", "target": [0.1, 0, 0, 0, 0, 0], "ask": 3, "omega": 120})
    assert mode.filter.omega == 120.0 and walked == [[0.1, 0, 0, 0, 0, 0]]
    assert rec.arrivals[-1]["omega"] == 120.0 and mode.state(0.0)["omega"] == 120.0
    streamverb.stream(
        live, 1, {"type": "stream", "target": [0.2, 0, 0, 0, 0, 0], "ask": 4}
    )  # left out: the filter keeps its own
    assert mode.filter.omega == 120.0 and rec.arrivals[-1]["omega"] is None


def test_an_omega_out_of_range_is_refused_before_anything_changes():
    from host.served.realrecord import ServedRecording

    mode = Stream(_filter(OMEGA), t0=0.0)
    rec = ServedRecording("w", "session", {})
    live, walked = _platform(mode, rec)
    with pytest.raises(ValueError, match="omega"):
        streamverb.stream(live, 1, {"type": "stream", "target": [0.1, 0, 0, 0, 0, 0], "omega": 1000})
    assert mode.filter.omega == OMEGA and walked == [] and rec.arrivals == []


def test_a_platform_stream_starts_on_the_omega_it_asked_for(monkeypatch):
    from host.rules import streambudget

    since = np.array([1.0, 0, 30, 0, 0, 0])
    monkeypatch.setattr(streambudget, "stream_filter", lambda rig, rate, start: _filter(OMEGA, start))
    seen = {}
    plant = SimpleNamespace(rig={})
    session = session_stub(
        host=SimpleNamespace(mode=object(), setpoint=since),
        require_on=lambda *a, **k: None,
        ready=lambda: (plant, None),
    )
    session.runner.rate, session.runner.next = (
        800.0,
        0.0,
    )  # (the stream's filter is sized on the runner's rate and starts at its next tick)
    wall = SimpleNamespace(mode=None, anchor=lambda mode, pose: None, stream=lambda t: None)
    live = live_stub(
        crank=None,
        session=session,
        wall=wall,
        admitted_epoch=lambda: 0,
        drive=lambda page, mode, *a, **k: seen.update(mode=mode),
    )
    streamverb.stream(live, 1, {"type": "stream", "target": [2.0, 0, 30, 0, 0, 0], "omega": 30})
    assert seen["mode"].filter.omega == 30.0


def _crank_engine() -> Any:  # (the Engine's fields stream_target reads, no more)
    return SimpleNamespace(
        ramp_deg=None,
        run_live=lambda: False,
        c_deg=np.zeros(6),
        zero_deg=np.zeros(6),
        stream_rad=None,
        installed=lambda epoch: None,
    )


def test_the_crank_rigs_stream_takes_omega_and_refuses_one_out_of_range():
    eng = _crank_engine()
    eng.stream_target = lambda th, epoch, omega=None: Engine.stream_target(eng, th, epoch, omega)
    rigverbs.stream(eng, {"target": 10.0, "omega": 200}, 0)
    assert eng.stream_rad.omega == 200.0
    rigverbs.stream(eng, {"target": 12.0}, 0)  # left out: kept
    assert eng.stream_rad.omega == 200.0
    with pytest.raises(Refused, match="omega"):
        rigverbs.stream(eng, {"target": 12.0, "omega": 0}, 0)
    assert eng.stream_rad.omega == 200.0


@pytest.mark.parametrize(("omega", "late"), [(50.0, 0.015), (50.0, 0.030), (224.0, 0.003), (400.0, 0.015)])
def test_a_stalled_tick_while_streaming_keeps_the_guard_within_its_cap(omega, late):
    """#393: the platform's filter on the built rig, a slider stepping 8 mm on x every 33 ms, one tick `late` s late mid-stream: the
    commanded crank read the runtime guard's way (AccelGuard) stays within the cap (held to 10 ms, a 15 ms stall read 5,064-5,826 deg/s²
    at ωn 50; shortened to H_MAX/ωn, a 3 ms one read 22,873 at 224)."""
    import json

    from host.rules.streambudget import stream_filter
    from host.safety.accel import A_PLAN, AccelGuard
    from kin.crank import CrankIK
    from space.scene import ASSETS

    rig = json.loads((ASSETS / "rig.json").read_text())
    home = np.asarray(json.loads((ASSETS / "motion_space.json").read_text())["home"]["pose"], float)
    ik, f, g = CrankIK(rig), stream_filter(rig, HOST_HZ, home), AccelGuard()
    f.omega = omega
    t, nxt, prev, target, worst = 0.0, 0.0, None, home.copy(), 0.0
    for i in range(int(0.6 * HOST_HZ)):
        t += 1 / HOST_HZ + (late if i == 200 else 0.0)
        if t >= nxt and i < 300:
            target, nxt = target + [8.0, 0, 0, 0, 0, 0], t + 1 / 30
            f.set(target)
        prev, _ = ik.reach(f.at(t), prev)
        g.push(t, prev)  # raises past the cap
        worst = max(worst, 0.0 if g.a is None else float(g.a.max()))
    assert worst <= A_PLAN * (1 + 1e-6)
