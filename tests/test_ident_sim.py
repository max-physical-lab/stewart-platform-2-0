"""ident/ on the simulated machine with a hidden truth: each estimator gets back what was injected (docs/bringup.md).

Heavy (a plant a run): go through the lane (`sh tools/lane.sh 4 uv run pytest tests/test_ident_sim.py`)."""

import numpy as np
import pytest

from core import procpool
from kin.crank import CrankIK
from hw.camera import CameraSpec
from host.cal import calibrate as C
from ident import latency, sim
from host.cal import levelhold as level
from space.cores import workers

WORKERS = workers()  # the one owner (space/cores.py): SP2_WORKERS under a lane, else the idle cores up to 2
ZERO_SD = 0.02  # rad per crank (1.1°): a tilt of ~0.5–1° at home and mm-level offsets, the Monte Carlo's scale
SEEDS = (0, 1)


def zero(seed: int) -> np.ndarray:
    return np.random.default_rng(100 + seed).normal(0, ZERO_SD, 6)


def hold(args):
    seed, k = args
    log = sim.balance_at(sim.World(ball=level.BALL, zero=zero(seed), seed=seed), C.BASES[k], C.HOLD_S + 0.2)
    return level.equilibrium(log["t"], log["cmd"], log["est_pos"], log["est_vel"])


def stand(args):
    seed, j, cal = args
    return sim.hold_at(sim.World(zero=zero(seed), seed=seed), C.TESTS[j], cal)


@pytest.fixture(scope="module")
def pool():
    with procpool.pool(WORKERS) as ex:
        yield ex


@pytest.mark.slow  # 200 s in CI run 46650451303
def test_balance_holds_calibrate_the_machine(pool, rig_json):
    """Seven Balance holds (≈ 2 s each after the release) → the zero error → the plate stands where it is told."""
    ik = CrankIK(rig_json)
    eqs = list(pool.map(hold, [(s, k) for s in SEEDS for k in range(len(C.BASES))]))
    cals = {}
    for i, s in enumerate(SEEDS):
        got = eqs[i * len(C.BASES) : (i + 1) * len(C.BASES)]
        assert all(e is not None for e in got), "a ball was not held"
        cals[s] = C.solve(ik, got)
    jobs = [(s, j, None) for s in SEEDS for j in range(len(C.TESTS))] + [(s, j, cals[s].zero) for s in SEEDS for j in range(len(C.TESTS))]
    stands = np.array(list(pool.map(stand, jobs)))
    want = np.array([C.TESTS[j] for s in SEEDS for j in range(len(C.TESTS))] * 2)
    raw, cal = np.abs(stands - want)[: len(want) // 2], np.abs(stands - want)[len(want) // 2 :]
    assert raw[:, :3].max() > 1.0 and raw[:, 3:].max() > 0.3  # the injected error shows without it
    assert cal[:, :3].max() < 1.2 and cal[:, 3:].max() < 0.12, (cal[:, :3].max(), cal[:, 3:].max())  # mm, deg
    assert np.sqrt((cal[:, 3:] ** 2).mean()) < 0.05


STAMP_LAG = 0.5e-3  # s: a read's stamp after the drive's sample, at most (the reply's serve and its CAN frame)


@pytest.mark.parametrize("lat", [0.012, 0.037])
def test_the_camera_latency_is_recovered(lat, rig_json):
    w = sim.World(zero=zero(5), camera=CameraSpec(latency=lat), seed=3)
    run, marks, cam = sim.shake(w, 5.0)
    r = latency.estimate(run, CrankIK(rig_json), cam, marks)
    # τ on the reads' clock: a read is stamped when its reply is in, after the drive sampled it (the C firmware on the buses:
    # 0.31–0.50 ms, median 0.37, measured 11-30), the clock the host lines frames up on; 0.2 ms of the estimate's own
    assert -(STAMP_LAG + 2e-4) < r["tau"] - lat < 2e-4, r  # (a 120 fps frame is 8.3 ms)


def plan_holds(seed):
    from dataclasses import replace

    from ident.record import job

    w = sim.World(zero=zero(seed), seed=seed)
    return [job(("hold", k, replace(w, seed=w.seed + 1000 * (k + 1)), None)) for k in range(len(C.PLAN))]


@pytest.mark.slow  # 353 s in CI run 46650451303
def test_the_default_plan_through_the_driver_leaves_the_crank_zero_error_under_half_the_catch_tolerance(pool, rig_json):
    """ident/record.py's holds (a seed per hold) over the 14 distinct bases of `PLAN`, 4 hidden zero errors: per-crank rms
    (measured over 12 worlds: 14 holds 0.060°, 7 holds 0.072°, 5 holds 0.115°; Catch's pingpong tolerance 0.25°)."""
    ik = CrankIK(rig_json)
    seeds = range(10, 14)
    err = []
    for s, eqs in zip(seeds, pool.map(plan_holds, seeds), strict=True):
        assert all(e is not None for e in eqs), "a ball was not held"
        err.append(np.degrees(zero(s) - C.solve(ik, eqs).zero))
    assert np.sqrt(np.mean(np.square(err))) < 0.12, np.round(err, 3)


def test_the_plan_and_the_camera_poses_are_inside_the_certified_motion_space():
    """The host certifies a pose before commanding it: a base or a camera pose outside the space (with its error ball) would be
    refused on the machine, whatever the sim does."""
    from space.runtime import Space

    sp = Space()
    stops = []
    for p in (*C.PLAN, *C.CAM_POSES):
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
