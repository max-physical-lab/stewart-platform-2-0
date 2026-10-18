"""The pages draw a pose from the joint vector the host sends (CLAUDE.md
rule 6: no IK in the browser): web/kin/placement.js jointState, run by node,
puts every part where space/platform.py Placement puts it from the same
joints (the plate at the pose, each leg body on its forward chain, the
gearbox pulleys at their gains)."""

import json
import subprocess

import numpy as np

from space.kin import compose, pose_T
from space.platform import Placement, Platform
from tests.conftest import ROOT, _built

CASES = [[0, 0, 0, 0, 0, 0], [10, -5, 12, 3, -2, 6], [-30, 20, -10, -5, 6, -40], [0, 0, 30, 0, 0, 50], [40, 30, 60, 15, -12, 0]]


def test_the_pages_forward_chain_is_the_hosts(rig_json):
    P, place = Platform(rig_json), Placement(rig_json)
    rng = np.random.default_rng(3)
    cases = []
    for pose in CASES:
        r = P.solve(pose)
        assert r.ok
        q = r.q + rng.normal(0, 0.01, r.q.shape)  # off the IK too: a simulated machine's own joints
        cases.append((pose, q))
    out = subprocess.run(["node", str(ROOT / "tests" / "fk_place.mjs"), str(_built("rig.json")),
                         json.dumps([[p, q.tolist()] for p, q in cases])], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    pages = json.loads(out.stdout)
    home = np.array(rig_json["platform"]["home"]["R"], float), np.array(rig_json["platform"]["home"]["t"], float)
    for (pose, q), page in zip(cases, pages, strict=True):
        s = place.state(compose(pose_T(pose, rig_json["platform"]["center"]), home), P.legs.forward(q), q)
        assert set(page) == set(place.slot)
        for pid, slot in place.slot.items():
            R, t = np.reshape(page[pid]["R"], (3, 3)), np.array(page[pid]["t"])
            assert np.abs(R - s.R[slot]).max() < 1e-12 and np.abs(t - s.t[slot]).max() < 1e-9, (pose, pid)
