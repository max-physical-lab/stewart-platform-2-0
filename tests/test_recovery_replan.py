"""Only whole-turn recovery automatically slows a home plan."""

from types import SimpleNamespace

import numpy as np
import pytest

from host.served import realmove
from tests.livestub import LeaseStub, host_stub, real_live, session_stub, stops_for


def run(monkeypatch, *, recovery, dry=False, rates=(10.0, 0.98)):
    home = np.zeros(6)
    s = session_stub(host=host_stub(mode=None, setpoint=home.copy(), trim_frozen=False))
    s.require_on = lambda *a, **kw: None
    s.ready = lambda: [SimpleNamespace(signature="s", rig={}, home=home)]
    s.plan_start = lambda: home.copy()
    s.runner.rate = 1.0
    live = real_live(s, lambda m: None, lease=LeaseStub(holder=1))
    live.stops = stops_for(live)
    live.vision = None
    live.planning = None
    live.wall = None
    speeds, installed = [], []
    monkeypatch.setattr(
        realmove.zeros,
        "trust_of",
        lambda m: realmove.zeros.ZeroTrust.WHOLE_TURNS if recovery else realmove.zeros.ZeroTrust.HOME_VERIFIED,
    )
    monkeypatch.setattr(realmove.zeros, "home_cap_deg_s", lambda: 1.0)
    monkeypatch.setattr(realmove.zerogate, "drive_gate", lambda *a, **kw: None)
    monkeypatch.setattr(realmove.certify, "planner", lambda sig: object())
    monkeypatch.setattr(realmove.certify, "Watch", lambda info: SimpleNamespace(worker=None))
    monkeypatch.setattr(realmove.zerogate, "planned_rate_deg_s", lambda plan, rig: rates[len(speeds) - 1])

    def ask(worker, name, start, target, rate, rig, speed, **kwargs):
        speeds.append(speed)
        return SimpleNamespace(T=1, Tmin=1, binding=None)

    monkeypatch.setattr(realmove, "ask", ask)
    monkeypatch.setattr(live, "drive", lambda *a, **kw: installed.append(kw))
    realmove.start(live, 1, {"target": home.tolist(), "speed": 0.5, "dry": dry})
    return speeds, installed


@pytest.mark.parametrize("dry", [False, True])
def test_recovery_replans_with_rate_margin(monkeypatch, dry):
    speeds, installed = run(monkeypatch, recovery=True, dry=dry)
    assert speeds == pytest.approx([0.5, 0.049])
    if not dry:
        assert installed[0]["rate_deg_s"] == 0.98


def test_ordinary_move_is_not_slowed(monkeypatch):
    speeds, _ = run(monkeypatch, recovery=False)
    assert speeds == [0.5]


def test_unknown_recovery_rate_is_refused(monkeypatch):
    with pytest.raises(ValueError, match="unavailable"):
        run(monkeypatch, recovery=True, rates=(None,))
