"""ident/skipwatch.py: against a baseline (camera off its CAD place, board placed, rods off by mm), one still frame finds the leg
whose crank moved against its motor by a belt tooth, the others untouched, and names the tooth."""

import math

import numpy as np
import pytest

from balance.camera import Camera
from ident import skipwatch as SW
from ident.marker import pixels
from vision.backing import hidden
from vision.intrinsics import Intrinsics
from vision.target import Target


def test_one_still_finds_the_skipped_leg_and_its_tooth(rig_json):
    rng = np.random.default_rng(3)
    cam0 = Camera(rig_json)
    K = np.array([[cam0.f, 0, cam0.w / 2], [0, cam0.f, cam0.h / 2], [0, 0, 1]])
    intr = Intrinsics(K, np.zeros(5), (cam0.w, cam0.h), 0.0, 0)  # the model's own pinhole: to_model is the identity
    bl = SW.Baseline([*rng.normal(0, 1.5, 3), *rng.normal(0, 0.5, 3)], [0.4, -0.3, 0.6, 0.002], rng.normal(0, 3, 6).tolist(),
                     intr.to_json(), 0.6, 38)
    m = SW.Model(rig_json, bl)
    ids = np.flatnonzero(~hidden(rig_json, m.L))
    pose = np.array([2.0, -3.0, 4.0, 1.0, -1.0, 2.0])
    px = pixels(pose, m.cam, m.L[ids]) + rng.normal(0, 0.15, (len(ids), 2))
    q = m.ik.solve(pose)  # the true cranks, on the baseline's rods
    q[2] -= math.radians(1.125)  # leg 2's belt jumped a stage-1 tooth: its crank is 1.125° past what its motor reads
    e, rms = m.crank_error(q, ids, px)
    assert abs(e[2] - 1.125) < 0.05 and np.abs(np.delete(e, 2)).max() < 0.05 and rms < 0.3, (e, rms)
    assert SW.verdict(e[2]) == "SKIPPED +1 stage-1 tooth" and SW.verdict(e[0]) == "ok"
    assert SW.verdict(-4.5) == "SKIPPED -4 stage-1 tooth or -1 stage-2" and SW.verdict(1.7).startswith("MOVED")
    assert SW.correction(e[2]) == 1.125 and SW.correction(1.7) == 1.7 and SW.correction(0.3) == 0.0  # a skip: whole teeth exactly


def test_a_landing_is_checked_once_per_arrival_at_pose_0_while_held():
    from ident.skiplanding import due

    home = {"state": "on", "theta": [16.1, 15.9, 16, 16, 16.2, 16]}
    landed = {"state": "off", "theta": [12.5, 9.2, 15.5, 10.6, 9.8, 10.6]}  # released at pose 0: sagged
    assert due(home, None) and due(landed, None)
    assert not due(home, ("on", np.array(home["theta"])))  # checked already: not again while it rests there
    assert due(landed, ("on", np.array(home["theta"])))  # released after the held check: the landed one too
    assert not due({**home, "theta": [20, 16, 16, 16, 16, 16]}, None)  # held away from pose 0
    assert not due({"state": "off", "theta": [79.6, 79.9, 79.8, 79.7, 79.9, 79.8]}, None)  # released up at θ80: not a landing
    assert due(landed, ("off", np.array(landed["theta"]) + [3, 0, 0, 0, 0, 0]))  # turned by hand since: again
    assert not due({**home, "run": {"phase": "running"}}, None) and not due({**home, "fault": "x"}, None)


def test_a_skip_is_applied_only_when_a_second_still_agrees():
    from ident.skiplanding import same_skip

    def j(e):
        bad = [i for i, x in enumerate(e) if SW.verdict(x) != "ok"]
        return SW.Judgement("on", [16] * 6, e, 0.5, 60, bad, [])

    one, again, other = j([1.1, 0, 0, 0, 0, 0]), j([1.05, 0.1, 0, 0, 0, 0]), j([0, 1.1, 0, 0, 0, 0])
    assert same_skip(one, again) and not same_skip(one, other) and not same_skip(j([1.7, 0, 0, 0, 0, 0]), j([1.7, 0, 0, 0, 0, 0]))


def test_the_model_comes_from_the_store_not_a_file(rig_json):
    intr = Intrinsics(np.eye(3) * 650.0, np.zeros(5), (1280, 960), 0.2, 40, True)
    bl = SW.Baseline([0.0] * 6, [0.4, -0.3, 0.6, 0.002], [0.1] * 6, intr.to_json(), 0.5, 38)
    doc = {"lens": intr.to_json(), "board": {"model": {"cam": bl.cam, "board": bl.board, "rod_mm": bl.rod_mm, "rms_px": bl.rms_px,
                                                       "stills": bl.stills, "basis": {"rev": 1}, "twin_suspect": False, "stale": None}}}
    m = SW.Model.from_store(doc, rig_json)
    assert m.intr.rms == 0.2 and m.L.shape[0] > 0
    with pytest.raises(ValueError, match="board.model"):
        SW.Model.from_store({"lens": intr.to_json()}, rig_json)


def test_the_model_carries_the_target_it_was_fit_with(rig_json):
    from dataclasses import asdict

    intr = Intrinsics(np.eye(3) * 650.0, np.zeros(5), (1280, 960), 0.2, 40, True)
    tgt = asdict(Target(square=21.0))
    bl = SW.Baseline([0.0] * 6, [0.4, -0.3, 0.6, 0.002], [0.1] * 6, intr.to_json(), 0.5, 38, tgt)
    doc = {"lens": intr.to_json(), "board": {"model": {"cam": bl.cam, "board": bl.board, "rod_mm": bl.rod_mm, "rms_px": bl.rms_px,
                                                       "stills": bl.stills, "target": tgt, "basis": {"rev": 1}, "twin_suspect": False,
                                                       "stale": None}}}
    assert SW.Model.from_store(doc, rig_json).target == Target(square=21.0)
    del doc["board"]["model"]["target"]  # a model written before its target was stored
    assert SW.Model.from_store(doc, rig_json).target == Target()
