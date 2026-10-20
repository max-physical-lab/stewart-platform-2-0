"""design/plot_method.py on synthetic run outputs: the runs' infinity strings
and older runs' nulls, the points the bound trace skips, and the empty case."""

import math
import warnings

import numpy as np
import pytest

from design.method.jsonout import stringify
from design.plot_method import bound_trace, decode, line_q
from tests import jsfixture

SPEC = {"name": "t", "design": {"free": {"r": {}}}, "decision": {"tie": 0.02}}


def test_decode_infinity_strings():
    x = decode('{"a": "Infinity", "b": ["-Infinity", 1, ["NaN"]], "c": {"d": "-Infinity"}, "e": "r", "f": null}')
    assert x["a"] == math.inf and x["b"][0] == -math.inf and x["b"][1] == 1 and math.isnan(x["b"][2][0])
    assert x["c"]["d"] == -math.inf and x["e"] == "r" and x["f"] is None


def test_decode_reads_what_the_runs_write():
    """What run.mjs wrote (design/method/json.mjs, frozen: tests/jsfixture.py) and
    what design/run.py writes (design/method/jsonout.py)."""
    doc = {"a": math.inf, "b": [-math.inf, math.nan, 1.5, [math.inf]], "c": {"d": None, "e": "r"}}
    for text in (jsfixture.load("method_json"), stringify(doc, 1)):
        x = decode(text)
        assert x["a"] == math.inf and x["b"][0] == -math.inf and math.isnan(x["b"][1]) and x["b"][2] == 1.5
        assert x["b"][3] == [math.inf] and x["c"] == {"d": None, "e": "r"}


def ev(kind, i, **kw):
    return {"ev": kind, "id": i, **kw}


def test_bound_trace_skips_and_draws(tmp_path, capsys):
    log = [
        ev("certify-add", "a", proof="home", B=1.2, Bnext=1.3),  # certified
        ev("certify-step", "a", rays=4, B=1.1, Bnext=1.05),
        ev("certified", "a", Q=1.0, rays=4),
        ev("certify-add", "b", proof="home", B=0.9, Bnext=-math.inf),  # dropped at add
        ev("certify-add", "c", proof=None, B=1.0, Bnext=1.0),  # no proof: tracking
        ev("certify-add", "d", proof="home", B=1.0, Bnext=None),  # tracked nonmonotone (older run: null)
        ev("nonmonotone", "d", level="certify", k=2, tracked=True),
        ev("certify-add", "e", proof="home", B=-math.inf, Bnext=-math.inf),  # no valid β: not drawn
        ev("certify-add", "f", proof="home", B=1.05, Bnext=None),  # older run: β_k+1 not valid (null), drawn at B
        {"ev": "nonmonotone", "level": "screen", "k": 3},  # search.py: no id, ignored
    ]
    ax = bound_trace(log, {"Qmax": 1.0}, SPEC, tmp_path / "b.png", None)
    assert (tmp_path / "b.png").exists()
    assert "2 point(s) went to boundary tracking" in capsys.readouterr().out
    ys = [np.asarray(ln.get_ydata(), float).tolist() for ln in ax.lines]
    assert [1.05 / 0.98] in ys, "f: at B (older null Bnext: -inf)"
    assert [1.0 / 0.98] not in ys, "c (no proof) and d (tracked): not drawn"


def test_bound_trace_points_with_no_rays(tmp_path):
    log = [ev("certify-add", i, proof="home", B=b, Bnext=-math.inf) for i, b in (("a", 0.9), ("b", 0.95))]  # dropped at add
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # a log axis ending at 0 rays warns
        ax = bound_trace(log, {"Qmax": 1.0}, SPEC, tmp_path / "b.png", None)
    assert all(x == 0.7 for ln in ax.lines[:4] for x in np.asarray(ln.get_xdata()).tolist()), "0 rays: drawn at 0.7 on the log axis"
    assert ax.get_xlim()[1] > 1


def test_bound_trace_nothing_to_draw(tmp_path):
    log = [ev("certify-add", "e", proof="home", B=-math.inf, Bnext=None)]
    with pytest.raises(SystemExit, match="no point with a finite bound"):
        bound_trace(log, {"Qmax": 1.0}, SPEC, tmp_path / "b.png", None)


def test_line_q_drops_infinite_bounds(tmp_path):
    res = {
        "screen": [{"r": 115, "Q": 0.9, "ub0": 1.1}, {"r": 120, "Q": 0.95, "ub0": math.inf}, {"r": 125, "Q": 0.8, "ub0": -math.inf}],
        "certify": [{"r": 120, "Q": 0.97}],
        "pruned": [{"r": 115, "rays": 6, "bound": 0.93}, {"r": 125, "rays": 2, "bound": -math.inf}, {"r": 130, "rays": 0, "bound": None}],
        "Qmax": 0.97, "pick": {"design": {"r": 120}, "Q": 0.97},
    }
    line_q(res, SPEC, tmp_path / "q.png")
    assert (tmp_path / "q.png").exists()
