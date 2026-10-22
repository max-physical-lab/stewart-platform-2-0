"""design/method/evaluator.py: the design a key names (key_design), every task
carrying it, and the pool's group cancellation (ce37fe91^:tests/method.test.mjs, ported)."""

import asyncio
import math
import time

import pytest

from design.method.evaluator import Evaluator, key_design
from design.method.spec import design_key, normalize

TWIN = {"r": 117.49999996365177, "beta": 8.900000008421681, "e": 5}
SPEC = {"name": "synthetic",
        "design": {"fixed": {"e": 5}, "free": {"r": {"lo": 90, "hi": 160, "step": 2.5}}, "boundary": {"beta": {"lo": 4, "hi": 29, "step": 0.1}}},
        "fidelity": {"screen": {"dirs": 20, "seed": 11, "refine": 3}, "certify": {"dirs": 200, "seed": 11, "refine": 6}}}


def test_key_design_names_the_built_value_where_the_key_is_the_built_ones():
    lat, noise = {"r": 117.5, "beta": 8.9, "e": 5}, {"r": 117.50000000000001, "beta": 8.900000000000002, "e": 5.0000004}
    assert key_design(lat, TWIN) == TWIN and key_design(noise, TWIN) == TWIN
    assert key_design({"r": 120.00000004, "beta": 9.1, "baseline": True}, TWIN) == {"r": 120, "beta": 9.1, "baseline": True}
    assert key_design({"r": 117.4999994, "beta": 8.9}, TWIN) == {"r": 117.499999, "beta": TWIN["beta"]}
    assert key_design(lat, None) == lat
    for d in (lat, noise, {"r": 92.5, "beta": 23.400000000000002, "e": 4.9999996}, TWIN):
        assert design_key(key_design(d, TWIN)) == design_key(d) and key_design(key_design(d, TWIN), TWIN) == key_design(d, TWIN)
    with pytest.raises(ValueError, match="design r"):
        key_design({"r": math.nan}, TWIN)
    assert math.copysign(1, key_design({"e": -1e-7}, None)["e"]) == 1  # −0 is 0


class Pool:
    size = 1

    def __init__(self):
        self.tasks = []

    def cancel(self, _g):
        pass

    async def run(self, t, group=None):
        self.tasks.append(t)
        return {"home": {"violation": None}, "plateRadius": 1} if t["kind"] == "home" else {"stiffness": [{"stiffT": 1, "stiffR": 1}] * len(t["poses"])}


class Cache(dict):
    def get(self, k, default=None):
        return super().get(repr(k), default)

    def set(self, k, v):
        self[repr(k)] = v


def test_every_evaluator_task_carries_the_design_its_key_names(monkeypatch):
    import design.method.evaluator as E
    monkeypatch.setattr(E.Evaluator, "limits", lambda self, d: None)  # no stretched designs here (design/ops.py)
    pool = Pool()
    ev = Evaluator(pool, Cache(), normalize(SPEC, TWIN), TWIN, 6, directions=lambda n, s: [[1, 0, 0, 0, 0, 0]] * (12 + n))

    async def go():
        await ev.home({"r": 117.5, "beta": 8.9, "e": 5})
        await ev.home(TWIN)  # the same key: cached
        await ev.stiff_each({"r": 120.0000001, "beta": 9, "e": 5}, [[0, 0, 0, 0, 0, 0]])
    asyncio.run(go())
    assert [(t["kind"], t["design"]) for t in pool.tasks] == [("home", TWIN), ("stiffness", {"r": 120, "beta": 9, "e": 5})]


def test_the_pool_drops_a_cancelled_groups_queued_tasks_and_runs_the_rest():
    from design.method.pool import Pool as Real

    async def go():
        pool = Real(1, dict)  # a task's answer: itself (dict(task))
        try:
            first = [pool.run({"n": i, "ms": 1}, "g") for i in range(4)]
            other = pool.run({"n": 9, "ms": 1}, "h")
            pool.cancel("g")
            late = pool.run({"n": 5, "ms": 1}, "g")
            out = await asyncio.gather(*first, other, late)
            return out, pool.busy_ms()
        finally:
            pool.close()
    out, busy = asyncio.run(go())
    assert out == [{"n": 0}, None, None, None, {"n": 9}, None] and busy == 2  # the running one finishes


def test_a_pool_is_ready_when_every_worker_has_started():
    from design.method.pool import Pool  # noqa: PLC0415

    async def go():
        p = Pool(2, abs, time.sleep, (0.5,))  # each worker's init takes 0.5 s
        try:
            t = time.perf_counter()
            n = await p.ready()
            return n, time.perf_counter() - t
        finally:
            p.close()
    n, dt = asyncio.run(go())
    assert n == 2 and dt >= 0.5  # both answered: both inits ran (in parallel)
