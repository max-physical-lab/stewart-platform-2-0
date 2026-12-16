"""host/session/streammode.py and the platform branch of host/session/streamverb.py: the real platform's stream follows its target through the simulation's
own stream filter (host/rules/streambudget.py stream_filter: StreamBudget at the setpoint's pose), and refuses, before anything changes, a machine not
on or a pose where the machine rests that the budget does not hold. The unit tests stub the filter's budget (CrankBudget, or a stub that holds
nothing); the last test builds the real one on the built assets (the 6-D table it replaces held no cell at all)."""

import json
from types import SimpleNamespace
from host.served.livestate import RecordingState

import numpy as np
import pytest

from host.rules import streambudget
from host.session import streamverb
from host.session.streammode import Stream
from host.rules.setpoint import StreamFilter
from host.rules.streamparts import CrankBudget, GravityLimit
from tests.livestub import live_stub, session_stub, stops_for


def crank_filter(start=None):
    return StreamFilter(CrankBudget(30.0, 5000.0), np.zeros(6) if start is None else start)


def session_at(pose, mode=None, require_on=lambda *a, **k: None):
    plant = SimpleNamespace(rig={})
    return session_stub(
        host=SimpleNamespace(mode=mode or object(), setpoint=np.asarray(pose, float)),
        require_on=require_on,
        ready=lambda: (plant, None),
    )


def test_the_stream_follows_its_target_within_the_budget_and_never_overshoots():
    mode = Stream(crank_filter(), t0=0.0)
    target = np.array([0.05, 0, 0, 0, 0, 0.0])
    mode.set(target)
    t, prev, seen = 0.0, 0.0, []
    for _ in range(3000):
        t += 0.001
        x = mode.pose(t, None)[0]
        assert x <= target[0] + 1e-9 and x >= prev - 1e-9  # monotone, never past the target
        prev = x
        seen.append(x)
    assert abs(seen[-1] - target[0]) < 1e-3


@pytest.mark.parametrize(("answer", "why"), [(None, "edge of reach"), (GravityLimit([0] * 6, [2]), "gravity alone")])
def test_a_rest_pose_the_budget_does_not_hold_is_refused_before_the_machine_is_touched(monkeypatch, answer, why):
    class Holds:
        W, C, a_crank = 30.0, 5000.0, float("inf")

        def at(self, pose):
            if isinstance(answer, Exception):
                raise answer
            return answer

    monkeypatch.setattr(streambudget, "stream_filter", lambda rig, rate, start: StreamFilter(Holds(), start))
    wall = SimpleNamespace(mode=None, anchor=lambda *a: pytest.fail("nothing must be anchored"))
    live = live_stub(
        crank=None,
        session=session_at(np.zeros(6)),
        wall=wall,
        admitted_epoch=lambda: 0,
        drive=lambda *a, **k: pytest.fail("nothing must be installed"),
    )
    with pytest.raises(ValueError, match=why):
        streamverb.stream(live, 1, {"type": "stream", "target": [0.0] * 6})


def test_the_machine_must_be_on_before_a_stream_is_installed():
    def not_on(*a, **k):
        raise ValueError("not on: enable it first")

    live = live_stub(
        crank=None,
        session=session_at(np.zeros(6), require_on=not_on),
        wall=SimpleNamespace(mode=None),
        admitted_epoch=lambda: 0,
        drive=lambda *a, **k: pytest.fail("nothing must be installed"),
    )
    with pytest.raises(ValueError, match="enable it first"):
        streamverb.stream(live, 1, {"type": "stream", "target": [0.0] * 6})


def test_a_stream_starts_where_the_host_rests_on_the_filter_it_was_given(monkeypatch):
    since = np.array([1.0, 0, 30, 0, 0, 0])
    monkeypatch.setattr(streambudget, "stream_filter", lambda rig, rate, start: crank_filter(start))
    seen = {}
    wall = SimpleNamespace(
        mode=None,
        anchor=lambda mode, pose: seen.update(anchor=np.asarray(pose).tolist()),
        stream=lambda t: seen.update(walked=np.asarray(t).tolist()),
    )
    live = live_stub(
        crank=None,
        session=session_at(since),
        wall=wall,
        admitted_epoch=lambda: 0,
        drive=lambda page, mode, *a, **k: seen.update(mode=mode),
    )
    streamverb.stream(live, 1, {"type": "stream", "target": [2.0, 0, 30, 0, 0, 0]})
    assert seen["anchor"] == since.tolist() and seen["walked"] == [2.0, 0, 30, 0, 0, 0]
    assert isinstance(seen["mode"], Stream) and np.allclose(seen["mode"].filter.x, since)


def test_a_running_stream_sends_a_retarget_to_the_wall_not_to_the_host():
    """The host follows only what the wall certified (host/served/realwall.py): a new target is walked, never set on the mode directly."""
    mode = Stream(crank_filter(), t0=0.0)
    session = session_stub(host=SimpleNamespace(mode=mode), require_on=lambda *a, **k: None)
    walked = []
    wall = SimpleNamespace(mode=mode, stream=lambda t: walked.append(np.asarray(t).tolist()))
    live = live_stub(
        crank=None,
        session=session,
        wall=wall,
        admitted_epoch=lambda: 0,
        drive=lambda *a, **k: pytest.fail("a running stream is re-targeted, not reinstalled"),
    )
    live.stops = stops_for(live)
    streamverb.stream(live, 1, {"type": "stream", "target": [0.1, 0, 0, 0, 0, 0]})
    assert walked == [[0.1, 0, 0, 0, 0, 0]] and np.allclose(
        mode.filter.target, 0
    )  # (the mode moves when the wall answers)


def test_a_session_recording_keeps_each_stream_target_as_it_arrived():
    """#390: under `rec start` each target is kept with the link time it arrived and the page's command count (`ask`: its gaps are the
    targets the inbox coalesced away), before it is walked; with no recording nothing is kept."""
    from host.served.realrecord import ServedRecording

    mode = Stream(crank_filter(), t0=0.0)
    session = session_stub(
        host=SimpleNamespace(mode=mode), clock=SimpleNamespace(now=lambda: 12.5), require_on=lambda *a, **k: None
    )
    wall = SimpleNamespace(mode=mode, stream=lambda t: None)
    rec = ServedRecording("r390", "session", {})
    live = live_stub(
        recs=RecordingState(session_rec=rec), crank=None, session=session, wall=wall, admitted_epoch=lambda: 0
    )
    live.stops = stops_for(live)
    streamverb.stream(live, 1, {"type": "stream", "target": [0.1, 0, 0, 0, 0, 0], "ask": 7})
    live.recs.session_rec = None
    streamverb.stream(live, 1, {"type": "stream", "target": [0.2, 0, 0, 0, 0, 0], "ask": 8})
    assert (
        rec.arrivals == [{"t": 12.5, "kind": "stream_in", "ask": 7, "target": [0.1, 0, 0, 0, 0, 0], "omega": None}]
        and rec.events == []
    )


def test_the_platforms_filter_holds_at_home_and_takes_a_stream_there():
    """Regression: on the built assets the real machine's filter has a budget where Stream starts (home) and shapes a 10 mm step."""
    from host.base.rate import HOST_HZ
    from space.scene import ASSETS

    rig = json.loads((ASSETS / "rig.json").read_text())
    home = np.asarray(json.loads((ASSETS / "motion_space.json").read_text())["home"]["pose"], float)
    mode = Stream(streambudget.stream_filter(rig, HOST_HZ, home), t0=0.0)
    assert mode.filter.budget.at(home) is not None
    mode.set(home + [10.0, 0, 0, 0, 0, 0])
    t, x = 0.0, home
    for _ in range(int(HOST_HZ)):  # 1 s
        t += 1 / HOST_HZ
        x = mode.pose(t, None)
    assert abs(x[0] - home[0] - 10.0) < 0.1 and np.allclose(x[1:], home[1:], atol=1e-6)


@pytest.mark.parametrize(
    ("start", "target", "flip"),
    [
        (
            [-1.21, 0.85, 1.76, 2.06, -9.82, 1.15],
            [0, 0, 5, 0, 0, 0],
            None,
        ),  # where the emu machine rested, to home z + 5
        ([0, 0, 0, 0, 0, 0], [20, 0, 0, 0, 0, 10], None),
        ([0, 0, 0, 0, 0, 0], [-20, 15, -10, 8, -8, 15], [20, -15, 10, -8, 8, -15]),  # flipped mid-way: the brake
    ],
)
def test_the_platforms_stream_holds_the_crank_cap_through_the_runtime_guard(start, target, flip):
    """From where the emu rested (pitch −9.8°) to home z + 5 the filter commanded 12,744 deg/s² (leg 3) and the acceleration guard stopped the
    host: the drives' room was the filter's only bound. Its crank acceleration is held to the transmission's cap (Budget.a_crank), as checked
    by the runtime guard itself (host/safety/accel.py AccelGuard) on every tick's IK; the offsets are from home (start/target: mm, deg)."""
    from kin.crank import CrankIK
    from host.safety.accel import AccelGuard
    from host.base.rate import HOST_HZ
    from space.scene import ASSETS

    rig = json.loads((ASSETS / "rig.json").read_text())
    home = np.asarray(json.loads((ASSETS / "motion_space.json").read_text())["home"]["pose"], float)
    mode = Stream(streambudget.stream_filter(rig, HOST_HZ, home + start), t0=0.0)
    mode.set(home + target)
    ik, guard, prev = CrankIK(rig), AccelGuard(), None
    for k in range(2 * int(HOST_HZ)):
        t = (k + 1) / HOST_HZ
        if flip is not None and k == int(0.3 * HOST_HZ):
            mode.set(home + flip)
        q, ok = ik.reach(mode.pose(t, None), prev=prev)
        assert ok.all()
        guard.push(t, q)  # RuntimeError past the cap
        prev = q
