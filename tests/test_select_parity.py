"""design/select.py and design/threshold.py's pieces against the JS they ported:
python -m design.select gives what design/select.mjs gave (frozen:
tests/jsfixture.py) on the same synthetic studies (merges, a stock radius,
failures, a threshold table, ties): the same JSON, number for number."""

import json
import random
import subprocess
import sys

import pytest

from design import select
from design.cli import value_range
from tests import jsfixture
from tests.conftest import ROOT

DIRS = [[1, 0, 0, 0, 0, 0], [0, 0, 1, 0, 0, 0], [0.6, 0, 0, 0.8, 0, 0]]


def _full(rnd, k):
    return {"stiffT": k * rnd.uniform(0.8, 1.2), "stiffR": k * rnd.uniform(0.8, 1.2), "accT": rnd.uniform(5, 9),
            "accR": rnd.uniform(400, 900), "velT": rnd.uniform(0.3, 0.6), "velR": rnd.uniform(4, 8),
            "natural": rnd.uniform(20, 60), "inertia": rnd.uniform(1, 9)}


def _run(rnd, design, coverage=True, reach=True, valid=True):
    s = round(rnd.uniform(0.3, 1.5), 4)
    out = {"design": design, "plateRadius": rnd.uniform(110, 150), "full": _full(rnd, 1)}
    if coverage:
        stop = None if valid else {"type": "collision", "cls": "range", "kind": "leg-leg", "a": "legs/leg_0/rod/x",
                                   "b": "legs/leg_1/rod/y"}
        out.update(rays=[{"dir": d, "s": s, "stop": stop} for d in DIRS], refine=3, home={"violation": None},
                   valid=valid, faults=0, sMin=s, sMean=s)
        if reach:
            out["fullReach"] = _full(rnd, rnd.uniform(0.5, 2))
    return out


def write_studies(d):
    """The synthetic studies (a.json, b.jsonl) and threshold table (t.json) into d."""
    rnd = random.Random(5)
    built = {"r": 117.5, "beta": 8.9, "e": 5, "radius": 140, "baseline": True}
    a = [_run(rnd, built)] + [_run(rnd, {"r": r, "beta": b, "e": e}, valid=rnd.random() > 0.2)
                              for e in (5, 10) for r in (100, 110, 120) for b in (8, 9.5, 11)]
    b = [_run(rnd, {"r": 110, "beta": 9.5, "e": 5}, coverage=False), _run(rnd, {"r": 120, "beta": 11, "e": 10}, reach=False),
         _run(rnd, {"r": 115, "beta": 9.1, "e": 5, "radius": 140}), {"design": {"r": 1, "beta": 2, "e": 5}, "error": "x"},
         {"design": {"r": 1, "beta": 3, "e": 5}, "infeasible": "y"}]
    # a tie: the same Q within 1 %, the stiffer of the two is picked
    t1, t2 = _run(rnd, {"r": 130, "beta": 9, "e": 5}), _run(rnd, {"r": 130, "beta": 9, "e": 10})
    t2.update(sMin=t1["sMin"] * 1.003, sMean=t1["sMean"])
    t2["fullReach"] = {**t1["fullReach"], "stiffT": t1["fullReach"]["stiffT"] * 0.99,
                       "stiffR": t1["fullReach"]["stiffR"] * 0.99}
    for r in t2["rays"]:
        r["s"] = t2["sMin"]
    (d / "a.json").write_text(json.dumps(a))
    (d / "b.jsonl").write_text("\n".join(json.dumps(x) for x in [*b, t1, t2]) + "\n")
    table = [{"e": e, "r": r, "beta": b} for e, r, b in ((5, 100, 9.5), (5, 110, 9.5), (10, 120, 8), (5, 130, 9),
                                                         (10, 130, 9), (10, 100, 7))]
    (d / "t.json").write_text(json.dumps(table))
    return d


@pytest.fixture(scope="module")
def studies(tmp_path_factory):
    return write_studies(tmp_path_factory.mktemp("sel"))


def test_select_matches_js(studies):
    inputs = {f: (studies / f).read_text() for f in ("a.json", "b.jsonl", "t.json")}
    js = jsfixture.load("select", studies=inputs)
    files = [str(studies / "a.json"), str(studies / "b.jsonl"), "--threshold", str(studies / "t.json"), "--tie", "0.02"]
    py = subprocess.run([sys.executable, "-m", "design.select", *files, "--json", str(studies / "py.json")],
                        capture_output=True, text=True, cwd=ROOT)
    assert py.returncode == 0, py.stderr
    a, b = js["json"], json.loads((studies / "py.json").read_text())
    assert a == b
    assert a["pick"] and len(a["threshold"]) == 6 and any(r.get("missing") for r in a["threshold"])
    assert js["stdout"] == py.stdout.replace(str(studies), "<dir>")


def test_select_refuses_what_the_js_refuses():
    rnd = random.Random(1)
    base = _run(rnd, {"r": 120, "beta": 9, "e": 5, "baseline": True})
    with pytest.raises(ValueError, match="2 different built plates"):
        select.rows_of([base, _run(rnd, {"r": 110, "beta": 29, "e": 0, "baseline": True})])
    other = _run(rnd, {"r": 110, "beta": 10, "e": 5})
    other["rays"] = other["rays"][:1]
    with pytest.raises(ValueError, match="different ray sets"):
        select.rows_of([base, other])
    with pytest.raises(ValueError, match="without r, beta, e"):
        select.rows_of([base, _run(rnd, {"r": 110, "beta": 10})])


def test_value_ranges():
    assert value_range("90:160:10", "r") == [90, 100, 110, 120, 130, 140, 150, 160]
    assert value_range("8:9:0.1", "b")[-1] == 9 and len(value_range("8:9:0.1", "b")) == 11
    assert value_range("5,10.5", "e") == [5, 10.5]
    for bad in ("1,1", "3:1:1", "1:2", "x"):
        with pytest.raises(ValueError):
            value_range(bad, "v")
