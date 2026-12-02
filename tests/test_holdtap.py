"""host/session/holdtap.py: a level hold's per-tick record (ident/step_level.py's file) from the host's tick, and calrecord's level recorder
asks the balance trial with its record name and length. Pure: a fake host, no simulator."""

from types import SimpleNamespace

import numpy as np
import pytest

from host.calrun import calrecord
from host.session import holdtap
from host.session.modes import Balance
from core import paths
from host.cal.levelhold import START, WINDOW


def balance_with(est_x):
    """A Balance whose estimate is `est_x` (holdtap reads the estimate only from a Balance, the only mode that has one)."""
    b = Balance.__new__(Balance)  # (no camera or filter: only the estimate is read here)
    b.est = SimpleNamespace(x=est_x)  # pyright: ignore[reportAttributeAccessIssue] (a stand-in: holdtap reads only its .x)
    return b


class Host:
    def __init__(self, est_x=None):
        self.setpoint = np.zeros(6)
        self.mode = balance_with(est_x)
        self.n = 0

    def tick(self, t, status):
        self.n += 1
        self.setpoint = np.full(6, float(t))
        return np.zeros(6)



def _unused(*_a):
    raise AssertionError("the served hub is not used by this recording")

def test_the_hold_file_has_what_ident_reads_and_counts_from_the_release(tmp_path):
    h = Host(est_x=np.array([[1.0, 2.0, 0.0], [3.0, 4.0, 0.0]]))  # (2 axes, pos vel bias)
    tap = holdtap.HoldTap().attach(h)
    for t in (10.0, 10.005, 10.01):
        h.tick(t, None)
    tap.detach()
    out = tap.save(tmp_path / "runs" / "hold_level_0.npz", t0=10.0, trim=None)
    d = np.load(out)
    assert np.allclose(d["t"], [0.0, 0.005, 0.01]) and d["cmd"].shape == (3, 6)
    assert np.allclose(d["est_pos"], [1.0, 3.0]) and np.allclose(d["est_vel"], [2.0, 4.0])
    assert np.allclose(d["trim"], 0.0)


def test_no_estimate_yet_is_nan_not_a_guess(tmp_path):
    h = Host(est_x=None)
    tap = holdtap.HoldTap().attach(h)
    h.tick(1.0, None)
    tap.detach()
    d = np.load(tap.save(tmp_path / "h.npz", t0=1.0, trim=np.ones(6)))
    assert np.isnan(d["est_pos"]).all() and np.allclose(d["trim"], 1.0)


def test_nothing_recorded_is_refused(tmp_path):
    tap = holdtap.HoldTap().attach(Host(est_x=np.zeros((2, 3))))
    tap.detach()
    with pytest.raises(ValueError, match="no tick"):
        tap.save(tmp_path / "h.npz", t0=0.0, trim=None)


def test_the_level_recorder_asks_a_balance_trial_of_the_recipes_length(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "calibration_path", lambda: tmp_path / "calibration.json")
    asked = {}

    def start(live, page, msg):
        asked.update(msg)
    hub = calrecord.Hub(script=_unused, mode=start, tape_path=_unused)
    out = calrecord.start(SimpleNamespace(session=SimpleNamespace(runner=None)), "page-1", {"step": "level"}, hub)
    assert asked == {"mode": "balance", "secs": START + WINDOW + 0.2, "record": "hold_level_0"}
    assert out["record"] == "hold_level_0"
    calrecord.start(SimpleNamespace(session=SimpleNamespace(runner=None)), "page-1", {"step": "level-final"}, hub)
    assert asked["record"] == "hold_final_0"


def test_a_plan_base_other_than_home_is_refused_with_the_reason(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "calibration_path", lambda: tmp_path / "calibration.json")
    with pytest.raises(ValueError, match="only home"):
        calrecord.start(SimpleNamespace(session=SimpleNamespace(runner=None)), "p", {"step": "level", "k": 3})



def test_the_release_is_proposed_at_the_first_settled_tick_and_the_file_counts_from_it(tmp_path):
    h = Host(est_x=None)
    tap = holdtap.HoldTap().attach(h)
    speeds = [40.0, 30.0, 10.0, 5.0]  # mm/s: the ball still fast, then settling below 20 mm/s at the third tick
    for k, vx in enumerate(speeds):
        h.mode = balance_with(np.array([[1.0 + k, vx, 0.0], [0.0, 0.0, 0.0]]))
        h.tick(1.0 + 0.005 * k, None)
    tap.detach()
    t_rel = tap.release_time()
    assert t_rel is not None and t_rel == pytest.approx(1.01)
    d = np.load(tap.save(tmp_path / "h.npz", t0=t_rel, trim=None))
    assert d["t"][0] == pytest.approx(-0.01) and len(d["t"]) == 4


def test_no_settled_tick_means_no_release_proposal():
    h = Host(est_x=np.array([[0.0, 500.0, 0.0], [0.0, 0.0, 0.0]]))  # 500 mm/s: never settled
    tap = holdtap.HoldTap().attach(h)
    h.tick(2.0, None)
    tap.detach()
    assert tap.release_time() is None
