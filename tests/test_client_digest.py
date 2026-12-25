"""host/client/digest.py and host/client/envelope.py: what an agent reads at the end of every command (one document, one digest, an exit code that says how it ended)."""

import json
import threading
from typing import cast

import pytest

from host.client import cli, envelope
from host.client.api import Client
from host.client.digest import PARK_THEN, STOPPED, digest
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
    assert (
        d["power"] == "fault"
        and d["fault"].startswith("leg 2")
        and d["next"] == ["power release", "power enable (once off)"]
    )
    assert d["drives"][2] == "on" and d["pose"][0] == 0.0 and d["t"] == 12.346
    assert not {"move", "script", "lost", "held", "cancelled"} & d.keys()  # (a quiet machine is a short line)


def test_a_digest_says_how_the_motor_supply_stands_where_the_board_has_a_switch():
    power = _frame()["host"]["power"]
    assert digest(_frame(power={**power, "motor": "off"}))["motor"] == "off"
    assert "motor" not in digest(_frame(power={**power, "motor": None})) and "motor" not in digest(_frame())


def test_a_digest_says_what_the_moving_gyro_alarm_is_doing_while_it_is_not_idle():
    """#1617: a blind alarm catches nothing, so the digest names it (watching, or blind and why), and says nothing while the machine is not driven."""
    assert "gyro" not in digest(_frame()) and "gyro" not in digest(_frame(link={"gyro_state": "idle"}))
    assert digest(_frame(link={"gyro_state": "watching", "gyro_resid_deg": 0.2}))["gyro"] == "watching"
    blind = digest(_frame(link={"gyro_state": "blind: gyro range not confirmed", "gyro_resid_deg": None}))
    assert blind["gyro"] == "blind: gyro range not confirmed"
    assert "gyro" not in digest(_frame(link={"gyro_state": None}))


def test_a_digest_names_the_roll_and_pitch_that_are_level_to_gravity():
    d = digest(_frame(), {"level": {"rp": [1.19, -1.07], "why": None}})
    assert d["level"] == [1.19, -1.07] and "level_why" not in d
    stale = digest(_frame(), {"level": {"rp": [0.0, 0.0], "why": "older than the zeros"}})
    assert stale["level"] == [0.0, 0.0] and stale["level_why"] == "older than the zeros"
    unknown = digest(_frame(), {"level": {"rp": [None, None], "why": "ValueError: not JSON"}})
    assert (
        "level" not in unknown and unknown["level_why"] == "ValueError: not JSON"
    )  # (unknown is not 0.0: skipped, why kept)
    partial = digest(_frame(), {"level": {"rp": [1.19, None], "why": "ValueError: not JSON"}})
    assert "level" not in partial and partial["level_why"] == "ValueError: not JSON"
    assert "level" not in digest(_frame())


def test_a_digest_names_the_home_its_pose_is_read_against_when_hello_gives_one():
    assert "home" not in digest(_frame())  # (no hello, no reference: nothing is said)
    assert digest(_frame(), {"home": home_pose().tolist()})["home"] == [
        round(float(x), 3) for x in home_pose()
    ]  # (the built home, from the space, not copied)


def test_a_digest_carries_what_is_under_way_and_why_it_cannot_drive():
    d = digest(
        _frame(
            move={"progress": 0.5, "T": 2.0},
            lost="no encoder reads yet from legs [1]",
            cancelled="a Stop",
            unreachable=True,
        )
    )
    assert (
        d["move"] == {"progress": 0.5, "T": 2.0}
        and d["lost"].startswith("no encoder reads")
        and d["cancelled"] == "a Stop"
        and d["unreachable"] is True
    )


def test_the_documents_and_their_exit_codes(capsys):
    envelope.emit(envelope.success("status", None, {"power": "off"}))
    assert json.loads(capsys.readouterr().out) == {"ok": True, "verb": "status", "state": {"power": "off"}}
    for code, rc in (("refused", 2), ("timeout", 3), ("connection", 4), ("failed", 1), ("usage", 64)):
        with pytest.raises(SystemExit) as e:
            envelope.emit(envelope.failure("x", code, "why", None, cause=None))
        doc = json.loads(capsys.readouterr().out)
        assert e.value.code == rc and doc["error"] == {"code": code, "message": "why"}


def _no_hub_connection(*args, **kwargs):
    raise AssertionError("invalid input must not connect to the hub")


def test_a_usage_error_is_a_document_not_a_traceback(capsys, tmp_path, monkeypatch):
    missing = tmp_path / "missing.bin"

    monkeypatch.setattr(cli, "Client", _no_hub_connection)
    with pytest.raises(SystemExit) as e:
        cli.main(["esp", "flash", str(missing)])
    doc = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert e.value.code == envelope.USAGE and doc["error"]["code"] == "usage"
    assert str(missing) in doc["error"]["message"]
    assert not missing.exists()


def test_retired_trajectory_option_is_reported_as_a_usage_error(capsys, monkeypatch):
    monkeypatch.setattr(cli, "Client", _no_hub_connection)
    with pytest.raises(SystemExit) as e:
        cli.main(["run", "--traj", "/nonexistent/traj.json"])
    doc = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert e.value.code == envelope.USAGE and doc["error"]["code"] == "usage"
    assert "--traj" in doc["error"]["message"]


class _Seen:
    """A client whose frames show a stream at rest with the plate at `pose`."""

    def __init__(self, pose, extra=None, state="on", fault=None):
        self.f = {
            "t": 5.0,
            "host": {
                "move": None,
                "stream": {"moving": False},
                "limit": None,
                "pose": pose,
                "lost": None,
                "cancelled": None,
                "power": {"state": "fault" if fault else state, "fault": fault},
                **(extra or {}),
            },
        }
        self.trace = [
            (4.5 + 0.1 * i, pose, pose, 12.0) for i in range(6)
        ]  # (the frames that came: the plate stood where it ends)
        self.ticks: list = []  # (t, overruns, skipped) of the tick as each frame said
        self._cv = threading.Condition()

    def frame(self, fresh=False, timeout=5.0):
        return self.f

    def wait_for(self, pred, timeout=20.0):
        return bool(pred(self.f))

    def stream_to_10(self) -> dict:
        return self.follow_stream([0, 0, 10, 0, 0, 0], timeout=0.1, t_cmd=4.5)

    follow_stream = Client.follow_stream
    finish_move = Client.finish_move
    _job_end = Client._job_end
    _measured = Client._measured


def test_a_stream_that_stops_short_says_so_and_why():
    done = _Seen([0, 0, 10.0, 0, 0, 0]).stream_to_10()
    assert done["outcome"] == "done" and done["score"]["final_mm"] == 0.0 and done["score"]["samples"] == 6
    assert done["score"]["read"] == {
        "limit_ms": 100.0,
        "age_ms": {"max": 12.0, "p95": 12.0, "at_s": 0.0},
        "stale_share": 0.0,
    }  # (the frames' readAge: no cranks in a live frame)
    short = _Seen([0, 0, 7.0, 0, 0, 0], fault="stall trip (0x9D)").stream_to_10()
    assert short["outcome"] == "short" and short["score"]["final_mm"] == 3.0 and short["why"] == "stall trip (0x9D)"
    assert (
        short["score"]["settle_s"] is None and short["score"]["late_s"] is None
    )  # (never settled at the target: said so, not estimated)


class _Journal(_Seen):
    """A client whose hub answers `job boot-7` with `records`, one per ask."""

    def __init__(self, records, **kw):
        super().__init__([0, 0, 7.0, 0, 0, 0], **kw)
        self.records = list(records)

    def ask(self, msg):
        assert msg == {"type": "job", "job": "boot-7"}
        return self.records.pop(0)


def test_a_moves_outcome_is_its_own_jobs_record_whatever_another_move_said():
    ended = {"status": "ended", "outcome": "short", "stopped": True, "evidence": [{"pose": [0, 0, 8.0, 0, 0, 0]}]}
    other = {"moved": {"outcome": "done", "t": 100.0, "job": "boot-8"}}
    m = _Journal([{"status": "running"}, ended], extra=other)
    out = m.finish_move({"T": 1.0, "job": "boot-7"}, [0, 0, 10, 0, 0, 0], t_cmd=4.5)
    assert (out["outcome"], out["why"], out["pose"][2]) == ("short", "a Stop", 8.0) and not m.records


def test_a_done_move_still_gives_the_reason_its_record_has():
    ended = {"status": "ended", "outcome": "done", "evidence": [{"why": "a Stop, once there"}]}
    out = _Journal([ended]).finish_move({"T": 1.0, "job": "boot-7"}, [0, 0, 10, 0, 0, 0], t_cmd=4.5)
    assert (out["outcome"], out["why"]) == ("done", "a Stop, once there")


def test_a_hub_that_gives_no_job_id_is_said_to_be_unable_to_say_how_the_move_ended():
    out = _Journal([]).finish_move({"T": 1.0}, [0, 0, 10, 0, 0, 0], t_cmd=4.5)
    assert out["outcome"] == "unknown" and "cannot say" in out["why"]
    with pytest.raises(TimeoutError, match="did not end"):  # (not returned while the move is under way)
        _Journal([], extra={"move": {"progress": 0.5}}).finish_move({"T": 0.0}, [0, 0, 10, 0, 0, 0], 0.1, t_cmd=4.5)


def test_move_takes_home_for_a_target():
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
    assert (
        d["held"] == "turn_doubt: leg 3"
        and d["zeros"] == "the zeros are not checked"
        and "another page (#abc, `agent-7`)" in d["lease"]
    )
    assert "zeros" not in digest(_frame(zeros={"unverified": False, "reason": None}))


def test_a_digest_carries_a_stream_limit_and_what_the_drives_wait_for_only_while_they_hold():
    assert digest(_frame(limit="the stream's budget at z 120"))["limit"] == "the stream's budget at z 120"
    waiting = _frame()
    waiting["host"]["power"] = {**waiting["host"]["power"], "waiting": "legs [2] have not answered"}
    assert digest(waiting)["waiting"] == "legs [2] have not answered"
    quiet = digest(_frame())
    assert "limit" not in quiet and "waiting" not in quiet


def test_the_idle_parks_wait_on_a_pages_lease_is_left_out_and_on_a_bench_hold_is_said():
    """Three agents met `park.waits_for: page #N has control` after their own `sim place` and could not tell whether it blocked them."""
    assert "park" not in digest(_frame(park={"waits_for": "page #4 (a1b2) has control", "after_s": 600}))
    held = {"waits_for": "the bench is held by me (hands on the plate)", "after_s": 600}
    assert digest(_frame(park=held))["park"] == held | {"then": PARK_THEN}
    # REAL agentbench 12-14: `waits_for after_s 600` did not say what comes after the 600 s
    assert "releases the drives" in PARK_THEN
    counting = {"in_s": 40, "after_s": 600}
    assert digest(_frame(park=counting))["park"] == counting | {"then": PARK_THEN}
    pinned = {"why_not": "a Stop left the drives on"}
    assert digest(_frame(park=pinned))["park"] == pinned  # (nothing is coming: nothing to announce)


def test_a_stopped_or_tripped_machine_says_what_that_is_and_the_way_on():
    """(#744: this test was deleted by 16d7ccefd without a word, and nothing else read the line an agent gets at a stop.) The stopped text names the
    agent's verbs (`power enable`, `power release`), the page's words for the same state are host/safety/boardstate.py's."""
    assert "stopped" not in digest({**_frame(), "board": {"state": "on", "why": None, "legs": []}})
    stopped = digest({**_frame(), "board": {"state": "stopped", "why": None, "legs": []}})["stopped"]
    why = stopped["why"]
    assert (
        stopped["cause"] == "unknown"
        and why == STOPPED
        and "braked and holding" in why
        and "power enable" in why
        and "power release" in why
    )
    by = digest({**_frame(), "board": {"state": "stopped", "cause": "agent", "why": "w", "legs": []}})["stopped"]
    assert by == {"cause": "agent", "why": "w"}
    tripped = digest({**_frame(), "board": {"state": "tripped", "why": "acceleration cap at leg 2"}})["stopped"]
    assert tripped == {"cause": "trip", "why": "acceleration cap at leg 2"}
    said = digest({**_frame(), "board": {"state": "tripped", "why": None}})["stopped"]["why"]
    assert (
        STATES["tripped"]["means"] in said and STATES["tripped"]["next"] in said
    )  # (no reason given: what a trip is and the way on)


@pytest.mark.parametrize(
    "extra, state, why",
    [
        ({"lost": "no encoder reads yet from legs [1]"}, "on", "no encoder reads yet from legs [1]"),
        ({"cancelled": "a Stop"}, "on", "a Stop"),
        ({"limit": "the stream's budget at z 120"}, "on", "the stream's budget at z 120"),
        ({}, "off", "the machine is off"),
    ],
)
def test_a_stream_that_stops_short_names_the_first_of_lost_cancelled_limit_then_the_power_state(extra, state, why):
    m = _Seen([0, 0, 7.0, 0, 0, 0], extra=extra, state=state)
    assert m.stream_to_10()["why"] == why


def test_a_stream_waits_to_see_the_filter_move_then_for_it_to_stop():
    """The two predicates follow_stream waits on: began (the stream is moving) and ended (it is there and not
    moving, or the machine left `on`: a fault ends the wait there, #1693)."""
    seen: list = []

    class Rec(_Seen):
        def wait_for(self, pred, timeout=20.0):
            seen.append(pred)
            return True

    Rec([0, 0, 10.0, 0, 0, 0], extra={"stream": {"moving": False}}).follow_stream(
        [0, 0, 10, 0, 0, 0], timeout=0.1, t_cmd=4.5
    )
    began, ended = seen[:2]

    def frame(stream, state="on"):
        return {"host": {"stream": stream, "power": {"state": state}}}

    on, off, none, faulted = (
        frame({"moving": True}),
        frame({"moving": False}),
        frame(None),
        frame(None, "fault"),
    )
    assert began(on) is True and began(off) is False and began(none) is False
    assert ended(on) is False and ended(off) is True and ended(none) is False and ended(faulted) is True


def test_a_stream_is_done_when_its_filter_has_stopped_and_a_moving_one_has_not_ended():
    arrived = _Seen([0, 0, 10.0, 0, 0, 0], extra={"stream": {"moving": False}})
    assert arrived.follow_stream([0, 0, 10, 0, 0, 0], timeout=0.1, t_cmd=4.5)["outcome"] == "done"
    short = _Seen([0, 0, 7.0, 0, 0, 0], extra={"stream": {"moving": False}, "limit": "the stream's budget"})
    out = short.follow_stream([0, 0, 10, 0, 0, 0], timeout=0.1, t_cmd=4.5)
    assert out["outcome"] == "short" and out["why"] == "the stream's budget"
    with pytest.raises(TimeoutError, match="the stream did not end"):
        _Seen([0, 0, 10.0, 0, 0, 0], extra={"stream": {"moving": True}}).follow_stream(
            [0, 0, 10, 0, 0, 0], timeout=0.1, t_cmd=4.5
        )


def test_a_digest_says_where_the_ball_is_only_while_there_is_one():
    frame = _frame()
    assert "ball" not in digest(frame)
    assert "ball" not in digest({**frame, "sim": {"ball": None}})
    assert digest({**frame, "sim": {"ball": {"pos": [19.987, 10.023, 243.394], "quat": [1, 0, 0, 0]}}})["ball"] == [
        20.0,
        10.0,
        243.4,
    ]


def test_a_stream_short_with_no_fault_says_what_the_frames_do_show():
    """#683: `why: null` left an agent guessing; the late reads, or the distance the plate stopped at, are said."""
    from host.client.reasons import late_reads

    out = _Seen([0, 0, 7.0, 0, 0, 0]).stream_to_10()
    assert out["outcome"] == "short" and "no fault, loss, cancel or limit" in out["why"] and "3.00 mm" in out["why"]
    late = {"read": {"limit_ms": 100.0, "age_ms": {"max": 112.5, "p95": 110.0}, "stale_share": 1.0}}
    assert "older than 100 ms for 100% of it" in (late_reads(late) or "") and "behind real time" in (
        late_reads(late) or ""
    )
    assert (
        late_reads({"read": {"limit_ms": 100.0, "age_ms": None, "stale_share": 0.0}}) is None and late_reads({}) is None
    )


def test_a_digest_says_when_where_and_why_the_ball_left_the_world():
    gone = {"ago_s": 12.5, "at": [171.5, -57.7, 177.4], "why": "left the plate and reached the table"}
    d = digest({**_frame(), "sim": {"ball": None, "gone": gone}})
    assert d["ball_gone"] == gone and "ball" not in d
    assert "ball_gone" not in digest({**_frame(), "sim": {"ball": {"pos": [0, 0, 243.4]}, "gone": None}})


def test_a_stream_that_arrived_on_late_reads_says_so_beside_done():
    """#683: `done` with every read older than the firmware's limit is the encoders' FK of a stale read: the result carries `warning`."""
    m = _Seen([0, 0, 10.0, 0, 0, 0])
    m.trace = [(t, p, s, 120.0) for t, p, s, _ in m.trace]  # (readAge in ms: 120 against the 100 ms limit)
    out = m.stream_to_10()
    assert out["outcome"] == "done" and "behind real time" in out["warning"] and "why" not in out
    m = _Seen([0, 0, 7.0, 0, 0, 0])
    m.trace = [(t, p, s, 120.0) for t, p, s, _ in m.trace]
    out = m.stream_to_10()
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
    assert (
        behind({}, [(1.0, 0, 0)]) is None and behind({"tick": tick}, []) is None
    )  # (no tick block, or no frame before the motion to difference from)
    assert behind({"tick": tick}, [(1.0, 112, 3)]) is None  # (all of it was there before the motion began)
    said = behind({"tick": tick}, [(1.0, 100, 3)]) or ""
    assert "12 overruns" in said and "0 skipped" in said and "240 ms" in said and "since the hub" not in said
    m = _Seen([0, 0, 7.0, 0, 0, 0], extra={"tick": {"n": 500, "overruns": 12, "skipped": 0, "max_ms": 80.0}})
    m.ticks = [(4.0, 2, 0), (5.0, 12, 0)]  # (the frame before t_cmd 4.5 had 2: 10 ran late since)
    assert "10 overruns" in m.stream_to_10()["why"]
    m.ticks = [(4.0, 12, 0), (5.0, 12, 0)]
    assert "tick ran late" not in m.stream_to_10()["why"]


def test_a_late_tick_with_unmeasured_skipped_says_the_overruns_without_inventing_skipped():
    """#1725: a daemon frame's tick block carries skipped=None (no such count is sent). behind() differences what was measured and says
    so, instead of arithmetic on None or a fabricated "0 skipped"."""
    from host.client.reasons import behind

    tick = {"n": 5000, "overruns": 112, "skipped": None, "max_ms": 240.4}
    assert behind({"tick": tick}, [(1.0, 112, None)]) is None  # (nothing measured ran late during it)
    said = behind({"tick": tick}, [(1.0, 100, None)]) or ""
    assert "12 overruns" in said and "0 skipped" not in said and "not measured" in said, said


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

    from host.client import trials
    from host.client.api import Client
    from tests.client_box import Runner

    class Stale(Runner):
        def wait_recorded(self, name, timeout=60.0):
            read = {"limit_ms": 100.0, "age_ms": {"max": 501.3}, "stale_share": 0.08}
            return {"name": name, "samples": 7, "ended": "done", "tracking": {"read": read}}

    done = trials.run_script(
        cast(Client, Stale({"name": "w", "kind": "script", "t": 1.0})), {"type": "script", "routine": "wobble"}, 5.0
    )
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

    got = tripped(
        {
            "runs": [{"name": "a", "ended": "done"}, {"name": "b", "ended": "guard: leg 3 past its limit"}],
            "routines": [],
        }
    )
    assert [r["trip"] for r in got["runs"]] == [None, "guard: leg 3 past its limit"]
    cut = tripped(
        {"runs": [{"name": "c", "ended": None, "legacy": True}, {"name": "d"}]}
    )  # (#763: no end line is not "ran to its end")
    assert all(r["trip"].startswith("unknown") for r in cut["runs"])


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


def test_a_digest_gives_the_balls_speed_so_that_rest_can_be_told():
    ball = {"pos": [0, 0, 243.4], "vel": [3.0, 4.0, 0.0]}
    assert digest({**_frame(), "sim": {"ball": ball}})["ball_mm_s"] == 5.0
    assert digest({**_frame(), "sim": {"ball": {"pos": [0, 0, 243.4], "vel": [0.3, 0.4, 0.0]}}})["ball_at_rest"] is True
    assert digest({**_frame(), "sim": {"ball": ball}})["ball_at_rest"] is False
    assert "ball_mm_s" not in digest({**_frame(), "sim": {"ball": {"pos": [0, 0, 243.4]}}})


def test_a_busy_machine_says_in_words_what_is_running():
    """REAL agentbench 12-14 (#1100): `status` gave `busy: true` and a lease string; the reason was spread over `script` and `lease`."""
    playing = digest(_frame(script={"name": "script", "label": "Routine wave", "elapsed": 3.2, "T": 15.0}))
    assert playing["busy"] is True and playing["busy_why"] == "Routine wave is running, 12 s left"
    assert digest(_frame(move={"T": 2}))["busy_why"] == "a move is under way"
    quiet = digest(_frame())
    assert quiet["busy"] is False and "busy_why" not in quiet
