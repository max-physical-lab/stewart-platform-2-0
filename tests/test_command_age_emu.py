"""A balance whose commands stop reaching the plate, on the emulated machine through the hub, the daemon and the board: the daemon's telemetry says the
age of the command the plate is left with, the host writes the expired stream down (#1876), the balance ends in the hold with power with a cause that
names the age, its recording carries the age tick by tick for bench.ballrun to report, and the next balance runs (host/served/cmdage.py)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from bench import ballrun
from control.balancer import Balancer
from control.loopmargin import LoopMargin, loop_margin
from host.rtclient.protocol import TapeSample
from host.served.cmdage import SWING
from host.served.orders import POSE_TTL_S
from host.session.basicmodes import Hold
from host.session.modes import Balance
from tests import built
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


async def cut_stream(a, link, monkeypatch) -> str:
    """Let one last order through, then check the expiry against its send and adoption times on the shared link clock."""
    unsent: list[Any] = []
    send, record = link.client.send_pose_target, link.on_tape_cb
    sent: float | None = None
    adopted: list[float] = []

    def send_last(pose, ttl_s):
        nonlocal sent
        if sent is not None:
            unsent.append(pose)
            return
        sent = link.clock.now()
        send(pose, ttl_s)

    def ticks(samples: list[TapeSample]) -> None:
        adopted.extend(t.link_s for t in samples if t.aim_age_ms == 0)
        record(samples)

    with monkeypatch.context() as cut:
        cut.setattr(link, "on_tape_cb", ticks)
        cut.setattr(link.client, "send_pose_target", send_last)
        why = (await next_msg(a, "trial", timeout=120))["ended"]
    assert sent is not None and unsent
    (row,) = link.log.events("rt_stream_expired")
    assert (row["total"], row["new"]) == (1, 1), row
    # The daemon starts the TTL on receipt (no earlier than send), the age on the tick that adopts the target.
    assert row["link_s"] > sent + POSE_TTL_S, row
    assert row["aim_age_ms"] == (row["link_s"] - adopted[-1]) * 1e3, row
    return why


def test_a_balance_no_command_of_which_reaches_the_plate_ends_in_the_hold_with_power_and_says_how_old_its_command_was(
    tmp_path: Path, monkeypatch, capsys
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
            await a.send_str(json.dumps({"type": "mode", "mode": "balance", "secs": 30, "record": "late"}))
            await until(lambda: _margin(live), 120)
            margin, mode = _margin(live), s.host.mode
            law = mode.policy if isinstance(mode, Balance) else None
            assert margin is not None and isinstance(law, Balancer) and law.K is not None and law.limits is not None
            assert margin == loop_margin(law.K, law.limits.omega, law.spec.calm, law.lag), (
                "the margin is of another law than the one that runs"
            )
            margins.append(margin)
            bound = margin.max_command_age_s * 1e3
            t0 = s.host.t
            await until(lambda: s.host.t > t0 + 1.5, 60)
            stats = link.stats
            assert _margin(live) == margin and stats["aim_age_ms"] < bound and stats["stream_expired"] is False, stats
            assert link.log.events("rt_stream_expired") == [], "a stream that is fed was written down as run out"

            why = await cut_stream(a, link, monkeypatch)
            assert "ms old" in why and f"{bound:.0f} ms" in why and "no newer command reached the plate" in why, why
            assert (await next_msg(a, "recorded", timeout=180))["name"] == "late"
            assert isinstance(s.host.mode, Hold) and s.runner.tripped is None
            assert s.status().state == "on" and set(s.status().drives) == {"on"}  # held, with power
            assert [e["why"] for e in link.log.events("watchdog_hold")] == [why]

            await a.send_str(json.dumps({"type": "mode", "mode": "balance", "secs": 2}))
            assert (await next_msg(a, "trial", timeout=120))["ended"] == "done"
            await a.close()

    run(go(), 500)
    capsys.readouterr()
    ballrun.main(["late"])
    lag = json.loads(capsys.readouterr().out)["lag"]
    (margin,) = margins
    assert lag["allowed_ms"] == pytest.approx(margin.max_command_age_s * 1e3, abs=0.1), lag
    assert lag["median_ms"] < 50.0 and lag["max_ms"] > 500.0, lag
    # the one stretch the stall made: as long as the rule waits, half the loop's turn, less the frame it is seen on
    assert lag["over_longest_s"] == lag["over_s"] >= SWING * margin.period_s - FRAME_S, lag
