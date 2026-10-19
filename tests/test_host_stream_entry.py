"""Stream from outside the motion space (host/live.py): a machine enabled where it fell rests on
its parts; Stream takes the certified way out only into the space first (host/safety.py enter:
to its first point in, no route), the slider targets streamed meanwhile wait, and the latest is
streamed once in."""

import numpy as np

from host.live import Live

YAW = [0, 0, 0, 0, 0, 38.75]  # released there, it collapses onto its parts (tests/test_host_release.py)


def _run(s: Live, seconds: float) -> dict:
    s.runner.advance(s.plant.t + seconds)
    s._power()
    return s._frame()


def test_stream_from_a_collapse_goes_into_the_space_then_streams_the_latest_target(rig_json):
    s = Live(rig_json, lambda m: None, powered=True, seed=0)
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": YAW, "speed": 0.5})
    _run(s, s.motion.plan.T + 0.5)  # the move, then at rest
    s._apply({"type": "power", "action": "release"})
    _run(s, 2.5)
    s._apply({"type": "power", "action": "enable"})
    _run(s, 0.3)
    s._apply({"type": "mode", "mode": "stream"})  # refused before: "Move it back in first"
    assert s.mode == "stream" and not s.safety.outside(s.entering)  # in, the fast wall's too: a stream starts there
    assert np.abs(s.entering - s.plant.home).max() > 1  # not home: in is all a stream needs
    first, latest = s.plant.home + [0, 0, 8, 0, 0, 0], s.plant.home + [5, 0, 4, 0, 2, 0]
    for p in (first, latest):  # a drag on the way in: only the latest counts
        s._apply({"type": "stream", "pose": p.tolist()}, page="a")
    assert s.target_by == "a" and np.allclose(s.held, latest)
    entry = s.entering.copy()
    f = _run(s, 3.0)  # in (the session thread checks after every ~4 ms chunk; this, after 3 s)
    assert s.entering is None and s.held is None and s.safety.anchored
    assert np.abs(np.array(f["sim"]["world"]) - entry).max() < 0.1 or s.motion.filter.moving()
    f = _run(s, 4.0)
    assert np.abs(np.array(f["sim"]["world"]) - latest).max() < 0.1  # in, and streamed there
    assert f["host"]["limit"] is None


def test_stream_during_a_way_out_waits_for_its_end(rig_json):
    """Stream while a way out still moves: the move carries on (certified to home), the stream
    starts at its end and the targets wait until then (host/commands.py; no chord from mid-way)."""
    s = Live(rig_json, lambda m: None, powered=True, seed=0)
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": YAW, "speed": 0.5})
    _run(s, s.motion.plan.T + 0.5)  # the move, then at rest
    s._apply({"type": "power", "action": "release"})
    _run(s, 2.5)
    s._apply({"type": "power", "action": "enable"})
    _run(s, 0.3)
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": s.plant.home.tolist(), "speed": 0.2})  # the way out, slowly
    s._apply({"type": "mode", "mode": "stream"})  # at once: the setpoint still rests on its parts
    assert s.mode == "stream" and np.allclose(s.entering, s.plant.home) and s.motion.plan is not None
    there = s.plant.home + [3, 0, 2, 0, 0, 0]
    s._apply({"type": "stream", "pose": there.tolist()}, page="a")
    assert np.allclose(s.held, there)
    for _ in range(20):  # the slow way out home, then the hand-over (_power)
        if s.entering is None:
            break
        _run(s, 1.0)
    assert s.entering is None
    f = _run(s, 1.5)
    assert np.abs(np.array(f["sim"]["world"]) - there).max() < 0.1


def test_stream_after_a_stop_mid_move_is_not_refused_as_still_moving(rig_json):
    # stopped mid-move: the move's plan stays in Motion (it only advances as the host's mode)
    s = Live(rig_json, lambda m: None, powered=True, seed=0)
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": YAW, "speed": 0.2})
    _run(s, 0.3)
    s._apply({"type": "power", "action": "stop"})
    _run(s, 0.5)
    assert s.motion.plan is not None and s.mode == "idle"
    s._apply({"type": "power", "action": "release"})
    _run(s, 2.5)
    s._apply({"type": "power", "action": "enable"})
    _run(s, 0.3)
    s._apply({"type": "mode", "mode": "stream"})
    assert s.mode == "stream" and s.entering is not None


def test_the_chunk_is_half_a_frame_of_advancing_at_most_max_chunk():
    from host.clock import FRAME, MAX_CHUNK, chunk
    assert chunk(None) == MAX_CHUNK  # not measured yet
    assert chunk(0.01) == MAX_CHUNK  # 100× real time: the cap
    assert chunk(4.0) == FRAME / 8  # 1/4 real time: 2.1 ms simulated, 8.3 ms of wall


def test_a_sag_past_a_streams_limit_enters_where_it_is_not_home(rig_json, monkeypatch):
    """Stop at a stream's limit, then Enable: the measured pose may sag ~0.01–0.02 mm past the fast
    wall. Stream then takes one sample of way in, not the whole way home through the route."""
    import host.safety as safety
    from host.host import Hold
    s = Live(rig_json, lambda m: None, powered=True, seed=0)
    home, m = s.plant.home, s.safety.mover
    m.reset()
    m.check(home)
    wall = m.segment(home - [0, 0, 200, 0, 0, 0], meshes="fast").pose  # where a stream down stops
    sag = wall - [0, 0, 0.015, 0, 0, 0]
    assert s.safety.outside(sag) and not s.safety.outside(wall)
    s.host.setpoint, s.host.mode = sag.copy(), Hold(sag.copy())  # Enable held it where it measured
    monkeypatch.setattr(safety, "route", lambda *a, **k: (_ for _ in ()).throw(AssertionError("routed")))
    s._apply({"type": "mode", "mode": "stream"})
    assert s.mode == "stream" and np.abs(s.entering - sag).max() <= 0.16  # one way-out sample (WAY_STEP)
    up = wall + [0, 0, 3, 0, 0, 0]
    s._apply({"type": "stream", "pose": up.tolist()}, page="a")
    _run(s, 1.0)
    assert s.entering is None and np.allclose(s.motion.target(), up)
