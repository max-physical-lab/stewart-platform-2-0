"""The ball's rest as `status`, every command's state and `wait ball_at_rest` tell it (host/client/digest.py ball_at_rest, RestHold; asks.py wait_late)."""

from typing import Any, cast

import pytest

from host.client import cli
from hwc.client import envelope


def test_a_ball_lying_on_a_held_plate_is_at_rest_though_its_contact_jitters_up_and_down():
    """agentbench hold: the ball lay at one spot while its speed read 1.0-2.8 mm/s, all of it vertical, so `wait ball_at_rest` never ended."""
    from host.client.digest import RestHold, ball_at_rest

    def frame(t: float, vel: list) -> dict:
        return {"t": t, "sim": {"ball": {"pos": [30.0, -18.0, 255.6], "vel": vel}}}

    hold = RestHold()
    assert [hold(frame(t, [0.004, -0.004, vz])) for t, vz in [(0.0, 2.8), (0.2, -1.9), (0.4, 2.0), (0.6, -2.8)]] == [
        False,
        False,
        False,
        True,
    ]
    assert ball_at_rest(frame(0.0, [0.0, 0.0, -44.0])) is False  # (a fall or a hop, with nothing across)
    assert ball_at_rest(frame(0.0, [1.5, 0.0, 0.0])) is False


def test_a_ball_is_at_rest_under_one_mm_per_second_and_wait_takes_only_known_states():
    from host.client.digest import ball_at_rest

    assert ball_at_rest({"sim": {"ball": {"pos": [0, 0, 243.4], "vel": [0.3, 0.4, 0.0]}}}) is True
    assert ball_at_rest({"sim": {"ball": {"pos": [0, 0, 243.4], "vel": [3.0, 4.0, 0.0]}}}) is False
    assert ball_at_rest({"sim": {"ball": None}}) is False and ball_at_rest({}) is False
    ap = cli.parser()
    assert ap.parse_args(["wait", "ball_at_rest"]).state == "ball_at_rest"
    with pytest.raises(
        SystemExit
    ):  # (an unknown state is a usage error that lists the valid ones, not a wait that never ends)
        ap.parse_args(["wait", "nonsense"])


def test_wait_ball_at_rest_needs_half_a_second_of_rest_not_one_slow_frame():
    """Round 10: a bounce's apex (3.3 mm/s one frame) made `wait ball_at_rest` answer ok while the ball was still moving."""
    from host.client.digest import RestHold

    def frame(t: float, vel: list) -> dict:
        return {"t": t, "sim": {"ball": {"pos": [0, 0, 243.4], "vel": vel}}}

    hold = RestHold()
    assert [
        hold(frame(t, v))
        for t, v in [
            (0.0, [0.2, 0, 0]),
            (0.2, [0.1, 0, 0]),
            (0.3, [3.3, 0, 0]),
            (0.4, [0.1, 0, 0]),
            (0.8, [0.1, 0, 0]),
            (0.95, [0.1, 0, 0]),
        ]
    ] == [False, False, False, False, False, True]
    assert (
        RestHold()({"t": 1.0, "sim": {"gone": {"ago_s": 0.1, "at": [0, 0, 0], "why": "left the plate"}}}) is True
    )  # (nothing to wait for)


def test_wait_ball_at_rest_says_when_it_came_to_rest_and_whether_it_was_seen_moving():
    """Round 11: the answer carries the time; #824: `since` is the first frame the wait looked at when the ball was at rest already, and says so."""
    from host.client.digest import RestHold

    still, moving = [0.1, 0, 0], [3.3, 0, 0]

    def ball(t: float, v: list) -> dict:
        return {"t": t, "sim": {"ball": {"pos": [0, 0, 243.4], "vel": v}}}

    already = RestHold()
    assert [already(ball(t, still)) for t in (10.0, 10.3, 10.6)] == [False, False, True]
    assert (
        already.since == 10.0 and already.moving is False
    )  # (at rest when the wait began: it came to rest at or before 10.0)
    came = RestHold()
    assert [came(ball(t, v)) for t, v in [(0.0, moving), (0.2, still), (0.4, still), (0.8, still)]] == [
        False,
        False,
        False,
        True,
    ]
    assert came.since == 0.2 and came.moving is True


def test_wait_ball_at_rest_names_a_paused_world_and_a_missing_ball_at_once():
    """#824: a paused world's frame time stands still and a world without a ball never rests: both return the reason, not after the timeout."""
    from host.client.digest import RestHold

    paused = {"t": 5.0, "paused": True, "sim": {"ball": {"pos": [0, 0, 243.4], "vel": [0.1, 0, 0]}}}
    hold = RestHold()
    assert (
        hold(paused) is True
        and hold.blocker is not None
        and hold.blocker[0] == "paused"
        and "sim pause" in hold.blocker[1]
    )
    nothing = RestHold()
    assert nothing({"t": 5.0, "sim": {}}) is True and nothing.blocker is not None and nothing.blocker[0] == "no_ball"
    gone = RestHold()
    assert gone({"t": 5.0, "sim": {"gone": {"ago_s": 0.1, "at": [0, 0, 0], "why": "left the plate"}}}) is True
    assert gone.blocker is not None and "left the plate" in gone.blocker[1]


def test_wait_answers_say_when_and_a_timeout_says_what_was_seen():
    from host.client.asks import wait_late

    class Stub:
        rest_since, rest_moving, frame_ = (
            74.0,
            True,
            {"t": 80.0, "sim": {"ball": {"pos": [0, 0, 243.4], "vel": [3.0, 4.0, 0.0]}}, "host": {"mode": "idle"}},
        )
        you, who = 3, None

        def wait(self, state: str, timeout: float) -> bool:
            return state != "on"

        def frame(self) -> dict:
            return self.frame_

    ns = cli.parser().parse_args(["wait", "ball_at_rest"])
    assert cli.wait_answer(cast(Any, Stub()), ns) == {"ball_at_rest_since_t": 74.0, "seen_moving": True}
    assert cli.wait_answer(cast(Any, Stub()), cli.parser().parse_args(["wait", "off"])) is None
    with (
        pytest.raises(envelope.Fail) as late
    ):  # (the timeout branch: the message says what the frame said, 5.0 mm/s, and that a paused world stands still)
        cli.wait_answer(cast(Any, Stub()), cli.parser().parse_args(["wait", "on"]))
    assert "not on after" in str(late.value)
    said = wait_late(cast(Any, Stub()), "ball_at_rest", 20.0)
    assert "still moving (5.0 mm/s: 5.0 across, 0.0 up/down; at rest: under 1 and 5)" in said and "paused" in said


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


def test_wait_idle_goes_on_while_the_running_script_goes_on_unless_a_timeout_was_said():
    """#1210: the refusals say `wait idle`; its 30 s default failed for 15 of 20 cold agents whose other script had 120 s left."""

    class Stub:
        you, who = 3, None

        def __init__(self, elapsed: list) -> None:
            self.elapsed, self.waits = elapsed, 0

        def wait(self, state: str, timeout: float) -> bool:
            self.waits += 1
            return self.waits > 3

        def frame(self) -> dict:
            script = {"T": 120.0, "elapsed": self.elapsed[min(self.waits, len(self.elapsed) - 1)]}
            return {"t": 1.0, "host": {"mode": "script", "script": script}}

    def run(stub: Stub, *argv: str) -> object:
        return cli.wait_answer(cast(Any, stub), cli.parser().parse_args(list(argv)))

    going = Stub([0.0, 30.0, 60.0, 90.0])
    assert run(going, "wait", "idle") is None and going.waits == 4
    for argv in (["wait", "idle", "--timeout", "30"], ["--timeout", "30", "wait", "idle"]):
        said = Stub([0.0, 30.0, 60.0, 90.0])
        with pytest.raises(envelope.Fail, match="after 30 s of wall clock"):
            run(said, *argv)
        assert said.waits == 1
    paused = Stub([5.0, 35.0, 35.0])  # (a script that stands still is not waited for)
    with pytest.raises(envelope.Fail, match="after 60 s of wall clock"):
        run(paused, "wait", "idle")
    assert paused.waits == 2
