"""The one IK left in the browser — the control page's Target ghost while
the sliders are dragged (web/control/ghost.js: asked of the host over WiFi
it lagged p90 71–139 ms, docs/architecture.md) — pinned to the host's:
web/kin's closed-form IK (run by node) answers what space/platform.py does
on random poses, each from pose 0, to 1e-9 rad."""

import numpy as np

from space.platform import Platform

N = 200
SPAN = np.array([70, 70, 60, 25, 25, 50])  # mm, deg: about pose 0, past the reach in places


def test_the_ghosts_ik_is_the_hosts(rig_json, web_ik):
    rng = np.random.default_rng(7)
    poses = rng.uniform(-1, 1, (N, 6)) * SPAN
    poses[:, 2] += 15  # the reach is centered above pose 0
    js = web_ik(poses.tolist())
    P = Platform(rig_json)
    assert np.abs(np.array(js["homeQ"]) - P.home_q).max() < 1e-9
    closed = 0
    for pose, want in zip(poses, js["solved"], strict=True):
        P.reset()
        r = P.solve(pose)
        assert bool(r.ok) == want["ok"], pose
        if r.ok:
            closed += 1
            assert np.abs(r.q - np.array(want["q"])).max() < 1e-9, pose
    assert 0.3 * N < closed < N  # both sides of the reach
