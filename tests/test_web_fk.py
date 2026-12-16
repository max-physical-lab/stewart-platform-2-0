"""The pages draw a pose from the joint vector the host sends (CLAUDE.md
rule 6: no IK in the browser): hwc's tree FK (hwc/web/shared/kin/fk.js) over rig JSON read by the v1 adapter
(rigv1.js fromRigV1), run by node,
puts every part where space/tracked_platform.py Placement puts it from the same
joints (the plate at the pose, each leg body on its forward chain, the
gearbox pulleys at their gains)."""

import json
import subprocess

import numpy as np
from hwc import serve

from core.rig import zero_placement_of
from space.legkin import compose, pose_T
from space.tracked_platform import Placement, Platform
from tests.conftest import ROOT, _built

SELECTED_BY = ("hwc-dependency",)  # a new hwc pin reaches this (source/depchange.py)
RESOLVER = str(serve.WEB / "node-resolve.mjs")  # maps the importmap's "hwc/" for node
CASES = [
    [0, 0, 0, 0, 0, 0],
    [10, -5, 12, 3, -2, 6],
    [-30, 20, -10, -5, 6, -40],
    [0, 0, 30, 0, 0, 50],
    [40, 30, 60, 15, -12, 0],
]


def test_the_pages_forward_chain_is_the_hosts(rig_json):
    P, place = Platform(rig_json), Placement(rig_json)
    rng = np.random.default_rng(3)
    cases = []
    for pose in CASES:
        r = P.solve(pose)
        assert r.ok
        q = r.q + rng.normal(0, 0.01, r.q.shape)  # off the IK too: a simulated machine's own joints
        cases.append((pose, q))
    out = subprocess.run(
        [
            "node",
            "--import",
            RESOLVER,
            str(ROOT / "tests" / "fk_place.mjs"),
            str(_built("rig.json")),
            json.dumps([[p, q.tolist()] for p, q in cases]),
        ],
        capture_output=True,
        text=True,
    )
    assert out.returncode == 0, out.stderr
    pages = json.loads(out.stdout)
    home = np.array(zero_placement_of(rig_json)["R"], float), np.array(zero_placement_of(rig_json)["t"], float)
    for (pose, q), page in zip(cases, pages, strict=True):
        s = place.state(compose(pose_T(pose, rig_json["platform"]["center"]), home), P.legs.forward(q), q)
        assert set(page) == set(place.slot)
        for pid, slot in place.slot.items():
            R, t = np.reshape(page[pid]["R"], (3, 3)), np.array(page[pid]["t"])
            assert np.abs(R - s.R[slot]).max() < 1e-12 and np.abs(t - s.t[slot]).max() < 1e-9, (pose, pid)


def test_the_ghosts_plate_and_mounts_from_the_pose_are_where_the_hosts_ik_puts_them(rig_json):
    """The slider ghost draws the plate and its mounts from the pose alone
    (placement.js bolted), the legs when the host answers: at the host's IK
    solution the mounts on their chains are where the bolted ones are."""
    P = Platform(rig_json)
    out = subprocess.run(
        [
            "node",
            "--import",
            RESOLVER,
            str(ROOT / "tests" / "fk_place.mjs"),
            str(_built("rig.json")),
            json.dumps(CASES),
            "bolted",
        ],
        capture_output=True,
        text=True,
    )
    assert out.returncode == 0, out.stderr
    for pose, page in zip(CASES, json.loads(out.stdout), strict=True):
        P.reset()
        r = P.solve(pose)
        assert r.ok
        (Rp, tp), (Rm, tm), (Rb, tb) = r.plate, r.mounts, r.bodies
        assert np.abs(np.reshape(page["plate"]["R"], (3, 3)) - Rp).max() < 1e-12
        assert np.abs(np.array(page["plate"]["t"]) - tp).max() < 1e-9
        for i, m in enumerate(page["mounts"]):
            R, t = np.reshape(m["R"], (3, 3)), np.array(m["t"])
            assert np.abs(R - Rm[i]).max() < 1e-12 and np.abs(t - tm[i]).max() < 1e-9, (pose, i)
            assert np.abs(R - Rb[i, 5]).max() < 1e-9 and np.abs(t - tb[i, 5]).max() < 1e-6, (
                pose,
                i,
            )  # the chain closes
