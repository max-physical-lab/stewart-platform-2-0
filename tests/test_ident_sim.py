"""ident/ on the simulated machine with a hidden truth: each estimator gets back what was injected (docs/bringup.md).

Heavy (a plant a run): go through the lane (`sh tools/lane.sh 4 uv run pytest tests/test_ident_sim.py`)."""

import numpy as np
import pytest

from core import procpool
from kin.crank import CrankIK
from hw.camera import CameraSpec
from host.cal import calibrate as C
from ident import latency, sim
from space.cores import workers

WORKERS = workers()  # the one owner (space/cores.py): SP2_WORKERS under a lane, else the idle cores up to 2
ZERO_SD = 0.02  # rad per crank (1.1°): a tilt of ~0.5–1° at home and mm-level offsets, the Monte Carlo's scale
SEEDS = (0, 1)


def zero(seed: int) -> np.ndarray:
    return np.random.default_rng(100 + seed).normal(0, ZERO_SD, 6)


def stand(args):
    seed, j, cal = args
    return sim.hold_at(sim.World(zero=zero(seed), seed=seed), C.TESTS[j], cal)


@pytest.fixture(scope="module")
def pool():
    with procpool.pool(WORKERS) as ex:
        yield ex


def test_the_vision_zero_calibrates_the_machine(pool):
    """Two stills of the plate at rest (ident/step_zero.py) → the zero error → the plate stands where it is told."""
    from ident.stills import cal_of, still_errors

    cals = {s: cal_of(still_errors(sim.World(zero=zero(s), seed=s))) for s in SEEDS}
    # the uncalibrated machine at one pose a seed (what the error does there is not in question), the calibrated one at all
    jobs = [(s, 0, None) for s in SEEDS] + [(s, j, cals[s].zero) for s in SEEDS for j in range(len(C.TESTS))]
    off = np.abs(np.array(list(pool.map(stand, jobs))) - np.array([C.TESTS[j] for _, j, _ in jobs]))
    raw, cal = off[: len(SEEDS)], off[len(SEEDS) :]
    assert (raw[:, :3].max(1) > 1.0).all() and (raw[:, 3:].max(1) > 0.3).all()  # the injected error shows without it
    assert cal[:, :3].max() < 0.5 and cal[:, 3:].max() < 0.25, (cal[:, :3].max(), cal[:, 3:].max())  # mm, deg
    assert (
        np.degrees(np.abs(np.array([zero(s) - cals[s].zero for s in SEEDS]))).max() < 0.5
    )  # a still's noise is 0.16°, their mean 0.11°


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


def test_lag_and_warmup_are_simtrials_not_evals():
    """ident/sim imports lag/WARMUP from their owner (host/session/simtrial.py), never through evals (#1748)."""
    import ast
    from pathlib import Path

    from host.session import simtrial

    tree = ast.parse(Path(sim.__file__).read_text())
    imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not any(m == "evals" or m.startswith("evals.") for m in imported)
    assert sim.WARMUP == simtrial.WARMUP == 0.3
    assert sim.lag is simtrial.lag
