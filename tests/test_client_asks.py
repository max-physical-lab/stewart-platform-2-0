"""host/client/asks.py ask(): an answered verb's wait and the answer an agent is shown (not the page's copy of it)."""

from types import SimpleNamespace
from typing import Any, cast

import pytest

from host.base.refused import Refused
from host.client import asks, prediction, reasons, trials
from host.client.api import Client
from host.contract import verbtable


def _ask(msg: dict, answer: object) -> object:
    c: Any = SimpleNamespace(ask=lambda m, wait: answer)
    return asks.ask(cast(Client, c), msg, 1.0)


def test_a_compiled_routines_plot_data_is_said_as_its_size_not_sent_to_an_agent():
    plot = {"t": [0.0, 0.1, 0.2], "y": [1, 2, 3]}
    got = asks.ask(
        cast(Client, SimpleNamespace(ask=lambda m, wait: {"id": "c1", "plot": plot})),
        {"type": "routines", "action": "compile"},
        1.0,
        {"full": True},
    )
    assert (
        isinstance(got, dict)
        and got["id"] == "c1"
        and got["plot"] == {"omitted": "the control page's plot data", "samples": 3}
    )
    other = _ask({"type": "routines", "action": "list"}, {"routines": [{"name": "a", "preview": [1]}], "plot": plot})
    assert isinstance(other, dict) and other["plot"] == plot  # (only a compile's plot is the page's)


def test_a_compile_answers_with_what_to_do_next_and_the_predicted_error(monkeypatch):
    asked: list = []
    monkeypatch.setattr(
        prediction,
        "predicted",
        lambda url, gen, params, tol, wait, secs: asked.append((url, gen, params, tol)) or {"holds": True},
    )
    answer = {
        "id": "c1",
        "duration": 6.0,
        "peak": [1.0],
        "check": {"bad": None},
        "conditions": "sim",
        "preview": [[0]] * 601,
        "recipe": {},
    }
    c = cast(Client, SimpleNamespace(ask=lambda m, wait: answer, url="http://hub"))
    msg = {"type": "routines", "action": "compile", "gen": "waypoints", "params": {"points": []}}
    got = asks.ask(c, msg, 1.0, {"tol": 0.7})
    assert isinstance(got, dict) and {k: got[k] for k in ("id", "check")} == {"id": "c1", "check": {"bad": None}}
    assert "routines save" in got["note"]
    assert got["predicted"] == {"holds": True} and asked == [("http://hub", "waypoints", {"points": []}, 0.7)]
    answer["duration"] = (
        prediction.AUTO_S + 1
    )  # (a long one costs about its length to predict: only when a tolerance is asked about)
    assert "--tol" in cast(dict, asks.ask(c, msg, 1.0))["predicted"]["why"] and len(asked) == 1
    answer["check"] = {"bad": [1.0, [0] * 6]}  # (a routine that may not run has nothing to predict)
    assert "predicted" not in cast(dict, asks.ask(c, msg, 1.0)) and len(asked) == 1


def test_a_compile_saves_under_the_name_asked_for_when_it_may_run_and_is_predicted_to_hold(monkeypatch):
    verdict = {"holds": True}
    monkeypatch.setattr(prediction, "predicted", lambda *a: verdict)
    answer = {"id": "c1", "duration": 6.0, "peak": [1.0], "check": {"bad": None}}
    sent: list = []
    refusal: list = []

    def ask(m: dict, wait: float) -> object:
        sent.append(m)
        if m["action"] == "save" and refusal:
            raise Refused(refusal[0], re="routines")
        return answer if m["action"] == "compile" else {"name": m["name"], "id": m["compiled"], "routine": {}}

    c = cast(Client, SimpleNamespace(ask=ask, url="http://hub"))
    msg = {"type": "routines", "action": "compile", "gen": "waypoints", "params": {}}
    got = cast(dict, asks.ask(c, msg, 1.0, {"tol": 0.7, "save": "tour"}))
    assert (
        got["saved"] == "tour"
        and "note" not in got
        and sent[-1] == {"type": "routines", "action": "save", "name": "tour", "compiled": "c1"}
    )
    verdict = {"holds": False}
    got = cast(dict, asks.ask(c, msg, 1.0, {"tol": 0.7, "save": "tour"}))
    assert "--tol 0.7" in got["not_saved"] and "saved" not in got and sent[-1]["action"] == "compile"
    assert cast(dict, asks.ask(c, msg, 1.0, {"save": "tour"}))["saved"] == "tour"  # (no tolerance asked: it may run)
    answer["check"] = {"bad": [1.0, [0] * 6]}
    got = cast(dict, asks.ask(c, msg, 1.0, {"save": "tour"}))
    assert "may not run" in got["not_saved"] and sent[-1]["action"] == "compile"
    answer["check"] = {"bad": None}
    refusal[:] = ["this compiled routine is already saved as 'sw25'"]
    got = cast(dict, asks.ask(c, msg, 1.0, {"save": "tour"}))
    assert got["saved"] == "sw25" and "run --routine sw25" in got["save_note"]
    refusal[:] = ["routine name 'tour' is taken (tour.routine.json is there)"]
    assert "is taken" in cast(dict, asks.ask(c, msg, 1.0, {"save": "tour"}))["not_saved"]


def test_saving_a_routine_that_is_saved_already_answers_its_name():
    def refuse(msg: dict, wait: float) -> object:
        raise Refused("this compiled routine is already saved as 'sw25'", re="routines")

    c = cast(Client, SimpleNamespace(ask=refuse))
    got = asks.ask(c, {"type": "routines", "action": "save", "name": "again", "compiled": "c1"}, 1.0)
    assert (
        isinstance(got, dict)
        and (got["name"], got["id"]) == ("sw25", "c1")
        and "run --routine sw25" in got["note"]
        and "'again'" in got["note"]
    )
    same = asks.ask(c, {"type": "routines", "action": "save", "name": "sw25", "compiled": "c1"}, 1.0)
    assert isinstance(same, dict) and same["name"] == "sw25" and "there is no" not in same["note"]

    def taken(msg: dict, wait: float) -> object:
        raise Refused("routine name 'a' is taken (a.routine.json is there)", re="routines")

    with pytest.raises(Refused, match="is taken"):  # (another routine has the name: nothing is saved)
        asks.ask(
            cast(Client, SimpleNamespace(ask=taken)),
            {"type": "routines", "action": "save", "name": "a", "compiled": "c2"},
            1.0,
        )


def test_runs_list_can_be_narrowed():
    runs = [{"name": "sw-2"}, {"name": "hold-1"}, {"name": "sw-1"}]
    got = {"runs": runs, "routines": [{"name": "sw"}]}
    assert asks.runs_picked(got) is got
    assert asks.runs_picked(got, name="sw", last=1) == {"runs": [{"name": "sw-2"}], "of": 3}


def test_a_run_says_in_one_line_whether_its_numbers_count():
    loop = {
        "ticks": 8000,
        "overruns": 40,
        "skipped": 2,
        "load1": 7.3,
        "valid": False,
        "why": "the computer was loaded, run it again",
    }
    line = reasons.counts_line({"loop": loop})
    assert line is not None and line.startswith("no (42 of 8000") and line.endswith("run it again")
    assert reasons.counts_line({}) is None


def test_a_loop_with_unmeasured_skipped_names_the_overruns_alone():
    """#1725: skipped=None (the daemon counts none) must not be added in as a measured 0: the line names the overruns it rests on."""
    loop = {
        "ticks": 8000,
        "overruns": 40,
        "skipped": None,
        "load1": 7.3,
        "valid": True,
        "why": None,
    }
    line = reasons.counts_line({"loop": loop})
    assert line is not None and "40 of 8000 host ticks late" in line and "not measured" in line, line


def test_readiness_says_who_is_busy():
    view = {
        "ok": False,
        "missing": [{"code": "busy", "why": "a move or a script is running"}, {"code": "no_ball", "why": "w"}],
    }
    named = asks.readiness_holder(
        {"modes": {"balance": view}}, None, "page #6 running `run long-sweep` holds the lease"
    )
    why = [m["why"] for m in named["modes"]["balance"]["missing"]]
    assert why == ["a move or a script is running: page #6 running `run long-sweep` holds the lease", "w"]
    assert asks.readiness_holder(view, "balance", None) is view


def test_a_wait_that_times_out_says_who_holds_it_up_and_which_wait_would_work():
    host = {"mode": "script", "script": {"name": "routine", "elapsed": 19.0, "T": 120.0}, "power": {"state": "on"}}
    frame = {"t": 80.0, "host": host, "lease": {"holder": 6, "who": "run long-sweep", "ttl": 3.0}}
    c = cast(Client, SimpleNamespace(frame=lambda: frame, you=3, who=None))
    said = asks.wait_late(c, "stopped", 30.0)
    assert "`wait idle`" in said and "`--timeout S`" in said and "another page (#6, `run long-sweep`)" in said
    assert "power state (now on" in said and "101 s of state.t left" in said
    # state.t ran 18 s in 30 s of wall clock: the 101 s left need 202 s of --timeout
    assert "`--timeout 202` covers it" in asks.wait_late(c, "idle", 30.0, 62.0)
    assert "still moving after" in asks.wait_late(c, "idle", 30.0)


def test_runs_frames_prints_each_frames_time_and_poses_and_the_whole_frame_only_when_asked():
    """A cold agent cut a frame's joint vectors with `head`, then asked again with `grep` for the two poses."""
    frame = {
        "t": 1.0,
        "q": [0.1] * 60,
        "host": {"setpoint": [1.0], "pose": [2.0], "q": [3.0], "script": {"name": "w", "elapsed": 0.5, "T": 2.0}},
    }
    doc = {"name": "r", "T": 2.0, "frames": [frame]}
    got = asks.route_brief("/api/runs/{name}/frames", doc, False)
    assert (
        got["frames"] == [{"t": 1.0, "setpoint": [1.0], "pose": [2.0], "script_s": 0.5}]
        and got["T"] == 2.0
        and "--full" in got["note"]
    )
    assert asks.route_brief("/api/runs/{name}/frames", doc, True) is doc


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


def test_a_trials_late_ticks_are_said_of_the_plates_numbers_not_of_the_verdict():
    """An agent read `no ... run it again` beside a passing `overrun` check: two ceilings, and nothing said which judged the trial."""
    loop = {"ticks": 1000, "overruns": 3, "valid": False, "why": "0.30 % late: run it again"}
    got = trials.plate_brief({"name": "b", "tracking": {"track_mm": {"max": 1.0}, "loop": loop}})["tracking"]["counts"]
    assert got.startswith(
        "of track_mm/track_deg here, not the trial's verdict (`checks`): no (3 of 1000 host ticks late"
    )


def test_a_new_emulator_is_waited_for_so_that_the_next_command_finds_it():
    """A cold agent's `sim place` right after `sim kind` met `no emulator in this session`."""
    frames = [
        {"host": {"power": {"state": "fault", "fault": "no device: a new emulator is starting"}}},
        {"host": {"power": {"state": "stopped"}}},
    ]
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
    c = cast(Client, SimpleNamespace(frame=lambda: frame, you=None, who=None))
    assert "does not turn the drives on: `power enable`" in asks.wait_late(c, "on", 15.0)


def test_readiness_says_what_is_running_with_or_without_another_holder():
    view = {"ok": False, "missing": [{"code": "busy", "why": "a move or a script is running"}]}
    what = "Routine wave is running, 12 s left"
    assert (
        asks.readiness_holder(view, "balance", None, what)["missing"][0]["why"]
        == f"a move or a script is running: {what}"
    )
    both = asks.readiness_holder(view, "balance", "page #6 holds the lease", what)["missing"][0]["why"]
    assert both == f"a move or a script is running: {what}: page #6 holds the lease"


def test_run_help_says_it_takes_the_plate_home_first_and_what_the_reply_says_of_that():
    """#1102: a run ends at its last pose, so `run` takes the plate home itself and says so."""
    [row] = [v for v in verbtable.VERBS if v.cli and v.cli.startswith("run [NAME]")]
    assert "starts from home and ends at its last pose" in row.summary
    assert "The CLI first runs `move --target home`" in row.summary
    assert "a Stop cancels the run" in row.summary
    assert "result.moved_home_first" in row.summary
