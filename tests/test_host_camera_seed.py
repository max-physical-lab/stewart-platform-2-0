"""host/session/posefind.py PoseFinder.solve with the camera's plate pose (host/sense/campose.py): the pose is the first FK seed while fresh, the solution
nearest it wins when several close, and a lost machine reports the camera's pose and the crank angles IK gives for it.

The stub tests fix the seed order on two synthetic solutions (the real rig has none found near the 12-01 incident: the search in
the commit message); the rig test checks the incident pose itself.
"""

import json
from types import SimpleNamespace

import numpy as np
import pytest

from host.rules.planning import Plan
from host.served import realmove
from host.base.linkvocab import Status
from host.sense.campose import MAX_AGE, CameraPose, plate_pose
from host.session.host import Host
from host.session.posefind import FAR_S
from kin.crank import ZERO, CrankIK
from tests.built import _built, home, rig
from tests.livestub import live_stub, resting_machine, runner_stub, session_stub

STUCK = np.array(
    [-15.218, 4.121, 65.568, 8.394, 29.009, -43.742]
)  # 2026-12-01 REAL rest (the FK's pose: mm, deg; kin/crank.py)
A = np.array([0.0, 0.0, 60.0, 0.0, 0.0, 0.0])
B = np.array(
    [0.0, 0.0, 20.0, 0.1, 0.0, 0.0]
)  # a second pose that the same crank angles would also close on (synthetic)


class TwoPoses:
    """A stub IK: the crank angles close on A from any seed above z 40 mm and on B from any other (pose-0 side)."""

    def forward(self, q, guess=ZERO, tol=1e-10, iters=12):
        return A.copy() if guess[2] > 40 else B.copy()

    def folded(self, q, guesses):
        return None

    def reach(self, pose, prev=None, branch=None):
        return np.zeros(6), np.ones(6, bool)


class Lost:
    def forward(self, q, guess=ZERO, tol=1e-10, iters=12):
        raise ValueError("FK did not converge")

    def folded(self, q, guesses):
        return None

    def reach(self, pose, prev=None, branch=None):
        return np.full(6, 0.1), np.ones(6, bool)


def _host(ik, pose=None, t=1.0):
    h = Host(rig())
    h.finder.ik = ik  # (a stub of the IK's forward, folded and reach)
    h.t = t
    if pose is not None:
        h.finder.camera.set(pose, t)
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
    pose, why = h.finder.solve(np.zeros(6), h.t)
    assert why is None and np.array_equal(pose, A)


def test_without_a_camera_pose_the_first_converging_seed_wins_as_before():
    h = _host(TwoPoses())  # no camera pose: the last pose (ZERO) is the first seed, which closes on B
    pose, why = h.finder.solve(np.zeros(6), h.t)
    assert why is None and np.array_equal(pose, B)


def test_a_stale_camera_pose_is_not_a_seed():
    h = _host(TwoPoses(), pose=A, t=10.0)
    h.finder.camera.set(A, 10.0 - MAX_AGE - 0.1)  # too old: the stub's answer is the no-camera one
    pose, why = h.finder.solve(np.zeros(6), h.t)
    assert why is None and np.array_equal(pose, B)


def test_lost_with_a_camera_pose_reports_the_pose_and_its_crank_angles():
    h = _host(Lost(), pose=STUCK)
    pose, why = h.finder.solve(np.zeros(6), h.t)
    assert why is not None and "the camera saw the plate at -15.22, 4.12, 65.57 mm" in why
    assert "crank angles are approximately" in why  # the tick decides `lost`; nothing is driven here
    assert np.array_equal(pose, h.finder.last)
    later = (
        h.t + FAR_S / 2
    )  # no far seeding in this solve: the camera's age is judged at this solve's time, not at that one
    h.finder.camera.set(STUCK, later)
    _, why = h.finder.solve(np.zeros(6), later)
    assert why is not None and "the camera saw" in why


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
    pose, why = h.finder.solve(q, h.t)
    assert why is None and np.abs(pose - STUCK).max() < 1e-6
    ref = _host(
        ik
    )  # no camera: from pose 0 (and the far seeds) the incident angles close on no pose at all, so the host is lost
    _, why = ref.finder.solve(q, ref.t)
    assert why is not None and "the camera saw" not in why


def test_the_lost_report_is_structured_the_camera_pose_its_crank_angles_and_age():
    h = _host(Lost(), pose=STUCK)
    h.finder.solve(np.zeros(6), h.t)
    rep = h.finder.seen
    assert rep is not None and np.allclose(rep["pose"], STUCK, atol=1e-3) and rep["age"] == 0.0
    assert len(rep["q_deg"]) == 6 and all(a is not None for a in rep["q_deg"])
    assert np.allclose(
        np.radians(rep["q_deg"]), h.finder.ik.reach(STUCK, h.finder.last)[0], atol=1e-3
    )  # the angles IK gives for the camera's pose


def _session(host):
    """A move-ready session with the given host, enabled drives, and the built rig."""
    machine = resting_machine(status=lambda: Status(np.zeros(6), np.zeros(6), state="on"))
    ready = lambda: (SimpleNamespace(signature="sig", home=home(), rig=rig()), None)
    return session_stub(machine=machine, host=host, runner=runner_stub(rate=800.0), ready=ready)


class _FakeWorker:
    """The certify worker (a process in production): its calls are `_ask`'s, stubbed; cancel is what a Stop asks of it."""

    def __init__(self):
        self.cancelled: list = []

    def cancel(self, f):
        self.cancelled.append(f)


def _live(s, monkeypatch):
    """Record the plan start, Watch worker, drive arguments, and replies without starting the planner or driving the machine."""
    asked = {}
    fake = _FakeWorker()

    def ask(walks, name, start, target, rate, rig, speed, watch=None):
        asked["start"] = np.asarray(start, float).copy()
        asked["walks"], asked["watch_worker"] = walks, (None if watch is None else watch.worker)
        return Plan(asked["start"], target, 1.0, 0.5, None)

    monkeypatch.setattr(realmove.certify, "planner", lambda sig: fake)
    monkeypatch.setattr(realmove, "ask", ask)
    told, driven = [], []
    s.log = SimpleNamespace(add=lambda *a, **k: None)

    def drive(
        page, mode, rec, since, work, label=None, **_kw
    ):  # (the install's action and planned rate are the gate's, not this test's)
        driven.append((mode, np.asarray(since, float).copy()))

    live = live_stub(
        session=s,
        planning=None,
        vision=None,
        _out=told.append,
        drive=drive,
    )
    asked["driven"] = driven
    return live, asked, told


def _host_lost(camera_pose=None, lost=True):
    h = SimpleNamespace(
        mode=None,
        setpoint=ZERO.copy(),
        lost="the crank angles have no platform pose" if lost else None,
        finder=SimpleNamespace(camera=CameraPose()),
        t=1.0,
        power="on",
    )
    if camera_pose is not None:
        h.finder.camera.set(camera_pose, 1.0)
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
    assert "start" not in asked  # refused before anything is certified


def test_a_lost_host_never_drives_from_the_camera_pose(monkeypatch):
    live, asked, _ = _live(_session(_host_lost(STUCK)), monkeypatch)
    with pytest.raises(ValueError, match="not while the pose is unknown"):
        realmove.start(live, "page", {"type": "move", "target": ZERO.tolist(), "speed": 0.5})
    assert "start" not in asked  # refused before anything is certified


def test_a_found_host_plans_from_its_setpoint(monkeypatch):
    h = _host_lost(STUCK, lost=False)
    h.setpoint = A.copy()
    live, asked, _ = _live(_session(h), monkeypatch)
    realmove.start(live, "page", {"type": "move", "target": ZERO.tolist(), "speed": 0.5, "dry": True})
    assert np.array_equal(asked["start"], A)


def test_go_through_the_real_start_sets_the_watch_worker_before_the_call_and_clears_the_watch(monkeypatch):
    """Regression (440bbe31): `watch.worker = certify.planner(...)` in realmove.start ran on a Watch that a test had stubbed to None. The real
    Watch exists before its worker and gets it before the call: the call sees the worker, and the frames' watch is cleared after."""
    live, asked, _ = _live(_session(_host_lost(STUCK)), monkeypatch)
    realmove.start(live, "page", {"type": "move", "target": ZERO.tolist(), "speed": 0.5, "dry": True})
    assert asked["watch_worker"] is asked["walks"] and asked["walks"] is not None
    assert live.planning is None


def test_a_found_go_certifies_and_drives_from_its_setpoint_through_the_real_start(monkeypatch):
    """The non-dry Go through the real realmove.start: certified from the setpoint, driven with the Watch cleared, the drive's `since` the setpoint."""
    h = _host_lost(STUCK, lost=False)
    h.setpoint = A.copy()
    live, asked, _ = _live(_session(h), monkeypatch)
    realmove.start(live, "page", {"type": "move", "target": home().tolist(), "speed": 0.5})
    assert np.array_equal(asked["start"], A)
    ((mode, since),) = asked["driven"]
    assert mode.plan.T == 1.0 and np.array_equal(since, A)
    assert live.planning is None


def test_a_lost_go_is_refused_before_anything_is_certified_or_driven(monkeypatch):
    """A lost host's drive needs the pose (never the camera's): the non-dry Go is refused before its worker or `_ask` is touched."""
    live, asked, _ = _live(_session(_host_lost(STUCK)), monkeypatch)
    with pytest.raises(ValueError, match="not while the pose is unknown"):
        realmove.start(live, "page", {"type": "move", "target": ZERO.tolist(), "speed": 0.5})
    assert "start" not in asked and asked["driven"] == [] and live.planning is None
