"""space/walkbatch.py and space/walkcover.py: a trajectory's ticks asked of the FAST wall in blocks on threads.

The contract is the cover's (space/walkcover.py module doc), not `check` pose by pose: a tick passes if its own e-check passes or a larger
certified error ball covers it. So the first refusal is never earlier than the one-pose walk's and equals it wherever that walk's refusal is
not covered by such a ball; the accepted consequences: a tick whose own e-check fails from loose bounds may pass inside a covering ball, and the
2e and 4e balls are audited (space/climbaudit.py), not proven. What these tests hold, at the pose level (Batch): (a) a trajectory that leaves
the motion space is refused at the same first sample, wherever that sample falls in a block (cuts at, before and after every block boundary),
(b) a clean one passes, and the platform ends where the one-pose walk leaves it, (c) the batch's judgement of each pose is `check`'s, pose by
pose on random poses to the workspace's edge: every stop it reports is flagged, nothing else is, and the quantities it computes are `check`'s
to the bit, (d) a disagreement found on the way out falls back to the one-pose walk, (e) the vectorised script side gives the bits of the
scalar one, and the batch walks faster than the caller (timing); at the tick level (Walk): (f) the ball measure the cover rests on is pinned to
the scalar one and to the platform's true motion, (g) rotation-heavy straight lines are first refused where the one-pose walk refuses, (h) an
exception in a walk thread propagates, it never passes the ticks of its block."""

from __future__ import annotations

import threading
import time

import numpy as np
import pytest
from hwc.motor.rate import HOST_HZ
from hwc.serve.routines import model as rmodel
from hwc.serve.routines.script import Script, offsets

from core.rig import rig_of
from host.rules.dynamics import model_for
from host.rules.scriptmath import crank_motion
from host.safety import admission
from host.safety.guard import Safety
from space import condition, errbatch, ikwalk, walkbatch, walkcover
from space.legkin import MAX_JOINT_STEP, pose_T
from space.project import ball_measure, ball_measures
from space.scene import home_pose
from space.space import FAST
from space.tracked_platform import Ball
from space.walkkern import prepass

BLOCK = 37


@pytest.fixture(scope="module")
def safety():
    return Safety(walks=True)


@pytest.fixture(autouse=True)
def small_blocks(monkeypatch):
    monkeypatch.setattr(walkbatch, "BLOCK", BLOCK)  # odd and small: many boundaries
    monkeypatch.setattr(walkcover, "SEGMENT", 4 * BLOCK + 3)
    monkeypatch.setattr(walkbatch, "MIN_POSES", 1)
    monkeypatch.setattr(walkbatch, "CANARY", 4)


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


def _batched(mover, poses, **kw) -> int | None:
    mover.reset()
    return mover.first_stop(poses, FAST, None, **kw)


def _same_end(mover, poses) -> int | None:
    """The one-pose walk's answer, and the batch's, which must leave the platform where the one-pose walk did."""
    want = _serial(mover, poses)
    state = mover.P.save()
    got = _batched(mover, poses)
    assert all(np.array_equal(a, b) for a, b in zip(mover.P.save(), state, strict=True))
    return want if got == want else pytest.fail(f"{got} != {want}")


def test_a_clean_trajectory_passes_in_both_and_leaves_the_platform_alike(safety):
    assert (
        _same_end(safety.mover, HOME + 3.0 * np.sin(np.linspace(0, 6.28, 300))[:, None] * [0, 0, 1, 0.1, 0, 0]) is None
    )


@pytest.mark.parametrize(
    "to", [[0, 0, -90, 0, 0, 0], [0, 0, 400, 0, 0, 0], [80, 0, 0, 0, 0, 0], [0, 0, 0, 0, 0, 90]]
)  # a joint stop and bound stops
def test_a_trajectory_leaving_the_space_is_refused_at_the_same_first_sample(safety, to):
    poses = _line(to, 400)
    k = _same_end(safety.mover, poses)
    assert k is not None and k > 0, "the line must leave the space somewhere after its start"
    for cut in (
        k - 1,
        k,
        k + 1,
        k + BLOCK,
        k + BLOCK + 1,
    ):  # the stop at, before and after every boundary position the cut can put it in
        assert _batched(safety.mover, poses[:cut]) == (k if cut > k else None), cut


def test_the_stop_is_the_first_one_not_a_later_blocks(safety):
    out = _line([0, 0, -90, 0, 0, 0], 400)
    k = _serial(safety.mover, out)
    assert k is not None
    poses = np.vstack([out[:k], np.repeat(out[-1:], 300, 0)])  # a refusal at k, and refusals all the way after
    assert _batched(safety.mover, poses) == _serial(safety.mover, poses) == k


def test_a_pose_the_ik_cannot_close_ends_the_walk_there(safety):
    clean = _line([0, 0, 3, 0, 0, 0], 300)
    poses = np.vstack([clean, HOME + [0, 0, 3000, 0, 0, 0], clean[:100]])
    assert _serial(safety.mover, poses) == 300
    assert _batched(safety.mover, poses) == 300


def test_a_cancel_answers_where_the_run_stopped(safety):
    assert _batched(safety.mover, _line([0, 0, 2, 0, 0, 0], 300), cancelled=lambda: True) == 0
    seen: list[float] = []
    assert _batched(safety.mover, _line([0, 0, 2, 0, 0, 0], 300), progress=seen.append) is None
    assert seen == sorted(seen) and seen[-1] == 1.0


def test_a_non_finite_pose_is_walked_pose_by_pose(safety):
    poses = _line([0, 0, 3, 0, 0, 0], 100)
    poses[60, 2] = np.nan
    with pytest.raises(ValueError):
        _batched(safety.mover, poses)
    poses[10] = HOME + [0, 0, 3000, 0, 0, 0]
    assert _batched(safety.mover, poses) == 10  # a refusal before it: the one-pose walk never reaches the NaN


@pytest.mark.parametrize("threads", ["1", "4"])
def test_the_answer_does_not_depend_on_the_threads(safety, monkeypatch, threads):
    monkeypatch.delenv("NUMBA_NUM_THREADS", raising=False)  # a job's grant would cap the threads under test
    monkeypatch.setenv("SP2_WALK_THREADS", threads)
    poses = _line([0, 0, -90, 0, 0, 0], 400)
    assert _batched(safety.mover, poses) == _serial(safety.mover, poses)


def test_no_block_shares_a_written_array_with_the_engine_or_another_block(safety):
    """The compiled loops write the certificate tables' search stack and the hull graphs' seen/stack/stamp: two threads on one array crashed the process."""
    b = walkbatch.Batch.of(safety.mover.sp)
    assert b is not None
    (c1, g1), (c2, g2) = b.scratch(), b.scratch()
    written = [*b.certs[-4:], b.graph.seen, b.graph.stack, b.graph.stamp]
    mine = [*c1[-4:], *g1[-3:], *c2[-4:], *g2[-3:]]
    for a in mine:
        assert not any(np.shares_memory(a, w) for w in written)
    for a, c in zip([*c1[-4:], *g1[-3:]], [*c2[-4:], *g2[-3:]], strict=True):
        assert not np.shares_memory(a, c)
    assert all(x is y for x, y in zip(c1[:-4], b.certs[:-4], strict=True))  # the read-only tables stay shared


def test_admission_judges_a_script_the_same_in_blocks(safety, monkeypatch):
    home = np.asarray(HOME, float)
    for label, dz, secs in (("clean", 3.0, 2.0), ("leaves", -90.0, 2.0)):
        scr = Script(label, lambda t, dz=dz, secs=secs: np.array([0, 0, dz * t / secs, 0, 0, 0.0]), secs)
        got = admission.script(safety.mover, scr, home, HOST_HZ, {})
        monkeypatch.setattr(walkbatch, "MIN_POSES", 1 << 60)  # pose by pose
        want = admission.script(safety.mover, scr, home, HOST_HZ, {})
        monkeypatch.setattr(walkbatch, "MIN_POSES", 1)
        assert got == want, label
        assert (got["bad"] is None) == (label == "clean")


def _edge_chain(sp, n: int, scale: float, seed: int) -> np.ndarray:
    """n solved poses of a smooth random trajectory of `scale` times the task box about home: the workspace's inside and edge."""
    rng = np.random.default_rng(seed)
    t = np.arange(4 * n) / (4 * n)
    cand = HOME + scale * np.array([25, 25, 25, 15, 15, 20.0]) * np.sin(
        2 * np.pi * np.outer(t, rng.uniform(1, 40, 6)) + rng.uniform(0, 6.28, 6)
    ) * rng.uniform(0.3, 1, 6)
    P = sp.platform()
    return np.array([p for p in cand if P.solve(p).ok][:n])


class _Chain:
    """A random chain of poses with its recorded states (the prepass's), and the engine's pieces to judge them by."""

    def __init__(self, sp, rows):
        n, self.sp, self.rows, self.n = len(rows), sp, rows, len(rows)
        batch = walkbatch.Batch.of(sp)
        assert batch is not None
        self.P, self.batch = sp.platform(), batch
        self.s0 = self.P.save()
        self.Q, self.RP, self.TP = np.empty((n, 6, 6)), np.empty((n, 3, 3)), np.empty((n, 3))
        ok, jump, work = np.empty(6, np.bool_), np.empty(6, np.bool_), ikwalk.scratch(self.P.depth)
        assert (
            prepass(
                self.P.args,
                rows,
                self.s0[1].copy(),
                self.s0[0].copy(),
                MAX_JOINT_STEP,
                self.P.depth,
                self.Q,
                self.RP,
                self.TP,
                ok,
                jump,
                work,
            )
            == n
        )

    def before(self, i):
        return self.s0 if i == 0 else (self.Q[i - 1].copy(), self.rows[i - 1].copy())

    def blocks(self):
        return [(a, min(a + BLOCK, self.n)) for a in range(0, self.n, BLOCK)]

    def flagged(self) -> set[int]:
        return {
            a + int(i)
            for a, b in self.blocks()
            for i in np.flatnonzero(self.batch.flags(self.rows[a:b], self.Q[a:b], self.RP[a:b], self.TP[a:b]))
        }

    def stops(self) -> dict[int, str]:
        Ps, out = self.sp.platform(), {}
        for i in range(self.n):
            Ps.restore(self.before(i))
            if (stop := self.sp.check(Ps, self.rows[i].tolist(), FAST)["stop"]) is not None:
                out[i] = stop["type"]
        return out

    def assert_the_quantities_are_checks(self) -> None:
        """Every quantity the batch computes for a pose `check` gets past the pose side, to the bit."""
        P, batch, sp, Ps = self.P, self.batch, self.sp, self.sp.platform()
        for a, b in self.blocks():
            Q, T = self.Q[a:b], (self.RP[a:b], self.TP[a:b])
            k = errbatch.kinematic(P, self.rows[a:b], Q, *T, sp.err)
            Rb, _ = batch.placement.ball_states(
                Ball(
                    P, k["qb"].reshape(-1, 6, 6), (k["Tb"][0].reshape(-1, 3, 3), k["Tb"][1].reshape(-1, 3)), None, None
                )
            )
            Rs, ts = batch.placement.ball_states(Ball(P, Q, T, None, None))
            s = condition.sigma(P, Q, T, P.legs.forward(Q))
            for j in range(a, b, 5):
                Ps.restore(self.before(j))
                r = sp.check(Ps, self.rows[j].tolist(), FAST)
                if r.get("dq") is None:
                    continue
                assert np.array_equal(r["dq"], k["dq"][j - a]) and np.array_equal(r["ratio"], k["ratio"][j - a])
                assert np.array_equal(
                    batch.placement.ball_states(r["ball"])[0], Rb.reshape(b - a, 27, *Rb.shape[1:])[j - a]
                )
                Ps.restore(self.before(j))
                rep = Ps.solve(self.rows[j])
                st = batch.placement.pose_state(rep)
                assert np.array_equal(st.R, Rs[j - a]) and np.array_equal(st.t, ts[j - a])
                assert float(condition.sigma(Ps, rep.q, rep.Tp, rep.bodies)) == s[j - a]


@pytest.mark.parametrize(("scale", "seed"), [(1.0, 1), (1.6, 2), (2.2, 3)])
def test_the_batch_judges_every_pose_as_check_does_and_computes_what_it_computes(safety, scale, seed):
    chain = _Chain(safety.mover.sp, _edge_chain(safety.mover.sp, 700, scale, seed))
    flagged, stops = chain.flagged(), chain.stops()
    assert set(stops) <= flagged, "a pose check stops that the batch passes"
    assert flagged == set(stops), (
        "the batch flags a pose check passes (allowed, but then the exact-judgement claim is moot here)"
    )
    chain.assert_the_quantities_are_checks()
    assert bool(stops) == (scale >= 1.6), "the edge scales reach stops, the inside none: else this says nothing"
    assert scale < 2.2 or len(set(stops.values())) >= 2, set(
        stops.values()
    )  # the farthest scale stops on more than one kind of wall


def test_a_disagreement_found_on_the_way_out_falls_back_to_the_one_pose_walk(safety, monkeypatch):
    poses = _line([0, 0, -90, 0, 0, 0], 400)
    k = _serial(safety.mover, poses)
    monkeypatch.setattr(
        walkbatch.Batch, "flags", lambda self, pose, q, Rp, tp: np.zeros(len(pose), np.bool_)
    )  # a batch that passes everything
    monkeypatch.setattr(walkbatch, "CANARY", 400)
    with pytest.warns(RuntimeWarning, match="disagreed"):
        assert _batched(safety.mover, poses) == k


def _walk(safety, poses) -> tuple[walkcover.Walk, int | None]:
    mover = safety.mover
    mover.reset()
    w = walkcover.Walk(mover.sp, mover.P, np.asarray(poses, float), lambda: False, None)
    return w, w.run()


@pytest.mark.parametrize("seed", range(12))
def test_a_plan_cuts_the_ticks_into_spans_every_tick_of_which_is_in_its_centres_ball(seed):
    rng = np.random.default_rng(seed)
    Y = HOME + np.cumsum(rng.normal(0, rng.choice([0.01, 0.1, 1.0]), (600, 6)) * [1, 1, 1, 0.3, 0.3, 0.3], 0)
    R = float(rng.uniform(0.5, 6.0))
    lo, hi = int(rng.integers(0, 50)), int(rng.integers(300, 600))
    spans = walkcover.plan(Y, 150.0, lo, hi, R)
    assert spans[0][0] == lo and spans[-1][2] == hi
    assert all(a[2] == b[0] for a, b in zip(spans, spans[1:], strict=False)), "the spans partition the ticks"
    for i, c, j in spans:
        assert i <= c < j
        assert max(ball_measure(y - Y[c], 150.0) for y in Y[i:j]) <= R


def _smooth(n: int, amp: float) -> np.ndarray:
    t = np.linspace(0, 1, n)
    return HOME + amp * np.sin(2 * np.pi * np.outer(t, [3, 5, 2, 4, 3, 2]) + [0, 1, 2, 3, 4, 5]) * [
        1,
        1,
        1,
        0.3,
        0.3,
        0.3,
    ]


def test_every_tick_the_walk_covers_is_in_its_checkpoints_certified_ball(safety):
    poses = _smooth(2500, 4.0)
    w, got = _walk(safety, poses)
    e, rho = w.e, w.rho
    assert got is None and w.covered
    assert sum(j - i for _, i, _, j in w.covered) > 0.9 * len(poses), (
        "a mid-workspace trajectory is covered by the balls above e"
    )
    for level, i, c, j in w.covered:
        assert (
            walkcover.COVER * max(ball_measure(y - poses[c], rho) for y in poses[i:j]) <= (2**level - 1) * e
        )  # m(y − c) ≤ E − e, by the scalar measure
        batch = w.batches[level]
        assert batch is not None and not batch.stops(w.P, poses[c], w.run_.before(c)), (
            "the checkpoint passes `check` at its own ball"
        )
    assert _serial(safety.mover, poses) is None  # (and the one-pose walk agrees on this trajectory)


def test_near_the_wall_the_walk_falls_back_to_the_ticks_and_refuses_where_the_one_pose_walk_does(safety):
    poses = _line([0, 0, -90, 0, 0, 0], 3000)
    k = _serial(safety.mover, poses)
    w, got = _walk(safety, poses)
    assert k is not None and got == k
    assert w.tally["alone"] > 0, "the ticks the balls above e do not cover are asked with e"
    assert w.tally["covered"][2] + w.tally["covered"][1] > 0, "and the ones far from the wall are covered"


def _routine() -> rmodel.Routine:
    t = np.arange(400) * 0.01
    off = np.column_stack(
        [
            4 * np.sin(2 * np.pi * 0.7 * t),
            3 * np.sin(2 * np.pi * 1.3 * t),
            2 * np.sin(2 * np.pi * 0.5 * t),
            1.5 * np.sin(2 * np.pi * 2 * t),
            0 * t,
            0.5 * t / 4,
        ]
    )
    off[0] = 0
    return rmodel.from_offsets(off, 10_000)


def test_the_vectorised_script_side_is_the_scalar_one_bit_for_bit(safety):
    scr = _routine().script()
    ts = np.minimum(np.arange(int(round(scr.duration * HOST_HZ * 8)) + 1) / (HOST_HZ * 8), scr.duration)
    assert np.array_equal(offsets(scr, ts), np.array([scr.trajectory(float(t)) for t in ts]))
    dyn = model_for(rig_of())
    home = np.asarray(HOME, float)
    assert crank_motion(scr, home, HOST_HZ, dyn.crank_q, dyn.crank_many) == crank_motion(
        scr, home, HOST_HZ, dyn.crank_q
    )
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


@pytest.mark.timing
def test_the_batch_walks_faster_than_the_caller(safety, monkeypatch):
    monkeypatch.setattr(walkbatch, "BLOCK", 64)
    poses = HOME + np.outer(np.sin(np.linspace(0, 40, 4000)), [3, 3, 3, 1, 1, 1]) * np.linspace(0.2, 1, 4000)[:, None]
    t = time.perf_counter()
    assert _serial(safety.mover, poses) is None
    serial = time.perf_counter() - t
    _batched(safety.mover, poses[:300])  # (the kernels loaded)
    t = time.perf_counter()
    assert _batched(safety.mover, poses) is None
    assert (
        time.perf_counter() - t < 0.8 * serial
    )  # one thread alone is ~0.65 of it; the threads the machine has idle take the rest


def test_the_vector_measure_is_the_scalar_one_row_by_row_and_the_unit_is_mm_per_rad_of_degrees():
    """#444: the cover rests on `ball_measures` (m = |Δxyz| + ρ·Σ|Δangle|, the angles in degrees, ρ in mm/rad); `ball_measure` is the scalar one."""
    rng = np.random.default_rng(0)
    D = np.column_stack(
        [rng.normal(0, 20, (500, 3)), rng.uniform(-400, 400, (500, 3))]
    )  # steps with large rotations, past ±180° (an angle's wrap)
    for rho in (1.0, 150.0, 777.7):
        got = ball_measures(D, rho)
        assert got == pytest.approx([ball_measure(d, rho) for d in D], rel=1e-12)
    assert ball_measure([3, 4, 0, 90, 0, 0], 150.0) == pytest.approx(5 + 150 * np.pi / 2, rel=1e-12)
    assert ball_measure([0, 0, 0, -90, 45, 0], 100.0) == pytest.approx(100 * 1.5 * np.pi / 2, rel=1e-12)


def _rotation_angle(Ra: np.ndarray, Rb: np.ndarray) -> float:
    """The angle (rad) of the rotation taking Rb to Ra: arccos((tr(Ra·Rbᵀ) − 1)/2), from the matrices alone."""
    return float(np.arccos(np.clip((np.trace(Ra @ Rb.T) - 1) / 2, -1.0, 1.0)))


def test_the_measure_bounds_how_far_a_step_moves_the_platform_and_is_exact_for_one_axis():
    """#444: m(y − c), the vector measure the cover plans with, ≥ |Δc| + ρ·(the rotation angle from c's rotation to y's, from the pose matrices: space/legkin.py pose_T), so a ball of
    radius E − e in m has every point of y's e-ball inside the E ball; and for a step of one Euler angle the two are the same number."""
    rho, center = 150.0, np.asarray(rig_of()["platform"]["center"], float)
    rng = np.random.default_rng(1)

    def true_measure(c, y) -> float:
        return float(np.linalg.norm(y[:3] - c[:3])) + rho * _rotation_angle(pose_T(y, center)[0], pose_T(c, center)[0])

    for _ in range(400):
        c = np.concatenate([rng.normal(0, 10, 3), rng.uniform(-180, 180, 3)])
        y = np.concatenate(
            [c[:3] + rng.normal(0, 10, 3), rng.uniform(-180, 180, 3)]
        )  # large rotations, the angles apart by up to 360°
        assert true_measure(c, y) <= ball_measures((y - c)[None], rho)[0] * (1 + 1e-9) + 1e-9
    for _ in range(400):
        c = np.concatenate([rng.normal(0, 10, 3), rng.uniform(-80, 80, 3)])
        y = c.copy()
        axis = int(rng.integers(3, 6))
        y[axis] += rng.uniform(-170, 170)
        assert ball_measures((y - c)[None], rho)[0] == pytest.approx(true_measure(c, y), rel=1e-9, abs=1e-9), axis


def _rotation_lines(seed: int, count: int, n: int) -> list[np.ndarray]:
    """Straight lines from home, mostly turning: the direction [0.05·N(3), N(3)] normalised, its length the scale [20, 20, 20, 25, 25, 40]·U(0.5, 2.5)."""
    rng = np.random.default_rng(seed)
    lines = []
    for _ in range(count):
        d = np.concatenate([0.05 * rng.normal(size=3), rng.normal(size=3)])
        d /= np.linalg.norm(d)
        lines.append(_line(list(d * np.array([20, 20, 20, 25, 25, 40.0]) * rng.uniform(0.5, 2.5)), n))
    return lines


def test_rotation_heavy_lines_are_first_refused_where_the_one_pose_walk_refuses(safety):
    """#444: the walk's cover is read through m; a wrong weight on the angles covers rotation-heavy ticks no certified ball covers (×0.2 passed
    ticks the one-pose walk refuses: first refusals 1661 against 1643). Of 20 such lines, the ones whose end the wall refuses (the only ones
    where a tick passed by mistake shows: a line the one-pose walk passes entirely cannot be passed wrongly), three, walked by both: that
    line, the one that shows the ×0.2 weight too at the default block length (2445 against 2400), and one refused early."""
    mover, lines = safety.mover, []
    for poses in _rotation_lines(3, 20, 3000):
        mover.reset()
        if mover.check(poses[-1], FAST) is not None:
            lines.append(poses)
    assert len(lines) >= 8, (
        "the lines must leave the space somewhere: else this says nothing about where the cover stops"
    )
    for k in (2, 4, 7):
        want = _serial(mover, lines[k])
        assert want is not None and _batched(mover, lines[k]) == want, k


class _Boom(Exception):
    pass


@pytest.mark.parametrize(
    "level", range(walkcover.LADDER + 1)
)  # 0: the ticks asked with e (a block of them); above: the checkpoints of the 2e, 4e… balls
def test_an_exception_in_a_walk_thread_propagates_and_never_passes_the_block(safety, monkeypatch, level):
    """#445: a block that raises on a worker thread ends the walk with that exception; it is not a block of passed ticks, and the walk is not
    redone as if it had disagreed. The platform ends where it began."""
    mover = safety.mover
    poses = _line(
        [0, 0, -90, 0, 0, 0], 3000
    )  # far from the wall the large balls cover it, nearer the small ones, at the wall its ticks are asked alone
    _batched(
        mover, poses[:300]
    )  # (the kernels loaded, and every batch's first block with them: later blocks go to the threads)
    w = walkcover.Walk(mover.sp, mover.P, np.asarray(poses, float), lambda: False, None)
    target, real, seen = w.batches[level], walkbatch.Batch.flags, []

    def flags(self, *a):
        if self is target and threading.current_thread() is not threading.main_thread():
            seen.append(1)
            raise _Boom(f"level {level}")
        return real(self, *a)

    monkeypatch.setattr(walkbatch.Batch, "flags", flags)
    mover.reset()
    state = mover.P.save()
    with pytest.raises(_Boom):
        mover.first_stop(poses, FAST, None)
    assert seen, "a worker thread asked this level's batch: else the test says nothing about the threads"
    assert all(np.array_equal(a, b) for a, b in zip(mover.P.save(), state, strict=True))
