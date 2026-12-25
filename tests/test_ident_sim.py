"""ident/ on the simulated machine with a hidden truth: each estimator gets back what was injected (docs/bringup.md).

Heavy (a plant a run): go through the lane (`sh tools/lane.sh 4 uv run pytest tests/test_ident_sim.py`)."""

import numpy as np
import pytest

from kin.crank import CrankIK
from hw.camera import CameraSpec
from host.cal import calibrate as C
from ident import latency, sim

ZERO_SD = 0.02  # rad per crank (1.1°): a tilt of ~0.5–1° at home and mm-level offsets, the Monte Carlo's scale


def zero(seed: int) -> np.ndarray:
    return np.random.default_rng(100 + seed).normal(0, ZERO_SD, 6)


STAMP_LAG = 0.5e-3  # s: a read's stamp after the drive's sample, at most (the reply's serve and its CAN frame)


@pytest.mark.parametrize("lat", [0.012, 0.037])
def test_the_camera_latency_is_recovered(lat, rig_json):
    w = sim.World(zero=zero(5), camera=CameraSpec(latency=lat), seed=3)
    run, marks, cam = sim.shake(w, 5.0)
    r = latency.estimate(run, CrankIK(rig_json), cam, marks)
    # τ on the reads' clock: a read is stamped when its reply is in, after the drive sampled it (the C firmware on the buses:
    # 0.31–0.50 ms, median 0.37, measured 11-30), the clock the host lines frames up on; 0.2 ms of the estimate's own
    assert -(STAMP_LAG + 2e-4) < r["tau"] - lat < 2e-4, r  # (a 120 fps frame is 8.3 ms)


def test_the_camera_poses_are_inside_the_certified_motion_space():
    """The host certifies a pose before commanding it: a camera pose outside the space (with its error ball) would be
    refused on the machine, whatever the sim does."""
    from space.runtime import Space

    sp = Space()
    stops = []
    for p in C.CAM_POSES:
        sp.reset()
        stops.append(sp.check(p))
    assert not any(stops), [str(x)[:100] for x in stops if x]


def test_chain_delay_reads_the_whole_run_of_its_machine(monkeypatch):
    """chain_delay matches each leg's F5 targets from the run's start: its machine keeps every record (a bounded deque drops
    the start of a stream past ~6 s, and the matching then pairs the early ticks with the last F5 silently)."""
    from collections import deque

    seen = []
    real = sim.run_stream

    def spy(*a, **k):
        out = real(*a, **k)
        seen.append(out[3].log)
        return out

    monkeypatch.setattr(sim, "run_stream", spy)
    sim.chain_delay.__wrapped__(seed=7, seconds=1.0)  # the uncached function
    assert len(seen) == 1 and not isinstance(seen[0], deque) and isinstance(seen[0], list)
