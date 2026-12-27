"""Only whole-turn recovery slows a home plan, and slows every leg of it alike."""

from types import SimpleNamespace

import numpy as np
import pytest

from host.rules.plan import Path, Plan
from host.served import realmove
from tests.livestub import LeaseStub, host_stub, real_live, session_stub, stops_for


def two_legs():
    """A way out and home: a leg timed for the plate, far slower than the motors could, then one at the motors' own time."""
    a, b, c = (np.array([0, 0, z, 0, 0, 0], float) for z in (0, 10, 12))
    return Path([Plan(a, b, 10.0, 0.1, None), Plan(b, c, 1.0, 1.0, None)])


def run(monkeypatch, *, recovery, rate=lambda way: 60.0 / way.T, msg=None):
    """The plans asked for and the ways driven. `rate`: the crank speed a way asks, of a cap of 1 deg/s."""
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
    speeds, driven = [], []
    monkeypatch.setattr(
        realmove.zeros,
        "trust_of",
        lambda m: realmove.zeros.ZeroTrust.WHOLE_TURNS if recovery else realmove.zeros.ZeroTrust.HOME_VERIFIED,
    )
    monkeypatch.setattr(realmove.zeros, "home_cap_deg_s", lambda: 1.0)
    monkeypatch.setattr(realmove.zerogate, "drive_gate", lambda *a, **kw: None)
    monkeypatch.setattr(realmove.certify, "planner", lambda sig: object())
    monkeypatch.setattr(realmove.zerogate, "planned_rate_deg_s", lambda plan, rig: rate(plan))

    def ask(worker, name, start, target, rate, rig, speed, **kwargs):
        speeds.append(speed)
        return two_legs()

    monkeypatch.setattr(realmove, "ask", ask)
    monkeypatch.setattr(live, "drive", lambda page, go, *a, **kw: driven.append((go.plan, kw)))
    realmove.start(live, 1, {"target": home.tolist(), **(msg or {})})
    return speeds, driven


@pytest.mark.parametrize("asked", [None, 0.5])
def test_a_recovery_over_the_cap_takes_its_way_slower_as_a_whole(monkeypatch, asked):
    speeds, [(way, gate)] = run(monkeypatch, recovery=True, msg={} if asked is None else {"speed": asked})
    assert speeds == [asked]
    slower = [leg.T / was.T for leg, was in zip(way.plans, two_legs().plans, strict=True)]
    assert slower == pytest.approx([60 / 11 / 0.98] * 2)  # (the first leg, timed for the plate, is not hurried)
    assert gate["rate_deg_s"] == pytest.approx(0.98)


def test_an_ordinary_move_home_is_not_slowed(monkeypatch):
    _, [(way, _)] = run(monkeypatch, recovery=False)
    assert way.T == two_legs().T


def test_unknown_recovery_rate_is_refused(monkeypatch):
    with pytest.raises(ValueError, match="unavailable"):
        run(monkeypatch, recovery=True, rate=lambda way: None)


def test_a_recovery_that_slowing_does_not_bring_under_the_cap_is_refused(monkeypatch):
    with pytest.raises(ValueError, match="over the cap"):
        run(monkeypatch, recovery=True, rate=lambda way: 10.0)
