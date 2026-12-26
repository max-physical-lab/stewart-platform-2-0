"""Late commands on the emulated machine: the cause is logged once and the balance runs on (#2020)."""

from __future__ import annotations

import asyncio
import json
from collections import deque
from pathlib import Path
from typing import Any

import pytest

from bench import ballrun, inputs
from control.balancer import Balancer
from control.loopmargin import LoopMargin, loop_margin
from host.served.cmdage import WIN_S
from host.served.orders import POSE_TTL_S
from host.session.basicmodes import Hold
from host.session.modes import Balance
from host.tapes.runlog import RunLog
from tests import built
from tests.test_command_age import BUDGET_MS
from tests.realws import emu_server, enable_on, next_msg, run, until


@pytest.fixture(autouse=True)
def _fresh_ball_lag():
    built.ball_lag_path()  # Balance is refused without it


FRAME_S = 0.02  # one telemetry frame


def _margin(live: Any) -> LoopMargin | None:
    """How old the balance's command may be and how long the loop's turn is, once it is under way (not on its way home, nor let go) and has seen the
    ball; None: not yet."""
    mode = live.session.host.mode
    return mode.loop_margin() if isinstance(mode, Balance) and mode.ball is not None else None


async def disturb(a, link, mode: Balance, monkeypatch, delay: bool) -> tuple[str, str]:
    """Repeat the last target until the queue is 100 ms deep, or cut the stream after that target."""
    send = link.client.send_pose_target
    queue = deque()
    sent = exposure = observed = None

    def intercept(pose, ttl_s, *stamp):
        nonlocal sent, exposure, observed
        now = link.clock.now()
        queue.append((now, pose, stamp))
        if sent is None:
            sent, exposure = now, stamp[0] if stamp else None
            observed = mode.est.seen - link.host_time(0.0)
        elif not delay:
            return
        while len(queue) > 1 and queue[1][0] <= now - 0.1:
            queue.popleft()
        _, target, origin = queue[0]
        send(target, ttl_s, *origin)

    with monkeypatch.context() as cut:
        cut.setattr(link.client, "send_pose_target", intercept)
        await until(lambda: link.log.events("command_age"), 120)
        await asyncio.sleep(3.0)  # (lateness goes on past the word, for the recording)
    ended = (await next_msg(a, "trial", timeout=180))["ended"]
    assert sent is not None and len(queue) > 1
    (why,) = [e["why"] for e in link.log.events("command_age")]
    assert why not in [e["why"] for e in link.log.events("watchdog_hold")], "late commands ended the balance"
    if delay:
        assert link.log.events("rt_stream_expired") == []
        assert "exposure" not in why and "no newer command" not in why, why
    else:
        (row,) = link.log.events("rt_stream_expired")
        assert (row["total"], row["new"]) == (1, 1), row
        assert row["link_s"] > sent + POSE_TTL_S, row
        assert exposure is not None and exposure == observed and exposure < sent
        assert row["aim_age_ms"] == (row["link_s"] - exposure) * 1e3, row
        assert "no newer command reached the plate" in why and "Late commands" in why, why
    return why, ended


@pytest.mark.parametrize("delay", [False, True], ids=["cut", "in-flight"])
def test_a_balance_on_old_targets_is_spoken_of_in_the_log_and_runs_on_with_power(
    tmp_path: Path, monkeypatch, capsys, delay
):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    margins: list[LoopMargin] = []

    async def go():
        async with emu_server(booted=True, camera="emu") as (c, hub, live):
            a = await c.ws_connect("/ws")
            me = (await next_msg(a, "hello"))["you"]
            await a.send_str(json.dumps({"type": "claim"}))
            await until(lambda: hub.lease.holder == me)
            await enable_on(a, live, 60)
            await until(lambda: live.session.report()["camera"]["state"] == "live", 60)
            await a.send_str(json.dumps({"type": "sim", "action": "drop", "xy": [20, 0], "height": 0, "v": [0, 0]}))
            s = live.session
            link = s.machine
            await a.send_str(json.dumps({"type": "mode", "mode": "balance", "secs": 9, "record": "late"}))
            await until(lambda: _margin(live), 120)
            margin, mode = _margin(live), s.host.mode
            assert isinstance(mode, Balance)
            law = mode.policy
            assert margin is not None and isinstance(law, Balancer) and law.K is not None and law.limits is not None
            assert margin.period_s == loop_margin(law.K, law.limits.omega, law.spec.calm, law.lag).period_s, (
                "the period is of another law than the one that runs"
            )
            margins.append(margin)
            bound = margin.max_command_age_s * 1e3
            t0 = s.host.t
            await until(lambda: s.host.t > t0 + 1.5, 60)
            stats = link.stats
            assert _margin(live) == margin and stats["aim_age_ms"] < bound and stats["stream_expired"] is False, stats
            assert link.log.events("rt_stream_expired") == [], "a stream that is fed was written down as run out"

            why, ended = await disturb(a, link, mode, monkeypatch, delay)
            assert bound == BUDGET_MS
            assert "averaging" in why and "ms old" in why and f"{bound:.0f} ms" in why and "late" in why.lower(), why
            assert ended != why  # (the balance was not ended for its late commands)
            assert (await next_msg(a, "recorded", timeout=180))["name"] == "late"
            assert isinstance(s.host.mode, Hold) and s.runner.tripped is None
            assert s.status().state == "on" and set(s.status().drives) == {"on"}  # held, with power

            await a.send_str(json.dumps({"type": "mode", "mode": "balance", "secs": 2}))
            assert (await next_msg(a, "trial", timeout=120))["ended"] == "done"
            await a.close()

    run(go(), 500)
    capsys.readouterr()
    ballrun.main(["late"])
    lag = json.loads(capsys.readouterr().out)["lag"]
    (margin,) = margins
    assert lag["allowed_ms"] == pytest.approx(margin.max_command_age_s * 1e3, abs=0.1), lag
    assert lag["median_ms"] < BUDGET_MS and lag["max_ms"] > (100.0 if delay else 500.0), lag
    # The report stops at the last camera exposure. The guard sees the ticks after that exposure too.
    tape, _ = RunLog.read_tape(inputs.file_of("late"))
    assert tape.aim_age_ms is not None
    late = tape.tick_t[tape.aim_age_ms > BUDGET_MS]
    assert late[-1] - late[0] >= (WIN_S if delay else 0.5) - FRAME_S, lag
    shown = late[(late >= tape.frame_truth_t[0]) & (late <= tape.frame_truth_t[-1])]
    assert lag["over_longest_s"] == lag["over_s"] == round(float(shown[-1] - shown[0]), 2), lag
