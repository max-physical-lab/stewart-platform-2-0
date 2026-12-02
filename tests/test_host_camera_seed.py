"""host/session/host.py _solve with the camera's plate pose (host/sense/campose.py): the pose is the first FK seed while fresh, the solution
nearest it wins when several close, and a lost machine reports the camera's pose and the crank angles IK gives for it.

The stub tests fix the seed order on two synthetic solutions (the real rig has none found near the 12-01 incident: the search in
the commit message); the rig test checks the incident pose itself.
"""

import json
import threading
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from host.served import realmove
from host.served.realsession import Session
from host.sense.campose import MAX_AGE, CameraPose, plate_pose
from host.session.host import Host
from kin.crank import ZERO, CrankIK
from tests.built import _built, rig

STUCK = np.array([-15.218, 4.121, 65.568, 8.394, 29.009, -43.742])  # 2026-12-01 REAL rest (the FK's pose: mm, deg; kin/crank.py)
A = np.array([0.0, 0.0, 60.0, 0.0, 0.0, 0.0])
B = np.array([0.0, 0.0, 20.0, 0.1, 0.0, 0.0])  # a second pose that the same crank angles would also close on (synthetic)


class TwoPoses:
    """A stub IK: the crank angles close on A from any seed above z 40 mm and on B from any other (pose-0 side)."""

    def forward(self, q, guess=ZERO, tol=1e-10, iters=12, chord=True):
        return A.copy() if guess[2] > 40 else B.copy()

    def folded(self, q, guesses):
        return None

    def reach(self, pose, prev=None, branch=None):
        return np.zeros(6), np.ones(6, bool)


class Lost:
    def forward(self, q, guess=ZERO, tol=1e-10, iters=12, chord=True):
        raise ValueError("FK did not converge")

    def folded(self, q, guesses):
        return None

    def reach(self, pose, prev=None, branch=None):
        return np.full(6, 0.1), np.ones(6, bool)


def _host(ik, pose=None, t=1.0):
    h = Host(rig())
    h.ik = ik  # (a stub of the IK's forward, folded and reach)
    h.t = t
    if pose is not None:
        h.camera.set(pose, t)
    return h


def test_a_camera_pose_is_fresh_for_max_age_only():
    c = CameraPose()
    assert c.fresh(1.0) is None and c.age(1.0) is None
    c.set(A, 1.0)
    got = c.fresh(1.0 + MAX_AGE)
    assert got is not None and np.array_equal(got, A) and c.fresh(1.0 + MAX_AGE + 1e-6) is None
    assert c.fresh(0.9) is None  # a pose from after `now` is not used either
    got[0] = 99.0  # (got is not None above)
    again = c.fresh(1.0)
    assert again is not None and again[0] == 0.0  # the caller gets a copy


def test_the_camera_pose_seeds_first_and_the_solution_nearest_it_wins():
    h = _host(TwoPoses(), pose=A)  # the camera says A; the last pose (ZERO) would give B
    pose, why = h.solve_fk(np.zeros(6))
    assert why is None and np.array_equal(pose, A)


def test_without_a_camera_pose_the_first_converging_seed_wins_as_before():
    h = _host(TwoPoses())  # no camera pose: the last pose (ZERO) is the first seed, which closes on B
    pose, why = h.solve_fk(np.zeros(6))
    assert why is None and np.array_equal(pose, B)


def test_a_stale_camera_pose_is_not_a_seed():
    h = _host(TwoPoses(), pose=A, t=10.0)
    h.camera.set(A, 10.0 - MAX_AGE - 0.1)  # too old: the stub's answer is the no-camera one
    pose, why = h.solve_fk(np.zeros(6))
    assert why is None and np.array_equal(pose, B)


def test_lost_with_a_camera_pose_reports_the_pose_and_its_crank_angles():
    h = _host(Lost(), pose=STUCK)
    pose, why = h.solve_fk(np.zeros(6))
    assert why is not None and "the camera saw the plate at -15.22, 4.12, 65.57 mm" in why
    assert "crank angles are approximately" in why  # the tick decides `lost`; nothing is driven here
    assert np.array_equal(pose, h._fk)


def test_plate_pose_is_the_board_estimator_of_the_still():
    seen = {}

    class Board:
        def estimate(self, obs, params, guess=None):
            seen["args"] = (obs, params, guess)
            return A, np.eye(6)

    got = plate_pose(Board(), {"p": 1}, "obs", guess=None)
    assert np.array_equal(got, A) and seen["args"] == ("obs", {"p": 1}, None)


def test_the_incident_pose_seeded_by_the_camera_is_the_pose_the_camera_saw():
    ik = CrankIK(json.loads(_built("rig.json").read_text()))
    q, ok = ik.reach(STUCK, np.zeros(6))
    assert ok.all()
    h = _host(ik, pose=STUCK)
    pose, why = h.solve_fk(q)
    assert why is None and np.abs(pose - STUCK).max() < 1e-6
    ref = _host(ik)  # no camera: from pose 0 (and the far seeds) the incident angles close on no pose at all, so the host is lost
    _, why = ref.solve_fk(q)
    assert why is not None and "the camera saw" not in why


def test_the_lost_report_is_structured_the_camera_pose_its_crank_angles_and_age():
    h = _host(Lost(), pose=STUCK)
    h.solve_fk(np.zeros(6))
    rep = h._seen
    assert rep is not None and np.allclose(rep["pose"], STUCK, atol=1e-3) and rep["age"] == 0.0
    assert len(rep["q_deg"]) == 6 and all(a is not None for a in rep["q_deg"])
    assert np.allclose(np.radians(rep["q_deg"]), h.ik.reach(STUCK, h._fk)[0], atol=1e-3)  # the angles IK gives for the camera's pose


class _Machine:
    def status(self):
        return SimpleNamespace(state="on")


def _session(host):
    """A Session with only what a move's start reads (host, the machine's state, the runner's lock and rate, the twin)."""
    s: Any = object.__new__(Session)  # (a stub: its attributes are set here, not by its constructor)
    s.machine, s.host = _Machine(), host
    s.runner = SimpleNamespace(lock=threading.Lock(), rate=800.0)
    s.ready = lambda: (SimpleNamespace(signature="sig", home=ZERO.copy()), None)
    return s


def _live(s, monkeypatch):
    """A served live for realmove.start: certification stubbed (its worker is a process); `_ask` records the start it was given."""
    asked = {}

    def ask(walks, name, start, target, rate, speed, watch=None):
        asked["start"] = np.asarray(start, float).copy()
        return SimpleNamespace(T=1.0, Tmin=0.5, binding="speed")

    monkeypatch.setattr(realmove.certify, "worker", lambda sig: None)
    monkeypatch.setattr(realmove.certify, "Watch", lambda *a, **k: None)
    monkeypatch.setattr(realmove, "_ask", ask)
    told = []
    live = SimpleNamespace(session=s, admitted_epoch=lambda: 0, planning=None, _out=told.append)
    return live, asked, told


def _host_lost(camera_pose=None, lost=True):
    h = SimpleNamespace(mode=None, setpoint=ZERO.copy(), lost="the crank angles have no platform pose" if lost else None,
                        camera=CameraPose(), t=1.0)
    if camera_pose is not None:
        h.camera.set(camera_pose, 1.0)
    return h


def test_a_lost_host_plans_its_move_from_the_camera_pose(monkeypatch):
    live, asked, told = _live(_session(_host_lost(STUCK)), monkeypatch)
    realmove.start(live, "page", {"type": "move", "target": ZERO.tolist(), "speed": 0.5, "dry": True})
    assert np.array_equal(asked["start"], STUCK), "the move's start is the camera's pose, not the setpoint"
    assert told and told[0]["dry"] is True


def test_a_lost_host_without_a_fresh_camera_pose_plans_nothing(monkeypatch):
    live, asked, _ = _live(_session(_host_lost(None)), monkeypatch)
    with pytest.raises(ValueError, match="not while the pose is unknown"):
        realmove.start(live, "page", {"type": "move", "target": ZERO.tolist(), "speed": 0.5, "dry": True})
    assert asked == {}


def test_a_lost_host_never_drives_from_the_camera_pose(monkeypatch):
    live, asked, _ = _live(_session(_host_lost(STUCK)), monkeypatch)
    with pytest.raises(ValueError, match="not while the pose is unknown"):
        realmove.start(live, "page", {"type": "move", "target": ZERO.tolist(), "speed": 0.5})
    assert asked == {}  # refused before anything is certified


def test_a_found_host_plans_from_its_setpoint(monkeypatch):
    h = _host_lost(STUCK, lost=False)
    h.setpoint = A.copy()
    live, asked, _ = _live(_session(h), monkeypatch)
    realmove.start(live, "page", {"type": "move", "target": ZERO.tolist(), "speed": 0.5, "dry": True})
    assert np.array_equal(asked["start"], A)
