"""host/client/digest.py and host/client/envelope.py: what an agent reads at the end of every command (one document, one digest, an exit code that says how it ended)."""

import json
import threading
from typing import Any, cast

import pytest

from host.client import cli, envelope
from host.base.refused import Refused
from host.client.api import Client
from host.client.digest import STOPPED, digest
from host.safety.boardstate import STATES
from space.scene import home_pose


def _frame(**host) -> dict:
    power = {
        "state": "fault",
        "drives": ["off", "off", "on", "off", "off", "off"],
        "fault": "leg 2: disabled (0x3A = 0) while on",
        "held": None,
        "next": ["power release", "power enable (once off)"],
    }
    h = {
        "mode": "idle",
        "pose": [0.0001234, 0, 135.0, 0, 0, 0],
        "lost": None,
        "unreachable": False,
        "cancelled": None,
        "move": None,
        "script": None,
        "stream": None,
        "limit": None,
        "recording": None,
        "power": power,
    }
    return {"t": 12.34567, "driver": None, "lease": {"holder": None, "who": None, "ttl": None}, "host": {**h, **host}}


def test_a_digest_says_what_is_wrong_and_the_way_back():
    d = digest(_frame())
    assert d["power"] == "fault" and d["fault"].startswith("leg 2") and d["next"] == ["power release", "power enable (once off)"]
    assert d["drives"][2] == "on" and d["pose"][0] == 0.0 and d["t"] == 12.346
    assert not {"move", "script", "lost", "held", "cancelled"} & d.keys()  # (a quiet machine is a short line)


def test_a_digest_says_how_the_motor_supply_stands_where_the_board_has_a_switch():
    power = _frame()["host"]["power"]
    assert digest(_frame(power={**power, "motor": "off"}))["motor"] == "off"
    assert "motor" not in digest(_frame(power={**power, "motor": None})) and "motor" not in digest(_frame())


def test_a_digest_names_the_roll_and_pitch_that_are_level_to_gravity():
    d = digest(_frame(), {"level": {"rp": [1.19, -1.07], "why": None}})
    assert d["level"] == [1.19, -1.07] and "level_why" not in d
    stale = digest(_frame(), {"level": {"rp": [0.0, 0.0], "why": "older than the zeros"}})
    assert stale["level"] == [0.0, 0.0] and stale["level_why"] == "older than the zeros"
    assert "level" not in digest(_frame())


def test_a_digest_names_the_home_its_pose_is_read_against_when_hello_gives_one():
    assert "home" not in digest(_frame())  # (no hello, no reference: nothing is said)
    assert digest(_frame(), {"home": home_pose().tolist()})["home"] == [round(float(x), 3) for x in home_pose()]  # (the built home, from the space, not copied)


def test_a_digest_carries_what_is_under_way_and_why_it_cannot_drive():
    d = digest(_frame(move={"progress": 0.5, "T": 2.0}, lost="no encoder reads yet from legs [1]", cancelled="a Stop", unreachable=True))
    assert d["move"] == {"progress": 0.5, "T": 2.0} and d["lost"].startswith("no encoder reads") and d["cancelled"] == "a Stop" and d["unreachable"] is True


def test_the_documents_and_their_exit_codes(capsys):
    envelope.emit(envelope.success("status", None, {"power": "off"}))
    assert json.loads(capsys.readouterr().out) == {"ok": True, "verb": "status", "state": {"power": "off"}}
    for code, rc in (("refused", 2), ("timeout", 3), ("connection", 4), ("failed", 1), ("usage", 64)):
        with pytest.raises(SystemExit) as e:
            envelope.emit(envelope.failure("x", code, "why", None, cause=None))
        doc = json.loads(capsys.readouterr().out)
        assert e.value.code == rc and doc["error"] == {"code": code, "message": "why"}


def test_a_usage_error_is_a_document_not_a_traceback(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["run", "--traj", "/nonexistent/traj.json"])
    doc = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert e.value.code == envelope.USAGE and doc["error"]["code"] == "usage" and "/nonexistent/traj.json" in doc["error"]["message"]


class _Moved:
    """A client whose host reports a move that ends 3 mm short of its target (a stop, a fault): the outcome says so and why."""

    def __init__(self, pose, fault=None):
        self.f = {
            "t": 5.0,
            "host": {"move": None, "pose": pose, "lost": None, "cancelled": None, "power": {"state": "fault" if fault else "on", "fault": fault}},
        }
        self.trace = [(4.5 + 0.1 * i, pose, pose, 12.0) for i in range(6)]  # (the frames that came: the plate stood where it ends)
        self.ticks: list = []  # (t, overruns, skipped) of the tick as each frame said
        self._cv = threading.Condition()

    def frame(self, fresh=False, timeout=5.0):
        return self.f

    def wait_for(self, pred, timeout=20.0):
        return pred(self.f) or True

    finish_move = Client.finish_move
    arrival = Client.arrival


def test_a_move_that_stops_short_says_so_and_why():
    done = _Moved([0, 0, 10.0, 0, 0, 0]).finish_move({"T": 1.0}, [0, 0, 10, 0, 0, 0], t_cmd=4.5)
    assert done["outcome"] == "done" and done["score"]["final_mm"] == 0.0 and done["score"]["samples"] == 6
    assert done["score"]["read"] == {
        "limit_ms": 100.0,
        "age_ms": {"max": 12.0, "p95": 12.0, "at_s": 0.0},
        "stale_share": 0.0,
    }  # (the frames' readAge: no cranks in a live frame)
    short = _Moved([0, 0, 7.0, 0, 0, 0], fault="stall trip (0x9D)").finish_move({"T": 1.0}, [0, 0, 10, 0, 0, 0], t_cmd=4.5)
    assert short["outcome"] == "short" and short["score"]["final_mm"] == 3.0 and short["why"] == "stall trip (0x9D)"
    assert short["score"]["settle_s"] is None and short["score"]["late_s"] is None  # (never settled at the target: said so, not estimated)


def test_a_refused_routine_names_the_home_pose_and_move_takes_home_for_a_target():
    class Hub:
        you = None

        def hello(self):
            return {"home": home_pose().tolist()}

        def frame(self, fresh=False, timeout=5.0):
            return _frame()

    refused = Refused("not at home: Move home first (a crank is 12.41° from its home)", re="script")
    doc = cli.failure_doc("run", refused, cast(Client, Hub()))
    assert doc["error"]["home"] == home_pose().tolist()
    other = cli.failure_doc("run", Refused("no lease", re="script"), cast(Client, Hub()))
    assert "home" not in other["error"]
    msg = cli.message(cli.parser().parse_args(["move", "--target", "home"]))
    assert msg["target"] == "home"


@pytest.mark.parametrize(
    "host, is_busy",
    [
        ({}, False),  # (quiet idle)
        ({"move": {"progress": 0.1}}, True),
        ({"script": {"name": "x"}}, True),
        ({"stream": {"moving": True}}, True),
        ({"stream": {"moving": False}}, False),  # (a stream at rest is not a motion under way)
        ({"mode": "balance"}, True),  # (a trial has no key of its own: the mode alone)
    ],
)
def test_busy_is_a_motion_under_way(host, is_busy):
    d = digest(_frame(**host))
    assert d["busy"] is is_busy


def test_drives_are_said_only_when_they_differ_and_what_holds_or_blocks_is_said_when_it_does():
    quiet = _frame()
    quiet["host"]["power"] = {**quiet["host"]["power"], "state": "on", "drives": ["on"] * 6, "fault": None}
    assert "drives" not in digest(quiet)  # (six alike say nothing the state does not)
    loud = _frame(zeros={"unverified": True, "reason": "the zeros are not checked"})
    loud["host"]["power"] = {**loud["host"]["power"], "held": "turn_doubt: leg 3"}
    loud["lease"] = {"holder": "abc", "who": "agent-7", "ttl": 4.0}
    d = digest(loud)
    assert d["held"] == "turn_doubt: leg 3" and d["zeros"] == "the zeros are not checked" and "running `agent-7`" in d["lease"]
    assert "zeros" not in digest(_frame(zeros={"unverified": False, "reason": None}))


def test_a_digest_carries_a_stream_limit_and_what_the_drives_wait_for_only_while_they_hold():
    assert digest(_frame(limit="the stream's budget at z 120"))["limit"] == "the stream's budget at z 120"
    waiting = _frame()
    waiting["host"]["power"] = {**waiting["host"]["power"], "waiting": "legs [2] have not answered"}
    assert digest(waiting)["waiting"] == "legs [2] have not answered"
    quiet = digest(_frame())
    assert "limit" not in quiet and "waiting" not in quiet


def test_a_stopped_or_tripped_machine_says_what_that_is_and_the_way_on():
    """(#744: this test was deleted by 16d7ccefd without a word, and nothing else read the line an agent gets at a stop.) The stopped text names the
    agent's verbs (`power enable`, `power release`), the page's words for the same state are host/safety/boardstate.py's."""
    assert "stopped" not in digest({**_frame(), "board": {"state": "on", "why": None, "legs": []}})
    stopped = digest({**_frame(), "board": {"state": "stopped", "why": None, "legs": []}})["stopped"]
    why = stopped["why"]
    assert stopped["cause"] == "unknown" and why == STOPPED and "braked and holding" in why and "power enable" in why and "power release" in why
    by = digest({**_frame(), "board": {"state": "stopped", "cause": "agent", "why": "w", "legs": []}})["stopped"]
    assert by == {"cause": "agent", "why": "w"}
    tripped = digest({**_frame(), "board": {"state": "tripped", "why": "acceleration cap at leg 2"}})["stopped"]
    assert tripped == {"cause": "trip", "why": "acceleration cap at leg 2"}
    said = digest({**_frame(), "board": {"state": "tripped", "why": None}})["stopped"]["why"]
    assert STATES["tripped"]["means"] in said and STATES["tripped"]["next"] in said  # (no reason given: what a trip is and the way on)


class _Seen(_Moved):
    """_Moved whose host block has more (a limit, a stream) and whose waits answer what the frame shows."""

    def __init__(self, pose, extra=None, state="on", fault=None):
        super().__init__(pose, fault=fault)
        self.f["host"].update({"limit": None, "stream": None, **(extra or {})})
        self.f["host"]["power"]["state"] = state

    def wait_for(self, pred, timeout=20.0):
        return bool(pred(self.f))

    follow_stream = Client.follow_stream


@pytest.mark.parametrize(
    "extra, state, why",
    [
        ({"lost": "no encoder reads yet from legs [1]"}, "on", "no encoder reads yet from legs [1]"),
        ({"cancelled": "a Stop"}, "on", "a Stop"),
        ({"limit": "the stream's budget at z 120"}, "on", "the stream's budget at z 120"),
        ({}, "off", "the machine is off"),
    ],
)
def test_a_move_that_stops_short_names_the_first_of_lost_cancelled_limit_then_the_power_state(extra, state, why):
    m = _Seen([0, 0, 7.0, 0, 0, 0], extra=extra, state=state)
    assert m.finish_move({"T": 1.0}, [0, 0, 10, 0, 0, 0], t_cmd=4.5)["why"] == why


def test_a_stream_waits_to_see_the_filter_move_then_for_it_to_stop():
    """The two predicates follow_stream hands arrival(): began (the stream is moving) and ended (it is there and not moving)."""
    seen: list = []

    class Rec(_Seen):
        def wait_for(self, pred, timeout=20.0):
            seen.append(pred)
            return True

    Rec([0, 0, 10.0, 0, 0, 0], extra={"stream": {"moving": False}}).follow_stream([0, 0, 10, 0, 0, 0], timeout=0.1, t_cmd=4.5)
    began, ended = seen[:2]
    on, off, none = ({"host": {"stream": s}} for s in ({"moving": True}, {"moving": False}, None))
    assert began(on) is True and began(off) is False and began(none) is False
    assert ended(on) is False and ended(off) is True and ended(none) is False


def test_a_stream_is_done_when_its_filter_has_stopped_and_a_moving_one_has_not_ended():
    arrived = _Seen([0, 0, 10.0, 0, 0, 0], extra={"stream": {"moving": False}})
    assert arrived.follow_stream([0, 0, 10, 0, 0, 0], timeout=0.1, t_cmd=4.5)["outcome"] == "done"
    short = _Seen([0, 0, 7.0, 0, 0, 0], extra={"stream": {"moving": False}, "limit": "the stream's budget"})
    out = short.follow_stream([0, 0, 10, 0, 0, 0], timeout=0.1, t_cmd=4.5)
    assert out["outcome"] == "short" and out["why"] == "the stream's budget"
    with pytest.raises(TimeoutError, match="the stream did not end"):
        _Seen([0, 0, 10.0, 0, 0, 0], extra={"stream": {"moving": True}}).follow_stream([0, 0, 10, 0, 0, 0], timeout=0.1, t_cmd=4.5)


def test_a_digest_says_where_the_ball_is_only_while_there_is_one():
    frame = _frame()
    assert "ball" not in digest(frame)
    assert "ball" not in digest({**frame, "sim": {"ball": None}})
    assert digest({**frame, "sim": {"ball": {"pos": [19.987, 10.023, 243.394], "quat": [1, 0, 0, 0]}}})["ball"] == [20.0, 10.0, 243.4]


def test_a_move_short_with_no_fault_says_what_the_frames_do_show():
    """#683: `why: null` left an agent guessing; the late reads, or the distance the plate stopped at, are said."""
    from host.client.reasons import late_reads

    out = _Seen([0, 0, 7.0, 0, 0, 0]).finish_move({"T": 1.0}, [0, 0, 10, 0, 0, 0], t_cmd=4.5)
    assert out["outcome"] == "short" and "no fault, loss, cancel or limit" in out["why"] and "3.00 mm" in out["why"]
    late = {"read": {"limit_ms": 100.0, "age_ms": {"max": 112.5, "p95": 110.0}, "stale_share": 1.0}}
    assert "older than 100 ms for 100% of it" in (late_reads(late) or "") and "behind real time" in (late_reads(late) or "")
    assert late_reads({"read": {"limit_ms": 100.0, "age_ms": None, "stale_share": 0.0}}) is None and late_reads({}) is None


def test_a_digest_gives_the_balls_speed_so_that_rest_can_be_told():
    ball = {"pos": [0, 0, 243.4], "vel": [3.0, 4.0, 0.0]}
    assert digest({**_frame(), "sim": {"ball": ball}})["ball_mm_s"] == 5.0
    assert digest({**_frame(), "sim": {"ball": {"pos": [0, 0, 243.4], "vel": [0.3, 0.4, 0.0]}}})["ball_at_rest"] is True
    assert digest({**_frame(), "sim": {"ball": ball}})["ball_at_rest"] is False
    assert "ball_mm_s" not in digest({**_frame(), "sim": {"ball": {"pos": [0, 0, 243.4]}}})


def test_a_digest_says_when_where_and_why_the_ball_left_the_world():
    gone = {"ago_s": 12.5, "at": [171.5, -57.7, 177.4], "why": "left the plate and reached the table"}
    d = digest({**_frame(), "sim": {"ball": None, "gone": gone}})
    assert d["ball_gone"] == gone and "ball" not in d
    assert "ball_gone" not in digest({**_frame(), "sim": {"ball": {"pos": [0, 0, 243.4]}, "gone": None}})


def test_a_move_that_arrived_on_late_reads_says_so_beside_done():
    """#683: `done` with every read older than the firmware's limit is the encoders' FK of a stale read: the result carries `warning`."""
    m = _Seen([0, 0, 10.0, 0, 0, 0])
    m.trace = [(t, p, s, 120.0) for t, p, s, _ in m.trace]  # (readAge in ms: 120 against the 100 ms limit)
    out = m.finish_move({"T": 1.0}, [0, 0, 10, 0, 0, 0], t_cmd=4.5)
    assert out["outcome"] == "done" and "behind real time" in out["warning"] and "why" not in out
    m = _Seen([0, 0, 7.0, 0, 0, 0])
    m.trace = [(t, p, s, 120.0) for t, p, s, _ in m.trace]
    out = m.finish_move({"T": 1.0}, [0, 0, 10, 0, 0, 0], t_cmd=4.5)
    assert out["outcome"] == "short" and "behind real time" in out["warning"] and "why" in out


def test_any_stale_read_marks_the_score_and_only_a_mostly_stale_one_blames_the_host():
    """#683, #635: a few old reads already count their age as plate error; `runs get` says so beside the score."""
    from host.client.asks import run_brief
    from host.client.reasons import late_reads, stale_reads

    some = {"read": {"limit_ms": 100.0, "age_ms": {"max": 501.3}, "stale_share": 0.08}}
    said = stale_reads(some) or ""
    assert "older than 100 ms for 8% of it" in said and "501.3" in said and "behind real time" not in said
    assert late_reads(some) is None
    assert "under 1%" in (stale_reads({"read": {"limit_ms": 100.0, "stale_share": 0.002}}) or "")
    assert stale_reads({"read": {"limit_ms": 100.0, "stale_share": 0.0}}) is None and stale_reads({}) is None
    assert run_brief("/runs/{name}.json", {"meta": {"tracking": some}})["warning"] == said
    assert "warning" not in run_brief("/runs/{name}.json", {"meta": {"tracking": None}})


def test_the_frames_gone_block_is_an_age_not_the_plants_clock():
    from host.emu import emuworld

    w = {"t": 136.531, "gone": {"t": 130.141, "at": [1.0, 2.0, 3.0], "why": "removed"}}
    assert emuworld.gone_block(w) == {"ago_s": 6.39, "at": [1.0, 2.0, 3.0], "why": "removed"}
    assert emuworld.gone_block({"t": 5.0, "gone": None}) is None


def test_a_late_tick_is_said_only_for_what_ran_late_during_the_motion():
    """#683, #720: the host's tick counts since the hub started; a long-running hub's old overruns are not this move's."""
    from host.client.reasons import behind

    tick = {"n": 5000, "overruns": 112, "skipped": 3, "max_ms": 240.4}
    assert behind({}, [(1.0, 0, 0)]) is None and behind({"tick": tick}, []) is None  # (no tick block, or no frame before the motion to difference from)
    assert behind({"tick": tick}, [(1.0, 112, 3)]) is None  # (all of it was there before the motion began)
    said = behind({"tick": tick}, [(1.0, 100, 3)]) or ""
    assert "12 overruns" in said and "0 skipped" in said and "240 ms" in said and "since the hub" not in said
    m = _Seen([0, 0, 7.0, 0, 0, 0], extra={"tick": {"n": 500, "overruns": 12, "skipped": 0, "max_ms": 80.0}})
    m.ticks = [(4.0, 2, 0), (5.0, 12, 0)]  # (the frame before t_cmd 4.5 had 2: 10 ran late since)
    assert "10 overruns" in m.finish_move({"T": 1.0}, [0, 0, 10, 0, 0, 0], t_cmd=4.5)["why"]
    m.ticks = [(4.0, 12, 0), (5.0, 12, 0)]
    assert "tick ran late" not in m.finish_move({"T": 1.0}, [0, 0, 10, 0, 0, 0], t_cmd=4.5)["why"]


def test_a_recording_without_out_is_its_facts_and_score_not_its_megabytes():
    from host.client.asks import run_brief

    doc = {
        "name": "r",
        "t": list(range(3988)),
        "meta": {"ended": "done", "streams": {"imu": {"t": list(range(500))}}},
        "extra": {"read": list(range(3988)), "few": [1, 2]},
    }
    out = run_brief("/runs/{name}.json", doc)
    assert (
        out["t"] == {"n": 3988}
        and out["meta"] == {"ended": "done", "streams": {"imu": {"t": {"n": 500}}}}
        and out["extra"] == {"read": {"n": 3988}, "few": [1, 2]}
        and "--out" in out["note"]
    )
    assert run_brief("/api/robot", doc) is doc


def test_a_run_whose_score_rests_on_old_reads_is_marked():
    """#683: `run` handed on the recording's score with no word that it cannot be judged."""
    from typing import cast

    from host.client import trials
    from host.client.api import Client
    from tests.test_client_hub import Runner

    class Stale(Runner):
        def wait_recorded(self, name, timeout=60.0):
            read = {"limit_ms": 100.0, "age_ms": {"max": 501.3}, "stale_share": 0.08}
            return {"name": name, "samples": 7, "ended": "done", "tracking": {"read": read}}

    done = trials.run_script(cast(Client, Stale({"name": "w", "kind": "script", "t": 1.0})), {"type": "script", "routine": "wobble"}, 5.0)
    assert "older than 100 ms for 8% of it" in done["warning"]


def test_readiness_beside_the_drives_that_are_not_on():
    from host.client.asks import readiness_power

    ok = {"ok": True, "missing": []}
    doc = {"modes": {"idle": ok, "move": ok, "balance": {"ok": False, "missing": [{"code": "ball"}]}}}
    assert readiness_power(doc, None, "on", []) is doc
    out = readiness_power(doc, None, "stopped", ["power enable"])["modes"]
    assert out["idle"] == ok and out["balance"] == doc["modes"]["balance"]  # (balance's own list says its power)
    off = {"code": "power", "why": "the machine is stopped: `power enable` first"}
    assert out["move"] == {"ok": False, "missing": [off]} == readiness_power(ok, "move", "stopped", ["power enable"])


def test_runs_list_says_outright_whether_a_run_was_tripped():
    from host.client.asks import tripped

    got = tripped({"runs": [{"name": "a", "ended": "done"}, {"name": "b", "ended": "guard: leg 3 past its limit"}], "routines": []})
    assert [r["trip"] for r in got["runs"]] == [None, "guard: leg 3 past its limit"]
    cut = tripped({"runs": [{"name": "c", "ended": None, "legacy": True}, {"name": "d"}]})  # (#763: no end line is not "ran to its end")
    assert all(r["trip"].startswith("unknown") for r in cut["runs"])


def test_a_ball_is_at_rest_under_one_mm_per_second_and_wait_takes_only_known_states():
    from host.client.digest import ball_at_rest

    assert ball_at_rest({"sim": {"ball": {"pos": [0, 0, 243.4], "vel": [0.3, 0.4, 0.0]}}}) is True
    assert ball_at_rest({"sim": {"ball": {"pos": [0, 0, 243.4], "vel": [3.0, 4.0, 0.0]}}}) is False
    assert ball_at_rest({"sim": {"ball": None}}) is False and ball_at_rest({}) is False
    ap = cli.parser()
    assert ap.parse_args(["wait", "ball_at_rest"]).state == "ball_at_rest"
    with pytest.raises(SystemExit):  # (an unknown state is a usage error that lists the valid ones, not a wait that never ends)
        ap.parse_args(["wait", "nonsense"])


def test_wait_ball_at_rest_needs_half_a_second_of_rest_not_one_slow_frame():
    """Round 10: a bounce's apex (3.3 mm/s one frame) made `wait ball_at_rest` answer ok while the ball was still moving."""
    from host.client.digest import RestHold

    def frame(t: float, vel: list) -> dict:
        return {"t": t, "sim": {"ball": {"pos": [0, 0, 243.4], "vel": vel}}}

    hold = RestHold()
    assert [
        hold(frame(t, v)) for t, v in [(0.0, [0.2, 0, 0]), (0.2, [0.1, 0, 0]), (0.3, [3.3, 0, 0]), (0.4, [0.1, 0, 0]), (0.8, [0.1, 0, 0]), (0.95, [0.1, 0, 0])]
    ] == [False, False, False, False, False, True]
    assert RestHold()({"t": 1.0, "sim": {"gone": {"ago_s": 0.1, "at": [0, 0, 0], "why": "left the plate"}}}) is True  # (nothing to wait for)


def test_wait_ball_at_rest_says_when_it_came_to_rest_and_whether_it_was_seen_moving():
    """Round 11: the answer carries the time; #824: `since` is the first frame the wait looked at when the ball was at rest already, and says so."""
    from host.client.digest import RestHold

    still, moving = [0.1, 0, 0], [3.3, 0, 0]

    def ball(t: float, v: list) -> dict:
        return {"t": t, "sim": {"ball": {"pos": [0, 0, 243.4], "vel": v}}}

    already = RestHold()
    assert [already(ball(t, still)) for t in (10.0, 10.3, 10.6)] == [False, False, True]
    assert already.since == 10.0 and already.moving is False  # (at rest when the wait began: it came to rest at or before 10.0)
    came = RestHold()
    assert [came(ball(t, v)) for t, v in [(0.0, moving), (0.2, still), (0.4, still), (0.8, still)]] == [False, False, False, True]
    assert came.since == 0.2 and came.moving is True


def test_wait_ball_at_rest_names_a_paused_world_and_a_missing_ball_at_once():
    """#824: a paused world's frame time stands still and a world without a ball never rests: both return the reason, not after the timeout."""
    from host.client.digest import RestHold

    paused = {"t": 5.0, "paused": True, "sim": {"ball": {"pos": [0, 0, 243.4], "vel": [0.1, 0, 0]}}}
    hold = RestHold()
    assert hold(paused) is True and hold.blocker is not None and hold.blocker[0] == "paused" and "sim pause" in hold.blocker[1]
    nothing = RestHold()
    assert nothing({"t": 5.0, "sim": {}}) is True and nothing.blocker is not None and nothing.blocker[0] == "no_ball"
    gone = RestHold()
    assert gone({"t": 5.0, "sim": {"gone": {"ago_s": 0.1, "at": [0, 0, 0], "why": "left the plate"}}}) is True
    assert gone.blocker is not None and "left the plate" in gone.blocker[1]


def test_wait_answers_say_when_and_a_timeout_says_what_was_seen():
    from host.client.asks import wait_late

    class Stub:
        rest_since, rest_moving, frame_ = 74.0, True, {"t": 80.0, "sim": {"ball": {"pos": [0, 0, 243.4], "vel": [3.0, 4.0, 0.0]}}, "host": {"mode": "idle"}}
        you = 3

        def wait(self, state: str, timeout: float) -> bool:
            return state != "on"

        def frame(self) -> dict:
            return self.frame_

    ns = cli.parser().parse_args(["wait", "ball_at_rest"])
    assert cli.wait_answer(cast(Any, Stub()), ns) == {"ball_at_rest_since_t": 74.0, "seen_moving": True}
    assert cli.wait_answer(cast(Any, Stub()), cli.parser().parse_args(["wait", "off"])) is None
    with pytest.raises(envelope.Fail) as late:  # (the timeout branch: the message says what the frame said, 5.0 mm/s, and that a paused world stands still)
        cli.wait_answer(cast(Any, Stub()), cli.parser().parse_args(["wait", "on"]))
    assert "not on after" in str(late.value)
    said = wait_late(cast(Any, Stub()), "ball_at_rest", 20.0)
    assert "still moving (5.0 mm/s)" in said and "paused" in said


def test_a_leg_that_was_never_read_is_named_and_the_host_is_not_blamed():
    """#765: a silent drive read `up to None ms: the host was behind real time`."""
    from host.client.reasons import late_reads, stale_reads

    ok = {"max": 12.0, "p95": 10.0}
    silent = {"read": {"limit_ms": 100.0, "age_ms": None, "stale_share": 1.0, "legs_ms": [ok, ok, None, ok, ok, ok]}}
    said = stale_reads(silent) or ""
    assert "no encoder read from leg 2 " in said and "host" not in said and "None" not in said
    assert late_reads(silent) == said
    unknown = stale_reads({"read": {"limit_ms": 100.0, "age_ms": None, "stale_share": 1.0}}) or ""
    assert "no encoder read yet" in unknown and "host" not in unknown and "None" not in unknown


def test_a_ball_that_left_is_told_so_a_wait_for_its_rest_can_stop():
    from host.client.digest import ball_left

    gone = {"ago_s": 1.5, "at": [1, 2, 3], "why": "left the plate and reached the table"}
    assert ball_left({"sim": {"ball": None, "gone": gone}}) == gone
    assert ball_left({"sim": {"ball": {"pos": [0, 0, 243.4]}, "gone": gone}}) is None and ball_left({}) is None


def test_wait_ball_at_rest_counts_the_hold_inclusive_of_its_last_instant():
    """Exactly BALL_REST_HOLD_S of rest is rest (`>=`); a hair under it is not."""
    from host.client.digest import BALL_REST_HOLD_S, RestHold

    def frame(t: float) -> dict:
        return {"t": t, "sim": {"ball": {"pos": [0, 0, 243.4], "vel": [0.1, 0, 0]}}}

    hold = RestHold()
    assert hold(frame(2.0)) is False and hold(frame(2.0 + BALL_REST_HOLD_S - 1e-3)) is False
    assert hold(frame(2.0 + BALL_REST_HOLD_S)) is True
