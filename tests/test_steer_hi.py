"""catching/steer.py's conditional 8° (HI) and the drives' torque in its plan check (catching/steerdrive.py): an aim
4° falls short of is planned at up to TILT_HI first, one within 4° never is; the drive share reads a slow tilt as
light and a fast one past the ceiling, and _rates_ok refuses on it."""

import math

import numpy as np
import pytest

from catching import steer
from catching.steer import TILT_HI, TILT_MAX
from catching.steerdrive import share
from catching.traj import Path
from tests.test_steer_paths import GOLF, REST, _est, _n, _steer

E, K = GOLF.restitution, GOLF.k


def test_an_aim_4_falls_short_of_takes_up_to_8():
    c = _steer()
    c.U = (0, 0, np.array([300.0, 0.0]) / (1 + K))  # a low hop nulling 300 mm/s at v_rel 1000: |n| ≈ 0.167 (9.6°)
    c._steer_at(_est([300.0, 0.0]), REST, 0.0, 0.1, 0.0, 1000.0, 25.0)
    assert np.linalg.norm(_n(c, 0.1)) == pytest.approx(TILT_HI) and c.n_cap == TILT_HI
    assert c.stats["steer_fit"] == {"full_hi": 1}


def test_an_aim_within_4_stays_at_4():
    c = _steer()
    c.U = (0, 0, np.array([60.0, 0.0]) / (1 + K))
    c._steer_at(_est([60.0, 0.0]), REST, 0.0, 0.1, 0.0, 1000.0, 25.0)
    assert np.linalg.norm(_n(c, 0.1)) < TILT_MAX and c.n_cap == TILT_MAX and c.stats["steer_fit"] == {"full": 1}


def test_8_refused_falls_back_to_4():
    c = _steer(ok=lambda tilt: max(abs(tilt[0].at(s)) for s in np.arange(0, 0.2, 0.005)) <= TILT_MAX + 1e-9)
    c.U = (0, 0, np.array([300.0, 0.0]) / (1 + K))
    c._steer_at(_est([300.0, 0.0]), REST, 0.0, 0.1, 0.0, 1000.0, 25.0)
    assert np.linalg.norm(_n(c, 0.1)) == pytest.approx(TILT_MAX) and c.n_cap == TILT_MAX
    assert c.stats["steer_fit"] == {"full": 1}


def _pose_at(T):
    def at(s):
        u = min(max(s / T, 0.0), 1.0)
        th = 8.0 * (10 * u ** 3 - 15 * u ** 4 + 6 * u ** 5)
        return np.array([0.0, 0.0, 30.0, 0.0, th, 0.0])
    return at


def test_the_drive_share_reads_a_fast_tilt_past_the_ceiling():
    ts = np.arange(0.0, 0.2, 0.005)
    rates = np.array([[0, 0, 0, 0, 1.0 + (abs(s - 0.01) < 1e-9), 0] for s in ts])
    slow, fast = share(_pose_at(0.2), ts, rates), share(_pose_at(0.02), np.arange(0.0, 0.02, 0.001), rates[:20])
    assert slow < 0.5 < 1.0 < fast, (slow, fast)


def test_rates_ok_refuses_on_the_drive_share(monkeypatch):
    from typing import Any

    c: Any = steer.SteerCatch.__new__(steer.SteerCatch)
    c.slid, c.xs, c.ys, c.u_after, c.aim, c.stats = None, None, None, [], None, {}
    heave = Path(30.0, 0.0).cruise(0.5)
    n = math.sin(math.radians(3.0))
    tilt = (Path(0.0, 0.0).to(0.2, (n, 0, 0)).cruise(0.5), Path(0.0, 0.0).cruise(0.5), Path(0.0, 0.0).cruise(0.5))
    assert c._rates_ok(tilt, 0.0, 0.5, heave) is True and 0 < c.stats["steer_drive_max"] < 1
    monkeypatch.setattr(steer, "share", lambda *a: 1.5)
    assert c._rates_ok(tilt, 0.0, 0.5, heave) is False
    assert c._fit(tilt, 0.0, 0.5, heave, 1.0, "full_hi") is False and c._why == "other"
    assert c.stats["steer_refuse"] == {"other:drive": 1, "full_hi:drive": 1}  # (the check that refused, by the try that asked)


@pytest.mark.parametrize("ladder", [True, False])
def test_a_lifted_hi_falls_back_through_8_only_with_the_ladder(monkeypatch, ladder):
    """TILT_HI at 12° (catching/ceiling.py) and a plan the cranks pass only to 8°: the 12° try is refused; the ladder tries 8° next,
    else it falls to the 4° ones (the ceiling screen's loss at vh 500 ψ 90: docs/catching-frontier.md §4, aim law)."""
    sin8 = math.sin(math.radians(8.0))
    monkeypatch.setattr(steer, "TILT_HI", math.sin(math.radians(12.0)))
    c = _steer(ok=lambda tilt: max(abs(tilt[0].at(s)) for s in np.arange(0, 0.2, 0.005)) <= sin8 + 1e-9)
    c.spec.hi_ladder = ladder
    c.U = (0, 0, np.array([300.0, 0.0]) / (1 + K))  # |n| ≈ 0.167 (9.6°), under 12°: asked whole
    c._steer_at(_est([300.0, 0.0]), REST, 0.0, 0.1, 0.0, 1000.0, 25.0)
    want = (sin8, "full_mid") if ladder else (TILT_MAX, "full")
    assert np.linalg.norm(_n(c, 0.1)) == pytest.approx(want[0]) and c.stats["steer_fit"] == {want[1]: 1}


def test_the_ladder_adds_nothing_at_the_default_8():
    c = _steer()
    c.spec.hi_ladder = True
    assert c._ladder(np.array([0.2, 0.0]), TILT_HI, 0.0) == []
