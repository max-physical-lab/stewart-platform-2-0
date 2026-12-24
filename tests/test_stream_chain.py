"""The stream's chain (host/safety/guard.py, host/safety/wallgate.py): every certified pose handed to the host in order, each walked
from the last; a stream anchored where the host comes to rest, restarted after a refused start; one wall for a Go, a stream and the
sliders' ranges."""

import numpy as np
import pytest

from host.safety.wallgate import WallGate
from host.safety.guard import Safety
from tests.rays import rays
from space.runtime import Space
from tests.built import home


def up() -> np.ndarray:
    return home() + [0, 0, 10, 0, 0, 0]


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
    assert len(got) == 1 and np.allclose(np.asarray(got[0][2], float), up())


def test_a_wall_built_for_another_plant_refuses_every_start():
    g = WallGate(background=False, signature="00000000")
    gen = g.start(home())
    (m,) = g.poll()
    assert m[:2] == ("error", "start") and "not the plant's" in str(m[2]) and m[3] == gen


def test_every_certified_pose_is_handed_on_in_order(safety):
    safety.start(home())
    a, b = home() + [3, 0, 0, 0, 0, 0], home() + [3, 2, 0, 0, 0, 0]
    safety.wall.stream(a)
    safety.wall.stream(b)  # both back before one poll: the host still gets a, then b
    assert np.allclose(safety.poll(), a) and np.allclose(safety.poll(), b) and safety.poll() is None


def test_a_refused_start_ends_the_stream_an_old_ones_refusal_does_not(safety):
    safety.start(home())
    safety.wall.replies.append(("error", "start", "an older stream's", safety.wall.gen - 1))
    safety.poll()
    assert safety.anchored
    safety.wall.replies.append(("error", "start", "this one's", safety.wall.gen))
    safety.poll()
    assert not safety.anchored and safety.replies[-1][2] == "this one's"
    with pytest.raises(ValueError, match="no start"):
        safety.stream(up())
    safety.leave()
    safety.start(home())  # restarted where the host rests: streams again
    assert np.allclose(safety.stream(up()), up())


def test_a_starts_crash_ends_its_own_stream_not_the_one_started_since(safety, monkeypatch):
    def crash(*_, **__):
        raise RuntimeError("engine")

    safety.start(home())
    assert safety.wall.work is not None
    with monkeypatch.context() as m:
        m.setattr(safety.wall.work.stream_space, "check", crash)
        safety.start(home())
    safety.start(home())  # a new stream before the crash is polled
    assert np.allclose(safety.stream(up()), up()) and safety.anchored
    assert safety.replies[-1][:3] == ("error", "start", "RuntimeError: engine")  # said all the same
    with monkeypatch.context() as m:
        m.setattr(safety.wall.work.stream_space, "check", crash)
        safety.start(home())
    assert safety.poll() is None and not safety.anchored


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
    raise AssertionError(
        "no pose between the walls on any of rays(24, 11): the walls agree everywhere, or the assets are off"
    )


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
