"""A routine's predicted tracking error (host/routines/predict.py), made in the simulator's child process."""

import pytest

from host.client import prediction
from host.routines import predict
from host.session.simulate import Simulator


def test_a_routines_tracking_error_is_predicted_per_segment_and_grows_with_its_speed():
    sim = Simulator(runs=predict.SIM_RUNS)

    def asked(move: float) -> dict:
        points = [{"x": 12, "move": move, "dwell": 0.3}, {"x": -12, "move": move, "dwell": 0.3}]
        return predict.post(sim, {"predict": {"gen": "waypoints", "params": {"points": points}}})

    try:
        slow, fast = asked(1.6), asked(0.6)
        assert [s["s"] for s in slow["segments"]] == [[0.0, 1.9], [1.9, 3.8]] and slow["k"] == 1.0
        assert slow["track_mm"]["max"] == max(s["track_mm_max"] for s in slow["segments"])
        assert 0 < slow["track_mm"]["max"] < fast["track_mm"]["max"]
        with pytest.raises(ValueError, match="predict"):
            predict.post(sim, {"predict": {"gen": "waypoints"}})
    finally:
        sim.close()


def test_the_real_machines_hub_answers_the_same_prediction_with_its_allowance():
    points = [{"x": 12, "move": 0.8, "dwell": 0.3}]
    ask = {"predict": {"gen": "waypoints", "params": {"points": points}}}
    twin, real = Simulator(runs=predict.SIM_RUNS), predict.simulator(True)
    try:
        a, b = predict.post(twin, ask), predict.post(real, ask)
    finally:
        twin.close()
        real.close()
    assert "allow_mm" not in a and b["allow_mm"] == predict.REAL_ALLOW_MM
    assert b["track_mm"] == a["track_mm"]


# (waypoint offsets mm, move s, the worst error mm its recorded run read on the emulator): the two tour routines the twin predicts low
RECORDED_LOW = [
    ([(15, -9, -10.5), (-13.5, 13, -8.5), (-4.5, 16, 11), (14, -4.5, 4)], 0.8, 1.146),
    ([(5, 13, 11.5), (5, 5, -8.5), (-4, 16, -0.5), (6.5, 9.5, 7)], 0.5, 0.901),
]


def test_the_margin_still_covers_the_recorded_runs_the_twin_predicts_low():
    sim = Simulator(runs=predict.SIM_RUNS)
    try:
        for poses, move, recorded in RECORDED_LOW:
            points = [{"x": x, "y": y, "z": z, "move": move, "dwell": 0.4} for x, y, z in poses]
            got = predict.post(sim, {"predict": {"gen": "waypoints", "params": {"points": points}}})
            assert got["track_mm"]["max"] * prediction.MARGIN >= recorded
    finally:
        sim.close()
