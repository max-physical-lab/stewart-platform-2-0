"""The pages run no IK (CLAUDE.md rule 6): the host sends the joint vector of
what they draw — the live frames' machine (MuJoCo's qpos) and target,
/api/place's answers (host/rules/place.py), the recorded runs — and the pages
compose the forward chain from it (web/shared/kin/placement.js jointState)."""

import asyncio

import numpy as np
import pytest
from aiohttp.test_utils import TestClient, TestServer

from host.tools.inspect import Refused
from host.rules.place import Placer
from host.server import make_app
from space.tracked_platform import Platform

MM = 1e-3
PATH = [[0, 0, 0, 0, 0, 0], [10, -5, 12, 3, -2, 6], [20, 0, 30, 8, 0, 30], [-30, 20, -10, -5, 6, -40]]


@pytest.fixture(scope="module")
def placer():
    return Placer()


def test_place_answers_the_ik_and_stays_on_the_branch_it_is_given(placer, rig_json):
    P, last = Platform(rig_json), None
    for pose in PATH:  # each call from the last answer: the platform's own walk, call by call
        a = placer.place({"pose": pose} if last is None else {"pose": pose, "from": last})
        r = P.solve(pose)
        assert a["ok"] and a["failed"] == [] and a["why"] is None
        assert np.abs(np.subtract(a["joints"], r.q)).max() < 1e-12
        last = {"pose": pose, "joints": a["joints"]}
    fresh = placer.place({"pose": PATH[-1]})  # without `from`: from pose 0
    P.reset()
    assert np.abs(np.subtract(fresh["joints"], P.solve(PATH[-1]).q)).max() < 1e-12


def test_place_keeps_where_it_was_when_a_pose_does_not_close(placer):
    start = placer.place({"pose": PATH[1]})
    out = placer.place({"pose": [0, 0, 400, 0, 0, 0], "from": {"pose": PATH[1], "joints": start["joints"]}})
    assert not out["ok"] and out["failed"] == list(range(6)) and "out of reach" in out["why"]
    assert out["joints"] == start["joints"]  # the state it was given


def test_place_walks_from_the_state_it_is_given(placer):
    zero = placer.place({"pose": [0] * 6})["joints"]
    far = PATH[3]
    assert placer.place({"pose": far})["ok"]  # from pose 0 it closes
    out = placer.place({"pose": far, "from": {"pose": far, "joints": zero}})  # joints that are not far's own
    assert not out["ok"] and "jump" in out["why"] and out["joints"] == zero


@pytest.mark.parametrize(
    "body, why",
    [
        ({"pose": [0] * 5}, "pose"),
        ({"pose": [0] * 6, "from": [0] * 6}, "from"),
        ({"pose": [0] * 6, "from": {"pose": [0] * 5, "joints": [[0] * 6] * 6}}, "from.pose"),
        ({"pose": [0] * 6, "from": {"pose": [0] * 6, "joints": [[0] * 6] * 5}}, "from.joints"),
        ({"pose": [0] * 6, "from": {"pose": [0] * 6, "joints": [[0] * 5 + ["x"]] * 6}}, "from.joints"),
    ],
)
def test_place_refuses_a_malformed_question(placer, body, why):
    with pytest.raises(Refused, match=why):
        placer.place(body)


def test_the_route_answers_and_refuses_as_the_pages_other_questions():
    async def go():
        async with TestClient(TestServer(make_app())) as c:
            r = await c.post("/api/place", json={"pose": PATH[1]})
            assert r.status == 200 and (await r.json())["ok"]
            r = await c.post("/api/place", json={"pose": [1, 2]})
            assert r.status == 400 and "pose" in (await r.json())["error"]

    asyncio.run(go())


def _bodies_err(m, d, rig, joints) -> float:
    """mm: the farthest any leg body of MuJoCo's state is from the forward chain of `joints`."""
    R, t = Platform(rig).legs.forward(np.asarray(joints, float))
    err = 0.0
    for i in range(6):
        for k, b in enumerate(rig["bodies"]):
            body = d.body(f"{b}{i}")
            corners = np.array([[0, 0, 0], [200, 0, 0], [0, 200, 0], [0, 0, 200]], float)  # a body's span, mm
            mine = corners @ R[i, k].T + t[i, k]
            theirs = corners @ body.xmat.reshape(3, 3).T + body.xpos / MM
            err = max(err, float(np.abs(mine - theirs).max()))
    return err


def test_a_recorded_run_carries_the_joints_of_what_the_replay_draws(golf_offset_run):
    rec = golf_offset_run  # evals.record.record('golf', 'offset'): tests/conftest.py
    n = len(rec["t"])
    for q in (np.array(rec["q"]).reshape(n, 6, 6), np.array(rec["extra"]["setpoint_joints"])):  # q: 36 per sample, leg-major
        assert q.shape == (n, 6, 6)
        assert np.abs(np.diff(q, axis=0)).max() < 0.1  # continuous: the page interpolates between samples
