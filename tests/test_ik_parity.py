"""The one IK left in the browser — the control page's Target ghost while
the sliders are dragged (web/control/ghost.js: asked of the host over WiFi
it lagged p90 71–139 ms, docs/architecture.md) — pinned to the host's:
web/kin's closed-form IK (run by node) answers what space/platform.py does,
on random poses each from pose 0 and along a drag (one platform walking from
pose to pose: branch tracking, halving, the kept state where a pose fails),
to 1e-9 rad."""

import json
import subprocess

import numpy as np

from space.platform import Platform
from tests.conftest import ROOT, _built

N = 200
SPAN = np.array([70, 70, 60, 25, 25, 50])  # mm, deg: about pose 0, past the reach in places


def _poses(seed: int) -> np.ndarray:
    poses = np.random.default_rng(seed).uniform(-1, 1, (N, 6)) * SPAN
    poses[:, 2] += 15  # the reach is centered above pose 0
    return poses


def test_the_ghosts_ik_is_the_hosts(rig_json, web_ik):
    poses = _poses(7)
    js = web_ik(poses.tolist())
    P = Platform(rig_json)
    assert np.abs(np.array(js["homeQ"]) - P.home_q).max() < 1e-9
    closed = 0
    for pose, want in zip(poses, js["solved"], strict=True):
        P.reset()
        r = P.solve(pose)
        assert bool(r.ok) == want["ok"] and r.legs_ok.tolist() == want["legs"], pose
        if r.ok:
            closed += 1
            assert np.abs(r.q - np.array(want["q"])).max() < 1e-9, pose
    assert 0.3 * N < closed < N  # both sides of the reach


def test_the_ghosts_drag_walks_as_the_host_does(rig_json):
    rng = np.random.default_rng(11)
    steps = rng.normal(0, 1, (N, 6)) * np.array([3, 3, 3, 1, 1, 2])  # a drag's steps, a jump now and then
    steps[rng.random(N) < 0.1] *= 15
    poses = np.cumsum(steps, axis=0) % (2 * SPAN) - SPAN  # wandering over the reach and past it
    poses[:, 2] += 15
    out = subprocess.run(["node", str(ROOT / "tests" / "ik_poses.mjs"), str(_built("rig.json")),
                          json.dumps(poses.tolist()), "walk"], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    P, failed = Platform(rig_json), 0
    for pose, want in zip(poses, json.loads(out.stdout)["solved"], strict=True):
        r = P.solve(pose)
        assert bool(r.ok) == want["ok"] and r.legs_ok.tolist() == want["legs"], pose
        assert np.abs(r.q - np.array(want["q"])).max() < 1e-9, pose  # where it failed: the kept state
        assert np.abs(r.crank_deg - want["crankDeg"]).max() < 1e-7, pose
        failed += not r.ok
    assert 0 < failed < N
