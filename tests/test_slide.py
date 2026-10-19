"""The stream's slide along the wall (space/project.py slide; host/wallgate.py Work.stream):
past the wall the rest goes one axis at a time, each corner walked from the last, never away
from the target, and on the real wall each corner is certified."""

import json

import numpy as np

from balance.plant import ASSETS
from host.wallgate import WallGate
from space.project import slide

HOME = np.array(json.loads((ASSETS / "motion_space.json").read_text())["home"]["pose"], float)


def _box(lo, hi):
    """A segment on a box wall (the platform's pose carried between calls, as the real one's)."""
    at = {"x": np.zeros(6)}

    def segment(aim):
        a, b = at["x"], np.asarray(aim, float)
        u = 1.0
        for k in range(6):
            d = b[k] - a[k]
            if d > 0 and b[k] > hi[k]:
                u = min(u, (hi[k] - a[k]) / d)
            if d < 0 and b[k] < lo[k]:
                u = min(u, (lo[k] - a[k]) / d)
        at["x"] = a + u * (b - a)
        return at["x"].copy(), None if u >= 1 else f"axis wall at u {u:.3f}"
    return segment


def test_past_a_wall_the_rest_slides_along_it_and_stops_at_the_corner():
    lo, hi = np.full(6, -50.0), np.array([10.0, 50, 50, 50, 50, 50])
    corners = slide(_box(lo, hi), [20, 15, 0, 0, 0, 0], rho=150)
    assert np.allclose(corners[0][0], [10, 7.5, 0, 0, 0, 0])  # the line stops at x = 10
    assert np.allclose(corners[-1][0], [10, 15, 0, 0, 0, 0])  # then y alone, to its target
    assert all(c[1] and "axis wall" in c[1] for c in corners)  # x never got there: why on every corner


def test_reachable_is_one_corner_and_no_axis_moves_away():
    assert [(c[0].tolist(), c[1]) for c in slide(_box(np.full(6, -50.0), np.full(6, 50.0)), [5, 0, 0, 0, 0, 3], 150)] \
        == [([5, 0, 0, 0, 0, 3], None)]
    corners = slide(_box(np.full(6, -50.0), np.array([10.0, 50, 50, 50, 50, 50])), [20, -15, 0, 0, 0, 2], 150)
    path = np.array([c[0] for c in corners])
    assert (np.diff(path[:, 1]) <= 1e-9).all() and (np.diff(path[:, 5]) >= -1e-9).all()


def test_on_the_wall_a_dragged_plate_slides_and_every_corner_is_certified():
    g = WallGate(background=False)
    g.start(HOME)
    target = HOME + [0, 0, 0, -40, 0, 30]  # roll past its wall (−17.9 from home), yaw within reach
    g.stream(target)
    got = [m for m in g.poll() if m[0] == "streamed"]
    assert len(got) >= 2 and got[-1][3]  # the line stopped; it slid on, short of the target still
    poses = np.array([m[2] for m in got])
    assert poses[-1][5] > poses[0][5] + 1  # yaw went on past where the line stopped
    sp = g.work.stream_space
    for p in poses:
        sp.reset()
        assert sp.check(p, meshes="fast") is None
