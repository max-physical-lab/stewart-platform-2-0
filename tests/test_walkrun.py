"""space/walkrun.py: a trajectory's samples asked of the FAST wall on several processes answer what the one-process walk answers.

(a) a trajectory that leaves the motion space is refused at the same first sample, wherever that sample falls in a chunk (a cut at, before and
    after every chunk boundary), (b) a clean one passes, (c) the vectorised script side (`many`, `reach_many`) gives the bits of the scalar one,
    and the pool's walk is faster than the one-process walk (timing)."""

from __future__ import annotations

import time

import numpy as np
import pytest

from host.base.rate import HOST_HZ
from host.rules.dynamics import model_for
from host.rules.scriptmath import Script, crank_motion, offsets
from host.routines import model as rmodel
from host.safety import admission
from host.safety.guard import Safety
from core.rig import rig_of
from space import walkrun
from space.scene import home_pose
from space.space import FAST

pytestmark = pytest.mark.usefixtures("pool")


@pytest.fixture(scope="module")
def safety():
    return Safety(walks=True)


@pytest.fixture(scope="module")
def pool(safety):
    p = walkrun.WalkPool(safety.srv.signature, 2)
    walkrun.settle(p)
    yield p
    p.close()


@pytest.fixture(autouse=True)
def small_chunks(monkeypatch):
    monkeypatch.setattr(walkrun, "CHUNK", 37)  # odd and small: many boundaries
    monkeypatch.setattr(walkrun, "MIN_POSES", 1)


HOME = home_pose()


def _line(to: list[float], n: int) -> np.ndarray:
    """From home straight by `to` (mm, deg) in n poses."""
    return HOME + np.outer(np.linspace(0, 1, n), to)


def _serial(mover, poses) -> int | None:
    mover.reset()
    for i, p in enumerate(poses):
        if mover.check(p, FAST) is not None:
            return i
    return None


def _pooled(safety, pool, poses, **kw) -> int | None:
    safety.mover.reset()
    return pool.first_stop(safety.mover.srv.space.platform, poses, **kw)


def test_a_clean_trajectory_passes_in_both(safety, pool):
    poses = HOME + 3.0 * np.sin(np.linspace(0, 6.28, 300))[:, None] * [0, 0, 1, 0.1, 0, 0]
    assert _serial(safety.mover, poses) is None
    assert _pooled(safety, pool, poses) is None


@pytest.mark.parametrize("to", [[0, 0, -90, 0, 0, 0], [0, 0, 400, 0, 0, 0], [80, 0, 0, 0, 0, 0], [0, 0, 0, 0, 0, 90]])  # a joint stop and bound stops
def test_a_trajectory_leaving_the_space_is_refused_at_the_same_first_sample(safety, pool, to):
    poses = _line(to, 400)
    k = _serial(safety.mover, poses)
    assert k is not None and k > 0, "the line must leave the space somewhere after its start"
    assert _pooled(safety, pool, poses) == k
    for cut in (k - 1, k, k + 1, k + 37, k + 38):  # the stop at, before and after every boundary position the cut can put it in
        part = poses[:cut]
        assert _pooled(safety, pool, part) == (k if cut > k else None), cut


def test_the_stop_is_the_first_one_not_a_later_chunks(safety, pool):
    out = _line([0, 0, -90, 0, 0, 0], 400)
    k = _serial(safety.mover, out)
    assert k is not None
    poses = np.vstack([out[:k], np.repeat(out[-1:], 300, 0)])  # a refusal at k, and refusals all the way after
    assert _pooled(safety, pool, poses) == _serial(safety.mover, poses) == k


def test_a_pose_the_ik_cannot_close_ends_the_walk_there(safety, pool):
    clean = _line([0, 0, 3, 0, 0, 0], 300)
    poses = np.vstack([clean, HOME + [0, 0, 3000, 0, 0, 0], clean[:100]])  # the prepass cannot solve pose 300: its chunk and none after are asked
    assert _serial(safety.mover, poses) == 300
    assert _pooled(safety, pool, poses) == 300


def test_a_cancel_answers_where_the_run_stopped(safety, pool):
    got = _pooled(safety, pool, _line([0, 0, 2, 0, 0, 0], 300), cancelled=lambda: True)
    assert got is not None and got % walkrun.CHUNK == 0


def test_admission_judges_a_script_the_same_with_the_pool(safety, pool, monkeypatch):
    monkeypatch.setattr(walkrun, "MIN_POSES", 1500)  # admission's own threshold: this script is ~1600 samples
    home = np.asarray(HOME, float)
    for label, dz, secs in (("clean", 3.0, 2.0), ("leaves", -90.0, 2.0)):
        scr = Script(label, lambda t, dz=dz, secs=secs: np.array([0, 0, dz * t / secs, 0, 0, 0.0]), secs)
        want = admission.script(safety.mover, scr, home, HOST_HZ, {})
        got = admission.script(safety.mover, scr, home, HOST_HZ, {}, pool=pool)
        assert got == want, label
        assert (got["bad"] is None) == (label == "clean")


def _routine() -> rmodel.Routine:
    t = np.arange(400) * 0.01
    off = np.column_stack(
        [4 * np.sin(2 * np.pi * 0.7 * t), 3 * np.sin(2 * np.pi * 1.3 * t), 2 * np.sin(2 * np.pi * 0.5 * t), 1.5 * np.sin(2 * np.pi * 2 * t), 0 * t, 0.5 * t / 4]
    )
    off[0] = 0
    return rmodel.from_offsets(off, 10_000)


def test_the_vectorised_script_side_is_the_scalar_one_bit_for_bit(safety):
    scr = _routine().script()
    ts = np.minimum(np.arange(int(round(scr.duration * HOST_HZ * 8)) + 1) / (HOST_HZ * 8), scr.duration)
    assert np.array_equal(offsets(scr, ts), np.array([scr.trajectory(float(t)) for t in ts]))
    dyn = model_for(rig_of())
    home = np.asarray(HOME, float)
    assert crank_motion(scr, home, HOST_HZ, dyn.crank_q, dyn.crank_many) == crank_motion(scr, home, HOST_HZ, dyn.crank_q)
    times, poses = admission.trajectory(scr, home, HOST_HZ)
    seen, want_t, want_p = set(), [], []
    for i in range(int(scr.duration * HOST_HZ) + 1):  # the sample-by-sample loop admission.trajectory was
        pose = home + scr.trajectory(i / HOST_HZ)
        if (key := tuple(np.round(pose / admission.QUANT).astype(int))) not in seen:
            seen.add(key)
            want_t.append(i / HOST_HZ)
            want_p.append(pose)
    assert times == want_t and np.array_equal(poses, want_p)
    q, ok = dyn.ik.reach_many(home + offsets(scr, ts[:50]))
    for pose, qi, oki in zip(home + offsets(scr, ts[:50]), q, ok, strict=True):
        q1, ok1 = dyn.ik.reach(pose)
        assert np.array_equal(qi, q1, equal_nan=True) and np.array_equal(oki, ok1)


def test_the_certify_worker_walks_a_long_routine_on_its_pool(safety, monkeypatch):
    """A certify worker is a daemonic process: it must still be able to start the children (space/walkrun.py), and its answer is the in-process one."""
    from host.base.worker import Worker
    from host.routines import compile as routine_compile

    monkeypatch.setenv("SP2_WALK_PROCS", "2")
    params = {
        "components": [
            {"axis": "x", "amp": 6.0, "f0": 0.5, "f1": 3.0, "law": "log", "phase": 0.0},
            {"axis": "pitch", "amp": 4.0, "f0": 0.7, "f1": 3.0, "law": "log", "phase": 90.0},
        ],
        "secs": 3.0,
        "ramp": 1.0,
    }
    w = Worker("host.served.certjobs:Walks", safety.srv.signature)
    try:
        got = w.call("routine_compile", "sweep", params, list(HOME), HOST_HZ).result(timeout=300)["check"]
    finally:
        w.close()
    scr = routine_compile.compile_routine("sweep", params).routine.script()
    assert len(admission.trajectory(scr, np.asarray(HOME, float), HOST_HZ)[1]) >= 1500, "long enough for the worker to use its pool"
    assert got == admission.script(safety.mover, scr, np.asarray(HOME, float), HOST_HZ, {})


@pytest.mark.timing
def test_the_pool_walks_faster_than_the_caller(safety, pool, monkeypatch):
    monkeypatch.setattr(walkrun, "CHUNK", 128)
    poses = HOME + np.outer(np.sin(np.linspace(0, 40, 4000)), [3, 3, 3, 1, 1, 1]) * np.linspace(0.2, 1, 4000)[:, None]
    t = time.perf_counter()
    assert _serial(safety.mover, poses) is None
    serial = time.perf_counter() - t
    t = time.perf_counter()
    assert _pooled(safety, pool, poses) is None
    assert time.perf_counter() - t < 0.8 * serial  # two children: ~0.5 of it, the hand-off and a loaded machine take the rest
