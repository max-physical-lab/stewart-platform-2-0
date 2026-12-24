"""evals/randomballs.py, evals/steps.py, evals/scenarios.py and bench/ballrun.py: what a balance check tells the ball, and that a ball at the plate's
rail is counted and fails it."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from bench import ballrun
from evals import randomballs, scenarios, steps
from host.client.trials import disturbance
from host.tapes.runlog import RunLog
from hw.ball import BALLS
from hw.camera import Camera
from plant.plant import Plant


@pytest.mark.parametrize(("peak", "contacts"), [(100.0, 0), (125.0, 1)], ids=["inside", "at the rail on its way"])
def test_a_ball_that_came_to_the_rail_does_not_pass_wherever_it_ends(peak: float, contacts: int, monkeypatch) -> None:
    t = np.arange(0.0, 5.0, 0.005)
    pos = np.interp(t, [0, 1, 1.5, 2, 5], [0, 0, peak / 40, 1, 1])[:, None] * disturbance(0)  # (40 mm out)
    log = {"t": t, "pos": pos, "est_pos": np.clip(pos, -50, 50), "cone": 19.5}  # (the estimate never saw it go)
    m = {"lost": False, "peak_tilt": 1.0, "crank_a_peak": 1.0}
    monkeypatch.setattr(randomballs, "run", lambda *_, **__: (m, log))
    monkeypatch.setattr(randomballs, "rig_of", lambda: {"platform": {"radius": 140.0}})
    monkeypatch.setattr(randomballs, "from_log", lambda *_, **__: SimpleNamespace(to_dict=dict))
    got = randomballs.trial((0, "tennis", "tennis", 1, 4.0, "", "", {}))
    assert (got["score"]["settled"], got["score"]["n"]) == (1, 1)
    assert got["rail"]["contacts"] == contacts and got["passed"] == (not contacts), got["rail"]


def test_the_step_test_tells_its_points_held_and_then_hurried(monkeypatch, capsys) -> None:
    def told(control, ball, n, every, seed) -> dict[str, Any]:
        rail = {"contacts": 0, "secs": 0.0}
        return {"rail": rail, "each": [], "crank_a_peak": every, "peak_tilt": n, "lost": 0}

    monkeypatch.setattr(steps, "steps", told)
    monkeypatch.setattr("sys.argv", ["steps", "--every", "3"])
    steps.main()
    got = json.loads(capsys.readouterr().out)
    assert (got["held"]["crank_a_peak"], got["hurried"]["crank_a_peak"]) == (3.0, 0.6)


def test_again_tells_the_target_once_more_while_the_plate_stops_the_flicked_ball() -> None:
    """A run that never told it would pass the same: the ball never comes to the rail in either."""
    at: list[tuple[float, Any]] = []
    did: list[object] = []
    trial = SimpleNamespace(
        runner=SimpleNamespace(at=lambda t, f: at.append((t, f))),
        policy=SimpleNamespace(set_target=lambda xy: did.append(f"target {xy}")),
    )
    plant = SimpleNamespace(place_ball=lambda *_: None, kick=lambda v: did.append(f"kick {np.hypot(*v):.0f}"))
    scenarios._stage(trial, cast(Plant, plant), BALLS["tennis"], scenarios.TRANSITIONS["again"], 10.0)
    for t, f in sorted(at, key=lambda e: e[0]):
        did.append(t)
        f(plant)
    assert did == [10.5, "kick 300", pytest.approx(10.8), "target (0.0, 0.0)"]


def test_a_run_counts_the_rail_by_where_the_ball_is_on_the_plate_in_the_frames_that_saw_it(monkeypatch) -> None:
    """Held at the rail 25 mm from its target, seen in every second frame."""
    t = np.arange(0.0, 4.0, 0.01)
    x = np.interp(t, [0, 1, 2, 3, 4], [0, 0, 125, 125, 60])
    xy = np.stack([x, np.zeros_like(x)], 1)
    xy[1::2] = np.nan
    run = cast(RunLog, SimpleNamespace(frame_px=[None] * len(t)))
    pose, marks = np.zeros((len(t), 6)), [(1.0, 100.0, 0.0)]
    read = ballrun.BallTape(Path("x.tape"), run, SimpleNamespace(events=[]), np.arange(len(t)), t, xy, pose, marks)
    monkeypatch.setattr(ballrun, "read_ball", lambda *_: read)
    rig = {"platform": {"center": [0.0, 0.0, 0.0], "radius": 140.0}}
    got = ballrun.analyse("x", cast(Camera, None), rig, 33.5)[0].doc["rail"]
    assert got["contacts"] == 1 and got["secs"] == pytest.approx(1.15, abs=0.05), got
