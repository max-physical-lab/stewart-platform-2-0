"""host/client/brief.py: what a command prints without `--full` is the whole document with keys left out and numbers rounded, by the data's shape."""

import json
from typing import Any

from hwc.client import envelope
from host.client.brief import BRIEF

short = BRIEF.short
LOOP = {"ticks": 1766, "overruns": 0, "max_ms": 0.9, "load1": 15.02, "valid": True, "why": None}
READ = {
    "limit_ms": 100.0,
    "age_ms": {"max": 12.0, "p95": 11.8, "at_s": 1.16},
    "stale_share": 0.0,
    "legs_ms": [{"max": 12.0}] * 6,
    "oldest_legs": [3],
}
SCORE = {
    "secs": 2.195,
    "samples": 440,
    "left_out": 0,
    "track_mm": {"max": 0.55204, "rms": 0.257, "at_s": 1.36},
    "read": READ,
    "loop": LOOP,
}
ROUTINE = {
    "schema": "sp2.routine/2",
    "name": "a",
    "id": "c1",
    "table": "t",
    "n": 221,
    "dt_us": 10000,
    "duration_us": 2200000,
    "compiled": {},
    "recipe": {"gen": "w"},
}
QUIET = {
    "t": 1.0,
    "power": "on",
    "mode": "idle",
    "busy": False,
    "driver": None,
    "home": [0, 0, 0],  # this reply-shape fixture has no physical rig
    "level": [0.0, 0.0],
    "motor": "on",
    "fault": None,
    "next": [],
}


def only_left_out(said: Any, whole: Any) -> None:
    """Nothing renamed, moved or added: a reader of the whole document finds what is kept in the same place."""
    if isinstance(said, dict):
        assert set(said) <= set(whole)
        for k, v in said.items():
            only_left_out(v, whole[k])
    elif isinstance(said, list):
        assert len(said) == len(whole)
        for a, b in zip(said, whole, strict=True):
            only_left_out(a, b)
    elif isinstance(said, float):
        assert abs(said - whole) < 1e-4
    else:
        assert said == whole or (said == "yes" and whole.startswith("yes"))


def _said(result: object, state: dict | None = None) -> dict:
    doc = {"ok": True, "verb": "v", "result": result, "state": state or QUIET}
    got = short(doc)
    only_left_out(got, doc)
    return got


def test_the_state_says_only_what_is_not_as_usual():
    assert set(_said({})["state"]) == {"t", "power", "mode"}
    loud = _said(
        {}, {**QUIET, "busy": True, "fault": "tracking", "next": ["power clear"], "motor": "off", "level": [1.0, 0.0]}
    )["state"]
    assert set(loud) == {"t", "power", "mode", "busy", "fault", "next", "motor", "level"}


def test_a_score_keeps_the_errors_and_the_oldest_read_and_whether_the_loop_kept_time():
    got = _said(
        {
            "score": SCORE,
            "counts": "yes by the host loop's counts (0 of 1766)",
            "recorded": {"name": "r", "type": "recorded", "path": "/p", "tracking": SCORE},
        }
    )["result"]
    assert got["counts"] == "yes" and got["recorded"] == {
        "name": "r"
    }  # (the recording's score is the reply's: said once)
    assert got["score"] == {
        "secs": 2.195,
        "track_mm": {"max": 0.552, "rms": 0.257, "at_s": 1.36},
        "read": {"age_ms": {"max": 12.0}, "oldest_legs": [3]},
        "loop": {"valid": True},
    }
    bad = {
        **SCORE,
        "left_out": 4,
        "read": {**READ, "stale_share": 0.2},
        "loop": {**LOOP, "valid": False, "why": "loaded"},
    }
    said = _said({"score": bad})["result"]["score"]
    assert said["left_out"] == 4 and said["read"] == bad["read"] and said["loop"] == {"valid": False, "why": "loaded"}
    counted = _said({"score": bad, "counts": "no (1 of 2 late): loaded"})["result"]
    assert counted["score"]["loop"] == {"valid": False}  # (said once)
    framed = {**SCORE, "read": {"limit_ms": 100.0, "age_ms": {"max": 13.0}, "stale_share": 0.0}}
    assert _said({"score": framed})["result"]["score"]["read"] == {"age_ms": {"max": 13.0}}


def test_a_recorded_run_in_a_list_keeps_what_tells_it_apart():
    row = {
        "schema": "sp2.bundle/1",
        "name": "r",
        "label": "x",
        "kind": "script",
        "ended": "done",
        "duration_s": 2.0,
        "at": 5.0,
        "trip": None,
        "tape": {"bytes": 1},
    }
    row |= {
        "routine": {"name": "a", "id": "c1"},
        "tracking": SCORE,
        "ball": {"secs": 2.0, "held_s": 1.5, "tol": {"mm": 10.0}, "ball_mm": {"max": 40.0}},
    }
    both = _said({"runs": [row], "routines": [ROUTINE]})["result"]
    assert set(both) == {"runs"}  # (`routines list` has the routines)
    got = both["runs"][0]
    assert set(got) == {"name", "ended", "duration_s", "at", "routine", "tracking", "ball"} and got["routine"] == {
        "name": "a"
    }
    assert got["ball"]["held_s"] == 1.5 and got["ball"]["tol"] == {"mm": 10.0}


def test_a_routine_keeps_its_recipe_only_when_it_was_asked_for_by_name():
    bulk = {"schema", "table", "n", "dt_us", "compiled", "preview"}
    got = _said({"routine": {**ROUTINE, "preview": [1]}})["result"]["routine"]
    assert got["recipe"] == {"gen": "w"} and not bulk & set(got)
    listed = _said({"routines": [{**ROUTINE, "preview": [1]}]})["result"]["routines"][0]
    assert set(listed) == {"name", "id", "duration_us"}
    draft = {k: v for k, v in ROUTINE.items() if k != "name"}
    assert "recipe" not in _said(draft)["result"]  # (the caller has just sent it)
    assert _said({"name": "a", "id": "c1", "routine": ROUTINE})["result"] == {
        "name": "a",
        "id": "c1",
    }  # (a save: the echo of what it names)


def test_a_move_and_a_readiness_lose_what_no_next_step_needs():
    move = {
        "type": "planned",
        "to": 6,
        "rev": 1,
        "T": 0.22444,
        "Tmin": 0.1,
        "binding": {"kind": "accel"},
        "dry": False,
        "outcome": "done",
    }
    assert _said(move)["result"] == {"T": 0.2244, "outcome": "done"}
    assert _said({**move, "dry": True})["result"]["binding"] == {"kind": "accel"}
    mode = {"ok": False, "tiltCapDeg": None, "missing": [{"code": "power", "why": "off", "hint": None}]}
    ready = _said({"modes": {"move": mode, "idle": {"ok": True, "tiltCapDeg": None, "missing": []}}})["result"]["modes"]
    assert ready == {"move": {"ok": False, "missing": [{"code": "power", "why": "off"}]}, "idle": {"ok": True}}


def test_a_compile_keeps_the_verdict_and_each_segments_error_and_the_advice_only_when_it_does_not_hold():
    segments = [{"n": 0, "s": [0.0, 4.0], "track_mm_max": 0.4, "track_deg_max": 0.1}]
    predicted = {
        "duration_s": 4.0,
        "k": 1.0,
        "track_mm": {"max": 0.4},
        "segments": segments,
        "note": "advice",
        "tol_mm": 1.0,
        "holds": True,
    }
    result = {
        "id": "c1",
        "duration": 4.0,
        "peak": [1.0],
        "check": {"bad": None, "cap": 2, "k": 1},
        "conditions": "sim",
        "predicted": predicted,
    }
    got = short({"result": result})["result"]
    assert got["id"] == "c1" and got["check"] == {"bad": None} and "conditions" not in got
    assert got["predicted"] == {
        "track_mm": {"max": 0.4},
        "segments": [{"n": 0, "s": [0.0, 4.0], "track_mm_max": 0.4}],
        "tol_mm": 1.0,
        "holds": True,
    }
    missed = short({"result": {**result, "predicted": {**predicted, "holds": False, "over": [0]}}})["result"][
        "predicted"
    ]
    assert missed["note"] == "advice" and missed["over"] == [0]
    bad = short({"result": {**result, "check": {"bad": [1.0], "cap": 2}}})["result"]
    assert bad["check"] == {"bad": [1.0], "cap": 2}


def test_full_prints_the_whole_document(capsys):
    doc = {"ok": True, "verb": "status", "state": QUIET}
    envelope.begin(short)
    envelope.keep_full(True)
    envelope.emit(doc)
    assert json.loads(capsys.readouterr().out) == doc
    envelope.begin(short)
    envelope.emit(doc)
    assert "driver" not in json.loads(capsys.readouterr().out)["state"]
