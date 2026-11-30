"""The stream's chain (host/safety/guard.py, host/safety/wallgate.py, host/commands.py): every
certified pose handed to the host in order, each walked from the last; a
stream anchored where the host comes to rest, restarted after a refused start;
a move under the stream holding its targets until its end; one wall for a
Go, a stream and the sliders' ranges."""

import numpy as np
import pytest

from host.safety.wallgate import WallGate
from host.live import Live
from host.safety.guard import Safety
from tests.rays import rays
from space.runtime import Space
from tests.built import home


def up() -> np.ndarray:
    return home() + [0, 0, 10, 0, 0, 0]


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
    g.start(home())
    g.stream(home() + [0, 0, 0, -40, 0, 0])
    g.start(home())  # a new stream before the old reply is polled
    g.stream(up())
    got = [m for m in g.poll() if m[0] == "streamed"]
    assert len(got) == 1 and np.allclose(got[0][2], up())


def test_a_wall_built_for_another_plant_refuses_every_start():
    g = WallGate(background=False, signature="00000000")
    gen = g.start(home())
    (m,) = g.poll()
    assert m[:2] == ("error", "start") and "not the plant's" in m[2] and m[3] == gen


def test_every_certified_pose_is_handed_on_in_order(safety):
    safety.start(home())
    a, b = home() + [3, 0, 0, 0, 0, 0], home() + [3, 2, 0, 0, 0, 0]
    safety.wall.stream(a)
    safety.wall.stream(b)  # both back before one poll: the host still gets a, then b
    assert np.allclose(safety.poll(), a) and np.allclose(safety.poll(), b) and safety.poll() is None


def test_a_refused_start_ends_the_stream_an_old_ones_refusal_does_not(safety):
    safety.start(home())
    safety.wall.inline.append(("error", "start", "an older stream's", safety.wall.gen - 1))
    safety.poll()
    assert safety.anchored
    safety.wall.inline.append(("error", "start", "this one's", safety.wall.gen))
    safety.poll()
    assert not safety.anchored and safety.replies[-1][2] == "this one's"
    with pytest.raises(ValueError, match="no start"):
        safety.stream(up())
    safety.leave()
    safety.start(home())  # restarted where the host rests: streams again
    assert np.allclose(safety.stream(up()), up())


def _between(safety):
    """A pose just past the fast wall the mesh test still passes (pointwise: its
    walk certifies balls, so it stops short of it too; the walls part by ≤ 0.02 mm).
    Found on the first of tests/rays.py's rays whose fast stop has one (the assets decide which)."""
    s = Space(safety.srv)  # the fast wall's platform of its own (Safety's stream platform is the wall's)
    for ray in rays(24, 11):
        target = home() + 200 * ray
        s.reset()
        s.check(home(), meshes="fast")
        fast = np.asarray(s.segment(target, meshes="fast").pose)
        d = (target - home()) / np.linalg.norm(target - home())
        for step in (0.002, 0.005, 0.01, 0.02, 0.05, 0.1):
            p = fast + step * d
            safety.mover.reset()
            s.reset()
            if safety.mover.check(p) is None and s.check(p, meshes="fast") is not None:
                return p
    raise AssertionError("no pose between the walls on any of rays(24, 11): the walls agree everywhere, or the assets are off")


def _ranges(safety, pose) -> dict:
    safety.wall.ranges("t", pose, None)
    for _ in range(100):
        safety.poll()
        got = [m for m in safety.replies if m[0] == "ranges"]
        if got:
            return got[-1][2]
    raise AssertionError("no ranges reply")


def test_one_wall_past_the_fast_wall_go_stream_and_ranges_all_refuse(safety):
    """One rule decides every commanded pose: just past the fast wall (the mesh test still passes)
    a Go is refused, a stream does not start (a rest there takes the way out) and the sliders'
    ranges refuse it, so a pose the host drives to is never reported past the wall after."""
    p = _between(safety)
    with pytest.raises(ValueError, match="leaves the motion space"):
        safety.move(home(), p)
    with pytest.raises(ValueError, match="outside the motion space"):
        safety.start(p)
    assert safety.outside(p) and "refused" in _ranges(safety, p)
    there = (home() + p) / 2  # and inside: the Go's end is where the stream starts and the bands hold
    assert len(safety.move(home(), there)) == 2
    safety.start(there)
    r = _ranges(safety, there)
    assert "refused" not in r and np.allclose(r["pose"], there)


def test_a_move_under_the_stream_holds_its_targets_until_it_ends(rig_json):
    s = Live(rig_json, lambda m: None, powered=True, seed=0)
    s._apply({"type": "mode", "mode": "balance"})
    _run(s, 1.5)
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": up().tolist(), "speed": 0.3})
    _run(s, 0.05)
    s._apply({"type": "mode", "mode": "stream"})  # mid-move: it carries on, the stream starts at its end
    assert s.entering is not None and np.array_equal(s.entering, up())
    there = up() + [4, -3, 0, 2, 0, 0]
    s._apply({"type": "stream", "target": there.tolist()}, page=1)  # waits (no chord from mid-move)
    assert s.held is not None and np.array_equal(s.held, there) and s.motion.plan is not None
    _run(s, 3.0)  # the move ends: the stream starts there, the held target is streamed
    assert s.entering is None and np.allclose(s.motion.target(), there)
    _run(s, 1.5)
    assert np.allclose(s.host.setpoint, there, atol=1e-6)
