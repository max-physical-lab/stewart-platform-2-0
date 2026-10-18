"""The stream's chain (host/safety.py, host/wallgate.py, host/commands.py): every
certified pose handed to the host in order, each walked from the last; a
stream anchored where the host comes to rest, restarted after a refused start;
a move under the stream holding its targets until its end; a platform past
the fast wall refused Stream rather than taken home."""

import json

import numpy as np
import pytest

from balance.plant import ASSETS
from host.wallgate import WallGate
from host.live import Live
from host.safety import BetweenWalls, Safety

HOME = np.array(json.loads((ASSETS / "motion_space.json").read_text())["home"]["pose"], float)
UP = HOME + [0, 0, 10, 0, 0, 0]


def _run(s: Live, seconds: float) -> dict:
    s.runner.advance(s.plant.t + seconds)
    s._power()
    s._commands()
    return s._frame()


@pytest.fixture(scope="module")
def safety():
    s = Safety()
    yield s
    s.close()


def test_a_reply_of_an_earlier_stream_is_dropped():
    g = WallGate(background=False)  # inline: each reply waits in order for the next poll
    g.start(HOME)
    g.stream(HOME + [0, 0, 0, -40, 0, 0])
    g.start(HOME)  # a new stream before the old reply is polled
    g.stream(UP)
    got = [m for m in g.poll() if m[0] == "streamed"]
    assert len(got) == 1 and np.allclose(got[0][2], UP)


def test_a_wall_built_for_another_plant_refuses_every_start():
    g = WallGate(background=False, signature="00000000")
    gen = g.start(HOME)
    (m,) = g.poll()
    assert m[:2] == ("error", "start") and "not the plant's" in m[2] and m[3] == gen


def test_every_certified_pose_is_handed_on_in_order(safety):
    safety.start(HOME)
    a, b = HOME + [3, 0, 0, 0, 0, 0], HOME + [3, 2, 0, 0, 0, 0]
    safety.wall.stream(a)
    safety.wall.stream(b)  # both back before one poll: the host still gets a, then b
    assert np.allclose(safety.poll(), a) and np.allclose(safety.poll(), b) and safety.poll() is None


def test_a_refused_start_ends_the_stream_an_old_ones_refusal_does_not(safety):
    safety.start(HOME)
    safety.wall.inline.append(("error", "start", "an older stream's", safety.wall.gen - 1))
    safety.poll()
    assert safety.anchored
    safety.wall.inline.append(("error", "start", "this one's", safety.wall.gen))
    safety.poll()
    assert not safety.anchored and safety.replies[-1][2] == "this one's"
    with pytest.raises(ValueError, match="no start"):
        safety.stream(UP)
    safety.leave()
    safety.start(HOME)  # restarted where the host rests: streams again
    assert np.allclose(safety.stream(UP), UP)


STOP = np.array([1.037, 41.251, 67.155, -5.913, -3.453, -6.111])  # a ray's fast stop (space.wall rays(12, 11)[0])
RAY = HOME + 1.2 * (STOP - HOME)  # past it


def _between(safety):
    """A pose just past the fast wall the mesh test still passes (pointwise: its
    walk certifies balls, so it stops short of it too; the walls part by ≤ 0.02 mm)."""
    safety.space.reset()
    safety.space.check(HOME, meshes="fast")
    fast = np.asarray(safety.space.segment(RAY, meshes="fast").pose)
    d = (RAY - HOME) / np.linalg.norm(RAY - HOME)
    for step in (0.002, 0.005, 0.01, 0.02, 0.05):
        p = fast + step * d
        safety.mover.reset()
        safety.space.reset()
        if safety.mover.check(p) is None and safety.space.check(p, meshes="fast") is not None:
            return p
    pytest.skip("no pose between the walls on this ray")


def test_past_the_fast_wall_a_stream_does_not_start(safety):
    with pytest.raises(BetweenWalls, match="Move it inward"):
        safety.start(_between(safety))


def test_past_the_fast_wall_stream_is_refused_not_taken_home(rig_json, monkeypatch):
    s = Live(rig_json, lambda m: None, powered=True, seed=0)  # the session's half, the refusal stood in
    s._apply({"type": "mode", "mode": "balance"})
    _run(s, 1.5)  # home
    s._apply({"type": "mode", "mode": "move"})
    at = s.host.setpoint.copy()

    def refuse(pose):
        raise BetweenWalls("past the fast wall")
    monkeypatch.setattr(s.safety, "start", refuse)
    with pytest.raises(BetweenWalls):
        s._apply({"type": "mode", "mode": "stream"})
    assert s.mode == "move" and s.entering is None and not s.certifier.busy  # no way out home planned
    assert np.array_equal(_run(s, 0.5)["host"]["setpoint"], at)


def test_a_move_under_the_stream_holds_its_targets_until_it_ends(rig_json):
    s = Live(rig_json, lambda m: None, powered=True, seed=0)
    s._apply({"type": "mode", "mode": "balance"})
    _run(s, 1.5)
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": UP.tolist(), "speed": 0.3})
    _run(s, 0.05)
    s._apply({"type": "mode", "mode": "stream"})  # mid-move: it carries on, the stream starts at its end
    assert np.array_equal(s.entering, UP)
    there = UP + [4, -3, 0, 2, 0, 0]
    s._apply({"type": "stream", "pose": there.tolist()}, page=1)  # waits (no chord from mid-move)
    assert np.array_equal(s.held, there) and s.motion.plan is not None
    _run(s, 3.0)  # the move ends: the stream starts there, the held target is streamed
    assert s.entering is None and np.allclose(s.motion.target(), there)
    _run(s, 1.5)
    assert np.allclose(s.host.setpoint, there, atol=1e-6)
