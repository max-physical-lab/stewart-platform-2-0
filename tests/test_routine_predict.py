"""A routine's predicted tracking error (host/routines/predict.py), made in the simulator's child process."""

import pytest

from host.routines import predict
from host.session.simulate import Simulator


def test_a_routines_tracking_error_is_predicted_per_segment_and_grows_with_its_speed():
    sim = Simulator(runs=predict.RUNS)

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
