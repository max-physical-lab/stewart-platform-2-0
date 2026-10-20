"""The design method's properties (tests/method.test.mjs, reuse.test.mjs,
select.test.mjs, cli.test.mjs ported, live on design/): the spec's refusals
and hash, boundary tracking and the golden-section search on the synthetic
world (tests/method_worlds.py), the certify level reusing the screen's
unrefined rays on the built twin's meshes, and the select / CLI refusals."""

import asyncio
import json
import sys

import pytest

from design.cli import value_range
from design.method.decide import decide
from design.method.search import Search
from design.method.spec import canonical, normalize, spec_hash
from design.select import rows_of, threshold_rows
from tests.conftest import ROOT

sys.path.insert(0, str(ROOT / "tests"))
from method_worlds import BUILT, SPEC1, World1  # noqa: E402


def test_the_spec_refusals_defaults_and_hash():
    s = normalize(SPEC1, BUILT)
    assert s["objective"]["baseline"] == "built"
    assert s["fidelity"]["screen"]["method"] == "root" and s["fidelity"]["screen"]["verify"] == 0.25
    assert spec_hash(s) != spec_hash(normalize({**SPEC1, "decision": {"tie": 0.03}}, BUILT))
    assert canonical(s).index('"boundary"') < canonical(s).index('"free"'), "sorted keys"
    D, F = SPEC1["design"], SPEC1["fidelity"]
    for bad, msg in [({"design": {**D, "free": {"r": {"lo": 2, "hi": 1, "step": 1}}}}, "hi"),
                     ({"design": {**D, "fixed": {}, "free": {**D["free"], "e": {"lo": 0, "hi": 5, "step": 1}}}}, "exactly one free"),
                     ({"search": {"strategy": "grid", "top": 3}}, "unknown key"),
                     ({"fidelity": {**F, "screen": {**F["screen"], "seed": 0}}}, "seed"),
                     ({"fidelity": {**F, "screen": {**F["screen"], "method": "walk", "verify": 0.1}}}, "only for method root"),
                     ({"fidelity": {**F, "certify": {**F["certify"], "refine": 2}}}, "refine")]:  # certify bisects as finely
        with pytest.raises(ValueError, match=msg):
            normalize({**SPEC1, **bad}, BUILT)


class Counted(World1):
    """World1 counting its coverage evaluations."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.calls = 0

    async def coverage(self, d, L, stop_on_fault=False):
        self.calls += 1
        return await super().coverage(d, L, stop_on_fault)


def _run(coro):
    async def go():
        asyncio.get_running_loop().set_task_factory(asyncio.eager_task_factory)  # as design/run.py
        return await coro()
    return asyncio.run(go())


def test_boundary_tracking_finds_the_smallest_valid_beta_at_every_r():
    w = Counted()
    s = Search(w, normalize({**SPEC1, "search": {"strategy": "grid"}}, BUILT))

    async def go():
        return [await s.boundary(i, "screen") for i in range(len(s.f_vals))]
    assert _run(go) == [w.thr(r, "screen") for r in s.f_vals]
    per = w.calls / len(s.f_vals)
    assert per < 4, f"{per} coverage evaluations per r once neighbors predict the threshold"


def _decide(strategy, none=False):
    w, spec = Counted(none=none), normalize({**SPEC1, "search": {"strategy": strategy}}, BUILT)
    out = _run(lambda: decide(w, Search(w, spec), spec, {**BUILT, "baseline": True}))
    return out, w


def test_golden_section_and_the_certificate_reach_the_brute_force_decision_with_fewer_evaluations():
    (grid, gw), (gold, w) = _decide("grid"), _decide("fibonacci")
    assert gold["pick"]["design"] == grid["pick"]["design"]
    assert gold["pick"]["design"]["r"] == 117.5, "within 2 % of the best Q (r 115) the stiffer r 117.5 wins"
    assert gold["pick"]["design"]["beta"] == round(4 + 0.1 * w.thr(117.5, "certify"), 6), "its certify threshold"
    assert w.calls < gw.calls / 2, f"golden {w.calls} vs grid {gw.calls} coverage evaluations"
    assert gold["boundViolations"] == []
    (g0, _), (f0, _) = _decide("grid", none=True), _decide("fibonacci", none=True)  # both first probes: no valid design
    assert f0["pick"]["design"]["r"] >= 140 and f0["pick"]["design"] == g0["pick"]["design"]


class Inline:
    """The pool, one worker in this process (design/method/worker.py)."""
    size = 1

    def __init__(self):
        from design.method import worker  # noqa: PLC0415
        worker.init()
        self.w = worker

    def cancel(self, _group):
        pass

    async def run(self, task, group=None):
        out = self.w.run(task)
        out.pop("ms", None)
        if "error" in out:
            raise RuntimeError(f"task: {out['error']}")
        return out


class Cache(dict):
    def get(self, k, default=None):
        return super().get(json.dumps(k), default)

    def set(self, k, v):
        self[json.dumps(k)] = v


def test_unrefined_screen_rays_are_the_certify_rays_and_refined_ones_bracket_them():
    """On the built twin's meshes: a screen ray that never bisected is the
    certify ray exactly (the evaluator reuses it); a refined one lands at the
    certify level in [s_S, hi_S), hi_S <= s_S + STEP/2^refine_S (an empty
    bisection, s_S > hi_S, on s_S); the per-pose stiffness's minimum is the pose set's."""
    from design.method.evaluator import Evaluator  # noqa: PLC0415
    from design.method.poses import reach_poses  # noqa: PLC0415
    from design.method.rayconst import STEP  # noqa: PLC0415
    from design.ops import built_params  # noqa: PLC0415
    pool = Inline()
    rig = pool.w._W["scene"].rig
    built = built_params(rig)
    spec = normalize({"name": "reuse", "design": {"free": {"r": {"lo": 117.5, "hi": 117.5, "step": 1}},
                                                  "boundary": {"beta": {"lo": 8.9, "hi": 8.9, "step": 0.1}}},
                      "fidelity": {"screen": {"dirs": 2, "seed": 11, "refine": 3}, "certify": {"dirs": 4, "seed": 11, "refine": 6}}},
                     built)
    a, b = (Evaluator(pool, Cache(), spec, built, len(rig["legs"])) for _ in range(2))
    d = {**built, "beta": 8}  # below its boundary (8.9): the yoke clamps stop some rays (bisected)

    async def go():
        fresh = await a.coverage(d, "certify")
        screen, cert = await b.coverage(d, "screen"), await b.coverage(d, "certify")
        poses = reach_poses(fresh["rays"], spec["task"]["half"])
        return fresh, screen, cert, await a.stiff_each(d, poses), await a.score(d, "certify")
    fresh, screen, cert, each, every = _run(go)
    n_s, unrefined = spec["fidelity"]["screen"]["dirs"] + 12, sum(r["refined"] is False for r in screen["rays"])
    assert 0 < unrefined < n_s, f"{unrefined} of {n_s} screen rays unrefined (both kinds present)"
    assert b.ray_count()["reused"]["certify"] == unrefined
    assert b.ray_count()["run"]["certify"] == len(fresh["rays"]) - unrefined
    assert cert["rays"] == fresh["rays"], "reuse changes no certify ray"
    ds = STEP / 2 ** spec["fidelity"]["screen"]["refine"]
    for i, (r, c) in enumerate(zip(screen["rays"], fresh["rays"])):
        assert c["dir"] == r["dir"]
        if r["refined"] and r["hi"] < r["s"]:
            assert c["s"] == r["s"], f"ray {i}: an empty bisection"
        elif r["refined"]:
            assert r["s"] <= c["s"] < r["hi"] <= r["s"] + ds * (1 + 1e-9), (i, c["s"], r["s"], r["hi"])
        else:
            assert c["s"] == r["s"], i
    assert each is not None
    for k in ("stiffT", "stiffR"):
        assert min(x[k] for x in each if x) == every["stiff"][k]


DIRS = [[1, 0, 0, 0, 0, 0], [0, 0, 1, 0, 0, 0]]


def _study(design, s: float = 1, k: float = 1):
    full = {"stiffT": k, "stiffR": k, "accT": 1, "accR": 1, "velT": 1, "velR": 1, "natural": 1, "inertia": 1}
    return {"design": design, "plateRadius": 100, "full": full, "rays": [{"dir": d, "s": s, "stop": None} for d in DIRS],
            "refine": 3, "home": {"violation": None}, "valid": True, "faults": 0, "sMin": s, "sMean": s, "fullReach": full}


def test_the_built_plate_is_the_baseline_and_may_also_be_a_design():
    built = {"r": 120, "beta": 9, "e": 5}
    out = rows_of([_study({**built, "baseline": True}, 0.5, 2), _study(built, 0.5, 2),
                   _study({"r": 110, "beta": 10, "e": 5}, 1, 1)])
    assert out["base"]["sMin"] == 0.5
    assert [(r["design"]["r"], r["J"], r["Q"]) for r in out["rows"]] == [(120, 1, 1), (110, 0.5, 2)]


def test_a_threshold_looks_up_the_smallest_disk_row_and_refuses_two_rows_or_a_radius():
    d = {"r": 115, "beta": 9.1, "e": 5}
    rows = rows_of([_study({"r": 120, "beta": 9, "e": 5, "baseline": True}), _study(d, 0.7, 2),
                    _study({**d, "radius": 140}, 0.6, 3)])["rows"]
    assert [(r["design"].get("radius"), r["sMin"]) for r in rows] == [(None, 0.7), (140, 0.6)]
    assert threshold_rows(rows, [d])[0]["sMin"] == 0.7
    with pytest.raises(ValueError, match="two rows"):
        threshold_rows([*rows, rows[0]], [d])
    with pytest.raises(ValueError, match="smallest disks"):
        threshold_rows(rows, [{**d, "radius": 140}])


def test_value_range_single_stepped_list_and_every_malformed_input():
    assert value_range("120", "r") == [120]
    assert value_range("5:15:5", "e") == [5, 10, 15]
    assert value_range("8.5:9.5:0.5", "beta") == [8.5, 9, 9.5]
    assert value_range("5,10,20", "e") == [5, 10, 20]
    for bad in ["", " ", ":10:2", "1:2", "0x10", "5,,10", "1:0:1", "1:2:0", "a", "100,100"]:
        with pytest.raises(ValueError, match="--r"):
            value_range(bad, "r")
