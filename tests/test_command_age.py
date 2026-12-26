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
from host.rtclient.protocol import FLAG_LINK_UP, FLAG_STREAM_EXPIRED, Telemetry, decode_telemetry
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
BUDGET_MS, WIN_S = 80.0, 2.0  # #2020: the mean age over WIN_S stays under the bound on healthy and REAL-like runs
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


def reported(
    mode: object, ages: Sequence[float | None], rule: CommandAge | None = None, t0: float = 0.0
) -> tuple[float | None, str | None]:
    """(s, why) the rule first speaks of `mode` on telemetry with `ages` at HZ, the watchdog asking after every frame; (None, None): it does not."""
    rule = rule or CommandAge()
    for i, age in enumerate(ages):
        rule.judge(mode, telemetry(link_s=t0 + i / HZ, aim_age_ms=age))
        if (why := rule.take(mode)) is not None:
            return i / HZ, why
    return None, None


@pytest.mark.parametrize("tape", ["real_a", "real_b"])
def test_a_balance_that_lost_the_ball_on_old_commands_is_spoken_of_well_before_the_ball_reached_the_rim(tape: str):
    run = REPLAYED[tape]
    at, why = reported(balance(), run["age_ms"])
    assert at is not None and why is not None and at < run["rim_s"] - 0.5, (at, run["rim_s"])


@pytest.mark.parametrize("tape", ["sim", "real_steps", "nudge"])
def test_a_balance_on_fresh_commands_and_one_with_short_late_stretches_is_never_spoken_of(tape: str):
    ages = REPLAYED[tape]["age_ms"]
    assert reported(balance(), ages) == (None, None)
    # the stretches are there: the mean over WIN_S stays under the bound, which is what the rule reads
    assert (max(ages) > BUDGET_MS) is (tape != "sim")


def test_the_quiet_part_before_the_loss_is_never_spoken_of():
    quiet = REPLAYED["real_a"]["age_ms"][: int(4.0 * HZ)]
    assert reported(balance(), quiet) == (None, None)


def test_sustained_lateness_is_spoken_of_once_the_window_is_full():
    at, why = reported(balance(), [BUDGET_MS + 1.0] * 100)
    assert at == pytest.approx(0.9 * WIN_S)
    assert why is not None and "80 ms" in why and "late" in why
    assert reported(balance(), [BUDGET_MS] * 150) == (None, None)  # at the bound is allowed
    assert reported(balance(), [30.0, 68.0] * 75) == (None, None)  # renewals every 40 ms: the mean is fresh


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
def test_a_mode_that_closes_no_loop_is_never_spoken_of_however_old_its_command(mode: object):
    """A hand's stream, a move, a script: the age says how far behind the plate is in the same path, and is no fault."""
    assert reported(mode, [2000.0] * 500) == (None, None)


class _Way:
    """A planned move of T s that stands still (a Balance's `approach`)."""

    T = 3.0

    def __call__(self, _t: float) -> np.ndarray:
        return np.zeros(6)


def test_what_the_plate_was_behind_on_its_way_to_base_does_not_count_once_the_same_mode_balances():
    """One and the same mode goes to base and then balances (host/session/modes.py Balance.pose), so the mean starts with the balancing: behind on
    the way and fresh at the base it is never spoken of; behind from the balancing on, it is spoken of once the window is full."""

    def spoken_after_the_way(behind_s: float) -> float | None:
        """s from the end of the way to the rule's word, the plate behind on all its way and `behind_s` longer."""
        mode, host, rule = balance(approach=(_Way(), 0.0)), host_stub(), CommandAge()
        for i in range(int(2 * _Way.T * HZ)):
            t = i / HZ
            mode.pose(t, host)
            rule.judge(mode, telemetry(link_s=t, aim_age_ms=812.0 if t < _Way.T + behind_s else 9.0))
            if rule.take(mode) is not None:
                return t - _Way.T
        return None

    assert spoken_after_the_way(0.0) is None
    assert spoken_after_the_way(math.inf) == pytest.approx(0.9 * WIN_S + 1 / HZ)


def test_the_ball_is_put_down_on_commands_as_fresh_as_it_was_balanced_on():
    """At its end the law still takes the ball to the centre (host/session/modes.py `end`): late, it would throw it off as it would before."""
    mode = balance()
    margin = mode.loop_margin()
    mode.end()
    assert margin is not None and mode.loop_margin() == margin
    at, why = reported(mode, [500.0] * 150)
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


def test_no_stream_and_a_frame_of_unknown_time_neither_count_nor_lengthen_the_mean():
    rule, mode = CommandAge(), balance()
    assert reported(mode, [500.0] * 40 + [None] * 100, rule) == (None, None)
    for _ in range(200):
        rule.judge(mode, telemetry(link_s=float("nan"), aim_age_ms=500.0))
        assert rule.take(mode) is None
    at, _ = reported(mode, [500.0] * 60, rule, t0=40 / HZ)
    assert at == pytest.approx(50 / HZ)  # (the 40 timed ages before the gap still count; the nan frames added none)


def test_a_mean_that_would_start_on_a_frame_of_unknown_time_starts_on_the_next_known_one():
    rule, mode = CommandAge(), balance()
    rule.judge(mode, telemetry(link_s=float("nan"), aim_age_ms=500.0))
    assert reported(mode, [500.0] * 100, rule)[0] is not None


def test_what_one_balance_did_is_not_held_against_the_next():
    """A verdict on a balance that has ended since is dropped, and the next starts its own mean."""
    rule, first, second = CommandAge(), balance(), balance()
    for i in range(100):
        rule.judge(first, telemetry(link_s=i / HZ, aim_age_ms=500.0))
    assert rule.take(second) is None and rule.take(first) is None  # (taken once, for whichever mode runs)
    assert reported(second, [500.0] * 20, rule, t0=100 / HZ) == (None, None)
    assert reported(second, [500.0] * 100, rule, t0=120 / HZ)[0] is not None  # (its own mean, once full)


def test_the_cause_names_the_mean_the_bound_and_what_to_do_and_distinguishes_silence_from_late_feedback():
    _, behind = reported(balance(), [812.0] * 100)
    margin = balance().loop_margin()
    assert margin is not None
    allows = f"{1e3 * margin.max_command_age_s:.0f} ms"
    assert behind is not None and "averaging 812 ms old" in behind and allows in behind and "1.8 s" in behind, behind
    assert "bench.ballrun" in behind
    rule, mode = CommandAge(), balance()
    for i in range(100):
        rule.judge(mode, telemetry(link_s=i / HZ, aim_age_ms=100.0 + 20 * i, flags=FLAG_STREAM_EXPIRED))
    silent = rule.take(mode)
    assert (
        silent is not None
        and "no newer command reached the plate" in silent
        and "Late commands" in silent
        and "check the log" in silent
    )


def test_the_watchdog_logs_the_cause_once_and_holds_nothing_for_it_and_a_hand_stream_never():
    """The pass itself (host/served/realhold.py watch): the runner judged the frames, the watchdog logs the cause, once, and the balance runs on."""

    def spoken(mode: object) -> tuple[list[str], list[str]]:
        runner = rt_runner_stub()
        log = EventLog()
        s = session_stub(
            host=host_stub(power="on", mode=mode, t=0.1, lost=None),
            runner=runner,
            machine=resting_machine(log=EventLog()),
            log=log,
        )
        why: list[str] = []
        live = live_stub(
            session=s, started_by=None, lease=LeaseStub(holder=None), hold=lambda cause, ends: why.append(cause)
        )
        for i in range(100):
            runner.command_age.judge(mode, telemetry(link_s=i / HZ, aim_age_ms=812.0))
        realhold.watch(live)
        realhold.watch(live)
        return why, [e["why"] for e in log.events("command_age")]

    holds, logged = spoken(balance())
    assert holds == []
    (cause,) = logged
    assert "averaging 812 ms old" in cause
    assert spoken(Follow(np.zeros(6))) == ([], [])


@pytest.mark.parametrize(("age_ms", "stride"), [(812.0, 1), (200.0, 3)], ids=["telemetry", "missing-frames"])
def test_the_runner_judges_every_telemetry_frame_of_the_mode_it_drives(age_ms, stride):
    mode, runner = balance(), rt_runner_stub()
    runner.host = host_stub(mode=mode)
    for i in range(0, 200, stride):
        runner.on_telemetry(telemetry(link_s=i / HZ, aim_age_ms=age_ms))
    assert f"averaging {age_ms:.0f} ms old" in str(runner.command_age.take(mode))
