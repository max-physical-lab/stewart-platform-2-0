"""host/client/asks.py ask(): an answered verb's wait and the answer an agent is shown (not the page's copy of it)."""

from types import SimpleNamespace
from typing import Any, cast

import pytest

from host.base.refused import Refused
from host.client import asks, prediction, reasons, trials
from host.client.api import Client


def _ask(msg: dict, answer: object) -> object:
    c: Any = SimpleNamespace(ask=lambda m, wait: answer)
    return asks.ask(cast(Client, c), msg, 1.0)


def test_a_compiled_routines_plot_data_is_said_as_its_size_not_sent_to_an_agent():
    plot = {"t": [0.0, 0.1, 0.2], "y": [1, 2, 3]}
    got = asks.ask(
        cast(Client, SimpleNamespace(ask=lambda m, wait: {"id": "c1", "plot": plot})), {"type": "routines", "action": "compile"}, 1.0, {"full": True}
    )
    assert got == {"id": "c1", "plot": {"omitted": "the control page's plot data", "samples": 3}}
    other = _ask({"type": "routines", "action": "list"}, {"routines": [{"name": "a", "preview": [1]}], "plot": plot})
    assert isinstance(other, dict) and other["plot"] == plot  # (only a compile's plot is the page's)
    assert other["routines"] == [{"name": "a"}]  # (a row's preview is the pages' drawing: `routines get NAME` keeps it, #792)


def test_a_compile_answers_the_id_and_the_verdict_and_names_what_it_left_out(monkeypatch):
    asked: list = []
    monkeypatch.setattr(prediction, "predicted", lambda url, gen, params, tol, wait: asked.append((url, gen, params, tol)) or {"holds": True})
    answer = {"id": "c1", "duration": 6.0, "peak": [1.0], "check": {"bad": None}, "conditions": "sim", "preview": [[0]] * 601, "recipe": {}}
    c = cast(Client, SimpleNamespace(ask=lambda m, wait: answer, url="http://hub"))
    msg = {"type": "routines", "action": "compile", "gen": "waypoints", "params": {"points": []}}
    got = asks.ask(c, msg, 1.0, {"tol": 0.7})
    assert isinstance(got, dict) and {k: got[k] for k in ("id", "check")} == {"id": "c1", "check": {"bad": None}}
    assert got["omitted"] == ["preview", "recipe"] and "preview" not in got and "routines save" in got["note"]
    assert got["predicted"] == {"holds": True} and asked == [("http://hub", "waypoints", {"points": []}, 0.7)]
    answer["duration"] = prediction.AUTO_S + 1  # (a long one costs about its length to predict: only when a tolerance is asked about)
    assert "--tol" in cast(dict, asks.ask(c, msg, 1.0))["predicted"]["why"] and len(asked) == 1
    answer["check"] = {"bad": [1.0, [0] * 6]}  # (a routine that may not run has nothing to predict)
    assert "predicted" not in cast(dict, asks.ask(c, msg, 1.0)) and len(asked) == 1


def test_saving_a_routine_that_is_saved_already_answers_its_name():
    def refuse(msg: dict, wait: float) -> object:
        raise Refused("this compiled routine is already saved as 'sw25'", re="routines")

    c = cast(Client, SimpleNamespace(ask=refuse))
    got = asks.ask(c, {"type": "routines", "action": "save", "name": "again", "compiled": "c1"}, 1.0)
    assert isinstance(got, dict) and (got["name"], got["id"]) == ("sw25", "c1") and "run --routine sw25" in got["note"] and "'again'" in got["note"]
    same = asks.ask(c, {"type": "routines", "action": "save", "name": "sw25", "compiled": "c1"}, 1.0)
    assert isinstance(same, dict) and same["name"] == "sw25" and "there is no" not in same["note"]

    def taken(msg: dict, wait: float) -> object:
        raise Refused("routine name 'a' is taken (a.routine.json is there)", re="routines")

    with pytest.raises(Refused, match="is taken"):  # (another routine has the name: nothing is saved)
        asks.ask(cast(Client, SimpleNamespace(ask=taken)), {"type": "routines", "action": "save", "name": "a", "compiled": "c2"}, 1.0)


def test_runs_list_can_be_narrowed_and_shortened():
    loop = {"ticks": 8000, "overruns": 7, "skipped": 0, "load1": 7.3, "valid": True, "why": None}
    runs = [
        {"name": "sw-2", "ended": "done", "duration_s": 6.0, "tracking": {"track_mm": {"max": 0.7, "rms": 0.2, "at_s": 1.0}, "loop": loop}, "tape": {}},
        {"name": "hold-1", "ended": "done", "duration_s": 14.0, "tracking": None},
        {"name": "sw-1", "ended": "stop", "duration_s": 2.0, "tracking": None},
    ]
    got = {"runs": runs, "routines": [{"name": "sw"}]}
    assert asks.runs_picked(got) is got
    brief = asks.runs_picked(got, name="sw", last=1, brief=True)
    assert brief["of"] == 3 and "routines" not in brief and [r["name"] for r in brief["runs"]] == ["sw-2"]
    assert brief["runs"][0]["track_mm"] == {"max": 0.7, "rms": 0.2} and brief["runs"][0]["counts"].startswith("yes")


def test_a_run_says_in_one_line_whether_its_numbers_count():
    loop = {"ticks": 8000, "overruns": 40, "skipped": 2, "load1": 7.3, "valid": False, "why": "the computer was loaded, run it again"}
    line = reasons.counts_line({"loop": loop})
    assert line is not None and line.startswith("no (42 of 8000") and line.endswith("run it again")
    assert reasons.counts_line({}) is None


def test_readiness_says_who_is_busy():
    view = {"ok": False, "missing": [{"code": "busy", "why": "a move or a script is running"}, {"code": "no_ball", "why": "w"}]}
    named = asks.readiness_holder({"modes": {"balance": view}}, None, "page #6 running `run long-sweep` holds the lease")
    why = [m["why"] for m in named["modes"]["balance"]["missing"]]
    assert why == ["a move or a script is running: page #6 running `run long-sweep` holds the lease", "w"]
    assert asks.readiness_holder(view, "balance", None) is view


def test_a_wait_that_times_out_says_who_holds_it_up_and_which_wait_would_work():
    host = {"mode": "script", "script": {"name": "routine", "elapsed": 19.0, "T": 120.0}, "power": {"state": "on"}}
    frame = {"t": 80.0, "host": host, "lease": {"holder": 6, "who": "run long-sweep", "ttl": 3.0}}
    c = cast(Client, SimpleNamespace(frame=lambda: frame, you=3))
    said = asks.wait_late(c, "stopped", 30.0)
    assert "`wait idle`" in said and "`--timeout S`" in said and "page #6 running `run long-sweep`" in said
    assert "power state (now on" in said and "101 s of state.t left" in said
    # state.t ran 18 s in 30 s of wall clock: the 101 s left need 202 s of --timeout
    assert "`--timeout 202` covers it" in asks.wait_late(c, "idle", 30.0, 62.0)
    assert "still moving after" in asks.wait_late(c, "idle", 30.0)


def test_saving_a_routine_answers_without_the_pages_drawing_of_it():
    """A cold agent's save answered with 4 KB of preview points."""
    got = _ask({"type": "routines", "action": "save"}, {"name": "a", "id": "c1", "routine": {"peak": [1], "preview": {"t": [0.0]}}})
    assert got == {"name": "a", "id": "c1", "routine": {"peak": [1]}}


def test_runs_frames_prints_each_frames_time_and_poses_and_the_whole_frame_only_when_asked():
    """A cold agent cut a frame's joint vectors with `head`, then asked again with `grep` for the two poses."""
    frame = {"t": 1.0, "q": [0.1] * 60, "host": {"setpoint": [1.0], "pose": [2.0], "q": [3.0], "script": {"name": "w", "elapsed": 0.5, "T": 2.0}}}
    doc = {"name": "r", "T": 2.0, "frames": [frame]}
    got = asks.route_brief("/api/runs/{name}/frames", doc, False)
    assert got["frames"] == [{"t": 1.0, "setpoint": [1.0], "pose": [2.0], "script_s": 0.5}] and got["T"] == 2.0 and "--full" in got["note"]
    assert asks.route_brief("/api/runs/{name}/frames", doc, True) is doc


def test_a_brief_run_line_of_a_trial_carries_the_balls_verdict():
    """A cold agent found held_s and final_mm only in `runs get NAME`, under meta."""
    ball = {"held_s": 9.1, "final_mm": 2.0, "reach_s": 1.5, "tol": {"mm": 10.0}, "samples": 400, "track_mm": {"max": 40.0}}
    got = asks.runs_picked({"runs": [{"name": "ball-1", "ended": "done", "duration_s": 14.0, "tracking": None, "ball": ball}]}, brief=True)
    assert got["runs"][0]["ball"] == {"held_s": 9.1, "final_mm": 2.0, "reach_s": 1.5, "tol": {"mm": 10.0}}


def test_a_trials_reply_names_its_recording_with_the_plates_numbers_and_not_the_read_ages():
    """1.5 KB of read ages behind the verdict pushed it out of the tail a cold agent read."""
    score = {
        "track_mm": {"max": 1.0},
        "track_deg": {"max": 0.5},
        "read": {"limit_ms": 100.0, "stale_share": 0.0},
        "loop": {"ticks": 800, "overruns": 0, "valid": True},
    }
    got = trials.plate_brief({"name": "ball-1", "path": "p", "tracking": score})
    assert got["name"] == "ball-1" and set(got["tracking"]) == {"track_mm", "track_deg", "counts"}
    assert trials.plate_brief({"name": "x", "tracking": None}) == {"name": "x", "tracking": None}


def test_a_new_emulator_is_waited_for_so_that_the_next_command_finds_it():
    """A cold agent's `sim place` right after `sim kind` met `no emulator in this session`."""
    frames = [{"host": {"power": {"state": "fault", "fault": "no device: a new emulator is starting"}}}, {"host": {"power": {"state": "stopped"}}}]
    waited: list = []

    def wait_for(pred, timeout):
        waited.extend(pred(f) for f in frames)
        return waited[-1]

    said = asks.new_emulator(cast(Client, SimpleNamespace(wait_for=wait_for)), 5.0)
    assert waited == [False, True] and "`power enable`" in said["note"] and "`sim place`" in said["note"]
    stuck = SimpleNamespace(wait_for=lambda pred, timeout: False, frame=lambda: frames[0])
    with pytest.raises(TimeoutError, match="a new emulator is starting"):
        asks.new_emulator(cast(Client, stuck), 5.0)


def test_a_wait_for_the_drives_names_the_command_that_turns_them_on():
    """A cold agent waited 15 s for `on` with the drives stopped: nothing turns them on but `power enable`."""
    frame = {"t": 1.0, "host": {"power": {"state": "stopped", "next": ["power enable"]}, "mode": "idle"}, "lease": {}}
    c = cast(Client, SimpleNamespace(frame=lambda: frame, you=None))
    assert "does not turn the drives on: `power enable`" in asks.wait_late(c, "on", 15.0)
