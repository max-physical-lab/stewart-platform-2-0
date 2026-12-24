"""evals/scenarios.py and bench/ballrun.py: what a balance check tells the ball, and that a ball at the plate's rail is counted."""

from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest

from bench import ballrun
from control.balancer import Balancer
from evals import scenarios, servedbalance
from host.session.simtrial import lag
from host.tapes.runlog import Health, RunLog
from host.tapes.tape import TapeFile
from hw.camera import Camera
from plant.ballbody import pivot


def test_again_tells_the_target_once_more_while_the_plate_stops_the_flicked_ball() -> None:
    """A run that never told it would pass the same: the ball never comes to the rail in either."""
    told: list[tuple[float, Any]] = []

    def policy(nominal, plant, control, cone) -> Balancer:
        class Told(Balancer):
            def set_target(self, xy) -> None:
                told.append((plant.t, xy))
                super().set_target(xy)

        return Told(nominal.k, pivot(plant), cone, control, lag=lag("tennis"))

    _, log = scenarios.run(scenarios.TRANSITIONS["again"], ball="tennis", duration=1.0, policy=policy)
    (at, xy), t, r = told[-1], log["t"], np.hypot(*log["pos"].T)
    assert (at - log["t0"], xy) == (pytest.approx(0.8, abs=0.01), (0.0, 0.0))
    assert r[t < 0.5].max() < 5 < 30 < r[np.searchsorted(t, 0.8)], "the ball is on its way out when it is told"


def test_a_run_counts_the_rail_by_where_the_ball_is_on_the_plate_in_the_frames_that_saw_it(monkeypatch) -> None:
    """Held at the rail 25 mm from its target, seen in every second frame."""
    t = np.arange(0.0, 4.0, 0.01)
    x = np.interp(t, [0, 1, 2, 3, 4], [0, 0, 125, 125, 60])
    xy = np.stack([x, np.zeros_like(x)], 1)
    xy[1::2] = np.nan
    none, six = np.zeros(0), np.zeros((0, 6))
    run = RunLog(none, six, six, six, none, six, t, [None] * len(t), Health.absent())
    pose, marks = np.zeros((len(t), 6)), [(1.0, 100.0, 0.0)]
    read = ballrun.BallTape(Path("x.tape"), run, TapeFile("x.tape"), np.arange(len(t)), t, xy, pose, marks, None)
    monkeypatch.setattr(ballrun, "read_ball", lambda *_: read)
    rig = {"platform": {"center": [0.0, 0.0, 0.0], "radius": 140.0}}
    got = ballrun.analyse("x", cast(Camera, None), rig, 33.5)[0].doc["rail"]
    assert got["contacts"] == 1 and got["secs"] == pytest.approx(1.15, abs=0.05), got


@pytest.mark.parametrize("told", [True, False], ids=["put down", "an older tape"])
def test_a_served_trials_sway_is_the_held_balls_and_not_of_the_ball_being_put_down(monkeypatch, told: bool) -> None:
    """The plate sways by 1 deg at 2 Hz for 20 s, then goes to rest under the ball for 5 s: without the tape's `put_down` those 5 s count as held."""
    t = np.arange(0.0, 25.0, 0.005)
    setpoint = np.zeros((len(t), 6))
    setpoint[:, 3] = np.where(t < 20.0, np.sin(2 * np.pi * 2.0 * t), 0.0)
    none, six = np.zeros(0), np.zeros((0, 6))
    run = RunLog(t, six, setpoint, six, none, six, none, [], Health.absent())
    ball = {"off": [[0.0, 0.0, 0.0]], "secs": 20.0, "score": {"settle_s": 0.0}}
    down = [{"type": "log", "what": "put_down", "t": 20.0, "fields": {}}] if told else []
    file = TapeFile("x.tape", {"meta": {"ball": ball}}, end={"ended": "done"}, events=down)
    monkeypatch.setattr(RunLog, "read_tape", lambda _: (run, file))
    got = servedbalance.read(Path("x.tape"), 20.0)
    held = got["sway_deg"] == pytest.approx(1.0, abs=0.02) and got["sway_hz"] == pytest.approx(2.0, abs=0.05)
    assert got["ok"] and held is told, got
