"""host/holdtap.py: a level hold's per-tick record (ident/step_level.py's file) from the host's tick, and calrecord's level recorder
asks the balance trial with its record name and length. Pure: a fake host, no simulator."""

from types import SimpleNamespace

import numpy as np
import pytest

from host import calrecord, holdtap, paths
from ident.level import START, WINDOW


class Host:
    def __init__(self, est_x=None):
        self.setpoint = np.zeros(6)
        self.mode = SimpleNamespace(est=SimpleNamespace(x=est_x))
        self.n = 0

    def tick(self, t, status):
        self.n += 1
        self.setpoint = np.full(6, float(t))
        return np.zeros(6)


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
    monkeypatch.setattr(__import__("host.realmodes", fromlist=["start"]), "start", start)
    out = calrecord.start(SimpleNamespace(session=object()), "page-1", {"step": "level"})
    assert asked == {"mode": "balance", "secs": START + WINDOW + 0.2, "record": "hold_level_0"}
    assert out["record"] == "hold_level_0"
    calrecord.start(SimpleNamespace(session=object()), "page-1", {"step": "level-final"})
    assert asked["record"] == "hold_final_0"


def test_a_plan_base_other_than_home_is_refused_with_the_reason(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "calibration_path", lambda: tmp_path / "calibration.json")
    with pytest.raises(ValueError, match="only home"):
        calrecord.start(SimpleNamespace(session=object()), "p", {"step": "level", "k": 3})
