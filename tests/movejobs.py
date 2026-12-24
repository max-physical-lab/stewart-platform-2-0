"""What the tests of the Move jobs' journal share (tests/test_move_jobs.py, tests/test_move_jobs_guard.py): a job, a RealLive whose move plans at
once, and a placed job whose plate is read at its end. `job_id`: a Go's id, which it must have."""

from types import SimpleNamespace

import numpy as np

from host.base.linkvocab import Status
from host.rules.planning import Plan
from host.served import jobs, realmove
from host.served.realmove import Go
from tests.built import home, rig
from tests.livestub import LeaseStub, host_stub, real_live, resting_machine, session_stub, stops_for

BY = {"page": 1, "role": "agent"}
TARGET = [0.0, 0.0, 32.5, 0.0, 0.0, 0.0]


def intent(j: jobs.Journal, go=None, target=TARGET) -> Go:
    go = go or Go(SimpleNamespace(T=1.0))
    j.intent(go, BY, list(target), "d", False)
    return go


def job_id(go: Go) -> str:
    assert go.job is not None
    return go.job


def mover(monkeypatch, tmp_path, drive):
    """A RealLive (its own constructor) whose move plans at once (no certification worker), with its journal at tmp_path/jobs.jsonl and
    `drive` for its install: (live, what it told its page)."""
    p = SimpleNamespace(signature="sig", rig=rig(), rate=1.0, home=home())
    host = host_stub(trim_frozen=False, mode=None, setpoint=p.home.copy())
    machine = resting_machine(status=lambda: Status(np.zeros(6), np.zeros(6), state="on"))
    s = session_stub(host=host, machine=machine)
    s.require_on = lambda *a, **k: None
    s.ready = lambda: [p]
    s.plan_start = lambda: host.setpoint.copy()
    s.runner.rate = 1.0
    told: list = []
    live = real_live(s, told.append, lease=LeaseStub(holder=1))
    live.vision, live.stops, live.session, live.planning, live.wall = None, stops_for(live), s, None, None
    live.jobs = jobs.Journal(tmp_path / "jobs.jsonl")
    monkeypatch.setattr(realmove.zerogate, "drive_gate", lambda *a, **k: None)
    monkeypatch.setattr(realmove.certify, "planner", lambda sig: SimpleNamespace())
    monkeypatch.setattr(
        realmove, "ask", lambda worker, name, start, target, *a, **k: Plan(start, target, 1.0, 1.0, None)
    )
    monkeypatch.setattr(live, "drive", drive)
    return live, told


def move(live, z=33.5):
    realmove.start(live, 1, {"type": "move", "target": [0, 0, z, 0, 0, 0], "speed": 0.5})


class Plan1s:
    """A move's plan that ends at TARGET at T s."""

    T = 1.0
    end = np.array(TARGET)

    def __call__(self, t: float) -> np.ndarray:
        return np.array(TARGET)


def running(tmp_path, *, park: bool = False):
    """(its Go, the session it runs on, a live with its journal): a placed job whose plate is measured at its end on fresh reads."""
    go = Go(Plan1s(), t0=0.0, park=park)
    host = host_stub(
        mode=go,
        power="on",
        t=5.0,
        sync=SimpleNamespace(theta=0.0, local=lambda t: t),
        enc=SimpleNamespace(t=np.full(6, 5.0)),
        measured=lambda: np.array(TARGET),
    )
    s = session_stub(host=host)
    live = real_live(s, lambda m: None)
    live.jobs = jobs.Journal(tmp_path / "jobs.jsonl")
    live.jobs.intent(go, BY, TARGET, "d", park)
    live.jobs.placed(go, s)
    return go, s, live
