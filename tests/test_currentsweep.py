"""The current sweep (host/analysis/currentsweep.py) and its analysis (currentfrf.py, currentplot.py): the sag gate, where the sweep stops,
the levels it takes, the restore of the drives, and the measures on signals whose answer is known."""

import argparse
import gzip
import json
import re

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


def _swept(monkeypatch, tmp_path, levels: list[int], outcome) -> tuple[str, list[int], list[bool]]:
    """The sweep over `levels` with `outcome(ma) -> (hold stats or None, fault, dyn_fault)` for its level runs -> (ended, ran, chirps run)."""
    ran: list[int] = []
    chirps: list[bool] = []

    def level(c, ma, name, out, hold_s, log, moving):
        ran.append(ma)
        chirps.append(moving)
        stats, fault, dyn = outcome(ma)
        return {
            "ma": ma,
            "holds": {"home": stats} if stats else {},
            "motions": [],
            "fault": fault,
            "dyn_fault": dyn if moving else None,
            "tape": None,
        }

    monkeypatch.setattr(currentsweep, "level", level)
    ended = currentsweep.sweep(None, argparse.Namespace(name="x", hold=1.0), levels, tmp_path, lambda row: None)
    return ended, ran, chirps


def test_after_the_first_sag_the_interval_to_the_last_holding_level_is_halved_twice(monkeypatch, tmp_path):
    ended, ran, _ = _swept(
        monkeypatch, tmp_path, [3000, 500, 400, 300], lambda ma: (_stats(leg=1.0 if ma < 440 else 0.0), None, None)
    )
    assert ran == [3000, 500, 400, 450, 420]  # (300 is never run)
    assert ended == "sag at 420 mA: leg_deg; holds at 450 mA"


def test_a_fault_is_bisected_like_a_sag_and_is_not_called_one(monkeypatch, tmp_path):
    ended, ran, _ = _swept(
        monkeypatch,
        tmp_path,
        [3000, 2000],
        lambda ma: (_stats(), None, None) if ma >= 2400 else (None, "Refused: enable", None),
    )
    assert ran == [3000, 2000, 2500, 2250]
    assert ended == "fault at 2250 mA: Refused: enable; holds at 2500 mA"


def test_chirps_stop_at_and_below_the_current_that_faulted_them_and_go_on_above_it(monkeypatch, tmp_path):
    def outcome(ma):
        return _stats(leg=1.0 if ma < 440 else 0.0), None, "heave: stall" if ma <= 500 else None

    ended, ran, chirps = _swept(monkeypatch, tmp_path, [3000, 600, 500, 400], outcome)
    assert ran == [3000, 600, 500, 400, 450, 420]
    assert chirps == [True, True, True, False, False, False]


def test_a_sweep_in_which_every_level_holds_says_so(monkeypatch, tmp_path):
    ended, ran, _ = _swept(monkeypatch, tmp_path, [3000, 2000], lambda ma: (_stats(), None, None))
    assert ran == [3000, 2000] and ended == "done: every level held"


def test_a_failed_baseline_stops_the_sweep(monkeypatch, tmp_path):
    ended, ran, _ = _swept(monkeypatch, tmp_path, [3000, 2000], lambda ma: (None, "tripped", None))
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

    def ask(self, *a, **kw):
        return {}  # (run()'s sense read: no ball seen)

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
    """run()'s restore is the real one: every try's calrun fails on the link, so the run records why and exits."""
    out = tmp_path / "run"
    link = _Link(fails=99)  # (no try lands: _boot's calrun raises each time)
    monkeypatch.setattr(currentsweep.paths, "out_dir", lambda *a: out)
    monkeypatch.setattr(currentsweep, "pose_of", lambda name: [0.0] * 6)
    monkeypatch.setattr(currentsweep, "connect", lambda hub: link)
    monkeypatch.setattr(currentsweep, "current_of", lambda c: [3000] * 6)
    monkeypatch.setattr(currentsweep, "sweep", lambda *a: "done")  # (the sweep itself: _swept's tests)
    monkeypatch.setattr(currentsweep.time, "sleep", lambda s: None)
    monkeypatch.setattr(currentsweep.signal, "signal", lambda *a: None)
    with pytest.raises(SystemExit, match="NOT ended"):
        currentsweep.run(argparse.Namespace(name="x", hub="dev", levels=None, hold=1.0, plan=False, overwrite=False))
    ended = json.loads((out / "link.json").read_text())["ended"]
    assert ended.startswith("done; the trial NOT ended") and "ConnectionError: link down" in ended
    assert link.calls == [("current", {"end": True})] * currentsweep.RESTORE_TRIES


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


def test_a_tape_whose_tick_time_is_null_is_refused_by_name_not_analysed(tmp_path):
    """#1382: the sweep's tapes are read by tape.read, the one reader that checks a tick's time, so a null time refuses the file and names
    the file and the tick."""
    path = tmp_path / "t.gz"
    rows: list[dict[str, object]] = [{"kind": "header"}]
    rows += [
        {"kind": "tick", "t": k / 500.0, "sent": [0.0] * 6, "stamp": [5.0] * 6, "theta": [5.0] * 6, "read_q": [0.0] * 6}
        for k in range(100)
    ]
    rows[1 + 50]["t"] = None  # tick 50 (rows[0] is the header)
    with gzip.open(path, "wt") as fh:
        fh.write("".join(json.dumps(r) + "\n" for r in rows))
    with pytest.raises(ValueError, match=rf"{re.escape(str(path))}: tick 50 has no finite time \(t=None\)"):
        currentfrf.analyse(path)


CHIRP_A = 0.05  # rad: the synthetic chirp's amplitude, every leg
MODEL = {"M": np.eye(6) * 0.01, "g": np.zeros(6), "N": 16.0, "eta": 0.9, "j0": 0.0}


def _chirp(delays: list[float]) -> dict:
    """The response of legs that each read a 0.5-6 Hz chirp `delays[i]` s late."""
    t = np.arange(15000) / currentfrf.FS  # 30 s

    def wave(at):
        return CHIRP_A * np.sin(2 * np.pi * (0.5 * at + (6.0 - 0.5) * at**2 / 60.0))

    return currentfrf.response(np.column_stack([wave(t)] * 6), np.column_stack([wave(t - d) for d in delays]))


def test_a_level_as_late_as_the_baseline_follows_the_whole_chirp():
    base = _chirp([0.030] * 6)
    got = currentfrf.limit(_chirp([0.030] * 6), base, currentsweep.TRACK_DEG, (0.5, 6.0))
    assert got["first_f"] is None and max(got["added_deg"]) < 0.02


def test_the_limit_is_where_the_worst_legs_added_error_reaches_the_threshold():
    base = _chirp([0.030] * 6)
    got = currentfrf.limit(_chirp([0.030, 0.030, 0.040, 0.030, 0.030, 0.030]), base, currentsweep.TRACK_DEG, (0.5, 6.0))
    # 2 A sin(pi f 10 ms) = 0.30 deg at A = 2.86 deg: f = 1.67 Hz, the next 0.25 Hz bin
    assert got["first_f"] == pytest.approx(1.75, abs=0.26)


def test_the_torque_at_a_frequency_is_that_accelerations():
    res = _chirp([0.030] * 6)
    want = 0.01 * CHIRP_A * (2 * np.pi * 2.0) ** 2 / (0.9 * 16.0) * 1000
    assert currentfrf.torque_at(res, MODEL, 2.0) == pytest.approx(want, rel=0.02)


def test_the_figures_are_drawn_from_a_report(tmp_path):
    row = {"motion": "heave", "f": [1.0, 6.0], "added_deg": [0.1, 0.4], "phase_deg": [-5.0, -30.0]}
    static = {"leg_deg": 0.1, "friction_deg": 0.05, "err_mm": 0.1, "drift_mm": 0.0}
    report = {
        "criterion": currentsweep.CRITERION,
        "static": [{"ma": 3000, **static}, {"ma": 1000, **static, "friction_deg": None}],
        "bands": {"heave": [0.5, 6.0]},
        "dynamic": [{"ma": ma, **row} for ma in (3000, 1000)],
    }
    paths = currentplot.figures(report, tmp_path)
    assert sorted(p.name for p in paths) == [
        "heave_added_error.png",
        "heave_lag.png",
        "static_crank.png",
        "static_plate.png",
    ]
    assert all(p.stat().st_size > 1000 for p in paths)
