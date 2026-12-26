"""The age of the target the plate follows, on the wire and on replays of both lost and healthy balances."""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from copy import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from control.balancer import Balancer
from control.balancer import ControlSpec
from control.loopmargin import loop_margin
from host.base.eventlog import EventLog
from host.base.policyhooks import ClosesLoop
from host.rtclient.protocol import FLAG_LINK_UP, FLAG_STREAM_EXPIRED, TapeSample, Telemetry, decode_telemetry
from host.served import realhold
from host.served.cmdage import CommandAge
from host.session.basicmodes import Follow, Hold
from host.session.modes import Balance
from hw.ball import BALLS
from tests.livestub import LeaseStub, host_stub, live_stub, resting_machine, rt_runner_stub, session_stub

FIXTURES = Path(__file__).parent / "fixtures"
REPLAYED = json.loads((FIXTURES / "command_age_1224.json").read_text())
# a whole frame of the daemon's, the machine on
DRIVEN = replace(
    decode_telemetry(bytes.fromhex(json.loads((FIXTURES / "ipc_telemetry.json").read_text())["hex"])),
    state="on",
    flags=FLAG_LINK_UP,
)
BUDGET_MS, WAIT_S = 60.0, 0.75  # #2020, the last harmless rung and the healthy replays
HZ = 50.0  # the telemetry's rate, the fixture's too
OMEGA, LAG = 18.366, 0.015  # the shaper's corner (rad/s) and the drives' lag (s) of those balances' law


def telemetry(**fields: Any) -> Telemetry:
    return replace(DRIVEN, **fields)


def balance(**fields: Any) -> Balance:
    """A Balance on the law of 2026-12-24, balancing; `fields` set after."""
    ball = BALLS["tennis"]
    law = Balancer(ball.k, np.zeros(3), 6.0, lag=LAG)
    law.shape(OMEGA, 1000.0)
    mode = Balance(law, ball.k, ball.radius_mm, camera=None, log=False)  # pyright: ignore[reportArgumentType] — no frame here
    for name, value in fields.items():
        setattr(mode, name, value)
    return mode


def ended(
    mode: object, ages: Sequence[float | None], rule: CommandAge | None = None, t0: float = 0.0
) -> tuple[float | None, str | None]:
    """(s, why) the rule first ends `mode` on telemetry with `ages` at HZ, the watchdog asking after every frame; (None, None): it does not."""
    rule = rule or CommandAge()
    for i, age in enumerate(ages):
        rule.judge(mode, telemetry(link_s=t0 + i / HZ, aim_age_ms=age))
        if (why := rule.take(mode)) is not None:
            return i / HZ, why
    return None, None


@pytest.mark.parametrize("tape", ["real_a", "real_b"])
def test_a_balance_that_lost_the_ball_on_old_commands_is_ended_well_before_the_ball_reached_the_rim(tape: str):
    run = REPLAYED[tape]
    at, why = ended(balance(), run["age_ms"])
    assert at is not None and why is not None and at < run["rim_s"] - 0.5, (at, run["rim_s"])


@pytest.mark.parametrize("tape", ["sim", "real_steps", "nudge"])
def test_a_balance_on_fresh_commands_and_one_with_short_late_stretches_are_never_ended(tape: str):
    ages = REPLAYED[tape]["age_ms"]
    assert ended(balance(), ages) == (None, None)
    # the stretches are there: what keeps the balance is how long they last
    assert (max(ages) > BUDGET_MS) is (tape != "sim")


def test_the_quiet_part_before_the_loss_is_never_ended():
    quiet = REPLAYED["real_a"]["age_ms"][: int(4.0 * HZ)]
    assert ended(balance(), quiet) == (None, None)


@pytest.mark.parametrize(
    "ages",
    [
        [BUDGET_MS + 1] * 100,
        [30.0, 68.0] * 50,  # the host renews every 40 ms
    ],
    ids=["steady", "renewals"],
)
def test_persistent_lateness_ends_at_the_first_late_frame_after_the_wait(ages):
    at, why = ended(balance(), ages)
    assert at is not None and WAIT_S < at <= WAIT_S + 2 / HZ
    assert why is not None and "60 ms" in why
    assert ended(balance(), [BUDGET_MS] * 100) == (None, None)
    assert ended(balance(), (ages[:20] + [BUDGET_MS] * 3) * 5) == (None, None)


@pytest.mark.parametrize(
    "mode",
    [
        Hold(),
        Follow(np.zeros(6)),
        balance(approach=(SimpleNamespace(T=1.0), 0.0)),  # on its way to base
        balance(ending=True, levelling=True),  # let go at its end
        Balance(lambda t, est: np.zeros(6), 0.5, 20.0, camera=None, log=False),  # pyright: ignore[reportArgumentType] — a policy that is no feedback law
    ],
    ids=["hold", "follow", "approach", "let-go", "no-law"],
)
def test_a_mode_that_closes_no_loop_is_never_ended_however_old_its_command(mode: object):
    """A hand's stream, a move, a script: the age says how far behind the plate is in the same path, and is no fault."""
    assert ended(mode, [2000.0] * 500) == (None, None)


class _Way:
    """A planned move of T s that stands still (a Balance's `approach`)."""

    T = 3.0

    def __call__(self, _t: float) -> np.ndarray:
        return np.zeros(6)


def test_what_the_plate_was_behind_on_its_way_to_base_does_not_count_once_the_same_mode_balances():
    """One and the same mode goes to base and then balances (host/session/modes.py Balance.pose), so the span has to start with the balancing: a
    plate that ends its way behind gets the full wait to catch up."""

    def ended_after_the_way(behind_s: float) -> float | None:
        """s from the end of the way to the rule's end of the balance, the plate behind on all its way and `behind_s` longer."""
        mode, host, rule = balance(approach=(_Way(), 0.0)), host_stub(), CommandAge()
        for i in range(int(2 * _Way.T * HZ)):
            t = i / HZ
            mode.pose(t, host)
            rule.judge(mode, telemetry(link_s=t, aim_age_ms=812.0 if t < _Way.T + behind_s else 9.0))
            if rule.take(mode) is not None:
                return t - _Way.T
        return None

    assert ended_after_the_way(0.9 * WAIT_S) is None
    assert ended_after_the_way(math.inf) == pytest.approx(math.ceil(WAIT_S * HZ) / HZ)


def test_the_ball_is_put_down_on_commands_as_fresh_as_it_was_balanced_on():
    """At its end the law still takes the ball to the centre (host/session/modes.py `end`): late, it would throw it off as it would before."""
    mode = balance()
    margin = mode.loop_margin()
    mode.end()
    assert margin is not None and mode.loop_margin() == margin
    at, why = ended(mode, [500.0] * 60)
    assert at is not None and why is not None


def test_the_period_is_that_of_the_law_that_runs_under_the_measured_budget():
    mode = balance()
    mode.policy.shape(2 * OMEGA, 1000.0)
    margin = mode.loop_margin()
    assert margin is not None and margin.max_command_age_s * 1e3 == BUDGET_MS
    assert margin.period_s == loop_margin(mode.policy.K, 2 * OMEGA, ControlSpec().calm, LAG).period_s
    assert margin != balance().loop_margin()


def test_a_law_not_bound_to_a_crank_yet_closes_no_loop():
    mode = balance()
    mode.policy.K = None
    assert isinstance(mode, ClosesLoop) and mode.loop_margin() is None


def test_no_stream_followed_starts_the_span_again_and_a_frame_of_unknown_time_neither_ends_nor_lengthens_it():
    late = [500.0] * 20
    assert ended(balance(), (late + [None]) * 5) == (None, None)
    rule, mode = CommandAge(), balance()
    assert ended(mode, late, rule) == (None, None)
    for _ in range(200):
        rule.judge(mode, telemetry(link_s=float("nan"), aim_age_ms=500.0))
        assert rule.take(mode) is None
    at, _ = ended(mode, late, rule, t0=20 / HZ)
    assert at == pytest.approx((math.ceil(WAIT_S * HZ) - 20) / HZ)  # (the 0.4 s before the gap still count)


def test_a_span_that_would_start_on_a_frame_of_unknown_time_starts_on_the_next_known_one():
    rule, mode = CommandAge(), balance()
    rule.judge(mode, telemetry(link_s=float("nan"), aim_age_ms=500.0))
    assert ended(mode, [500.0] * 60, rule)[0] is not None


def test_what_one_balance_did_is_not_held_against_the_next():
    """The watchdog asks at 20 Hz, the frames come at 50: a verdict on a balance that has ended since is dropped, and the next starts its own span."""
    rule, first, second = CommandAge(), balance(), balance()
    for i in range(40):
        rule.judge(first, telemetry(link_s=i / HZ, aim_age_ms=500.0))
    assert rule.take(second) is None and rule.take(first) is None  # (taken once, for whichever mode runs)
    assert ended(second, [500.0] * 20, rule, t0=40 / HZ) == (None, None)


def test_the_cause_names_the_age_the_bound_and_what_to_do_and_distinguishes_silence_from_late_feedback():
    _, behind = ended(balance(), [812.0] * 60)
    margin = balance().loop_margin()
    assert margin is not None
    allows = f"{1e3 * margin.max_command_age_s:.0f} ms"
    assert behind is not None and "812 ms old" in behind and allows in behind and "0.8 s" in behind, behind
    assert "exposure" in behind and "bench.ballrun" in behind
    rule, mode = CommandAge(), balance()
    for i in range(60):
        rule.judge(mode, telemetry(link_s=i / HZ, aim_age_ms=100.0 + 20 * i, flags=FLAG_STREAM_EXPIRED))
    silent = rule.take(mode)
    assert silent is not None and "no newer command reached the plate" in silent and "balance again" in silent


def test_the_watchdog_ends_the_balance_once_in_the_hold_with_power_and_a_hand_stream_never():
    """The pass itself (host/served/realhold.py watch): the runner judged the frames, the watchdog holds with the cause, once."""

    def held(mode: object) -> list[str]:
        runner = rt_runner_stub()
        s = session_stub(
            host=host_stub(power="on", mode=mode, t=0.1, lost=None),
            runner=runner,
            machine=resting_machine(log=EventLog()),
        )
        why: list[str] = []
        live = live_stub(
            session=s, started_by=None, lease=LeaseStub(holder=None), hold=lambda cause, ends: why.append(cause)
        )
        for i in range(60):
            runner.command_age.judge(mode, telemetry(link_s=i / HZ, aim_age_ms=812.0))
        realhold.watch(live)
        realhold.watch(live)
        return why

    (cause,) = held(balance())
    assert "812 ms old" in cause
    assert held(Follow(np.zeros(6))) == []


@pytest.mark.parametrize(
    ("age_ms", "stride", "between"),
    [(812.0, 1, False), (68.0, 3, False), (30.0, 1, True)],
    ids=["telemetry", "missing-frames", "between-frames"],
)
def test_the_runner_judges_every_telemetry_frame_of_the_mode_it_drives(age_ms, stride, between):
    """A peak just before every other telemetry frame is invisible at 50 Hz."""
    mode, runner = balance(), rt_runner_stub()
    runner.host = host_stub(mode=mode)
    for i in range(0, 60, stride):
        t = i / HZ
        if between and i % 2:
            s = t - 0.00125
            runner.on_tape([TapeSample(s, (), (), 0, 0, 0, (), s, (), 68.0)])
        runner.on_telemetry(telemetry(link_s=t, aim_age_ms=age_ms))
    assert f"{68 if between else age_ms:.0f} ms old" in str(runner.command_age.take(mode))
