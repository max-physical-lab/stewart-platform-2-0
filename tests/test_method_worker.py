"""design/method/worker.py in this process: the built twin's rays, home and IK,
a stretched design refused without its swept limits, a failure an answer."""

import pytest

from design.coverage import directions
from design.method import worker
from design.ops import built_params

HALF, CLEAR = [25, 25, 25, 15, 15, 20], 1.5


@pytest.fixture(scope="module")
def built():
    worker.init()
    return built_params(worker._W["scene"].rig)


def test_the_built_twin_is_free_at_home_and_its_rays_reach_out(built):
    home = worker.run({"kind": "home", "design": built, "clear": CLEAR})
    assert home["home"]["violation"] is None and home["plateRadius"] > 0 and home["home"]["sigmaMin"] > 0
    dirs = directions(4, 11)
    o = {"design": built, "dirs": dirs, "half": HALF, "clear": CLEAR, "refine": 2, "verify": 0.5}
    root, walked = (worker.run({**o, "kind": "rays", "method": m}) for m in ("root", "walk"))
    ik = worker.run({"kind": "ik", "design": built, "dirs": dirs, "half": HALF})
    for a, b, c in zip(root["rays"], walked["rays"], ik["rays"]):
        assert 0 < a["s"] <= c["s"] + 1e-9 and 0 < b["s"] <= c["s"] + 1e-9  # the meshes stop no later than IK
        assert abs(a["s"] - b["s"]) < 0.1  # the walk's 0.1 steps, refined, against the root
    from design.method.spec import design_key  # noqa: PLC0415
    x = worker._W["designs"][design_key(built)]
    worker.run({"kind": "home", "design": {**built}, "clear": CLEAR})
    assert worker._W["designs"][design_key(built)] is x and CLEAR in x["home"] and x["C"] is not None  # kept for every task


def test_the_deciding_pairs_check_only_those_and_none_checks_none(built):
    o = {"kind": "rays", "method": "root", "design": built, "dirs": directions(20, 11), "half": HALF, "clear": CLEAR,
         "refine": 2, "verify": 0.5}
    ik = worker.run({"kind": "ik", "design": built, "dirs": o["dirs"], "half": HALF})["rays"]
    none = worker.run({**o, "pairs": []})["rays"]  # [] as the JS: an empty sub-collider, the IK stops alone
    full = worker.run(o)["rays"]
    assert [r["s"] for r in none] == pytest.approx([r["s"] for r in ik], abs=1e-6)
    assert sum(f["s"] < i["s"] - 1e-3 for f, i in zip(full, ik)) >= 2  # the meshes stop some sooner (2 of 32): [] is not "all"


def test_a_stretched_design_needs_its_limits_and_a_failure_is_an_answer(built):
    out = worker.run({"kind": "home", "design": {**built, "crank": built["crank"] + 4}, "clear": CLEAR})
    assert "swept limits" in out["error"] and out["ms"] >= 0
    assert worker.run({"kind": "dance", "design": built})["error"] == "RuntimeError: unknown task kind dance"


def test_the_cache_fingerprint_covers_what_the_workers_import(monkeypatch, tmp_path):
    from source import closure  # noqa: PLC0415
    from design.method.cache import KEYS_ONLY, fingerprint, sources  # noqa: PLC0415
    s = set(sources())
    assert {"design/coverage.py", "design/ops.py", "design/fullmodel.py", "space/collide.py", "space/ik.py",
            "mech/model.py", "design/method/rays.py", "web/assets/model.glb", "web/assets/collision.npz",  # imported in functions too
            "design/method/evaluator.py", "design/method/evalrays.py", "design/method/certbound.py"} <= s  # what it caches
    assert not s & set(KEYS_ONLY) and all(not f.startswith("tests/") for f in s)
    (tmp_path / "a.py").write_text("x = 1")
    monkeypatch.setattr(closure, "ROOT", tmp_path)  # the fingerprint reads files there (source/closure.py)
    before = fingerprint(["a.py"])
    (tmp_path / "a.py").write_text("x = 2")
    assert fingerprint(["a.py"]) != before  # an edited source: a fresh cache file
