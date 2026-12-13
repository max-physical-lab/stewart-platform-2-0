"""The current sweep (host/analysis/currentsweep.py) and its analysis (currentfrf.py, currentplot.py): the sag gate, where the sweep stops,
the levels it takes, the restore of the drives, and the measures on signals whose answer is known."""

import argparse
import gzip
import json

import numpy as np
import pytest

from host.analysis import currentfrf, currentplot, currentsweep


def _stats(err_z: float = 0.0, leg: float = 0.0, p2p_z: float = 0.0) -> dict:
    return {"pose_err": [0, 0, err_z, 0, 0, 0], "leg_err_deg": [leg, 0, 0, 0, 0, 0], "pose_p2p": [0, 0, p2p_z, 0, 0, 0]}


def test_the_sag_gate_passes_the_limit_and_breaks_past_it():
    base = _stats()
    assert currentsweep.judge(_stats(err_z=currentsweep.ERR_MM, leg=currentsweep.LEG_DEG), base)["sag"] == []
    assert currentsweep.judge(_stats(err_z=currentsweep.ERR_MM + 0.01), base)["sag"] == ["err_mm"]
    assert currentsweep.judge(_stats(leg=currentsweep.LEG_DEG + 0.01), base)["sag"] == ["leg_deg"]
    assert currentsweep.judge(_stats(p2p_z=currentsweep.DRIFT_MM + 0.01), base)["sag"] == ["drift_mm"]


def test_a_value_that_is_not_a_number_is_a_sag():
    assert "err_mm" in currentsweep.judge(_stats(err_z=float("nan")), _stats())["sag"]
    assert "leg_deg" in currentsweep.judge(_stats(leg=float("nan")), _stats())["sag"]


@pytest.mark.parametrize("text", ["600,800", "800,800", "3100,800", "800,50"])
def test_levels_that_are_not_strictly_descending_within_range_are_refused(text):
    with pytest.raises(SystemExit, match="strictly descending"):
        currentsweep.parse_levels(text)


def test_the_levels_default_to_the_full_descent():
    assert currentsweep.parse_levels(None) == list(currentsweep.LEVELS)
    assert currentsweep.parse_levels("2000,1000") == [2000, 1000]


def _swept(monkeypatch, tmp_path, results: dict) -> tuple[str, list[int]]:
    ran: list[int] = []

    def level(c, ma, name, out, hold_s, log, moving):
        ran.append(ma)
        stats, fault = results[ma]
        return {"ma": ma, "holds": {"home": stats} if stats else {}, "motions": [], "fault": fault, "dyn_fault": None, "tape": None}

    monkeypatch.setattr(currentsweep, "level", level)
    ended = currentsweep.sweep(None, argparse.Namespace(name="x", hold=1.0), list(results), tmp_path, lambda row: None)
    return ended, ran


def test_the_sweep_ends_at_the_first_level_that_sags(monkeypatch, tmp_path):
    ended, ran = _swept(monkeypatch, tmp_path, {3000: (_stats(), None), 2000: (_stats(leg=1.0), None), 1000: (_stats(), None)})
    assert ran == [3000, 2000] and ended.startswith("sag at 2000 mA")


def test_a_fault_ends_the_sweep_and_is_not_called_a_sag(monkeypatch, tmp_path):
    ended, ran = _swept(monkeypatch, tmp_path, {3000: (_stats(), None), 2000: (None, "Refused: enable"), 1000: (_stats(), None)})
    assert ran == [3000, 2000] and ended == "stopped: fault at 2000 mA: Refused: enable"


def test_a_failed_baseline_stops_the_sweep(monkeypatch, tmp_path):
    ended, ran = _swept(monkeypatch, tmp_path, {3000: (None, "tripped"), 2000: (_stats(), None)})
    assert ran == [3000] and "baseline" in ended


class _Link:
    """A client whose `calrun` fails `fails` times over all its connections."""

    def __init__(self, fails: int):
        self.fails, self.made, self.closed, self.calls = fails, 1, 0, []

    def calrun(self, action, **kw):
        self.calls.append((action, kw))
        if self.fails:
            self.fails -= 1
            raise ConnectionError("link down")

    def frame(self, fresh=False):
        return {"host": {"power": {"state": "off"}}}  # (released: the restore has nothing to release first)

    def wait_for(self, *a):
        return True

    def close(self):
        self.closed += 1

    def connect(self):
        self.made += 1
        return self


@pytest.fixture
def released(monkeypatch):
    monkeypatch.setattr(currentsweep, "current_of", lambda c: [3000] * 6)
    monkeypatch.setattr(currentsweep.time, "sleep", lambda s: None)


def test_the_restore_ends_the_trial_and_is_retried_on_a_new_connection(released):
    link = _Link(fails=2)
    assert currentsweep.restore(link, link.connect, [3000] * 6, lambda row: None) is None
    assert link.calls == [("current", {"end": True})] * 3 and link.made == 3


def test_a_restore_that_never_lands_says_why_after_every_try(released):
    link = _Link(fails=99)
    why = currentsweep.restore(link, link.connect, [3000] * 6, lambda row: None)
    assert why == "ConnectionError: link down" and len(link.calls) == currentsweep.RESTORE_TRIES


def test_a_restore_that_reads_another_current_is_a_failure(released, monkeypatch):
    monkeypatch.setattr(currentsweep, "current_of", lambda c: [800] * 6)
    link = _Link(fails=0)
    assert "want" in (currentsweep.restore(link, link.connect, [3000] * 6, lambda row: None) or "")


def test_a_run_whose_restore_fails_exits_non_zero_and_records_it(monkeypatch, tmp_path):
    out = tmp_path / "run"
    monkeypatch.setattr(currentsweep.paths, "out_dir", lambda *a: out)
    monkeypatch.setattr(currentsweep, "pose_of", lambda name: [0.0] * 6)
    monkeypatch.setattr(currentsweep, "connect", lambda hub: None)
    monkeypatch.setattr(currentsweep, "current_of", lambda c: [3000] * 6)
    monkeypatch.setattr(currentsweep, "sweep", lambda *a: "done")
    monkeypatch.setattr(currentsweep, "restore", lambda *a: "link down")
    monkeypatch.setattr(currentsweep.signal, "signal", lambda *a: None)
    with pytest.raises(SystemExit, match="NOT ended"):
        currentsweep.run(argparse.Namespace(name="x", hub="dev", levels=None, hold=1.0, plan=False, overwrite=False))
    assert "NOT ended" in json.loads((out / "link.json").read_text())["ended"]


TAU = 0.030  # s: the delay of the synthetic drives


def _tape(path, tau: float) -> None:
    f = (0.75, 1.5, 3.0)
    with gzip.open(path, "wt") as fh:
        fh.write(json.dumps({"kind": "header"}) + "\n")
        for k in range(8000):
            t = k / 500.0
            sent = [0.02 * sum(np.sin(2 * np.pi * x * t) for x in f)] * 6
            read = [0.02 * sum(np.sin(2 * np.pi * x * (t - tau)) for x in f)] * 6
            row = {"kind": "tick", "t": t, "sent": sent, "stamp": [t + 5.0] * 6, "theta": [5.0] * 6, "read_q": read}
            fh.write(json.dumps(row) + "\n")


def test_the_response_of_a_pure_delay_is_unit_gain_and_that_delays_phase(tmp_path):
    _tape(tmp_path / "t.gz", TAU)
    cmd, read = currentfrf.resample(currentfrf.load_tape(tmp_path / "t.gz"))
    r = currentfrf.response(cmd, read)
    for x in (0.75, 1.5, 3.0):
        i = int(np.argmin(np.abs(np.array(r["f"]) - x)))
        assert r["gain"][i] == pytest.approx(1.0, abs=0.02)
        assert r["phase_deg"][i] == pytest.approx(-360.0 * x * TAU, abs=1.5)


def test_an_error_window_carries_the_torque_its_acceleration_needs(tmp_path):
    _tape(tmp_path / "t.gz", TAU)
    cmd, read = currentfrf.resample(currentfrf.load_tape(tmp_path / "t.gz"))
    model = {"M": np.eye(6) * 0.01, "g": np.zeros(6), "N": 16.0, "eta": 0.9, "j0": 0.0}
    points = currentfrf.error_points(cmd, read, model)
    peak = max(abs(0.02 * sum((2 * np.pi * x) ** 2 * np.sin(2 * np.pi * x * t) for x in (0.75, 1.5, 3.0))) for t in np.arange(0, 4, 0.002))
    assert max(p["torque_mNm"] for p in points) == pytest.approx(0.01 * peak / (0.9 * 16.0) * 1000, rel=0.05)
    assert all(p["err_deg"] > 0 for p in points)


def test_the_figures_are_drawn_from_a_report(tmp_path):
    response = {"f": [0.5, 1.0], "gain": [1.0, 0.9], "phase_deg": [-5.0, -10.0]}
    report = {
        "static": [{"ma": 3000, "leg_err_deg": 0.1, "friction_deg": 0.05}, {"ma": 1000, "leg_err_deg": 0.3, "friction_deg": None}],
        "dynamic": [{"ma": ma, "motion": "heave", "response": response, "points": [{"torque_mNm": 20.0, "err_deg": 0.1}]} for ma in (3000, 1000)],
    }
    paths = currentplot.figures(report, tmp_path)
    assert sorted(p.name for p in paths) == ["heave_error_torque.png", "heave_gain.png", "heave_phase.png", "static_error.png"]
    assert all(p.stat().st_size > 1000 for p in paths)
